#!/bin/sh
set -e

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    DO \$\$
    BEGIN
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'loader') THEN
        CREATE ROLE loader LOGIN PASSWORD '${LOADER_PASSWORD}';
      END IF;
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'transformer') THEN
        CREATE ROLE transformer LOGIN PASSWORD '${TRANSFORMER_PASSWORD}';
      END IF;
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'reporter') THEN
        CREATE ROLE reporter LOGIN PASSWORD '${REPORTER_PASSWORD}';
      END IF;
    END
    \$\$;
EOSQL
