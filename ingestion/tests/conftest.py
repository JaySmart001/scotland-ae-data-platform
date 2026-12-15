from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest
from ae_pipeline.ckan_client import CKANClient
from ae_pipeline.config import Settings

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict[str, Any]:
    with (FIXTURES_DIR / name).open() as f:
        loaded: dict[str, Any] = json.load(f)
        return loaded


def load_csv_fixture(name: str) -> list[dict[str, str]]:
    with (FIXTURES_DIR / name).open(newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture
def client() -> CKANClient:
    # backoff_factor=0 so tests exercise real retry behaviour without the
    # suite actually sleeping through exponential backoff.
    settings = Settings(
        ckan_base_url="https://www.opendata.nhs.scot",
        http_max_retries=3,
        http_backoff_factor=0.0,
        http_connect_timeout=1.0,
        http_read_timeout=1.0,
    )
    return CKANClient(settings=settings)
