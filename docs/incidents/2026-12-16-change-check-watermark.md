# The change-check watermark that never moved for republished resources

## Summary

Ingestion skips a source when CKAN's `last_modified` for it is no newer than the last value already processed. That last value was read from the source's own raw rows (`max(_source_last_modified)`). Those rows only change when their data changes, so when PHS republished a resource with a newer `last_modified` but identical content, the watermark never advanced. Every later run would see the resource as newer, download it, reload it and find nothing to change, instead of skipping. The fix moved the watermark into `audit.pipeline_runs`. While fixing it, a second gap turned up: the success record was committed separately from the load.

## Impact

- No data was lost or corrupted. The upsert is idempotent, so the repeated reloads wrote nothing.
- For a resource republished without content changes, the skip logic stopped working. That means a full download and reload on every scheduled run, and audit rows showing a load where a skip was the honest answer.
- Whether this actually happened to a PHS resource while the bug was on `main` wasn't checked against the audit history. It's possible, not confirmed. The lookups are the most likely candidates, since PHS republishes those on a schedule.
- The code was on `main` from 2026-12-15 12:50 to 2026-12-17 05:02 UTC.

## Timeline (UTC)

| Time | Event |
|---|---|
| 2026-12-15 12:11 | 05925c7 introduces the change check, reading `max(_source_last_modified)` from the raw table. |
| 2026-12-15 12:50 | PR #5 merged. |
| 2026-12-16, during PR #13 | While proving the Dagster job idempotent, a source's tracked `last_modified` is deliberately aged by a year to force a reload. The reload finds nothing to change, as expected. It also shows that the raw-row watermark doesn't advance after such a reload. Exact time not recorded. |
| 2026-12-16 21:21 | PR #13 (Dagster) merged. |
| 2026-12-16 21:39 | 7a5c9cc: the watermark moves to `audit.pipeline_runs.source_last_modified`, read from `succeeded` and `skipped` runs only. PR #14 opened. |
| 2026-12-16 21:55 | 1dac6ec: the success record and watermark are written on the load's own connection and committed together with it. `mart_pipeline_health` gains `is_stuck_running`. |
| 2026-12-17 05:02 | PR #14 merged. The CI `build` job passed. |

## Root cause

The watermark was derived from the data rather than recorded from the run. `load.py` deliberately never rewrites an unchanged row, so a row's `_source_last_modified` means "when this row's data last changed", not "when this resource was last processed". Using it for the second meaning breaks exactly when metadata changes without data changing.

The second gap: the first version of the fix recorded the success status and watermark on their own connection, committed after the load's commit. A crash between the two commits would leave loaded data behind a run still marked `running`. That's not data loss, since the next run reloads safely, but it's not an accurate record either.

## Fix

- The watermark is `max(source_last_modified)` from `audit.pipeline_runs WHERE status IN ('succeeded', 'skipped')`. That's an explicit allow-list, so a run stuck at `running` (a process killed outright) can never count as processed.
- `mark_succeeded` writes on the load's connection without committing, and `ingest_source` commits the load and its success record together.
- `audit.pipeline_runs` gained `rows_inserted` and `rows_unchanged`, so a reload that changed nothing shows as such.
- Decision recorded in [ADR 0012](../adr/0012-change-check-watermark-in-audit.md).

## Prevention

- Integration tests against a real Postgres cover each failure mode: unchanged data under a newer `last_modified` reloads once and then skips; a failed run doesn't advance the watermark; a run left at `running` doesn't advance it either.
- `mart_pipeline_health.is_stuck_running` flags any run still `running` after two hours, on the pipeline health dashboard.
- The lesson for any future watermark: record what the run processed, rather than inferring it from what the data looks like afterwards.
