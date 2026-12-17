.PHONY: env up down reset migrate ingest ingest-all ingest-fixtures run dbt-build test lint lint-sql docs dashboards sqlserver sqlserver-up sqlserver-copy dbt-build-sqlserver compare-targets sqlserver-reporter-check powerbi-check powerbi-parity

# Copies .env.example to .env, filling every empty *_PASSWORD with a
# random value (head -c /dev/urandom, not openssl or python - already
# on macOS and Linux by default, so this needs nothing beyond what the
# Quick start's own Prerequisites already require) and
# METABASE_ADMIN_EMAIL with admin@example.com. SQL Server passwords get
# a fixed -Aa1 suffix on top, since SQL Server refuses a password that
# lacks three of upper case, lower case, digits and symbols, and a random
# alphanumeric string occasionally has no digit. Never overwrites an
# existing .env - a second run leaves whatever values are already
# there alone.
env:
	@if [ -f .env ]; then \
		echo ".env already exists, leaving it as is"; \
	else \
		awk '{ \
			if ($$0 ~ /^SQLSERVER_.*_PASSWORD=$$/) { \
				cmd = "head -c16 /dev/urandom | base64 | tr -dc A-Za-z0-9 | head -c20"; \
				cmd | getline rnd; \
				close(cmd); \
				print $$0 rnd "-Aa1"; \
			} else if ($$0 ~ /_PASSWORD=$$/) { \
				cmd = "head -c16 /dev/urandom | base64 | tr -dc A-Za-z0-9 | head -c20"; \
				cmd | getline rnd; \
				close(cmd); \
				print $$0 rnd; \
			} else if ($$0 == "METABASE_ADMIN_EMAIL=") { \
				print $$0 "admin@example.com"; \
			} else { \
				print; \
			} \
		}' .env.example > .env; \
		echo "Created .env with random passwords and METABASE_ADMIN_EMAIL=admin@example.com - edit it if you want different values"; \
	fi

up:
	docker compose up -d

down:
	docker compose down

# Both profiles, so profiled services' containers and volumes go too.
reset:
	docker compose --profile sqlserver --profile manual down -v

migrate:
	docker compose run --rm ingestion python -m ae_pipeline.migrate

ingest:
	docker compose run --rm ingestion python -m ae_pipeline.ingest --source ae_weekly

# Every source, not just ae_weekly - each a separate recipe line so make
# stops at the first one that fails (its default behaviour), rather than
# a chained && that would hide which source actually broke.
ingest-all:
	docker compose run --rm ingestion python -m ae_pipeline.ingest --source ae_weekly
	docker compose run --rm ingestion python -m ae_pipeline.ingest --source ae_sites
	docker compose run --rm ingestion python -m ae_pipeline.ingest --source health_board
	docker compose run --rm ingestion python -m ae_pipeline.ingest --source population

# The whole thin slice from a fresh clone: migrate -> every source -> dbt
# build, in order. Each target below is its own recipe line, so a failed
# migration never attempts to ingest, and a failed ingest never attempts
# to build dbt against incomplete raw data.
run: migrate ingest-all dbt-build

# CI's self-contained ingestion step: runs the real ingest CLI (not
# pytest's mocked unit tests) against a local fixture HTTP server, not
# the live CKAN API - proves the actual CLI entry point and retry/session
# stack work, offline and without depending on opendata.nhs.scot being
# reachable (or unchanged) when CI runs. Host venv, not docker compose
# run: the fixture server runs on the host, and reaching it from inside
# the ingestion container would need extra Docker networking for no real
# benefit, since this step's point is a self-contained sanity check, not
# container parity with production (make run already covers that).
# bash -c with a trap, not separate recipe lines: starting the server,
# running the ingests, and killing the server all need to happen in one
# shell so the trap can stop the background server whether the ingests
# succeed or fail.
ingest-fixtures:
	bash -c '\
		export CKAN_BASE_URL=http://localhost:8089; \
		uv run python -m ingestion.tests.fixture_server 8089 & \
		trap "kill $$!" EXIT; \
		sleep 1; \
		uv run python -m ae_pipeline.ingest --source ae_weekly && \
		uv run python -m ae_pipeline.ingest --source ae_sites && \
		uv run python -m ae_pipeline.ingest --source health_board && \
		uv run python -m ae_pipeline.ingest --source population \
	'

