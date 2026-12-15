-- Grain: one row per real health board per year. hb='S92000003'
-- (Scotland) and sex in ('Male', 'Female') are excluded - both are
-- totals of what's kept here, not peers (ADR 0007). population_year is
-- carried through for mart_rates to pick the latest available year.
select
    {{ dbt_utils.generate_surrogate_key(['hb']) }} as board_key,
    year as population_year,
    all_ages as population
from {{ ref('stg_population') }}
where
    hb != 'S92000003'
    and sex = 'All'
