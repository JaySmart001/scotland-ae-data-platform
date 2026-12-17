"""Copy the dbt source tables from Postgres to SQL Server.

    python tools/sqlserver_copy.py      (or `make sqlserver-copy`)

SQL Server is a second target for the dbt layer only (ADR 0013).
Ingestion still loads Postgres, so this copies exactly what dbt reads
(the four raw sources and audit.pipeline_runs) as they stand, reading
and writing as loader on both sides.

Every run replaces every table: drop, create from the Postgres column
definitions, insert, all in one SQL Server transaction, then a row count
check per table. A failed run leaves SQL Server as it was before.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from ae_pipeline.config import Settings
from ae_pipeline.db import loader_connection

log = logging.getLogger("sqlserver_copy")

SOURCE_TABLES = (
    ("raw", "ae_weekly"),
    ("raw", "ae_sites"),
    ("raw", "health_board"),
    ("raw", "population"),
    ("audit", "pipeline_runs"),
)

BATCH_SIZE = 5000

# nvarchar(4000) is the largest length that still behaves like an
# ordinary string in SQL Server; longer values need nvarchar(max).
MAX_SIZED_NVARCHAR = 4000


@dataclass(frozen=True)
class Column:
    name: str
    pg_type: str
    nullable: bool
    # Measured from the data: longest text value, and the widest integer
    # part and scale of a numeric column. Postgres numeric and text have
    # no declared size here, so the SQL Server type is sized to fit.
    max_length: int | None = None
    integer_digits: int | None = None
    scale: int | None = None


def sqlserver_type(column: Column) -> str:
    t = column.pg_type
    if t in {"integer", "smallint"}:
        return "int"
    if t == "bigint":
        return "bigint"
    if t == "boolean":
        return "bit"
    if t == "date":
        return "date"
    if t == "timestamp with time zone":
        return "datetimeoffset(6)"
    if t == "timestamp without time zone":
        return "datetime2(6)"
    if t == "numeric":
        scale = column.scale or 0
        precision = max((column.integer_digits or 1) + scale, 1)
        if precision > 38:
            raise ValueError(f"{column.name}: needs {precision} digits, more than decimal(38) holds")
        return f"decimal({precision}, {scale})"
    if t in {"text", "character varying"}:
        if (column.max_length or 0) > MAX_SIZED_NVARCHAR:
            return "nvarchar(max)"
        return f"nvarchar({MAX_SIZED_NVARCHAR})"
    if t in {"jsonb", "json"}:
        return "nvarchar(max)"
    raise ValueError(f"{column.name}: no SQL Server mapping for Postgres type {t}")


def create_table_sql(schema: str, table: str, columns: Sequence[Column]) -> str:
    definitions = ",\n    ".join(
        f"[{c.name}] {sqlserver_type(c)} {'NULL' if c.nullable else 'NOT NULL'}" for c in columns
    )
    return f"CREATE TABLE [{schema}].[{table}] (\n    {definitions}\n)"


def select_sql(schema: str, table: str, columns: Sequence[Column]) -> str:
    # json goes across as Postgres's own text form, so it reads the same on both sides.
    parts = [f'"{c.name}"::text' if c.pg_type in {"jsonb", "json"} else f'"{c.name}"' for c in columns]
    return f'SELECT {", ".join(parts)} FROM "{schema}"."{table}"'


def to_sqlserver_value(value: Any) -> Any:
    # Timestamps go as ISO strings with their offset, so SQL Server parses
    # them straight into datetimeoffset with microseconds intact, instead of
    # relying on how the driver binds a timezone-aware datetime.
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return value


def describe_columns(pg: psycopg.Connection, schema: str, table: str) -> list[Column]:
    with pg.cursor() as cur:
        cur.execute(
            "SELECT column_name, data_type, is_nullable = 'YES' "
            "FROM information_schema.columns WHERE table_schema = %s AND table_name = %s "
            "ORDER BY ordinal_position",
            (schema, table),
        )
        basics = cur.fetchall()
        if not basics:
            raise RuntimeError(f"{schema}.{table} does not exist in Postgres - run `make run` first")

        measures = []
        for name, pg_type, _ in basics:
            if pg_type in {"text", "character varying"}:
                measures.append(f'max(length("{name}"))')
            elif pg_type == "numeric":
                measures.append(f'max(length(trunc(abs("{name}"))::text))')
                measures.append(f'max(scale("{name}"))')
        measured: list[Any] = []
        if measures:
            cur.execute(f'SELECT {", ".join(measures)} FROM "{schema}"."{table}"')
            row = cur.fetchone()
            measured = list(row) if row else []

    columns = []
    values = iter(measured)
    for name, pg_type, nullable in basics:
        if pg_type in {"text", "character varying"}:
            columns.append(Column(name, pg_type, nullable, max_length=next(values)))
        elif pg_type == "numeric":
            columns.append(Column(name, pg_type, nullable, integer_digits=next(values), scale=next(values)))
        else:
            columns.append(Column(name, pg_type, nullable))
    return columns


def batches(rows: Iterable[Sequence[Any]], size: int) -> Iterable[list[tuple[Any, ...]]]:
    batch: list[tuple[Any, ...]] = []
    for row in rows:
        batch.append(tuple(to_sqlserver_value(v) for v in row))
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def copy_all(settings: Settings | None = None) -> dict[str, int]:  # pragma: no cover - needs both databases
    from ae_pipeline.db import sqlserver_loader_connection

    settings = settings or Settings()
    copied: dict[str, int] = {}
    with loader_connection(settings) as pg:
        # One snapshot for every read, so the row counts checked at the end
        # match what was copied even if ingestion writes in the meantime.
        pg.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        pg.read_only = True
        target = sqlserver_loader_connection(settings)
        try:
            cur = target.cursor()
            cur.fast_executemany = True
            for schema, table in SOURCE_TABLES:
                columns = describe_columns(pg, schema, table)
                cur.execute(f"DROP TABLE IF EXISTS [{schema}].[{table}]")
                cur.execute(create_table_sql(schema, table, columns))
                insert = (
                    f"INSERT INTO [{schema}].[{table}] ({', '.join(f'[{c.name}]' for c in columns)}) "
                    f"VALUES ({', '.join('?' for _ in columns)})"
                )
                with pg.cursor(name=f"copy_{schema}_{table}") as source:
                    source.itersize = BATCH_SIZE
                    source.execute(select_sql(schema, table, columns))
                    for batch in batches(source, BATCH_SIZE):
                        cur.executemany(insert, batch)
                with pg.cursor() as count_cur:
                    count_cur.execute(f'SELECT count(*) FROM "{schema}"."{table}"')
                    expected = count_cur.fetchone()[0]  # type: ignore[index]
                cur.execute(f"SELECT count(*) FROM [{schema}].[{table}]")
                actual = cur.fetchone()[0]
                if actual != expected:
                    raise RuntimeError(f"{schema}.{table}: copied {actual} rows, Postgres has {expected}")
                copied[f"{schema}.{table}"] = actual
                log.info("copied %s.%s: %d rows", schema, table, actual)
            target.commit()
        except Exception:
            target.rollback()
            raise
        finally:
            target.close()
    return copied


if __name__ == "__main__":  # pragma: no cover - CLI entry point, exercised via Docker
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        result = copy_all()
    except Exception as exc:
        log.error("copy failed, SQL Server left as it was: %s", exc)
        sys.exit(1)
    log.info("copied %d tables, %d rows in total", len(result), sum(result.values()))
