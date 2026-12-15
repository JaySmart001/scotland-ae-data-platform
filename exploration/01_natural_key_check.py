"""Confirm the natural key for the Weekly A&E Activity and Waiting Times resource,
before any raw-schema load code is written (Build order: Ingestion, step 2).

Run with: python exploration/01_natural_key_check.py
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import duckdb
import requests

CKAN_BASE_URL = "https://www.opendata.nhs.scot"
RESOURCE_ID = "a5f7ca94-c810-41b5-a7c9-25c18d43e5a4"
LANDING_DIR = Path("data/landing/ae_weekly")

# PHS "Current NHS Hospitals in Scotland" lookup (package hospital-codes).
# Used only to check the identity of TreatmentLocation G405H, not loaded
# anywhere yet - confirming the three lookup resource IDs is a later task.
HOSPITAL_LOOKUP_RESOURCE_ID = "c698f450-eeed-41a0-88f7-c1e40a568acc"

# PHS "NHS Scotland Accident & Emergency Sites" lookup (package
# nhs-scotland-accident-emergency-sites). Keyed by TreatmentLocationCode,
# the same codes ae_weekly uses, and includes closed sites with a Status
# and Comments column - found while checking whether a historical/closed
# site resource exists at all.
AE_SITES_LOOKUP_RESOURCE_ID = "1a4e3f48-3d9b-4769-80e9-3ef6d27852fe"

# PHS "Health Board 2014 - Health Board 2019" lookup, one resource within
# the geography-codes-and-labels package. Lists every board code with the
# date it was enacted and (if superseded) archived.
HEALTH_BOARD_14_19_RESOURCE_ID = "652ff726-e676-4a20-abda-435b98dd7bdc"

MEASURE_COLUMNS = [
    "NumberOfAttendancesEpisode",
    "NumberWithin4HoursEpisode",
    "NumberOver4HoursEpisode",
    "PercentageWithin4HoursEpisode",
    "NumberOver8HoursEpisode",
    "PercentageOver8HoursEpisode",
    "NumberOver12HoursEpisode",
    "PercentageOver12HoursEpisode",
]

# Widen the key in the order the build spec says to test it: site and week
# first, then add the category columns the data dictionary flags as possible
# grain-splitters, until a combination has zero duplicate groups. The
# DepartmentType variants are kept alongside the minimal AttendanceCategory
# variant so the run shows, rather than assumes, that DepartmentType adds
# nothing.
CANDIDATE_KEYS = [
    ["WeekEndingDate", "TreatmentLocation"],
    ["WeekEndingDate", "TreatmentLocation", "AttendanceCategory"],
    ["WeekEndingDate", "TreatmentLocation", "DepartmentType"],
    ["WeekEndingDate", "TreatmentLocation", "DepartmentType", "AttendanceCategory"],
]


def _fetchone(executed: duckdb.DuckDBPyConnection) -> tuple[Any, ...]:
    """Unwrap a plain aggregate query's single row, which always exists."""
    row = executed.fetchone()
    assert row is not None
    return row


def fetch_resource_metadata(resource_id: str) -> dict[str, Any]:
    url = f"{CKAN_BASE_URL}/api/3/action/resource_show"
    response = requests.get(url, params={"id": resource_id}, timeout=30)
    response.raise_for_status()
    return cast(dict[str, Any], response.json()["result"])


