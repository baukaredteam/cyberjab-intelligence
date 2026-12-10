-- Non-vacuity probes for migration 0042 (run as cyberjab_app, never migrator).
--
-- Proves the revision-level tenant projection: a tenant sees only its own
-- revision of a shared report, foreign reports and forged scopes return zero
-- rows, feed revisions need no relevance.matches row, operator/legacy revisions
-- keep the M7 report-level gate, and the 1-argument wrapper still serves M7.
--
-- Fixtures: 0042_tenant_report_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0042_tenant_report_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0042 projection: role, schema, grants and definer =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regprocedure('intelligence.authorized_latest_report(uuid)') IS NOT NULL
  AND to_regprocedure(
        'intelligence.authorized_latest_report(uuid,uuid[])') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: both projection signatures exist'
\else
  \echo 'FAIL schema: a projection signature is missing'
  \set failed true
\endif

SELECT (
  has_function_privilege(
    'cyberjab_app', 'intelligence.authorized_latest_report(uuid)', 'EXECUTE')
  AND has_function_privilege(
    'cyberjab_app',
    'intelligence.authorized_latest_report(uuid,uuid[])', 'EXECUTE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: the runtime executes both signatures'
\else
  \echo 'FAIL grants: the runtime cannot execute a signature'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM pg_proc p
   JOIN pg_namespace n ON n.oid = p.pronamespace
   JOIN LATERAL aclexplode(
     coalesce(p.proacl, acldefault('f', p.proowner))) a ON true
   WHERE n.nspname = 'intelligence'
     AND p.proname = 'authorized_latest_report'
     AND a.grantee = 0 AND a.privilege_type = 'EXECUTE') = 0
) AS ok \gset
\if :ok
  \echo 'PASS acl: PUBLIC keeps no EXECUTE on either signature'
\else
  \echo 'FAIL acl: PUBLIC still has EXECUTE on a projection signature'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM pg_proc p
   JOIN pg_namespace n ON n.oid = p.pronamespace
   WHERE n.nspname = 'intelligence'
     AND p.proname = 'authorized_latest_report'
     AND p.prosecdef
     AND p.proretset
     AND EXISTS (
       SELECT 1 FROM unnest(p.proconfig) c
       WHERE c LIKE 'search_path=%' AND c LIKE '%intel%')
     AND (SELECT count(*) FROM information_schema.parameters ip
          WHERE ip.specific_schema = 'intelligence'
            AND ip.specific_name = p.proname || '_' || p.oid
            AND ip.parameter_mode = 'OUT') = 10) = 2
) AS ok \gset
\if :ok
  \echo 'PASS definer: both are SECURITY DEFINER, scoped and ten-columned'
\else
  \echo 'FAIL definer: definer, search_path, set or column count diverges'
  \set failed true
\endif

SELECT (
  (SELECT indexdef FROM pg_indexes
   WHERE schemaname = 'intel'
     AND indexname = 'ix_intel_link_report_digest_status')
  LIKE '%(report_id, report_digest, status)%'
) AS ok \gset
\if :ok
  \echo 'PASS index: the LINKED lookup index covers (report_id, report_digest, status)'
\else
  \echo 'FAIL index: ix_intel_link_report_digest_status is missing or misplaced'
  \set failed true
\endif

\echo '== 0042 projection: each tenant sees only its own revision =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000042a00', true);

SELECT (count(*) = 1
        AND bool_and(content_digest = repeat('a', 64))
        AND bool_and(revision_no = 1)) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042101',
  '{00000000-0000-4000-8000-000000042a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS shared: tenant A sees only its own digest and revision 1'
\else
  \echo 'FAIL shared: tenant A projection is wrong'
  \set failed true
\endif

SELECT (count(*) = 1
        AND bool_and(content_digest = repeat('c', 64))
        AND bool_and(revision_no = 2)) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042102',
  '{00000000-0000-4000-8000-000000042a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS anomaly: tenant A sees its revision 2 when B fetched first'
\else
  \echo 'FAIL anomaly: tenant A projection is wrong'
  \set failed true
\endif

SELECT (count(*) = 1
        AND bool_and(content_digest = repeat('e', 64))) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042103',
  '{00000000-0000-4000-8000-000000042a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS legacy: A reads the operator revision through the match gate'
\else
  \echo 'FAIL legacy: A lost the operator revision'
  \set failed true
\endif

SELECT (count(*) = 1
        AND bool_and(content_digest = repeat('a', 64))) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042101')
\gset
\if :ok
  \echo 'PASS wrapper: the 1-argument M7 call returns tenant A own digest'
\else
  \echo 'FAIL wrapper: the 1-argument M7 call diverges'
  \set failed true
\endif

ROLLBACK;

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000042b00', true);

SELECT (count(*) = 1
        AND bool_and(content_digest = repeat('b', 64))
        AND bool_and(revision_no = 2)) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042101',
  '{00000000-0000-4000-8000-000000042b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS shared: tenant B sees only its own digest and revision 2'
\else
  \echo 'FAIL shared: tenant B projection is wrong'
  \set failed true
\endif

SELECT (count(*) = 1
        AND bool_and(content_digest = repeat('d', 64))
        AND bool_and(revision_no = 1)) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042102',
  '{00000000-0000-4000-8000-000000042b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS anomaly: tenant B sees its revision 1 when it fetched first'
\else
  \echo 'FAIL anomaly: tenant B projection is wrong'
  \set failed true
\endif

SELECT (count(*) = 1
        AND bool_and(content_digest = repeat('f', 64))) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042104',
  '{00000000-0000-4000-8000-000000042b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS foreign: tenant B reads its own foreign report'
\else
  \echo 'FAIL foreign: tenant B lost its own report'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042103',
  '{00000000-0000-4000-8000-000000042b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS legacy: B cannot read a match-gated revision of tenant A'
\else
  \echo 'FAIL legacy: the match gate leaked to tenant B'
  \set failed true
\endif

ROLLBACK;

\echo '== 0042 projection: foreign report, forged and empty scopes =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000042a00', true);

SELECT (count(*) = 0) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042104',
  '{00000000-0000-4000-8000-000000042a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS foreign: tenant A gets zero rows for tenant B report'
\else
  \echo 'FAIL foreign: tenant A read tenant B report'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042104',
  '{00000000-0000-4000-8000-000000042b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS forged scope: a caller-supplied tenant B id cannot widen scope'
\else
  \echo 'FAIL forged scope: the argument widened the server scope'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042101', NULL::uuid[])
\gset
\if :ok
  \echo 'PASS null scope: a null customer list returns zero rows'
\else
  \echo 'FAIL null scope: a null customer list returned a row'
  \set failed true
\endif

SELECT set_config('app.customer_ids', '', true);

SELECT (count(*) = 0) AS ok
FROM intelligence.authorized_latest_report(
  '00000000-0000-4000-8000-000000042101',
  '{00000000-0000-4000-8000-000000042a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS empty server scope: fail-closed with zero rows'
\else
  \echo 'FAIL empty server scope: the projection leaked without a scope'
  \set failed true
\endif

ROLLBACK;

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0042 TENANT REPORT CHECKS FAILED'; END $$;
\else
  \echo 'ALL 0042 TENANT REPORT CHECKS PASSED'
\endif
