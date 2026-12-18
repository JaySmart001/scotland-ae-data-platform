"""Expected values for the Power BI measures, from the SQL Server marts.

    python -m tools.powerbi_parity [--markdown FILE] [--dax FILE]

Power BI's DAX can't run anywhere but Power BI Desktop, so its measures
are checked the way the SQL Server build was (ADR 0013): compute the
same numbers independently and compare. This reads mart_board_weekly
and mart_rates as reporter and recomputes, in Python, what each measure
should return for two boards and for Scotland in a handful of weeks
chosen to cover the edges: before any rolling window is full, the first
week with each, the last week without a prior year and the first with
one, the 53-week ISO year, and the latest week.

The definitions follow the DAX, not the SQL: rolling windows are the
28 or 91 days up to the week, blank unless every week in them has data;
the prior year is the week 364 days earlier; Scotland is the sum of the
boards, and its rate divides by the boards' summed population that week.
Board ranks are among all 14 boards, on the share in tenths of a percent
as the marts publish it, so ties match the warehouse.

Before printing anything, every board-week's rolling sums, prior-year
attendances and both ranks are compared with mart_trends, which computes
them with row windows and rank(). If the two definitions ever disagree (a
missing week would do it), this fails instead of producing expected
values nobody can trust.

--dax writes the matching DAX query, which DAX query view in Power BI
Desktop runs against the imported model. Its rows should equal the
markdown table to 4 decimal places.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

BOARDS = ("S08000015", "S08000016")  # NHS Ayrshire and Arran, NHS Borders: in CI's fixtures too
SCOTLAND = "Scotland"
FOUR_DP = Decimal("0.0001")


@dataclass(frozen=True)
class Week:
    attendances: int
    within_4_hours: int


@dataclass(frozen=True)
class Expected:
    level: str
    week_ending: date
    attendances: int
    share: Decimal | None
    rolling_4w_share: Decimal | None
    rolling_13w_share: Decimal | None
    yoy_change_attendances: int | None
    yoy_change_share_points: Decimal | None
    per_100k: Decimal | None
    rank_13w: int | None
    rank_weekly: int | None


def percent(numerator: int, denominator: int) -> Decimal | None:
    if denominator == 0:
        return None
    return (Decimal(numerator) * 100 / Decimal(denominator)).quantize(FOUR_DP, ROUND_HALF_UP)


def rolling(series: dict[date, Week], week: date, weeks: int) -> Week | None:
    """The window DATESINPERIOD gives: the 7 * weeks days up to and including week."""
    start = week - timedelta(days=7 * weeks)
    inside = [w for d, w in series.items() if start < d <= week]
    if len(inside) != weeks:
        return None
    return Week(sum(w.attendances for w in inside), sum(w.within_4_hours for w in inside))


def rolling_share(series: dict[date, Week], week: date, weeks: int) -> Decimal | None:
    window = rolling(series, week, weeks)
    return percent(window.within_4_hours, window.attendances) if window else None


def unrounded_share(w: Week) -> Decimal | None:
    return Decimal(w.within_4_hours) / Decimal(w.attendances) if w.attendances else None


def expected_for(
    level: str,
    series: dict[date, Week],
    population: dict[date, tuple[int, int]],
    week: date,
    rank_13w: int | None,
    rank_weekly: int | None,
) -> Expected:
    current = series[week]
    prior = series.get(week - timedelta(days=364))
    share_now, share_prior = unrounded_share(current), unrounded_share(prior) if prior else None
    points = None
    if share_now is not None and share_prior is not None:
        points = ((share_now - share_prior) * 100).quantize(FOUR_DP, ROUND_HALF_UP)
    rate = None
    if week in population and population[week][1]:
        attendances, people = population[week]
        rate = (Decimal(attendances) * 100000 / Decimal(people)).quantize(FOUR_DP, ROUND_HALF_UP)
    return Expected(
        level=level,
        week_ending=week,
        attendances=current.attendances,
        share=percent(current.within_4_hours, current.attendances),
        rolling_4w_share=rolling_share(series, week, 4),
        rolling_13w_share=rolling_share(series, week, 13),
        yoy_change_attendances=current.attendances - prior.attendances if prior else None,
        yoy_change_share_points=points,
        per_100k=rate,
        rank_13w=rank_13w,
        rank_weekly=rank_weekly,
    )


def choose_weeks(weeks: Sequence[date]) -> list[date]:
    """Positions that sit on an edge of a window, plus the ISO 53-week year and the latest."""
    ordered = sorted(set(weeks))
    picks = {ordered[i] for i in (0, 3, 12, 51, 52) if i < len(ordered)}
    picks.add(ordered[-1])
    picks.update(d for d in ordered if d == date(2021, 1, 3))  # ISO week 53 of 2020
    return sorted(picks)


def tenths(w: Week) -> int:
    """The share in tenths of a percent, rounded half up: the marts' round(100.0 * n / d, 1)."""
    return int(
        (Decimal(w.within_4_hours) * 1000 / Decimal(w.attendances)).quantize(Decimal(1), ROUND_HALF_UP)
    )


