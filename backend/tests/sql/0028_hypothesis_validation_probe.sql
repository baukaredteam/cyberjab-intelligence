-- Non-vacuity probes for migration 0028 (run as cyberjab_app, never migrator).
--
-- Covers INV-M4-08 (exactly six hypothesis states, NOT_OBSERVED separate from
-- REJECTED, status vs validation_outcome), INV-M4-11 (append-only observations
-- and outcomes, forced RLS, definer-only reads), §4 #14 (a negative outcome
-- does not become rejection) and §4 #18 (composite tenant ties; a cross-tenant
-- revision/observation link is refused). Every write is rolled back.
--
-- Fixtures: 0028_hypothesis_validation_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0028_hypothesis_validation_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0028 validation lifecycle: role, tables, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('analysis.observations') IS NOT NULL
  AND to_regclass('analysis.validation_outcomes') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: observations and validation_outcomes exist'
\else
  \echo 'FAIL schema: a 0028 table is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'analysis.observations', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'analysis.observations', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'analysis.observations', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'analysis.observations', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'analysis.validation_outcomes', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'analysis.validation_outcomes', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'analysis.validation_outcomes', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'analysis.validation_outcomes', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: observations and outcomes are INSERT-only for cyberjab_app'
\else
  \echo 'FAIL grants: a 0028 table is not INSERT-only'
  \set failed true
\endif

