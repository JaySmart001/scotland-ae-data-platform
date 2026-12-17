{{
    config(
        materialized='incremental',
        unique_key=['week_ending', 'treatment_location', 'attendance_category'],
        incremental_strategy='merge'
    )
}}

-- Grain: one row per (site, week ending, attendance category), matching
-- the confirmed natural key (ADR 0002). 'All' is excluded - it is a
-- total of 'Unplanned' and 'New planned', not a peer (ADR 0001); totals
-- are derived by summing this fact's categories, never stored here.
--
-- Incremental, driven by _updated_at: a PHS revision to any week, of
-- any age, is picked up because stg_ae_weekly's _updated_at moves for
-- it. The last incremental_lookback_weeks weeks (dbt_project.yml var)
-- are reprocessed every run regardless, as a safety net against any
-- _updated_at bookkeeping gap - not because revisions are expected only
-- there.

-- lookback_cutoff computed once here, not inline in source's WHERE
-- clause, so the dbt.dateadd call doesn't push that line past sqlfluff's
-- line-length limit - also means the cutoff is read, not recomputed,
-- wherever source below references it.
--
-- A linter driven by a real dbt compile only ever renders and checks
-- whichever branch is_incremental() selects for the current state of
-- the warehouse - it cannot see or fix the other branch in the same
-- run. Both branches below are kept at the same indent by hand for
-- that reason, matching whatever the tool reports as correct for the
-- branch it can currently see, rather than by running its auto-fixer
-- repeatedly and having it only ever touch one side.
with max_loaded as (
    {% if is_incremental() %}
        select
            max(_updated_at) as max_updated_at,
            max(week_ending) as max_week_ending,
            {{ dbt.dateadd('week', -var('incremental_lookback_weeks'), 'max(week_ending)') }}  -- noqa: LT05
                as lookback_cutoff
        from {{ this }}
    {% else %}
        select
            cast(null as {{ dbt.type_timestamp() }}) as max_updated_at,
            cast(null as date) as max_week_ending,
            cast(null as date) as lookback_cutoff
    {% endif %}
),

source as (
    select stg.*
    from {{ ref('stg_ae_weekly') }} as stg
    cross join max_loaded
    where
        stg.attendance_category != 'All'
        {% if is_incremental() %}
            and (
                max_loaded.max_updated_at is null
                or stg._updated_at > max_loaded.max_updated_at
                or stg.week_ending >= max_loaded.lookback_cutoff
            )
        {% endif %}
)

select
    {{ dbt_utils.generate_surrogate_key(['week_ending']) }} as date_key,
    {{ dbt_utils.generate_surrogate_key(['treatment_location']) }} as site_key,
    {{ dbt_utils.generate_surrogate_key(['health_board']) }} as board_key,
    {{ dbt_utils.generate_surrogate_key(['attendance_category']) }} as attendance_category_key,
    week_ending,
    treatment_location,
    attendance_category,
    number_of_attendances,
    number_within_4_hours,
    number_over_4_hours,
    number_over_8_hours,
    number_over_12_hours,
    _updated_at
from source
