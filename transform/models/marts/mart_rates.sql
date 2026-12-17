-- Grain: one row per (board, week ending), same as mart_board_weekly.
-- Attendances per 100,000 population matches each week's own calendar
-- year against fct_board_population, falling back to the board's latest
-- available year only when that exact year has no estimate yet (today,
-- that's 2026: population data runs to 2025, ae_weekly data runs past
-- it). Applying the single latest year to every week regardless - the
-- first version of this model did that - would price a 2015 week's rate
-- using a 2025 population, which distorts exactly the long-term,
-- population-adjusted trend this mart exists to show. population_year
-- and used_fallback_population_year are both kept, so the dashboard can
-- always show which year's estimate a rate actually used.
with weekly as (
    select
        board_key,
        board_code,
        board_name,
        week_ending,
        attendances,
        cast({{ calendar_part('year', 'week_ending') }} as int) as week_year
    from {{ ref('mart_board_weekly') }}
),

ranked_population as (
    select
        board_key,
        population,
        population_year,
        row_number() over (
            partition by board_key order by population_year desc
        ) as recency_rank
    from {{ ref('fct_board_population') }}
),

latest_population_per_board as (
    select
        board_key,
        population,
        population_year
    from ranked_population
    where recency_rank = 1
),

exact_year_population as (
    select
        board_key,
        population,
        population_year
    from {{ ref('fct_board_population') }}
)

select
    weekly.board_key,
    weekly.board_code,
    weekly.board_name,
    weekly.week_ending,
    weekly.attendances,
    coalesce(exact_year_population.population, fallback.population) as population,
    coalesce(exact_year_population.population_year, fallback.population_year) as population_year,
    {{ as_boolean('exact_year_population.population_year is null') }} as used_fallback_population_year,
    round(
        weekly.attendances * 100000.0
        / nullif(coalesce(exact_year_population.population, fallback.population), 0),
        1
    ) as attendances_per_100k
from weekly
left join exact_year_population
    on
        weekly.board_key = exact_year_population.board_key
        and weekly.week_year = exact_year_population.population_year
left join latest_population_per_board as fallback
    on weekly.board_key = fallback.board_key
