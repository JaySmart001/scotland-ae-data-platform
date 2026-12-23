"""The Power BI model in powerbi/, its parity values, and keeping its data out of git."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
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
    model = mc.parse_model()
    assert {t.name: t.mart for t in model.tables} == {
        "dim_attendance_category": "dim_attendance_category",
        "dim_date": "dim_date",
        "dim_health_board": "dim_health_board",
        "dim_site": "dim_site",
        "fct_ed_weekly": "fct_ed_weekly",
        "mart_pipeline_health": "mart_pipeline_health",
        "mart_rates": "mart_rates",
    }
    assert sorted((r.to_table, r.to_column) for r in model.relationships) == [
        ("dim_attendance_category", "attendance_category_key"),
        ("dim_date", "full_date"),
        ("dim_date", "full_date"),
        ("dim_health_board", "board_key"),
        ("dim_health_board", "board_key"),
        ("dim_site", "site_key"),
    ]


def test_renamed_columns_map_back_to_their_mart_columns() -> None:
    table = mc.parse_model().table("mart_pipeline_health")
    assert table is not None
    column = table.columns["started_at_utc"]
    assert (column.data_type, column.source, column.mart_column) == (
        "dateTime",
        "started_at_utc",
        "started_at",
    )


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
    # Only files git tracks can be published, so untracked local files such as
    # Finder's .DS_Store (binary, and git-ignored) are left out.
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--", "powerbi"], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout.split("\0")
    paths = [REPO / name for name in tracked if name]
    assert paths, "git ls-files found nothing under powerbi/"
    for path in paths:
        text = path.read_text(encoding="utf-8")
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


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("powerbi/ScotlandAE.SemanticModel/definition/model.tmdl", "auto"),
        ("powerbi/ScotlandAE.Report/definition/pages/pages.json", "auto"),
        # Outside powerbi/, nothing changes: the CI fixture is stored with CRLF.
        ("ingestion/tests/fixtures/ci/ae_weekly.csv", "unspecified"),
    ],
)
def test_power_bi_files_are_stored_with_lf_whatever_the_clients_setting(path: str, expected: str) -> None:
    # A save in Windows with core.autocrlf=false would otherwise commit CRLF
    # and show every line of every file as changed.
    out = subprocess.run(
        ["git", "check-attr", "text", "--", path], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout
    assert out.strip() == f"{path}: text: {expected}"


# The model check: Power BI's rules, without a database.


def test_committed_model_passes_every_power_bi_rule() -> None:
    assert mc.lint(mc.parse_model()) == []


@pytest.fixture
def broken(tmp_path: Path) -> Callable[[str, str, str], list[str]]:
    """Copies the model, makes one substitution in one file, and lints the copy."""
    shutil.copytree(POWERBI / "ScotlandAE.SemanticModel", tmp_path / "model")
    root = tmp_path / "model"

    def lint_with(file: str, old: str, new: str) -> list[str]:
        path = root / file
        text = path.read_text()
        assert old in text, f"{old!r} isn't in {file}"
        path.write_text(text.replace(old, new, 1))
        return mc.lint(mc.parse_model(root / "definition", root / "DAXQueries"))

    return lint_with


RATES = "definition/tables/mart_rates.tmdl"
HEALTH = "definition/tables/mart_pipeline_health.tmdl"
FACT = "definition/tables/fct_ed_weekly.tmdl"


@pytest.mark.parametrize(
    ("file", "old", "new", "expected"),
    [
        # The error Power BI Desktop gave: a measure named like a column in its own table.
        (
            RATES,
            "measure 'Weekly population' =",
            "measure Population =",
            "measure mart_rates[Population] has the same name as the column mart_rates[population]",
        ),
        # And in another table.
        (
            FACT,
            "measure 'Total attendances' =",
            "measure Attendances =",
            "measure fct_ed_weekly[Attendances] has the same name as the column mart_rates[attendances]",
        ),
        (
            RATES,
            "measure 'Population years used' =",
            "measure 'Within 4 Hours' =",
            "measure name 'within 4 hours' is used 2 times",
        ),
        (
            FACT,
            "DIVIDE([Within 4 hours], [Total attendances])",
            "DIVIDE([Within 4 hours], [Attendance])",
            "fct_ed_weekly[Share within 4 hours]: [Attendance] isn't a measure",
        ),
        (
            FACT,
            "SUM(fct_ed_weekly[number_over_4_hours])",
            "SUM(fct_ed_weekly[number_over_4_hour])",
            "fct_ed_weekly[Over 4 hours]: fct_ed_weekly[number_over_4_hour] doesn't exist",
        ),
        (
            FACT,
            "SUM(fct_ed_weekly[number_over_8_hours])",
            "SUM(fct_ed_weekly[number_over_8_hours]",
            "fct_ed_weekly[Over 8 hours]: unbalanced ()",
        ),
        (
            FACT,
            "measure 'Weeks with data' = DISTINCTCOUNT(fct_ed_weekly[week_ending])",
            "measure 'Weeks with data' = [Rolling 4w attendances]",
            "measures refer to each other in a cycle: Weeks with data -> Rolling 4w attendances "
            "-> Weeks with data",
        ),
        (
            "DAXQueries/Parity.dax",
            "[Board rank by 13w share]",
            "[Board rank]",
            "Parity.dax: [Board rank] isn't a measure",
        ),
        (
            "definition/relationships.tmdl",
            "toColumn: dim_site.site_key",
            "toColumn: dim_site.site_id",
            "relationship fct_ed_weekly_site_key: dim_site.site_id doesn't exist",
        ),
        (
            "definition/relationships.tmdl",
            "toColumn: dim_date.full_date\n\nrelationship fct_ed_weekly_site_key",
            "toColumn: dim_date.iso_year\n\nrelationship fct_ed_weekly_site_key",
            "relationship fct_ed_weekly_week_ending: dateTime to int64, the types must match",
        ),
        (
            "definition/relationships.tmdl",
            "toColumn: dim_health_board.board_key",
            "toColumn: dim_health_board.board_key\n\tcrossFilteringBehavior: bothDirections",
            "more than one active filter path from dim_date to mart_rates",
        ),
        (
            "definition/relationships.tmdl",
            "fromColumn: mart_rates.board_key",
            "fromColumn: fct_ed_weekly.board_key",
            "2 active relationships between dim_health_board and fct_ed_weekly",
        ),
        (
            "definition/tables/dim_date.tmdl",
            "\t\tisKey\n",
            "",
            "dim_date is the date table but doesn't have exactly one dateTime key column",
        ),
        (
            "definition/tables/dim_date.tmdl",
            "\tdataCategory: Time\n",
            "",
            "0 tables are marked as the date table, expected 1",
        ),
        (
            "definition/tables/dim_date.tmdl",
            '"quarter_number", "financial_year", "is_winter"',
            '"quarter_number", "is_winter"',
            "dim_date: sourceColumn financial_year isn't returned by the partition's query",
        ),
        # Power BI ignores a colour it can't read, without an error.
        (
            HEALTH,
            '"failed", "#C62828"',
            '"failed", "#C6282"',
            "mart_pipeline_health[Status colour]: '#C6282' isn't a #RRGGBB colour",
        ),
        (
            HEALTH,
            'TRUE(), "#C62828")',
            'TRUE(), "red")',
            "mart_pipeline_health[Stuck running colour]: a formatting measure returns no colour",
        ),
        # The Status colour Desktop couldn't parse: "The syntax for 'Status' is incorrect".
        (
            HEALTH,
            "VAR _status = SELECTEDVALUE(mart_pipeline_health[status]) RETURN IF(NOT ISBLANK(_status), "
            "SWITCH(_status,",
            "VAR Status = SELECTEDVALUE(mart_pipeline_health[status]) RETURN IF(NOT ISBLANK(Status), "
            "SWITCH(Status,",
            "mart_pipeline_health[Status colour]: Desktop rejects VAR Status as a syntax error; "
            "prefix it with an underscore (_status)",
        ),
        # A misspelt status would paint every skipped row amber.
        (
            HEALTH,
            '"skipped", "#1B7F3B"',
            '"skiped", "#1B7F3B"',
            "mart_pipeline_health[Status colour]: 'skiped' isn't a value the columns it tests can hold",
        ),
        (
            "definition/model.tmdl",
            "ref table mart_pipeline_health\n",
            "",
            "model.tmdl's ref table lines don't match the files in tables/",
        ),
    ],
)
def test_lint_catches_what_power_bi_refuses(
    broken: Callable[[str, str, str], list[str]], file: str, old: str, new: str, expected: str
) -> None:
    assert expected in broken(file, old, new)


def test_formatting_measures_are_in_the_formatting_folder() -> None:
    health = mc.parse_model().table("mart_pipeline_health")
    assert health is not None
    assert {m for m, f in health.measure_folders.items() if f == "Formatting"} == {
        "Status colour",
        "Stuck running colour",
    }


def test_a_variable_named_like_a_column_is_allowed(broken: Callable[[str, str, str], list[str]]) -> None:
    # Desktop returned 1 for VAR is_stuck_running in this table; only the word Status failed.
    problems = broken(HEALTH, "VAR _status =", "VAR is_stuck_running =")
    assert not [p for p in problems if "VAR" in p]


def test_known_statuses_are_the_ones_the_pipeline_writes() -> None:
    audit = (REPO / "ingestion" / "ae_pipeline" / "audit.py").read_text()
    written = set(re.findall(r"SET status = '(\w+)'", audit)) | set(
        re.findall(r"VALUES \(%s, %s, '(\w+)'", audit)
    )
    assert written == mc.KNOWN_VALUES[("mart_pipeline_health", "status")]


def test_string_literals_skip_comments() -> None:
    assert mc.string_literals('IF(x = "a", "#FF0000") // "no"\n/* "no" */ & "say ""hi"""') == [
        "a",
        "#FF0000",
        'say "hi"',
    ]