# --user "$(id -u):$(id -g)": dbt writes dbt_packages/, target/, logs/
# and .user.yml directly under transform/, which is bind-mounted from
# the host - its real ownership at runtime is whatever the host
# checkout has, not whatever the Dockerfile's build-time chown set (the
# same shadowing this project's venv-vs-bind-mount bug hit earlier: a
# build-time fix to a path a later bind mount covers has no runtime
# effect). Without this, the container runs as the image's own
# appuser (uid 1000), which on a host where the checkout isn't already
# owned by that uid - true on every Linux CI runner tested so far,
# never true on Mac Docker Desktop, which maps bind-mount writes
# through regardless of nominal UID - has no write bit on transform/ at
# all, and dbt deps/build fails to create anything with no obvious
# error. A chmod beforehand was tried and confirmed not to work: once a
# container as a different UID has created files, chmod needs to be
# either that file's owner or root, and the host's own CI user is
# neither - retroactively fixing permissions across a UID boundary
# doesn't work; the container must never cross that boundary in the
# first place. Running as the host's own UID/GID means every file the
# container creates is already owned correctly from the start, every
# time, on any host.
dbt-build:
	docker compose run --rm --user "$$(id -u):$$(id -g)" dbt bash -c "cd transform && dbt deps && dbt build"

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy .
	uv run sqlfluff lint infra/postgres/init ingestion/migrations

# dbt SQL needs the dbt templater, not the plain jinja one lint/pre-commit
# use above: it has to actually compile the project to resolve dbt_utils,
# dbt.dateadd and this project's own macros (see ADR 0010) - which means
# a live database connection, so this is separate from `make lint` and
# never runs in pre-commit. Requires `make up` (or an equivalent running
# Postgres) and TRANSFORMER_PASSWORD set, same as `make dbt-build`.
# cd, not a path argument: sqlfluff refuses to set the templater from a
# subdirectory's .sqlfluff when invoked from a parent directory (ADR
# 0010) - transform/.sqlfluff only takes effect if transform/ is itself
# the working directory. Needs no special permission handling of its
# own: dbt-build now runs the container as the host's own UID/GID (see
# its comment above), so anything it created under transform/ is
# already owned by whoever runs this, on any host, every time.
lint-sql:
	cd transform && uv run dbt deps && uv run sqlfluff lint models tests macros

# --user, same reason as dbt-build.
docs:
	docker compose run --rm --user "$$(id -u):$$(id -g)" dbt bash -c "cd transform && dbt deps && dbt docs generate"

# Brings up Metabase (and the warehouse, if not already running), then
# runs dashboards/setup.py in its own one-shot container (the
# "dashboards" service) rather than on the host with uv, so Docker is
# the only thing the Quick start needs.
dashboards:
	docker compose up -d postgres metabase
	docker compose run --rm dashboards

# SQL Server as a second dbt target (ADR 0013). Only the dbt layer runs
# there: ingestion, Dagster and Metabase stay on Postgres, and
# sqlserver-copy brings across what dbt reads. Needs `make run` first.
sqlserver: sqlserver-up sqlserver-copy dbt-build-sqlserver compare-targets sqlserver-reporter-check

# The port is published on 127.0.0.1 unless SQLSERVER_BIND_ADDRESS says
# otherwise, and the check refuses any address beyond a VM network on
# this Mac (ADR 0014).
sqlserver-up:
	sh infra/sqlserver/check_bind_address.sh
	docker compose --profile sqlserver up -d --wait sqlserver
	docker compose --profile sqlserver run --rm sqlserver-init

sqlserver-copy:
	docker compose run --rm ingestion python tools/sqlserver_copy.py

# Its own target path, so the Postgres build's manifest in transform/target,
# which Dagster reads, is never replaced by the SQL Server one.
dbt-build-sqlserver:
	docker compose run --rm --user "$$(id -u):$$(id -g)" dbt bash -c "cd transform && dbt deps && dbt build --target sqlserver --target-path target_sqlserver"

# Same checksums on both targets (row counts, sums of every measure, and
# so on - see tools/target_checksums.py), failing on any difference.
compare-targets:
	docker compose run --rm --user "$$(id -u):$$(id -g)" dbt bash -c "\
		python tools/target_checksums.py snapshot --target postgres --out transform/target_sqlserver/checksums_postgres.json && \
		python tools/target_checksums.py snapshot --target sqlserver --out transform/target_sqlserver/checksums_sqlserver.json && \
		python tools/target_checksums.py compare transform/target_sqlserver/checksums_postgres.json transform/target_sqlserver/checksums_sqlserver.json"

# reporter is the login Power BI uses: it must read every marts table and
# nothing else (ADR 0014). Tries each table and view as reporter.
sqlserver-reporter-check:
	docker compose run --rm --user "$$(id -u):$$(id -g)" dbt python -m tools.sqlserver_reporter_check

# The Power BI model in powerbi/ against the live marts, as reporter: every
# imported column exists with a compatible type, every one side is unique.
powerbi-check:
	docker compose run --rm --user "$$(id -u):$$(id -g)" dbt python -m tools.powerbi_model_check

# Expected values for the Power BI measures, and the DAX query that should
# reproduce them, from the SQL Server data Power BI last refreshed from.
powerbi-parity:
	docker compose run --rm --user "$$(id -u):$$(id -g)" dbt python -m tools.powerbi_parity \
		--markdown docs/powerbi/parity_expected.md \
		--dax powerbi/ScotlandAE.SemanticModel/DAXQueries/Parity.dax
