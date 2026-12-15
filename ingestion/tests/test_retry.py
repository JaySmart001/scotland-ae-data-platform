from __future__ import annotations

import time

from ae_pipeline.ckan_client import CKANClient, _BoundedRetry
from ae_pipeline.config import Settings
from pytest_httpserver import HTTPServer
from urllib3 import HTTPResponse
from werkzeug.wrappers import Request, Response

# Direct unit tests of the Retry subclass, not routed through `responses`.
# Confirmed by hand: `responses`-mocked requests don't actually invoke
# get_retry_after (no real sleep happens either way), so an end-to-end
# test here would pass without ever exercising the capping logic at all.


def test_get_retry_after_caps_a_large_value() -> None:
    retry = _BoundedRetry(total=3, max_retry_after=30.0, respect_retry_after_header=True)
    response = HTTPResponse(status=429, headers={"Retry-After": "3600"})

    assert retry.get_retry_after(response) == 30.0


def test_get_retry_after_passes_through_a_value_under_the_cap() -> None:
    retry = _BoundedRetry(total=3, max_retry_after=30.0, respect_retry_after_header=True)
    response = HTTPResponse(status=429, headers={"Retry-After": "2"})

    assert retry.get_retry_after(response) == 2


def test_get_retry_after_returns_none_without_a_header() -> None:
    retry = _BoundedRetry(total=3, max_retry_after=30.0, respect_retry_after_header=True)
    response = HTTPResponse(status=500, headers={})

    assert retry.get_retry_after(response) is None


def test_max_retry_after_survives_new() -> None:
    # urllib3 builds a fresh Retry object per attempt via .new(); without
    # the override, the cap would only apply to the first retry.
    retry = _BoundedRetry(total=3, max_retry_after=30.0)

    next_retry = retry.new(total=2)

    assert next_retry.max_retry_after == 30.0


def test_real_server_429_with_retry_after_is_honoured(httpserver: HTTPServer) -> None:
    # A real local server, not responses: this is the one test that goes
    # through urllib3's actual retry loop, including a real sleep for
    # Retry-After, which the mocked tests in test_ckan_client.py can't
    # reach (confirmed get_retry_after is never even called under
    # `responses`). The 1s Retry-After is real time paid here on purpose,
    # to prove the wait genuinely happens.
    call_count = 0

    def handler(_request: Request) -> Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return Response("", status=429, headers={"Retry-After": "1"})
        return Response(
            '{"success": true, "result": {"last_modified": "2026-12-08T09:44:32"}}',
            status=200,
            content_type="application/json",
        )

    httpserver.expect_request("/api/3/action/resource_show").respond_with_handler(handler)

    settings = Settings(
        ckan_base_url=httpserver.url_for("").rstrip("/"),
        http_max_retries=3,
        http_backoff_factor=0.0,
        http_connect_timeout=2.0,
        http_read_timeout=2.0,
    )
    client = CKANClient(settings=settings)

    start = time.monotonic()
    result = client.resource_show("any-resource-id")
    elapsed = time.monotonic() - start

    assert result["last_modified"] == "2026-12-08T09:44:32"
    assert call_count == 2
    assert elapsed >= 1.0
