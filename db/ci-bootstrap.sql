-- Non-interactive role bootstrap for CI (ephemeral PostgreSQL service).
-- This is the CI counterpart of db/roles-and-databases.sql: the same role
-- model (schema-owning migrator, unprivileged runtime app role), but with
-- throwaway passwords and no interactive prompts.
--
-- Usage:
--   psql -h localhost -U postgres -d cyberjab_ci -v ON_ERROR_STOP=1 -f db/ci-bootstrap.sql
--
-- Passwords here are CI-only and never used outside the disposable service.

\set ON_ERROR_STOP on

SELECT 'CREATE ROLE cyberjab_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD ''ci-migrator'''
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cyberjab_migrator')\gexec

SELECT 'CREATE ROLE cyberjab_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD ''ci-app'''
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cyberjab_app')\gexec

SELECT 'ALTER DATABASE cyberjab_ci OWNER TO cyberjab_migrator'
WHERE (SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()) <> 'cyberjab_migrator'\gexec

SELECT rolname, rolsuper, rolbypassrls FROM pg_roles
WHERE rolname IN ('cyberjab_migrator', 'cyberjab_app') ORDER BY rolname;
