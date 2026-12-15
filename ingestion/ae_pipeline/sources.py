"""One SourceConfig per ingested source, so load.py and cli.py are
written once and parametrised, rather than once per source.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from ae_pipeline.models import AESiteRecord, AEWeeklyRecord, HealthBoardRecord, PopulationRecord


@dataclass(frozen=True)
class SourceConfig:
    name: str
    model: type[BaseModel]
    raw_table: str
    column_map: dict[str, str]  # pydantic field name -> db column name, for 1:1 mapped fields
    natural_key_db_columns: tuple[str, ...]
    extraction_kind: Literal["csv", "json"]
    resource_id_attr: str
    extra_columns: Callable[[BaseModel], dict[str, Any]] | None = None
    extra_column_names: tuple[str, ...] = ()


def _population_age_breakdown(record: BaseModel) -> dict[str, Any]:
    age_fields = [f"Age{i}" for i in range(90)] + ["Age90plus"]
    return {"age_breakdown": {field: getattr(record, field) for field in age_fields}}


AE_WEEKLY = SourceConfig(
    name="ae_weekly",
    model=AEWeeklyRecord,
    raw_table="raw.ae_weekly",
    column_map={
        "WeekEndingDate": "week_ending",
        "Country": "country",
        "HBT": "health_board",
        "TreatmentLocation": "treatment_location",
        "DepartmentType": "department_type",
        "AttendanceCategory": "attendance_category",
        "NumberOfAttendancesEpisode": "number_of_attendances",
        "NumberWithin4HoursEpisode": "number_within_4_hours",
        "NumberOver4HoursEpisode": "number_over_4_hours",
        "PercentageWithin4HoursEpisode": "percentage_within_4_hours",
        "NumberOver8HoursEpisode": "number_over_8_hours",
        "PercentageOver8HoursEpisode": "percentage_over_8_hours",
        "NumberOver12HoursEpisode": "number_over_12_hours",
        "PercentageOver12HoursEpisode": "percentage_over_12_hours",
    },
    natural_key_db_columns=("week_ending", "treatment_location", "attendance_category"),
    extraction_kind="csv",
    resource_id_attr="ae_weekly_resource_id",
)

AE_SITES = SourceConfig(
    name="ae_sites",
    model=AESiteRecord,
    raw_table="raw.ae_sites",
    column_map={
        "HB": "hb",
        "TreatmentLocationName": "treatment_location_name",
        "TreatmentLocationCode": "treatment_location_code",
        "TreatmentLocationPostcode": "treatment_location_postcode",
        "CurrentDepartmentType": "current_department_type",
        "FileType": "file_type",
        "Comments": "comments",
        "Status": "status",
    },
    natural_key_db_columns=("treatment_location_code",),
    extraction_kind="json",
    resource_id_attr="ae_sites_resource_id",
)

HEALTH_BOARD = SourceConfig(
    name="health_board",
    model=HealthBoardRecord,
    raw_table="raw.health_board",
    column_map={
        "HB": "hb",
        "HBName": "hb_name",
        "HBDateEnacted": "hb_date_enacted",
        "HBDateArchived": "hb_date_archived",
        "Country": "country",
    },
    natural_key_db_columns=("hb",),
    extraction_kind="json",
    resource_id_attr="health_board_resource_id",
)

# PopulationRecord's 91 age columns (ADR 0007) go into one age_breakdown
# JSONB column rather than 91 near-identical relational columns: nothing
# downstream uses per-age granularity (the fact only needs AllAges), and
# a JSONB column preserves every value exactly - "raw means as received"
# is about not losing data, not about one column per source field.
POPULATION = SourceConfig(
    name="population",
    model=PopulationRecord,
    raw_table="raw.population",
    column_map={
        "Year": "year",
        "HB": "hb",
        "HBQF": "hbqf",
        "Sex": "sex",
        "SexQF": "sexqf",
        "AllAges": "all_ages",
    },
    natural_key_db_columns=("year", "hb", "sex"),
    extraction_kind="json",
    resource_id_attr="population_resource_id",
    extra_columns=_population_age_breakdown,
    extra_column_names=("age_breakdown",),
)

ALL_SOURCES: dict[str, SourceConfig] = {
    AE_WEEKLY.name: AE_WEEKLY,
    AE_SITES.name: AE_SITES,
    HEALTH_BOARD.name: HEALTH_BOARD,
    POPULATION.name: POPULATION,
}
