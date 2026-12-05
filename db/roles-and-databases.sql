-- CyberJab M1 database provisioning.
-- Run ONCE as a PostgreSQL administrator (for example the `postgres` superuser)
-- on the local PostgreSQL 18 cluster. It only CREATES new roles, databases and
-- schemas; it never drops or modifies existing databases.
--
-- Usage (interactive terminal):
--   & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h localhost -U postgres -v ON_ERROR_STOP=1 -f roles-and-databases.sql
--
-- Passwords are entered through psql \password: never echoed, never stored in this file.
-- Least privilege: this script grants the runtime role SELECT only. Alembic migrations
-- grant INSERT/UPDATE per table and never UPDATE/DELETE on append-only tables (ADR-005 §7).

\set ON_ERROR_STOP on

-- 1. Roles -----------------------------------------------------------------
SELECT 'CREATE ROLE cyberjab_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cyberjab_migrator')\gexec

SELECT 'CREATE ROLE cyberjab_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cyberjab_app')\gexec

\echo 'Enter the password for cyberjab_migrator (input is hidden):'
\password cyberjab_migrator
\echo 'Enter the password for cyberjab_app (input is hidden):'
\password cyberjab_app

-- 2. Databases -------------------------------------------------------------
SELECT 'CREATE DATABASE cyberjab_dev OWNER cyberjab_migrator'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'cyberjab_dev')\gexec

SELECT 'CREATE DATABASE cyberjab_test OWNER cyberjab_migrator'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'cyberjab_test')\gexec

-- 3. Per-database setup ----------------------------------------------------
-- The same block runs for both databases. Schemas mirror the M1 module list.
\connect cyberjab_dev
REVOKE ALL ON DATABASE cyberjab_dev FROM PUBLIC;
GRANT CONNECT ON DATABASE cyberjab_dev TO cyberjab_migrator, cyberjab_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO cyberjab_app;

CREATE SCHEMA IF NOT EXISTS identity      AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS customers     AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS intelligence  AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS relevance     AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS analysis      AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS review        AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS products      AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS governance    AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS app           AUTHORIZATION cyberjab_migrator;

GRANT USAGE ON SCHEMA identity, customers, intelligence, relevance, analysis, review, products, governance, app TO cyberjab_app;
ALTER SCHEMA identity OWNER TO cyberjab_migrator;
ALTER SCHEMA customers OWNER TO cyberjab_migrator;
ALTER SCHEMA intelligence OWNER TO cyberjab_migrator;
ALTER SCHEMA relevance OWNER TO cyberjab_migrator;
ALTER SCHEMA analysis OWNER TO cyberjab_migrator;
ALTER SCHEMA review OWNER TO cyberjab_migrator;
ALTER SCHEMA products OWNER TO cyberjab_migrator;
ALTER SCHEMA governance OWNER TO cyberjab_migrator;
ALTER SCHEMA app OWNER TO cyberjab_migrator;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA app FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA app
  REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

-- Read baseline for every future table created by the migrator; no write defaults.
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA identity
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA customers
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA intelligence
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA relevance
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA analysis
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA review
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA products
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA governance
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA app
  GRANT SELECT ON TABLES TO cyberjab_app;

ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA identity
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA customers
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA intelligence
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA relevance
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA analysis
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA review
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA products
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA governance
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA app
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;

\connect cyberjab_test
REVOKE ALL ON DATABASE cyberjab_test FROM PUBLIC;
GRANT CONNECT ON DATABASE cyberjab_test TO cyberjab_migrator, cyberjab_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO cyberjab_app;

CREATE SCHEMA IF NOT EXISTS identity      AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS customers     AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS intelligence  AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS relevance     AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS analysis      AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS review        AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS products      AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS governance    AUTHORIZATION cyberjab_migrator;
CREATE SCHEMA IF NOT EXISTS app           AUTHORIZATION cyberjab_migrator;

GRANT USAGE ON SCHEMA identity, customers, intelligence, relevance, analysis, review, products, governance, app TO cyberjab_app;
ALTER SCHEMA identity OWNER TO cyberjab_migrator;
ALTER SCHEMA customers OWNER TO cyberjab_migrator;
ALTER SCHEMA intelligence OWNER TO cyberjab_migrator;
ALTER SCHEMA relevance OWNER TO cyberjab_migrator;
ALTER SCHEMA analysis OWNER TO cyberjab_migrator;
ALTER SCHEMA review OWNER TO cyberjab_migrator;
ALTER SCHEMA products OWNER TO cyberjab_migrator;
ALTER SCHEMA governance OWNER TO cyberjab_migrator;
ALTER SCHEMA app OWNER TO cyberjab_migrator;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA app FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA app
  REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA identity
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA customers
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA intelligence
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA relevance
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA analysis
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA review
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA products
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA governance
  GRANT SELECT ON TABLES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA app
  GRANT SELECT ON TABLES TO cyberjab_app;

ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA identity
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA customers
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA intelligence
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA relevance
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA analysis
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA review
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA products
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA governance
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator IN SCHEMA app
  GRANT USAGE, SELECT ON SEQUENCES TO cyberjab_app;

-- 4. Verification ----------------------------------------------------------
SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole
FROM pg_roles
WHERE rolname IN ('cyberjab_migrator', 'cyberjab_app')
ORDER BY rolname;

SELECT datname, pg_get_userbyid(datdba) AS owner
FROM pg_database
WHERE datname IN ('cyberjab_dev', 'cyberjab_test')
ORDER BY datname;

-- Default ACLs must show only read (r) for cyberjab_app on tables.
SELECT defaclrole::regrole AS grantor, defaclnamespace::regnamespace AS schema, defaclobjtype, defaclacl
FROM pg_default_acl
ORDER BY 1, 2, 3;

-- Migration requirements (enforced by AC-22/AC-23):
--   * GRANT USAGE on each schema is done here; CI databases must do the same.
--   * GRANT SELECT, INSERT ON governance.audit_events, review.review_decisions,
--     all *_revisions, match_reasons, hypothesis_evidence TO cyberjab_app;
--     never UPDATE/DELETE.
--   * identity.customer_access stays SELECT only.
--   * alembic_version is not writable by the app role.
--   * RLS is enabled and forced on every customer-private table; policies use
--     app.current_customer_ids() (see ADR-003 §4).
-- pgvector is NOT part of M1 (not installed on this host; deferred to M6).
