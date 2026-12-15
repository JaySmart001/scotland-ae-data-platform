select
    hb,
    hb_name,
    hb_date_enacted,
    hb_date_archived,
    country,
    _batch_id,
    _ingested_at,
    _updated_at,
    _source_resource_id,
    _source_last_modified,
    _row_hash
from {{ source('raw', 'health_board') }}
