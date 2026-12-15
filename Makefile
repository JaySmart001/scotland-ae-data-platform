.PHONY: up down reset migrate ingest ingest-all ingest-fixtures run dbt-build test lint lint-sql docs

up:
	docker compose up -d

down:
	docker compose down

reset:
	docker compose down -v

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

# chmod a+w transform first: dbt writes dbt_packages/, target/, logs/
# and .user.yml directly under transform/, which is bind-mounted from
# the host - its real permissions at runtime are whatever the host
# checkout has, not whatever the Dockerfile's build-time chown set (the
# same shadowing this project's venv-vs-bind-mount bug hit earlier: a
# build-time fix to a path a later bind mount covers has no runtime
# effect). On a host where the checkout isn't owned by the same uid the
# container's non-root appuser (1000) runs as - true on every Linux CI
# runner tested so far, never true on Mac Docker Desktop, which maps
# bind-mount permissions differently - appuser has no write bit on
# transform/ at all, and dbt deps/build fails to create anything with
# no obvious error. Cheap and idempotent: telling an already-writable
# directory to stay writable is a no-op.
dbt-build:
	chmod -R a+w transform
	docker compose run --rm dbt bash -c "cd transform && dbt deps && dbt build"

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
# the working directory.
# chmod a+w first, same reason as dbt-build: this runs on the host, not
# in a container, but if dbt-build ran earlier in the same sequence
# (true in CI, and in `make run`-adjacent workflows), it already created
# transform/logs/, transform/target/ and transform/dbt_packages/ from
# inside the container as appuser (uid 1000), with default file modes
# that don't include a write bit for "other" - so the host's own user
# (a different uid in CI, the real logged-in user locally) can't
# overwrite dbt.log on this run even though it owns the parent
# directory. Confirmed directly: this is exactly the failure after
# dbt-build's own fix above - fixing one direction of the bind-mount
# ownership mismatch doesn't fix the other direction for free.
lint-sql:
	chmod -R a+w transform
	cd transform && uv run dbt deps && uv run sqlfluff lint models tests macros

docs:
	chmod -R a+w transform
	docker compose run --rm dbt bash -c "cd transform && dbt deps && dbt docs generate"
