"""The code location's single entry point - loaded by both
dagster-webserver and dagster-daemon (orchestration/workspace.yaml
points here), and by `dagster definitions validate` in CI.
"""

from __future__ import annotations

from dagster import Definitions

from dagster_project.assets import dbt_models, ingestion_assets
from dagster_project.resources import dbt_resource
from dagster_project.schedules import weekly_schedule
from dagster_project.sensors import pipeline_failure_sensor

defs = Definitions(
    assets=[*ingestion_assets, dbt_models],
    schedules=[weekly_schedule],
    sensors=[pipeline_failure_sensor],
    resources={"dbt": dbt_resource},
)