def test_references_ignore_strings_and_comments() -> None:
    qualified, bare = mc.references("\"[not a ref]\" & t[c] // [comment]\n& [Measure] & 'My table'[x]")
    assert qualified == [("t", "c"), ("My table", "x")]
    assert bare == ["Measure"]


# The model check against SQL Server.


def test_check_reports_missing_columns_wrong_types_keys_orphans_and_date_gaps() -> None:
    table = mc.ModelTable("dim_date", "dim_date")
    table.columns = {
        "full_date": mc.Column("dateTime", "full_date", "full_date", True),
        "x": mc.Column("string", "x", "x"),
    }
    model = mc.Model([table], [mc.Relationship("r", "f", "c", "dim_date", "full_date")], [], [], [], {})
    problems = mc.check(
        model,
        {("dim_date", "full_date"): "int"},
        {"r": 2},
        {"r": 5},
        {"dim_date": (0, 1, 3)},
    )
    assert problems == [
        "dim_date.full_date: dateTime in the model, int in SQL Server",
        "dim_date.x: marts.dim_date.x doesn't exist",
        "dim_date.full_date is the one side of r but has 2 duplicates",
        "f.c has 5 values with no match in dim_date.full_date",
        "dim_date can't be the date table: 0 duplicate dates, 1 nulls, 3 missing days",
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
    out: list[list[Any]] = []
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
            out.append([board, week, *sums, prior])
    # rank() over (partition by week_ending order by share desc), on round(100.0 * n / d, 1).
    by_week: dict[date, list[list[Any]]] = {}
    for trend in out:
        by_week.setdefault(trend[1], []).append(trend)
    for rows_in_week in by_week.values():
        weekly_share = {
            id(r): sql_share(*next(w[3:5] for w in weekly if w[0] == r[0] and w[2] == r[1]))
            for r in rows_in_week
        }
        rolling_share = {id(r): sql_share(r[4], r[5]) if r[4] is not None else None for r in rows_in_week}
        for r in rows_in_week:
            for shares in (weekly_share, rolling_share):
                mine = shares[id(r)]
                r.append(
                    None
                    if mine is None
                    else 1 + sum(1 for v in shares.values() if v is not None and v > mine)
                )
    return [tuple(r) for r in out]


def sql_share(attendances: int, within: int) -> Decimal:
    return (Decimal(within) * 100 / Decimal(attendances)).quantize(Decimal("0.1"), ROUND_HALF_UP)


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
    assert {r.level: r.rank_weekly for r in rows if r.week_ending == START} == {
        "A": 1,
        "B": 2,
        pp.SCOTLAND: None,
    }


def test_ranks_are_among_every_board_even_when_only_one_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    # The DAX query filters to the parity boards the way a slicer would. ALL keeps the
    # rank among every board, as mart_trends has it; ALLSELECTED would make B first.
    monkeypatch.setattr(pp, "BOARDS", ("B",))
    weekly = [
        (b, n, w, a, within - offset)
        for offset, board in ((0, "A"), (10, "B"), (20, "C"))
        for b, n, w, a, within in weekly_rows(board, 13)
    ]
    rates = [(b, w, a, 1000) for b, _, w, a, _ in weekly]
    rows, _, problems = pp.compute(weekly, rates, trends_for(weekly))
    assert problems == []
    last = START + timedelta(days=7 * 12)
    b = next(r for r in rows if r.level == "B" and r.week_ending == last)
    assert (b.rank_13w, b.rank_weekly) == (2, 2)


def test_ranks_tie_at_the_marts_precision_and_skip() -> None:
    # 56.64% and 56.61% are both 56.6 in the marts, so they tie, and the next board is 3rd.
    week = START
    series = {
        "A": {week: pp.Week(10000, 5664)},
        "B": {week: pp.Week(10000, 5661)},
        "C": {week: pp.Week(10000, 5000)},
    }
    assert pp.ranks(series, week, 1) == {"A": 1, "B": 1, "C": 3}


def test_ranks_round_half_up_like_the_marts() -> None:
    # 56.65% exactly is 56.7 in SQL's round(), so it ties with 56.70%. Unrounded,
    # or rounded half to even (56.6), A would come second.
    series = {"A": {START: pp.Week(2000, 1133)}, "B": {START: pp.Week(1000, 567)}}
    assert pp.ranks(series, START, 1) == {"A": 1, "B": 1}


def test_cross_check_fails_when_a_rank_differs_from_mart_trends() -> None:
    weekly = weekly_rows("A", 13) + [(b, n, w, a, x - 10) for b, n, w, a, x in weekly_rows("B", 13)]
    trends = trends_for(weekly)
    swapped = [(*t[:7], 3 - t[7], t[8]) if t[1] == START else t for t in trends]
    _, _, problems = pp.compute(weekly, [(b, w, a, 1000) for b, _, w, a, _ in weekly], swapped)
    assert sorted(problems) == [
        f"A {START}: weekly rank 1 here, 2 in mart_trends",
        f"B {START}: weekly rank 2 here, 1 in mart_trends",
    ]


def test_cross_check_fails_when_a_week_is_missing() -> None:
    # Board B has no row for week 20. Row windows in mart_trends then span
    # 14 weeks of dates, while the DAX's date windows see 12 weeks of data.
    weekly = weekly_rows("A", 30) + weekly_rows("B", 30, skip={20})
    rates = [(b, w, a, 1000) for b, _, w, a, _ in weekly]
    _, _, problems = pp.compute(weekly, rates, trends_for(weekly))
    assert any(p.startswith("B ") and "rolling" in p for p in problems)
    # A's own windows are fine; only its rank moves, because B's 13-week share does.
    assert all(p.startswith("B ") or " rank " in p for p in problems)


def test_dax_query_filters_to_the_parity_weeks_and_boards() -> None:
    query = pp.dax([date(2015, 2, 22), date(2026, 12, 6)])
    assert "TREATAS({DATE(2015, 2, 22), DATE(2026, 12, 6)}, dim_date[full_date])" in query
    # A filter argument, as a slicer would apply, not FILTER after grouping.
    assert 'TREATAS({"S08000015", "S08000016"}, dim_health_board[board_code])' in query
    assert "FILTER(" not in query
    assert query.count("EVALUATE") == 2
    # Both result sets carry both ranks, so Scotland's blank ranks are checked too.
    assert query.count('"Rank by 13w share", [Board rank by 13w share]') == 2
    assert query.count('"Rank by weekly share", [Board rank by weekly share]') == 2
    assert "ROUND(v * 100, 4)" in query


def test_rank_measures_rank_every_board_and_need_exactly_one() -> None:
    table = mc.parse_model().table("fct_ed_weekly")
    assert table is not None
    for name in ("Board rank by 13w share", "Board rank by weekly share"):
        dax = table.measures[name]
        assert "ALL(dim_health_board)" in dax, name
        assert "ALLSELECTED" not in dax, name
        assert "HASONEVALUE(dim_health_board[board_key])" in dax, name
