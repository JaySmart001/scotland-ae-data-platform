CREATE TABLE audit.pipeline_runs (
    id bigserial PRIMARY KEY,
    source text NOT NULL,
    batch_id text NOT NULL,
    status text NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    rows_extracted integer,
    rows_loaded integer,
    rows_rejected integer,
    rows_revised integer,
    error_message text
);
