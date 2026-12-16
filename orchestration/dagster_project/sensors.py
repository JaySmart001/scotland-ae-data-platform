"""Alerting for Version 1 is a clearly logged failure, not a paging
integration - a real Slack or email webhook is a Version 2 item (see
docs/BUILD_SPEC.md), and a logged alert here is the thing to replace
with one later, not a placeholder standing in for nothing.

No `from __future__ import annotations` - see assets.py's docstring,
same reason: Dagster checks the `context` parameter's annotation
directly, and postponed evaluation breaks that check.
"""

from dagster import DefaultSensorStatus, RunFailureSensorContext, run_failure_sensor


@run_failure_sensor(default_status=DefaultSensorStatus.RUNNING)
def pipeline_failure_sensor(context: RunFailureSensorContext) -> None:
    step = context.failure_event.step_key or "unknown step"
    context.log.error(
        f"Run {context.dagster_run.run_id} failed in job "
        f"'{context.dagster_run.job_name}' at step '{step}': "
        f"{context.failure_event.message}"
    )
