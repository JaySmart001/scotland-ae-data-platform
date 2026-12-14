# ADR 0004: Null, never zero, for missing or suppressed values

## Context

PHS statistics commonly suppress small counts for disclosure control, usually marked with a qualifier column (for example a `QF` column) or a blank cell. `exploration/01_natural_key_check.py` checked the full `ae_weekly` download (43,814 rows) for this:

- No column name contains `QF`, `Qualifier` or `Flag`. This resource has no qualifier column.
- Every one of the eight measure columns (`NumberOfAttendancesEpisode`, `NumberWithin4HoursEpisode`, `NumberOver4HoursEpisode`, `PercentageWithin4HoursEpisode`, `NumberOver8HoursEpisode`, `PercentageOver8HoursEpisode`, `NumberOver12HoursEpisode`, `PercentageOver12HoursEpisode`) has zero nulls and zero blank strings across the full history.

So this particular resource does not currently suppress any values. That does not mean the rule is unnecessary: the hospital codes lookup, the health board lookup and the NRS population estimates are all still to be ingested, and PHS does suppress small counts in other published statistics.

## Decision

Validation treats a missing or unparseable measure as `null`, never `0`. A null means "value not provided" (commonly because it was suppressed, or the source genuinely has no figure for that cell); `0` means "the measured count was zero." Conflating the two would make a suppressed small count look identical to a week with no attendances at all, which is a wrong answer to a different question. This rule is recorded as a cross-cutting pydantic validation rule, not re-derived per source.

For `ae_weekly` specifically: there is nothing to suppress today, so no `COALESCE`, no default-to-zero logic, and no special-casing is added for this resource. The rule exists so that the next source which does mark suppressed values (whether with a `QF` column, a blank, or a sentinel string) is handled correctly on day one rather than discovered as a bug later.

## Alternatives considered

**Default missing values to zero.** Rejected: makes "no data" indistinguishable from "zero attendances," which would silently understate totals and corrupt any rolling average or year-on-year comparison that includes a suppressed week.

**Skip this decision since the current resource has no suppression.** Rejected: the spec explicitly names this as one of the required ADRs, and the lookups still to be ingested are more likely to suppress small geographic or demographic counts than a national ED activity feed is.

## Consequences

- `raw.ae_weekly`'s measure columns are nullable, and downstream aggregates (`SUM`, rolling windows) must use null-safe arithmetic that doesn't quietly treat null as zero.
- When a future source does mark suppressed values, the existing pydantic validation path already produces `null`, not `0`, with no extra logic needed for that source.
- Any dashboard page showing per-site or per-category figures should visually distinguish "no data" from "zero," once a source that suppresses values is added.
