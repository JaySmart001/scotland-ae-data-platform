# ADR 0006: extraction method is chosen by resource size, not one method for everything

## Context

The build spec's Foundations checklist flags this as an open decision: "Check whether `resource_show` returns `last_modified` or only `metadata_modified`. Use the API for incremental change checks and the CSV download for full reloads." Separately, the Extraction requirements say to "Call CKAN `datastore_search` with `limit` and `offset` and loop until all records are read."

Both are true, and this ADR is about which resources use which, now that all four sources' sizes and datastore status are confirmed:

| Resource | Rows | Size | `datastore_active` |
|---|---|---|---|
| `ae_weekly` (`a5f7ca94-c810-41b5-a7c9-25c18d43e5a4`) | 43,814 | ~4 MB | true |
| A&E sites lookup (`1a4e3f48-3d9b-4769-80e9-3ef6d27852fe`) | 102 | ~30 KB | true |
| Health board codes lookup (`652ff726-e676-4a20-abda-435b98dd7bdc`) | 18 | <1 KB | true |
| Health Board (2019) Population Estimates (`27a72cc8-d6d8-430c-8b4f-3109a9ceadb1`) | 2,025 | ~931 KB | true |

- `resource_show` for `ae_weekly` returns `last_modified` directly (verified in the natural key exploration task) - no need to fall back to `metadata_modified`.
- `ae_weekly` at 43,814 rows would need roughly 44 requests to page through at the default CKAN page size (1,000) - one `GET` on the CSV URL reads the same data in one request.
- The three lookups are small enough that `datastore_search_all` costs at most one or two requests each (the population resource, the largest, needs two pages at the default size), and the datastore API returns typed fields (`int`, `numeric`, `text`) rather than CSV strings every caller would otherwise parse themselves. The population resource's own fields even include qualifier columns (`HBQF`, `SexQF`) that only the datastore's field metadata exposes directly.

## Decision

Extraction method is chosen by resource size and shape, not applied uniformly:

- **`ae_weekly`**: `resource_show` first to read `last_modified` and skip the pull if unchanged since the last successful run, then `download_csv` for the full file. One large, infrequently-changing file - one request when unchanged, one request when not.
- **The three lookups** (A&E sites, health board codes, health board population): `datastore_search_all`, via `ingestion/ae_pipeline/lookups.py`'s `fetch_ae_sites`, `fetch_health_board_codes` and `fetch_health_board_population`. Small reference data, typed fields, worth the one or two paginated requests for the type information alone.

Both extraction methods are real, used capabilities, not one built on the strength of the spec asking for it with no caller. `datastore_search_all`'s pagination, deterministic `sort`, and total-mismatch check are exercised by the lookups in production, not just by `ae_weekly`'s test suite.

## Alternatives considered

**Use `datastore_search_all` for every resource, including `ae_weekly`, for consistency.** Rejected: paginating a 4 MB file into ~44 requests has no benefit over one `GET`.

**Use `download_csv` for every resource, including the lookups.** Rejected: loses the datastore's typed fields for no reason, pushing string-to-int/decimal parsing onto every future caller of reference data that CKAN already typed for free.

## Consequences

- `ae_weekly`'s extraction path is `resource_show` -> skip if unchanged -> `download_csv`.
- The three lookups' extraction path is `lookups.fetch_*` -> `datastore_search_all`, returning typed records ready for the landing zone and validation tasks to consume directly, without a CSV-parsing step.
- If PHS's revision-while-reading race (`total` changing mid-read, raising `CKANPaginationError`) is ever actually hit against the population resource (2,025 rows, the one most likely to span more than one page in practice), the fix is "retry on the next scheduled run," not a design change - see the note in `datastore_search_all`'s docstring.

**Retry-After cap behaviour.** `_BoundedRetry.max_retry_after` (default 30s) bounds each individual wait, not the run as a whole: if a server's `Retry-After` exceeds the cap, the client waits the capped amount and retries anyway, rather than failing immediately. It may hit the same `429` again - that's an accepted outcome, not a bug, since `total` (the retry count) still bounds how many times that can happen before the run fails for good. The alternative (fail immediately on any `Retry-After` over the cap) was rejected: it would turn a server asking for a slightly-too-long wait into an immediate hard failure, when waiting the capped amount and trying again is usually enough.
