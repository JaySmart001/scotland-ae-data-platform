.PHONY: up down reset migrate ingest dbt-build test lint docs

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
