-- Grain: one row per (board, week ending), same as mart_board_weekly.
-- Attendances per 100,000 population uses the single latest available
-- population_year per board (fct_board_population only publishes a new
-- estimate yearly, nowhere near the weekly grain of the A&E data), not a
-- year-matched join - stored here as population_year so the dashboard
-- can show which year's estimate the rate is based on.
with ranked_population as (
    select
        board_key,
        population,
        population_year,
        row_number() over (
            partition by board_key order by population_year desc
        ) as recency_rank
    from {{ ref('fct_board_population') }}
),

latest_population as (
    select board_key, population, population_year
    from ranked_population
    where recency_rank = 1
)

select
    weekly.board_key,
    weekly.board_code,
    weekly.board_name,
    weekly.week_ending,
    weekly.attendances,
    latest_population.population,
    latest_population.population_year,
    round(weekly.attendances * 100000.0 / nullif(latest_population.population, 0), 1)
        as attendances_per_100k
from {{ ref('mart_board_weekly') }} weekly
left join latest_population on weekly.board_key = latest_population.board_key
