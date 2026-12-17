-- The change check used to compare CKAN's last_modified against
-- max(_source_last_modified) in the raw table itself. That column only
-- moves on rows whose data actually changed (the upsert's own "unchanged
-- rows are never rewritten" rule), so a source PHS republishes with a
-- newer last_modified but identical data would never advance it - every
-- future run would see "newer than what we have" and reload forever,
-- never skipping again. source_last_modified is the fix: the watermark
-- lives in audit, read back only from runs with status 'succeeded' or
-- 'skipped' - an explicit allow-list, not "anything that isn't
-- failed", since a run killed outright never reaches the failure
-- handler and is left at status 'running' forever (see ADR 0012).
ALTER TABLE audit.pipeline_runs ADD COLUMN source_last_modified timestamptz;

-- rows_loaded was always inserted + updated + unchanged summed together,
-- which reads as "did something" even for a run that reloaded identical
-- data and wrote nothing at all (rows_revised already separates out
-- updated; these two close the gap for the other two components).
ALTER TABLE audit.pipeline_runs ADD COLUMN rows_inserted integer;
ALTER TABLE audit.pipeline_runs ADD COLUMN rows_unchanged integer;
