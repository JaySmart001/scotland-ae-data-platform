"""The Power BI model in powerbi/, its parity values, and keeping its data out of git."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tools import powerbi_model_check as mc
from tools import powerbi_parity as pp

REPO = Path(__file__).resolve().parents[2]
POWERBI = REPO / "powerbi"
DEFINITION = POWERBI / "ScotlandAE.SemanticModel" / "definition"


# The model as committed.


def test_model_imports_the_planned_tables_from_marts() -> None:
    tables, one_sides = mc.parse_model()
    assert {t.name: t.mart for t in tables} == {
        "dim_attendance_category": "dim_attendance_category",
        "dim_date": "dim_date",
        "dim_health_board": "dim_health_board",
        "dim_site": "dim_site",
        "fct_ed_weekly": "fct_ed_weekly",
        "mart_pipeline_health": "mart_pipeline_health",
        "mart_rates": "mart_rates",
    }
    assert sorted(one_sides) == [
        ("dim_attendance_category", "attendance_category_key"),
        ("dim_date", "full_date"),
        ("dim_date", "full_date"),
        ("dim_health_board", "board_key"),
        ("dim_health_board", "board_key"),
        ("dim_site", "site_key"),
    ]


def test_renamed_columns_map_back_to_their_mart_columns() -> None:
    tables = {t.name: t for t in mc.parse_model()[0]}
    assert tables["mart_pipeline_health"].columns["started_at_utc"] == ("dateTime", "started_at")


def test_every_key_column_is_hidden() -> None:
    for path in (DEFINITION / "tables").glob("*.tmdl"):
        for block in re.split(r"\n\tcolumn ", path.read_text())[1:]:
            name = block.split("\n", 1)[0]
            if name.endswith("_key"):
                assert "\n\t\tisHidden" in block, f"{path.stem}.{name} is visible"


def test_dim_date_is_the_date_table_and_auto_date_time_is_off() -> None:
    dim_date = (DEFINITION / "tables" / "dim_date.tmdl").read_text()
    assert "\tdataCategory: Time\n" in dim_date
    assert re.search(r"column full_date\n(\t\t.*\n)*?\t\tisKey\n", dim_date)
    assert "annotation __PBI_TimeIntelligenceEnabled = 0" in (DEFINITION / "model.tmdl").read_text()


def test_tmdl_is_indented_with_tabs() -> None:
    for path in DEFINITION.rglob("*.tmdl"):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            assert not line.startswith(" "), f"{path.name}:{number} starts with a space"


def test_report_points_at_the_semantic_model_by_relative_path() -> None:
    pbip = json.loads((POWERBI / "ScotlandAE.pbip").read_text())
    assert pbip["artifacts"] == [{"report": {"path": "ScotlandAE.Report"}}]
    pbir = json.loads((POWERBI / "ScotlandAE.Report" / "definition.pbir").read_text())
    assert pbir["datasetReference"] == {"byPath": {"path": "../ScotlandAE.SemanticModel"}}


def test_no_ip_address_or_password_in_the_project() -> None:
    for path in POWERBI.rglob("*"):
        if path.is_file():
            text = path.read_text()
            assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text), path
            assert "password" not in text.lower(), path


@pytest.mark.parametrize(
    "path",
    [
        "powerbi/ScotlandAE.pbix",
        "ScotlandAE.pbix",
        "powerbi/ScotlandAE.pbit",
        "powerbi/ScotlandAE.SemanticModel/.pbi/cache.abf",
        "powerbi/ScotlandAE.SemanticModel/.pbi/localSettings.json",
        "powerbi/ScotlandAE.Report/.pbi/localSettings.json",
    ],
)
def test_power_bi_data_files_are_ignored(path: str) -> None:
    result = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=REPO, check=False)
    assert result.returncode == 0, f"{path} would be committed"


def test_model_definition_is_not_ignored() -> None:
    path = "powerbi/ScotlandAE.SemanticModel/definition/model.tmdl"
    assert (
        subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=REPO, check=False).returncode
        == 1
    )


# The model check.


def test_check_reports_missing_columns_wrong_types_and_duplicate_keys() -> None:
    table = mc.ModelTable(
        "dim_date", "dim_date", {"full_date": ("dateTime", "full_date"), "x": ("string", "x")}
    )
    problems = mc.check(
        [table],
        [("dim_date", "full_date")],
        {("dim_date", "full_date"): "int"},
        {("dim_date", "full_date"): 2},
    )
    assert problems == [
        "dim_date.full_date: dateTime in the model, int in SQL Server",
        "dim_date.x: marts.dim_date.x doesn't exist",
        "dim_date.full_date is the one side of a relationship but has 2 duplicates",
    ]


# Parity values.

START = date(2024, 1, 7)
Row = tuple[str, str, date, int, int]  # mart_board_weekly: code, name, week, attendances, within


def weekly_rows(board: str, weeks: int, skip: set[int] | None = None) -> list[Row]:
    rows: list[Row] = []
    for i in range(weeks):
        if skip and i in skip:
            continue
        rows.append((board, f"Board {board}", START + timedelta(days=7 * i), 100 + i, 90))
    return rows


def trends_for(weekly: list[Row]) -> list[tuple[Any, ...]]:
    """What mart_trends would hold: row windows over each board's rows in order."""
    out: list[tuple[Any, ...]] = []
    by_board: dict[str, list[Row]] = {}
    for row in weekly:
        by_board.setdefault(row[0], []).append(row)
    for board, rows in by_board.items():
        for i, (_, _, week, _, _) in enumerate(rows):
            sums: list[int | None] = []
            for n in (4, 13):
                window = rows[max(0, i - n + 1) : i + 1]
                full = len(window) == n
                sums += [
                    sum(r[3] for r in window) if full else None,
                    sum(r[4] for r in window) if full else None,
                ]
            prior = rows[i - 52][3] if i >= 52 else None
            out.append((board, week, *sums, prior))
    return out


