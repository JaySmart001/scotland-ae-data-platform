"""Extraction for the three small reference-data lookups (A&E sites,
health board codes, health board population), via datastore_search_all
rather than a CSV download.

Each is small enough that pagination costs at most a couple of requests,
and the datastore API returns typed fields (int, numeric, text) instead
of CSV strings every caller would otherwise have to parse themselves.
Contrast with ae_weekly's extraction (CKANClient.download_csv), which is
a single ~4MB file better read as one request. See ADR 0006.
"""

from __future__ import annotations

from typing import Any

from ae_pipeline.ckan_client import CKANClient
from ae_pipeline.config import Settings


def fetch_ae_sites(client: CKANClient, settings: Settings) -> list[dict[str, Any]]:
    """Every row of the NHS Scotland Accident & Emergency Sites lookup."""
    return client.datastore_search_all(settings.ae_sites_resource_id)


def fetch_health_board_codes(client: CKANClient, settings: Settings) -> list[dict[str, Any]]:
    """Every row of the Health Board 2014-2019 code lookup."""
    return client.datastore_search_all(settings.health_board_resource_id)


def fetch_health_board_population(client: CKANClient, settings: Settings) -> list[dict[str, Any]]:
    """Every row of the Health Board (2019) Population Estimates lookup."""
    return client.datastore_search_all(settings.population_resource_id)
