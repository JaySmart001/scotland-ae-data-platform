-- SQL Server equivalent of infra/postgres/init: one database, the same
-- six schemas, and the same three least-privilege logins. Run by
-- init.sh through sqlcmd, which substitutes $(NAME) from the environment.

IF DB_ID(N'$(SQLSERVER_DB)') IS NULL
    CREATE DATABASE [$(SQLSERVER_DB)];
GO

USE [$(SQLSERVER_DB)];
GO

-- CREATE SCHEMA has to be the only statement in its batch, hence EXEC.
IF SCHEMA_ID(N'raw') IS NULL EXEC (N'CREATE SCHEMA raw');
IF SCHEMA_ID(N'staging') IS NULL EXEC (N'CREATE SCHEMA staging');
IF SCHEMA_ID(N'intermediate') IS NULL EXEC (N'CREATE SCHEMA intermediate');
IF SCHEMA_ID(N'marts') IS NULL EXEC (N'CREATE SCHEMA marts');
IF SCHEMA_ID(N'snapshots') IS NULL EXEC (N'CREATE SCHEMA snapshots');
IF SCHEMA_ID(N'audit') IS NULL EXEC (N'CREATE SCHEMA audit');
GO

IF SUSER_ID(N'loader') IS NULL
    CREATE LOGIN loader WITH PASSWORD = N'$(LOADER_PASSWORD)';
ELSE
    ALTER LOGIN loader WITH PASSWORD = N'$(LOADER_PASSWORD)';
IF SUSER_ID(N'transformer') IS NULL
    CREATE LOGIN transformer WITH PASSWORD = N'$(TRANSFORMER_PASSWORD)';
ELSE
    ALTER LOGIN transformer WITH PASSWORD = N'$(TRANSFORMER_PASSWORD)';
IF SUSER_ID(N'reporter') IS NULL
    CREATE LOGIN reporter WITH PASSWORD = N'$(REPORTER_PASSWORD)';
ELSE
    ALTER LOGIN reporter WITH PASSWORD = N'$(REPORTER_PASSWORD)';
GO

IF USER_ID(N'loader') IS NULL CREATE USER loader FOR LOGIN loader;
IF USER_ID(N'transformer') IS NULL CREATE USER transformer FOR LOGIN transformer;
IF USER_ID(N'reporter') IS NULL CREATE USER reporter FOR LOGIN reporter;
GO

-- Unlike Postgres, a grant on a schema covers tables created in it later,
-- so there is no equivalent of ALTER DEFAULT PRIVILEGES to set up.

-- loader: replaces the raw and audit tables on every copy.
GRANT CREATE TABLE TO loader;
GRANT ALTER, SELECT, INSERT, UPDATE, DELETE ON SCHEMA::raw TO loader;
GRANT ALTER, SELECT, INSERT, UPDATE, DELETE ON SCHEMA::audit TO loader;

-- transformer: reads raw and audit, builds the dbt schemas.
GRANT CREATE TABLE, CREATE VIEW TO transformer;
GRANT SELECT ON SCHEMA::raw TO transformer;
GRANT SELECT ON SCHEMA::audit TO transformer;
GRANT ALTER, SELECT, INSERT, UPDATE, DELETE ON SCHEMA::staging TO transformer;
GRANT ALTER, SELECT, INSERT, UPDATE, DELETE ON SCHEMA::intermediate TO transformer;
GRANT ALTER, SELECT, INSERT, UPDATE, DELETE ON SCHEMA::marts TO transformer;
GRANT ALTER, SELECT, INSERT, UPDATE, DELETE ON SCHEMA::snapshots TO transformer;
-- dbt-sqlserver reads sys.sql_expression_dependencies to find views that
-- depend on a table before replacing it. Only db_owner can read that by
-- default, and it only lists objects whose definition the reader can see,
-- so VIEW DEFINITION is scoped to the schemas transformer works with.
GRANT SELECT ON sys.sql_expression_dependencies TO transformer;
GRANT VIEW DEFINITION ON SCHEMA::raw TO transformer;
GRANT VIEW DEFINITION ON SCHEMA::audit TO transformer;
GRANT VIEW DEFINITION ON SCHEMA::staging TO transformer;
GRANT VIEW DEFINITION ON SCHEMA::intermediate TO transformer;
GRANT VIEW DEFINITION ON SCHEMA::marts TO transformer;
GRANT VIEW DEFINITION ON SCHEMA::snapshots TO transformer;

-- reporter: read-only on marts. Every schema here is owned by dbo, so a
-- view in marts selecting from raw would let reporter read raw through
-- ownership chaining. The marts are tables, which avoids that.
GRANT SELECT ON SCHEMA::marts TO reporter;
GO
