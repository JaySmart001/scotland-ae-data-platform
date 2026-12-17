"""Settings for the ingestion package, loaded from environment variables
and .env (never hard-coded), per the build spec's extraction requirements.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ckan_base_url: str = "https://www.opendata.nhs.scot"

    # ae_weekly is extracted via resource_show + CSV download, not
    # pagination: one ~4MB file beats ~44 paginated requests. The three
    # lookups below are small reference data with typed datastore fields,
    # so they go through datastore_search_all instead. See ADR 0006.
    ae_weekly_resource_id: str = "a5f7ca94-c810-41b5-a7c9-25c18d43e5a4"
    ae_sites_resource_id: str = "1a4e3f48-3d9b-4769-80e9-3ef6d27852fe"
    health_board_resource_id: str = "652ff726-e676-4a20-abda-435b98dd7bdc"
    population_resource_id: str = "27a72cc8-d6d8-430c-8b4f-3109a9ceadb1"

    http_connect_timeout: float = 5.0
    http_read_timeout: float = 30.0
    http_max_retries: int = 5
    http_backoff_factor: float = 1.0
    # Cap how long a single retry waits on a server-supplied Retry-After
    # header. Without this, a large value could stall a scheduled run.
    http_max_retry_after: float = 30.0

    # Warehouse connection. loader_password is used for all ingestion
    # writes (raw, audit); the superuser password is deliberately not a
    # setting here at all, since ingestion code must never hold it.
    postgres_host: str = "localhost"
    postgres_port: int = 5433
    postgres_db: str = "scotland_ae"
    loader_password: str = ""

    # SQL Server, the optional second dbt target. Only tools/sqlserver_copy.py
    # uses these, still as loader (ADR 0013).
    sqlserver_host: str = "localhost"
    sqlserver_port: int = 1433
    sqlserver_db: str = "scotland_ae"
    sqlserver_loader_password: str = ""
    # "yes" only for the local and CI containers, which have a self-signed
    # certificate. ODBC Driver 18 encrypts by default and checks the
    # certificate unless told not to (ADR 0013).
    sqlserver_trust_server_certificate: str = "no"
