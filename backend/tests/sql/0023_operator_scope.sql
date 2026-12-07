-- Non-vacuity probes for migration 0023 (run as cyberjab_app, never migrator).
--
-- On 0022 this whole file fails: `operations` does not exist yet. On 0023:
--   * without the GUC the runtime role sees no operations row, cannot INSERT
--     one (42501), cannot UPDATE one, and the commit helper raises 42501
--     before it touches intelligence.*;
--   * with `SET LOCAL app.operator='true'` the same reads and writes succeed;
--   * the INV-23-2 idempotency contract holds: the same (source_key, digest)
--     returns the same revision id even when the payload text changes, while a
--     new digest returns a new id;
--   * the helper and app.operator() carry the designed SECURITY DEFINER,
--     owner, volatility, search_path and ACL contract;
--   * 0018-0022 grants stay closed on intelligence.*.
--
-- PostgreSQL denies a filtered SELECT silently (zero rows) and denies a
-- filtered UPDATE with UPDATE 0; SQLSTATE 42501 is raised for INSERT/WITH CHECK
-- and by the helper. The probes assert the real mechanism, not a SQLSTATE the
-- engine never emits for row filtering.
--
-- ON_ERROR_STOP is on everywhere except the blocks that expect an engine error;
-- any unexpected SQL error aborts the probe instead of turning into a silent
-- "false" that a later check could mask.
--
-- Fixtures: 0023_operator_scope_seed.sql (one QUEUED job, RESERVED call,
-- PENDING event). Probe writes stay in rolled-back transactions except the
-- committed helper calls, which 0023_operator_scope_cleanup.sql removes.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0023_operator_scope.sql

\set ON_ERROR_STOP on
\set failed false

\echo '== 0023 operator-scope and commit-helper probes =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- 1a. Without the GUC, RLS filters the seeded job out of every read.
SELECT (count(*) = 0) AS ok
FROM operations.ingestion_jobs
\gset
\if :ok
  \echo 'PASS 1a: operations.ingestion_jobs is empty without app.operator (RLS filter)'
\else
  \echo 'FAIL 1a: app read operations.ingestion_jobs without app.operator'
  \set failed true
\endif

-- 1b. Without the GUC, an INSERT is refused by the WITH CHECK policy.
\set ON_ERROR_STOP off
BEGIN;
INSERT INTO operations.ingestion_jobs (id, idempotency_key, dedupe_key, status)
VALUES (
  '00000000-0000-4000-8000-0000002301b1',
  '0023-probe-denied', repeat('e', 64), 'QUEUED');
\set p1b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p1b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1b: job INSERT without app.operator rejected (42501)'
\else
  \echo 'FAIL 1b: job INSERT without app.operator allowed (state=' :p1b_state ')'
  \set failed true
\endif

-- 1c. Without the GUC, an UPDATE cannot see the seeded row.
BEGIN;
UPDATE operations.ingestion_jobs
SET status = 'FAILED'
WHERE id = '00000000-0000-4000-8000-0000002301a1';
\set p1c_state :SQLSTATE
\set p1c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1c_state' = '00000' AND :'p1c_count' = '0') AS ok \gset
\if :ok
  \echo 'PASS 1c: job UPDATE without app.operator changed 0 rows'
\else
  \echo 'FAIL 1c: job UPDATE without app.operator was not denied (state=' :p1c_state ', rows=' :p1c_count ')'
  \set failed true
\endif