def ranks(board_series: dict[str, dict[date, Week]], week: date, weeks: int) -> dict[str, int]:
    """RANKX(ALL(dim_health_board), ..., DESC, SKIP) on the share over `weeks` weeks, in tenths
    of a percent. Every board is ranked, whatever is filtered; boards without a share get none."""
    shares = {}
    for board, series in board_series.items():
        window = rolling(series, week, weeks)
        if window and window.attendances:
            shares[board] = tenths(window)
    return {b: 1 + sum(1 for other in shares.values() if other > s) for b, s in shares.items()}


def cross_check(board_series: dict[str, dict[date, Week]], trends: list[tuple[Any, ...]]) -> list[str]:
    """Date windows here against mart_trends' row windows, for every board-week."""
    problems = []
    rank_cache: dict[tuple[date, int], dict[str, int]] = {}
    for code, week, r4_att, r4_within, r13_att, r13_within, prior_att, rank_weekly, rank_13w in trends:
        series = board_series[code]
        for weeks, theirs in ((1, rank_weekly), (13, rank_13w)):
            if (week, weeks) not in rank_cache:
                rank_cache[(week, weeks)] = ranks(board_series, week, weeks)
            my_rank = rank_cache[(week, weeks)].get(code)
            if my_rank != theirs:
                label = "weekly" if weeks == 1 else f"{weeks}w"
                problems.append(f"{code} {week}: {label} rank {my_rank} here, {theirs} in mart_trends")
        for weeks, att, within in ((4, r4_att, r4_within), (13, r13_att, r13_within)):
            window = rolling(series, week, weeks)
            mine = (window.attendances, window.within_4_hours) if window else (None, None)
            if mine != (att, within):
                problems.append(
                    f"{code} {week}: rolling {weeks}w {mine} here, {(att, within)} in mart_trends"
                )
        prior = series.get(week - timedelta(days=364))
        if (prior.attendances if prior else None) != prior_att:
            problems.append(f"{code} {week}: prior year {prior} here, {prior_att} in mart_trends")
    return problems


def compute(
    weekly: list[tuple[Any, ...]], rates: list[tuple[Any, ...]], trends: list[tuple[Any, ...]]
) -> tuple[list[Expected], dict[str, str], list[str]]:
    board_series: dict[str, dict[date, Week]] = defaultdict(dict)
    names: dict[str, str] = {}
    for code, name, week, attendances, within in weekly:
        board_series[code][week] = Week(attendances, within)
        names[code] = name
    scotland: dict[date, Week] = {}
    for series in board_series.values():
        for week, w in series.items():
            total = scotland.get(week, Week(0, 0))
            scotland[week] = Week(total.attendances + w.attendances, total.within_4_hours + w.within_4_hours)

    board_population: dict[str, dict[date, tuple[int, int]]] = defaultdict(dict)
    scotland_population: dict[date, tuple[int, int]] = {}
    for code, week, attendances, population in rates:
        board_population[code][week] = (attendances, population)
        a, p = scotland_population.get(week, (0, 0))
        scotland_population[week] = (a + attendances, p + population)

    problems = cross_check(board_series, trends)
    rows = []
    for week in choose_weeks(list(scotland)):
        ranks_13w, ranks_weekly = ranks(board_series, week, 13), ranks(board_series, week, 1)
        for code in BOARDS:
            if week in board_series.get(code, {}):
                rows.append(
                    expected_for(
                        code,
                        board_series[code],
                        board_population[code],
                        week,
                        ranks_13w.get(code),
                        ranks_weekly.get(code),
                    )
                )
        # No single board in context, so both ranks are blank.
        rows.append(expected_for(SCOTLAND, scotland, scotland_population, week, None, None))
    return rows, names, problems


def show(value: object) -> str:
    return "blank" if value is None else str(value)


def markdown(rows: list[Expected], names: dict[str, str]) -> str:
    header = (
        "| Level | Week ending | Attendances | Share within 4h (%) | Rolling 4w share (%) "
        "| Rolling 13w share (%) | YoY change attendances | YoY change share (points) "
        "| Per 100,000 | Rank by 13w share | Rank by weekly share |"
    )
    lines = [header, "|" + "---|" * 11]
    for r in sorted(rows, key=lambda r: (r.level == SCOTLAND, r.level, r.week_ending)):
        label = names.get(r.level, r.level)
        values = [
            label,
            r.week_ending.isoformat(),
            r.attendances,
            r.share,
            r.rolling_4w_share,
            r.rolling_13w_share,
            r.yoy_change_attendances,
            r.yoy_change_share_points,
            r.per_100k,
            r.rank_13w,
            r.rank_weekly,
        ]
        lines.append("| " + " | ".join(show(v) for v in values) + " |")
    return "\n".join(lines) + "\n"


