"""CLI entry point: python -m ae_pipeline.ingest --source <name>

Change check -> land -> validate -> load -> audit, for one source, as a
single run recorded in audit.pipeline_runs from 'running' to either
'succeeded', 'skipped' (resource unchanged since the last run) or
'failed'.
"""

from __future__ import annotations

import argparse
import csv
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ae_pipeline import audit, landing
from ae_pipeline import load as load_module
from ae_pipeline.ckan_client import CKANClient
from ae_pipeline.config import Settings
from ae_pipeline.db import loader_connection
from ae_pipeline.landing import DEFAULT_LANDING_DIR
from ae_pipeline.sources import ALL_SOURCES, SourceConfig
from ae_pipeline.validate import validate_batch


class ReconciliationError(Exception):
    """rows_extracted != rows_loaded + rows_rejected after the load ran."""


def _last_known_last_modified(settings: Settings, source: SourceConfig) -> datetime | None:
    # Reads the already-committed raw table, not audit.pipeline_runs: a
    # failed run always rolls back (and the reconciliation check above
    # runs before commit too), so a failed attempt can never move this
    # value. The next run always sees the last *successful* load, and
    # retries rather than skipping forever.
    with loader_connection(settings) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT max(_source_last_modified) FROM {source.raw_table}")
        row = cur.fetchone()
        last_modified: datetime | None = row[0] if row else None
        return last_modified


def _extract_rows(
    client: CKANClient,
    source: SourceConfig,
    resource_id: str,
    url: str,
    batch_id: str,
    landing_dir: Path,
) -> list[dict[str, Any]]:
    if source.extraction_kind == "csv":
        path = landing.land_csv(client, url, source.name, batch_id, landing_dir=landing_dir)
        with path.open(newline="") as f:
            return list(csv.DictReader(f))

    records = client.datastore_search_all(resource_id)
    landing.land_json(records, source.name, batch_id, landing_dir=landing_dir)
    # _id is CKAN's own internal datastore row id, not a business column
    # or part of any confirmed natural key - land it as received, but
    # strip it before validation so it isn't treated as schema drift.
    return [{k: v for k, v in record.items() if k != "_id"} for record in records]


def ingest_source(
    source_name: str, settings: Settings | None = None, landing_dir: Path = DEFAULT_LANDING_DIR
) -> None:
    settings = settings or Settings()
    source = ALL_SOURCES[source_name]
    client = CKANClient(settings=settings)
    resource_id = getattr(settings, source.resource_id_attr)

    meta = client.resource_show(resource_id)
    # CKAN's last_modified has no UTC offset; timestamptz columns always
    # come back timezone-aware, so comparing the two needs this to be
    # aware too. CKAN's own documentation and every observed value from
    # this API are UTC, so that's the assumption here, not a guess made
    # to silence the comparison.
    source_last_modified = datetime.fromisoformat(meta["last_modified"]).replace(tzinfo=UTC)
    batch_id = str(uuid.uuid4())

    last_known = _last_known_last_modified(settings, source)
    if last_known is not None and source_last_modified <= last_known:
        run_id = audit.start_run(settings, source.name, batch_id)
        audit.finish_run(
            settings,
            run_id,
            status="skipped",
            rows_extracted=0,
            rows_loaded=0,
            rows_rejected=0,
            rows_revised=0,
        )
        print(f"{source.name}: unchanged since last run (last_modified={source_last_modified}), skipped.")
        return

    run_id = audit.start_run(settings, source.name, batch_id)

    try:
        rows = _extract_rows(client, source, resource_id, meta.get("url", ""), batch_id, landing_dir)
        result = validate_batch(rows, source.model)

        with loader_connection(settings) as conn:
            load_result = load_module.load_batch(
                conn, source, result, batch_id, resource_id, source_last_modified
            )

            # Checked before commit, not after: if load_batch's counts
            # don't add up, that data is not trustworthy and must not
            # land in raw. Checking after commit would mean a
            # reconciliation failure still updates raw's
            # _source_last_modified, which the next run's change check
            # reads - a "failed" run would then look like it succeeded
            # and get skipped forever instead of retried.
            rows_loaded = load_result.inserted + load_result.updated + load_result.unchanged
            if result.extracted_count != rows_loaded + load_result.rejected:
                raise ReconciliationError(
                    f"{source.name}: extracted {result.extracted_count} but "
                    f"loaded {rows_loaded} + rejected {load_result.rejected} "
                    f"= {rows_loaded + load_result.rejected}"
                )

            conn.commit()

        audit.finish_run(
            settings,
            run_id,
            status="succeeded",
            rows_extracted=result.extracted_count,
            rows_loaded=rows_loaded,
            rows_rejected=load_result.rejected,
            rows_revised=load_result.updated,
        )
        print(
            f"{source.name}: inserted={load_result.inserted} updated={load_result.updated} "
            f"unchanged={load_result.unchanged} rejected={load_result.rejected}"
        )
    except Exception as exc:
        audit.fail_run(settings, run_id, str(exc))
        raise


def main() -> None:  # pragma: no cover - CLI entry point, exercised via the Makefile/Docker, not pytest
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, choices=sorted(ALL_SOURCES))
    args = parser.parse_args()
    ingest_source(args.source)


if __name__ == "__main__":  # pragma: no cover
    main()
