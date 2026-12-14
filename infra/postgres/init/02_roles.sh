#!/bin/sh
set -e

# An empty password is not "no access": Postgres will happily create a
# role with a blank password, and depending on pg_hba.conf that role can
# log in with no password at all. Fail the init loudly instead.
: "${LOADER_PASSWORD:?LOADER_PASSWORD must be set and non-empty}"
: "${TRANSFORMER_PASSWORD:?TRANSFORMER_PASSWORD must be set and non-empty}"
: "${REPORTER_PASSWORD:?REPORTER_PASSWORD must be set and non-empty}"

# Passwords go in via -v/:'var' (psql's own safely-quoted substitution),
# never shell-interpolated into the SQL text, and only on plain top-level
# statements - psql does not substitute :'var' inside a DO $$ ... $$ body,
# since that whole block is one opaque string to the client.
psql -v ON_ERROR_STOP=1 \
     -v loader_password="$LOADER_PASSWORD" \
     -v transformer_password="$TRANSFORMER_PASSWORD" \
     -v reporter_password="$REPORTER_PASSWORD" \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-'EOSQL'
    DO $$
    BEGIN
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'loader') THEN
        CREATE ROLE loader LOGIN;
      END IF;
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'transformer') THEN
        CREATE ROLE transformer LOGIN;
      END IF;
      IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'reporter') THEN
        CREATE ROLE reporter LOGIN;
      END IF;
    END
    $$;

    ALTER ROLE loader WITH PASSWORD :'loader_password';
    ALTER ROLE transformer WITH PASSWORD :'transformer_password';
    ALTER ROLE reporter WITH PASSWORD :'reporter_password';
EOSQL
