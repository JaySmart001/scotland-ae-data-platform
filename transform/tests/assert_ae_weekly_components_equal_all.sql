-- ADR 0001: every multi-category site-week's Unplanned + New planned
-- must equal PHS's own All row exactly. A dbt test passes when this
-- returns zero rows.
--
-- full outer join, not join: an inner join silently drops a site-week
-- that exists in only one of the two sides (for example, every row for
-- a site-week vanishing from fct_ed_weekly) before the where clause
-- runs, so the test would see zero rows and pass - exactly the failure
-- this test exists to catch. is distinct from treats a null total on
-- either side as a mismatch too, instead of null's normal "unknown"
-- behaviour silently passing it through.
--
-- Also relies on number_of_attendances having a not_null test in both
-- stg_ae_weekly and (transitively, through fct_ed_weekly) here - see
-- models/staging/schema.yml.
with components as (
    select
        week_ending,
        treatment_location,
        sum(number_of_attendances) as components_total
    from {{ ref('fct_ed_weekly') }}
    group by week_ending, treatment_location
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
    components.components_total,
    all_rows.all_total,
    coalesce(components.week_ending, all_rows.week_ending) as week_ending,
    coalesce(components.treatment_location, all_rows.treatment_location) as treatment_location
from components
full outer join all_rows
    on
        components.week_ending = all_rows.week_ending
        and components.treatment_location = all_rows.treatment_location
where components.components_total is distinct from all_rows.all_total
