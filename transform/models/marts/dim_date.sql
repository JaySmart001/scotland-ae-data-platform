-- Grain: one row per calendar day. The weekly fact joins on the
-- week-ending date only (every date here is a valid join target, but
-- fct_ed_weekly only ever uses the Saturdays PHS publishes against).
-- Generated from a date spine, not a static range, so it never needs
-- manually extending.
with spine as (
    {{ dbt_utils.date_spine(
        datepart="day",
        start_date="cast('2015-01-01' as date)",
        end_date="cast(current_date as date) + interval '3 years'"
    ) }}
),

-- date_spine's date_day is a timestamp. Casting to date here, before
-- the surrogate key is generated from it, matters: fct_ed_weekly's
-- date_key is generated from week_ending, a genuine date column, and
-- generate_surrogate_key hashes the value's string form - a timestamp
-- and a date with the same calendar day serialise differently
-- ("2015-02-22 00:00:00" vs "2015-02-22"), so hashing the uncast
-- timestamp here would mean neither fct_ed_weekly row ever matches a
-- dim_date row (confirmed: this was the actual bug, caught by the
-- relationships test failing on every single row).
days as (
    select cast(date_day as date) as full_date
    from spine
)

select
    full_date,
    {{ dbt_utils.generate_surrogate_key(['full_date']) }} as date_key,
    cast(extract(isoyear from full_date) as int) as iso_year,
    cast(extract(week from full_date) as int) as iso_week,
    cast(extract(month from full_date) as int) as month_number,
    cast(extract(quarter from full_date) as int) as quarter_number,
    -- Financial year (April to March), labelled by its starting
    -- calendar year: January 2025 is in financial year 2024.
    case
        when extract(month from full_date) >= 4 then cast(extract(year from full_date) as int)
        else cast(extract(year from full_date) as int) - 1
    end as financial_year,
    extract(month from full_date) in (12, 1, 2) as is_winter
from days
