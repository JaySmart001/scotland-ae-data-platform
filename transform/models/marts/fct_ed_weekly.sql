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

with max_loaded as (
    {% if is_incremental() %}
    select
        max(_updated_at) as max_updated_at,
        max(week_ending) as max_week_ending
    from {{ this }}
    {% else %}
        select
            cast(null as timestamp) as max_updated_at,
            cast(null as date) as max_week_ending
    {% endif %}
),

source as (
    select stg.*
    from {{ ref('stg_ae_weekly') }} as stg
    cross join max_loaded
    where stg.attendance_category != 'All'
    {% if is_incremental() %}
    and (
        max_loaded.max_updated_at is null
        or stg._updated_at > max_loaded.max_updated_at
        or stg.week_ending >= {{ dbt.dateadd('week', -var('incremental_lookback_weeks'), 'max_loaded.max_week_ending') }}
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
