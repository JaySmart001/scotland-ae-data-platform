# Contributing

## Design

The full design and build order live in [docs/BUILD_SPEC.md](BUILD_SPEC.md). Every non-obvious decision has its own ADR in [docs/adr/](adr/), covering context, the decision, alternatives considered and consequences. [learning_log.md](../learning_log.md) is a shorter record of specific bugs and what caused them.

## Setup

```bash
make env          # creates .env with random passwords, never overwrites an existing one; never commit it
make up           # starts the warehouse Postgres, Metabase and Dagster
make run          # migrate -> ingest every source -> dbt build, in order, stops on first failure
make dashboards   # builds the Metabase dashboards through the API
```

`make dbt-build` alone runs just the dbt layer against whatever is already in `raw`. `make test` runs the Python test suite (pytest against a real `testcontainers` Postgres for the integration tests, no mocks for anything that touches the database). `make lint` runs ruff, ruff format check and mypy. `make lint-sql` runs sqlfluff against the dbt SQL with the dbt templater, which needs `make up` first.

## Code style

- Python: `ruff` for linting and formatting, `mypy --strict` for types.
- The Power BI model in `powerbi/` imports mart columns by name. Renaming or retyping one means updating its TMDL too; `make powerbi-check` (and CI) fails until they match. Never commit a `.pbix` or a project's `.pbi/cache.abf`: both hold data, and `.gitignore` excludes them. A new status in `audit.pipeline_runs` also needs adding to `KNOWN_VALUES` in `tools/powerbi_model_check.py`, and a colour in the `Status colour` measure if it shouldn't show as amber. Start new DAX variables with an underscore (`VAR _status`): Desktop rejects some plain words as variable names, `Status` among them. `make powerbi-check` doesn't parse DAX, so open the project in Power BI Desktop after adding or changing a measure: it only counts as working once Desktop has loaded it.
- dbt SQL has to run on both Postgres and SQL Server. Where the two differ, use dbt's cross-database macros or add a dispatched macro to `transform/macros/cross_db.sql` whose `default__` version leaves the Postgres SQL unchanged. `make sqlserver` checks a change on both and compares the results (see [ADR 0013](adr/0013-sqlserver-second-dbt-target.md)).
- SQL: `sqlfluff`, the `jinja` templater for non-dbt SQL, the `dbt` templater for `transform/` (see [ADR 0010](adr/0010-sqlfluff-dbt-templater.md)).
- Tests: aim for full coverage on the ingestion package, and prove anything that claims to be idempotent or concurrency-safe with a real test against a real database, not just a unit test of the surrounding logic.

## Workflow

Work on feature branches with pull requests, even working alone. Keep changes small and reviewable. Never commit secrets: settings go in `.env` (git-ignored), with the variable names listed in `.env.example`.

Never push directly to `main`, and never merge your own pull requests without review. Branch protection on `main` enforces this for everyone, administrators included: it requires a pull request and blocks direct and force pushes (see [the push-to-main incident](incidents/2026-12-15-empty-commit-pushed-to-main.md)). To retry CI, start a fresh run with `gh workflow run ci.yml --ref <branch>`, never a commit.

## Known rough edges

- `raw` never deletes. If a source ever withdrew a row entirely rather than revising it, nothing would currently flag it. See the README's limitations section.