def _rounded(name: str, measure: str, scale: str = "") -> str:
    return f'"{name}", VAR v = [{measure}] RETURN IF(NOT ISBLANK(v), ROUND(v{scale}, 4))'


MEASURES = [
    '"Rank by 13w share", [Board rank by 13w share]',
    '"Rank by weekly share", [Board rank by weekly share]',
    '"Attendances", [Total attendances]',
    _rounded("Share within 4h (%)", "Share within 4 hours", " * 100"),
    _rounded("Rolling 4w share (%)", "Rolling 4w share within 4 hours", " * 100"),
    _rounded("Rolling 13w share (%)", "Rolling 13w share within 4 hours", " * 100"),
    '"YoY change attendances", [YoY change attendances]',
    _rounded("YoY change share (points)", "YoY change share within 4 hours", " * 100"),
    _rounded("Per 100,000", "Attendances per 100,000"),
]


def dax(weeks: list[date]) -> str:
    dates = ", ".join(f"DATE({d.year}, {d.month}, {d.day})" for d in weeks)
    boards = ", ".join(f'"{b}"' for b in BOARDS)
    measures = ",\n        ".join(MEASURES)
    return f"""// Expected results: docs/powerbi/parity_expected.md, written by `make powerbi-parity`
// from the same SQL Server data at the same time as this query.
// Run after a refresh; every value should match to 4 decimal places.
DEFINE
    VAR ParityWeeks = TREATAS({{{dates}}}, dim_date[full_date])

// Board level, grouped by board code and name. The two boards are a
// filter, as a slicer would be: the ranks must still be among all 14.
EVALUATE
    SUMMARIZECOLUMNS(
        dim_health_board[board_code],
        dim_health_board[board_name],
        dim_date[full_date],
        ParityWeeks,
        TREATAS({{{boards}}}, dim_health_board[board_code]),
        {measures}
    )
    ORDER BY dim_health_board[board_code], dim_date[full_date]

// Scotland: no board in context, so every measure covers all boards and
// both ranks are blank.
EVALUATE
    SUMMARIZECOLUMNS(
        dim_date[full_date],
        ParityWeeks,
        {measures}
    )
    ORDER BY dim_date[full_date]
"""


def fetch(cur: Any) -> tuple[list[Any], list[Any], list[Any]]:
    cur.execute(
        "select board_code, board_name, week_ending, attendances, within_4_hours from marts.mart_board_weekly"
    )
    weekly = [tuple(r) for r in cur.fetchall()]
    cur.execute("select board_code, week_ending, attendances, population from marts.mart_rates")
    rates = [tuple(r) for r in cur.fetchall()]
    cur.execute(
        "select board_code, week_ending, rolling_4w_attendances, rolling_4w_within_4_hours, "
        "rolling_13w_attendances, rolling_13w_within_4_hours, attendances_prior_year, "
        "rank_by_share_within_4_hours, "
        # The order the board comparison page shows: rolling_13w_share_within_4_hours, ranked.
        # A whole week is null together until 13 weeks exist, so nulls never interleave.
        "case when rolling_13w_share_within_4_hours is not null then rank() over ("
        "partition by week_ending order by rolling_13w_share_within_4_hours desc) end "
        "from marts.mart_trends"
    )
    trends = [tuple(r) for r in cur.fetchall()]
    return weekly, rates, trends


def main(argv: Sequence[str] | None = None) -> int:
    from tools.sqlserver_reporter_check import connect

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--markdown", type=Path, help="write the expected values here")
    parser.add_argument("--dax", type=Path, help="write the matching DAX query here")
    args = parser.parse_args(argv)

    conn = connect("reporter")
    try:
        weekly, rates, trends = fetch(conn.cursor())
    finally:
        conn.close()

    rows, names, problems = compute(weekly, rates, trends)
    for line in problems:
        print(f"FAIL {line}")
    if problems:
        return 1
    print(f"date windows and ranks agree with mart_trends on all {len(trends)} board-weeks")
    table = markdown(rows, names)
    weeks = sorted({r.week_ending for r in rows})
    print(table, end="")
    if args.markdown:
        args.markdown.write_text(table)
    if args.dax:
        args.dax.parent.mkdir(parents=True, exist_ok=True)
        args.dax.write_text(dax(weeks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
