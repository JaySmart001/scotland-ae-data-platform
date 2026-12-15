CREATE TABLE raw.rejected_rows (
    id bigserial PRIMARY KEY,
    source text NOT NULL,
    batch_id text NOT NULL,
    row_number integer NOT NULL,
    raw_row jsonb NOT NULL,
    reason text NOT NULL,
    detail text,
    rejected_at timestamptz NOT NULL DEFAULT now()
);