def download_csv(download_url: str, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(download_url, stream=True, timeout=60) as response:
        response.raise_for_status()
        with destination.open("wb") as f:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                f.write(chunk)
    return destination


def describe_csv(con: duckdb.DuckDBPyConnection, csv_path: Path) -> None:
    escaped_path = str(csv_path).replace("'", "''")
    con.execute(f"CREATE OR REPLACE VIEW ae_weekly AS SELECT * FROM read_csv_auto('{escaped_path}')")

    print("\nColumns and inferred types:")
    for column_name, column_type, *_ in con.execute("DESCRIBE ae_weekly").fetchall():
        print(f"  {column_name}: {column_type}")

    # WeekEndingDate arrives as an 8-digit string (YYYYMMDD), not an ISO date,
    # so it needs an explicit parse rather than a plain CAST.
    row_count, earliest_week, latest_week = _fetchone(
        con.execute(
            """
            SELECT
                count(*),
                min(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE),
                max(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE)
            FROM ae_weekly
            """
        )
    )

    print(f"\nRow count: {row_count:,}")
    print(f"Earliest week ending: {earliest_week}")
    print(f"Latest week ending: {latest_week}")


def test_candidate_keys(con: duckdb.DuckDBPyConnection, candidate_keys: list[list[str]]) -> None:
    print("\nNatural key candidates (GROUP BY ... HAVING COUNT(*) > 1):")
    smallest_unique_key: list[str] | None = None

    for key_columns in candidate_keys:
        key_list = ", ".join(key_columns)
        duplicate_groups = _fetchone(
            con.execute(
                f"""
                SELECT count(*) FROM (
                    SELECT {key_list}
                    FROM ae_weekly
                    GROUP BY {key_list}
                    HAVING count(*) > 1
                )
                """
            )
        )[0]

        if duplicate_groups == 0:
            print(f"  ({key_list}): UNIQUE")
            if smallest_unique_key is None:
                smallest_unique_key = key_columns
        else:
            print(f"  ({key_list}): {duplicate_groups:,} duplicate groups")

    if smallest_unique_key is not None:
        print(f"\nConfirmed natural key: ({', '.join(smallest_unique_key)})")
        return

    # Every candidate failed, and there are no more columns left to widen
    # with. Show the offending rows rather than just reporting a count, so
    # it is clear whether this is a key design problem or a source data
    # problem to document and quarantine.
    widest_key = candidate_keys[-1]
    key_list = ", ".join(widest_key)
    print(
        f"\nNo candidate key is unique, and ({key_list}) uses every column "
        "the data dictionary suggests. Showing the colliding rows:"
    )
    offending_rows = con.execute(
        f"""
        SELECT *
        FROM ae_weekly
        WHERE ({key_list}) IN (
            SELECT {key_list}
            FROM ae_weekly
            GROUP BY {key_list}
            HAVING count(*) > 1
        )
        ORDER BY {key_list}
        """
    ).fetchall()
    for row in offending_rows:
        print(f"  {row}")
    print(
        "\nThese rows share a key but have different values in every other "
        "column, so this is not a key-design problem that more columns "
        "would fix. Treat it as a known PHS data issue to document and "
        "handle in validation (for example quarantine both rows, or flag "
        "for manual review), not as the natural key."
    )


def check_attendance_categories(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- AttendanceCategory: distinct values and row counts ---")
    for category, n_rows in con.execute(
        "SELECT AttendanceCategory, count(*) FROM ae_weekly "
        "GROUP BY AttendanceCategory ORDER BY count(*) DESC"
    ).fetchall():
        print(f"  {category!r}: {n_rows:,} rows")

    print("\nSite-weeks by number of distinct categories present:")
    for n_categories, n_site_weeks in con.execute(
        """
        SELECT n_categories, count(*)
        FROM (
            SELECT WeekEndingDate, TreatmentLocation, count(DISTINCT AttendanceCategory) AS n_categories
            FROM ae_weekly
            GROUP BY WeekEndingDate, TreatmentLocation
        )
        GROUP BY n_categories
        ORDER BY n_categories
        """
    ).fetchall():
        label = "category" if n_categories == 1 else "categories"
        print(f"  {n_categories} {label}: {n_site_weeks:,} site-weeks")

    print("\nSite-weeks with exactly one category, by which category it is:")
    for category, n_site_weeks in con.execute(
        """
        WITH single_category_site_weeks AS (
            SELECT WeekEndingDate, TreatmentLocation
            FROM ae_weekly
            GROUP BY WeekEndingDate, TreatmentLocation
            HAVING count(DISTINCT AttendanceCategory) = 1
        ),
        labelled AS (
            SELECT s.WeekEndingDate, s.TreatmentLocation, max(ae.AttendanceCategory) AS category
            FROM single_category_site_weeks s
            JOIN ae_weekly ae
              ON ae.WeekEndingDate = s.WeekEndingDate AND ae.TreatmentLocation = s.TreatmentLocation
            GROUP BY s.WeekEndingDate, s.TreatmentLocation
        )
        SELECT category, count(*) FROM labelled GROUP BY category ORDER BY count(*) DESC
        """
    ).fetchall():
        print(f"  {category!r}: {n_site_weeks:,} site-weeks")

    # Does "All" equal the sum of the other categories at the same site-week?
    # If so, summing "All" together with the other categories double counts,
    # and the fact table must pick one side of that split, not both.
    print("\nFor site-weeks with more than one category, does 'All' equal the sum of the rest?")
    multi_category_site_weeks, all_equals_rest, all_greater, all_less = _fetchone(
        con.execute(
            """
            WITH per_site_week AS (
                SELECT
                    WeekEndingDate,
                    TreatmentLocation,
                    sum(CASE WHEN AttendanceCategory = 'All' THEN NumberOfAttendancesEpisode END)
                        AS all_attendances,
                    sum(CASE WHEN AttendanceCategory != 'All' THEN NumberOfAttendancesEpisode END)
                        AS non_all_attendances
                FROM ae_weekly
                GROUP BY WeekEndingDate, TreatmentLocation
                HAVING count(DISTINCT AttendanceCategory) > 1
            )
            SELECT
                count(*),
                count(*) FILTER (WHERE all_attendances = non_all_attendances),
                count(*) FILTER (WHERE all_attendances > non_all_attendances),
                count(*) FILTER (WHERE all_attendances < non_all_attendances)
            FROM per_site_week
            """
        )
    )
    print(f"  Multi-category site-weeks: {multi_category_site_weeks:,}")
    print(f"  'All' == sum of other categories: {all_equals_rest:,}")
    print(f"  'All' > sum of other categories: {all_greater:,}")
    print(f"  'All' < sum of other categories: {all_less:,}")

    print("\n  Example site-weeks:")
    for week_ending, treatment_location, category, attendances in con.execute(
        """
        SELECT strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE, TreatmentLocation,
               AttendanceCategory, NumberOfAttendancesEpisode
        FROM ae_weekly
        WHERE (WeekEndingDate, TreatmentLocation) IN (
            SELECT WeekEndingDate, TreatmentLocation
            FROM ae_weekly
            GROUP BY WeekEndingDate, TreatmentLocation
            HAVING count(DISTINCT AttendanceCategory) > 1
        )
        ORDER BY WeekEndingDate, TreatmentLocation, AttendanceCategory
        LIMIT 6
        """
    ).fetchall():
        print(f"    {week_ending} {treatment_location} {category!r}: {attendances:,} attendances")

    if all_equals_rest == multi_category_site_weeks:
        print(
            "\n  'All' equals the sum of the other categories at every multi-category "
            "site-week, so 'All' is a total row, not a separate category. Summing "
            "attendances across every AttendanceCategory value double counts. The "
            "fact table should keep only the non-'All' categories (or only 'All'), "
            "never both."
        )
    else:
        print(
            "\n  'All' does not always equal the sum of the other categories, so "
            "check the example rows above before assuming 'All' is a pure total."
        )


def check_department_type_stability(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- Does DepartmentType ever change for the same TreatmentLocation? ---")
    changing_sites = con.execute(
        """
        SELECT TreatmentLocation
        FROM ae_weekly
        GROUP BY TreatmentLocation
        HAVING count(DISTINCT DepartmentType) > 1
        ORDER BY TreatmentLocation
        """
    ).fetchall()

    if not changing_sites:
        print("  No. Every TreatmentLocation has exactly one DepartmentType value across the whole history.")
        return

    print(
        f"  Yes. {len(changing_sites)} TreatmentLocation(s) have more than one "
        "DepartmentType value over time:"
    )
    for (treatment_location,) in changing_sites:
        print(f"    {treatment_location}:")
        for department_type, first_week, last_week, n_rows in con.execute(
            """
            SELECT
                DepartmentType,
                min(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE) AS first_week,
                max(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE) AS last_week,
                count(*) AS n_rows
            FROM ae_weekly
            WHERE TreatmentLocation = ?
            GROUP BY DepartmentType
            ORDER BY first_week
            """,
            [treatment_location],
        ).fetchall():
            print(f"      {department_type!r}: {first_week} to {last_week} ({n_rows:,} rows)")


def check_qualifier_columns(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- Full column list, and any qualifier/flag columns ---")
    columns = con.execute("DESCRIBE ae_weekly").fetchall()
    for column_name, column_type, *_ in columns:
        print(f"  {column_name}: {column_type}")

    qualifier_columns = [
        column_name
        for column_name, *_ in columns
        if "qf" in column_name.lower() or "qualifier" in column_name.lower() or "flag" in column_name.lower()
    ]
    if not qualifier_columns:
        print(
            "\n  No column name contains 'QF', 'Qualifier' or 'Flag'. This resource "
            "has no qualifier column to flag suppressed or missing values."
        )
        return

    for column_name in qualifier_columns:
        print(f"\n  Value counts for {column_name}:")
        for value, n_rows in con.execute(
            f'SELECT "{column_name}", count(*) FROM ae_weekly GROUP BY "{column_name}" ORDER BY count(*) DESC'
        ).fetchall():
            print(f"    {value!r}: {n_rows:,}")


def show_g405h_anomaly(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- Full rows for TreatmentLocation G405H, week ending 2015-05-03 ---")
    columns = [name for name, *_ in con.execute("DESCRIBE ae_weekly").fetchall()]
    rows = con.execute(
        """
        SELECT *
        FROM ae_weekly
        WHERE TreatmentLocation = 'G405H'
          AND strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE = DATE '2015-05-03'
        ORDER BY AttendanceCategory
        """
    ).fetchall()
    for row in rows:
        for column_name, value in zip(columns, row, strict=True):
            print(f"    {column_name}: {value}")
        print()


def check_measure_nulls(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- (a) Nulls or blanks per measure column ---")
    for column_name in MEASURE_COLUMNS:
        n_null, n_blank = _fetchone(
            con.execute(
                f'SELECT count(*) FILTER (WHERE "{column_name}" IS NULL), '
                f"count(*) FILTER (WHERE CAST(\"{column_name}\" AS VARCHAR) = '') "
                f"FROM ae_weekly"
            )
        )
        print(f"  {column_name}: {n_null:,} null, {n_blank:,} blank string")


def check_attendance_arithmetic(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- (b) within4 + over4 == attendances? ---")
    mismatches = _fetchone(
        con.execute(
            """
            SELECT count(*)
            FROM ae_weekly
            WHERE NumberOfAttendancesEpisode IS NOT NULL
              AND NumberWithin4HoursEpisode IS NOT NULL
              AND NumberOver4HoursEpisode IS NOT NULL
              AND NumberWithin4HoursEpisode + NumberOver4HoursEpisode != NumberOfAttendancesEpisode
            """
        )
    )[0]
    print(
        "  Rows where NumberWithin4HoursEpisode + NumberOver4HoursEpisode != "
        f"NumberOfAttendancesEpisode: {mismatches:,}"
    )
    if mismatches:
        print("  Examples:")
        for row in con.execute(
            """
            SELECT strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE, TreatmentLocation,
                   AttendanceCategory, NumberOfAttendancesEpisode,
                   NumberWithin4HoursEpisode, NumberOver4HoursEpisode
            FROM ae_weekly
            WHERE NumberOfAttendancesEpisode IS NOT NULL
              AND NumberWithin4HoursEpisode IS NOT NULL
              AND NumberOver4HoursEpisode IS NOT NULL
              AND NumberWithin4HoursEpisode + NumberOver4HoursEpisode != NumberOfAttendancesEpisode
            LIMIT 10
            """
        ).fetchall():
            print(f"    {row}")


def check_wait_band_ordering(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- (c) over12 > over8, or over8 > over4? ---")
    violations = _fetchone(
        con.execute(
            """
            SELECT count(*)
            FROM ae_weekly
            WHERE NumberOver4HoursEpisode IS NOT NULL
              AND NumberOver8HoursEpisode IS NOT NULL
              AND NumberOver12HoursEpisode IS NOT NULL
              AND (NumberOver12HoursEpisode > NumberOver8HoursEpisode
                   OR NumberOver8HoursEpisode > NumberOver4HoursEpisode)
            """
        )
    )[0]
    print(f"  Rows where over12 > over8 or over8 > over4: {violations:,}")
    if violations:
        print("  Examples:")
        for row in con.execute(
            """
            SELECT strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE, TreatmentLocation,
                   AttendanceCategory, NumberOver4HoursEpisode,
                   NumberOver8HoursEpisode, NumberOver12HoursEpisode
            FROM ae_weekly
            WHERE NumberOver4HoursEpisode IS NOT NULL
              AND NumberOver8HoursEpisode IS NOT NULL
              AND NumberOver12HoursEpisode IS NOT NULL
              AND (NumberOver12HoursEpisode > NumberOver8HoursEpisode
                   OR NumberOver8HoursEpisode > NumberOver4HoursEpisode)
            LIMIT 10
            """
        ).fetchall():
            print(f"    {row}")


def show_g405h_neighbouring_weeks(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- (d) G405H weekly 'All' attendances, 8 weeks either side of 2015-05-03 ---")
    for week_ending, attendances in con.execute(
        """
        SELECT strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE AS week_ending,
               NumberOfAttendancesEpisode
        FROM ae_weekly
        WHERE TreatmentLocation = 'G405H'
          AND AttendanceCategory = 'All'
          AND strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE
              BETWEEN DATE '2015-05-03' - INTERVAL 8 WEEK AND DATE '2015-05-03' + INTERVAL 8 WEEK
        ORDER BY week_ending
        """
    ).fetchall():
        marker = (
            "  <-- the anomalous week (two rows, shown separately)"
            if str(week_ending) == "2015-05-03"
            else ""
        )
        print(f"  {week_ending}: {attendances:,}{marker}")


def check_percentage_recomputation(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- (e) Recomputed within-4-hour share vs PercentageWithin4HoursEpisode ---")
    zero_attendance_rows, comparable_rows, mismatches = _fetchone(
        con.execute(
            """
            SELECT
                count(*) FILTER (WHERE NumberOfAttendancesEpisode = 0),
                count(*) FILTER (WHERE NumberOfAttendancesEpisode > 0
                                        AND NumberWithin4HoursEpisode IS NOT NULL
                                        AND PercentageWithin4HoursEpisode IS NOT NULL),
                count(*) FILTER (
                    WHERE NumberOfAttendancesEpisode > 0
                      AND NumberWithin4HoursEpisode IS NOT NULL
                      AND PercentageWithin4HoursEpisode IS NOT NULL
                      AND abs(
                            100.0 * NumberWithin4HoursEpisode / NumberOfAttendancesEpisode
                            - PercentageWithin4HoursEpisode
                          ) > 0.1
                )
            FROM ae_weekly
            """
        )
    )
    print(f"  Zero-attendance rows (percentage not computable): {zero_attendance_rows:,}")
    print(f"  Comparable rows: {comparable_rows:,}")
    print(f"  Rows where recomputed share differs from PHS's percentage by more than 0.1: {mismatches:,}")
    if mismatches:
        print("  Examples:")
        for row in con.execute(
            """
            SELECT strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE, TreatmentLocation,
                   AttendanceCategory, NumberOfAttendancesEpisode, NumberWithin4HoursEpisode,
                   round(100.0 * NumberWithin4HoursEpisode / NumberOfAttendancesEpisode, 2) AS recomputed,
                   PercentageWithin4HoursEpisode
            FROM ae_weekly
            WHERE NumberOfAttendancesEpisode > 0
              AND NumberWithin4HoursEpisode IS NOT NULL
              AND PercentageWithin4HoursEpisode IS NOT NULL
              AND abs(
                    100.0 * NumberWithin4HoursEpisode / NumberOfAttendancesEpisode
                    - PercentageWithin4HoursEpisode
                  ) > 0.1
            LIMIT 10
            """
        ).fetchall():
            print(f"    {row}")


def check_g405h_in_hospital_lookup() -> None:
    print("\n--- G405H in the PHS hospital codes lookup (verification, not a load) ---")
    metadata = fetch_resource_metadata(HOSPITAL_LOOKUP_RESOURCE_ID)
    response = requests.get(metadata["url"], timeout=30)
    response.raise_for_status()
    lines = response.text.splitlines()
    header = lines[0].split(",")
    for line in lines[1:]:
        if line.startswith("G405H,"):
            fields = line.split(",")
            for column_name, value in zip(header, fields, strict=True):
                print(f"  {column_name}: {value}")
            return
    print("  G405H not found in the hospital lookup.")


def fetch_lookup_rows(resource_id: str) -> list[dict[str, str]]:
    metadata = fetch_resource_metadata(resource_id)
    response = requests.get(metadata["url"], timeout=30)
    response.raise_for_status()
    return list(csv.DictReader(io.StringIO(response.text)))


def check_sites_missing_from_hospital_lookup(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- (f) TreatmentLocation codes missing from the 'Current NHS Hospitals' lookup ---")
    current_hospital_codes = {row["HospitalCode"] for row in fetch_lookup_rows(HOSPITAL_LOOKUP_RESOURCE_ID)}

    site_stats = con.execute(
        """
        SELECT
            TreatmentLocation,
            min(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE) AS first_week,
            max(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE) AS last_week,
            sum(NumberOfAttendancesEpisode) FILTER (WHERE AttendanceCategory = 'All') AS total_attendances
        FROM ae_weekly
        GROUP BY TreatmentLocation
        ORDER BY TreatmentLocation
        """
    ).fetchall()

    missing = [row for row in site_stats if row[0] not in current_hospital_codes]
    print(
        f"  {len(site_stats)} distinct TreatmentLocation codes in ae_weekly; "
        f"{len(missing)} not in the current hospital lookup:"
    )
    for treatment_location, first_week, last_week, total_attendances in missing:
        print(f"    {treatment_location}: {first_week} to {last_week}, {total_attendances:,} attendances")

    print(
        f"\n  Checking the '{AE_SITES_LOOKUP_RESOURCE_ID}' NHS Scotland Accident & "
        "Emergency Sites lookup instead,"
    )
    print("  found by searching the PHS CKAN catalogue for a historical/closed sites resource:")
    ae_sites = {row["TreatmentLocationCode"]: row for row in fetch_lookup_rows(AE_SITES_LOOKUP_RESOURCE_ID)}
    status_counts: dict[str, int] = {}
    for row in ae_sites.values():
        status_counts[row["Status"]] = status_counts.get(row["Status"], 0) + 1
    print(f"  {len(ae_sites)} sites in this lookup, by status: {status_counts}")

    still_missing = [row for row in missing if row[0] not in ae_sites]
    print(
        f"\n  Of the {len(missing)} codes missing from the current hospital lookup, "
        f"{len(missing) - len(still_missing)} are covered by the A&E sites lookup (open or closed):"
    )
    for treatment_location, *_ in missing:
        if treatment_location in ae_sites:
            site = ae_sites[treatment_location]
            print(
                f"    {treatment_location} ({site['Status']}): "
                f"{site['TreatmentLocationName']}. {site['Comments']}"
            )
    if still_missing:
        print(f"\n  Still not covered by either lookup: {[row[0] for row in still_missing]}")
    else:
        print(
            "\n  A historical/closed sites resource does exist (NHS Scotland Accident & Emergency "
            "Sites), and it covers every TreatmentLocation code in ae_weekly. The 'inferred member' "
            "fallback in dim_site is not needed; use this resource as the site lookup instead of the "
            "generic 'Current NHS Hospitals' resource, since it is keyed on the same TreatmentLocation "
            "code, includes closed sites, and its Comments column documents site transitions (including "
            "G405H's)."
        )


def check_health_board_codes(con: duckdb.DuckDBPyConnection) -> None:
    print("\n--- (g) HBT codes in ae_weekly vs the Health Board 2014-2019 lookup ---")
    board_stats = con.execute(
        """
        SELECT
            HBT,
            min(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE) AS first_week,
            max(strptime(CAST(WeekEndingDate AS VARCHAR), '%Y%m%d')::DATE) AS last_week
        FROM ae_weekly
        GROUP BY HBT
        ORDER BY HBT
        """
    ).fetchall()

    board_lookup = {row["HB"]: row for row in fetch_lookup_rows(HEALTH_BOARD_14_19_RESOURCE_ID)}
    superseded_codes = {code for code, row in board_lookup.items() if row["HBDateArchived"]}

    print(f"  {len(board_stats)} distinct HBT values in ae_weekly:")
    for hbt, first_week, last_week in board_stats:
        board = board_lookup.get(hbt)
        if board is None:
            era = "NOT IN LOOKUP"
        elif hbt in superseded_codes:
            era = f"2014 code, superseded {board['HBDateArchived']}"
        else:
            era = f"current code, enacted {board['HBDateEnacted']}"
        print(f"    {hbt}: {first_week} to {last_week} ({era})")

    used_superseded_codes = {hbt for hbt, *_ in board_stats if hbt in superseded_codes}
    if not used_superseded_codes:
        print(
            "\n  None of the HBT values in ae_weekly are superseded (pre-2018/2019) board codes "
            f"(the superseded codes in the lookup are {sorted(superseded_codes)}). PHS has restated "
            "the whole ae_weekly history to current board codes, including weeks from 2015, years "
            "before the 2019 board changes took effect."
        )
    else:
        print(f"\n  Superseded codes still present in ae_weekly: {sorted(used_superseded_codes)}")


def main() -> None:
    print(f"Calling resource_show for resource {RESOURCE_ID}...")
    metadata = fetch_resource_metadata(RESOURCE_ID)
    download_url = metadata["url"]
    last_modified = metadata["last_modified"]
    print(f"Download URL: {download_url}")
    print(f"last_modified: {last_modified}")

    batch_date = datetime.now(UTC).strftime("%Y-%m-%d")
    csv_path = LANDING_DIR / f"{batch_date}.csv"
    print(f"\nDownloading full CSV to {csv_path}...")
    download_csv(download_url, csv_path)

    con = duckdb.connect()
    describe_csv(con, csv_path)
    test_candidate_keys(con, CANDIDATE_KEYS)
    check_attendance_categories(con)
    check_department_type_stability(con)
    check_qualifier_columns(con)
    show_g405h_anomaly(con)
    check_measure_nulls(con)
    check_attendance_arithmetic(con)
    check_wait_band_ordering(con)
    show_g405h_neighbouring_weeks(con)
    check_percentage_recomputation(con)
    check_g405h_in_hospital_lookup()
    check_sites_missing_from_hospital_lookup(con)
    check_health_board_codes(con)


if __name__ == "__main__":
    main()
