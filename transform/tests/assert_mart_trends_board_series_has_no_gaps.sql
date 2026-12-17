-- Every row-based window in mart_trends (wow_change_* via lag(1), the
-- rolling 4- and 13-week sums via ROWS BETWEEN, and the year-on-year
-- figures via lag(52) - see ADR 0009) counts rows, not days. They are
-- only correct because each board's series has no missing week. If a
-- board-week ever goes missing (quarantine, a PHS withdrawal - see
-- BUILD_SPEC.md's "raw never deletes" limitation), every rolling and
-- year-on-year figure after the gap silently shifts onto the wrong
-- week, with nothing else failing to say so. This is that check: every
-- week_ending, except each board's very first (where there is no prior
-- week to compare to - gap_days is null, excluded below, not a gap),
-- must be exactly 7 days after the one before it.
with previous_weeks as (
    select
        board_key,
        week_ending,
        lag(week_ending, 1) over (
            partition by board_key order by week_ending
        ) as previous_week_ending
    from {{ ref('mart_trends') }}
),

gaps as (
    select
        board_key,
        week_ending,
        {{ dbt.datediff('previous_week_ending', 'week_ending', 'day') }} as gap_days  -- noqa: LT05
    from previous_weeks
)

select
    board_key,
    week_ending,
    gap_days
from gaps
where
    gap_days is not null
    and gap_days != 7
