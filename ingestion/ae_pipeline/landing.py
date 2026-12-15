"""The landing zone: data/landing/<source>/<yyyy-mm-dd>/<batch_id>.<ext>.

Every write is atomic (temp file + rename, the same pattern as
ckan_client.download_csv) and the landing zone is immutable: a write to
a path that already exists is a bug in the caller (reusing a batch_id,
or running twice for the same day with the same id), not something to
silently allow, so it raises rather than overwriting.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from ae_pipeline.ckan_client import CKANClient

DEFAULT_LANDING_DIR = Path("data/landing")


class LandingFileExistsError(Exception):
    """A write targeted a landing zone path that already exists."""


def build_landing_path(
    source: str,
    batch_id: str,
    extension: str,
    landing_dir: Path = DEFAULT_LANDING_DIR,
    today: date | None = None,
) -> Path:
    batch_date = today or date.today()
    return landing_dir / source / batch_date.isoformat() / f"{batch_id}.{extension}"


def _write_atomic(path: Path, content: bytes) -> Path:
    if path.exists():
        raise LandingFileExistsError(f"{path} already exists; the landing zone is immutable")

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".part")
    temp_path.write_bytes(content)
    temp_path.rename(path)
    return path


def land_csv(
    client: CKANClient,
    download_url: str,
    source: str,
    batch_id: str,
    landing_dir: Path = DEFAULT_LANDING_DIR,
    today: date | None = None,
) -> Path:
    """Download a CSV-shaped resource (ae_weekly) straight into the landing zone."""
    path = build_landing_path(source, batch_id, "csv", landing_dir, today)
    if path.exists():
        raise LandingFileExistsError(f"{path} already exists; the landing zone is immutable")
    # download_csv already writes atomically (temp file + rename) and
    # cleans up on any failure - reused here rather than duplicated.
    return client.download_csv(download_url, path)


def land_json(
    records: list[dict[str, Any]],
    source: str,
    batch_id: str,
    landing_dir: Path = DEFAULT_LANDING_DIR,
    today: date | None = None,
) -> Path:
    """Write a JSON-shaped resource (the three lookups) into the landing zone."""
    path = build_landing_path(source, batch_id, "json", landing_dir, today)
    content = json.dumps(records).encode("utf-8")
    return _write_atomic(path, content)
