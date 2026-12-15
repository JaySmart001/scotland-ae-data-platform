-- Grain: one row per site (Type 1 - current values only; SCD Type 2 is
-- a version 2 upgrade). Source: the A&E Sites lookup, not the generic
-- hospital-codes lookup - see ADR 0005.
select
    {{ dbt_utils.generate_surrogate_key(['treatment_location_code']) }} as site_key,
    treatment_location_code as site_code,
    treatment_location_name as site_name,
    hb as health_board_code,
    treatment_location_postcode as postcode,
    current_department_type as department_type,
    status
from {{ ref('stg_ae_sites') }}
