-- source is flagged by sqlfluff (RF04, keyword-like identifier) -
-- already applied to real databases, not renamed retroactively.
CREATE TABLE raw.rejected_rows (
    id bigserial PRIMARY KEY,
    source text NOT NULL, -- noqa: RF04
    batch_id text NOT NULL,
    row_number integer NOT NULL,
    raw_row jsonb NOT NULL,
    reason text NOT NULL,
    detail text,
    rejected_at timestamptz NOT NULL DEFAULT now()
);
