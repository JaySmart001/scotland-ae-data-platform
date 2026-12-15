CREATE TABLE raw.health_board (
    hb text NOT NULL,
    hb_name text NOT NULL,
    hb_date_enacted date NOT NULL,
    hb_date_archived date,
    country text NOT NULL,
    _batch_id text NOT NULL,
    _ingested_at timestamptz NOT NULL DEFAULT now(),
    _updated_at timestamptz NOT NULL DEFAULT now(),
    _source_resource_id text NOT NULL,
    _source_last_modified timestamptz NOT NULL,
    _row_hash text NOT NULL,
    UNIQUE (hb)
);
