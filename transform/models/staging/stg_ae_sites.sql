select
    hb,
    treatment_location_name,
    treatment_location_code,
    treatment_location_postcode,
    current_department_type,
    file_type,
    comments,
    status,
    _batch_id,
    _ingested_at,
    _updated_at,
    _source_resource_id,
    _source_last_modified,
    _row_hash
from {{ source('raw', 'ae_sites') }}