-- 1d. Without the GUC, the commit helper refuses before writing anything.
\set ON_ERROR_STOP off
BEGIN;
SELECT operations.commit_report_revision(
  '0023-probe-denied', 'denied', 'denied', ARRAY['0023-synthetic'],
  'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('1', 64));
\set p1d_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p1d_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1d: commit helper without app.operator rejected (42501)'
\else
  \echo 'FAIL 1d: commit helper without app.operator allowed (state=' :p1d_state ')'
  \set failed true
\endif

-- 1e. intelligence.* stays closed to the runtime role (0003 REVOKE ALL).
\set ON_ERROR_STOP off
BEGIN;
SELECT count(*) FROM intelligence.report_revisions;
\set p1e_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p1e_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1e: intelligence.report_revisions still denies direct app reads (42501)'
\else
  \echo 'FAIL 1e: direct app read of intelligence.report_revisions was allowed (state=' :p1e_state ')'
  \set failed true
\endif

-- 2a. With the GUC the seeded job is visible and writable, but the probe
--     rolls back so the fixture survives for the downgrade-guard check.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT (count(*) = 1) AS ok FROM operations.ingestion_jobs \gset
\if :ok
  \echo 'PASS 2a: job visible with app.operator'
\else
  \echo 'FAIL 2a: job hidden even with app.operator'
  \set failed true
\endif
UPDATE operations.ingestion_jobs
SET status = 'FAILED'
WHERE id = '00000000-0000-4000-8000-0000002301a1';
\set p2b_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2b_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2b: job UPDATE with app.operator changed 1 row (rolled back)'
\else
  \echo 'FAIL 2b: job UPDATE with app.operator changed' :p2b_count 'rows'
  \set failed true
\endif

-- 2c. With the GUC an INSERT passes WITH CHECK (rolled back).
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.ingestion_jobs (id, idempotency_key, dedupe_key, status)
VALUES (
  '00000000-0000-4000-8000-0000002301c1',
  '0023-probe-allowed', repeat('f', 64), 'QUEUED');
\set p2c_state :SQLSTATE
\set p2c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2c_state' = '00000' AND :'p2c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2c: job INSERT with app.operator accepted (INSERT 0 1, rolled back)'
\else
  \echo 'FAIL 2c: job INSERT with app.operator was refused (state=' :p2c_state ')'
  \set failed true
\endif

-- 3a. INV-23-2: the same (source_key, digest) returns the same revision id,
--     even when the human-readable fields differ. First call is committed, so
--     the second call exercises the existing-by-digest path in a new
--     transaction (the real retry shape), not a same-transaction cache hit.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT operations.commit_report_revision(
  '0023-probe-report-1', '0023 probe report', 'synthetic probe',
  ARRAY['0023-synthetic'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
  repeat('d', 64)) AS first_id
\gset
COMMIT;

BEGIN;
SET LOCAL app.operator = 'true';
SELECT operations.commit_report_revision(
  '0023-probe-report-1', '0023 probe report retry', 'synthetic probe',
  ARRAY['0023-synthetic'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
  repeat('d', 64)) AS retry_id
\gset
COMMIT;

SELECT (:'first_id' = :'retry_id') AS ok \gset
\if :ok
  \echo 'PASS 3a: repeated (source_key, digest) returned the same revision id'
\else
  \echo 'FAIL 3a: repeated (source_key, digest) created a second revision ('
  :'first_id' 'vs' :'retry_id' ')'
  \set failed true
\endif

-- 3b. A new digest on the same report returns a new revision id.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT operations.commit_report_revision(
  '0023-probe-report-1', '0023 probe report v2', 'synthetic probe',
  ARRAY['0023-synthetic'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
  repeat('0', 64)) AS second_id
\gset
COMMIT;

SELECT (:'second_id' <> :'first_id') AS ok \gset
\if :ok
  \echo 'PASS 3b: a new digest produced a new revision id'
\else
  \echo 'FAIL 3b: a new digest reused the previous revision id'
  \set failed true
\endif

-- 4a. Helper contract: SECURITY DEFINER, owned by the migrator, VOLATILE,
--     pinned search_path, EXECUTE for app and not for PUBLIC.
SELECT (p.prosecdef
        AND p.proowner = 'cyberjab_migrator'::regrole
        AND p.provolatile = 'v'
        AND p.proconfig @> ARRAY['search_path=pg_catalog']::text[]
        AND has_function_privilege('cyberjab_app', p.oid, 'EXECUTE')
        AND NOT EXISTS (
          SELECT 1
          FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
          WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')) AS ok
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'operations' AND p.proname = 'commit_report_revision'
\gset
\if :ok
  \echo 'PASS 4a: commit helper is definer/owner/volatile/search_path/ACL correct'
\else
  \echo 'FAIL 4a: commit helper contract changed'
  \set failed true
\endif

-- 4b. app.operator() contract: invoker SQL, STABLE, pinned search_path, the
--     app role may call it and PUBLIC may not.
SELECT (NOT p.prosecdef
        AND p.proowner = 'cyberjab_migrator'::regrole
        AND p.provolatile = 's'
        AND p.proconfig @> ARRAY['search_path=pg_catalog']::text[]
        AND has_function_privilege('cyberjab_app', p.oid, 'EXECUTE')
        AND NOT EXISTS (
          SELECT 1
          FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
          WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')) AS ok
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'app' AND p.proname = 'operator'
\gset
\if :ok
  \echo 'PASS 4b: app.operator() is invoker/stable/search_path/ACL correct'
\else
  \echo 'FAIL 4b: app.operator() contract changed'
  \set failed true
\endif

-- 5a. All three tables keep enabled+forced RLS and both policies.
-- Scope this probe to the 0023 tables: 0024 adds the budget tables, which have
-- their own probe and deliberately do not grant UPDATE on the ledger.
SELECT bool_and(relrowsecurity AND relforcerowsecurity) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'operations' AND c.relkind = 'r'
  AND c.relname IN ('ingestion_jobs', 'adapter_calls', 'outbox_events')
\gset
\if :ok
  \echo 'PASS 5a: operations tables keep enabled+forced RLS'
\else
  \echo 'FAIL 5a: an operations table lost enabled+forced RLS'
  \set failed true
\endif

SELECT (count(*) = 6
        AND count(*) FILTER (WHERE policyname LIKE '%\_migrator') = 3
        AND count(*) FILTER (WHERE policyname LIKE '%\_operator') = 3) AS ok
FROM pg_policies
WHERE schemaname = 'operations'
  AND tablename IN ('ingestion_jobs', 'adapter_calls', 'outbox_events')
\gset
\if :ok
  \echo 'PASS 5b: three migrator and three operator policies are present'
\else
  \echo 'FAIL 5b: the operations policy set changed'
  \set failed true
\endif

-- 5c. The drain partial index exists.
SELECT (count(*) = 1) AS ok
FROM pg_indexes
WHERE schemaname = 'operations'
  AND indexname = 'ix_outbox_events_pending'
  AND indexdef LIKE '%WHERE%'
\gset
\if :ok
  \echo 'PASS 5c: ix_outbox_events_pending is a partial index'
\else
  \echo 'FAIL 5c: ix_outbox_events_pending is missing or not partial'
  \set failed true
\endif

-- 6a. Least privilege: app may use the schema and SELECT/INSERT/UPDATE the
--     tables, but never DELETE or CREATE.
SELECT (has_schema_privilege('cyberjab_app', 'operations', 'USAGE')
        AND NOT has_schema_privilege('cyberjab_app', 'operations', 'CREATE')
        AND bool_and(
          has_table_privilege('cyberjab_app', format('operations.%I', c.relname), 'SELECT')
          AND has_table_privilege('cyberjab_app', format('operations.%I', c.relname), 'INSERT')
          AND has_table_privilege('cyberjab_app', format('operations.%I', c.relname), 'UPDATE')
          AND NOT has_table_privilege('cyberjab_app', format('operations.%I', c.relname), 'DELETE')))
       AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'operations' AND c.relkind = 'r'
  AND c.relname IN ('ingestion_jobs', 'adapter_calls', 'outbox_events')
\gset
\if :ok
  \echo 'PASS 6a: app keeps USAGE + SELECT/INSERT/UPDATE and no DELETE/CREATE'
\else
  \echo 'FAIL 6a: operations grants changed'
  \set failed true
\endif

-- 6b. intelligence.* grants were not widened (0003 REVOKE ALL).
SELECT (NOT has_table_privilege('cyberjab_app', 'intelligence.reports', 'SELECT')
        AND NOT has_table_privilege('cyberjab_app', 'intelligence.report_revisions', 'SELECT')
        AND NOT has_table_privilege('cyberjab_app', 'intelligence.source_refs', 'SELECT')
        AND NOT has_table_privilege('cyberjab_app', 'intelligence.reports', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'intelligence.report_revisions', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'intelligence.source_refs', 'INSERT')) AS ok
\gset
\if :ok
  \echo 'PASS 6b: intelligence.* is still REVOKE ALL for the runtime role'
\else
  \echo 'FAIL 6b: an intelligence.* grant was widened for the runtime role'
  \set failed true
\endif

-- 7. The negative probes are not vacuous: with the GUC the seeded row is
--    visible, still QUEUED, and the denied UPDATE left it untouched.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT (count(*) = 1) AS ok
FROM operations.ingestion_jobs
WHERE id = '00000000-0000-4000-8000-0000002301a1'
  AND status = 'QUEUED'
\gset
ROLLBACK;
\if :ok
  \echo 'PASS 7: the hidden row exists and the denied UPDATE left it untouched'
\else
  \echo 'FAIL 7: the seeded row is missing or was mutated'
  \set failed true
\endif

\if :failed
  DO $$ BEGIN RAISE EXCEPTION '0023 operator-scope checks FAILED'; END $$;
\else
  \echo 'ALL 0023 OPERATOR-SCOPE CHECKS PASSED'
\endif
