select
    year,
    hb,
    hbqf,
    sex,
    sexqf,
    all_ages,
    age_breakdown,
    _batch_id,
    _ingested_at,
    _updated_at,
    _source_resource_id,
    _source_last_modified,
    _row_hash
from {{ source('raw', 'population') }}
