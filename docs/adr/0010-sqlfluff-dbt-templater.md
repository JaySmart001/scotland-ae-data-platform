# 0010: sqlfluff lints dbt SQL with the dbt templater, not the jinja templater

## Status

Accepted. Reverses the `jinja` templater choice in `docs/BUILD_SPEC.md`'s
CI plan and Code standards section.

## Context

`docs/BUILD_SPEC.md` originally specified sqlfluff's `jinja` templater for
all SQL, specifically because it "runs in CI without a database
connection" - a real advantage, since it means SQL style checks don't
need a live Postgres to run.

In practice, confirmed by actually running it: the `jinja` templater has
no model of dbt itself beyond a handful of stubbed builtins (`ref()`,
`source()`, `config()`, a generic `var()`). It does not load
`dbt_project.yml`, does not install or read `dbt_packages/`, and does not
run adapter macro dispatch. Every model in `transform/models/` that calls
`dbt_utils.generate_surrogate_key`, `dbt.dateadd`, or this project's own
`safe_percentage` / `generate_schema_name` macros came back as "Undefined
jinja template variable" followed by an unparsable-file parse error -
not a style finding, a total failure to read the file. That was nearly
every model in the project, including `fct_ed_weekly`,
`mart_board_weekly`, `mart_trends` and `mart_rates`.

The `dbt` templater (via the `sqlfluff-templater-dbt` plugin) actually
compiles the project through dbt itself, so every macro resolves exactly
as it would in a real `dbt build`. Checked compatibility before adopting
it: `sqlfluff-templater-dbt==4.6.0`
declares `sqlfluff==4.6.0` (exact) and `dbt-core<2,>=1.4.1` as its own
dependencies; this project already has `sqlfluff==4.6.0` and resolves
`dbt-core` to `1.12.8` via `dbt-postgres`, both inside that range. `uv
lock` and `uv sync` resolved and installed cleanly with no conflicts.

Running it surfaced real findings across most models - inconsistent
`::` vs `cast()` casting, join clauses that weren't fully qualified,
`select *` where specific columns would be clearer, `USING` instead of
explicit `ON` - all fixed in a separate commit from this ADR and the CI
setup, so the style fixes aren't mixed in with the tooling change.

## Decision

Lint `transform/` with sqlfluff's `dbt` templater. `transform/.sqlfluff`
sets `templater = dbt` and the project/profile directories; this only
takes effect when `transform/` itself is the current working directory -
sqlfluff refuses to apply a templater set in a subdirectory's config file
when invoked from a parent directory (confirmed directly: running from
the repo root produced a warning and silently fell back to the `jinja`
templater, which is what caused the original unparsable-file results in
the first place, nested `.sqlfluff` or not).

Consequences for where this runs:

- **Pre-commit**: still `jinja`, scoped to non-dbt SQL only
  (`infra/postgres/init/`, `ingestion/migrations/`) - these have no dbt
  macros, so `jinja` lints them correctly with no database needed, which
  is what makes a pre-commit hook practical to run on every commit.
- **`make lint`**: the same non-dbt-only sqlfluff check, for the same
  reason - fast, no database required.
- **`make lint-sql`** (new): the dbt-templated check, requiring a running
  Postgres (`make up`) and `dbt deps` already run. Not part of `make
  lint` and never wired into pre-commit, because requiring a live
  database on every commit is the wrong tradeoff for a pre-commit hook -
  developers expect those to be fast and to work offline.
- **CI**: runs `make lint-sql` after Postgres has been started with
  Docker Compose (`docker compose up -d postgres`) and reported healthy,
  and after `make dbt-build`, the same ordering constraint as locally.
  It uses the project's `transform/profiles.yml` as the `transformer`
  role, with the password from a GitHub Actions secret.

Four already-applied migration files (`ingestion/migrations/0002`,
`0004`, `0005`, `0006`) use column names sqlfluff's `references.keywords`
rule (RF04) flags as keyword-like (`comments`, `year`, `source` x2).
These are real findings and worth knowing about for new work, but the
columns are in migrations already run against real databases - renaming
them now would not change any already-provisioned database, only create
a mismatch between the migration file and what's actually deployed.
Suppressed with an inline `-- noqa: RF04` on each line, with a comment
explaining why, rather than silencing the rule project-wide.

## Consequences

- `docs/BUILD_SPEC.md`'s CI plan and Code standards section are updated
  to describe the `dbt` templater and the database-connection
  requirement it brings, rather than the no-database-needed claim that
  was true only because `jinja` wasn't actually able to lint this
  project's SQL in the first place.
- Any new dbt package or custom macro this project adds will lint
  correctly without further sqlfluff configuration changes, since the
  `dbt` templater resolves them the same way `dbt build` does - unlike
  the `jinja` templater, which would need every new macro name added to
  its own separate configuration to even parse a file that calls it.
