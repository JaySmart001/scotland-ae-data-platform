-- Grain: one row per (board, week ending), built on mart_board_weekly.
-- Every window function here is partitioned by board_key and ordered by
-- week_ending (ascending, so lag looks backwards), except the per-week
-- board ranking, which is partitioned by week_ending instead.
--
-- Rolling and year-on-year windows rely on mart_board_weekly having no
-- gaps at board grain (every board has the same 616 weeks - confirmed
-- against real data, see ADR 0009): lag(metric, 52) is only the same
-- thing as "364 days earlier" because there is no missing week to shift
-- the row-count offset away from the day-count one.
with base as (
    select
        board_key,
        board_code,
        board_name,
        week_ending,
        attendances,
        within_4_hours,
        over_4_hours,
        over_8_hours,
        over_12_hours,
        share_within_4_hours
    from {{ ref('mart_board_weekly') }}
),

with_trends as (
    select
        base.*,

        -- Week-on-week: this week minus the week immediately before it.
        attendances - lag(attendances, 1) over (
            partition by board_key order by week_ending
        ) as wow_change_attendances,
        share_within_4_hours - lag(share_within_4_hours, 1) over (
            partition by board_key order by week_ending
        ) as wow_change_share_within_4_hours,

        -- Rolling 4- and 13-week counts, and shares computed from those
        -- rolling counts - never an average of weekly percentages, for
        -- the same non-additive-measures reason stg_ae_weekly drops the
        -- Percentage* columns in the first place.
        sum(attendances) over (
            partition by board_key order by week_ending
            rows between 3 preceding and current row
        ) as rolling_4w_attendances,
        sum(within_4_hours) over (
            partition by board_key order by week_ending
            rows between 3 preceding and current row
        ) as rolling_4w_within_4_hours,
        sum(attendances) over (
            partition by board_key order by week_ending
            rows between 12 preceding and current row
        ) as rolling_13w_attendances,
        sum(within_4_hours) over (
            partition by board_key order by week_ending
            rows between 12 preceding and current row
        ) as rolling_13w_within_4_hours,

        -- Year-on-year: 52 rows back, per ADR 0009 (364 days earlier, not
        -- the same ISO week number - 2020 really did have 53 ISO weeks
        -- in this data, which breaks week-number matching, not row-count
        -- matching).
        lag(attendances, 52) over (
            partition by board_key order by week_ending
        ) as attendances_prior_year,
        lag(share_within_4_hours, 52) over (
            partition by board_key order by week_ending
        ) as share_within_4_hours_prior_year,

        -- Board comparison: ranked across boards within the same week,
        -- not across time.
        rank() over (
            partition by week_ending order by share_within_4_hours desc
        ) as rank_by_share_within_4_hours
    from base
)

select
    *,
    {{ safe_percentage('rolling_4w_within_4_hours', 'rolling_4w_attendances') }} as rolling_4w_share_within_4_hours,
    {{ safe_percentage('rolling_13w_within_4_hours', 'rolling_13w_attendances') }} as rolling_13w_share_within_4_hours,
    attendances - attendances_prior_year as yoy_change_attendances,
    share_within_4_hours - share_within_4_hours_prior_year as yoy_change_share_within_4_hours
from with_trends
