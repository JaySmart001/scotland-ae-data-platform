-- Board totals per week. Summing fct_ed_weekly's categories here
-- reconstructs PHS's 'All' total (ADR 0001) without ever reading a
-- stored 'All' row. Share within 4 hours is computed from the summed
-- counts, never averaged from site- or category-level percentages -
-- percentages are non-additive (BUILD_SPEC.md).
with weekly as (
    select
        b.board_key,
        b.board_code,
        b.board_name,
        d.full_date as week_ending,
        sum(f.number_of_attendances) as attendances,
        sum(f.number_within_4_hours) as within_4_hours,
        sum(f.number_over_4_hours) as over_4_hours,
        sum(f.number_over_8_hours) as over_8_hours,
        sum(f.number_over_12_hours) as over_12_hours
    from {{ ref('fct_ed_weekly') }} as f
    inner join {{ ref('dim_date') }} as d on f.date_key = d.date_key
    inner join {{ ref('dim_health_board') }} as b on f.board_key = b.board_key
    group by b.board_key, b.board_code, b.board_name, d.full_date
)

select
    *,
    {{ safe_percentage('within_4_hours', 'attendances') }} as share_within_4_hours
from weekly
