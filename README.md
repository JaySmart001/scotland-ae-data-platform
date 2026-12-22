# Scotland A&E Data Platform

An end-to-end ELT platform for Public Health Scotland's weekly Emergency Department statistics. A Python package extracts and lands the data, Postgres holds it with idempotent upserts and audited runs, dbt models it into a tested star schema, and the marts answer one question: how are attendances and waits over 4, 8 and 12 hours changing by hospital and health board, week on week and against the same week last year?

[![CI](https://github.com/JaySmart001/scotland-ae-data-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/JaySmart001/scotland-ae-data-platform/actions/workflows/ci.yml)
[dbt docs (lineage, every model and column)](https://jaysmart001.github.io/scotland-ae-data-platform/)

| | |
|---|---|
| Sources | 4 (weekly A&E activity, A&E sites, health board codes, NRS population estimates) |
| A&E activity history | around 44,000 rows, week ending 2015-02-22 onward (grows weekly as PHS publishes) |
| dbt models | 14 (4 staging views, 4 dimensions, 2 facts, 4 marts) |
| Tests | 76: 75 data tests (generic, package and singular) plus 1 dbt unit test |
| Ingestion test coverage | 100% of the Python package, against a real Postgres (`testcontainers`) |
| CI | ruff, mypy, sqlfluff, pytest, a full dbt build on Postgres and again on SQL Server with the results compared, the Power BI model and `reporter`'s permissions checked against SQL Server, all on every push, against 70 weeks of real PHS rows for two boards so every rolling and year-on-year figure has values |
| SQL Server | The same dbt project runs on SQL Server 2022, with every staging and mart table matching Postgres on 311 checksums ([ADR 0013](docs/adr/0013-sqlserver-second-dbt-target.md)) |
| Dashboards | 3 (Scotland overview, board comparison, pipeline health), built from `dashboards/*.json` with `make dashboards` |
| Orchestration | Dagster, one asset graph from ingestion through dbt, weekly schedule plus a failure sensor |

Every non-obvious design decision is recorded in [docs/adr/](docs/adr/), so I'm not relying on memory to explain why things are the way they are.

## What the data taught me

These are the findings that actually changed how a model or test got built, each backed by a decision record with the evidence behind it.

PHS's own `All` category in the weekly activity data is a total, not a category. Every multi-category site-week's `Unplanned` plus `New planned` sums to exactly the published `All` row, with zero exceptions across 18,478 site-weeks checked. Storing `All` alongside its own components would double-count every total the moment someone wrote `SUM(attendances)` without knowing to exclude it, so `fct_ed_weekly` stores only the atomic categories and derives totals. See [ADR 0001](docs/adr/0001-fct-ed-weekly-grain.md).

There's one real duplicate natural key in the data, and it has a reason. Site `G405H`, week ending 2015-05-03, appears twice under the confirmed natural key. It isn't bad data: the A&E sites lookup's own `Comments` column records that Queen Elizabeth University Hospital replaced the Southern General Hospital on 2 May 2015, the day before that week ends. It's handled by a generic duplicate-key quarantine rule, not a special case for one site. See [ADR 0003](docs/adr/0003-duplicate-natural-key-quarantine.md) and [ADR 0005](docs/adr/0005-site-and-board-lookup-sources.md).

The population lookup has the same total-stored-as-a-peer-row pattern, doubled. `HB='S92000003'` (Scotland) sums the 14 real boards, and `Sex='All'` sums `Male` plus `Female`. Confirmed with zero exceptions across 135 and 675 combinations respectively, and unlike `ae_weekly`, this resource's own qualifier columns mark exactly which rows are the derived totals. `fct_board_population` keeps the opposite split from `ae_weekly`, for a reason worth documenting because it looks inconsistent otherwise. See [ADR 0007](docs/adr/0007-population-grain.md).

PHS revises its own past weeks, sometimes months back. The loader doesn't treat this as an error: an upsert keyed on the confirmed natural key, driven by a row hash over the business columns, updates only the rows that actually changed and leaves the rest alone. `fct_ed_weekly`'s incremental filter picks up a revision to a week of any age, with a rolling lookback as a safety net.

2020 has 53 ISO weeks in this data, not 52. Year-on-year comparison by "the same ISO week number" breaks across exactly that kind of year boundary, which I confirmed by checking `extract(isoyear from week_ending)` against the real data before deciding anything. The fix, 364 days earlier instead of a week-number match, sidesteps the problem rather than special-casing it. See [ADR 0009](docs/adr/0009-year-on-year-rule.md).

## Architecture

```mermaid
flowchart LR
    CKAN["PHS CKAN API\nopendata.nhs.scot"] -->|extract, paginate, retry| Landing["Landing zone\ndata/landing/ - immutable JSON/CSV"]
    Landing -->|validate, quarantine| Raw[("raw schema\nidempotent upsert, row hash,\n_batch_id, audit trail")]
    Raw -->|dbt staging| Staging[("staging schema\nclean, typed, one view per source")]
    Staging -->|dbt marts| Marts[("marts schema\nstar schema: dims, facts, trends, rates")]
    Marts --> Dashboard["Metabase\nScotland overview, board comparison, pipeline health"]
    Raw -.->|make sqlserver: copy raw and audit| SQLServer[("SQL Server 2022, optional\nsame dbt project,\nresults compared with Postgres")]
    Orchestrator["Dagster\nweekly schedule, retries, failure sensor"] -->|schedules, retries| CKAN
    Orchestrator --> Raw
    Orchestrator --> Marts
```

Every arrow in this diagram exists and is tested today - ingestion, dbt, the dashboard and the schedule driving all of it.

## Prerequisites

Docker Desktop and `make` are all the Quick start needs - everything runs in containers. `uv` is only needed for running tests or linting directly on the host (see the targets table below).

> **macOS note:** clone somewhere other than Desktop, Documents or Downloads. macOS blocks Docker Desktop from reading and writing inside those three folders by default, which makes Postgres fail on startup with `could not read from input file: Input/output error`. Either clone elsewhere (e.g. `~/code/`), or grant Docker access under System Settings → Privacy & Security → Files and Folders.

## Quick start

```bash
git clone https://github.com/JaySmart001/scotland-ae-data-platform.git
cd scotland-ae-data-platform
make env                    # creates .env from .env.example with random passwords, never overwrites an existing one
make up                     # starts every container: warehouse Postgres, Metabase, Dagster
make run                    # migrate -> ingest every source from the live API -> dbt build, stops on first failure
make dashboards             # builds all three Metabase dashboards through the API - no clicking required
```

`make run` ingests all four sources from the real PHS API and builds the full star schema. It takes a couple of minutes and needs no further input. `make up` also starts Metabase (http://127.0.0.1:3000) and the Dagster webserver (http://127.0.0.1:3001), where the weekly schedule and the asset graph are visible immediately - but Metabase has no dashboards until `make dashboards` runs. Other useful targets:

| Target | What it does |
|---|---|
| `make env` | creates `.env` from `.env.example` with random passwords filled in, without touching an existing `.env` |
| `make test` | Python unit and integration tests (`testcontainers` spins up a real throwaway Postgres) |
| `make lint` | ruff, mypy, sqlfluff (non-dbt SQL) |
| `make lint-sql` | sqlfluff on the dbt SQL, with the dbt templater (needs `make up` first) |
| `make dbt-build` | just the dbt layer, against whatever is already in `raw` |
| `make docs` | generates dbt docs locally into `transform/target` |
| `make dashboards` | builds every Metabase dashboard from `dashboards/*.json` through the API, in its own container - no clicking, no uv required |
| `make reset` | tears everything down, including the database volumes |
| `make sqlserver` | runs the dbt layer on SQL Server too: starts it, copies `raw` and `audit` across, builds and tests, then compares every table with Postgres (needs `make run` first) |
| `make powerbi-check` | checks the Power BI model in `powerbi/` against the rules Power BI enforces on opening it, and against the SQL Server marts it imports (needs `make sqlserver` first) |
| `make powerbi-parity` | writes the values the Power BI measures should return, and the DAX query that checks them |

### The dbt layer on SQL Server

NHS Scotland boards mostly run SQL Server, so the same dbt project also runs on SQL Server 2022 as a second target. Only the dbt layer runs there. Ingestion, Dagster and Metabase stay on Postgres, and `make sqlserver` copies across the tables dbt reads. It then runs `dbt build --target sqlserver` and compares row counts and sums of every measure in every staging and mart table against Postgres, failing on any difference. CI does the same on every push. SQL Server sits behind a Compose profile, so `make up` doesn't start it. The image is x86-64 only, so on Apple Silicon it runs under Docker Desktop's Rosetta emulation. If your `.env` predates this, copy the `SQLSERVER_` lines from `.env.example` and fill in the passwords. Each one needs upper case, lower case and a digit. See [ADR 0013](docs/adr/0013-sqlserver-second-dbt-target.md) for the decisions and every difference I found between the two databases.

### Power BI

The Power BI model reads the SQL Server marts as `reporter`, which can read `marts` and nothing else. `make sqlserver` now ends by proving that, trying every table in the database as `reporter`. The whole semantic model is in the repository as TMDL text (`powerbi/ScotlandAE.SemanticModel/`): a star schema in Import mode, `dim_date` marked as the date table, and DAX measures that mirror the marts. Shares are always computed from summed counts, rolling windows are blank until full, year-on-year looks 364 days back, and rates divide by the population of the same board-weeks. Power BI Desktop only runs on Windows, so it runs in a VM, and SQL Server can be published on the Mac's VM network address by setting `SQLSERVER_BIND_ADDRESS`. `make sqlserver-up` refuses any address that would reach beyond the Mac. Connection steps, the measures, the parity check and the page checklist are in [docs/powerbi](docs/powerbi/README.md), and the decisions are in [ADR 0014](docs/adr/0014-powerbi-on-sqlserver-marts.md). No data is ever committed (`*.pbix` and the project's data cache are ignored).

The three report pages mirror the Metabase dashboards and were built in Power BI Desktop in a Windows 11 on Arm VM, refreshed from SQL Server as `reporter`. Before building them I ran the parity query in Desktop, and all 189 values matched what the warehouse says they should be. Each page carries PHS's caveat, the note on the planned/unplanned breakdown, the latest week and the Open Government Licence attribution. The pipeline status is coloured by a measure (`Status colour`), since conditional formatting rules on a text column only offered numeric conditions.

**Scotland overview**

![Power BI Scotland overview page](docs/images/powerbi_scotland_overview.png)

**Board comparison**, with Scotland's own rate as the table's total row

![Power BI board comparison page](docs/images/powerbi_board_comparison.png)

**Pipeline health**

![Power BI pipeline health page](docs/images/powerbi_pipeline_health.png)

## Data model

Grain is the first thing I decide for every fact table, before writing any SQL. Mixing grains is the most common modelling bug, and every table below states its own.

```mermaid
erDiagram
    dim_date ||--o{ fct_ed_weekly : "date_key"
    dim_site ||--o{ fct_ed_weekly : "site_key"
    dim_health_board ||--o{ fct_ed_weekly : "board_key"
    dim_attendance_category ||--o{ fct_ed_weekly : "attendance_category_key"
    dim_health_board ||--o{ fct_board_population : "board_key"

    dim_date {
        string date_key PK
        date full_date
        int iso_year
        int iso_week
        int financial_year
        boolean is_winter
    }
    dim_site {
        string site_key PK
        string site_code
        string site_name
        string health_board_code
        string status
    }
    dim_health_board {
        string board_key PK
        string board_code
        string board_name
    }
    dim_attendance_category {
        string attendance_category_key PK
        string attendance_category
    }
    fct_ed_weekly {
        string date_key FK
        string site_key FK
        string board_key FK
        string attendance_category_key FK
        date week_ending
        int number_of_attendances
        int number_within_4_hours
        int number_over_4_hours
        int number_over_8_hours
        int number_over_12_hours
    }
    fct_board_population {
        string board_key FK
        int population_year
        int population
    }
```

`fct_ed_weekly`'s grain is (site, week ending, attendance category), the confirmed natural key, and it excludes `attendance_category = 'All'`, which is a total of the other two categories, not a peer (ADR 0001). `fct_board_population`'s grain is (board, year), excluding the Scotland total row and the `Male`/`Female` rows (ADR 0007).

On top of the star schema:

- `mart_board_weekly`: board totals per week, share within 4 hours computed from the summed counts, never from an average of site-level percentages.
- `mart_trends`: week-on-week change, rolling 4- and 13-week counts and shares, year-on-year (ADR 0009), and each board's rank by share within 4 hours within its own week.
- `mart_rates`: attendances per 100,000 population, matched to each week's own calendar year, with a documented fallback for a year with no estimate yet.
- `mart_pipeline_health`: the latest ingestion run per source, plus last successful run and days since. This is the only way `reporter` (and Metabase) ever sees pipeline health, without being granted access to the `audit` schema directly.

## Data quality

| Test type | What it checks |
|---|---|
| Generic | `unique`/`not_null` on every key and every measure column feeding an arithmetic test; `accepted_values` on `attendance_category` and `sex`, severity `error` |
| Package (`dbt_utils`, `dbt_expectations`) | Natural-key uniqueness on every model that has one; `relationships` from every fact to every dimension it joins to; every count zero or above, every share within 4 hours between 0 and 100, and rates per 100,000 never negative |
| Singular | Components sum to PHS's own `All` total; within-4h + over-4h = attendances; wait bands are ordered (over12 ≤ over8 ≤ over4); recomputed percentages match PHS's own within rounding; transformation reconciliation per week; boards sum to the Scotland population row; each board's weekly series has no gaps; `prior_year_week_ending` is always exactly 364 days before `week_ending` |
| Unit test (dbt 1.8+) | Fixed input rows proving a rolling share is rolling counts divided, not an average of weekly percentages, with the calculation worked through in the test's own description |

Every reconciliation-style test uses a `full outer join` with `is distinct from`, not a plain `join`/`!=`. An inner join silently drops a row that exists on only one side before the `where` clause runs, which is the exact failure a reconciliation test exists to catch. I proved this directly rather than assuming it: deleted a real week from `fct_ed_weekly` mid-development, confirmed the old-style test stayed green on that corrupted data, then confirmed the fixed version correctly failed.

A row that fails validation, or a natural key duplicated within a batch, goes to `raw.rejected_rows` with a reason instead of being dropped silently. The pipeline keeps running, and the audit table's reconciliation check (rows extracted equals rows loaded plus rows rejected) fails the whole run if the numbers don't add up.

Known PHS data issues and how each is handled:

| Issue | Handling |
|---|---|
| `AttendanceCategory`'s `All` is a total, not a peer | Store only the atomic categories, derive totals ([ADR 0001](docs/adr/0001-fct-ed-weekly-grain.md)) |
| One duplicate natural key (`G405H`, a site replacement) | Generic batch-level quarantine, not a special case ([ADR 0003](docs/adr/0003-duplicate-natural-key-quarantine.md)) |
| No suppression/qualifier column in `ae_weekly` | Rule recorded (null, never zero, for the next source that does suppress) for when it's needed ([ADR 0004](docs/adr/0004-null-versus-zero-for-suppressed-values.md)) |
| Population totals stored as peer rows, in two dimensions at once | Opposite exclusion rule from `ae_weekly`, documented because it looks inconsistent otherwise ([ADR 0007](docs/adr/0007-population-grain.md)) |
| Health board codes changed in 2019 | `ae_weekly` itself only ever carries current-era codes, so no translation is needed in the fact, only in the board dimension's own history (version 2) |
| Revisions to past weeks | Idempotent upsert plus an incremental lookback window, proved with `testcontainers`: a second identical run changes nothing, a changed row updates exactly one row |
| 53-week ISO years | Year-on-year by day offset, not week number ([ADR 0009](docs/adr/0009-year-on-year-rule.md)) |

## Design decisions

Every ADR covers context, the decision, alternatives considered and consequences.

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-fct-ed-weekly-grain.md) | `fct_ed_weekly` stores atomic `AttendanceCategory` rows, not `All` |
| [0002](docs/adr/0002-ae-weekly-natural-key.md) | The natural key for `ae_weekly` excludes `DepartmentType` |
| [0003](docs/adr/0003-duplicate-natural-key-quarantine.md) | Quarantine duplicate natural keys as a generic batch rule |
| [0004](docs/adr/0004-null-versus-zero-for-suppressed-values.md) | Null, never zero, for missing or suppressed values |
| [0005](docs/adr/0005-site-and-board-lookup-sources.md) | Site and health board lookup resources, and why not the generic hospital-codes lookup |
| [0006](docs/adr/0006-ae-weekly-extraction-path.md) | Extraction method is chosen by resource size, not one method for everything |
| [0007](docs/adr/0007-population-grain.md) | `fct_board_population` excludes the Scotland and all-sex total rows |
| [0008](docs/adr/0008-freshness-field.md) | Source freshness is measured on `_ingested_at`, not `_updated_at` |
| [0009](docs/adr/0009-year-on-year-rule.md) | Year-on-year is 364 days earlier, not the same ISO week number |
| [0010](docs/adr/0010-sqlfluff-dbt-templater.md) | sqlfluff lints dbt SQL with the dbt templater, not the jinja templater |
| [0011](docs/adr/0011-dagster-over-airflow.md) | Dagster over Airflow, and why one code location holding both the `loader` and `transformer` credentials isn't a least-privilege gap |
| [0012](docs/adr/0012-change-check-watermark-in-audit.md) | The change-check watermark lives in `audit.pipeline_runs`, not in `raw`'s own rows |
| [0013](docs/adr/0013-sqlserver-second-dbt-target.md) | SQL Server as a second dbt target, fed by a copy from Postgres, with results compared table by table |
| [0014](docs/adr/0014-powerbi-on-sqlserver-marts.md) | Power BI reads the SQL Server marts as `reporter`, from a Windows VM, with the model written as TMDL in the repository |
| [0015](docs/adr/0015-azure-deployment-and-data-factory.md) | Proposed: an Azure deployment (Postgres Flexible Server, a Container Apps job, Key Vault, Blob Storage) and one Data Factory pipeline into the Azure SQL Database free tier, with costs checked before anything is created |

`learning_log.md` is a shorter, separate record of the bugs behind these decisions, and a few that didn't need a full ADR. [docs/incidents/](docs/incidents/README.md) has blameless write-ups of what went wrong while building and running it, with timelines from git history and CI runs, including the two that are still open.

## Dashboard and orchestration

Metabase connects to the warehouse with the `reporter` role only, so it can read `marts` and nothing else - confirmed directly against a live container, not just by reading the grant scripts. Every dashboard, question and the warehouse connection itself are built by `make dashboards` through the Metabase API, from the definitions in `dashboards/`, so a fresh clone gets the same three pages with no clicking.

Site drill-down (filter by board and site, with year-on-year comparison) is the one dashboard page from the original design not built yet - see [Limitations and next steps](#limitations-and-next-steps).

Dagster schedules the whole pipeline now: one job, running ingestion then dbt in that order because the asset graph says so, not because of where a schedule happens to call them. `dagster-dbt` turns every dbt model, source and test into an asset and an asset check, and the four ingestion assets share the same asset key `dagster-dbt` already gives each dbt source (`["raw", "ae_weekly"]` and so on), so the two halves of the pipeline connect into one graph with no extra wiring. The job runs weekly, Wednesdays at 06:00 Europe/London (PHS publishes Tuesdays), with retries on the ingestion assets and a sensor that logs a run failure clearly. See [ADR 0011](docs/adr/0011-dagster-over-airflow.md) for why Dagster over Airflow, and why the one code location holding both the `loader` and `transformer` credentials isn't a least-privilege gap.

![Dagster asset graph](docs/images/dagster_asset_graph.png)

**Scotland overview** - weekly attendances, share seen within 4 hours, waits over 8 and 12 hours, and weekly against 13-week rolling share within 4 hours, all summed across every board rather than averaged across them.

![Scotland overview dashboard](docs/images/scotland_overview.png)

**Board comparison** - every board ranked on its 13-week rolling share within 4 hours (a single week is too noisy for a small board), and attendances per 100,000 population, with a caption noting which boards are using a fallback population year because 2026's isn't published yet.

![Board comparison dashboard](docs/images/board_comparison.png)

**Pipeline health** - the latest ingestion run per source and whether any run is stuck, from `mart_pipeline_health`, read by `reporter` without ever being granted access to `audit` directly.

![Pipeline health dashboard](docs/images/pipeline_health.png)

## Governance

The PHS data used here is aggregated, open data under the Open Government Licence, with no patient identifiers, so there's no personal data in this project to protect. If this were patient-level NHS data instead, the project would need a Data Protection Impact Assessment before any processing and a documented lawful basis under UK GDPR, the Caldicott principles (use the minimum data necessary, access on a need-to-know basis, with a named Caldicott Guardian accountable for it), pseudonymisation of identifiers such as the CHI number with the mapping key held separately from the data itself, small-number suppression in every output to prevent re-identification from low counts, role-based access and row-level security on top of the schema-level roles already here, encryption at rest and in transit, audit logging of who accessed what rather than just what the pipeline did, and documented retention and deletion rules, including how a deletion request would actually be carried out across raw, staging and marts.

Metabase's own anonymous usage tracking and update checks are both switched off (`MB_ANON_TRACKING_ENABLED`, `MB_CHECK_FOR_UPDATES` in `docker-compose.yml`). Neither would send PHS data itself, but a project reporting on health data shouldn't phone home anything at all by default if turning it off costs nothing. Dagster's own telemetry is switched off the same way, in `orchestration/dagster.yaml`.

## Production translation

This runs on open-source tools, but NHS Scotland boards commonly run a Microsoft stack. The dbt layer is proven on SQL Server 2022: the same project builds and passes every test there, and CI compares its output with Postgres table by table. Where Postgres and T-SQL differ, the models use dbt's cross-database macros or small dispatched macros of their own (ADR 0013 lists every difference). The rest of the table below is still a mapping, not something I've run.

| This project | Would map to |
|---|---|
| PostgreSQL | SQL Server: proven for the dbt layer ([ADR 0013](docs/adr/0013-sqlserver-second-dbt-target.md)). Azure SQL or Microsoft Fabric's warehouse for a hosted version |
| `psycopg` + `ON CONFLICT ... DO UPDATE` | `MERGE` |
| dbt-postgres | dbt-sqlserver: proven, same project, `make sqlserver`. dbt-fabric for Fabric, not tried |
| Dagster | Azure Data Factory or a Fabric pipeline (see [ADR 0011](docs/adr/0011-dagster-over-airflow.md) for the gap between them) |
| Metabase | Power BI: the semantic model and the three report pages are built on the SQL Server marts ([ADR 0014](docs/adr/0014-powerbi-on-sqlserver-marts.md)), and the Metabase dashboards stay as the open-source equivalent |
| GitHub Actions | Azure DevOps Pipelines |

## Limitations and next steps

`raw` never deletes. The upsert only inserts and updates, so if PHS ever withdrew a row entirely, rather than revising it, nothing would currently flag it. Since `ae_weekly` is a full-file reload every run, detecting this is possible by comparing each batch's keys against what's already in `raw` and flagging anything missing. Not built yet.

Metabase's site drill-down page (filter by board and site, with year-on-year comparison) is still outstanding; the other three pages are built. Dagster's backfills by week partition are a Version 2 item - today a gap gets fixed by re-running the job, not by backfilling a specific range.

Beyond that: SCD Type 2 for `dim_site` and `dim_health_board`, rebuilt from the lookup's own 2014/2019 code history, model contracts on every mart, more dbt unit tests for the rolling-window logic in `mart_trends`, and a documented `EXPLAIN ANALYZE` tuning example.

On SQL Server, only the dbt layer runs, against a copy of Postgres's `raw` and `audit` tables. Loading SQL Server directly would mean porting the loader (`MERGE` instead of `ON CONFLICT`), which isn't built.

## Attribution

Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/), sourced from Public Health Scotland.

PHS's own caveat: these weekly statistics should not be used to monitor performance against the 4-hour A&E access standard, because they cover most but not all A&E activity. This project reports "share seen within 4 hours", never "meeting the 4-hour target".

This project's own code is MIT-licensed, see [LICENSE](LICENSE).
