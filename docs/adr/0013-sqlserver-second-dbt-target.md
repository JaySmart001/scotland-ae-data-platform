# 0013: SQL Server as a second dbt target, fed by a copy from Postgres

## Status

Accepted.

## Context

NHS Scotland boards mostly run Microsoft SQL Server. Until now the README's production translation table said the dbt project "would map to" dbt-sqlserver, which was a claim nobody had tested. Moving it from a claim to something proven needs three things: SQL Server running locally and in CI, the raw data dbt reads present in SQL Server, and evidence that the models produce the same numbers there, not only that they build.

Checked before deciding anything:

- dbt-sqlserver 1.12.3 requires `dbt-core>=1.12.0,<2.0`, which fits the dbt-core 1.12.8 this project already resolves.
- SQL Server 2022 publishes only x86-64 images. On Apple Silicon it starts in a few seconds under Docker Desktop's Rosetta emulation and answers queries normally. On the GitHub Actions Ubuntu runner it runs natively.
- `python:3.12-slim` is built on Debian 13, and Microsoft publishes ODBC Driver 18 (`msodbcsql18`) for Debian 13 on both arm64 and amd64.

## Decision

**Scope.** Only the dbt layer runs on SQL Server. Ingestion, Dagster and Metabase stay on Postgres, which remains the system of record.

**Raw data: a copy step, not a second loader.** `tools/sqlserver_copy.py` (`make sqlserver-copy`) copies exactly what dbt reads: the four raw sources and `audit.pipeline_runs`. It reads Postgres in one repeatable-read snapshot and writes SQL Server as `loader`. Every table is dropped, recreated from the Postgres column definitions and refilled, all in one SQL Server transaction, followed by a row count check per table. SQL Server column types are sized from the data: text becomes `nvarchar(4000)` (or `nvarchar(max)` past that), and an unconstrained Postgres `numeric` becomes `decimal(p, s)` with the widest integer part and scale actually present. A type with no mapping, or a number too wide for `decimal(38)`, fails the copy rather than rounding.

**Driver: ODBC Driver 18 through pyodbc** (`dbt-sqlserver[pyodbc]`). ODBC is the standard way SQL Server is reached from Linux tooling, and it's the driver most SQL Server environments already have installed and approved. Driver 18 encrypts every connection by default and checks the server's certificate. The local and CI containers present a self-signed certificate, so they connect with `TrustServerCertificate=yes` (`SQLSERVER_TRUST_SERVER_CERTIFICATE` in `.env`, defaulting to `no` everywhere in code). The traffic is still encrypted, but the client no longer verifies who it's talking to. That's acceptable for a container on the same machine or runner. It isn't acceptable in production, where it would allow a man-in-the-middle: a production server presents a certificate from a trusted authority (Azure SQL Database does this already), and the client connects with `Encrypt=yes;TrustServerCertificate=no`.

**Locally:** SQL Server 2022 Developer edition (free, licensed for development and testing only), pinned to `2022-CU28-GDR1-ubuntu-22.04` behind a `sqlserver` Compose profile, so `make up` doesn't start it. A one-shot `sqlserver-init` service runs `infra/sqlserver/init.sql` through `sqlcmd`. It creates the database, the same six schemas and the same three logins as Postgres, and is safe to run again. `make sqlserver` runs the whole sequence: start, init, copy, `dbt build --target sqlserver`, compare.

**In CI:** the same `make sqlserver`, after the Postgres build, rather than a GitHub Actions service container. The workflow already starts its Postgres through Docker Compose, so this keeps CI on the exact path a developer runs locally. The SQL Server passwords protect a container that exists for one run, so the job generates them, masks them and passes them through `GITHUB_ENV` instead of storing more repository secrets.

**Portable SQL.** Where dbt's own cross-database macros don't cover a construct, a small dispatched macro in `transform/macros/cross_db.sql` does. Its `default__` version renders exactly the Postgres SQL the models used before, so Postgres results can't change. The `sqlserver__` version is the T-SQL equivalent.

**Proof of equal results.** `tools/target_checksums.py` records, for every staging and mart relation: the row count, and per column the sum of every number, the count of true values, min, max and distinct count of every date and timestamp, and non-null and distinct counts of text. Surrogate keys are left out of the comparison, since their bytes are database-specific in principle. `make compare-targets` takes this snapshot on both targets and fails on any difference. On the live PHS data, both targets agree on all 311 checksums across 14 relations. The same tool proved the portability refactor left Postgres unchanged: snapshots taken before and after the change, and after a full refresh, were identical.

## Differences found

