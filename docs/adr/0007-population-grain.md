# ADR 0007: fct_board_population excludes the Scotland and All-sex total rows

## Context

`exploration/02_population_check.py`, run against the full Health Board (2019) Population Estimates lookup (resource `27a72cc8-d6d8-430c-8b4f-3109a9ceadb1`, 2,025 rows, 1981-2025), found the same "a total stored as if it were a peer row" pattern as `AttendanceCategory` in `ae_weekly` (ADR 0001) - doubled across two dimensions:

- **Geography**: `HB` has 15 distinct values - the 14 real health boards, plus `S92000003` ("Scotland"). For every `(Year, Sex)` combination, the 14 boards' `AllAges` sum exactly equals the Scotland row's `AllAges` (135 combinations checked, 135 matches, zero exceptions).
- **Sex**: `Sex` has 3 distinct values - `Male`, `Female`, `All`. For every `(Year, HB)` combination, `Male + Female` exactly equals `All` (675 combinations checked, 675 matches, zero exceptions).
- The natural key is `(Year, HB, Sex)` - `(Year, HB)` alone has 675 duplicate groups, one per `Sex` value, confirming `Sex` is part of the key, not a filter.
- Unlike `ae_weekly`, this resource has explicit qualifier columns, and they mark exactly this: `HBQF='d'` on every row where `HB='S92000003'` and nowhere else; `SexQF='d'` on every row where `Sex='All'` and nowhere else. ("d" most likely stands for "derived.") This is a stronger signal than `ae_weekly`'s case, where the "All equals the sum" finding had to be established purely by arithmetic - here the source labels the derived rows itself.

## Decision

`fct_board_population`'s grain is one row per real health board per year: `HB != 'S92000003' AND Sex == 'All'`. The `Sex='All'` filter keeps the attendances-per-100,000 calculation this project needs (no sex breakdown anywhere in `ae_weekly`) without discarding information the raw data doesn't actually give for free - `Male`/`Female` rows are themselves just a breakdown of `All`, not extra detail worth modelling here when nothing downstream uses it. Both `HB='S92000003'` and `Sex` in `{'Male', 'Female'}` rows are excluded from the fact; the Scotland-wide total, if a mart ever needs it, is a `SUM()` over the loaded boards at query time, derived the same way `ae_weekly`'s totals are (ADR 0001), not stored.

`raw.population` (or whatever the raw table ends up named) keeps every row, as received, per the "raw means as received" principle established in ADR 0001 and ADR 0002 - the grain decision applies at the fact build, not at ingestion.

## Relationship to ADR 0001

Side by side, these two decisions look inconsistent: `fct_ed_weekly` stores the components (`Unplanned`, `New planned`) and excludes the total (`All`); `fct_board_population` stores the total (`Sex='All'`) and excludes the components (`Male`, `Female`). Same "a total mixed in with its parts" shape, opposite choice of which side to keep.

The rule actually being followed is the same in both cases, and it isn't "always keep the components": it's **never store a total alongside the parts it totals, in the same table** - whichever side of that split matches the grain the fact actually needs.

- `fct_ed_weekly` needs the planned/unplanned breakdown - the spec's dashboard pages and the whole point of tracking `AttendanceCategory` separately from a single attendance count is to see that split. The components are the grain; the total (`All`) is derived from them at query time.
- `fct_board_population` is only ever used as a denominator for attendances-per-100,000, at board-year level. There is no page or calculation anywhere in this project that needs a sex breakdown of population. The grain is board-year, full stop - and PHS's own `Sex='All'` row is already that total, computed and qualifier-flagged (`SexQF='d'`) by the source itself. Deriving it by summing `Male` + `Female` ourselves would just recompute, less directly, a number PHS already publishes.

Put another way: the question to ask for any total-vs-parts split is "what does this fact's grain actually need to answer?", not "which side looks more atomic." Here, that question has two different answers for two different facts, and both still satisfy "never mix a total with its parts in one table."

## Alternatives considered

**Keep the Male/Female breakdown in the fact, in case a future page wants it.** Rejected for now, consistent with "don't scaffold future tasks early": nothing in the current spec's dashboard pages (Scotland overview, board comparison, site drill-down, pipeline health) uses a sex breakdown. If that changes, the fix is widening the fact's key to include `Sex` and filtering `Sex != 'All'`, a small change against data already in `raw`.

**Use the qualifier columns (`HBQF`, `SexQF`) as the filter instead of the `HB`/`Sex` values directly.** Considered, since `HBQF = 'd'` / `SexQF = 'd'` are arguably more "intentional" than hard-coding `'S92000003'` and `'All'`. Not adopted as the primary filter because the values themselves are the natural key and already need to be known for the join to `dim_health_board`; the qualifiers are documented here as corroborating evidence for the decision, and worth a `dbt_expectations` or `accepted_values` test (`HBQF` only ever `''` or `'d'`) rather than the load-time filter itself.

## Consequences

- A singular reconciliation test (parallel to `ae_weekly`'s `All`-vs-components check in ADR 0001): for every year, the sum of `fct_board_population` across boards should equal the `HB='S92000003', Sex='All'` row in staging.
- `dim_health_board`'s rows (14 boards) and `fct_board_population`'s rows (same 14 boards, since `S92000003` is filtered out) should match exactly - a `relationships` test from fact to dimension catches any drift.
- If PHS ever adds a geography between board and Scotland (for example an HSCP-level row) or another `Sex` value, the `accepted_values` test on `HBQF`/`SexQF` (or on `HB`/`Sex` directly) should catch it and stop the pipeline, the same `AttendanceCategory`-adds-a-fourth-value case from ADR 0001.
