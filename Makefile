.PHONY: up down reset migrate ingest ingest-all run dbt-build test lint docs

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

dbt-build:
	docker compose run --rm dbt bash -c "cd transform && dbt deps && dbt build"

test:
	pytest

lint:
	ruff check .
	ruff format --check .
	mypy .

docs:
	docker compose run --rm dbt bash -c "cd transform && dbt deps && dbt docs generate"
