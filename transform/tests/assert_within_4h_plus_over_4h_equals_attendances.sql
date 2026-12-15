select *
from {{ ref('stg_ae_weekly') }}
where number_within_4_hours + number_over_4_hours != number_of_attendances
