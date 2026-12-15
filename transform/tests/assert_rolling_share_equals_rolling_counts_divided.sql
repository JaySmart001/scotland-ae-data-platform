-- Hand-checked example, not a re-derivation of the same formula: proves
-- mart_trends.rolling_4w_share_within_4_hours is the rolling counts
-- divided, not an average of the four weekly percentages, by showing
-- those two methods give genuinely different numbers for a real board
-- and week.
--
-- NHS Greater Glasgow and Clyde (S08000015), the four weeks up to and
-- including 2015-06-07, read from mart_board_weekly:
--
--   week_ending  attendances  within_4_hours  share_within_4_hours
--   2015-05-17   2279         1952            85.7
--   2015-05-24   2386         2099            88.0
--   2015-05-31   2297         2130            92.7
--   2015-06-07   2178         1956            89.8
--
-- Rolling counts divided (correct): sum(within_4_hours) / sum(attendances)
--   = (1952 + 2099 + 2130 + 1956) / (2279 + 2386 + 2297 + 2178)
--   = 8137 / 9140 = 89.0082...% -> rounds to 89.0
--
-- Average of the weekly percentages (the mistake this rule exists to
-- avoid): (85.7 + 88.0 + 92.7 + 89.8) / 4 = 89.05% -> rounds to 89.1.
--
-- Those are different numbers (89.0 vs 89.1) precisely because weekly
-- attendance volumes vary - an unweighted average treats a slow week
-- and a busy week as equally important, counts-divided does not. This
-- test fails if mart_trends ever drifts from 89.0 toward 89.1, which is
-- exactly the bug an average-of-percentages implementation would cause.
--
-- full outer join against a single-row "expected" CTE, not a plain
-- filter: if the board/week ever stopped existing in mart_trends (a
-- rename, a grain change, a row deleted), a plain
-- "where ... and share != 89.0" would see zero rows and pass, even
-- though the thing being checked no longer exists to check at all -
-- the same silent-pass trap the other reconciliation tests were fixed
-- for. This way, a missing row is also a failure (actual.* is null,
-- which is distinct from the expected value).
with expected as (
    select 89.0 as expected_share
),

actual as (
    select rolling_4w_share_within_4_hours as actual_share
    from {{ ref('mart_trends') }}
    where board_code = 'S08000015'
      and week_ending = '2015-06-07'
)

select
    expected.expected_share,
    actual.actual_share
from expected
full outer join actual on true
where actual.actual_share is distinct from expected.expected_share
