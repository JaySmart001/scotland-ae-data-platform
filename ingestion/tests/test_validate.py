from __future__ import annotations

from ae_pipeline.models import AEWeeklyRecord, HealthBoardRecord, PopulationRecord
from ae_pipeline.validate import SchemaDriftError, check_for_schema_drift, validate_batch

from .conftest import load_csv_fixture


def test_validate_batch_loads_valid_rows() -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")

    result = validate_batch(rows, AEWeeklyRecord)

    assert result.extracted_count == len(rows)
    assert result.loaded_count + result.rejected_count == result.extracted_count


def test_validate_batch_quarantines_the_g405h_duplicate_pair() -> None:
    # The real anomaly from ADR 0003: week ending 2015-05-03, two rows for
    # both the All and Unplanned categories at TreatmentLocation G405H.
    rows = load_csv_fixture("ae_weekly_sample.csv")

    result = validate_batch(rows, AEWeeklyRecord)

    duplicate_rejections = [r for r in result.rejected if r.reason == "duplicate_natural_key"]
    assert len(duplicate_rejections) == 4  # both copies of both categories
    for rejection in duplicate_rejections:
        assert rejection.raw_row["TreatmentLocation"] == "G405H"


def test_validate_batch_quarantines_a_bad_date() -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")

    result = validate_batch(rows, AEWeeklyRecord)

    bad_date_rejections = [r for r in result.rejected if r.raw_row["WeekEndingDate"] == "20151332"]
    assert len(bad_date_rejections) == 1
    assert bad_date_rejections[0].reason == "validation_error"


def test_validate_batch_does_not_lose_or_duplicate_rows() -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")

    result = validate_batch(rows, AEWeeklyRecord)

    # 9 rows total: 4 valid + 4 G405H duplicates + 1 bad date.
    assert result.extracted_count == 9
    assert result.loaded_count == 4
    assert result.rejected_count == 5


def test_check_for_schema_drift_raises_on_a_missing_column() -> None:
    rows = load_csv_fixture("ae_weekly_missing_column.csv")

    try:
        check_for_schema_drift(rows, AEWeeklyRecord)
        raise AssertionError("expected SchemaDriftError")
    except SchemaDriftError as exc:
        assert "DepartmentType" in str(exc)


def test_check_for_schema_drift_raises_on_an_extra_column() -> None:
    rows = load_csv_fixture("ae_weekly_extra_column.csv")

    try:
        check_for_schema_drift(rows, AEWeeklyRecord)
        raise AssertionError("expected SchemaDriftError")
    except SchemaDriftError as exc:
        assert "NewMysteryColumn" in str(exc)


def test_validate_batch_raises_schema_drift_before_validating_anything() -> None:
    rows = load_csv_fixture("ae_weekly_missing_column.csv")

    try:
        validate_batch(rows, AEWeeklyRecord)
        raise AssertionError("expected SchemaDriftError, not a per-row quarantine")
    except SchemaDriftError:
        pass


def test_check_for_schema_drift_passes_on_matching_columns() -> None:
    rows = load_csv_fixture("ae_weekly_sample.csv")

    check_for_schema_drift(rows, AEWeeklyRecord)  # should not raise


def test_check_for_schema_drift_empty_batch_is_a_no_op() -> None:
    check_for_schema_drift([], AEWeeklyRecord)  # should not raise


def test_health_board_record_handles_a_null_archived_date() -> None:
    row = {
        "HB": "S08000015",
        "HBName": "NHS Ayrshire and Arran",
        "HBDateEnacted": 20140401,
        "HBDateArchived": None,
        "Country": "S92000003",
    }

    record = HealthBoardRecord.model_validate(row)

    assert record.HBDateArchived is None


def test_population_record_validates_with_every_age_column() -> None:
    row = {"Year": 2024, "HB": "S92000003", "HBQF": "d", "Sex": "All", "SexQF": "d", "AllAges": 100}
    row.update({f"Age{i}": 1 for i in range(90)})
    row["Age90plus"] = 1

    record = PopulationRecord.model_validate(row)

    assert record.AllAges == 100
    assert record.NATURAL_KEY == ("Year", "HB", "Sex")
