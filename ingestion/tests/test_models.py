from __future__ import annotations

from datetime import date

import pytest
from ae_pipeline.models import HealthBoardRecord, _parse_yyyymmdd
from pydantic import ValidationError


def test_parse_yyyymmdd_accepts_a_valid_date() -> None:
    assert _parse_yyyymmdd("20150222") == date(2015, 2, 22)


def test_parse_yyyymmdd_rejects_a_value_that_is_not_eight_digits() -> None:
    with pytest.raises(ValueError, match="expected an 8-digit yyyymmdd value"):
        _parse_yyyymmdd("2015-02-22")


def test_parse_yyyymmdd_rejects_an_invalid_calendar_date() -> None:
    # 8 digits, passes the length/isdigit guard, but day 32 doesn't exist -
    # this exercises strptime's own error, not the explicit guard above.
    with pytest.raises(ValueError):
        _parse_yyyymmdd("20151332")


def test_health_board_record_parses_a_real_archived_date() -> None:
    # S08000018 was the pre-2018 code for NHS Fife, archived when it was
    # replaced by S08000029.
    row = {
        "HB": "S08000018",
        "HBName": "NHS Fife",
        "HBDateEnacted": 20140401,
        "HBDateArchived": 20180201,
        "Country": "S92000003",
    }

    record = HealthBoardRecord.model_validate(row)

    assert record.HBDateArchived == date(2018, 2, 1)


def test_health_board_record_rejects_a_bad_enacted_date() -> None:
    row = {
        "HB": "S08000015",
        "HBName": "NHS Ayrshire and Arran",
        "HBDateEnacted": "not-a-date",
        "HBDateArchived": None,
        "Country": "S92000003",
    }

    with pytest.raises(ValidationError):
        HealthBoardRecord.model_validate(row)
