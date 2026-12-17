-- ADR 0007: the 14 real boards' population must sum to PHS's own
-- Scotland (hb='S92000003') row, per year, with zero exceptions.
--
-- full outer join, not join: an inner join silently drops a year that
-- exists on only one side (for example, every board row vanishing for
-- a year from fct_board_population) before the where clause runs, so
-- the test would see zero rows and pass - exactly the failure this
-- test exists to catch. is distinct from treats a null total on either
-- side as a mismatch too, instead of null's normal "unknown" behaviour
-- silently passing it through.
--
-- Also relies on all_ages having a not_null test in stg_population -
-- see models/staging/schema.yml.
with board_sums as (
    select
        population_year,
        sum(population) as board_total
    from {{ ref('fct_board_population') }}
    group by population_year
),

scotland as (
    select
        year as population_year,
        all_ages as scotland_total
    from {{ ref('stg_population') }}
    where
        hb = 'S92000003'
        and sex = 'All'
)

select
    board_sums.board_total,
    scotland.scotland_total,
    coalesce(board_sums.population_year, scotland.population_year) as population_year
from board_sums
full outer join scotland on board_sums.population_year = scotland.population_year
where board_sums.board_total is distinct from scotland.scotland_total
