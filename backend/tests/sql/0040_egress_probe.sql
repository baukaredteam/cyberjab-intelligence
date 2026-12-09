-- Non-vacuity probes for migration 0040 (run as cyberjab_app, never migrator).
--
-- Covers INV-M8-01 (only a digest/bytes leave a local audit; no token/query
-- text), INV-M8-02 (append-only audit and two independent flags), INV-M8-03
-- (destination allowlist stored server-side) and INV-M8-09 (scope, definer
-- intersection, direct read denied, immutable rows).
--
-- Fixtures: 0040_egress_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0040_egress_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0040 egress: role, objects, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('intel.mcp_egress_audit') IS NOT NULL
  AND to_regprocedure('intel.authorized_egress_audit(text,uuid[])') IS NOT NULL
  AND to_regprocedure('intel.authorized_egress_policy(text,uuid[])') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: audit table and two definer entry points exist'
\else
  \echo 'FAIL schema: an M8-A egress object is missing'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM information_schema.columns
   WHERE table_schema = 'intel' AND table_name = 'mcp_sources'
     AND column_name IN (
       'egress_enabled', 'destination_allowlist', 'query_profile_ref',
       'max_attempts', 'timeout_ms', 'rate_per_minute', 'max_concurrency')
  ) = 7
) AS ok \gset
\if :ok
  \echo 'PASS columns: the seven egress policy columns exist'
\else
  \echo 'FAIL columns: an egress policy column is missing'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM information_schema.columns
   WHERE table_schema = 'intel' AND table_name = 'mcp_egress_audit'
     AND column_name = 'failure_reason') = 1
  AND (SELECT count(*) FROM pg_constraint
       WHERE conname = 'ck_intel_egress_size') = 0
) AS ok \gset
\if :ok
  \echo 'PASS audit: failure_reason exists and the dead size CHECK is gone'
