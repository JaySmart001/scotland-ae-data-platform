from __future__ import annotations

from pathlib import Path

import requests
import responses
from ae_pipeline.ckan_client import CKANClient, CKANError, CKANPaginationError
from responses import matchers

from .conftest import load_fixture

RESOURCE_ID = "a5f7ca94-c810-41b5-a7c9-25c18d43e5a4"
RESOURCE_SHOW_URL = "https://www.opendata.nhs.scot/api/3/action/resource_show"
DATASTORE_SEARCH_URL = "https://www.opendata.nhs.scot/api/3/action/datastore_search"
CSV_DOWNLOAD_URL = "https://www.opendata.nhs.scot/dataset/.../download/weekly_ae_activity.csv"


@responses.activate
def test_resource_show_exposes_last_modified(client: CKANClient) -> None:
    responses.add(responses.GET, RESOURCE_SHOW_URL, json=load_fixture("resource_show_ae_weekly.json"))

    result = client.resource_show(RESOURCE_ID)

    assert result["last_modified"] == "2026-12-08T09:44:32.163363"
    assert result["url"].endswith(".csv")


@responses.activate
def test_datastore_search_all_pages_through_offsets(client: CKANClient) -> None:
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_page1.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": RESOURCE_ID, "limit": "2", "offset": "0", "sort": "_id"}
            )
        ],
    )
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_page2.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": RESOURCE_ID, "limit": "2", "offset": "2", "sort": "_id"}
            )
        ],
    )
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_page3.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": RESOURCE_ID, "limit": "2", "offset": "4", "sort": "_id"}
            )
        ],
    )

    records = client.datastore_search_all(RESOURCE_ID, page_size=2)

    assert [row["_id"] for row in records] == [1, 2, 3, 4, 5]
    assert len(responses.calls) == 3


@responses.activate
def test_datastore_search_all_raises_on_total_mismatch(client: CKANClient) -> None:
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_mismatch_page1.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": RESOURCE_ID, "limit": "2", "offset": "0", "sort": "_id"}
            )
        ],
    )
    responses.add(
        responses.GET,
        DATASTORE_SEARCH_URL,
        json=load_fixture("datastore_search_mismatch_empty.json"),
        match=[
            matchers.query_param_matcher(
                {"resource_id": RESOURCE_ID, "limit": "2", "offset": "2", "sort": "_id"}
            )
        ],
    )

    try:
        client.datastore_search_all(RESOURCE_ID, page_size=2)
        raise AssertionError("expected CKANPaginationError")
    except CKANPaginationError as exc:
        assert "total=10" in str(exc)


@responses.activate
def test_success_false_raises_ckan_error(client: CKANClient) -> None:
    responses.add(responses.GET, RESOURCE_SHOW_URL, json=load_fixture("ckan_error_not_found.json"))

    try:
        client.resource_show(RESOURCE_ID)
        raise AssertionError("expected CKANError")
    except CKANError as exc:
        assert "Not found" in str(exc)


@responses.activate
def test_429_with_retry_after_eventually_succeeds(client: CKANClient) -> None:
    responses.add(responses.GET, RESOURCE_SHOW_URL, status=429, headers={"Retry-After": "0"})
    responses.add(responses.GET, RESOURCE_SHOW_URL, json=load_fixture("resource_show_ae_weekly.json"))

    result = client.resource_show(RESOURCE_ID)

    assert result["last_modified"] == "2026-12-08T09:44:32.163363"
    assert len(responses.calls) == 2


@responses.activate
def test_500_then_success_eventually_succeeds(client: CKANClient) -> None:
    responses.add(responses.GET, RESOURCE_SHOW_URL, status=500)
    responses.add(responses.GET, RESOURCE_SHOW_URL, json=load_fixture("resource_show_ae_weekly.json"))

    result = client.resource_show(RESOURCE_ID)

    assert result["last_modified"] == "2026-12-08T09:44:32.163363"
    assert len(responses.calls) == 2


@responses.activate
def test_404_is_not_retried(client: CKANClient) -> None:
    responses.add(responses.GET, RESOURCE_SHOW_URL, status=404)
    responses.add(responses.GET, RESOURCE_SHOW_URL, json=load_fixture("resource_show_ae_weekly.json"))

    try:
        client.resource_show(RESOURCE_ID)
        raise AssertionError("expected requests.HTTPError")
    except requests.HTTPError:
        pass

    assert len(responses.calls) == 1


@responses.activate
def test_download_csv_streams_to_destination(client: CKANClient, tmp_path: Path) -> None:
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body="WeekEndingDate,TreatmentLocation\n20150222,A210H\n")

    destination = tmp_path / "landing" / "ae_weekly.csv"
    result = client.download_csv(CSV_DOWNLOAD_URL, destination)

    assert result == destination
    assert destination.read_text() == "WeekEndingDate,TreatmentLocation\n20150222,A210H\n"
