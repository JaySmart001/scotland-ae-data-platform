-- Makes ADR 0009's rule checkable, not just asserted in a comment:
-- prior_year_week_ending (lag(week_ending, 52), the same lag used for
-- every year-on-year figure in mart_trends) must always be exactly 364
-- days before week_ending. It can only drift from that if there's a
-- gap in the board's series somewhere in the 52 rows being looked back
-- over - in which case assert_mart_trends_board_series_has_no_gaps
-- should also be failing, but this test catches the actual consequence
-- (a wrong year-on-year comparison), not just the cause.
select
    board_key,
    week_ending,
    prior_year_week_ending,
    cast({{ dbt.dateadd('day', -364, 'week_ending') }} as date) as expected_prior_year_week_ending
from {{ ref('mart_trends') }}
where
    prior_year_week_ending is not null
    and prior_year_week_ending != cast({{ dbt.dateadd('day', -364, 'week_ending') }} as date)
