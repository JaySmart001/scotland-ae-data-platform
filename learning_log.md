# Learning log

Short entries, one per PR, on what was non-obvious enough to be worth remembering - mostly for the "walk me through a bug you hit" interview question.

## 2026-12-15: Postgres load (ingestion/postgres-load)

**The venv a Docker image builds can be invisible at runtime, and `docker build` won't tell you.** The Dockerfile uses `uv sync` to build a venv, and docker-compose mounts the live repo over `/app` so code edits show up without a rebuild. Those two decisions conflict: a venv built at `/app/.venv` during the image build gets completely shadowed the moment the bind mount replaces `/app`'s content at container start, with whatever (or nothing) happens to be in that path on the host. `docker build` and plain `docker run <image>` (no mount) both looked fine, because neither one exercises the mount - only `docker compose run` does. The fix was `ENV UV_PROJECT_ENVIRONMENT=/opt/venv`, moving the venv outside the mounted path entirely. Lesson: a passing build is not evidence the runtime path works, if the thing you changed only matters once a volume mount is in the picture.

**Postgres won't let you bind-parameter a password.** `ALTER ROLE x WITH PASSWORD %s` fails with a syntax error - `PASSWORD` expects a literal in that grammar position, not a protocol-level parameter. `psycopg.sql.Literal` builds a correctly-quoted literal without falling back to raw string interpolation (which would reopen the exact injection risk `%s` parameters exist to close).

**`CREATE TABLE ... (LIKE other_table)` carries over `NOT NULL` whether you ask for it or not, but not `DEFAULT` unless you say `INCLUDING DEFAULTS`.** The staging temp table ended up with `_ingested_at timestamptz NOT NULL` and no default, so a `COPY` that never populates that column (it's set explicitly to `now()` in the `INSERT ... SELECT` afterwards) failed immediately. Needed `LIKE raw.ae_weekly INCLUDING DEFAULTS`.

**CKAN's `datastore_search` adds its own `_id` to every row, and it will look exactly like schema drift.** The pydantic models (built from the API's own field list) don't declare `_id`, so the very first live run of the three lookups failed with "added column: _id" - correctly, by design, just not the column anyone meant to catch. `_id` isn't a business column or part of any confirmed natural key, so it's landed as received (immutability still applies to it) but stripped before validation.

**Comparing a naive and a timezone-aware datetime raises, it doesn't silently do the wrong thing - which is actually the better failure mode, but only if you weren't planning to ship the comparison unchecked.** CKAN's `last_modified` string has no UTC offset; `timestamptz` columns always come back aware. `datetime.fromisoformat(...).replace(tzinfo=UTC)` on the way in, documented as an assumption (CKAN is UTC) rather than left implicit.

All four were caught by actually running the code against a live Postgres and the live CKAN API before writing the matching test, not by reasoning about what the code should do.
