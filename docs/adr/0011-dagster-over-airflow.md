# 0011: Dagster for orchestration, not Airflow

## Status

Accepted.

## Context

`docs/BUILD_SPEC.md`'s Automation section asks for a weekly scheduled
run (ingestion, then dbt, in order) with retries and a logged failure
alert, served from the same Docker Compose stack as the rest of the
project. Airflow and Dagster both do this; the choice matters for how
much of the pipeline's own structure the orchestrator understands, not
just whether it can run a cron job.

Airflow's unit of work is a DAG of tasks - it has no native concept of
the data those tasks produce, so a DAG that ingests four sources and
then runs dbt is, to Airflow, five opaque steps in a row. Getting dbt's
own model-level dependency graph to show up as anything more than one
"run dbt" task needs a separate plugin layer (`astronomer-cosmos` or
hand-written `BashOperator`s per model) bolted on afterwards.

Dagster's unit of work is an asset - a thing that gets produced, not a
step that runs - and `dagster-dbt` already turns every dbt model, source
and test into an asset and an asset check with no plugin needed beyond
the official integration. The asset graph this project needs (ingestion
assets, each dbt model, each dbt test as a check, all in one dependency
graph from PHS to the marts) is dagster-dbt's default behaviour, not
something built on top of it. Checked directly which asset key a dbt
source resolves to by default (`dagster_dbt.asset_utils.default_asset_key_fn`
returns `[source_name, table_name]`) before deciding the ingestion
assets could use that exact same key with no custom translator - `raw.ae_weekly`
as a dbt source and the `ae_weekly` ingestion asset share the key
`["raw", "ae_weekly"]`, so dagster-dbt's own dependency resolution
connects them with no extra wiring.

## Decision

Dagster, with `dagster-dbt`'s `@dbt_assets` loading `transform/`'s
compiled manifest, run by a `dagster-webserver` and `dagster-daemon`
pair in Docker Compose (`orchestration/`), storage in `dagster-db` -
never the warehouse, the same separation as Metabase's own metadata
database.

**Both LOADER_PASSWORD and TRANSFORMER_PASSWORD in one code location,
and why that's not a least-privilege violation.** Dagster loads one
Python process per code location; that process's environment has to
contain every credential any asset it defines might need, because
Dagster doesn't know in advance which asset a given run will
materialize. That is a different thing from a single *asset's*
materialization function reaching for a credential that isn't its own -
checked directly in `orchestration/dagster_project/assets.py` and
`resources.py`: each ingestion asset calls `ae_pipeline.ingest.ingest_source`,
which builds its own `Settings` from `LOADER_PASSWORD` and nothing else;
the dbt asset's only resource is a `DbtCliResource` pointed at
`transform/`, which reads `TRANSFORMER_PASSWORD` through `profiles.yml`,
the same file and the same variable `make dbt-build` already uses. The
superuser password is not a setting anywhere in `ae_pipeline`, in
`profiles.yml`, or passed to either Dagster service - it is still only
ever used by `infra/postgres/init` at container startup and by
`migrate.py`, exactly as before Dagster existed.

## Consequences

- One asset graph, confirmed live: 4 ingestion assets plus 14 dbt
  assets, with `stg_ae_weekly` (and the other three staging models)
  showing `raw.ae_weekly` (and its siblings) as a parent automatically,
  and dbt tests appearing as asset checks rather than being folded
  into a model's own pass/fail. As of 2026-12-17, 62 of the project's
  66 dbt data tests show as asset checks. The other four
  (`assert_ae_weekly_components_equal_all`,
  `assert_boards_sum_to_scotland_population`,
  `assert_recomputed_percentages_match_phs` and
  `assert_transformation_reconciliation_per_week`) still run inside
  the dbt asset's `dbt build`, but aren't listed as checks on any one
  asset.
- Running the whole platform by hand (`make run`) and running it on
  Dagster's schedule do exactly the same work in exactly the same order,
  since both paths are, underneath, `ingest_source` then `dbt build` -
  Dagster adds scheduling, retries and a failure sensor around that work,
  it does not duplicate or reimplement it.
- Translating this to the Microsoft stack an NHS board is more likely to
  run means Azure Data Factory or a Fabric pipeline, not a like-for-like
  Dagster equivalent - neither has Dagster's asset-centric model
  natively, so the translation is closer to "a scheduled pipeline with
  two ordered steps" than "the same graph on different infrastructure".
  Worth being explicit about that gap rather than implying a direct
  swap.
- `dagster-webserver` and `dagster-daemon` both need `transform/`'s
  compiled manifest before they can load this project's definitions at
  all - production readiness could not treat that as the webserver's
  problem alone, since the daemon loads the same code location
  independently. Built as a separate one-shot `dagster-dbt-prepare`
  service both depend on completing first, after two containers running
  `dbt deps` concurrently against the same bind-mounted
  `transform/dbt_packages/` crashed one of them outright (see
  `learning_log.md`).
- Dagster's own CLI auto-loads a `.env` file from its working directory
  and applies it on top of whatever environment the container already
  has, unconditionally - this repo's own `.env`, bind-mounted the same
  as everywhere else, was overriding `dagster-webserver`'s and
  `dagster-daemon`'s correct `POSTGRES_HOST=postgres` with the host-only
  `POSTGRES_HOST=localhost` meant for `uv run` commands outside Docker.
  `orchestration/.dagster-env`, an empty file bind-mounted over
  `/app/.env` for exactly these two services, is the fix - see
  `learning_log.md` for how this was actually found.
