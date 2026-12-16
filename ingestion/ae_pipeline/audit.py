"""audit.pipeline_runs: one row per run, 'running' from the start so a
crash mid-run is still visible, not just a run that finishes cleanly.

Each function opens and closes its own connection rather than sharing
the caller's. That matters most for fail_run: the load's own connection
may be mid-rollback or otherwise unusable by the time something fails,
and the failure must still be recorded - a fresh connection guarantees
that write is never entangled with whatever went wrong in the load's
transaction.
"""

from __future__ import annotations

from datetime import datetime

from ae_pipeline.config import Settings
from ae_pipeline.db import loader_connection


def latest_watermark(settings: Settings, source: str) -> datetime | None:
    # succeeded or skipped, never failed: a failed run must not advance
    # this, or a transient failure would make the next, still-genuinely-
    # unprocessed attempt look already-caught-up and skip instead of
    # retrying. Read from audit, not from the source's own last ingested
    # row's _source_last_modified: that column only moves on rows whose
    # data actually changed (see load.py's "unchanged rows are never
    # rewritten" upsert), so a resource PHS republishes with a newer
    # last_modified but identical data would never have advanced it,
    # and every future run would see "newer than what we have" forever.
    with loader_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT max(source_last_modified) FROM audit.pipeline_runs
            WHERE source = %s AND status IN ('succeeded', 'skipped')
            """,
            (source,),
        )
        row = cur.fetchone()
        watermark: datetime | None = row[0] if row else None
        return watermark


def start_run(settings: Settings, source: str, batch_id: str) -> int:
    with loader_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO audit.pipeline_runs (source, batch_id, status, started_at)
            VALUES (%s, %s, 'running', now())
            RETURNING id
            """,
            (source, batch_id),
        )
        row = cur.fetchone()
        assert row is not None
        run_id: int = row[0]
        conn.commit()
    return run_id


def finish_run(
    settings: Settings,
    run_id: int,
    *,
    status: str,
    rows_extracted: int,
    rows_loaded: int,
    rows_rejected: int,
    rows_revised: int,
    rows_inserted: int = 0,
    rows_unchanged: int = 0,
    source_last_modified: datetime | None = None,
) -> None:
    with loader_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE audit.pipeline_runs
            SET status = %s, finished_at = now(),
                rows_extracted = %s, rows_loaded = %s, rows_rejected = %s, rows_revised = %s,
                rows_inserted = %s, rows_unchanged = %s, source_last_modified = %s
            WHERE id = %s
            """,
            (
                status,
                rows_extracted,
                rows_loaded,
                rows_rejected,
                rows_revised,
                rows_inserted,
                rows_unchanged,
                source_last_modified,
                run_id,
            ),
        )
        conn.commit()


def fail_run(settings: Settings, run_id: int, error_message: str) -> None:
    with loader_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE audit.pipeline_runs
            SET status = 'failed', finished_at = now(), error_message = %s
            WHERE id = %s
            """,
            (error_message, run_id),
        )
        conn.commit()
