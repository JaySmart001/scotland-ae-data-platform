# Contributing

## Design

The full design and build order live in [docs/BUILD_SPEC.md](BUILD_SPEC.md). Every non-obvious decision has its own ADR in [docs/adr/](adr/), covering context, the decision, alternatives considered and consequences. [learning_log.md](../learning_log.md) is a shorter record of specific bugs and what caused them.

## Setup

```bash
cp .env.example .env   # fill in the passwords yourself, never commit this file
make up                 # starts Postgres (and, once built, Dagster/Metabase)
make run                 # migrate -> ingest every source -> dbt build, in order, stops on first failure
```

`make dbt-build` alone runs just the dbt layer against whatever is already in `raw`. `make test` runs the Python test suite (pytest against a real `testcontainers` Postgres for the integration tests, no mocks for anything that touches the database). `make lint` runs ruff, ruff format check and mypy. `make lint-sql` runs sqlfluff against the dbt SQL with the dbt templater, which needs `make up` first.

## Code style

- Python: `ruff` for linting and formatting, `mypy --strict` for types.
- dbt SQL has to run on both Postgres and SQL Server. Where the two differ, use dbt's cross-database macros or add a dispatched macro to `transform/macros/cross_db.sql` whose `default__` version leaves the Postgres SQL unchanged. `make sqlserver` checks a change on both and compares the results (see [ADR 0013](adr/0013-sqlserver-second-dbt-target.md)).
- SQL: `sqlfluff`, the `jinja` templater for non-dbt SQL, the `dbt` templater for `transform/` (see [ADR 0010](adr/0010-sqlfluff-dbt-templater.md)).
- Tests: aim for full coverage on the ingestion package, and prove anything that claims to be idempotent or concurrency-safe with a real test against a real database, not just a unit test of the surrounding logic.

## Workflow

Work on feature branches with pull requests, even working alone. Keep changes small and reviewable, and suggest a commit message after each one. Never commit secrets: settings go in `.env` (git-ignored), with the variable names listed in `.env.example`.

Never push directly to `main`, and never merge your own pull requests without review. A branch ruleset on `main` enforces this at the GitHub level, not just by convention.

## Known rough edges

- Analysis marts (`mart_trends`, `mart_rates`) and the dashboard aren't connected yet, so `population_year` is carried through `fct_board_population` but isn't shown anywhere.
- `raw` never deletes. If a source ever withdrew a row entirely rather than revising it, nothing would currently flag it. See the README's limitations section.
