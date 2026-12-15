"""Warehouse connections for the ingestion package.

Always connects as loader - never the superuser, never transformer.
Migrations, raw loads and audit writes all go through this one
connection function, so there is exactly one place that could ever leak
a different role's credentials into this package.
"""

from __future__ import annotations

import psycopg

from ae_pipeline.config import Settings


def loader_connection(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user="loader",
        password=settings.loader_password,
    )
