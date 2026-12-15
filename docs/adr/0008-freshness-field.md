# 0008: Source freshness is measured on `_ingested_at`, not `_updated_at`

## Status

Accepted. Supersedes the `_updated_at` choice recorded in `docs/BUILD_SPEC.md`.

## Context

`docs/BUILD_SPEC.md` originally specified measuring dbt source freshness on
`_updated_at`, reasoning that because unchanged rows are never rewritten,
`_updated_at` only moves when new or revised data lands, so checking it
answers "has new data arrived."

Looking at what the loader actually does to these two columns (see
`ingestion/ae_pipeline/load.py`):

- `_ingested_at` is set once, at the row's first insert, and is deliberately
  excluded from the upsert's `DO UPDATE SET` clause. It never changes after
  that.
- `_updated_at` is set on insert, and is also bumped on every revision to an
  existing row (same natural key, changed `_row_hash`).

That difference matters for what "freshness" is supposed to catch. The
thing we actually want to know is: has PHS published a new week? A new
week is a new natural key, which is always an insert, so `_ingested_at`
moves exactly when that happens.

`_updated_at` moves on inserts too, but it also moves whenever PHS revises
an old week with no new week involved at all. That's a real scenario: PHS
is known to restate past figures. If the pipeline stalled and stopped
picking up new weeks, but a batch that only revised historical rows still
ran, `_updated_at` on the source would look fresh while the thing the check
is meant to catch (new data stopped arriving) is actually true. `_ingested_at`
would not move, and would correctly warn.

## Decision

Measure dbt source freshness on `_ingested_at`, with `warn_after` 8 days
and `error_after` 15 days, in scheduled runs only.

The incremental model logic for `fct_ed_weekly` is unaffected: it still
filters on `_updated_at`, because reprocessing every revision (not just
every new row) is exactly what that incremental filter is for. Freshness
and incremental-selection are different questions with different correct
answers.

## Consequences

- `docs/BUILD_SPEC.md` is updated to say `_ingested_at` wherever it
  previously said `_updated_at` for the freshness check specifically
  (the sources table and the test matrix). The incremental-model mentions
  of `_updated_at` are unchanged and still correct.
- If the loader ever changes to also touch `_ingested_at` on update, this
  decision needs revisiting.
