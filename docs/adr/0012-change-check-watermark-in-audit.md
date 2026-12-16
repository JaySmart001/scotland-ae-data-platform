# 0012: the change-check watermark lives in audit, not in raw's own rows

## Status

Accepted. Fixes a real bug found while verifying the Dagster orchestration
work in PR #13, not a design chosen from scratch.

## Context

`ingest_source`'s change check (see [ADR 0006](0006-ae-weekly-extraction-path.md))
compares CKAN's `last_modified` for a resource against the last value
this project has already processed, skipping the pull entirely when
nothing is newer. That comparison used to read `max(_source_last_modified)`
from the source's own raw table.

That column only moves on rows whose business data actually changed -
`load.py`'s upsert deliberately never rewrites a row whose hash matches
what's already there, so the row's own `_source_last_modified` stays at
whatever it was the last time its data actually differed. PHS
republishes a resource's metadata (and with it, `last_modified`)
without changing its content often enough that this isn't a theoretical
case - lookup files in particular get re-published on a schedule that
has nothing to do with whether anything in them changed.

Found by testing the Dagster idempotency proof for PR #13 a second way,
not by code review: forcing a resource's tracked `last_modified`
backwards and confirming inserted and updated both come back as `0` on
a real reload turned up that the row-level watermark never moves in
that scenario either - meaning a resource whose timestamp changes but
content doesn't would look "newer than what we have" on every future
run, forever, and reload (finding nothing to do) every single time
rather than skipping. Nothing gets corrupted - the upsert is idempotent
regardless - but the skip logic silently stops doing its job, and every
scheduled run shows a load that did nothing instead of a skip that
says so honestly.

## Decision

Track the watermark in `audit.pipeline_runs` instead: a new
`source_last_modified` column, set on every `succeeded` or `skipped`
run (never on `failed` - a run that rolled back must not look
processed), read back as `max(source_last_modified) WHERE source = %s
AND status IN ('succeeded', 'skipped')`. This value is set to what
`ingest_source` fetched this run regardless of whether `load_batch`
found anything to insert or update, so a republished-but-unchanged
resource correctly advances the watermark the first time it's seen,
then correctly skips every time after - exactly the two outcomes the
bug was missing.

`audit.pipeline_runs` also gained `rows_inserted` and `rows_unchanged`
columns (`rows_revised` for updated already existed). `rows_loaded` was
always their sum, which reads as "did something" even for a run that
reloaded identical data and wrote nothing at all - the new columns make
that distinction visible directly in the audit table, not just in the
CLI's own stdout.

## Alternatives considered

**Reset `raw`'s row-level `_source_last_modified` to the resource's
current value on every run, whether or not the row's data changed.**
Rejected: that column means "when this row's data was last actually
revised," used nowhere else as a watermark - overloading it to also
track "last time we checked this resource" would make a genuine data
revision indistinguishable from a no-op reload when reading that column
for any other purpose later.

**Add a dedicated `audit.source_watermarks` table, one row per source,
upserted on every run.** Workable, and arguably more obviously a
watermark than reusing a column on the run-history table. Not chosen
only because `audit.pipeline_runs` already has one row per run with
exactly the fields a watermark read needs, and a second table doing the
same job as a `MAX()` over the first one's existing status/timestamp
columns didn't earn its own schema.

## Consequences

- One-time reload on first deploy of this change: existing audit rows
  predate the new column (`NULL`), so the very next run for every
  source sees no watermark and reloads once before the new tracking
  takes over. Expected, not a regression - a schema change to how
  freshness is tracked costing one extra reload is the honest trade,
  not something to engineer around.
- Tests added directly for both failure modes this ADR exists to
  cover: unchanged data under a newer `last_modified` reloads exactly
  once then skips on the following run, and a failed run with a newer
  `last_modified` than the last success does not advance the watermark
  (see `ingestion/tests/test_load_integration.py`).
