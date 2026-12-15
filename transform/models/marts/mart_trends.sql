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
-- assert_mart_trends_board_series_has_no_gaps and
-- assert_prior_year_week_ending_is_364_days_earlier (transform/tests/)
-- make that assumption checkable instead of just asserted in this
-- comment - if a gap is ever introduced, those tests fail rather than
-- every rolling and year-on-year figure after it silently shifting
-- onto the wrong week.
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

windows as (
    select
        base.*,

        -- Week-on-week: this week minus the week immediately before it.
        -- lag(x, 1) is null on each board's first row by itself - no
        -- separate guard needed the way the rolling sums below need one.
        base.attendances - lag(base.attendances, 1) over (
            partition by base.board_key order by base.week_ending
        ) as wow_change_attendances,
        base.share_within_4_hours - lag(base.share_within_4_hours, 1) over (
            partition by base.board_key order by base.week_ending
        ) as wow_change_share_within_4_hours,

        -- Rolling 4- and 13-week sums, plus how many rows actually fed
        -- each one: ROWS BETWEEN N PRECEDING AND CURRENT ROW still
        -- returns a (partial) sum for a board's first N-1 rows, using
        -- however few rows exist rather than erroring or returning
        -- null - it would otherwise look like a genuine 4- or 13-week
        -- figure when it's actually a 1-, 2- or 3-week one. The row
        -- count is what the final select below uses to null those out.
        sum(base.attendances) over (
            partition by base.board_key order by base.week_ending
            rows between 3 preceding and current row
        ) as raw_rolling_4w_attendances,
        sum(base.within_4_hours) over (
            partition by base.board_key order by base.week_ending
            rows between 3 preceding and current row
        ) as raw_rolling_4w_within_4_hours,
        count(*) over (
            partition by base.board_key order by base.week_ending
            rows between 3 preceding and current row
        ) as rolling_4w_row_count,
        sum(base.attendances) over (
            partition by base.board_key order by base.week_ending
            rows between 12 preceding and current row
        ) as raw_rolling_13w_attendances,
        sum(base.within_4_hours) over (
            partition by base.board_key order by base.week_ending
            rows between 12 preceding and current row
        ) as raw_rolling_13w_within_4_hours,
        count(*) over (
            partition by base.board_key order by base.week_ending
            rows between 12 preceding and current row
        ) as rolling_13w_row_count,

        -- Year-on-year: 52 rows back, per ADR 0009 (364 days earlier,
        -- not the same ISO week number). prior_year_week_ending is the
        -- same lag that drives the metric comparisons below, exposed
        -- so the 364-day claim is a column that can be tested, not
        -- just an assumption behind attendances_prior_year.
        lag(base.attendances, 52) over (
            partition by base.board_key order by base.week_ending
        ) as attendances_prior_year,
        lag(base.share_within_4_hours, 52) over (
            partition by base.board_key order by base.week_ending
        ) as share_within_4_hours_prior_year,
        lag(base.week_ending, 52) over (
            partition by base.board_key order by base.week_ending
        ) as prior_year_week_ending,

        -- Board comparison: ranked across boards within the same week,
        -- not across time.
        rank() over (
            partition by base.week_ending order by base.share_within_4_hours desc
        ) as rank_by_share_within_4_hours
    from base
)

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
    share_within_4_hours,
    wow_change_attendances,
    wow_change_share_within_4_hours,

    -- Null, not a partial window, until a full 4 or 13 rows exist.
    case when rolling_4w_row_count = 4 then raw_rolling_4w_attendances end
        as rolling_4w_attendances,
    case when rolling_4w_row_count = 4 then raw_rolling_4w_within_4_hours end
        as rolling_4w_within_4_hours,
    case
        when rolling_4w_row_count = 4
            then {{ safe_percentage('raw_rolling_4w_within_4_hours', 'raw_rolling_4w_attendances') }}
    end as rolling_4w_share_within_4_hours,

    case when rolling_13w_row_count = 13 then raw_rolling_13w_attendances end
        as rolling_13w_attendances,
    case when rolling_13w_row_count = 13 then raw_rolling_13w_within_4_hours end
        as rolling_13w_within_4_hours,
    case
        when rolling_13w_row_count = 13
            then {{ safe_percentage('raw_rolling_13w_within_4_hours', 'raw_rolling_13w_attendances') }}
    end as rolling_13w_share_within_4_hours,

    attendances_prior_year,
    attendances - attendances_prior_year as yoy_change_attendances,
    share_within_4_hours_prior_year,
    share_within_4_hours - share_within_4_hours_prior_year as yoy_change_share_within_4_hours,
    prior_year_week_ending,

    rank_by_share_within_4_hours
from windows
