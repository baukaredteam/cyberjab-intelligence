-- Non-vacuity probes for migration 0026 (run as cyberjab_app, never migrator).
--
-- On 0025 the self/forged/no-author inserts succeed (the hole). On 0026 they
-- raise 42501, while a legitimate reviewer still inserts APPROVED and REJECTED
-- and the migrator bypass in the seed works. Every write is rolled back.
--
-- Fixtures: 0018_pointer_ties_seed.sql, 0020_residual_ties_seed.sql,
-- 0026_self_approval_seed.sql.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0026_self_approval_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0026 self-approval probes: approvals =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- Legitimate reviewer for the default blocks: the author audit actor is
-- ...0195b1, so ...0195a1 is a different person.
SET app.user_id = '00000000-0000-4000-8000-0000000195a1';

-- 1a/1b. Self APPROVED and self REJECTED must be 42501 on 0026.
SET app.user_id = '00000000-0000-4000-8000-0000000195b1';
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000263a1',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195b1',
  '0026 self approved', 'probe-0026-1a');
\set p1a_state :SQLSTATE
ROLLBACK;
SELECT (:'p1a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1a: self APPROVED rejected (42501)'
\else
  \echo 'FAIL 1a: self APPROVED allowed (state=' :p1a_state ')'
  \set failed true
\endif

BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000263a2',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'REJECTED', '00000000-0000-4000-8000-0000000195b1',
  '0026 self rejected', 'probe-0026-1b');
\set p1b_state :SQLSTATE
ROLLBACK;
SELECT (:'p1b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1b: self REJECTED rejected (42501)'
\else
  \echo 'FAIL 1b: self REJECTED allowed (state=' :p1b_state ')'
  \set failed true
\endif

-- 2a/2b. A different reviewer may insert both decisions (not "everything is
-- forbidden").
SET app.user_id = '00000000-0000-4000-8000-0000000195a1';
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000264a1',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  '0026 legal approved', 'probe-0026-2a');
\set p2a_ok :ERROR
\set p2a_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2a_ok' = 'false' AND :'p2a_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2a: legitimate APPROVED accepted (INSERT 0 1)'
\else
  \echo 'FAIL 2a: legitimate APPROVED refused'
  \set failed true
\endif

BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000264a2',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'REJECTED', '00000000-0000-4000-8000-0000000195a1',
  '0026 legal rejected', 'probe-0026-2b');
\set p2b_ok :ERROR
\set p2b_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2b_ok' = 'false' AND :'p2b_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2b: legitimate REJECTED accepted (INSERT 0 1)'
\else
  \echo 'FAIL 2b: legitimate REJECTED refused'
  \set failed true
\endif

-- 3a/3b. A revision without an author audit row fails closed, both decisions.
-- Use tenant B's profile revision 0185b1, which has no seed author row.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180b1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000265a1',
  '00000000-0000-4000-8000-0000000180b1', 'profile',
  '00000000-0000-4000-8000-0000000185b1', 1, repeat('q', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  '0026 no author approved', 'probe-0026-3a');
\set p3a_state :SQLSTATE
ROLLBACK;
SELECT (:'p3a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 3a: APPROVED without author audit rejected (42501)'
\else
  \echo 'FAIL 3a: APPROVED without author audit allowed (state=' :p3a_state ')'
  \set failed true
\endif

BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180b1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000265a2',
  '00000000-0000-4000-8000-0000000180b1', 'profile',
  '00000000-0000-4000-8000-0000000185b1', 1, repeat('q', 64),
  'REJECTED', '00000000-0000-4000-8000-0000000195a1',
  '0026 no author rejected', 'probe-0026-3b');
\set p3b_state :SQLSTATE
ROLLBACK;
SELECT (:'p3b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 3b: REJECTED without author audit rejected (42501)'
\else
  \echo 'FAIL 3b: REJECTED without author audit allowed (state=' :p3b_state ')'
  \set failed true
\endif

-- 4a. Forged approver_id (GUC user differs from the row).
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000266a1',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195b1',
  '0026 forged approver', 'probe-0026-4a');
\set p4a_state :SQLSTATE
ROLLBACK;
SELECT (:'p4a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4a: forged approver_id rejected (42501)'
\else
  \echo 'FAIL 4a: forged approver_id allowed (state=' :p4a_state ')'
  \set failed true
\endif

-- 4b. No app.user_id at all: current_user_id() is NULL, so the insert fails.
RESET app.user_id;
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000266a2',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  '0026 no guc', 'probe-0026-4b');
\set p4b_state :SQLSTATE
ROLLBACK;
SELECT (:'p4b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4b: missing app.user_id rejected (42501)'
\else
  \echo 'FAIL 4b: missing app.user_id allowed (state=' :p4b_state ')'
  \set failed true
\endif

-- 6. Schema contract: the policy names the GUC and audit source, the policy
-- set is still 0012/0020-based (migrator+scope+insert), grants are unchanged.
SELECT (with_check LIKE '%app.current_user_id()%'
        AND with_check LIKE '%governance.audit_events%'
        AND with_check LIKE '%PROFILE_IMPORT_COMMIT%'
        AND with_check LIKE '%PROFILE_FORM_COMMIT%'
        AND with_check LIKE '%PIR_COMMIT%'
        AND with_check LIKE '%INVENTORY_COMMIT%') AS ok
FROM pg_policies
WHERE schemaname = 'customers'
  AND tablename = 'revision_approvals'
  AND policyname = 'revision_approvals_insert'
\gset
\if :ok
  \echo 'PASS 6a: revision_approvals_insert carries the author guard and actions'
\else
  \echo 'FAIL 6a: revision_approvals_insert definition changed'
  \set failed true
\endif

SELECT (count(*) = 3
        AND count(*) FILTER (WHERE policyname = 'revision_approvals_migrator') = 1
        AND count(*) FILTER (WHERE policyname = 'revision_approvals_scope') = 1
        AND count(*) FILTER (WHERE policyname = 'revision_approvals_insert') = 1) AS ok
FROM pg_policies
WHERE schemaname = 'customers' AND tablename = 'revision_approvals'
\gset
\if :ok
  \echo 'PASS 6b: the approval policy set is unchanged except the insert guard'
\else
  \echo 'FAIL 6b: the approval policy set changed'
  \set failed true
\endif

SELECT (has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'SELECT')
        AND has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'DELETE')
        AND relrowsecurity AND relforcerowsecurity) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'customers' AND c.relname = 'revision_approvals'
\gset
\if :ok
  \echo 'PASS 6c: approval grants and forced RLS are unchanged'
\else
  \echo 'FAIL 6c: approval grants or RLS changed'
  \set failed true
\endif

\if :failed
  -- ON_ERROR_STOP is off for the expected 42501 blocks; turn it back on so a
  -- failed check is a non-zero exit (the ticket pins exit 3 on 0025).
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0026 self-approval checks FAILED'; END $$;
\else
  \echo 'ALL 0026 SELF-APPROVAL CHECKS PASSED'
\endif
