-- comments is flagged by sqlfluff (RF04, keyword-like identifier) -
-- already applied to real databases, not renamed retroactively.
CREATE TABLE raw.ae_sites (
    hb text NOT NULL,
    treatment_location_name text NOT NULL,
    treatment_location_code text NOT NULL,
    treatment_location_postcode text NOT NULL,
    current_department_type text NOT NULL,
    file_type text NOT NULL,
    comments text NOT NULL, -- noqa: RF04
    status text NOT NULL,
    _batch_id text NOT NULL,
    _ingested_at timestamptz NOT NULL DEFAULT now(),
    _updated_at timestamptz NOT NULL DEFAULT now(),
    _source_resource_id text NOT NULL,
    _source_last_modified timestamptz NOT NULL,
    _row_hash text NOT NULL,
    UNIQUE (treatment_location_code)
);
