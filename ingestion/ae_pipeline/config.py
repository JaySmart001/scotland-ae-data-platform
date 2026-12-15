"""Settings for the ingestion package, loaded from environment variables
and .env (never hard-coded), per the build spec's extraction requirements.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ckan_base_url: str = "https://www.opendata.nhs.scot"
    ae_weekly_resource_id: str = "a5f7ca94-c810-41b5-a7c9-25c18d43e5a4"

    http_connect_timeout: float = 5.0
    http_read_timeout: float = 30.0
    http_max_retries: int = 5
    http_backoff_factor: float = 1.0
