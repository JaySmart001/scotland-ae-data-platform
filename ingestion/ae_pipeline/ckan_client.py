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
from urllib3 import BaseHTTPResponse
from urllib3.util.retry import Retry

from ae_pipeline.config import Settings


class CKANError(Exception):
    """The CKAN API responded with success: false, even on HTTP 200."""


class CKANPaginationError(Exception):
    """datastore_search did not return as many rows as CKAN reported."""


class CKANDownloadError(Exception):
    """A CSV download finished with fewer bytes than Content-Length promised."""


class _BoundedRetry(Retry):
    """Retry that caps how long a server's Retry-After header can make a
    single retry wait. respect_retry_after_header otherwise sleeps for
    whatever the server sends, and a misconfigured or hostile server
    sending an hour-long value would stall a scheduled run for an hour.

    The cap bounds each wait, not the run: if the server asks for longer
    than max_retry_after, this waits max_retry_after and retries anyway
    (rather than failing immediately), and may hit the same 429 again.
    total still bounds the number of attempts, so a server that never
    relents still fails eventually rather than retrying forever.
    """

    def __init__(self, *args: Any, max_retry_after: float = 30.0, **kwargs: Any) -> None:
        self.max_retry_after = max_retry_after
        super().__init__(*args, **kwargs)

    def get_retry_after(self, response: BaseHTTPResponse) -> float | None:
        retry_after = super().get_retry_after(response)
        if retry_after is None:
            return None
        return min(retry_after, self.max_retry_after)

    def new(self, **kwargs: Any) -> _BoundedRetry:
        # urllib3 builds a fresh Retry object for each subsequent attempt
        # via new(); max_retry_after must survive that or the cap only
        # applies to the first retry.
        kwargs.setdefault("max_retry_after", self.max_retry_after)
        return super().new(**kwargs)


def _build_session(settings: Settings) -> requests.Session:
    retry = _BoundedRetry(
        total=settings.http_max_retries,
        status_forcelist=[429, 500, 502, 503, 504],
        backoff_factor=settings.http_backoff_factor,
        respect_retry_after_header=True,
        allowed_methods=["GET"],
        max_retry_after=settings.http_max_retry_after,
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

        If PHS revises the resource while this is mid-read, CKAN's
        reported total can change between pages. That is indistinguishable
        from an actual short read, so both raise CKANPaginationError by
        design - fail this run and let the next scheduled run retry with
        a consistent snapshot, rather than silently load a partial result.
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
        """Stream a resource's full CSV to destination, atomically.

        The landing zone must never contain a partial file: status-code
        retries don't cover a connection dropping mid-stream. Download to
        a temporary file in the same directory, check the byte count
        against Content-Length when the server sends one, and only then
        rename into place - a rename on the same filesystem is atomic, so
        a failed download can never leave a truncated file at destination.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp_path = destination.with_name(destination.name + ".part")
        succeeded = False

        try:
            with self.session.get(download_url, stream=True, timeout=self._timeout) as response:
                response.raise_for_status()
                expected_size = response.headers.get("Content-Length")

                bytes_written = 0
                with temp_path.open("wb") as f:
                    # iter_content itself raises on a genuine mid-stream
                    # drop (requests detects the gap against Content-Length
                    # and raises ChunkedEncodingError) - the finally below
                    # covers that, not just the explicit check after it.
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        f.write(chunk)
                        bytes_written += len(chunk)

                if expected_size is not None and bytes_written != int(expected_size):
                    raise CKANDownloadError(
                        f"Downloaded {bytes_written} bytes from {download_url}, "
                        f"expected {expected_size} (Content-Length)"
                    )
            succeeded = True
        finally:
            # finally, not except Exception: a Ctrl-C (KeyboardInterrupt)
            # during the download is not an Exception subclass, and must
            # still clean up the temp file rather than leave it behind.
            if not succeeded:
                temp_path.unlink(missing_ok=True)

        temp_path.rename(destination)
        return destination
