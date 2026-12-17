"""Checksum every dbt-built table on one warehouse target, or compare two.

    python tools/target_checksums.py snapshot --target postgres --out a.json
    python tools/target_checksums.py snapshot --target sqlserver --out b.json
    python tools/target_checksums.py compare a.json b.json

A snapshot records, for every table and view in the staging and marts
schemas: the row count, and per column the sum of every number, the
count of true values for every boolean, min/max/distinct count for
dates and timestamps, and non-null/distinct counts for text. Surrogate
keys (columns ending in _key) are skipped, because they are hashes whose
bytes differ between databases even when the rows they identify match.

Two uses: proving a portability refactor didn't change any result on
Postgres (snapshot before, snapshot after, compare), and proving the
SQL Server build produces the same numbers as the Postgres one.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

SCHEMAS = ("staging", "marts")

# Depends on when the query runs rather than on the data, so two
# snapshots taken either side of midnight would differ for no reason.
TIME_DEPENDENT_COLUMNS = {("marts", "mart_pipeline_health", "days_since_last_success")}

NUMERIC_TYPES = {
    "smallint",
    "integer",
    "int",
    "bigint",
    "numeric",
    "decimal",
    "real",
    "double precision",
    "float",
}
BOOLEAN_TYPES = {"boolean", "bit"}
DATE_TYPES = {"date"}
TIMESTAMP_TYPES = {
    "timestamp with time zone",
    "timestamp without time zone",
    "datetimeoffset",
    "datetime2",
    "datetime",
}


class Cursor(Protocol):
    def execute(self, query: str, *args: Any) -> Any: ...
    def fetchall(self) -> Sequence[Sequence[Any]]: ...
    def fetchone(self) -> Sequence[Any] | None: ...


class Connection(Protocol):
    def cursor(self) -> Any: ...
    def close(self) -> None: ...


def connect(target: str) -> Connection:
    if target == "postgres":
        import psycopg

        return psycopg.connect(
            host=os.environ.get("POSTGRES_HOST", "localhost"),
            port=int(os.environ.get("POSTGRES_PORT", "5433")),
            dbname=os.environ.get("POSTGRES_DB", "scotland_ae"),
            user="transformer",
            password=os.environ["TRANSFORMER_PASSWORD"],
        )
    if target == "sqlserver":
        import pyodbc

        # TrustServerCertificate only for the local and CI containers,
        # which use a self-signed certificate (see ADR 0013).
        trust = os.environ.get("SQLSERVER_TRUST_SERVER_CERTIFICATE", "no")
        host = os.environ.get("SQLSERVER_HOST", "localhost")
        port = os.environ.get("SQLSERVER_PORT", "1433")
        return pyodbc.connect(  # type: ignore[no-any-return]
            "DRIVER={ODBC Driver 18 for SQL Server};"
            f"SERVER={host},{port};"
            f"DATABASE={os.environ.get('SQLSERVER_DB', 'scotland_ae')};"
            "UID=transformer;"
            f"PWD={os.environ['SQLSERVER_TRANSFORMER_PASSWORD']};"
            f"Encrypt=yes;TrustServerCertificate={trust}"
        )
    raise ValueError(f"unknown target: {target}")


def column_aggregates(target: str, column: str, data_type: str) -> list[tuple[str, str]]:
    quoted = f'"{column}"'
    if data_type in NUMERIC_TYPES:
        # decimal(38, 6), so integer sums can't overflow on SQL Server
        # (sum of an int column is an int there) and every type sums the same way.
        return [
            (f"{column}.sum", f"sum(cast({quoted} as decimal(38, 6)))"),
            (f"{column}.non_null", f"count({quoted})"),
        ]
    if data_type in BOOLEAN_TYPES:
        truth = f"{quoted}" if target == "postgres" else f"{quoted} = 1"
        return [
            (f"{column}.true", f"sum(case when {truth} then 1 else 0 end)"),
            (f"{column}.non_null", f"count({quoted})"),
        ]
    if target == "sqlserver" and data_type == "datetimeoffset":
        # pyodbc can't fetch datetimeoffset (ODBC type -155), so min and max
        # come back as UTC datetime2, which normalise() reads as UTC.
        return [
            (f"{column}.min", f"cast(switchoffset(min({quoted}), '+00:00') as datetime2(6))"),
            (f"{column}.max", f"cast(switchoffset(max({quoted}), '+00:00') as datetime2(6))"),
            (f"{column}.distinct", f"count(distinct {quoted})"),
        ]
    if data_type in DATE_TYPES | TIMESTAMP_TYPES:
        return [
            (f"{column}.min", f"min({quoted})"),
            (f"{column}.max", f"max({quoted})"),
            (f"{column}.distinct", f"count(distinct {quoted})"),
        ]
    return [
        (f"{column}.non_null", f"count({quoted})"),
        (f"{column}.distinct", f"count(distinct {quoted})"),
    ]


def normalise(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value != 0 else "0"
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def snapshot(target: str) -> dict[str, dict[str, str | None]]:
    conn = connect(target)
    try:
        cur = conn.cursor()
        placeholders = ", ".join("%s" if target == "postgres" else "?" for _ in SCHEMAS)
        cur.execute(
            "select table_schema, table_name, column_name, data_type "
            "from information_schema.columns "
            f"where table_schema in ({placeholders}) "
            "order by table_schema, table_name, ordinal_position",
            SCHEMAS,
        )
        tables: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for schema, table, column, data_type in cur.fetchall():
            tables.setdefault((schema, table), []).append((column, data_type.lower()))

        result: dict[str, dict[str, str | None]] = {}
        for (schema, table), columns in sorted(tables.items()):
            aggregates = [("rows", "count(*)")]
            for column, data_type in columns:
                if column.endswith("_key") or (schema, table, column) in TIME_DEPENDENT_COLUMNS:
                    continue
                aggregates.extend(column_aggregates(target, column, data_type))
            select_list = ", ".join(expression for _, expression in aggregates)
            cur.execute(f'select {select_list} from "{schema}"."{table}"')
            row = cur.fetchone()
            assert row is not None
            result[f"{schema}.{table}"] = {
                name: normalise(value) for (name, _), value in zip(aggregates, row, strict=True)
            }
        return result
    finally:
        conn.close()


def compare(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    differences = []
    for table in sorted(set(left) | set(right)):
        if table not in left or table not in right:
            differences.append(f"{table}: only in {'left' if table in left else 'right'}")
            continue
        for metric in sorted(set(left[table]) | set(right[table])):
            a, b = left[table].get(metric, "<missing>"), right[table].get(metric, "<missing>")
            if a != b:
                differences.append(f"{table}.{metric}: {a} != {b}")
    return differences


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    snap = commands.add_parser("snapshot")
    snap.add_argument("--target", choices=["postgres", "sqlserver"], required=True)
    snap.add_argument("--out", type=Path, required=True)
    comp = commands.add_parser("compare")
    comp.add_argument("left", type=Path)
    comp.add_argument("right", type=Path)
    args = parser.parse_args(argv)

    if args.command == "snapshot":
        data = snapshot(args.target)
        args.out.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        print(f"{args.target}: {len(data)} tables checksummed -> {args.out}")
        return 0

    left, right = json.loads(args.left.read_text()), json.loads(args.right.read_text())
    differences = compare(left, right)
    for line in differences:
        print(line)
    checked = sum(len(metrics) for metrics in left.values())
    print(f"{len(differences)} differences across {len(left)} tables and {checked} checksums")
    return 1 if differences else 0


if __name__ == "__main__":
    sys.exit(main())
