"""audit.pipeline_runs: one row per run, 'running' from the start so a
crash mid-run is still visible, not just a run that finishes cleanly.

start_run and fail_run each open and close their own connection, never
sharing the caller's - that matters most for fail_run, since the load's
own connection may be mid-rollback or otherwise unusable by the time
something fails, and the failure must still be recorded on a connection
that was never entangled with whatever went wrong.

mark_succeeded is different on purpose: it takes the caller's own,
already-open connection and does not commit it. The caller (ingest.py)
commits once, after mark_succeeded's UPDATE and the load's own writes
are both staged in the same transaction - so "the data loaded" and "the
watermark advanced" either both happen or neither does. Recording them
as two separately-committed writes would leave a real gap: a crash
between the load's commit and a second, separate audit commit would
leave genuinely-loaded data behind a run still stuck at 'running',
which the next run would then needlessly reload (safe, since the
upsert is idempotent either way, but not what "succeeded" should mean).
"""

from __future__ import annotations

from datetime import datetime

import psycopg

from ae_pipeline.config import Settings
from ae_pipeline.db import loader_connection


def latest_watermark(settings: Settings, source: str) -> datetime | None:
    # Exactly 'succeeded' or 'skipped' - an explicit allow-list, not
    # "anything that isn't 'failed'". audit.pipeline_runs has a third
    # status, 'running', set the instant a run starts and never
    # updated again if the process is killed outright (SIGKILL, the
    # container stopped, the host losing power) rather than raising an
    # exception this package can catch - fail_run never runs, and the
    # row is stuck at 'running' forever. A blocklist phrased as "not
    # failed" would treat that stuck row as a valid watermark and skip
    # every future run, silently treating data that was never loaded
    # as already processed. Read from audit, not from the source's own
    # last ingested row's _source_last_modified: that column only
    # moves on rows whose data actually changed (see load.py's
    # "unchanged rows are never rewritten" upsert), so a resource PHS
    # republishes with a newer last_modified but identical data would
    # never have advanced it, and every future run would see "newer
    # than what we have" forever.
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


def mark_succeeded(
    conn: psycopg.Connection,
    run_id: int,
    *,
    rows_extracted: int,
    rows_loaded: int,
    rows_rejected: int,
    rows_revised: int,
    rows_inserted: int,
    rows_unchanged: int,
    source_last_modified: datetime,
) -> None:
    """Stages the success UPDATE on the caller's connection - does not
    commit. The caller commits once, together with the load's own
    writes, so a crash before that commit leaves both the data and the
    audit row exactly as they were before this run started, not one
    without the other."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE audit.pipeline_runs
            SET status = 'succeeded', finished_at = now(),
                rows_extracted = %s, rows_loaded = %s, rows_rejected = %s, rows_revised = %s,
                rows_inserted = %s, rows_unchanged = %s, source_last_modified = %s
            WHERE id = %s
            """,
            (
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


def finish_skipped_run(settings: Settings, run_id: int, source_last_modified: datetime) -> None:
    # Its own connection, not mark_succeeded's shared one: a skip does
    # no loading, so there is no load transaction to join - this is the
    # only write this run makes, and it commits immediately.
    with loader_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE audit.pipeline_runs
            SET status = 'skipped', finished_at = now(),
                rows_extracted = 0, rows_loaded = 0, rows_rejected = 0, rows_revised = 0,
                rows_inserted = 0, rows_unchanged = 0, source_last_modified = %s
            WHERE id = %s
            """,
            (source_last_modified, run_id),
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