| Area | Postgres | SQL Server | Handled by |
|---|---|---|---|
| Nested CTEs | Allowed | `WITH` can't appear inside another CTE, so `dbt_utils.date_spine` (which emits its own `WITH`) fails inside `dim_date` | A flat cross join of digits in `dim_date` |
| `GROUP BY 1, 2` | Allowed | Not allowed | Column names, in one model and three tests |
| Booleans as columns | `boolean` | No boolean type | `as_boolean()` returns `bit` |
| ISO year and week | `extract(isoyear/week ...)` | `datepart(iso_week, ...)`, no ISO year | `iso_year()` (year of the ISO week's Thursday), `iso_week()` |
| Date arithmetic | `date - date`, `extract(epoch ...)`, `interval` | `datediff`, `dateadd` | `dbt.datediff`, `seconds_between()`, `years_from_today()` |
| `current_date`, `now()` | Built in | No `current_date` in 2022; `sysdatetimeoffset()` | `years_from_today()`, `now_with_time_zone()` |
| `timestamp` type | A date and time | A synonym for `rowversion` | `dbt.type_timestamp()` |
| Default privileges | `ALTER DEFAULT PRIVILEGES` needed for future tables | A schema-level grant covers future tables | Schema-level grants in `init.sql` |
| Replacing a table | No extra permission | dbt-sqlserver reads `sys.sql_expression_dependencies`, which only `db_owner` can read by default | `SELECT` on that view plus `VIEW DEFINITION` on the six schemas, for `transformer` only |
| Ownership chaining | n/a | Every schema is owned by `dbo`, so a view in `marts` over `raw` would let `reporter` read `raw` | All marts are tables, noted in `init.sql` |
| Passwords | Any value | Must contain three of upper case, lower case, digits and symbols | `make env` adds a fixed `-Aa1` suffix to SQL Server passwords |
| Init scripts | `docker-entrypoint-initdb.d` | No equivalent | A one-shot `sqlserver-init` service |
| A predicate as a column in a package test | dbt_expectations' `expression_is_true` works | No boolean type, so it fails to compile | A `sqlserver__expression_is_true` override, found first through `dispatch` |
| `datetimeoffset` from Python | n/a | pyodbc can't fetch it (ODBC type -155) | The checksum query converts to UTC `datetime2` on the server; the copy sends timestamps as ISO strings with their offset |

Two image-build findings: Microsoft's Debian 13 repository is signed with a newer key than the long-standing `microsoft.asc`, so the image installs it with Microsoft's `packages-microsoft-prod.deb`. The driver also links against `libgssapi_krb5.so.2`, which `--no-install-recommends` leaves out, and unixODBC then reports the driver library itself as "file not found". The image installs `libgssapi-krb5-2` by name.

**Packages.** The dbt_utils macros this project uses (`generate_surrogate_key`, `unique_combination_of_columns`) need nothing extra: they dispatch to cross-database macros that dbt-sqlserver implements itself. dbt_expectations does need help. Its `expect_column_values_to_be_between` is built on `expression_is_true`, which selects the predicate as a column and filters on `expression = true`, and T-SQL has no boolean type to hold it. `tsql-utils`, the package that used to supply shims like this, has been archived since September 2024 (last release 1.2.0). So instead, this project has a `sqlserver__expression_is_true` in `transform/macros/dbt_expectations_sqlserver.sql`, and a `dispatch` entry in `dbt_project.yml` that looks there before the package. The override returns 1, 0 or null instead of true, false or null, so a null value is still not counted as a failure. It has no `default__` version, so Postgres keeps the package's own SQL. With deliberately broken data, the range tests fail on both databases with identical failure counts. On SQL Server, `generate_surrogate_key` hashes with `hashbytes('md5', convert(varchar(8000), ...))`, which for the ASCII codes used here gives byte-identical keys to Postgres (`A101H` hashes to `4234f5d8...` on both). A non-ASCII value would not be safe, because converting `nvarchar` to `varchar` can replace characters.

## Alternatives considered

**Port the loader to SQL Server** (`MERGE` in place of `INSERT ... ON CONFLICT`, `sp_getapplock` in place of the advisory lock, bulk insert in place of `COPY`, plus the migrations and audit writes). Rejected for now. That's a second implementation of everything ADRs 0003, 0006 and 0012 describe, to prove a layer this decision isn't about. It's the right follow-up if SQL Server ever becomes the system of record.

**mssql-python** (`dbt-sqlserver[mssql]`), Microsoft's newer driver, which bundles its own native library and needs no system ODBC install. Simpler image, but less familiar in existing SQL Server environments and much younger than ODBC Driver 18.

**A GitHub Actions service container** for SQL Server. Works, but it would make CI's route to SQL Server different from the local one, while every other service in CI already starts through Compose.

**dbt-fabric** for Microsoft Fabric's warehouse. Needs a Fabric capacity, which costs money. dbt-sqlserver against SQL Server 2022 covers the T-SQL differences that matter here.

## Consequences

- CI builds and tests the dbt project twice and compares the results. The README's production translation table can say the dbt layer is proven on SQL Server.
- SQL Server's data is a copy, only as fresh as the last `make sqlserver`. Dagster never touches it.
- A new model has to build on both targets. Postgres-only syntax now fails CI instead of passing until someone tries SQL Server.
- CI compares the two targets on 70 weeks of real PHS rows for two boards and three sites (`ingestion/tests/fixtures/ci/`), so rolling windows, year-on-year, ISO weeks and ranking are compared on real values, not on nulls. The full-volume comparison is `make sqlserver` against the live data.
- `infra/sqlserver/init.sql` isn't linted. sqlfluff's T-SQL dialect could cover it later.
- Follow-up: port the loader if SQL Server needs to be loaded directly rather than copied into.
