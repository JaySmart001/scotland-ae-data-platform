"""Warehouse connections for the ingestion package.

Always connects as loader - never the superuser, never transformer.
Migrations, raw loads and audit writes all go through this one
connection function, so there is exactly one place that could ever leak
a different role's credentials into this package.
"""

from __future__ import annotations

from typing import Any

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


def sqlserver_loader_connection(
    settings: Settings,
) -> Any:  # pragma: no cover - needs SQL Server, see ADR 0013
    # Imported here so nothing else in the package needs the ODBC driver installed.
    import pyodbc

    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={settings.sqlserver_host},{settings.sqlserver_port};"
        f"DATABASE={settings.sqlserver_db};"
        "UID=loader;"
        f"PWD={settings.sqlserver_loader_password};"
        f"Encrypt=yes;TrustServerCertificate={settings.sqlserver_trust_server_certificate}",
        autocommit=False,
    )
