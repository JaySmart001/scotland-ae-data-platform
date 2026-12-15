"""Client for the CKAN API that opendata.nhs.scot exposes.

One shared requests.Session with connect/read timeouts and retries with
exponential backoff on 429 and 5xx (never on other 4xx), per the build
spec's extraction requirements.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ae_pipeline.config import Settings


class CKANError(Exception):
    """The CKAN API responded with success: false, even on HTTP 200."""


class CKANPaginationError(Exception):
    """datastore_search did not return as many rows as CKAN reported."""


def _build_session(settings: Settings) -> requests.Session:
    retry = Retry(
        total=settings.http_max_retries,
        status_forcelist=[429, 500, 502, 503, 504],
        backoff_factor=settings.http_backoff_factor,
        respect_retry_after_header=True,
        allowed_methods=["GET"],
    )
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class CKANClient:
    def __init__(self, settings: Settings | None = None, session: requests.Session | None = None) -> None:
        self.settings = settings or Settings()
        self.session = session or _build_session(self.settings)

    @property
    def _timeout(self) -> tuple[float, float]:
        return (self.settings.http_connect_timeout, self.settings.http_read_timeout)

    def _call_action(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.settings.ckan_base_url}/api/3/action/{action}"
        response = self.session.get(url, params=params, timeout=self._timeout)
        response.raise_for_status()
        payload: dict[str, Any] = response.json()

        if not payload.get("success", False):
            error = payload.get("error", {})
            message = error.get("message") if isinstance(error, dict) else None
            raise CKANError(f"{action} failed: {message or error or 'CKAN reported success: false'}")

        result: dict[str, Any] = payload["result"]
        return result

    def resource_show(self, resource_id: str) -> dict[str, Any]:
        """Resource metadata, including last_modified and the download url."""
        return self._call_action("resource_show", {"id": resource_id})

    def datastore_search_all(
        self, resource_id: str, page_size: int = 1000, sort: str = "_id"
    ) -> list[dict[str, Any]]:
        """Every row of a resource's datastore, paged with limit/offset.

        sort must be deterministic (CKAN always has _id): without one,
        offset paging over a changing or re-sorted result set can skip or
        repeat rows between pages.
        """
        records: list[dict[str, Any]] = []
        offset = 0
        total: int | None = None

        while True:
            result = self._call_action(
                "datastore_search",
                {"resource_id": resource_id, "limit": page_size, "offset": offset, "sort": sort},
            )
            total = result["total"]
            page: list[dict[str, Any]] = result["records"]
            records.extend(page)

            if not page or len(records) >= total:
                break
            offset += page_size

        if total is not None and len(records) != total:
            raise CKANPaginationError(
                f"datastore_search for {resource_id} returned {len(records)} rows, "
                f"but CKAN reported total={total}"
            )
        return records

    def download_csv(self, download_url: str, destination: Path) -> Path:
        """Stream a resource's full CSV to disk, unchanged (for the landing zone)."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self.session.get(download_url, stream=True, timeout=self._timeout) as response:
            response.raise_for_status()
            with destination.open("wb") as f:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    f.write(chunk)
        return destination