def test_rolling_windows_are_blank_until_full() -> None:
    series = {START + timedelta(days=7 * i): pp.Week(100, 50) for i in range(13)}
    assert pp.rolling(series, START + timedelta(days=7 * 2), 4) is None
    assert pp.rolling(series, START + timedelta(days=7 * 3), 4) == pp.Week(400, 200)
    assert pp.rolling(series, START + timedelta(days=7 * 12), 13) == pp.Week(1300, 650)


def test_scotland_sums_boards_and_divides_by_their_summed_population() -> None:
    weekly = weekly_rows("A", 53) + weekly_rows("B", 53)
    rates = [(b, w, a, 50000 if b == "A" else 150000) for b, _, w, a, _ in weekly]
    rows, _, problems = pp.compute(weekly, rates, trends_for(weekly))
    assert problems == []
    latest = START + timedelta(days=7 * 52)
    scotland = next(r for r in rows if r.level == pp.SCOTLAND and r.week_ending == latest)
    assert scotland.attendances == 2 * 152
    assert scotland.per_100k == Decimal("152.0000")  # 304 * 100000 / 200000
    assert scotland.yoy_change_attendances == 2 * 152 - 2 * 100
    assert scotland.rolling_13w_share == pp.percent(13 * 90 * 2, 2 * sum(140 + i for i in range(13)))


def test_rank_is_by_13_week_share_highest_first_and_blank_before_13_weeks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pp, "BOARDS", ("A", "B"))
    weekly = weekly_rows("A", 13)
    weekly += [(b, n, w, a, within - 10) for b, n, w, a, within in weekly_rows("B", 13)]
    rates = [(b, w, a, 1000) for b, _, w, a, _ in weekly]
    rows, _, _ = pp.compute(weekly, rates, trends_for(weekly))
    last = START + timedelta(days=7 * 12)
    boards = {r.level: r.rank_13w for r in rows if r.week_ending == last and r.level != pp.SCOTLAND}
    assert boards == {"A": 1, "B": 2}
    assert all(r.rank_13w is None for r in rows if r.week_ending == START)


def test_cross_check_fails_when_a_week_is_missing() -> None:
    # Board B has no row for week 20. Row windows in mart_trends then span
    # 14 weeks of dates, while the DAX's date windows see 12 weeks of data.
    weekly = weekly_rows("A", 30) + weekly_rows("B", 30, skip={20})
    rates = [(b, w, a, 1000) for b, _, w, a, _ in weekly]
    _, _, problems = pp.compute(weekly, rates, trends_for(weekly))
    assert problems
    assert all(p.startswith("B ") for p in problems)


def test_dax_query_filters_to_the_parity_weeks_and_boards() -> None:
    query = pp.dax([date(2015, 2, 22), date(2026, 12, 6)])
    assert "TREATAS({DATE(2015, 2, 22), DATE(2026, 12, 6)}, dim_date[full_date])" in query
    assert 'dim_health_board[board_code] IN {"S08000015", "S08000016"}' in query
    assert query.count("EVALUATE") == 2
    assert "ROUND(v * 100, 4)" in query
