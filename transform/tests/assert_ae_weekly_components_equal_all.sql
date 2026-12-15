-- ADR 0001: every multi-category site-week's Unplanned + New planned
-- must equal PHS's own All row exactly. A dbt test passes when this
-- returns zero rows.
with components as (
    select
        week_ending,
        treatment_location,
        sum(number_of_attendances) as components_total
    from {{ ref('fct_ed_weekly') }}
    group by 1, 2
),

all_rows as (
    select
        week_ending,
        treatment_location,
        number_of_attendances as all_total
    from {{ ref('stg_ae_weekly') }}
    where attendance_category = 'All'
)

select
    components.week_ending,
    components.treatment_location,
    components.components_total,
    all_rows.all_total
from components
join all_rows
    on components.week_ending = all_rows.week_ending
    and components.treatment_location = all_rows.treatment_location
where components.components_total != all_rows.all_total
