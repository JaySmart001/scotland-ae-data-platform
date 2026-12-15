-- stg_ae_weekly drops the Percentage* columns (they're non-additive);
-- this reads raw directly to check the recomputation against what PHS
-- originally published, within rounding.
select
    week_ending,
    treatment_location,
    attendance_category,
    number_within_4_hours,
    number_of_attendances,
    percentage_within_4_hours,
    round(100.0 * number_within_4_hours / nullif(number_of_attendances, 0), 1) as recomputed_percentage
from {{ source('raw', 'ae_weekly') }}
where
    number_of_attendances > 0
    and abs(
        round(100.0 * number_within_4_hours / nullif(number_of_attendances, 0), 1)
        - percentage_within_4_hours
    ) > 0.1
