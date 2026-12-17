-- Grain: one row per source, the latest run only (highest id - a
-- bigserial, so this is reliable even if two runs somehow share a
-- started_at timestamp). This exists so reporter can see pipeline health
-- without ever being granted access to the audit schema directly (see
-- infra/postgres/init/03_grants.sql and BUILD_SPEC.md's Observability
-- section) - transformer reads audit, builds this, and reporter reads
-- only this mart.
--
-- Latest run, not latest *successful* run: a source whose latest run
-- failed should show as failed here, not silently fall back to
-- whatever the last successful run was. Hiding a current failure behind
-- old success is exactly the kind of masking ADR 0003's "latest batch
-- per source, not a raw count" rule warns against for rejected_rows,
-- and the same principle applies here. last_successful_run_at and
-- days_since_last_success are carried alongside the latest run's own
-- status precisely so a failing source reads as "failing, last success
-- 9 days ago" on the dashboard, not just "failing" with no sense of how
-- long that's been true.
--
-- is_stuck_running exists for the same reason ADR 0012 rejected treating
-- 'running' as "not failed" for the watermark: a run killed outright
-- (SIGKILL, container stopped, host loses power) never reaches
-- fail_run, so its row stays 'running' forever with no error_message to
-- show. Two hours is several times the slowest observed real run and
-- short enough that a genuinely stuck run gets flagged well before the
-- next week's schedule would otherwise paper over it with a fresh row.
with ranked_runs as (
    select
        source,
        batch_id,
        status,
        started_at,
        finished_at,
        rows_extracted,
        rows_loaded,
        rows_rejected,
        rows_revised,
        error_message,
        row_number() over (partition by source order by id desc) as recency_rank
    from {{ source('audit', 'pipeline_runs') }}
),

latest_run as (
    select
        source,
        batch_id,
        status,
        started_at,
        finished_at,
        rows_extracted,
        rows_loaded,
        rows_rejected,
        rows_revised,
        error_message,
        {{ seconds_between('started_at', 'finished_at') }} as duration_seconds
    from ranked_runs
    where recency_rank = 1
),

last_success as (
    -- Across all history, not just the latest run - a source whose
    -- latest run failed still needs this to say when it last actually
    -- succeeded, which is the whole point of showing it next to status.
    select
        source,
        max(finished_at) as last_successful_run_at
    from {{ source('audit', 'pipeline_runs') }}
    where status = 'succeeded'
    group by source
)

select
    latest_run.source,
    latest_run.batch_id,
    latest_run.status,
    latest_run.started_at,
    latest_run.finished_at,
    latest_run.duration_seconds,
    latest_run.rows_extracted,
    latest_run.rows_loaded,
    latest_run.rows_rejected,
    latest_run.rows_revised,
    latest_run.error_message,
    last_success.last_successful_run_at,
    -- null, not zero, for a source that has never once succeeded - a
    -- real "days since" would otherwise be indistinguishable from "it
    -- succeeded today".
    floor({{ seconds_between('last_success.last_successful_run_at', now_with_time_zone()) }} / 86400)
        as days_since_last_success,
    {{ as_boolean(
        "latest_run.status = 'running' and "
        ~ seconds_between('latest_run.started_at', now_with_time_zone()) ~ " > 7200"
    ) }} as is_stuck_running
from latest_run
left join last_success on latest_run.source = last_success.source
