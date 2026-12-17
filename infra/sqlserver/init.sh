#!/bin/bash
# Creates the warehouse database, schemas, logins and grants on SQL Server,
# the same shape as infra/postgres/init. Safe to run again: everything is
# created only if missing, and passwords are reset to the current values.
set -euo pipefail

for name in SQLCMDPASSWORD SQLSERVER_DB LOADER_PASSWORD TRANSFORMER_PASSWORD REPORTER_PASSWORD; do
    value="${!name:-}"
    if [ -z "$value" ]; then
        echo "$name must be set and non-empty" >&2
        exit 1
    fi
    # sqlcmd substitutes these into string literals as plain text.
    if [[ "$value" == *"'"* ]]; then
        echo "$name must not contain a single quote" >&2
        exit 1
    fi
done

# sqlcmd reads SQLCMDPASSWORD for the sa login, and picks up the other
# variables from the environment as $(NAME), so no secret is on the command line.
/opt/mssql-tools18/bin/sqlcmd -C -b -S sqlserver -U sa -i /init/init.sql
echo "SQL Server init complete"
