# ADR 0006: ae_weekly extraction uses resource_show + CSV download, not paginated datastore_search

## Context

The build spec's Foundations checklist flags this as an open decision: "Check whether `resource_show` returns `last_modified` or only `metadata_modified`. Use the API for incremental change checks and the CSV download for full reloads." Separately, the Extraction requirements say to "Call CKAN `datastore_search` with `limit` and `offset` and loop until all records are read."

Both are true, and this ADR is about which resources use which:

- `resource_show` for `a5f7ca94-c810-41b5-a7c9-25c18d43e5a4` returns `last_modified` directly (verified in the natural key exploration task) - no need to fall back to `metadata_modified`.
- The resource is a single ~4 MB CSV covering 43,814 rows at the time of exploration. A full reload via `datastore_search` pagination at the default CKAN page size (1,000) would need roughly 44 HTTP requests to read the same data that one `GET` on the CSV URL reads in one request.
- The CKAN client (`ckan_client.py`) implements both `datastore_search_all` (paginated, with a deterministic `sort`) and `download_csv` as general capabilities, each with its own test coverage. Building only the method the current resources need, and nothing else, would mean rebuilding pagination support later for no reason - it is not resource-specific code, just an HTTP method on a general client.

## Decision

For `ae_weekly`, and for the two confirmed lookups (the A&E sites and health board resources, both well under 1 MB), extraction calls `resource_show` first to read `last_modified` and skip the pull entirely if it has not changed since the last successful run, then downloads the resource's CSV in full when it has. None of the three currently use `datastore_search_all`.

`datastore_search_all` stays in the client, tested the same way as `download_csv`, for a resource that does not fit this pattern: one too large or too frequently-changing for a single CSV pull to be the right default, or one where CKAN's datastore type information is needed and the raw CSV's types are not enough. No source in this project needs that today. The NRS population lookup (resource ID not yet confirmed) is the remaining source to check against this rule once its ID is known.

## Alternatives considered

**Use `datastore_search_all` for every resource, for consistency.** Rejected: paginating a 4 MB file into 44 requests has no benefit over one `GET`, and "the client has one way of doing things" is not worth 44x the requests for the only resource at stake today.

**Build only `download_csv`, skip `datastore_search_all` until a resource needs it.** Rejected: the build spec explicitly asks for CKAN `datastore_search` pagination with retries as a named ingestion competency; dropping it without an actual resource that needs it was the project's own instruction to build it anyway, and it is self-contained enough (one method, independently tested) that building it now costs nothing deferring it wouldn't also cost later.

## Consequences

- `ae_weekly`'s extraction path is: `resource_show` (always) -> skip if unchanged -> `download_csv` (if changed). This is what the ingestion CLI and `load.py` call, not `datastore_search_all`.
- `datastore_search_all`'s test coverage (multi-page pagination, a total mismatch) exists without a production caller yet. If no resource ever needs it, that is a cheap, honest outcome - a tested, unused capability - not a design mistake to walk back.
- Revisit this ADR once the NRS population lookup's resource ID and size are confirmed.
