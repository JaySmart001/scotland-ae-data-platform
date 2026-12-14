-- loader: writes raw and audit (creates its own tables there, so it owns
-- whatever it creates once it has USAGE + CREATE on the schema).
GRANT USAGE, CREATE ON SCHEMA raw TO loader;
GRANT USAGE, CREATE ON SCHEMA audit TO loader;

-- transformer: reads raw, writes the dbt schemas.
GRANT USAGE ON SCHEMA raw TO transformer;
ALTER DEFAULT PRIVILEGES FOR ROLE loader IN SCHEMA raw GRANT SELECT ON TABLES TO transformer;

-- transformer also reads audit: dbt's ingestion reconciliation check reads
-- audit.pipeline_runs, and mart_pipeline_health (built from audit) is how
-- pipeline health reaches Metabase - reporter never touches audit directly.
GRANT USAGE ON SCHEMA audit TO transformer;
ALTER DEFAULT PRIVILEGES FOR ROLE loader IN SCHEMA audit GRANT SELECT ON TABLES TO transformer;

GRANT USAGE, CREATE ON SCHEMA staging TO transformer;
GRANT USAGE, CREATE ON SCHEMA intermediate TO transformer;
GRANT USAGE, CREATE ON SCHEMA marts TO transformer;
GRANT USAGE, CREATE ON SCHEMA snapshots TO transformer;

-- reporter: read-only on marts only, nothing else. Metabase connects with
-- this role. Future tables dbt creates in marts (as transformer) are
-- automatically readable by reporter without a re-grant on every dbt run.
GRANT USAGE ON SCHEMA marts TO reporter;
ALTER DEFAULT PRIVILEGES FOR ROLE transformer IN SCHEMA marts GRANT SELECT ON TABLES TO reporter;