\else
  \echo 'FAIL audit: failure_reason is missing or the dead size CHECK shipped'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'intel.mcp_egress_audit', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.mcp_egress_audit', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.mcp_egress_audit', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'intel.mcp_egress_audit', 'DELETE')
  AND has_function_privilege(
        'cyberjab_app',
        'intel.authorized_egress_audit(text,uuid[])', 'EXECUTE')
  AND has_function_privilege(
        'cyberjab_app',
        'intel.authorized_egress_policy(text,uuid[])', 'EXECUTE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: runtime is INSERT-only with two definer reads'
\else
  \echo 'FAIL grants: a grant diverges from the append-only matrix'
  \set failed true
\endif

SELECT (c.relrowsecurity AND c.relforcerowsecurity) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'intel' AND c.relname = 'mcp_egress_audit'
\gset
\if :ok
  \echo 'PASS rls: the audit table forces row security'
\else
  \echo 'FAIL rls: the audit table does not force row security'
  \set failed true
\endif

\echo '== 0040 audit: direct SELECT is denied =='

BEGIN;
SELECT count(*) FROM intel.mcp_egress_audit;
\set r1_state :SQLSTATE
ROLLBACK;
SELECT (:'r1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on the audit table is rejected (42501)'
\else
  \echo 'FAIL read: a direct SELECT was allowed (state=' :r1_state ')'
  \set failed true
\endif

\echo '== 0040 scope: definer projections intersect the server ids =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000040a00', true);

SELECT (count(*) = 1) AS ok
FROM intel.authorized_egress_audit(
  'customer:00000000-0000-4000-8000-000000040a00',
  '{00000000-0000-4000-8000-000000040a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS audit: tenant A sees its one audit row'
\else
  \echo 'FAIL audit: tenant A audit count is not 1'
  \set failed true
\endif

SELECT (count(*) = 1 AND bool_and(egress_enabled)) AS ok
FROM intel.authorized_egress_policy(
  'customer:00000000-0000-4000-8000-000000040a00',
  '{00000000-0000-4000-8000-000000040a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS policy: tenant A sees one enabled egress policy'
\else
  \echo 'FAIL policy: tenant A policy row is missing or disabled'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM intel.authorized_egress_audit(
  'customer:00000000-0000-4000-8000-000000040b00',
  '{00000000-0000-4000-8000-000000040b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS audit: a forged tenant-B scope returns no row'
\else
  \echo 'FAIL audit: a forged tenant-B scope leaked a row'
  \set failed true
\endif
ROLLBACK;

\echo '== 0040 write: own insert allowed, foreign insert refused, immutable =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000040a00', true);
INSERT INTO intel.mcp_egress_audit (
  id, customer_id, scope_key, source_id, tool, query_digest, destination_host,
  status, attempts) VALUES (
  '00000000-0000-4000-8000-0000000406a1',
  '00000000-0000-4000-8000-000000040a00',
  'customer:00000000-0000-4000-8000-000000040a00',
  '00000000-0000-4000-8000-000000040a01', 'search_reports',
  repeat('c', 64), 'intel.threadlinqs.com', 'ATTEMPTED', 1);
\set w0_state :SQLSTATE
ROLLBACK;
SELECT (:'w0_state' = '00000') AS ok \gset
\if :ok
  \echo 'PASS insert: the runtime may append an own-tenant audit row'
\else
  \echo 'FAIL insert: an own-tenant audit insert was refused (state=' :w0_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000040a00', true);
INSERT INTO intel.mcp_egress_audit (
  id, customer_id, scope_key, source_id, tool, query_digest, destination_host,
  status, attempts) VALUES (
  '00000000-0000-4000-8000-0000000406b1',
  '00000000-0000-4000-8000-000000040b00',
  'customer:00000000-0000-4000-8000-000000040b00',
  '00000000-0000-4000-8000-000000040b01', 'get_report',
  repeat('d', 64), 'api.example.com', 'DENIED', 1);
\set w1_state :SQLSTATE
ROLLBACK;
SELECT (:'w1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS insert: a foreign customer audit row is refused (42501)'
\else
  \echo 'FAIL insert: a foreign customer audit row was accepted (state=' :w1_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000040a00', true);
INSERT INTO intel.mcp_egress_audit (
  id, customer_id, scope_key, source_id, tool, query_digest, destination_host,
  status, attempts) VALUES (
  '00000000-0000-4000-8000-0000000406c1',
  '00000000-0000-4000-8000-000000040a00',
  'customer:00000000-0000-4000-8000-000000040a00',
  '00000000-0000-4000-8000-000000040a01', 'search_reports',
  repeat('e', 64), 'intel.threadlinqs.com', 'BOGUS', 1);
\set w2_state :SQLSTATE
ROLLBACK;
SELECT (:'w2_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS status: an unknown egress status is refused (23514)'
\else
  \echo 'FAIL status: an unknown egress status was accepted (state=' :w2_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000040a00', true);
INSERT INTO intel.mcp_egress_audit (
  id, customer_id, scope_key, source_id, tool, query_digest, destination_host,
  status, attempts) VALUES (
  '00000000-0000-4000-8000-0000000406d1',
  '00000000-0000-4000-8000-000000040a00',
  'customer:00000000-0000-4000-8000-000000040a00',
  '00000000-0000-4000-8000-000000040a01', 'search_reports',
  repeat('f', 64), repeat('h', 256), 'OK', 1);
\set w3_state :SQLSTATE
ROLLBACK;
SELECT (:'w3_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS host: an oversized destination_host is refused (23514)'
\else
  \echo 'FAIL host: an oversized destination_host was accepted (state=' :w3_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000040a00', true);
INSERT INTO intel.mcp_egress_audit (
  id, customer_id, scope_key, source_id, tool, query_digest, destination_host,
  status, attempts, failure_reason) VALUES (
  '00000000-0000-4000-8000-0000000406e1',
  '00000000-0000-4000-8000-000000040a00',
  'customer:00000000-0000-4000-8000-000000040a00',
  '00000000-0000-4000-8000-000000040a01', 'search_reports',
  repeat('g', 64), 'intel.threadlinqs.com', 'FAILED', 1, repeat('r', 201));
\set w5_state :SQLSTATE
ROLLBACK;
SELECT (:'w5_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS reason: an oversized failure_reason is refused (23514)'
\else
  \echo 'FAIL reason: an oversized failure_reason was accepted (state=' :w5_state ')'
  \set failed true
\endif

BEGIN;
UPDATE intel.mcp_egress_audit SET status = 'KILLED'
WHERE id = '00000000-0000-4000-8000-0000000402a1';
\set w4_state :SQLSTATE
ROLLBACK;
SELECT (:'w4_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on the audit table is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on the audit table was allowed (state=' :w4_state ')'
  \set failed true
\endif

\echo '== 0040 surface: no token, provider or raw query column =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'intel' AND table_name = 'mcp_egress_audit'
  AND column_name ~ '(token|provider|secret|api_key|query_text|report_body)'
\gset
\if :ok
  \echo 'PASS surface: the audit table carries no forbidden column'
\else
  \echo 'FAIL surface: the audit table carries a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0040 EGRESS CHECKS FAILED'; END $$;
\else
  \echo 'ALL 0040 EGRESS CHECKS PASSED'
\endif
