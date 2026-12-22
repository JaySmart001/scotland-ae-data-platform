# Scottish A&E Data Platform: Build Spec

## What data engineering roles expect

A data engineer is hired to move data reliably from source systems into a platform where analysts and reports can trust it. Every competency below appears across UK data engineer adverts, including NHS Scotland's. The project is designed to give evidence for each one.

| Competency | What employers mean | Where this project proves it |
|---|---|---|
| Advanced SQL | Joins, CTEs, window functions, aggregation, query tuning with EXPLAIN | dbt models, analysis marts, performance notes |
| Python for data | API extraction, pagination, retries, validation, logging, packaging | Ingestion package |
| Data modelling | Kimball dimensional modelling: facts, dimensions, grain, surrogate keys, slowly changing dimensions | Star schema (SCD Type 2 dimensions in version 2) |
| ETL and ELT | Extract, land raw, transform in the warehouse; incremental and idempotent loads | Landing zone, raw schema, incremental models |
| Orchestration | Scheduling, dependencies, retries, backfills | Dagster (or Airflow) job and schedule |
| Data quality | Tests on every layer, freshness checks, reconciliation, quarantine of bad rows | dbt tests, custom tests, reconciliation model |
| Testing and CI/CD | Unit and integration tests, linting, automated builds on every push | pytest, sqlfluff, ruff, GitHub Actions |
| Platform and containers | Reproducible environments, infrastructure as code | Docker Compose, Makefile, optional Terraform |
| Database administration | Roles and permissions, indexing, vacuum and analyze, backups | Postgres roles, indexes, maintenance notes |
| Governance and security | GDPR, least privilege, secrets handling, lineage, data dictionary | Governance section, dbt docs lineage |
| Observability | Run logs, row counts, durations, alerting on failure | Audit table and structured logs |
| Communication | Documenting decisions and explaining trade-offs to non-technical people | README, decision records, dashboard |

**NHS-specific expectations.** NHS Scotland boards commonly run Microsoft SQL Server, SSIS, Azure Data Factory, Microsoft Fabric and Power BI. They also work to national data standards from Public Health Scotland and NSS, and to information governance rules such as the Caldicott principles and Data Protection Impact Assessments. The project uses open-source tools, so the README must explain how each part maps to that Microsoft stack.

## The project

Build an end-to-end ELT platform that loads Public Health Scotland's weekly Emergency Department data, models it for reporting, tests it, and serves it to a dashboard.

The question it answers: how are attendances and the share of patients waiting over 4, 8 and 12 hours changing by hospital and health board, week on week and against the same week last year?

**A data caveat to state up front.** PHS says the weekly statistics should not be used to monitor against the 4-hour A&E access standard, because they cover most but not all A&E activity. Report "share seen within 4 hours", never "meeting the 4-hour target". Knowing the limits of a source is part of the job.

### Sources (at least three, so the project shows integration)

| Source | What it gives | Refresh |
|---|---|---|
| Weekly A&E Activity and Waiting Times (CKAN resource `a5f7ca94-c810-41b5-a7c9-25c18d43e5a4`) | Attendances and waits over 4, 8 and 12 hours by ED site and week | Weekly, published on Tuesdays with a 9 day lag |
| NHS Scotland Accident & Emergency Sites (package `nhs-scotland-accident-emergency-sites`, resource `1a4e3f48-3d9b-4769-80e9-3ef6d27852fe`) | Site names, health board, open/closed status, and a Comments column documenting site transitions | Occasional. Confirmed by exploration to cover every `TreatmentLocation` code in the A&E data, including closed sites; used instead of the generic "Current NHS Hospitals in Scotland" lookup (`hospital-codes` package), which has no closed-site history |
| Health Board 2014 - Health Board 2019 (package `geography-codes-and-labels`, resource `652ff726-e676-4a20-abda-435b98dd7bdc`) | Board names and codes, including which codes were superseded and when | Occasional |
| NRS population estimates by health board (package `population-estimates`, resource `27a72cc8-d6d8-430c-8b4f-3109a9ceadb1`, "Health Board (2019) Population Estimates") | Population, so you can compute attendances per 100,000 | Yearly. 2,025 rows, confirmed via `datastore_search` |

All four are on opendata.nhs.scot, which runs on CKAN and exposes the same API for every dataset. The site and health board lookup resource IDs above were confirmed by `exploration/01_natural_key_check.py`, checks (f) and (g); the population resource ID was confirmed by `exploration/02_population_check.py` (see [ADR 0007](adr/0007-population-grain.md)).

### Architecture, in the order data flows

1. **Extract**: a Python package calls the CKAN `datastore_search` API with pagination and retries.
2. **Land**: the raw API response is saved unchanged as a dated file (landing zone), so any load can be replayed.
3. **Load raw**: rows are loaded into the `raw` schema in Postgres with metadata columns, using upserts so reruns never duplicate.
4. **Transform**: dbt builds staging (clean and typed), intermediate (joins and business logic) and marts (star schema and metrics).
5. **Test**: dbt tests run on every layer, plus source freshness and a reconciliation check.
6. **Orchestrate**: Dagster runs extract, load, dbt build and tests in order on a weekly schedule, with retries.
7. **Serve**: Metabase reads the marts and shows the dashboard.
8. **Observe**: every run writes to an audit table: run ID, rows read, rows loaded, status, duration.
9. **CI**: GitHub Actions lints, runs unit tests and runs the full pipeline against sample data on every push.

## Ingestion

The ingestion layer is a proper Python package, not a notebook or a one-off script.

### Extraction requirements

- Call CKAN `datastore_search` with `limit` and `offset` and loop until all records are read. Check the returned total against the rows you received.
- Use a shared HTTP session with timeouts, retries and exponential backoff on 429 and 5xx responses (the `tenacity` library or `urllib3` Retry).
- Read the resource's `last_modified` from `resource_show` first. If it hasn't changed since the last successful run, skip the download. That is incremental extraction.
- Keep all settings (base URL, resource IDs, database URL) in configuration and environment variables, never hard-coded.

### Landing zone (bronze)

