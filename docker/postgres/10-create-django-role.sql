\set ON_ERROR_STOP on
\set ECHO none
\set VERBOSITY terse
\getenv app_role PROD_DJANGO_DB_USER
\getenv app_password PROD_DJANGO_DB_PASSWORD
\getenv app_db POSTGRES_DB

BEGIN;

SET LOCAL log_statement = 'none';
SET LOCAL log_min_error_statement = 'panic';
SET LOCAL log_duration = off;
SET LOCAL log_min_duration_statement = -1;
SET LOCAL log_min_duration_sample = -1;
SET LOCAL password_encryption = 'scram-sha-256';

SELECT (
    length(:'app_role') > 0
    AND octet_length(:'app_role') <= current_setting('max_identifier_length')::int
    AND left(:'app_role', 3) <> 'pg_'
    AND :'app_role' <> current_user
    AND length(:'app_password') > 0
    AND current_database() = :'app_db'
) AS valid_settings \gset
\if :valid_settings
\else
DO $$ BEGIN RAISE EXCEPTION 'Invalid Django role initialization settings'; END; $$;
\endif

SELECT format(
    'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
    'NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD %L',
    :'app_role', :'app_password'
)
\gexec
\unset app_password

REVOKE ALL ON DATABASE :"app_db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"app_db" TO :"app_role";
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO :"app_role";
ALTER ROLE :"app_role" IN DATABASE :"app_db" SET search_path = public;

COMMIT;
