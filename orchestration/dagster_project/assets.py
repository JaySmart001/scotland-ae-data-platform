"""Every asset this project schedules: one per ingested source, plus the
whole dbt project as one group of assets.

The ingestion assets call `ae_pipeline.ingest.ingest_source` directly -
the same function the CLI (`python -m ae_pipeline.ingest`) and the
Makefile call, not a subprocess wrapping either of those. dagster-dbt's
default asset key for a dbt source is `[source_name, table_name]` -
`["raw", "ae_weekly"]` for the `ae_weekly` source in `sources.yml` - so
giving each ingestion asset that same key, with no custom translator
needed, is what turns "four ingestion assets" and "a dbt project" into
one connected lineage graph: every staging model that reads
`source('raw', 'ae_weekly')` already depends on whichever asset holds
that key.

No `from __future__ import annotations` here, unlike the rest of this
project: Dagster's own `@asset`/`@dbt_assets` decorators check the
`context` parameter's annotation against `AssetExecutionContext`
directly at decoration time, and postponed evaluation (PEP 563) turns
that into the string `"AssetExecutionContext"` instead of the real
class, which Dagster rejects - confirmed directly, not assumed, since
the error is otherwise silent until a server actually tries to load
this file.
"""

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from ae_pipeline.ingest import ingest_source
from ae_pipeline.sources import ALL_SOURCES
from dagster import (
    AssetCheckEvaluation,
    AssetCheckResult,
    AssetExecutionContext,
    AssetKey,
    AssetMaterialization,
    AssetObservation,
    AssetsDefinition,
    Backoff,
    Jitter,
    Output,
    RetryPolicy,
    asset,
)
from dagster_dbt import DagsterDbtTranslator, DbtCliResource, DbtProject, dbt_assets

TRANSFORM_DIR = Path(__file__).parent.parent.parent / "transform"

dbt_project = DbtProject(project_dir=TRANSFORM_DIR)
# A no-op outside `dagster dev`: dagster-webserver and dagster-daemon
# each run `dbt deps` and `dbt parse` themselves at container startup
# (see orchestration's docker-compose command), since production
# shouldn't regenerate the manifest from inside the long-running
# server process on every code location reload.
dbt_project.prepare_if_dev()

# Retries at the Dagster level are a different safety net from the
# CKANClient's own HTTP retry/backoff (ingestion/ae_pipeline/config.py):
# that one handles a single flaky request; this one handles the whole
# asset failing outright (the warehouse briefly unreachable, a
# reconciliation error from a bad batch worth trying once more), which
# is a run-level concern, not an HTTP-level one.
INGESTION_RETRY_POLICY = RetryPolicy(
    max_retries=3, delay=30, backoff=Backoff.EXPONENTIAL, jitter=Jitter.PLUS_MINUS
)


def _build_ingestion_asset(source_name: str) -> AssetsDefinition:
    @asset(
        key=AssetKey(["raw", source_name]),
        group_name="ingestion",
        retry_policy=INGESTION_RETRY_POLICY,
        compute_kind="python",
    )
    def _ingestion_asset(context: AssetExecutionContext) -> None:
        ingest_source(source_name)
        context.log.info(f"{source_name}: ingested, see audit.pipeline_runs for row counts")

    return _ingestion_asset


ingestion_assets = [_build_ingestion_asset(name) for name in ALL_SOURCES]

DbtStreamEvent = (
    Output[Any] | AssetMaterialization | AssetObservation | AssetCheckResult | AssetCheckEvaluation
)


class _TransformGroupDbtTranslator(DagsterDbtTranslator):
    # dagster-dbt's own default group name is "default" for every model
    # with no explicit dbt group config - meaningless next to the
    # ingestion assets' "ingestion" group. "transform" names what this
    # half of the graph actually is, so the asset graph reads
    # ingestion -> transform, the same two words the rest of this
    # project already uses for these two layers.
    def get_group_name(self, dbt_resource_props: Mapping[str, Any]) -> str | None:
        return "transform"


@dbt_assets(
    manifest=dbt_project.manifest_path,
    project=dbt_project,
    dagster_dbt_translator=_TransformGroupDbtTranslator(),
)
def dbt_models(context: AssetExecutionContext, dbt: DbtCliResource) -> Iterator[DbtStreamEvent]:
    # dbt's own data tests surface as Dagster asset checks automatically
    # (DagsterDbtTranslatorSettings.enable_asset_checks defaults to
    # True) - no separate wiring needed to get
    # assert_transformation_reconciliation_per_week and the rest showing
    # up as checks rather than being silently swallowed into the model's
    # own materialization result.
    yield from dbt.cli(["build"], context=context).stream()
