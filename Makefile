.PHONY: up down reset ingest dbt-build test lint docs

up:
	docker compose up -d

down:
	docker compose down

reset:
	docker compose down -v

ingest:
	docker compose run --rm ingestion python -m ae_pipeline.ingest --source ae_weekly

dbt-build:
	docker compose run --rm ingestion bash -c "cd transform && dbt build"

test:
	pytest

lint:
	ruff check .
	ruff format --check .
	mypy .

docs:
	docker compose run --rm ingestion bash -c "cd transform && dbt docs generate"
