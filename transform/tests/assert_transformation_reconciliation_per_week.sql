-- Total attendances in raw (the 'All' row) must equal the total in
-- fct_ed_weekly (summed across categories), per week, across all sites.
-- No quarantined-row exclusion needed here: load.py never writes
-- quarantined rows to raw in the first place (ADR 0003), so raw's own
-- 'All' total is already clean - if this ever fails, something was
-- actually lost or duplicated in the transformation, not in ingestion.
with raw_totals as (
    select week_ending, sum(number_of_attendances) as raw_total
    from {{ source('raw', 'ae_weekly') }}
    where attendance_category = 'All'
    group by 1
),

fct_totals as (
    select week_ending, sum(number_of_attendances) as fct_total
    from {{ ref('fct_ed_weekly') }}
    group by 1
)

select
    raw_totals.week_ending,
    raw_totals.raw_total,
    fct_totals.fct_total
from raw_totals
join fct_totals using (week_ending)
where raw_totals.raw_total != fct_totals.fct_total
