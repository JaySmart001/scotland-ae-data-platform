-- One model per source, no joins, no business logic. The three
-- Percentage* columns are dropped here (not in raw, which keeps
-- everything as received): they're non-additive, so marts recompute
-- shares from the counts instead of trusting a stored percentage.
select
    week_ending,
    country,
    health_board,
    treatment_location,
    department_type,
    attendance_category,
    number_of_attendances,
    number_within_4_hours,
    number_over_4_hours,
    number_over_8_hours,
    number_over_12_hours,
    _batch_id,
    _ingested_at,
    _updated_at,
    _source_resource_id,
    _source_last_modified,
    _row_hash
from {{ source('raw', 'ae_weekly') }}
