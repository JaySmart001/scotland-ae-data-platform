-- Total attendances in raw (the 'All' row) must equal the total in
-- fct_ed_weekly (summed across categories), per week, across all sites.
-- No quarantined-row exclusion needed here: load.py never writes
-- quarantined rows to raw in the first place (ADR 0003), so raw's own
-- 'All' total is already clean - if this ever fails, something was
-- actually lost or duplicated in the transformation, not in ingestion.
--
-- full outer join, not join: an inner join silently drops a week that
-- exists on only one side (for example, a week missing from
-- fct_ed_weekly entirely) before the where clause ever runs, so the
-- test would see zero rows and pass - the exact failure a
-- reconciliation test exists to catch. is distinct from (rather than
-- !=) treats a null total on either side, from a week that is only in
-- one of the two sources, as a mismatch too, instead of null's normal
-- "unknown" behaviour silently passing it through.
--
-- Also relies on every measure column in stg_ae_weekly having a
-- not_null test (see models/staging/schema.yml): a null
-- number_of_attendances would otherwise sum to null, and null is
-- distinct from a real total, so this test would still catch it - but
-- the not_null test is what gives a precise error, rather than this
-- test's vaguer "some week's totals don't match".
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
    -- week_ending, unqualified: a FULL JOIN ... USING merges the two
    -- sides' week_ending into one coalesced column, so this is never
    -- null even when a week exists on only one side.
    week_ending,
    raw_totals.raw_total,
    fct_totals.fct_total
from raw_totals
full outer join fct_totals using (week_ending)
where raw_totals.raw_total is distinct from fct_totals.fct_total
