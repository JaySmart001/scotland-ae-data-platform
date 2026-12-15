select *
from {{ ref('stg_ae_weekly') }}
where number_over_12_hours > number_over_8_hours
   or number_over_8_hours > number_over_4_hours
