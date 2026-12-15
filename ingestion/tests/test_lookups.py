from __future__ import annotations

import responses
from ae_pipeline.ckan_client import CKANClient
from ae_pipeline.lookups import fetch_ae_sites, fetch_health_board_codes, fetch_health_board_population
from responses import matchers

from .conftest import load_fixture

DATASTORE_SEARCH_URL = "https://www.opendata.nhs.scot/api/3/action/datastore_search"


@responses.activate
def test_fetch_ae_sites_uses_the_configured_resource_id(client: CKANClient) -> None:
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_ae_sites.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": client.settings.ae_sites_resource_id}, strict_match=False
            )
        ],
    )

    records = fetch_ae_sites(client, client.settings)

    assert {row["TreatmentLocationCode"] for row in records} == {"G405H", "A210H"}


@responses.activate
def test_fetch_health_board_codes_uses_the_configured_resource_id(client: CKANClient) -> None:
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_health_board_codes.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": client.settings.health_board_resource_id}, strict_match=False
            )
        ],
    )

    records = fetch_health_board_codes(client, client.settings)

    assert {row["HB"] for row in records} == {"S08000031", "S08000021"}


@responses.activate
def test_fetch_health_board_population_uses_the_configured_resource_id(client: CKANClient) -> None:
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_population.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": client.settings.population_resource_id}, strict_match=False
            )
        ],
    )

    records = fetch_health_board_population(client, client.settings)

    assert sum(row["AllAges"] for row in records) == 1_570_000
