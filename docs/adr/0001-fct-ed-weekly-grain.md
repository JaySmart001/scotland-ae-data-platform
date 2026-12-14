# ADR 0001: fct_ed_weekly stores atomic AttendanceCategory rows, not "All"

## Context

The Weekly A&E Activity and Waiting Times resource (CKAN `a5f7ca94-c810-41b5-a7c9-25c18d43e5a4`) has an `AttendanceCategory` column. `exploration/01_natural_key_check.py`, run against the full CSV download (43,814 rows, week ending 2015-02-22 to 2026-11-29), found three distinct values:

- `Unplanned`: present for the whole history.
- `All`: present for the whole history.
- `New planned`: present only from week ending 2020-11-08 onwards.

For every one of the 18,478 site-weeks that have more than one category present, `All` exactly equals the sum of the other categories present at that site-week (`Unplanned` alone before 2020-11-08, `Unplanned + New planned` from then on), with zero exceptions. `All` is a total row, not a peer category.

If a fact table stored all three category rows at grain (site, week, category) and a query summed `NumberOfAttendancesEpisode` across the category dimension without excluding `All`, every total would be double counted (or tripled, where `New planned` is also present).

## Decision

`fct_ed_weekly`'s grain is (site, week ending, attendance category). The fact stores only the `Unplanned` and `New planned` rows. `All` is not loaded into the fact; it is used as a reconciliation check against `stg_ae_weekly` instead (a singular test: the sum of `Unplanned` and `New planned` in the fact must equal the `All` row in staging, per site-week). Marts that need a total derive it by summing the fact's categories, never by reading a stored subtotal.

A `dim_attendance_category` dimension is added, with one row per loaded category (`Unplanned`, `New planned`). `AttendanceCategory` also gets an `accepted_values` test in staging for all three source values (`All`, `Unplanned`, `New planned`) with severity `error`: if PHS adds a fourth category, the totals logic in this ADR needs re-checking before the pipeline should be trusted again, so it should stop rather than carry on quietly.

The dashboard and README should note that attendance totals are continuous across 2020-11-08, but the planned/unplanned breakdown only exists from that date.

## Alternatives considered

**Keep only `All`, drop `Unplanned` and `New planned` in staging.** Simpler, and matches the headline "attendances" and "share within 4 hours" metrics the dashboard needs most. Rejected because it throws away the planned/unplanned breakdown for no reason (rebuilding it later would mean re-deriving data PHS already publishes), and it stores a subtotal as if it were the grain, which is the opposite of the Kimball rule to model at the lowest available grain and derive totals. This option is still defensible and simpler to implement; it was not chosen because the project is meant to demonstrate the stronger pattern.

**Store all three rows and rely on query-time filtering.** Rejected because it relies on every future query author remembering to filter out `All`; a forgotten filter is a silent double-count that no test would catch, since `unique` and `not_null` tests would still pass.

## Consequences

- Every mart that sums attendances is correct by construction, because there is nothing to double count in the fact.
- `raw.ae_weekly` still keeps all three categories, since raw means "as received." The exclusion of `All` happens in staging/the fact build, not at ingestion. See [ADR 0002](0002-ae-weekly-natural-key.md) for how raw's unique key relates to the fact's key.
- The component reconciliation test is a genuine data quality signal: if it ever fails, either the fact build dropped or duplicated a row, or PHS's own `All` row has stopped being a clean total, both worth knowing about.
- Any mart built before 2020-11-08 only has one component (`Unplanned`) to sum; this is expected, not a bug, and should be documented on the dashboard rather than hidden.