SELECT (count(*) = 2 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE (n.nspname, c.relname) IN (
  ('analysis', 'observations'),
  ('analysis', 'validation_outcomes'))
\gset
\if :ok
  \echo 'PASS rls: both 0028 tables force row security'
\else
  \echo 'FAIL rls: a 0028 table does not force row security'
  \set failed true
\endif

SELECT (count(*) = 3) AS ok
FROM pg_constraint
WHERE conname IN (
  'fk_outcomes_revision_customer',
  'fk_outcomes_observation_customer',
  'fk_outcomes_observation_revision')
  AND contype = 'f'
\gset
\if :ok
  \echo 'PASS tenant: outcome composite FKs are present'
\else
  \echo 'FAIL tenant: a composite tenant FK is missing'
  \set failed true
\endif

\echo '== 0028 six-state CHECK (INV-M4-08) =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000280a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
UPDATE analysis.hypotheses
SET status = 'OBSERVATION_SUPPORTED'
WHERE id = '00000000-0000-4000-8000-0000000287a1';
\set p1_ok :ERROR
\set p1_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1_ok' = 'false' AND :'p1_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS state: OBSERVATION_SUPPORTED is accepted'
\else
  \echo 'FAIL state: OBSERVATION_SUPPORTED was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000280a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
UPDATE analysis.hypotheses
SET status = 'INSUFFICIENT_DATA'
WHERE id = '00000000-0000-4000-8000-0000000287a1';
\set p2_ok :ERROR
\set p2_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2_ok' = 'false' AND :'p2_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS state: INSUFFICIENT_DATA is accepted'
\else
  \echo 'FAIL state: INSUFFICIENT_DATA was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000280a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
UPDATE analysis.hypotheses
SET status = 'WITHDRAWN'
WHERE id = '00000000-0000-4000-8000-0000000287a1';
\set p3_state :SQLSTATE
ROLLBACK;
SELECT (:'p3_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS state: a seventh state is rejected (23514)'
\else
  \echo 'FAIL state: a seventh state was accepted (state=' :p3_state ')'
  \set failed true
\endif

SELECT (
  count(*) = 2
  AND bool_and(
    (column_name = 'status' AND is_nullable = 'NO')
    OR (column_name = 'validation_outcome' AND is_nullable = 'YES')
  )
) AS ok
FROM information_schema.columns
WHERE table_schema = 'analysis'
  AND table_name = 'hypotheses'
  AND column_name IN ('status', 'validation_outcome')
\gset
\if :ok
  \echo 'PASS state: status and validation_outcome are separate nullable-aware columns'
\else
  \echo 'FAIL state: the two columns are not separate'
  \set failed true
\endif

\echo '== 0028 observation: append-only and tenant tie =='

BEGIN;
SELECT set_config(
  'app.customer_ids',
  '00000000-0000-4000-8000-0000000280a1,00000000-0000-4000-8000-0000000280b1',
  true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
INSERT INTO analysis.observations (
  id, hypothesis_revision_id, customer_id, claim_id, scope, period_start,
  period_end, method, result, limitations, verifier_id)
VALUES (
  '00000000-0000-4000-8000-000000028bb1',
  '00000000-0000-4000-8000-0000000288a1',
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-000000028ac1',
  'tenant A endpoint fleet', DATE '2026-12-01', DATE '2026-12-05',
  'synthetic log review', 'OBSERVED', 'bounded to the period',
  '00000000-0000-4000-8000-0000000282a1');
\set p4_ok :ERROR
\set p4_count :ROW_COUNT
ROLLBACK;
SELECT (:'p4_ok' = 'false' AND :'p4_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS observation: a valid tenant-A observation is accepted'
\else
  \echo 'FAIL observation: a valid observation was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids',
  '00000000-0000-4000-8000-0000000280a1,00000000-0000-4000-8000-0000000280b1',
  true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
INSERT INTO analysis.observations (
  id, hypothesis_revision_id, customer_id, scope, period_start, period_end,
  method, result, verifier_id)
VALUES (
  '00000000-0000-4000-8000-000000028bb2',
  '00000000-0000-4000-8000-0000000288b1',
  '00000000-0000-4000-8000-0000000280a1',
  'cross tenant probe', DATE '2026-12-01', DATE '2026-12-05',
  'synthetic log review', 'OBSERVED',
  '00000000-0000-4000-8000-0000000282a1');
\set p5_state :SQLSTATE
ROLLBACK;
SELECT (:'p5_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS tenant: customer A cannot observe a tenant-B revision (42501)'
\else
  \echo 'FAIL tenant: a cross-tenant observation was accepted (state=' :p5_state ')'
  \set failed true
\endif

BEGIN;
SELECT count(*) FROM analysis.observations;
\set p6_state :SQLSTATE
ROLLBACK;
SELECT (:'p6_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on observations is rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on observations was allowed (state=' :p6_state ')'
  \set failed true
\endif

BEGIN;
UPDATE analysis.observations SET method = 'mutated'
WHERE id = '00000000-0000-4000-8000-000000028ba1';
\set p7_state :SQLSTATE
ROLLBACK;
SELECT (:'p7_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on observations is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on observations was allowed (state=' :p7_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM analysis.observations
WHERE id = '00000000-0000-4000-8000-000000028ba1';
\set p8_state :SQLSTATE
ROLLBACK;
SELECT (:'p8_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on observations is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on observations was allowed (state=' :p8_state ')'
  \set failed true
\endif

SELECT (
  count(*) = 1
  AND bool_and(hypothesis_revision_id = '00000000-0000-4000-8000-0000000288a1'::uuid)
  AND bool_and(customer_id = '00000000-0000-4000-8000-0000000280a1'::uuid)
  AND bool_and(result = 'OBSERVED')
) AS ok
FROM analysis.observation_facts('00000000-0000-4000-8000-000000028ba1')
\gset
\if :ok
  \echo 'PASS definer: observation_facts exposes the bound observation'
\else
  \echo 'FAIL definer: observation_facts did not return the bound observation'
  \set failed true
\endif

\echo '== 0028 validation outcomes: append-only and binding =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000280a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
INSERT INTO analysis.validation_outcomes (
  id, hypothesis_revision_id, customer_id, observation_id, outcome,
  rationale, recorded_by)
VALUES (
  '00000000-0000-4000-8000-000000028ca1',
  '00000000-0000-4000-8000-0000000288a1',
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-000000028ba1',
  'OBSERVED', 'synthetic observed outcome',
  '00000000-0000-4000-8000-0000000282a1');
\set p9_ok :ERROR
\set p9_count :ROW_COUNT
ROLLBACK;
SELECT (:'p9_ok' = 'false' AND :'p9_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS outcome: a bound OBSERVED outcome is accepted'
\else
  \echo 'FAIL outcome: a bound OBSERVED outcome was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000280a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
INSERT INTO analysis.validation_outcomes (
  id, hypothesis_revision_id, customer_id, observation_id, outcome,
  rationale, recorded_by)
VALUES (
  '00000000-0000-4000-8000-000000028ca2',
  '00000000-0000-4000-8000-0000000288a1',
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-000000028ba1',
  'REJECTED', 'not a legal outcome',
  '00000000-0000-4000-8000-0000000282a1');
\set p10_state :SQLSTATE
ROLLBACK;
SELECT (:'p10_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS outcome: REJECTED is not a validation outcome (23514)'
\else
  \echo 'FAIL outcome: an invalid outcome was accepted (state=' :p10_state ')'
  \set failed true
\endif

-- An observation from tenant B must not be cited by a tenant-A outcome even
-- when the caller can see both tenants. The composite FK is the barrier.
BEGIN;
SELECT set_config(
  'app.customer_ids',
  '00000000-0000-4000-8000-0000000280a1,00000000-0000-4000-8000-0000000280b1',
  true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000282a1', true);
INSERT INTO analysis.observations (
  id, hypothesis_revision_id, customer_id, scope, period_start, period_end,
  method, result, verifier_id)
VALUES (
  '00000000-0000-4000-8000-000000028bb3',
  '00000000-0000-4000-8000-0000000288b1',
  '00000000-0000-4000-8000-0000000280b1',
  'tenant B observation', DATE '2026-12-01', DATE '2026-12-05',
  'synthetic log review', 'OBSERVED',
  '00000000-0000-4000-8000-0000000282a1');
INSERT INTO analysis.validation_outcomes (
  id, hypothesis_revision_id, customer_id, observation_id, outcome,
  rationale, recorded_by)
VALUES (
  '00000000-0000-4000-8000-000000028ca3',
  '00000000-0000-4000-8000-0000000288a1',
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-000000028bb3',
  'OBSERVED', 'cross tenant observation',
  '00000000-0000-4000-8000-0000000282a1');
\set p11_state :SQLSTATE
ROLLBACK;
SELECT (:'p11_state' = '23503') AS ok \gset
\if :ok
  \echo 'PASS tenant: an outcome cannot cite another tenant observation (23503)'
\else
  \echo 'FAIL tenant: a cross-tenant observation link was accepted (state=' :p11_state ')'
  \set failed true
\endif

BEGIN;
SELECT count(*) FROM analysis.validation_outcomes;
\set p12_state :SQLSTATE
ROLLBACK;
SELECT (:'p12_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on validation_outcomes is rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on validation_outcomes was allowed (state=' :p12_state ')'
  \set failed true
\endif

BEGIN;
UPDATE analysis.validation_outcomes SET rationale = 'mutated'
WHERE id = '00000000-0000-4000-8000-000000028ca1';
\set p13_state :SQLSTATE
ROLLBACK;
SELECT (:'p13_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on validation_outcomes is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on validation_outcomes was allowed (state=' :p13_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM analysis.validation_outcomes
WHERE id = '00000000-0000-4000-8000-000000028ca1';
\set p14_state :SQLSTATE
ROLLBACK;
SELECT (:'p14_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on validation_outcomes is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on validation_outcomes was allowed (state=' :p14_state ')'
  \set failed true
\endif

\echo '== 0028 no STIX/TAXII surface and no numeric score column =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'analysis'
  AND table_name IN ('observations', 'validation_outcomes')
  AND column_name ~ '(stix|taxii|score|average|percent|probability|combined)'
\gset
\if :ok
  \echo 'PASS surface: the 0028 tables carry no STIX/TAXII or score columns'
\else
  \echo 'FAIL surface: the 0028 tables carry a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0028 hypothesis validation checks FAILED'; END $$;
\else
  \echo 'ALL 0028 HYPOTHESIS VALIDATION CHECKS PASSED'
\endif
