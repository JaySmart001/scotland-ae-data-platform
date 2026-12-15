# Handover

Read this first if you are picking up this project cold (a new session, a
new instance, or this one after a context compaction). It tells you where
the project actually is right now and what to read next. It is not the
spec; `docs/BUILD_SPEC.md` is, and this file will go stale, so trust the
spec, the code, and `git log` over this document wherever they disagree.

## The rules, in full, because losing track of even one changes behaviour

These are also in `CLAUDE.md`, which is loaded automatically, but they are
repeated here because this file exists specifically for the case where
something didn't load:

- The full design is in `docs/BUILD_SPEC.md`. Follow it. If you think the
  spec is wrong, say so and explain why before changing anything.
- Work one task at a time from the Build order checklist in
  `docs/BUILD_SPEC.md`. Do not scaffold future tasks early.
- Every file needs to be explainable in plain English, in an interview.
  When you write one, explain what each part does and why.
- Prefer small, reviewable changes. Suggest a commit message after each
  task, in the style "feat: add CKAN client with retries".
- Never commit secrets. Settings go in `.env` (git-ignored), names listed
  in `.env.example`.
- Do not use em dashes in any docs or comments.
- Never merge pull requests or push to main. Only open pull requests for
  review. The human merges, always, even if asked to speed things up.

## What this project is

An end-to-end ELT platform for Public Health Scotland's weekly A&E open
data: CKAN API -> landing zone -> `raw` in Postgres -> dbt staging ->
dimensions and facts -> marts -> (eventually) Metabase. Full rationale,
architecture, and the build order checklist are in `docs/BUILD_SPEC.md`.
Every non-obvious decision has its own ADR in `docs/adr/`, and every bug
worth remembering for an interview is in `learning_log.md`. Read both
before assuming something hasn't been thought about yet.

## Where things actually are (see `docs/BUILD_SPEC.md`'s checklist for the
full list; this is just the headline)

Merged to `main` (PRs #1-#5): foundations (Docker Compose, Postgres roles
and grants, tooling), the CKAN client, landing/validation/quarantine, and
the full ingestion-to-raw load path (idempotent upsert, audit table,
reconciliation check, advisory-lock concurrency protection).

Open, not merged (PR #6, branch `dbt/transform-project`): the dbt project,
staging through `mart_board_weekly`. This is the "thin slice" milestone:
live PHS data through a tested mart, end to end, verified through the
real `make dbt-build` container path, not just a host venv. Do not merge
it yourself; it is waiting on human review.

Not started: `mart_trends`, `mart_rates`, `mart_pipeline_health`,
the year-on-year ADR, SCD Type 2 (version 2), GitHub Actions CI, Dagster,
Metabase, and the README. Check `docs/BUILD_SPEC.md`'s checkboxes for the
exact current state; it is kept up to date as each task completes.

## Running it

```
cp .env.example .env   # fill in the passwords yourself, never commit this file
make up                # starts Postgres (and, once built, Dagster/Metabase)
make run                # migrate -> ingest every source -> dbt build, in order, stops on first failure
```

`make dbt-build` alone runs just the dbt layer against whatever is
already in `raw`. `make test` runs the Python test suite (pytest against
a real testcontainers Postgres for the integration tests - no mocks for
anything that touches the database). `make lint` runs ruff, ruff format
check, and mypy.

## Known rough edges, deliberately not fixed yet

- sqlfluff's `jinja` templater (what `docs/BUILD_SPEC.md`'s CI plan
  specifies) cannot resolve `dbt_utils.*`, `dbt.dateadd`, or this
  project's own macros - it has no model of dbt packages or adapter
  dispatch, so most model files come back unparsable. Properly linting
  dbt SQL needs the `dbt` templater (a live compile), which is a task for
  whoever builds the CI workflow, not something patched around in the dbt
  PR.
- Analysis marts (`mart_trends`, `mart_rates`) and the dashboard don't
  exist yet, so `population_year` is carried through `fct_board_population`
  but isn't shown anywhere yet.

## If you are an AI picking this up after a compaction

Re-read `CLAUDE.md` and `docs/BUILD_SPEC.md` in full before doing
anything. Check `gh pr list --state all` and `git log --oneline` to see
what is actually merged versus just planned, rather than trusting any
summary (including this one) about what "is done". The user reviews every
PR in detail and will ask pointed, specific questions, often ones that
reveal a real gap (see `learning_log.md` for examples caught this way) -
answer with evidence (a query result, a test run, a file's actual
content), not with a description of what should be true.
