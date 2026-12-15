from __future__ import annotations

from datetime import date

from ae_pipeline.row_hash import compute_row_hash


def test_same_values_same_order_give_the_same_hash() -> None:
    values = {"a": 1, "b": "x", "c": date(2026, 1, 1)}

    first = compute_row_hash(values, ("a", "b", "c"))
    second = compute_row_hash(values, ("a", "b", "c"))

    assert first == second


def test_a_changed_value_changes_the_hash() -> None:
    before = compute_row_hash({"a": 1, "b": "x"}, ("a", "b"))
    after = compute_row_hash({"a": 2, "b": "x"}, ("a", "b"))

    assert before != after


def test_none_is_canonicalised_to_an_empty_field_not_the_string_none() -> None:
    with_none = compute_row_hash({"a": None, "b": "x"}, ("a", "b"))
    with_empty_string = compute_row_hash({"a": "", "b": "x"}, ("a", "b"))

    assert with_none == with_empty_string


def test_a_date_is_canonicalised_to_its_iso_string() -> None:
    as_date = compute_row_hash({"a": date(2026, 1, 1)}, ("a",))
    as_iso_string = compute_row_hash({"a": "2026-01-01"}, ("a",))

    assert as_date == as_iso_string


def test_column_order_is_significant() -> None:
    first = compute_row_hash({"a": "1", "b": "2"}, ("a", "b"))
    second = compute_row_hash({"a": "1", "b": "2"}, ("b", "a"))

    assert first != second
