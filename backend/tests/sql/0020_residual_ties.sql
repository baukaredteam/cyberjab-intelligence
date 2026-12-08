-- Non-vacuity probes for migration 0020 (run as cyberjab_app, never migrator).
--
-- On 0019 the negative probes below succeed and the positive controls also
-- succeed, which is the hole. On 0020 every negative fails with SQLSTATE 42501
-- while the controls still succeed, so the refusal is the new ownership check,
-- not "everything is forbidden". Every probe runs inside a transaction that is
-- rolled back, so no data is written and immutable rows are never touched.
--
-- Fixtures: 0018_pointer_ties_seed.sql then 0020_residual_ties_seed.sql.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0020_residual_ties.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0020 residual tie probes: approvals (S1) =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- 0026 adds approver_id = app.current_user_id() and the author audit check.
-- The legal 1d/1e/1f controls therefore need a session-level reviewer GUC; the
-- three author events come from 0026_self_approval_seed.sql. On 0019/0020 this
-- setting is inert, so the older probe remains meaningful.
SET app.user_id = '00000000-0000-4000-8000-0000000195a1';

-- Expectations:
--   tenant A = ...0180a1, tenant B = ...0180b1
--   profile_rev_a = ...0185a1 (rev 1, digest repeat('p',64))
--   pir_rev_a = ...0186a1 (rev 1, digest repeat('r',64))
--   pir_rev_b = ...0186b1 (rev 1, digest repeat('s',64))
--   inventory_rev_a = ...0187a1 (rev 1, digest repeat('t',64))
--   approver_a = ...0195a1

