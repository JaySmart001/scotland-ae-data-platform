"""Applies pending SQL migrations from ingestion/migrations/, tracked in
raw.schema_migrations, connected as loader - never the superuser - so
the tables migrations create get loader's default-privilege treatment
from infra/postgres/init/03_grants.sql (transformer reads raw and audit
via ALTER DEFAULT PRIVILEGES FOR ROLE loader, which only fires for
objects loader itself creates).
"""

from __future__ import annotations

from pathlib import Path

import psycopg

from ae_pipeline.config import Settings
from ae_pipeline.db import loader_connection

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def _ensure_schema_migrations_table(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS raw.schema_migrations (
                filename text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    conn.commit()


def _applied_migrations(conn: psycopg.Connection) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM raw.schema_migrations")
        return {row[0] for row in cur.fetchall()}


def run_migrations(settings: Settings | None = None, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    settings = settings or Settings()
    applied_now: list[str] = []

    with loader_connection(settings) as conn:
        _ensure_schema_migrations_table(conn)
        already_applied = _applied_migrations(conn)

        for path in sorted(migrations_dir.glob("*.sql")):
            if path.name in already_applied:
                continue
            with conn.cursor() as cur:
                cur.execute(path.read_text())
                cur.execute("INSERT INTO raw.schema_migrations (filename) VALUES (%s)", (path.name,))
            conn.commit()
            applied_now.append(path.name)

    return applied_now


if __name__ == "__main__":  # pragma: no cover - CLI entry point, exercised via Docker, not pytest
    applied = run_migrations()
    if applied:
        print(f"Applied {len(applied)} migration(s): {', '.join(applied)}")
    else:
        print("No pending migrations.")
