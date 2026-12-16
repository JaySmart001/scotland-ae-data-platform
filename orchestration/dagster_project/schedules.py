"""The whole platform, scheduled: one job covering every asset (both
groups of ingestion assets and the full dbt project), run weekly. One
job rather than two (ingest, then dbt, separately scheduled) because the
dependency graph already encodes that order - a dbt model keyed to a
source only runs after that source's ingestion asset finishes - so
splitting the schedule in two would just be two schedules racing each
other, not a guarantee of the right order.
"""

from __future__ import annotations

from dagster import AssetSelection, DefaultScheduleStatus, ScheduleDefinition, define_asset_job

all_assets_job = define_asset_job(name="all_assets_job", selection=AssetSelection.all())

weekly_schedule = ScheduleDefinition(
    name="weekly_pipeline",
    job=all_assets_job,
    # PHS publishes Tuesdays with a 9-day lag (see docs/BUILD_SPEC.md's
    # Sources table); Wednesday morning gives that a full day's margin
    # rather than racing the publish itself.
    cron_schedule="0 6 * * 3",
    execution_timezone="Europe/London",
    default_status=DefaultScheduleStatus.RUNNING,
)