-- 1a. entity_type 'pir' naming the profile revision of the same tenant: the
--     0012 policy accepted it and _states() marked the profile revision active.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000196a1',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000185a1', 1, repeat('p', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  'probe 0020 wrong entity type', 'probe-0020-1a');
\set p1a_state :SQLSTATE
ROLLBACK;
SELECT (:'p1a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1a: approval naming another entity type rejected (42501)'
\else
  \echo 'FAIL 1a: approval naming another entity type allowed (state=' :p1a_state ')'
  \set failed true
\endif

-- 1b. Correct entity type, revision of another tenant. Widen the scope to A,B
-- so the tenant-B author audit is visible and 0026's author check passes; only
-- the 0020 tenant check may refuse this row.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1,00000000-0000-4000-8000-0000000180b1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000196a2',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186b1', 1, repeat('s', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  'probe 0020 cross-tenant revision', 'probe-0020-1b');
\set p1b_state :SQLSTATE
ROLLBACK;
SELECT (:'p1b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1b: approval naming another tenant''s revision rejected (42501)'
\else
  \echo 'FAIL 1b: approval naming another tenant''s revision allowed (state=' :p1b_state ')'
  \set failed true
\endif

-- 1c. Correct revision and tenant, forged content digest. The approval row's
--     digest is what later readers surface, so it must equal the revision's.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000196a3',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('9', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  'probe 0020 forged digest', 'probe-0020-1c');
\set p1c_state :SQLSTATE
ROLLBACK;
SELECT (:'p1c_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1c: approval with a forged content digest rejected (42501)'
\else
  \echo 'FAIL 1c: approval with a forged content digest allowed (state=' :p1c_state ')'
  \set failed true
\endif

-- 1d. Control: the legal approve() shape for PIR.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000196a4',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  'probe 0020 legal pir', 'probe-0020-1d');
\set p1d_ok :ERROR
\set p1d_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1d_ok' = 'false' AND :'p1d_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1d: legal PIR approval accepted (INSERT 0 1)'
\else
  \echo 'FAIL 1d: legal PIR approval was not accepted'
  \set failed true
\endif

-- 1e. Control: the legal approve() shape for the profile.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000196a5',
  '00000000-0000-4000-8000-0000000180a1', 'profile',
  '00000000-0000-4000-8000-0000000185a1', 1, repeat('p', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  'probe 0020 legal profile', 'probe-0020-1e');
\set p1e_ok :ERROR
\set p1e_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1e_ok' = 'false' AND :'p1e_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1e: legal profile approval accepted (INSERT 0 1)'
\else
  \echo 'FAIL 1e: legal profile approval was not accepted'
  \set failed true
\endif

-- 1f. Control: the legal approve() shape for inventory.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000196a6',
  '00000000-0000-4000-8000-0000000180a1', 'inventory',
  '00000000-0000-4000-8000-0000000187a1', 1, repeat('t', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195a1',
  'probe 0020 legal inventory', 'probe-0020-1f');
\set p1f_ok :ERROR
\set p1f_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1f_ok' = 'false' AND :'p1f_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1f: legal inventory approval accepted (INSERT 0 1)'
\else
  \echo 'FAIL 1f: legal inventory approval was not accepted'
  \set failed true
\endif

-- 2a. A reason on a legacy chain whose revision says tenant A but whose match
--     belongs to tenant B. 0016 checked only mr.customer_id, so it passed and
--     the detail view showed the reason under a foreign match's revision.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_reasons (
  id, match_revision_id, factor, state, evidence_field, evidence_value, explanation)
VALUES (
  '00000000-0000-4000-8000-0000000197a1',
  '00000000-0000-4000-8000-0000000184c1', 'sector', 'HIT', 'sector',
  'aviation', 'probe 0020 mismatched reason chain');
\set p2a_state :SQLSTATE
ROLLBACK;
SELECT (:'p2a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2a: reason on a mismatched revision/match chain rejected (42501)'
\else
  \echo 'FAIL 2a: reason on a mismatched revision/match chain allowed (state=' :p2a_state ')'
  \set failed true
\endif

-- 2b. Control: a reason on a consistent revision of tenant A still inserts; the
--     reassess path creates exactly this shape for the revision it just wrote.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_reasons (
  id, match_revision_id, factor, state, evidence_field, evidence_value, explanation)
VALUES (
  '00000000-0000-4000-8000-0000000197a2',
  '00000000-0000-4000-8000-0000000184a1', 'sector', 'HIT', 'sector',
  'aviation', 'probe 0020 consistent reason');
\set p2b_ok :ERROR
\set p2b_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2b_ok' = 'false' AND :'p2b_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2b: consistent reason accepted (INSERT 0 1)'
\else
  \echo 'FAIL 2b: consistent reason was not accepted'
  \set failed true
\endif

-- 2c. Control: the tenant filter still refuses another tenant's revision, so a
--     refusal above is not "every reason is forbidden".
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_reasons (
  id, match_revision_id, factor, state, evidence_field, evidence_value, explanation)
VALUES (
  '00000000-0000-4000-8000-0000000197a3',
  '00000000-0000-4000-8000-0000000184b1', 'sector', 'HIT', 'sector',
  'aviation', 'probe 0020 cross-tenant reason');
\set p2c_state :SQLSTATE
ROLLBACK;
SELECT (:'p2c_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2c: another tenant''s reason rejected (42501)'
\else
  \echo 'FAIL 2c: another tenant''s reason allowed (state=' :p2c_state ')'
  \set failed true
\endif

-- 3a. Pointer to another hypothesis's revision of the same tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET current_revision_id = '00000000-0000-4000-8000-000000018aa2'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3a_state :SQLSTATE
ROLLBACK;
SELECT (:'p3a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 3a: hypothesis pointer to another hypothesis rejected (42501)'
\else
  \echo 'FAIL 3a: hypothesis pointer to another hypothesis allowed (state=' :p3a_state ')'
  \set failed true
\endif

-- 3b. Pointer to a revision of another tenant: the deferred FK accepts the id,
--     the policy must not.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET current_revision_id = '00000000-0000-4000-8000-000000018ab1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3b_state :SQLSTATE
ROLLBACK;
SELECT (:'p3b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 3b: hypothesis pointer to another tenant rejected (42501)'
\else
  \echo 'FAIL 3b: hypothesis pointer to another tenant allowed (state=' :p3b_state ')'
  \set failed true
\endif

-- 3c. Control: the legal analysis.start shape, the hypothesis's own revision.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET current_revision_id = '00000000-0000-4000-8000-000000018aa1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3c_ok :ERROR
\set p3c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p3c_ok' = 'false' AND :'p3c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 3c: hypothesis own revision accepted (UPDATE 1)'
\else
  \echo 'FAIL 3c: hypothesis own revision was not accepted'
  \set failed true
\endif

-- 3d. Control: a status-only update with the pointer still NULL, which is the
--     review path and the test-suite reset path.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET status = 'UNDER_REVIEW'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3d_ok :ERROR
\set p3d_count :ROW_COUNT
ROLLBACK;
SELECT (:'p3d_ok' = 'false' AND :'p3d_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 3d: status-only update with a NULL pointer accepted (UPDATE 1)'
\else
  \echo 'FAIL 3d: status-only update with a NULL pointer was not accepted'
  \set failed true
\endif

-- 4a. Product pointer to another product's revision of the same tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-000000018ca2'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p4a_state :SQLSTATE
ROLLBACK;
SELECT (:'p4a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4a: product pointer to another product rejected (42501)'
\else
  \echo 'FAIL 4a: product pointer to another product allowed (state=' :p4a_state ')'
  \set failed true
\endif

-- 4b. Product pointer to a revision of another tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-000000018cb1'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p4b_state :SQLSTATE
ROLLBACK;
SELECT (:'p4b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4b: product pointer to another tenant rejected (42501)'
\else
  \echo 'FAIL 4b: product pointer to another tenant allowed (state=' :p4b_state ')'
  \set failed true
\endif

-- 4c. Control: the legal products.draft shape, the product's own revision.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-000000018ca1'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p4c_ok :ERROR
\set p4c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p4c_ok' = 'false' AND :'p4c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 4c: product own revision accepted (UPDATE 1)'
\else
  \echo 'FAIL 4c: product own revision was not accepted'
  \set failed true
\endif

-- 5. RLS stays enabled and forced on all four tables, and the four replaced
--    policies are the ones installed.
SELECT bool_and(relrowsecurity AND relforcerowsecurity) AS ok
FROM pg_class
WHERE oid IN (
  'customers.revision_approvals'::regclass,
  'relevance.match_reasons'::regclass,
  'analysis.hypotheses'::regclass,
  'products.products'::regclass)
\gset
\if :ok
  \echo 'PASS 5a: all four tables keep enabled+forced RLS'
\else
  \echo 'FAIL 5a: a table lost enabled+forced RLS'
  \set failed true
\endif

SELECT count(*) = 4 AS ok
FROM pg_policies
WHERE (schemaname = 'customers' AND tablename = 'revision_approvals'
       AND policyname = 'revision_approvals_insert')
   OR (schemaname = 'relevance' AND tablename = 'match_reasons'
       AND policyname = 'match_reasons_insert')
   OR (schemaname = 'analysis' AND tablename = 'hypotheses'
       AND policyname = 'hypotheses_update')
   OR (schemaname = 'products' AND tablename = 'products'
       AND policyname = 'products_update')
\gset
\if :ok
  \echo 'PASS 5b: the four replacement policies are present'
\else
  \echo 'FAIL 5b: a replacement policy is missing'
  \set failed true
\endif

-- 6. Least privilege is unchanged: insert-only history, no UPDATE/DELETE on
--    approvals or reasons, and the 0019 definer helper is still in place.
SELECT (has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'INSERT')
        AND has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'SELECT')
        AND NOT has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'customers.revision_approvals', 'DELETE')
        AND has_table_privilege('cyberjab_app', 'relevance.match_reasons', 'INSERT')
        AND has_table_privilege('cyberjab_app', 'relevance.match_reasons', 'SELECT')
        AND NOT has_table_privilege('cyberjab_app', 'relevance.match_reasons', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'relevance.match_reasons', 'DELETE'))
       AS ok
\gset
\if :ok
  \echo 'PASS 6a: approval and reason grants stay insert-only'
\else
  \echo 'FAIL 6a: approval or reason grants changed'
  \set failed true
\endif

SELECT (p.prosecdef AND p.proowner = 'cyberjab_migrator'::regrole) AS ok
FROM pg_proc p
WHERE p.oid = 'intelligence.report_revision_belongs_to_report(uuid,uuid)'::regprocedure
\gset
\if :ok
  \echo 'PASS 6b: the 0019 provenance helper is still a migrator-owned definer'
\else
  \echo 'FAIL 6b: the 0019 provenance helper is missing or changed'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0020 residual-tie checks FAILED'; END $$;
\else
  \echo 'ALL 0020 RESIDUAL-TIE CHECKS PASSED'
\endif
