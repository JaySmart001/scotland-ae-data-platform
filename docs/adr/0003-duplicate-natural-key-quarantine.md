# ADR 0003: Quarantine duplicate natural keys as a generic batch rule

## Context

Testing the natural key `(WeekEndingDate, TreatmentLocation, AttendanceCategory)` against the full `ae_weekly` download left exactly one colliding pair: `TreatmentLocation` `G405H`, week ending 2015-05-03, which has two rows for both the `All` and `Unplanned` categories (four rows in total, all other columns identical):

| AttendanceCategory | NumberOfAttendancesEpisode |
|---|---|
| All | 221 |
| All | 643 |
| Unplanned | 221 |
| Unplanned | 643 |

Verified facts gathered before writing this ADR:

- **Site identity**: `G405H` is "Queen Elizabeth University Hospital", 1345 Govan Road, Glasgow, health board `S08000031`, per the PHS "Current NHS Hospitals in Scotland" lookup (CKAN package `hospital-codes`, resource `c698f450-eeed-41a0-88f7-c1e40a568acc`). The `HBT` value on both colliding rows (`S08000031`) matches the lookup's `HealthBoard` for this code, so this is not two different boards claiming the same site that week.
- **Site transition, confirmed by PHS's own data**: the "NHS Scotland Accident & Emergency Sites" lookup (CKAN package `nhs-scotland-accident-emergency-sites`, resource `1a4e3f48-3d9b-4769-80e9-3ef6d27852fe`) gives this `Comments` field for `G405H`: *"Until 02 May 2015 08:00hrs Southern General Hospital when Queen Elizabeth University Hospital opened and Southern General Hospital closed. Re-named from Southern General University Hospital to Queen Elizabeth University Hospital on 03 July 2015."* The anomalous week ends 2015-05-03, the day after this site transition. This is a confirmed source fact, not an inference: see [ADR 0005](0005-site-and-board-lookup-sources.md).
- **Neighbouring weeks**: `G405H`'s `All`-category attendances for the 8 weeks either side of 2015-05-03 range from 834 to 1,743 (rising week on week through May and June 2015). The two colliding values sum to 221 + 643 = 864, which sits inside that range — consistent with the two rows being the old site (Southern General) and the new site (Queen Elizabeth University Hospital) both reporting under the `G405H` code for the transition week, though PHS's data does not itself label which row is which.
- No other `TreatmentLocation` or week in the full download has this issue.

## Decision

Validation detects any natural key that appears more than once within a single batch and quarantines **all** copies of that key (not just the extras) to `raw.rejected_rows`, with reason `duplicate_natural_key`, before the upsert runs. This is a generic, batch-level rule applied to every source, not a `G405H`-specific check, so it also catches any future occurrence at any other site or week.

This check must run before the upsert, not be left for Postgres to catch. An `INSERT ... ON CONFLICT (<key>) DO UPDATE` statement that contains two rows with the same conflict key fails the whole statement with `ON CONFLICT DO UPDATE command cannot affect row a second time` — so an undetected duplicate is a crashed batch, not a silent overwrite.

The no-gaps singular test for the weekly series (one row per site per week) excludes site-weeks that have quarantined rows for that reason, rather than treating the resulting gap as a test failure. The gap is visible in `raw.rejected_rows` and the audit table instead.

## Alternatives considered

**Sum the duplicate rows automatically before loading, now that the cause is confirmed.** Rejected even with the confirmed site-transition cause. A "sum same-key duplicates" rule would be correct here by chance, but it is not a safe general rule: if PHS ever republishes the same row twice (a genuine data error, not a site transition), summing would silently double that week's attendances. Quarantine is the safe default regardless of whether a specific case turns out to have an innocent explanation; it also keeps `load.py` ignorant of site history, which belongs in `dim_site`, not in the upsert.

**Keep one row arbitrarily (for example, the first one seen).** Rejected: no principled way to choose, and it discards real attendance data without a flag that anything was dropped.

**Write a `G405H`-specific rule.** Rejected: fragile, doesn't generalise to the next incident, and the spec explicitly asks for a generic quarantine mechanism rather than site-specific code.

## Consequences

- One real site-week (`G405H`, 2015-05-03) is missing from `fct_ed_weekly` until investigated further. It is visible in `raw.rejected_rows` with a clear reason, and excluded from the no-gaps test rather than failing it.
- If PHS's own data dictionary or a later resource revision clarifies what the two rows represent, the quarantined rows can be manually resolved and reloaded; the quarantine does not need to be permanent.
- The same rule protects every other source loaded through the same `load.py` path without extra code.
- **`raw.rejected_rows` is append-only, per batch, not deduplicated.** The same `G405H` rows get quarantined again every time `ae_weekly` reloads (the upsert's "unchanged rows are never rewritten" rule applies to `raw.ae_weekly`, not to `rejected_rows`, which has no unique constraint and no upsert - every run's rejects are a fresh set of inserts). A source that reruns weekly will have four new `G405H` rows in `rejected_rows` every week indefinitely. Anything downstream that reads `rejected_rows` - the no-gaps test's exclusion list, a future pipeline health page - must filter to the latest `batch_id` per source, or to `DISTINCT` natural keys, not a raw row count, or it will overstate how many rows are actually affected.
