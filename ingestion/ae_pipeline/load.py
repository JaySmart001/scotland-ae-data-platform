"""Loads one validated batch into raw, and its rejected rows into
raw.rejected_rows, in a single transaction per batch (the caller commits
or rolls back - this module never commits itself, so a failure anywhere
in the caller's flow rolls back the whole batch, never a half-loaded one).

COPY into a session-scoped temp table, then INSERT ... ON CONFLICT ...
DO UPDATE ... WHERE _row_hash IS DISTINCT FROM EXCLUDED._row_hash:
unchanged rows are never rewritten, so the table isn't rewritten every
run and bloat stays low. Insert/update/unchanged counts are computed
from a LEFT JOIN against the temp table before the upsert runs, in the
same transaction, rather than inferred from the upsert's own side
effects.

A per-source pg_advisory_xact_lock is taken first, so a manual run and
a scheduled run for the same source can never load concurrently.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.types.json import Json

from ae_pipeline.row_hash import compute_row_hash
from ae_pipeline.sources import SourceConfig
from ae_pipeline.validate import QuarantineResult

_METADATA_COLUMNS = ("_batch_id", "_source_resource_id", "_source_last_modified", "_row_hash")


@dataclass
class LoadResult:
    inserted: int
    updated: int
    unchanged: int
    rejected: int


def _business_field_order(source: SourceConfig) -> tuple[str, ...]:
    return tuple(source.model.model_fields.keys())


def _direct_db_columns(source: SourceConfig) -> list[str]:
    business_fields = _business_field_order(source)
    return [source.column_map[f] for f in business_fields if f in source.column_map]


def load_batch(
    conn: psycopg.Connection,
    source: SourceConfig,
    result: QuarantineResult,
    batch_id: str,
    source_resource_id: str,
    source_last_modified: datetime,
) -> LoadResult:
    # Transaction-scoped: held until this transaction commits or rolls
    # back, so a manual run and a scheduled run for the same source can
    # never interleave their COPY/upsert against the same raw table.
    # Different sources use different lock keys (hashtext(source.name)),
    # so they never block each other.
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (source.name,))

    _write_rejected_rows(conn, source.name, batch_id, result)

    direct_columns = _direct_db_columns(source)
    extra_columns = list(source.extra_column_names)
    staging_columns = direct_columns + extra_columns + list(_METADATA_COLUMNS)
    business_fields = _business_field_order(source)

    with conn.cursor() as cur:
        # INCLUDING DEFAULTS: LIKE always carries over NOT NULL on its own,
        # but _ingested_at/_updated_at need their DEFAULT now() too, since
        # COPY never populates them directly (set explicitly below instead).
        cur.execute(f"CREATE TEMP TABLE staging (LIKE {source.raw_table} INCLUDING DEFAULTS) ON COMMIT DROP")

        with cur.copy(f"COPY staging ({', '.join(staging_columns)}) FROM STDIN") as copy:
            for record in result.loaded:
                values_by_field = record.model_dump()
                row_hash = compute_row_hash(values_by_field, business_fields)
                row: list[object] = [
                    getattr(record, field) for field in business_fields if field in source.column_map
                ]
                if source.extra_columns:
                    extra_values = source.extra_columns(record)
                    row.extend(Json(extra_values[name]) for name in extra_columns)
                row.extend([batch_id, source_resource_id, source_last_modified, row_hash])
                copy.write_row(row)

        join_conditions = " AND ".join(
            f"existing.{col} = staging.{col}" for col in source.natural_key_db_columns
        )
        key_is_null = " AND ".join(f"existing.{col} IS NULL" for col in source.natural_key_db_columns)

        cur.execute(
            f"""
            SELECT
                count(*) FILTER (WHERE {key_is_null}) AS to_insert,
                count(*) FILTER (
                    WHERE NOT ({key_is_null}) AND existing._row_hash IS DISTINCT FROM staging._row_hash
                ) AS to_update,
                count(*) FILTER (
                    WHERE NOT ({key_is_null}) AND existing._row_hash IS NOT DISTINCT FROM staging._row_hash
                ) AS unchanged
            FROM staging
            LEFT JOIN {source.raw_table} existing ON {join_conditions}
            """
        )
        to_insert, to_update, unchanged = cur.fetchone()  # type: ignore[misc]

        all_columns = direct_columns + extra_columns + list(_METADATA_COLUMNS)
        # _ingested_at is deliberately not in set_clause or _METADATA_COLUMNS:
        # a revision must move _updated_at but never reset when the row was
        # first ingested. On conflict, only the business columns, _row_hash,
        # _batch_id and _source_last_modified move (from EXCLUDED), plus
        # _updated_at = now() added explicitly below.
        set_clause = ", ".join(
            f"{col} = EXCLUDED.{col}" for col in direct_columns + extra_columns + list(_METADATA_COLUMNS)
        )
        conflict_columns = ", ".join(source.natural_key_db_columns)

        cur.execute(
            f"""
            INSERT INTO {source.raw_table} ({", ".join(all_columns)}, _ingested_at, _updated_at)
            SELECT {", ".join(all_columns)}, now(), now()
            FROM staging
            ON CONFLICT ({conflict_columns}) DO UPDATE SET
                {set_clause},
                _updated_at = now()
            WHERE {source.raw_table}._row_hash IS DISTINCT FROM EXCLUDED._row_hash
            """
        )

    return LoadResult(
        inserted=to_insert, updated=to_update, unchanged=unchanged, rejected=result.rejected_count
    )


def _write_rejected_rows(
    conn: psycopg.Connection, source_name: str, batch_id: str, result: QuarantineResult
) -> None:
    if not result.rejected:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO raw.rejected_rows (source, batch_id, row_number, raw_row, reason, detail)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [
                (source_name, batch_id, r.row_number, Json(r.raw_row), r.reason, r.detail)
                for r in result.rejected
            ],
        )
