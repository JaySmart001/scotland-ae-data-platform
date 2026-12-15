-- Grain: one row per loaded category. 'All' is deliberately excluded -
-- it's a total of the other categories, not a peer (ADR 0001) - so it
-- is never a row here or in fct_ed_weekly, only a reconciliation check.
select distinct
    attendance_category as category_name,
    {{ dbt_utils.generate_surrogate_key(['attendance_category']) }} as attendance_category_key
from {{ ref('stg_ae_weekly') }}
where attendance_category != 'All'
