# 0009: Year-on-year comparison is 364 days earlier, not the same ISO week number

## Status

Accepted.

## Context

`mart_trends` needs a year-on-year comparison: this week's figures against
"the same week last year". There are two common ways to define that:

1. **Same ISO week number, year minus 1.** ISO week 10 of 2026 compares to
   ISO week 10 of 2025.
2. **364 days earlier** (52 weeks x 7 days). Whatever `week_ending` is
   exactly 364 days before the current one.

Checked against the real data first, not decided in the abstract:

- Every `week_ending` in `raw.ae_weekly`, across the whole history, is a
  Sunday, and every consecutive pair is exactly 7 days apart (615 gaps of
  7 days, zero of any other size, across 616 distinct weeks). The series
  has no gaps at the whole-dataset level.
- At board level (`marts.mart_board_weekly`), every one of the 14 boards
  has exactly 616 weeks - the same 616-week series, with no board missing
  any week. (A particular *site* can have gaps around opening or closing;
  a *board* never does, because boards don't close.)
- ISO years with 53 weeks are not a hypothetical edge case for this data:
  `extract(isoyear from week_ending)` shows 2020 has 53 distinct weeks in
  this dataset (every other full year has 52).

That last point is what breaks option 1. ISO week numbering exists so
that week 1 always starts within the first few days of January; years
with 53 weeks are how it absorbs the fact that 365 (or 366) days isn't an
exact multiple of 7. That means the calendar date range covered by "ISO
week N" shifts by a week across any year boundary where one side was a
53-week year. Matching "ISO week 23 of 2021" to "ISO week 23 of 2020"
does not reliably mean "52 weeks apart" - across that specific boundary
it can be off by 7 days, and the only way to know is to check, every
time, whether the earlier year had 53 weeks. That check and correction is
exactly the "53-week years handled" problem, and it only exists because
option 1 ties the comparison to a label (the week number) instead of to
the data's own spacing.

## Decision

Year-on-year is 364 days earlier, computed as the value 52 rows back in a
weekly series ordered by `week_ending`, partitioned by whatever grain
`mart_trends` reports at (board, for example):

```sql
lag(metric, 52) over (partition by board_key order by week_ending) as metric_prior_year
```

`lag(..., 52)` and "364 days earlier" are the same thing here specifically
*because* the series has no gaps at board grain (confirmed above) - if it
ever did, `lag` by row count and `dateadd` by day count would stop
agreeing, and `dateadd('day', -364, week_ending)` against a self-join
would be the version to fall back to, accepting that a gap means no
year-on-year comparison for that week (a null, not a wrong answer) rather
than silently comparing to the wrong week.

## Consequences

- 53-week years need no special handling, because the comparison was
  never built from week numbers in the first place. There is nothing to
  detect or correct for.
- The very first 52 weeks of the series (and the first 52 weeks after any
  future gap) have no year-on-year comparison (`lag` returns null) - this
  is correct and should be shown as "not yet available", not backfilled
  or hidden.
- A reader coming from "same ISO week" intuition (common in BI tools)
  should be told explicitly, in the mart's description, that this is a
  364-day lookback, not an ISO week match, so a side-by-side with a tool
  using the other definition doesn't look like a bug.
