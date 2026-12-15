-- ADR 0007: the 14 real boards' population must sum to PHS's own
-- Scotland (hb='S92000003') row, per year, with zero exceptions.
with board_sums as (
    select population_year, sum(population) as board_total
    from {{ ref('fct_board_population') }}
    group by 1
),

scotland as (
    select year, all_ages as scotland_total
    from {{ ref('stg_population') }}
    where hb = 'S92000003'
      and sex = 'All'
)

select
    board_sums.population_year,
    board_sums.board_total,
    scotland.scotland_total
from board_sums
join scotland on board_sums.population_year = scotland.year
where board_sums.board_total != scotland.scotland_total
