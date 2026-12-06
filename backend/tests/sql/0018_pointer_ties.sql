-- Non-vacuity probes for migration 0018 (run as cyberjab_app, never migrator).
--
-- On 0017 both negative probes below succeed (UPDATE 1 / INSERT 1), which is
-- the hole. On 0018 they fail with SQLSTATE 42501 while the positive controls
-- still succeed. Every probe runs inside a transaction that is rolled back, so
-- no data is written and immutable revision rows are never touched.
--
-- Usage:
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0018_pointer_ties.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0018 relevance pointer ties: probes as cyberjab_app =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- Expectations:
--   tenant A = 00000000-0000-4000-8000-0000000180a1
--   match_a1 = ...0183a1 (report A1), rev_a1 = ...0184a1
--   match_a2 = ...0183a2 (report A2), rev_a2 = ...0184a2
--   tenant B = ...0180b1, rev_b = ...0184b1
--   report A1 = ...0181a1, report revision A1 = ...0182a1

-- 1a. The hole: a pointer to another match of the same tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184a2'
WHERE id = '00000000-0000-4000-8000-0000000183a1';
\set probe_state :SQLSTATE
\if :ERROR
\else
  \set probe_state NO_ERROR
\endif
ROLLBACK;
SELECT (:'probe_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1a: current_revision_id to another match rejected (42501)'
\else
  \echo 'FAIL 1a: current_revision_id to another match was allowed (state=' :probe_state ')'
  \set failed true
\endif

-- 1b. Control: the same pointer to this match's own revision succeeds.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184a1'
WHERE id = '00000000-0000-4000-8000-0000000183a1';
\set probe_ok :ERROR
\set probe_count :ROW_COUNT
ROLLBACK;
SELECT (:'probe_ok' = 'false' AND :'probe_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1b: current_revision_id to own revision accepted (UPDATE 1)'
\else
  \echo 'FAIL 1b: own current_revision_id was not accepted'
  \set failed true
\endif

-- 1c. Same hole through the effective pointer.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE relevance.matches
SET effective_revision_id = '00000000-0000-4000-8000-0000000184a2'
WHERE id = '00000000-0000-4000-8000-0000000183a1';
\set probe_state :SQLSTATE
\if :ERROR
\else
  \set probe_state NO_ERROR
\endif
ROLLBACK;
SELECT (:'probe_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1c: effective_revision_id to another match rejected (42501)'
\else
  \echo 'FAIL 1c: effective_revision_id to another match was allowed (state=' :probe_state ')'
  \set failed true
\endif

-- 1d. Control: effective pointer to this match's own revision succeeds.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE relevance.matches
SET effective_revision_id = '00000000-0000-4000-8000-0000000184a1'
WHERE id = '00000000-0000-4000-8000-0000000183a1';
\set probe_ok :ERROR
\set probe_count :ROW_COUNT
ROLLBACK;
SELECT (:'probe_ok' = 'false' AND :'probe_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1d: effective_revision_id to own revision accepted (UPDATE 1)'
\else
  \echo 'FAIL 1d: own effective_revision_id was not accepted'
  \set failed true
\endif

-- 2. The second hole: an override pointer to another tenant's revision.
--    The FK check bypasses RLS, so 0016 allowed this.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor, overrides_revision_id)
VALUES (
  gen_random_uuid(),
  '00000000-0000-4000-8000-0000000183a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181a1',
  '00000000-0000-4000-8000-0000000182a1',
  NULL, 900001, 'relevance-v2', 'MATCH',
  'probe 0018 cross-tenant override', '[]'::jsonb, repeat('x', 64),
  'human', '00000000-0000-4000-8000-0000000184b1');
\set probe_state :SQLSTATE
\if :ERROR
\else
  \set probe_state NO_ERROR
\endif
ROLLBACK;
SELECT (:'probe_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2: overrides_revision_id from another tenant rejected (42501)'
\else
  \echo 'FAIL 2: overrides_revision_id from another tenant was allowed (state=' :probe_state ')'
  \set failed true
\endif

-- 3. Same tenant, different match: still the wrong revision to override.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor, overrides_revision_id)
VALUES (
  gen_random_uuid(),
  '00000000-0000-4000-8000-0000000183a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181a1',
  '00000000-0000-4000-8000-0000000182a1',
  NULL, 900002, 'relevance-v2', 'MATCH',
  'probe 0018 same-tenant other match', '[]'::jsonb, repeat('y', 64),
  'human', '00000000-0000-4000-8000-0000000184a2');
\set probe_state :SQLSTATE
\if :ERROR
\else
  \set probe_state NO_ERROR
\endif
ROLLBACK;
SELECT (:'probe_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 3: overrides_revision_id from another match rejected (42501)'
\else
  \echo 'FAIL 3: overrides_revision_id from another match was allowed (state=' :probe_state ')'
  \set failed true
\endif

-- 4. Control: overriding this match's own revision succeeds.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor, overrides_revision_id)
VALUES (
  gen_random_uuid(),
  '00000000-0000-4000-8000-0000000183a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181a1',
  '00000000-0000-4000-8000-0000000182a1',
  NULL, 900003, 'relevance-v2', 'MATCH',
  'probe 0018 own override', '[]'::jsonb, repeat('z', 64),
  'human', '00000000-0000-4000-8000-0000000184a1');
\set probe_ok :ERROR
\set probe_count :ROW_COUNT
ROLLBACK;
SELECT (:'probe_ok' = 'false' AND :'probe_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 4: overrides_revision_id of the same match accepted (INSERT 1)'
\else
  \echo 'FAIL 4: own overrides_revision_id was not accepted'
  \set failed true
\endif

-- 5. Control: an override with no predecessor still inserts (first override).
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor, overrides_revision_id)
VALUES (
  gen_random_uuid(),
  '00000000-0000-4000-8000-0000000183a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181a1',
  '00000000-0000-4000-8000-0000000182a1',
  NULL, 900004, 'relevance-v2', 'MATCH',
  'probe 0018 first override', '[]'::jsonb, repeat('w', 64),
  'human', NULL);
\set probe_ok :ERROR
\set probe_count :ROW_COUNT
ROLLBACK;
SELECT (:'probe_ok' = 'false' AND :'probe_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 5: NULL overrides_revision_id accepted (INSERT 1)'
\else
  \echo 'FAIL 5: NULL overrides_revision_id was not accepted'
  \set failed true
\endif

-- 6. Fail-closed: no tenant GUC means zero rows, not a grant error.
BEGIN;
SET LOCAL app.customer_ids = '';
UPDATE relevance.matches
SET effective_revision_id = NULL
WHERE id = '00000000-0000-4000-8000-0000000183a1';
\set probe_ok :ERROR
\set probe_count :ROW_COUNT
ROLLBACK;
SELECT (:'probe_ok' = 'false' AND :'probe_count' = '0') AS ok \gset
\if :ok
  \echo 'PASS 6: empty tenant scope sees and updates zero matches'
\else
  \echo 'FAIL 6: empty tenant scope was not fail-closed'
  \set failed true
\endif

-- 7. Grants stay pointer-only and RLS stays forced.
SELECT has_table_privilege('cyberjab_app', 'relevance.matches', 'UPDATE') AS tbl_upd,
       has_column_privilege('cyberjab_app', 'relevance.matches',
                            'current_revision_id', 'UPDATE') AS cur_upd,
       has_column_privilege('cyberjab_app', 'relevance.matches',
                            'effective_revision_id', 'UPDATE') AS eff_upd,
       has_column_privilege('cyberjab_app', 'relevance.matches',
                            'customer_id', 'UPDATE') AS cust_upd
\gset
\if :tbl_upd
  \echo 'FAIL 7a: table-level UPDATE must stay denied'
  \set failed true
\else
  \echo 'PASS 7a: table-level UPDATE stays denied'
\endif
\if :cur_upd
  \echo 'PASS 7b: column UPDATE on current_revision_id stays granted'
\else
  \echo 'FAIL 7b: column UPDATE on current_revision_id was lost'
  \set failed true
\endif
\if :eff_upd
  \echo 'PASS 7c: column UPDATE on effective_revision_id stays granted'
\else
  \echo 'FAIL 7c: column UPDATE on effective_revision_id was lost'
  \set failed true
\endif
\if :cust_upd
  \echo 'FAIL 7d: column UPDATE on customer_id must stay denied'
  \set failed true
\else
  \echo 'PASS 7d: column UPDATE on customer_id stays denied'
\endif

SELECT (relrowsecurity AND relforcerowsecurity) AS rls_ok
FROM pg_class WHERE oid = 'relevance.matches'::regclass
\gset
\if :rls_ok
  \echo 'PASS 7e: relevance.matches keeps enabled+forced RLS'
\else
  \echo 'FAIL 7e: relevance.matches lost enabled+forced RLS'
  \set failed true
\endif

SELECT (relrowsecurity AND relforcerowsecurity) AS rls_ok
FROM pg_class WHERE oid = 'relevance.match_revisions'::regclass
\gset
\if :rls_ok
  \echo 'PASS 7f: relevance.match_revisions keeps enabled+forced RLS'
\else
  \echo 'FAIL 7f: relevance.match_revisions lost enabled+forced RLS'
  \set failed true
\endif

-- 8. Both replacement policies are present.
SELECT count(*) = 2 AS ok
FROM pg_policies
WHERE schemaname = 'relevance'
  AND ((tablename = 'matches' AND policyname = 'matches_update')
    OR (tablename = 'match_revisions' AND policyname = 'match_revisions_insert'))
\gset
\if :ok
  \echo 'PASS 8: matches_update and match_revisions_insert are present'
\else
  \echo 'FAIL 8: a replacement policy is missing'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0018 pointer-tie checks FAILED'; END $$;
\else
  \echo 'ALL 0018 POINTER-TIE CHECKS PASSED'
\endif
