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
-- and the same principle applies here.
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
)

select
    source,
    batch_id,
    status,
    started_at,
    finished_at,
    extract(epoch from (finished_at - started_at)) as duration_seconds,
    rows_extracted,
    rows_loaded,
    rows_rejected,
    rows_revised,
    error_message
from ranked_runs
where recency_rank = 1
