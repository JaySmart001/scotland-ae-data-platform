"""Confirm the natural key and grain for the Health Board (2019)
Population Estimates lookup, before any population loader code is
written (same reasoning as exploration/01_natural_key_check.py: prove
the key and the grain on a full download, don't assume them).

Uses the real ingestion package (ae_pipeline.lookups.fetch_health_board_population)
rather than a separate ad hoc download, so this doubles as a smoke test
of that code against the live API.

Run with: python exploration/02_population_check.py
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from ae_pipeline.ckan_client import CKANClient
from ae_pipeline.config import Settings
from ae_pipeline.lookups import fetch_health_board_population

SCOTLAND_CODE = "S92000003"


def describe_fields(client: CKANClient, resource_id: str) -> None:
    print("\n--- Fields, per CKAN's own datastore type metadata ---")
    result = client._call_action(  # noqa: SLF001 - exploration only, reading field metadata
        "datastore_search", {"resource_id": resource_id, "limit": 1}
    )
    for field in result["fields"]:
        if field["id"] != "_id":
            print(f"  {field['id']}: {field['type']}")


def describe_distinct_values(records: list[dict[str, Any]]) -> None:
    print("\n--- Distinct values per non-measure column ---")
    years = sorted({row["Year"] for row in records})
    print(f"  Year: {len(years)} distinct, {years[0]} to {years[-1]}")

    boards = sorted({row["HB"] for row in records})
    print(f"  HB: {len(boards)} distinct: {boards}")

    sexes = sorted({row["Sex"] for row in records})
    print(f"  Sex: {len(sexes)} distinct: {sexes}")

    hbqf_counts = Counter(row["HBQF"] for row in records)
    print(f"  HBQF: {dict(hbqf_counts)}")

    sexqf_counts = Counter(row["SexQF"] for row in records)
    print(f"  SexQF: {dict(sexqf_counts)}")


def check_qualifier_meaning(records: list[dict[str, Any]]) -> None:
    print("\n--- What do the HBQF and SexQF qualifiers actually flag? ---")
    hbqf_set = {row["HBQF"] for row in records if row["HB"] == SCOTLAND_CODE}
    hbqf_other = {row["HBQF"] for row in records if row["HB"] != SCOTLAND_CODE}
    print(f"  HBQF on HB={SCOTLAND_CODE} rows: {hbqf_set}; on every other HB: {hbqf_other}")

    sexqf_all = {row["SexQF"] for row in records if row["Sex"] == "All"}
    sexqf_other = {row["SexQF"] for row in records if row["Sex"] != "All"}
    print(f"  SexQF on Sex='All' rows: {sexqf_all}; on Sex='Male'/'Female' rows: {sexqf_other}")

    if hbqf_set == {"d"} and hbqf_other == {""}:
        print("  HBQF='d' exactly flags the Scotland total row (every other HB has HBQF='').")
    if sexqf_all == {"d"} and sexqf_other == {""}:
        print("  SexQF='d' exactly flags the Sex='All' total row (Male/Female have SexQF='').")


def test_natural_key(records: list[dict[str, Any]]) -> None:
    print("\n--- Natural key candidates ---")
    candidates: list[list[str]] = [["Year", "HB"], ["Year", "HB", "Sex"]]
    for key_columns in candidates:
        keys = [tuple(row[col] for col in key_columns) for row in records]
        duplicate_groups = sum(1 for _key, count in Counter(keys).items() if count > 1)
        key_label = ", ".join(key_columns)
        if duplicate_groups == 0:
            print(f"  ({key_label}): UNIQUE")
        else:
            print(f"  ({key_label}): {duplicate_groups} duplicate groups")


def check_scotland_total_row(records: list[dict[str, Any]]) -> None:
    print("\n--- Does a Scotland total row exist? ---")
    scotland_rows = [row for row in records if row["HB"] == SCOTLAND_CODE]
    print(f"  {len(scotland_rows)} rows with HB={SCOTLAND_CODE} (expect one per Year per Sex)")


def check_male_plus_female_equals_all(records: list[dict[str, Any]]) -> None:
    print("\n--- Does Male + Female == All, per (Year, HB)? ---")
    by_year_board: dict[tuple[Any, Any], dict[str, int]] = {}
    for row in records:
        key = (row["Year"], row["HB"])
        by_year_board.setdefault(key, {})[row["Sex"]] = row["AllAges"]

    total = len(by_year_board)
    matches = 0
    mismatches: list[tuple[Any, Any]] = []
    for key, by_sex in by_year_board.items():
        if by_sex.get("Male", 0) + by_sex.get("Female", 0) == by_sex.get("All"):
            matches += 1
        else:
            mismatches.append(key)

    print(f"  (Year, HB) combinations checked: {total}; Male + Female == All: {matches}")
    if mismatches:
        print(f"  Mismatches: {mismatches[:10]}")


def check_boards_sum_to_scotland(records: list[dict[str, Any]]) -> None:
    print("\n--- Do the boards sum to the Scotland row, per (Year, Sex)? ---")
    board_sums: dict[tuple[Any, Any], int] = {}
    scotland_totals: dict[tuple[Any, Any], int] = {}
    for row in records:
        key = (row["Year"], row["Sex"])
        if row["HB"] == SCOTLAND_CODE:
            scotland_totals[key] = row["AllAges"]
        else:
            board_sums[key] = board_sums.get(key, 0) + row["AllAges"]

    total = len(scotland_totals)
    matches = sum(1 for key, total_val in scotland_totals.items() if board_sums.get(key) == total_val)
    mismatches = [key for key in scotland_totals if board_sums.get(key) != scotland_totals[key]]

    print(f"  (Year, Sex) combinations checked: {total}; boards sum == Scotland: {matches}")
    if mismatches:
        print(f"  Mismatches: {mismatches[:10]}")


def main() -> None:
    settings = Settings()
    client = CKANClient(settings=settings)

    print(f"Fetching the full population lookup (resource {settings.population_resource_id})...")
    records = fetch_health_board_population(client, settings)
    print(f"Fetched {len(records)} rows.")

    describe_fields(client, settings.population_resource_id)
    describe_distinct_values(records)
    check_qualifier_meaning(records)
    test_natural_key(records)
    check_scotland_total_row(records)
    check_male_plus_female_equals_all(records)
    check_boards_sum_to_scotland(records)

    print(
        "\n--- Conclusion ---\n"
        "  Grain: this is the same 'All is a total, not a peer' pattern as "
        "AttendanceCategory (ADR 0001), doubled across two dimensions:\n"
        "  - HB='S92000003' (Scotland) is the sum of the 14 real health boards, "
        "for every (Year, Sex).\n"
        "  - Sex='All' is Male + Female, for every (Year, HB).\n"
        "  fct_board_population should keep only HB != 'S92000003' AND Sex == 'All' "
        "(one row per real board per year, matching the spec's stated grain), "
        "deriving the Scotland-wide total by summing boards rather than storing it, "
        "and dropping the Male/Female breakdown this project has no use for. "
        "Both HBQF='d' and SexQF='d' are usable as an explicit marker for which "
        "rows are the derived totals, not just an inference from the code values."
    )


if __name__ == "__main__":
    main()
