-- Waits over 12 hours must never exceed waits over 8, which must never
-- exceed waits over 4. Explicit columns, not select *, so a failure
-- shows exactly the values that broke the ordering rather than every
-- column stg_ae_weekly happens to have.
select
    week_ending,
    treatment_location,
    attendance_category,
    number_over_4_hours,
    number_over_8_hours,
    number_over_12_hours
from {{ ref('stg_ae_weekly') }}
where
    number_over_12_hours > number_over_8_hours
    or number_over_8_hours > number_over_4_hours
