from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tools import target_checksums as tc


def test_numbers_are_summed_as_decimal_on_both_targets() -> None:
    for target in ("postgres", "sqlserver"):
        names = [name for name, _ in tc.column_aggregates(target, "attendances", "bigint")]
        assert names == ["attendances.sum", "attendances.non_null"]
        assert "decimal(38, 6)" in tc.column_aggregates(target, "attendances", "bigint")[0][1]


def test_booleans_count_true_values_with_each_targets_syntax() -> None:
    pg = dict(tc.column_aggregates("postgres", "is_winter", "boolean"))
    ms = dict(tc.column_aggregates("sqlserver", "is_winter", "bit"))
    assert pg["is_winter.true"] == 'sum(case when "is_winter" then 1 else 0 end)'
    assert ms["is_winter.true"] == 'sum(case when "is_winter" = 1 then 1 else 0 end)'


def test_sqlserver_datetimeoffset_is_converted_to_utc_on_the_server() -> None:
    aggregates = dict(tc.column_aggregates("sqlserver", "_updated_at", "datetimeoffset"))
    assert "switchoffset" in aggregates["_updated_at.min"]
    assert (
        "switchoffset"
        not in dict(tc.column_aggregates("postgres", "_updated_at", "timestamp with time zone"))[
            "_updated_at.min"
        ]
    )


def test_text_gets_non_null_and_distinct_counts() -> None:
    assert [n for n, _ in tc.column_aggregates("postgres", "board_name", "text")] == [
        "board_name.non_null",
        "board_name.distinct",
    ]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, "1"),
        (Decimal("705550.900000"), "705550.9"),
        (Decimal("0.000000"), "0"),
        (Decimal("1.2E+3"), "1200"),
        (42, "42"),
        (date(2024, 12, 30), "2024-12-30"),
        (datetime(2026, 12, 17, 6, 15, 40, 645401), "2026-12-17T06:15:40.645401+00:00"),
        (
            datetime(2026, 12, 17, 7, 15, 40, tzinfo=timezone(timedelta(hours=1))),
            "2026-12-17T06:15:40+00:00",
        ),
    ],
)
def test_normalise_makes_both_drivers_values_comparable(value: Any, expected: str | None) -> None:
    assert tc.normalise(value) == expected


def test_compare_reports_every_kind_of_difference() -> None:
    left = {"marts.a": {"rows": "1", "x.sum": "2"}, "marts.only_left": {"rows": "0"}}
    right = {"marts.a": {"rows": "1", "x.sum": "3", "y.sum": "1"}}
    assert tc.compare(left, right) == [
        "marts.a.x.sum: 2 != 3",
        "marts.a.y.sum: <missing> != 1",
        "marts.only_left: only in left",
    ]
    assert tc.compare(left, left) == []


class FakeCursor:
    """Answers the information_schema query, then one aggregate query per table."""

    def __init__(self, columns: list[tuple[str, str, str, str]]) -> None:
        self.columns = columns
        self.queries: list[str] = []
        self.pending: Sequence[Any] = []

    def execute(self, query: str, *args: Any) -> None:
        self.queries.append(query)
        self.pending = self.columns if "information_schema" in query else []

    def fetchall(self) -> Sequence[Any]:
        return self.pending

    def fetchone(self) -> Sequence[Any]:
        # One value per aggregate in the select list.
        query = self.queries[-1]
        return [0] * sum(query.count(f"{fn}(") for fn in ("count", "sum", "min", "max"))


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self._cursor = cursor

    def cursor(self) -> FakeCursor:
        return self._cursor

    def close(self) -> None:
        pass


def test_snapshot_skips_surrogate_keys_and_time_dependent_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    cursor = FakeCursor(
        [
            ("marts", "mart_pipeline_health", "source", "text"),
            ("marts", "mart_pipeline_health", "days_since_last_success", "numeric"),
            ("marts", "dim_site", "site_key", "text"),
            ("marts", "dim_site", "site_name", "text"),
        ]
    )
    monkeypatch.setattr(tc, "connect", lambda target: FakeConnection(cursor))
    result = tc.snapshot("postgres")
    assert set(result) == {"marts.dim_site", "marts.mart_pipeline_health"}
    assert set(result["marts.dim_site"]) == {"rows", "site_name.non_null", "site_name.distinct"}
    assert "days_since_last_success.sum" not in result["marts.mart_pipeline_health"]
    assert not any("site_key" in q for q in cursor.queries[1:])


def test_compare_command_exits_non_zero_on_any_difference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"marts.t": {"rows": "5"}}))
    b.write_text(json.dumps({"marts.t": {"rows": "5"}}))
    assert tc.main(["compare", str(a), str(b)]) == 0
    b.write_text(json.dumps({"marts.t": {"rows": "6"}}))
    assert tc.main(["compare", str(a), str(b)]) == 1
    assert "marts.t.rows: 5 != 6" in capsys.readouterr().out


def test_unknown_target_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown target"):
        tc.connect("oracle")


def test_utc_constant_is_used_for_naive_values() -> None:
    assert tc.normalise(datetime(2020, 1, 1)) == datetime(2020, 1, 1, tzinfo=UTC).isoformat()
