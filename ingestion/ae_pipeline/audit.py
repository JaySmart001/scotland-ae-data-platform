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

from ae_pipeline.config import Settings
from ae_pipeline.db import loader_connection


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
) -> None:
    with loader_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE audit.pipeline_runs
            SET status = %s, finished_at = now(),
                rows_extracted = %s, rows_loaded = %s, rows_rejected = %s, rows_revised = %s
            WHERE id = %s
            """,
            (status, rows_extracted, rows_loaded, rows_rejected, rows_revised, run_id),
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
