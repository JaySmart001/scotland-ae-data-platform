-- Explicit columns, not select *, so a failure shows exactly the
-- values that broke the arithmetic rather than every column
-- stg_ae_weekly happens to have.
select
    week_ending,
    treatment_location,
    attendance_category,
    number_within_4_hours,
    number_over_4_hours,
    number_of_attendances
from {{ ref('stg_ae_weekly') }}
where number_within_4_hours + number_over_4_hours != number_of_attendances
