from __future__ import annotations

from datetime import date
from pathlib import Path

import responses
from ae_pipeline.ckan_client import CKANClient
from ae_pipeline.landing import LandingFileExistsError, build_landing_path, land_csv, land_json

CSV_DOWNLOAD_URL = "https://www.opendata.nhs.scot/dataset/.../download/weekly_ae_activity.csv"


def test_build_landing_path_shape(tmp_path: Path) -> None:
    path = build_landing_path("ae_weekly", "batch-123", "csv", landing_dir=tmp_path, today=date(2026, 12, 15))

    assert path == tmp_path / "ae_weekly" / "2026-12-15" / "batch-123.csv"


def test_build_landing_path_defaults_to_today(tmp_path: Path) -> None:
    path = build_landing_path("ae_weekly", "batch-123", "csv", landing_dir=tmp_path)

    assert path.parent.name == date.today().isoformat()


def test_land_json_writes_the_records(tmp_path: Path) -> None:
    records = [{"HB": "S08000015", "HBName": "NHS Ayrshire and Arran"}]

    path = land_json(records, "health_board", "batch-1", landing_dir=tmp_path, today=date(2026, 1, 1))

    assert path == tmp_path / "health_board" / "2026-01-01" / "batch-1.json"
    assert path.read_text() == '[{"HB": "S08000015", "HBName": "NHS Ayrshire and Arran"}]'
    assert not path.with_name(path.name + ".part").exists()


def test_land_json_never_overwrites(tmp_path: Path) -> None:
    records = [{"HB": "S08000015"}]

    land_json(records, "health_board", "batch-1", landing_dir=tmp_path, today=date(2026, 1, 1))

    try:
        land_json(records, "health_board", "batch-1", landing_dir=tmp_path, today=date(2026, 1, 1))
        raise AssertionError("expected LandingFileExistsError")
    except LandingFileExistsError:
        pass


@responses.activate
def test_land_csv_downloads_into_the_landing_path(client: CKANClient, tmp_path: Path) -> None:
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body="WeekEndingDate\n20150222\n")

    path = land_csv(
        client, CSV_DOWNLOAD_URL, "ae_weekly", "batch-1", landing_dir=tmp_path, today=date(2026, 1, 1)
    )

    assert path == tmp_path / "ae_weekly" / "2026-01-01" / "batch-1.csv"
    assert path.read_text() == "WeekEndingDate\n20150222\n"


@responses.activate
def test_land_csv_never_overwrites(client: CKANClient, tmp_path: Path) -> None:
    responses.add(responses.GET, CSV_DOWNLOAD_URL, body="WeekEndingDate\n20150222\n")

    land_csv(client, CSV_DOWNLOAD_URL, "ae_weekly", "batch-1", landing_dir=tmp_path, today=date(2026, 1, 1))

    try:
        land_csv(
            client, CSV_DOWNLOAD_URL, "ae_weekly", "batch-1", landing_dir=tmp_path, today=date(2026, 1, 1)
        )
        raise AssertionError("expected LandingFileExistsError")
    except LandingFileExistsError:
        pass
