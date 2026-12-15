-- The source has 91 per-age columns (Age0..Age89, Age90plus) alongside
-- the six columns below. They go into one age_breakdown JSONB column
-- rather than 91 near-identical relational columns: nothing downstream
-- uses per-age granularity (ADR 0007 - the fact only needs AllAges at
-- board-year grain), and JSONB preserves every value exactly as
-- received, which is what "raw means as received" actually requires -
-- not one column per source field.
-- year is flagged by sqlfluff (RF04, keyword-like identifier) - already
-- applied to real databases, not renamed retroactively.
CREATE TABLE raw.population (
    year integer NOT NULL, -- noqa: RF04
    hb text NOT NULL,
    hbqf text NOT NULL,
    sex text NOT NULL,
    sexqf text NOT NULL,
    all_ages integer NOT NULL,
    age_breakdown jsonb NOT NULL,
    _batch_id text NOT NULL,
    _ingested_at timestamptz NOT NULL DEFAULT now(),
    _updated_at timestamptz NOT NULL DEFAULT now(),
    _source_resource_id text NOT NULL,
    _source_last_modified timestamptz NOT NULL,
    _row_hash text NOT NULL,
    UNIQUE (year, hb, sex)
);