- Write each raw response unchanged to `data/landing/<source>/<yyyy-mm-dd>/<batch_id>.json` before any processing. This lets you replay or audit any load.
- Treat the landing zone as immutable: never edit or delete files in it.

### Validation before load

- Validate each record against a schema with pydantic or pandera: required columns present, types correct, dates parseable.
- `WeekEndingDate` arrives as an 8-digit integer (`yyyymmdd`), not an ISO date. Parse it to a real `date` in the pydantic model, so `raw.ae_weekly` stores a `date` column rather than carrying the integer and a non-portable parse (such as DuckDB's `strptime`) into every downstream model. Rows where it doesn't parse are quarantined like any other validation failure. The landing zone still has the original integer, since it is the unprocessed API response.
- Rows that fail go to a `raw.rejected_rows` table with the reason, not into the main table. This is called quarantine: the pipeline keeps running, and bad data is visible rather than silently dropped.
- If the source adds, removes or renames a column (schema drift), fail loudly with a clear error rather than loading partial data.

### Loading to raw

- Before writing any load code, read the resource's data dictionary and confirm the natural key: the set of columns that makes a row unique. It may include a category or department type column, not just site and week. Prove it with a `GROUP BY ... HAVING COUNT(*) > 1` query on a full download. A wrong key makes the upsert silently overwrite real rows while every test still passes.
- Add a unique constraint on the confirmed key in `raw.ae_weekly`. `ON CONFLICT` needs it, and it doubles as the index for lookups.
- Run the `raw.ae_weekly` and `audit.pipeline_runs` DDL as the `loader` role, not the superuser. `infra/postgres/init/03_grants.sql`'s default privileges only apply to tables `loader` itself creates (`ALTER DEFAULT PRIVILEGES FOR ROLE loader ...`); if a migration creates these tables as the superuser instead, `transformer` won't be able to read them and `loader` may not even be able to write them. The migration must connect with `LOADER_PASSWORD`.
- Load with metadata columns: `_batch_id`, `_ingested_at`, `_updated_at`, `_source_resource_id`, `_source_last_modified` and `_row_hash` (a hash of the business columns). Define `_ingested_at` and `_updated_at` as `timestamptz NOT NULL DEFAULT now()`, so new rows get a timestamp on insert, not only on update, and any mistake fails loudly instead of silently keeping new weeks out of the fact table.
- Upsert only rows that changed: `INSERT ... ON CONFLICT (<confirmed natural key>) DO UPDATE SET ..., _updated_at = now() WHERE raw.ae_weekly._row_hash IS DISTINCT FROM EXCLUDED._row_hash`. Reruns never duplicate (the load is idempotent), and unchanged rows are left alone, so the table isn't rewritten every week and bloat stays low.
- PHS revises previous weeks, sometimes months back. Only the revised rows are updated, and the number of rows that statement affects is the "rows revised" count for the audit table.
- Load in batches with psycopg `COPY` into a temporary table, then the upsert, inside a single transaction per batch, so a failure never leaves half a batch loaded.
- Ingestion reconciliation: rows extracted to the landing zone must equal rows loaded to raw plus rows rejected. Record all three in `audit.pipeline_runs`, and fail the run if they don't add up.
- A natural key that appears more than once within a single batch must be quarantined (all copies, reason `duplicate_natural_key`) before the upsert runs, not after. Postgres rejects an `INSERT ... ON CONFLICT DO UPDATE` statement that contains two rows with the same conflict key (`ON CONFLICT DO UPDATE command cannot affect row a second time`), so an undetected duplicate crashes the batch rather than silently overwriting a row. This is a generic batch-level check, not source-specific code: see [ADR 0003](adr/0003-duplicate-natural-key-quarantine.md).

#### Confirmed natural key: Weekly A&E Activity and Waiting Times (resource `a5f7ca94-c810-41b5-a7c9-25c18d43e5a4`)

Confirmed by `exploration/01_natural_key_check.py` against a full download (43,814 rows, 2015-02-22 to 2026-11-29):

- **Natural key**: `(WeekEndingDate, TreatmentLocation, AttendanceCategory)`. `DepartmentType` is in the source data but does not reduce duplicate groups, and no `TreatmentLocation` has ever had more than one `DepartmentType` value in the data, so it is excluded from the key. See [ADR 0002](adr/0002-ae-weekly-natural-key.md).
- **`AttendanceCategory` has three values**, not two: `Unplanned` (whole history), `All` (whole history, always equal to the sum of the other categories present at that site-week, with zero exceptions across 18,478 multi-category site-weeks), and `New planned` (introduced 2020-11-08). `All` is a total row, not a peer category, so the fact table stores the atomic components and derives totals rather than storing `All` alongside its parts. See [ADR 0001](adr/0001-fct-ed-weekly-grain.md).
- **One known exception**: `TreatmentLocation` `G405H` (Queen Elizabeth University Hospital, Govan Road, Glasgow), week ending 2015-05-03, has two rows for the same natural key (221 and 643 attendances). Confirmed cause: the PHS A&E sites lookup's own `Comments` column records that this site replaced the Southern General Hospital on 2 May 2015, the day before this week ends. Handled by the generic duplicate-key quarantine rule above, not a special case. See [ADR 0003](adr/0003-duplicate-natural-key-quarantine.md) and [ADR 0005](adr/0005-site-and-board-lookup-sources.md).
- **No qualifier/suppression column** in this resource, and zero nulls or blanks across all eight measure columns in the full download. See [ADR 0004](adr/0004-null-versus-zero-for-suppressed-values.md).
- `NumberWithin4HoursEpisode + NumberOver4HoursEpisode = NumberOfAttendancesEpisode`, `NumberOver12HoursEpisode <= NumberOver8HoursEpisode <= NumberOver4HoursEpisode`, and the recomputed within-4-hour share matches `PercentageWithin4HoursEpisode` within 0.1 points, with zero exceptions in the full download. These become singular dbt tests once staging exists.

### Engineering standards

- Structured logging (JSON) with the batch ID on every line.
- Type hints throughout, checked with mypy.
- A command-line entry point, for example `python -m ae_pipeline.ingest --source ae_weekly`.
- Unit tests with a mocked API (see Orchestration, CI/CD and testing).

## Storage and data model

**Warehouse**: PostgreSQL 16 in Docker. In the README, explain that the same design runs on SQL Server, Azure SQL or Microsoft Fabric with minor syntax changes.

### Schemas (one per layer)

| Schema | Holds | Written by |
|---|---|---|
| `raw` | Source data as loaded, plus metadata and rejected_rows | Ingestion |
| `staging` | One cleaned, typed view per source table | dbt |
| `intermediate` | Joins and business logic, not exposed to users | dbt |
| `marts` | Star schema and metric tables for reporting | dbt |
| `snapshots` | History of changing reference data | dbt snapshots |
| `audit` | Pipeline run log | Ingestion and orchestrator |

### Roles and permissions (least privilege)

- `loader`: can write to `raw` and `audit` only.
- `transformer`: reads `raw` and `audit`, writes the dbt schemas. Reads `audit` so dbt's ingestion reconciliation check can query `audit.pipeline_runs`, and so it can build `mart_pipeline_health` for the Metabase pipeline health page.
- `reporter`: read-only on `marts`. Metabase connects with this role only, including for pipeline health, via `mart_pipeline_health` - never a direct grant on `audit`.

Create these in a versioned SQL init script, so the setup is reproducible.

### Dimensional model (Kimball star schema)

| Table | Type | Grain (one row per) | Key columns |
|---|---|---|---|
| `fct_ed_weekly` | Fact | Site, week ending and attendance category. Holds only `Unplanned` and `New planned` rows; `All` is excluded and used only as a reconciliation check, never stored alongside its own components | date_key, site_key, board_key, category_key, attendances, waits over 4, 8 and 12 hours, within-4-hour count |
| `dim_date` | Dimension | Calendar day. The weekly fact joins on the week-ending date only | Week ending, ISO week, month, quarter, financial year (April to March), winter flag |
| `dim_site` | Dimension: Type 1 (current values) in version 1, SCD Type 2 in version 2 | Site in version 1; version of a site in version 2 | Site code, name, board; valid_from, valid_to, is_current added in version 2 |
| `dim_health_board` | Dimension: Type 1 in version 1, SCD Type 2 in version 2 | Board in version 1; version of a board in version 2 | Board code, name; validity dates added in version 2 |
| `dim_attendance_category` | Dimension: Type 1 | One row per `AttendanceCategory` value (`Unplanned`, `New planned`; `All` is not loaded into the fact) | Category code, description |
| `fct_board_population` | Fact | Real health board per year, `Sex = 'All'` only. Excludes `HB='S92000003'` (Scotland, a total of the 14 boards) and `Sex` in `{'Male', 'Female'}` (the components `All` already totals) - never mix a total and its parts in one table, see ADR 0007 | Population estimate, population_year |

### Concepts you must be able to explain

- **Grain** is what one row of a fact table means. Decide it first and write it in the model's description. Mixing grains is the most common modelling bug.
- **Surrogate keys** are generated keys (`site_key`), separate from the source's own codes (natural keys). They protect the model when source codes change. Generate them with `dbt_utils.generate_surrogate_key`.
- **Slowly changing dimensions (SCD Type 2)** keep history when reference data changes, for example a site moving board or being renamed. Each change creates a new row with validity dates, so old facts still join to what was true at the time.
- **Additive and non-additive measures**. Attendances can be summed across sites and weeks. Percentages cannot: always store the counts and calculate percentages at query time, or you'll average averages.
- **Indexes**: add indexes on the fact table's foreign keys. In `raw`, the unique constraint on the confirmed natural key (which `ON CONFLICT` needs) already provides the index. Record before and after `EXPLAIN ANALYZE` timings for one slow query in the README.

## Transformation and data quality

**Tooling**: dbt Core with the dbt-postgres adapter, plus the `dbt_utils` and `dbt_expectations` packages.

### Model layers

- **Sources** (`sources.yml`): declare every raw table with descriptions. Measure freshness on `_ingested_at`, set explicitly as `loaded_at_field`: warn after 8 days, error after 15. `_ingested_at` is set once on first insert and never touched again, so it moves exactly when a genuinely new row (a new week) lands; `_updated_at` also moves on a revision to an old row with no new week involved, which would mask a stalled pipeline that's only reprocessing old data. See [ADR 0008](adr/0008-freshness-field.md). Whether the pipeline ran at all is covered by the audit table. Measuring on `week_ending` would warn most of the week, because the latest week is normally 9 to 16 days old given PHS's 9 day lag.
- **Staging** (`stg_*`, materialised as views): one model per source. Rename to snake_case, cast types, parse dates, trim strings, standardise codes. No joins and no business logic here. `stg_ae_weekly` drops the three `Percentage*` columns from the source; marts recompute shares from the counts (additive measures), and a singular test checks the recomputed share against PHS's own percentage within rounding.
- Portable SQL from the start: use dbt cross-database macros (for example `dbt.dateadd`, `dbt.datediff`, `dbt.safe_cast`) instead of Postgres-only syntax such as `::` casts, `DISTINCT ON` and `FILTER (WHERE ...)`, so the models move to SQL Server or Fabric without rewrites.
- Override `generate_schema_name` in a project macro so dbt uses `staging`, `intermediate` and `marts` exactly. dbt's default macro concatenates the target schema with a custom schema config (for example `staging_marts`) and tries to `CREATE SCHEMA` for it; `transformer` only has `USAGE, CREATE` on the six schemas `infra/postgres/init/01_schemas.sql` creates, so an uncustomised run fails with "permission denied" the first time a model sets a custom schema.
- **Intermediate** (`int_*`): join sites to boards, attach population, derive within-4-hour counts.
- **Marts**: the star schema tables, plus analysis models:
  - `mart_board_weekly`: board totals per week, share within 4 hours computed from counts.
  - `mart_trends`: week-on-week change with LAG, rolling 4-week and 13-week figures with window frames, year-on-year using the documented rule, rank of boards per week with RANK(). Rolling shares are rolling counts divided by rolling counts, never an average of weekly percentages.
  - `mart_rates`: attendances per 100,000 population, matched to each week's own calendar year; the latest available population year is a fallback for a year with no estimate yet, not the rule for every week. Stored as `population_year`, with `used_fallback_population_year` marking which rows used the fallback.
- **Incremental models**: materialise `fct_ed_weekly` as incremental with the confirmed natural key as `unique_key` and the merge or delete+insert strategy, selecting only rows whose `_updated_at` is later than the latest already in the model, so every PHS revision is reprocessed whatever its age and unchanged rows are skipped. Carry `_updated_at` through staging into the fact. Keep reprocessing the last 8 weeks as a safety net. Explain this choice in a decision record.
- **Board and site history**: version 1 builds `dim_site` and `dim_health_board` as Type 1 (current values only). Version 2 upgrades them to SCD Type 2: past board changes are rebuilt from the lookup's own 2014 and 2019 board code columns. Exploration check (g) confirmed PHS has already restated every `HBT` value in `ae_weekly` to its current (2019-era) code, back to 2015, so the fact table itself never needs a 2014-to-2019 code translation; the SCD Type 2 rebuild is for `dim_health_board`'s own history (so a report can show "what this board used to be called/coded"), not to make the fact join correctly. See [ADR 0005](adr/0005-site-and-board-lookup-sources.md). Snapshots then capture changes going forward.
- **Macros**: at least one reusable macro, for example a safe percentage that avoids division by zero.

### Data quality tests

| Test type | Examples |
|---|---|
| Generic | `unique` and `not_null` on every primary key, and `not_null` on `_updated_at` in staging; `relationships` from fact to every dimension; `accepted_values` on board codes, and on `AttendanceCategory` (`All`, `Unplanned`, `New planned`) with severity `error` so a fourth value stops the pipeline rather than silently breaking the totals logic |
| Package tests | `dbt_utils.unique_combination_of_columns` on the confirmed natural key; `dbt_expectations.expect_column_values_to_be_between` for counts at 0 or above |
| Singular (custom SQL) | Waits over 12 hours never exceed waits over 8, which never exceed waits over 4, which never exceed attendances; within-4-hour count plus over-4-hour count equals attendances; recomputed within-4-hour share matches PHS's own percentage within rounding; no gaps in the weekly series per site, excluding site-weeks with quarantined rows |
| Component reconciliation | For every site-week, the sum of `Unplanned` and `New planned` attendances in `fct_ed_weekly` equals the `All` row in staging, so the fact's derived totals are checked against PHS's own published total |
| Ingestion reconciliation | Rows extracted equal rows loaded to raw plus rows rejected, per batch, checked from the audit table |
| Transformation reconciliation | Total attendances in raw equal the total in `fct_ed_weekly` for each week, so nothing was lost or duplicated in transformation |
| Freshness | dbt source freshness on `_ingested_at`, in scheduled runs only, never in CI (see [ADR 0008](adr/0008-freshness-field.md)) |

Set severity: `warn` for checks that shouldn't stop the pipeline, and `error` for those that should. Note each decision.

### Known PHS data issues to handle and document

- Suppressed or missing values in small counts: decide between null and zero, and explain why (null is correct: unknown is not zero). The weekly A&E resource itself has no qualifier column and zero nulls or blanks across all measure columns in the full download, so this resource has no suppression to handle; the rule is recorded for the next source that does suppress.
- Duplicate natural keys within a batch (for example `TreatmentLocation` `G405H`, week ending 2015-05-03): quarantine all copies with reason `duplicate_natural_key` before the upsert runs, rather than special-casing the site. See [ADR 0003](adr/0003-duplicate-natural-key-quarantine.md).
- `AttendanceCategory`'s `All` value is a total of the other categories present at that site-week (confirmed with zero exceptions across 18,478 multi-category site-weeks), not a peer category. Store the atomic components (`Unplanned`, `New planned`) and derive totals; never sum across all `AttendanceCategory` values. See [ADR 0001](adr/0001-fct-ed-weekly-grain.md).
- `New planned` as a distinct category starts 2020-11-08; before that date every site-week has only `All` and `Unplanned`. The dashboard should note that totals stay continuous across this date but the planned/unplanned breakdown only exists from November 2020.
- The population lookup has the same total-stored-as-a-peer-row pattern, doubled: `HB='S92000003'` (Scotland) sums the 14 real boards, and `Sex='All'` sums `Male` + `Female` (confirmed with zero exceptions across 135 and 675 combinations respectively). Unlike `ae_weekly`, this resource's own `HBQF`/`SexQF` qualifier columns mark exactly which rows are the derived totals (`'d'`). `fct_board_population` keeps `Sex = 'All'` (the board-year total this project actually needs) and excludes `HB='S92000003'` and the `Male`/`Female` rows - the opposite split from `ae_weekly`, for reasons explained in ADR 0007. See [ADR 0007](adr/0007-population-grain.md).
- Revisions to previous weeks: handled by the upsert and the incremental lookback window.
- Health board code changes over time (2014 and 2019 board codes): version 1 maps every site to its current board. Version 2 rebuilds board history from the lookup's 2014 and 2019 code columns. Confirmed by exploration check (g): `ae_weekly` itself only ever contains current (2019-era) board codes, so this history comes entirely from the board lookup, not from reconciling two code eras inside the fact.
- Sites opening, closing or changing type: the no-gaps test must allow for this. `G405H` (Queen Elizabeth University Hospital) replacing the Southern General Hospital on 2 May 2015 is a confirmed example, documented in [ADR 0003](adr/0003-duplicate-natural-key-quarantine.md) and [ADR 0005](adr/0005-site-and-board-lookup-sources.md).
- **Known limitation: `raw` never deletes.** The upsert only inserts and updates; if PHS ever withdraws a row from a published source entirely (not a revision to its values, but the row no longer appearing at all), it stays in `raw` forever with no signal that it's gone. `ae_weekly` is a full-file reload on every run (the whole resource is re-downloaded and re-validated, not a delta), so the loader does see every currently-published key on every run; detecting a withdrawal is possible, just not built. Version 2: compare the current batch's keys against `raw`'s existing keys for that source and flag (not delete - `raw` should still never lose history) any key present before but absent from the latest full-file batch, for example a `_withdrawn_at` column or a dedicated audit row.

**Code standards**: lint SQL with sqlfluff - the `jinja` templater for non-dbt SQL (`infra/postgres/init/`, `ingestion/migrations/`, no database needed), the `dbt` templater for `transform/`'s own SQL, since `jinja` has no model of dbt packages or adapter macro dispatch and can't actually parse a file calling `dbt_utils.*` or `dbt.dateadd` (see [ADR 0010](adr/0010-sqlfluff-dbt-templater.md)). The `dbt` templater needs a live database connection and `dbt deps` already run, so it's a separate `make lint-sql` step, not part of `make lint` or pre-commit. Document every model and column in YAML, and generate lineage with `dbt docs generate`.

## Orchestration, CI/CD and testing

**Orchestrator**: Dagster (in Docker Compose). Airflow is the most named in adverts, but Dagster is lighter to run locally and has first-class dbt integration (`dagster-dbt`), which makes every dbt model a visible asset with lineage. Either is accepted. Explain the choice in a decision record, and note that Azure Data Factory or Fabric pipelines would fill this role in the NHS.

- Define assets for each extract and load, then load the dbt project as assets, so dependencies run in the right order.
- Weekly schedule on Wednesdays (the day after PHS publishes), with a freshness check that warns if Tuesday's data hasn't appeared.
- Retries with backoff on extraction, and a run failure hook that writes to the audit table.
- Backfills: be able to reload any past range by partition (week), which proves the pipeline is idempotent.

### Automated tests (pytest)

- Unit tests: pagination, retry behaviour, schema validation and quarantine logic, with the API mocked using `responses` or `respx` and fixture files of real API responses.
- Integration test: use `testcontainers` to start a throwaway Postgres, run ingestion against fixtures, assert row counts and that a second run changes nothing (idempotency).
- dbt tests: run with `dbt build` (which builds and tests in dependency order).
- Aim for meaningful coverage of the ingestion package, measured with `pytest-cov`.

### Code quality

- `ruff` for Python linting and formatting, `mypy` for types, `sqlfluff` for SQL (`jinja` templater on non-dbt SQL only - the `dbt` templater needs a database, see [ADR 0010](adr/0010-sqlfluff-dbt-templater.md)).
- pre-commit hooks run these before every commit, except the dbt-templated sqlfluff check (`make lint-sql`), which needs a live database and so only runs in CI and on demand.

### CI with GitHub Actions (runs on every push and pull request)

Defined in `.github/workflows/ci.yml`.

1. Install dependencies with a cached environment (`uv`).
2. Run ruff, mypy and sqlfluff on non-dbt SQL only at this point - `transform/`'s own SQL needs step 5 to have run first.
3. Run pytest unit tests (`testcontainers` starts its own throwaway Postgres via the runner's Docker daemon for the integration tests - unrelated to the warehouse Postgres step 4 starts).
4. Start the warehouse Postgres with `docker compose up -d postgres` (schemas, roles and grants come from `infra/postgres/init/`, exactly as `make up` does locally).
5. Run the real ingest CLI against a local fixture HTTP server (`ingestion/tests/fixture_server.py`, `make ingest-fixtures`) standing in for the live CKAN API. The fixtures (`ingestion/tests/fixtures/ci/`, built from a live landing zone by `build_ci_fixtures.py`) are real PHS rows for two boards and three sites over 70 weeks, so rolling 4- and 13-week figures, year-on-year, the 53-week ISO year 2020 and both attendance categories all have values in CI, plus the duplicate-key and bad-date rows that exercise quarantine. This proves the actual CLI entry point and retry/session stack work, not just the functions pytest calls directly, without depending on opendata.nhs.scot being reachable when CI runs. Then `make dbt-build` (through the real dbt container, the same path `make run` uses). Leave dbt source freshness out of CI: `dbt build` never runs source freshness checks on its own (that's the separate `dbt source freshness` command), so there is nothing to specially exclude.
6. Run `make lint-sql` (sqlfluff with the dbt templater - see [ADR 0010](adr/0010-sqlfluff-dbt-templater.md)) now that Postgres is up and `dbt deps` has run.
7. Publish the generated dbt docs as a build artifact (always) and to GitHub Pages on the main branch (once Pages is switched on for the repository under Settings -> Pages -> Source: GitHub Actions - a one-time manual step the workflow can't make for itself).

Needs four repository secrets set once (`gh secret set CI_POSTGRES_PASSWORD`, and the same for `CI_LOADER_PASSWORD`, `CI_TRANSFORMER_PASSWORD`, `CI_REPORTER_PASSWORD`) - a `CI_` prefix, not the same names `.env.example` lists, so they're never confused with a real deployment's secrets. These only ever protect a Postgres container that exists for one workflow run and is destroyed with the runner.

A green badge in the README shows the whole platform builds and passes its tests from scratch. Scheduled production runs stay with Dagster, not GitHub Actions, since the database isn't hosted.

**Branching**: work on feature branches with pull requests, even alone. A tidy commit and PR history is evidence of how you work.

## Governance, security, observability and performance

### Security

- Secrets only in a `.env` file that is git-ignored, with a committed `.env.example` listing the variable names. In CI, use GitHub Actions secrets.
- Database roles as set out in Storage and data model, with Metabase connecting read-only.
- Pin dependency versions and enable Dependabot alerts on the repository.

### Governance

Governance section in the README. The PHS data is aggregated open data under the Open Government Licence, with no patient identifiers. Then explain what you would do differently with patient-level NHS data:

- A Data Protection Impact Assessment before any processing, and a lawful basis under UK GDPR.
- The Caldicott principles: use the minimum necessary data, with access on a need-to-know basis.
- Pseudonymisation of identifiers such as the CHI number, with the key held separately.
- Small-number suppression in outputs, to prevent re-identification.
- Role-based access, row-level security, encryption at rest and in transit, and audit logging of who accessed what.
- Retention and deletion rules.

Data catalogue and lineage: column-level descriptions in dbt YAML, an owner and source for each model, and the dbt docs lineage graph. Add a short data dictionary for the marts in plain English.

### Observability

- An `audit.pipeline_runs` table with run ID, source, start and end time, status, rows extracted, rows loaded, rows rejected, rows revised, and the error message on failure.
- dbt run results (`run_results.json`) parsed into the audit schema, so test failures are queryable.
- A small Metabase page on pipeline health: last successful run, rows per run, test failures over time. Served through a `mart_pipeline_health` dbt model built from `audit`, not by granting `reporter` direct access to `audit`. `transformer` reads `audit` (via `infra/postgres/init/03_grants.sql`) so it can build this mart and so dbt's ingestion reconciliation check can read `audit.pipeline_runs`; `reporter` stays marts-only.
- Alerting: Dagster run failure sensor posting to email or a Slack webhook. A logged alert is enough for the portfolio, with a note on how you'd wire it up in production.

### Performance and database administration

- One documented tuning example: a slow query, its `EXPLAIN ANALYZE` plan, the index you added, and the before and after timings.
- A note on `VACUUM` and `ANALYZE`, and why statistics matter for the query planner.
- A note on how you'd partition the fact table by month at larger scale, and on a backup approach with `pg_dump` (scheduled, with a tested restore).

## Serving layer and documentation

**Dashboard**: Metabase in Docker Compose, connected to marts with the read-only `reporter` role.

- Page 1, Scotland overview: weekly attendances, share within 4 hours, and waits over 8 and 12 hours, with the rolling average.
- Page 2, board comparison: boards ranked by share within 4 hours, and attendances per 100,000.
- Page 3, site drill-down: filter by board and site, with year-on-year comparison.
- Page 4, pipeline health (from Observability).
- Show the PHS caveat on the dashboard itself.

Export dashboard and question definitions through the Metabase API into `dashboards/` so they are versioned (the built-in serialization feature is paid), and add screenshots to the README.

Power BI Desktop runs only on Windows. If you want Power BI or Tableau evidence for NHS analyst roles, export marts to CSV and rebuild one page in Tableau Public, and link to it.

### README (the most-read file in the repository)

1. One-paragraph summary: the problem, the data, what the platform does.
2. Architecture diagram (Mermaid in the README, which GitHub renders).
3. Quick start: clone, copy `.env.example`, `make up`, `make run`, and the URLs for Dagster and Metabase.
4. Data model diagram and the grain of each table.
5. Data quality: the tests, the PHS issues and how each was handled.
6. Design decisions, linking to the decision records.
7. Governance section.
8. Production translation: how each part maps to Azure Data Factory, SQL Server or Fabric, and Power BI, and what changes at NHS scale.
9. Limitations and next steps.
10. CI badge and a link to the published dbt docs.

**Architecture decision records (ADRs)**: short files in `docs/adr/`, one per decision: ELT over ETL, Postgres, dbt, Dagster over Airflow, incremental lookback window, null versus zero for suppressed values, plus the ones written from the natural key exploration (fact grain, natural key, duplicate quarantine, site and board lookup sources). Each one covers the context, the decision, the alternatives and the consequences.

**Makefile targets**: `up`, `down`, `ingest`, `ingest-all`, `run`, `dbt-build`, `test`, `lint`, `docs`, `reset`. `run` is `migrate` then `ingest-all` (every source) then `dbt-build`, in that order, stopping at the first failure - the single command the definition of done and the README quick start both rely on. One command per job means anyone can run your project.

### Repository layout

Repository name: `scotland-ae-data-platform` on GitHub under `jaysmart001`.

```
scotland-ae-data-platform/
  README.md
  Makefile
  docker-compose.yml          # postgres, dagster, metabase
  .env.example
  .pre-commit-config.yaml
  pyproject.toml              # deps, ruff, mypy, pytest config
  .github/workflows/ci.yml
  infra/
    postgres/init/            # schemas, roles, grants (SQL)
    sqlserver/                # the same for the SQL Server dbt target
  ingestion/
    ae_pipeline/
      config.py
      ckan_client.py          # session, pagination, retries
      landing.py              # write raw responses to landing zone
      validate.py             # pydantic/pandera schemas, quarantine
      load.py                 # upsert into raw, row hashes
      audit.py                # pipeline_runs writes
      cli.py
    tests/
      fixtures/               # saved API responses
      test_ckan_client.py
      test_validate.py
      test_load_integration.py
  transform/                  # dbt project
    dbt_project.yml
    packages.yml
    models/
      staging/
      intermediate/
      marts/
    snapshots/
    macros/
    tests/                    # singular SQL tests
  orchestration/
    dagster_project/          # assets, schedules, sensors
  dashboards/                 # exported Metabase definitions
  tools/                      # SQL Server copy step, cross-target checksums
  docs/
    adr/
    architecture.md
    data_dictionary.md
    images/
  data/landing/                # git-ignored
```

## Build order

Version 1 is a complete, working, tested platform. Version 2 closes the gaps that matter most for NHS data engineering roles, then adds depth to the existing models. Both are planned here.

### Version 1

**Foundations**
- [ ] GitHub repository with an Issue for each task, a simple project board, and pull requests linked to issues. Repository created (public, `jaysmart001/scotland-ae-data-platform`) with branches and PRs in use; issues and a project board are still to be added
- [x] pyproject.toml, pre-commit, .env.example, Makefile, and a LICENSE file for your own code
- [x] A Dockerfile for the ingestion and dbt code, so the whole pipeline runs in containers. Verified: builds cleanly and installs all runtime dependencies
- [x] Docker Compose with the warehouse Postgres, plus separate metadata databases for Dagster and Metabase (never the warehouse, never the reporter role). Verified: all three containers start healthy; the Dagster and Metabase app containers themselves are added in the Automation and Serving layer tasks
- [x] Init scripts for schemas, roles and grants. Verified against a live container: loader can write raw/audit, transformer reads raw via default privileges but cannot write it, transformer writes the dbt schemas, reporter reads marts via default privileges but cannot touch raw or write marts

**Ingestion**
- [x] Confirm resource IDs for the weekly A&E data and the three lookups (see Sources table)
- [x] Read the data dictionary and confirm the natural key with a duplicate check, before writing the upsert. Done: `exploration/01_natural_key_check.py`, see ADRs 0001-0005
- [x] Check whether `resource_show` returns `last_modified` or only `metadata_modified`. Use the API for incremental change checks and the CSV download for full reloads, and record the choice in a decision record. See [ADR 0006](adr/0006-ae-weekly-extraction-path.md)
- [x] CKAN client with pagination, timeouts and retries
- [x] Landing zone writes, validation and quarantine
- [x] Idempotent upsert into raw on the confirmed key (with its unique constraint), updating only rows whose hash changed and setting `_updated_at`. Verified against a real Postgres (testcontainers): a second identical run inserts 0 and updates 0; changing one row updates exactly 1 and moves only its `_updated_at`
- [x] `audit.pipeline_runs` table, with the ingestion reconciliation check (extracted = loaded + rejected)
- [x] Unit tests for the client and validation

**Modelling**
- [x] dbt project and sources, with freshness on `_ingested_at` (warn after 8 days, error after 15) - see [ADR 0008](adr/0008-freshness-field.md)
- [x] Confirm which `dbt_expectations` package is maintained on dbt Hub and pin its version. `calogica/dbt_expectations` is archived; `metaplane/dbt_expectations` is the maintained fork, pinned at 0.10.10
- [x] Staging models for all four sources, written as portable SQL with dbt cross-database macros
- [x] `dim_date`, plus `dim_site` and `dim_health_board` as Type 1 (current values only), and `fct_ed_weekly` with surrogate keys. State in the grain documentation that `dim_date` is daily and the weekly fact joins on the week-ending date only
- [ ] Fallback rule: if dbt is blocking you by lunchtime on day 2, switch to ordered SQL files and keep going

**Quality and analysis**
- [x] Generic, package and singular tests
- [x] Transformation reconciliation: attendances in raw equal attendances in the fact, per week
- [x] Year-on-year rule, decided before building it: 364 days earlier (not the same ISO week number), recorded in a decision record - see [ADR 0009](adr/0009-year-on-year-rule.md)
- [x] Population rule: each week matched to its own calendar year's population estimate, falling back to the latest available year only when that exact year has no estimate yet (currently 2026); stored as `population_year` in the mart and shown on the dashboard. `fct_board_population` carries `population_year` through (grain confirmed by exploration: natural key `(Year, HB, Sex)`, fact keeps `HB != 'S92000003' AND Sex = 'All'` only - see [ADR 0007](adr/0007-population-grain.md)); `mart_rates` computes attendances per 100,000 this way, and the board comparison dashboard names the population year each rate uses
- [x] Analysis marts with LAG, rolling windows, year-on-year and rates per 100,000. Rolling shares are rolling counts divided by rolling counts, never an average of weekly percentages - `mart_trends` and `mart_rates`, proven with a hand-checked example (ADR 0009, `assert_rolling_share_equals_rolling_counts_divided`)
- [x] Incremental fact model driven by `_updated_at`, with an 8-week lookback as a safety net
- [x] `mart_pipeline_health` built from `audit.pipeline_runs` (latest run per source), so `reporter` sees pipeline health without ever being granted access to `audit` directly

**Automation**
- [x] GitHub Actions CI: ruff, mypy, sqlfluff (jinja templater for non-dbt SQL, dbt templater for transform/ after dbt deps - see ADR 0010), unit tests, Postgres service, ingest fixtures, dbt build (no freshness check in CI)
- [x] Dagster assets and weekly schedule. One asset graph (4 ingestion assets and 14 dbt assets; as of 2026-12-17, 62 of the 66 dbt data tests show as asset checks), weekly on Wednesdays 06:00 Europe/London, retries on the ingestion assets, a run failure sensor. See [ADR 0011](adr/0011-dagster-over-airflow.md)
- [x] Metabase pages for the Scotland overview, board comparison and pipeline health, with definitions exported through the API (`dashboards/`, built with `make dashboards`). Site drill-down (page 3 in the Serving layer section below) isn't built yet

**Documentation**
- [x] README with all ten parts and two Mermaid diagrams (architecture, data model). Dashboard screenshots added once Metabase was built
- [x] Open Government Licence attribution in the README and on the dashboard
- [x] Governance section and production translation to the Microsoft stack
- [x] At least four decision records - 12 ADRs
- [ ] Data dictionary for the marts (a standalone, plain-English `docs/data_dictionary.md` - the README's data model section and the published dbt docs cover this partially, but not as its own dedicated document yet)
- [x] Clean run from a fresh clone, following only the README - verified with a clone outside Desktop, Documents and Downloads: `make env`, `make up`, `make run` (every dbt model and test passing against live PHS data), `make dashboards`

### Version 2

Version 1 runs locally, on open-source tools, against about 44,000 rows, with no history of running in production. NHS Scotland boards mostly run SQL Server, Azure Data Factory and Power BI, so Version 2 starts by using those tools rather than only describing how the project would map to them. After that come a hosted deployment, a much larger dataset, and depth on the existing models.

The items below are in build order. Each one lands as its own pull request, or several if it's large, with an ADR for every decision it makes, tests, a learning log entry, and the README and this spec updated to match what was built. After any change to setup, the fresh-clone path (`make env`, `make up`, `make run`, `make dashboards`) still has to work.

Three items first planned for Version 2 shipped in Version 1: the testcontainers integration test with its idempotency check, dbt docs published to GitHub Pages, and the README's table of Microsoft equivalents.

#### 2.1 SQL Server as a second dbt target

The same dbt project runs against SQL Server through dbt-sqlserver, as well as Postgres. Locally, SQL Server 2022 runs in a container behind a Compose profile, so a plain `make up` doesn't start it. The image is x86-64 only, so on Apple Silicon it runs under Docker Desktop's Rosetta emulation. In CI it starts through the same Compose profile and `make sqlserver` as locally, on the Ubuntu runner, rather than as a GitHub Actions service container ([ADR 0013](adr/0013-sqlserver-second-dbt-target.md)).

- [x] SQL Server 2022 container behind a Compose profile, with an init step that creates the schemas and the `loader`, `transformer` and `reporter` logins with the same permissions as in Postgres (`infra/sqlserver/`)
- [x] Raw data in SQL Server, either through a documented copy step from Postgres `raw` and `audit` or by porting the loader (`MERGE` in place of `ON CONFLICT`), decided in an ADR. Copy step (`tools/sqlserver_copy.py`), [ADR 0013](adr/0013-sqlserver-second-dbt-target.md); porting the loader is a follow-up
- [x] Every dbt model and test passes on both targets, with non-portable SQL replaced by dbt cross-database macros or adapter dispatch (`transform/macros/cross_db.sql`). Postgres results were checksummed before and after the change and are identical
- [x] CI builds and tests the dbt project against both targets, and fails if any staging or mart table differs between them (`tools/target_checksums.py`)
- [x] The README's production translation table shows the dbt layer as proven on SQL Server, and lists the differences found (in ADR 0013)

#### 2.2 Incident write-ups

One file per Version 1 incident in `docs/incidents/`, each with a summary, impact, timeline, root cause, fix and prevention, written from git history, CI runs and the learning log.

- [x] The testcontainers Postgres failing only in CI, caused by an empty `POSTGRES_PASSWORD` in the job environment
- [x] The GitHub Pages deploy failures on `main`
- [x] An empty commit pushed directly to `main` to retrigger CI
- [x] The change-check watermark that stopped unchanged resources from being skipped ([ADR 0012](adr/0012-change-check-watermark-in-audit.md))
- [x] The image's virtual environment hidden by the repository bind mount
- [x] The SQL Server image corrupted while the development machine's disk was full
- [x] An index in `docs/incidents/README.md`, linked from the README

#### 2.3 Power BI report

Power BI Desktop only runs on Windows, so the report itself is built by hand there. Everything else is prepared in the repository first.

- [x] Semantic model design: tables, relationships, and the grain of each table, written as TMDL in `powerbi/` ([ADR 0014](adr/0014-powerbi-on-sqlserver-marts.md))
- [x] DAX measures that mirror the marts' logic, with shares computed from summed counts, never by averaging percentages, plus expected values and a DAX query to check them (`make powerbi-parity`)
- [x] Instructions for connecting to the SQL Server marts as `reporter` from a Windows VM, with SQL Server published on the VM network only by opt-in (`docs/powerbi/README.md`), and a check that `reporter` can read `marts` and nothing else
- [x] A checklist for the report pages
- [x] The connection proven from the VM, the model refreshed and the parity query matching (Power BI Desktop 2.161.851.0 on Windows 11 on Arm, all 189 parity values)
- [x] Switching the VM binding off, checked from Windows
- [x] The report pages themselves, with screenshots in the README

#### 2.4 Azure deployment and one Azure Data Factory pipeline

This starts with a written plan, and nothing is created in Azure until the plan is settled.

The plan is written ([docs/azure/PLAN.md](azure/PLAN.md), [ADR 0015](adr/0015-azure-deployment-and-data-factory.md), prices checked 2026-12-22) and waiting for approval. It proposes Postgres Flexible Server as the system of record, the Azure SQL Database free tier as the Data Factory destination, a Container Apps job for the weekly run, and estimates about £14 a month in steady state, or about £0.15 while the free account's 12 months of Postgres apply. Decisions recorded in the plan: the free account if eligible, default public endpoints, Postgres left running, a £10 budget with its first alert at £1, and a tear-down or move to Azure SQL Database by month 11 of the free year.

- [ ] Plan (written, not yet approved): the services (a managed database such as Azure Database for PostgreSQL or Azure SQL Database, a scheduled container job, Key Vault for secrets, Blob Storage for the landing zone), Terraform for all of it, a budget alert, the current free-tier limits, and an estimated monthly cost
- [ ] Deploy with Terraform and run the pipeline on a schedule
- [ ] One small ADF pipeline, for example one PHS source into Azure SQL Database
- [ ] Documented tear-down steps

#### 2.5 A large PHS dataset

The candidate is PHS community prescribing data, which is expected to run to around a million rows a month. Its size, structure and licence get confirmed before anything is built.

- [ ] An exploration script and natural key check, the same way `ae_weekly` was handled: prove the key, look for totals stored as peer rows, and check for duplicates and suppressed values
- [ ] Monthly incremental extraction
- [ ] The raw table partitioned by month
- [ ] A documented `EXPLAIN ANALYZE` tuning example on the full volume: the slow query, its plan, the change made, and timings before and after
- [ ] CI keeps running on small fixtures, not the full dataset

#### 2.6 Depth on the existing models

- [ ] SCD Type 2 for `dim_site` and `dim_health_board`. Past board changes are rebuilt from the lookup's own 2014 and 2019 code columns, and dbt snapshots capture changes from now on, since a snapshot can't recreate history from before it started
- [ ] Model contracts on every mart, enforcing column names and data types
- [ ] More dbt unit tests for `mart_trends`: week-on-week change, rolling windows and year-on-year
- [ ] Dagster backfills by week partition, and sensors beyond the existing run failure sensor
- [ ] dbt run results (`run_results.json`) loaded into the audit schema, with a pipeline health view of test failures over time
- [ ] Delete detection: `ae_weekly` is a full-file reload, so any key that was present before but is missing from the latest batch gets flagged, never deleted
- [ ] The site drill-down dashboard: filter by board and site, with year-on-year comparison

If time runs short, cut in this order: dashboard polish, then Dagster (keep `make run`), then CI. Never cut the tests, the data model or the README.

## Definition of done

The project is finished when all of these are true:

- [ ] A fresh clone runs end to end with `make up` and `make run`, following only the README
- [ ] Running the pipeline twice changes nothing (idempotent)
- [ ] All dbt tests pass, and at least one test was seen to catch a real data problem
- [ ] The CI badge is green
- [ ] Every model and column is documented, with the grain stated for each fact table
- [ ] Every design choice has a reason you can explain without notes

### Sources

- Weekly A&E Activity and Waiting Times, Public Health Scotland open data
- Weekly A&E resource and data dictionary
- PHS A&E activity: release schedule and caveats
