"""Builds CI's fixture data from real PHS responses in the local landing zone.

Usage, after a live `make run` has filled data/landing/:

    uv run python -m ingestion.tests.build_ci_fixtures

Writes ingestion/tests/fixtures/ci/, which fixture_server.py serves to
`make ingest-fixtures` in CI. Two boards and three sites over 70 weeks,
long enough for every window in mart_trends to produce values: rolling
4 and 13 weeks, year-on-year at 52 weeks back, the 53-week ISO year
2020, and both attendance categories ('New planned' starts 2020-11-08).

Every row is a real PHS row, with two exceptions, both needed for the
dbt tests to hold on a subset:
- The Scotland population row is the sum of the two boards, not the
  real Scotland figure, since assert_boards_sum_to_scotland_population
  requires boards to add up to it.
- The quarantine cases from ae_weekly_sample.csv (the G405H duplicate
  key and an unparseable date) are appended, so CI keeps exercising
  quarantine end to end.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
LANDING = REPO_ROOT / "data" / "landing"
FIXTURES = Path(__file__).parent / "fixtures"
OUT = FIXTURES / "ci"

BOARDS = ("S08000015", "S08000016")  # NHS Ayrshire and Arran, NHS Borders
SITES = ("A111H", "A210H", "B120H")
FIRST_WEEK, LAST_WEEK = 20200607, 20211003  # 70 weekly rows per site
# One year only, so weeks in 2021 take mart_rates' fallback year and
# both branches of that rule get exercised.
POPULATION_YEAR = 2020
SCOTLAND = "S92000003"


def _newest(source: str, pattern: str) -> Path:
    files = sorted((LANDING / source).rglob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        raise SystemExit(f"no landing files for {source}: run `make run` against the live API first")
    return files[0]


def _newest_complete_json(source: str) -> list[dict[str, Any]]:
    # Paginated sources land one file per page, so take the largest of the newest day.
    newest_day = _newest(source, "*.json").parent
    pages = [json.loads(p.read_text()) for p in newest_day.glob("*.json")]
    return max(pages, key=len)


def build_ae_weekly() -> list[list[str]]:
    with _newest("ae_weekly", "*.csv").open(newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = [
            r for r in reader if r[3] in SITES and FIRST_WEEK <= int(r[0]) <= LAST_WEEK and r[2] in BOARDS
        ]
    rows.sort(key=lambda r: (r[0], r[3], r[5]))
    with (FIXTURES / "ae_weekly_sample.csv").open(newline="") as f:
        sample = list(csv.reader(f))[1:]
    # The G405H duplicate natural key (ADR 0003) and month 13 (an unparseable date).
    quarantine_cases = [r for r in sample if r[3] == "G405H" or r[0] == "20151332"]
    return [header, *rows, *quarantine_cases]


def build_lookups() -> dict[str, list[dict[str, Any]]]:
    sites = [r for r in _newest_complete_json("ae_sites") if r["TreatmentLocationCode"] in SITES]
    boards = [r for r in _newest_complete_json("health_board") if r["HB"] in BOARDS]
    population = [
        r for r in _newest_complete_json("population") if r["HB"] in BOARDS and r["Year"] == POPULATION_YEAR
    ]
    board_totals = [r for r in population if r["Sex"] == "All"]
    numeric = [k for k in board_totals[0] if k == "AllAges" or k.startswith("Age")]
    # Derived, not real: the real Scotland total is all 14 boards, but
    # assert_boards_sum_to_scotland_population needs the Scotland row to
    # equal the sum of the boards present, so here it's these two boards' sum.
    scotland = {
        "Year": POPULATION_YEAR,
        "HB": SCOTLAND,
        "HBQF": "d",
        "Sex": "All",
        "SexQF": "d",
        **{k: sum(r[k] for r in board_totals) for k in numeric},
    }
    return {"ae_sites": sites, "health_board": boards, "population": [*population, scotland]}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    weekly = build_ae_weekly()
    with (OUT / "ae_weekly.csv").open("w", newline="") as f:
        csv.writer(f, quoting=csv.QUOTE_MINIMAL).writerows(weekly)
    lookups = build_lookups()
    (OUT / "lookups.json").write_text(json.dumps(lookups, indent=1) + "\n")
    print(f"ae_weekly: {len(weekly) - 1} rows; " + ", ".join(f"{k}: {len(v)}" for k, v in lookups.items()))


if __name__ == "__main__":
    main()
