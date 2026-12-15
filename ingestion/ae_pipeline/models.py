"""Pydantic models for every source this pipeline ingests.

extra="forbid" plus every field required (no defaults) gives schema
drift detection for free: a column PHS adds shows up as an "extra
fields not permitted" error, a column PHS removes shows up as a
"field required" error, and a rename is both at once. See
validate.check_for_schema_drift, which checks this once per batch
against the column set rather than letting every row fail individually.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, create_model, field_validator


def _parse_yyyymmdd(value: Any) -> date:
    text = str(value)
    if len(text) != 8 or not text.isdigit():
        raise ValueError(f"expected an 8-digit yyyymmdd value, got {value!r}")
    return datetime.strptime(text, "%Y%m%d").date()


class AEWeeklyRecord(BaseModel):
    """Weekly A&E Activity and Waiting Times (resource a5f7ca94-...).

    Natural key confirmed in ADR 0002: (WeekEndingDate, TreatmentLocation,
    AttendanceCategory). DepartmentType is in the source but not the key.
    """

    model_config = ConfigDict(extra="forbid")
    NATURAL_KEY: ClassVar[tuple[str, ...]] = ("WeekEndingDate", "TreatmentLocation", "AttendanceCategory")

    WeekEndingDate: date
    Country: str
    HBT: str
    TreatmentLocation: str
    DepartmentType: str
    AttendanceCategory: str
    NumberOfAttendancesEpisode: int
    NumberWithin4HoursEpisode: int
    NumberOver4HoursEpisode: int
    PercentageWithin4HoursEpisode: float
    NumberOver8HoursEpisode: int
    PercentageOver8HoursEpisode: float
    NumberOver12HoursEpisode: int
    PercentageOver12HoursEpisode: float

    @field_validator("WeekEndingDate", mode="before")
    @classmethod
    def _parse_week_ending_date(cls, value: Any) -> date:
        return _parse_yyyymmdd(value)


class AESiteRecord(BaseModel):
    """NHS Scotland Accident & Emergency Sites lookup (resource 1a4e3f48-...).

    Natural key: TreatmentLocationCode alone (one row per site, confirmed
    unique against a live download). See ADR 0005.
    """

    model_config = ConfigDict(extra="forbid")
    NATURAL_KEY: ClassVar[tuple[str, ...]] = ("TreatmentLocationCode",)

    HB: str
    TreatmentLocationName: str
    TreatmentLocationCode: str
    TreatmentLocationPostcode: str
    CurrentDepartmentType: str
    FileType: str
    Comments: str
    Status: str


class HealthBoardRecord(BaseModel):
    """Health Board 2014-2019 code lookup (resource 652ff726-...).

    Natural key: HB alone (one row per board code, confirmed unique
    against a live download). See ADR 0005.
    """

    model_config = ConfigDict(extra="forbid")
    NATURAL_KEY: ClassVar[tuple[str, ...]] = ("HB",)

    HB: str
    HBName: str
    HBDateEnacted: date
    HBDateArchived: date | None
    Country: str

    @field_validator("HBDateEnacted", mode="before")
    @classmethod
    def _parse_enacted(cls, value: Any) -> date:
        return _parse_yyyymmdd(value)

    @field_validator("HBDateArchived", mode="before")
    @classmethod
    def _parse_archived(cls, value: Any) -> date | None:
        if value is None or value == "":
            return None
        return _parse_yyyymmdd(value)


# Health Board (2019) Population Estimates (resource 27a72cc8-...) has 91
# per-age columns (Age0..Age89, Age90plus) alongside the six identifying
# and summary columns. Written out by hand that would be 91 near-identical
# field declarations; create_model builds them from the real column list
# instead, so schema drift detection (ADR 0007's reasoning for the module
# docstring above) still covers every column, not just the six this
# project's fact table actually uses.
_POPULATION_AGE_FIELDS: dict[str, Any] = {f"Age{i}": (int, ...) for i in range(90)}
_POPULATION_AGE_FIELDS["Age90plus"] = (int, ...)

PopulationRecord = create_model(
    "PopulationRecord",
    __config__=ConfigDict(extra="forbid"),
    Year=(int, ...),
    HB=(str, ...),
    HBQF=(str, ...),
    Sex=(str, ...),
    SexQF=(str, ...),
    AllAges=(int, ...),
    **_POPULATION_AGE_FIELDS,
)
# Natural key confirmed in ADR 0007: (Year, HB, Sex). HB='S92000003'
# (Scotland) and Sex='All' are totals, not peers - excluded at the fact,
# not here; raw keeps every row as received.
PopulationRecord.NATURAL_KEY = ("Year", "HB", "Sex")
