from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from tools.sqlserver_copy import (
    Column,
    batches,
    create_table_sql,
    select_sql,
    sqlserver_type,
    to_sqlserver_value,
)


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        (Column("n", "integer", False), "int"),
        (Column("id", "bigint", False), "bigint"),
        (Column("flag", "boolean", True), "bit"),
        (Column("week_ending", "date", False), "date"),
        (Column("_ingested_at", "timestamp with time zone", False), "datetimeoffset(6)"),
        (Column("ts", "timestamp without time zone", True), "datetime2(6)"),
        (Column("pct", "numeric", False, integer_digits=3, scale=1), "decimal(4, 1)"),
        (Column("all_null", "numeric", True), "decimal(1, 0)"),
        (Column("name", "text", False, max_length=120), "nvarchar(4000)"),
        (Column("long", "text", True, max_length=4001), "nvarchar(max)"),
        (Column("age_breakdown", "jsonb", True), "nvarchar(max)"),
    ],
)
def test_postgres_types_map_to_sqlserver_types(column: Column, expected: str) -> None:
    assert sqlserver_type(column) == expected


def test_numeric_wider_than_decimal_38_fails_instead_of_rounding() -> None:
    with pytest.raises(ValueError, match="more than decimal"):
        sqlserver_type(Column("huge", "numeric", False, integer_digits=30, scale=10))


def test_unmapped_type_fails_loudly() -> None:
    with pytest.raises(ValueError, match="no SQL Server mapping"):
        sqlserver_type(Column("blob", "bytea", True))


def test_create_table_keeps_nullability() -> None:
    sql = create_table_sql(
        "raw",
        "health_board",
        [Column("hb", "text", False, max_length=9), Column("hb_date_archived", "date", True)],
    )
    assert sql == (
        "CREATE TABLE [raw].[health_board] (\n"
        "    [hb] nvarchar(4000) NOT NULL,\n"
        "    [hb_date_archived] date NULL\n"
        ")"
    )


def test_json_is_selected_as_postgres_text() -> None:
    sql = select_sql(
        "raw", "population", [Column("year", "integer", False), Column("age_breakdown", "jsonb", True)]
    )
    assert sql == 'SELECT "year", "age_breakdown"::text FROM "raw"."population"'


def test_timestamps_travel_as_iso_strings_with_offset_and_microseconds() -> None:
    value = datetime(2026, 12, 17, 6, 15, 40, 645401, tzinfo=UTC)
    assert to_sqlserver_value(value) == "2026-12-17 06:15:40.645401+00:00"
    assert to_sqlserver_value(date(2015, 2, 22)) == date(2015, 2, 22)
    assert to_sqlserver_value(Decimal("94.3")) == Decimal("94.3")


def test_batches_split_rows_and_keep_the_remainder() -> None:
    rows = [(i,) for i in range(7)]
    assert [len(b) for b in batches(rows, 3)] == [3, 3, 1]
    assert list(batches([], 3)) == []
