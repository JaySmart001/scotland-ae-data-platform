from __future__ import annotations

from ae_pipeline.ckan_client import _BoundedRetry
from urllib3 import HTTPResponse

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
