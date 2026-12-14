# ADR 0002: Natural key for ae_weekly excludes DepartmentType

## Context

`exploration/01_natural_key_check.py` tested four candidate natural keys against the full CSV download (43,814 rows) using `GROUP BY ... HAVING COUNT(*) > 1`:

| Candidate key | Duplicate groups |
|---|---|
| `(WeekEndingDate, TreatmentLocation)` | 18,478 |
| `(WeekEndingDate, TreatmentLocation, AttendanceCategory)` | 2 |
| `(WeekEndingDate, TreatmentLocation, DepartmentType)` | 18,478 |
| `(WeekEndingDate, TreatmentLocation, DepartmentType, AttendanceCategory)` | 2 |

Adding `DepartmentType` to a key that already has `AttendanceCategory` changes nothing: the duplicate count stays at 2 (the known `G405H` exception, see [ADR 0003](0003-duplicate-natural-key-quarantine.md)) either way. Separately, a check for whether any `TreatmentLocation` has ever had more than one `DepartmentType` value found none: every site has exactly one `DepartmentType` across the entire 2015-2026 history in this download.

## Decision

The natural key for `ae_weekly` is `(WeekEndingDate, TreatmentLocation, AttendanceCategory)`. `DepartmentType` is excluded from the key, even though it is a column in the source data.

`raw.ae_weekly`'s unique constraint and `ON CONFLICT` target use this three-column key, including the `All` category rows (raw means "as received," so all three `AttendanceCategory` values are loaded to raw; see [ADR 0001](0001-fct-ed-weekly-grain.md)). `fct_ed_weekly`'s key is the same three columns, minus the `All` rows per the fact's grain decision.

## Alternatives considered

**Include `DepartmentType` for "defensive completeness."** Rejected. A natural key should be the smallest set of columns that is actually unique; a column that does not discriminate between rows adds no protection and does add risk. If PHS ever reclassified a site's `DepartmentType` in a revision (for example a site changing from "Type 1" to "Type 3"), a key that includes `DepartmentType` would treat the reclassified row as a brand new key. The upsert's `ON CONFLICT` would then not match the existing row, and would `INSERT` a second row for what is actually the same site-week, instead of updating the original, i.e. it would create exactly the duplicate the key is meant to prevent. A key without `DepartmentType` has no such risk, because `DepartmentType` isn't part of what identifies a row.

## Consequences

- `raw.ae_weekly`'s unique index is on three columns, which also serves as the lookup index.
- If `DepartmentType` is still wanted on the fact (for filtering or display), it is carried through as an attribute column, not a key column.
- Any future column found to vary within a candidate key (the way `AttendanceCategory` did) should be tested the same way, with the full `GROUP BY ... HAVING COUNT(*) > 1` check on a full download, before being ruled in or out.
