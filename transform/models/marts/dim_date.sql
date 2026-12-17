-- Grain: one row per calendar day. The weekly fact joins on the
-- week-ending date only (every date here is a valid join target, but
-- fct_ed_weekly only ever uses the Saturdays PHS publishes against).
-- Generated from a date spine, not a static range, so it never needs
-- manually extending.
--
-- A flat cross join of digits rather than dbt_utils.date_spine: the
-- spine macro emits its own WITH, and T-SQL can't nest one CTE list
-- inside another (ADR 0013). Five digits cover 100,000 days, well past
-- the end date. day_number is cast to date the moment it becomes one,
-- because generate_surrogate_key hashes a value's string form and a
-- timestamp ("2015-02-22 00:00:00") never matches fct_ed_weekly's date
-- ("2015-02-22") - an earlier version had exactly that bug, caught by
-- the relationships test failing on every row.
with digits as (
    select digit
    from (values (0), (1), (2), (3), (4), (5), (6), (7), (8), (9)) as d (digit)
),

day_numbers as (
    select
        ones.digit
        + 10 * tens.digit
        + 100 * hundreds.digit
        + 1000 * thousands.digit
        + 10000 * ten_thousands.digit as day_number
    from digits as ones
    cross join digits as tens
    cross join digits as hundreds
    cross join digits as thousands
    cross join digits as ten_thousands
),

days as (
    select cast({{ dbt.dateadd('day', 'day_number', "cast('2015-01-01' as date)") }} as date) as full_date
    from day_numbers
    where {{ dbt.dateadd('day', 'day_number', "cast('2015-01-01' as date)") }} < {{ years_from_today(3) }}
)

select
    full_date,
    {{ dbt_utils.generate_surrogate_key(['full_date']) }} as date_key,
    {{ iso_year('full_date') }} as iso_year,
    {{ iso_week('full_date') }} as iso_week,
    cast({{ calendar_part('month', 'full_date') }} as int) as month_number,
    cast({{ calendar_part('quarter', 'full_date') }} as int) as quarter_number,
    -- Financial year (April to March), labelled by its starting
    -- calendar year: January 2025 is in financial year 2024.
    case
        when {{ calendar_part('month', 'full_date') }} >= 4
            then cast({{ calendar_part('year', 'full_date') }} as int)
        else cast({{ calendar_part('year', 'full_date') }} as int) - 1
    end as financial_year,
    {{ as_boolean(calendar_part('month', 'full_date') ~ ' in (12, 1, 2)') }} as is_winter
from days
