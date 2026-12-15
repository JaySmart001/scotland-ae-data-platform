"""Minimal local HTTP server serving the CKAN API shape ae_pipeline
expects, built from the same fixture files the pytest suite uses.

Only for CI: lets `python -m ae_pipeline.ingest` run for real, as its own
process against a real HTTP connection, rather than mocked in-process
with `responses` the way the unit tests exercise it - which is what lets
CI prove the actual CLI entry point and the real requests.Session retry
stack work, not just the functions pytest calls directly. No dependency
on `requests` or `responses` itself: a plain stdlib HTTP server, since
all it needs to do is serve fixed JSON/CSV bytes back on request.

Usage: python -m ingestion.tests.fixture_server <port>
"""

from __future__ import annotations

import http.server
import json
import socketserver
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

FIXTURES_DIR = Path(__file__).parent / "fixtures"

# Settings' default resource IDs (ingestion/ae_pipeline/config.py) - CI
# never overrides these, so the IDs the real ingest CLI requests here
# are exactly these, not placeholders that would need to match up some
# other way.
RESOURCE_ID_TO_SOURCE = {
    "a5f7ca94-c810-41b5-a7c9-25c18d43e5a4": "ae_weekly",
    "1a4e3f48-3d9b-4769-80e9-3ef6d27852fe": "ae_sites",
    "652ff726-e676-4a20-abda-435b98dd7bdc": "health_board",
    "27a72cc8-d6d8-430c-8b4f-3109a9ceadb1": "population",
}

# Built in code, not read from ingestion/tests/fixtures/ - those files
# are each crafted narrow, for one specific pytest unit test (missing a
# column deliberately, for example), and are missing fields this
# project's pydantic models require. These three are small but complete
# records, built to be internally consistent with each other and with
# ae_weekly_sample.csv (same site codes, same board code), so the three
# dbt relationships tests from fct_ed_weekly to dim_site/dim_health_board
# and from fct_board_population to dim_health_board all have something
# real to join to - not just "does ingestion not crash".
_AGE_COLUMNS = {f"Age{i}": 0 for i in range(90)} | {"Age90plus": 0}

AE_SITES_RECORDS: list[dict[str, Any]] = [
    {
        "HB": "S08000015",
        "TreatmentLocationName": "Fixture Site A210H",
        "TreatmentLocationCode": "A210H",
        "TreatmentLocationPostcode": "AB1 2CD",
        "CurrentDepartmentType": "Type 1",
        "FileType": "Episode",
        "Comments": "",
        "Status": "Open",
    },
    {
        "HB": "S08000015",
        "TreatmentLocationName": "Fixture Site A111H",
        "TreatmentLocationCode": "A111H",
        "TreatmentLocationPostcode": "AB3 4EF",
        "CurrentDepartmentType": "Type 1",
        "FileType": "Episode",
        "Comments": "",
        "Status": "Open",
    },
]

HEALTH_BOARD_RECORDS: list[dict[str, Any]] = [
    {
        "HB": "S08000015",
        "HBName": "Fixture Health Board",
        "HBDateEnacted": "20190401",
        "HBDateArchived": None,
        "Country": "S92000003",
    },
]

# Scotland (S92000003) and the one real board must sum to the same
# AllAges total - assert_boards_sum_to_scotland_population (transform/
# tests/) checks exactly that, with zero exceptions allowed.
POPULATION_RECORDS: list[dict[str, Any]] = [
    {
        "Year": 2026,
        "HB": "S08000015",
        "HBQF": "",
        "Sex": "All",
        "SexQF": "",
        "AllAges": 100,
        **_AGE_COLUMNS,
    },
    {
        "Year": 2026,
        "HB": "S92000003",
        "HBQF": "d",
        "Sex": "All",
        "SexQF": "d",
        "AllAges": 100,
        **_AGE_COLUMNS,
    },
]

DATASTORE_RECORDS_BY_SOURCE: dict[str, list[dict[str, Any]]] = {
    "ae_sites": AE_SITES_RECORDS,
    "health_board": HEALTH_BOARD_RECORDS,
    "population": POPULATION_RECORDS,
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (http.server's own naming convention)
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        if parsed.path == "/api/3/action/resource_show":
            self._handle_resource_show(query["id"][0])
        elif parsed.path == "/api/3/action/datastore_search":
            self._handle_datastore_search(query["resource_id"][0])
        elif parsed.path == "/download/ae_weekly.csv":
            self._respond(200, (FIXTURES_DIR / "ae_weekly_sample.csv").read_bytes(), "text/csv")
        else:
            self._respond(404, b"not found", "text/plain")

    def _handle_resource_show(self, resource_id: str) -> None:
        source = RESOURCE_ID_TO_SOURCE[resource_id]
        # Only ae_weekly is extracted via CSV download (ADR 0006); the
        # three lookups go through datastore_search_all and never read
        # this url field at all, so it's left empty for them.
        url = f"http://{self.headers['Host']}/download/ae_weekly.csv" if source == "ae_weekly" else ""
        body = json.dumps(
            {"success": True, "result": {"url": url, "last_modified": "2026-01-01T00:00:00.000000"}}
        ).encode()
        self._respond(200, body, "application/json")

    def _handle_datastore_search(self, resource_id: str) -> None:
        # Ignores limit/offset and always returns every record in one
        # page - fine because there are only one or two of them, so
        # datastore_search_all's own pagination loop (ckan_client.py)
        # always exits after this single page regardless.
        source = RESOURCE_ID_TO_SOURCE[resource_id]
        records = DATASTORE_RECORDS_BY_SOURCE[source]
        body = json.dumps({"success": True, "result": {"total": len(records), "records": records}}).encode()
        self._respond(200, body, "application/json")

    def _respond(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string: str, *args: object) -> None:
        pass  # quiet - CI logs don't need every request logged


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    with socketserver.TCPServer(("127.0.0.1", port), _Handler) as httpd:
        httpd.serve_forever()


if __name__ == "__main__":
    main()
