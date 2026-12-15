-- source is flagged by sqlfluff (RF04, keyword-like identifier) -
-- already applied to real databases, not renamed retroactively.
CREATE TABLE audit.pipeline_runs (
    id bigserial PRIMARY KEY,
    source text NOT NULL, -- noqa: RF04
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
