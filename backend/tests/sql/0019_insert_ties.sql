-- Non-vacuity probes for migration 0019 (run as cyberjab_app, never migrator).
--
-- On 0018 the negative probes below succeed (INSERT 0 1) and the planted
-- revision changes the feed title, which is the hole. On 0019 they fail with
-- SQLSTATE 42501 while the positive controls still succeed. Every probe runs
-- inside a transaction that is rolled back, so no data is written and immutable
-- revision rows are never touched. Fixtures come from 0018_pointer_ties_seed.sql.
--
-- Usage:
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0019_insert_ties.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0019 relevance INSERT ties: probes as cyberjab_app =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- Expectations from 0018_pointer_ties_seed.sql:
--   tenant A = ...0180a1, tenant B = ...0180b1
--   match_a1 = ...0183a1 (report A1), match_a2 = ...0183a2 (report A2)
--   match_rev_a1 = ...0184a1, match_rev_a2 = ...0184a2, match_rev_b1 = ...0184b1
--   report A1 = ...0181a1, report A2 = ...0181a2, report B1 = ...0181b1
--   report_rev_a1 = ...0182a1, report_rev_b1 = ...0182b1

-- 1a. Hole A: INSERT a tenant-A match that points at tenant B's revision.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.matches (id, customer_id, report_id, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000193a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181b1',
  '00000000-0000-4000-8000-0000000184b1');
\set p1a_state :SQLSTATE
\if :ERROR
  \set p1a_feed NA
  \set p1a_leak NA
\else
  SELECT count(*) AS feed_rows,
         coalesce(bool_or(title = '0018 pointer ties B1'), false) AS leaked
  FROM intelligence.authorized_report_feed() \gset
  \set p1a_feed :feed_rows
  \set p1a_leak :leaked
\endif
ROLLBACK;
SELECT (:'p1a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1a: INSERT matches with a cross-tenant current_revision_id rejected (42501)'
\else
  \echo 'FAIL 1a: INSERT matches with a cross-tenant current_revision_id allowed (state=' :p1a_state ', feed rows=' :p1a_feed ', leaked B1=' :p1a_leak ')'
  \set failed true
\endif

-- 1b. Hole A through the effective pointer: another match of the same tenant
--     is still the wrong revision to name at INSERT time.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.matches (id, customer_id, report_id, effective_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000193a2',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181b1',
  '00000000-0000-4000-8000-0000000184a2');
\set p1b_state :SQLSTATE
\if :ERROR
\else
  \set p1b_state NO_ERROR
\endif
ROLLBACK;
SELECT (:'p1b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1b: INSERT matches with an effective_revision_id rejected (42501)'
\else
  \echo 'FAIL 1b: INSERT matches with an effective_revision_id allowed (state=' :p1b_state ')'
  \set failed true
\endif

-- 1c. Control: a match without pointers still inserts (the app's only legal
--     shape; recompute runs as the migrator).
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES (
  '00000000-0000-4000-8000-0000000193a3',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181b1');
\set p1c_ok :ERROR
\set p1c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1c_ok' = 'false' AND :'p1c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1c: INSERT matches without pointers accepted (INSERT 0 1)'
\else
  \echo 'FAIL 1c: INSERT matches without pointers was not accepted'
  \set failed true
\endif

-- 2a. Hole B: a match-A1 revision that names tenant B's report revision.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES (
  '00000000-0000-4000-8000-0000000194a1',
  '00000000-0000-4000-8000-0000000183a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181a1',
  '00000000-0000-4000-8000-0000000182b1',
  NULL, 900101, 'relevance-v2', 'MATCH',
  'probe 0019 cross-tenant report revision', '[]'::jsonb, repeat('g', 64),
  'system');
\set p2a_state :SQLSTATE
\if :ERROR
  \set p2a_feed NA
  \set p2a_leak NA
\else
  UPDATE relevance.matches
  SET current_revision_id = '00000000-0000-4000-8000-0000000194a1',
      effective_revision_id = '00000000-0000-4000-8000-0000000194a1'
  WHERE id = '00000000-0000-4000-8000-0000000183a1';
  SELECT count(*) AS feed_rows,
         coalesce(bool_or(title = '0018 pointer ties B1'), false) AS leaked
  FROM intelligence.authorized_report_feed() \gset
  \set p2a_feed :feed_rows
  \set p2a_leak :leaked
\endif
ROLLBACK;
SELECT (:'p2a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2a: match revision naming another tenant''s report revision rejected (42501)'
\else
  \echo 'FAIL 2a: match revision naming another tenant''s report revision allowed (state=' :p2a_state ', leaked B1=' :p2a_leak ')'
  \set failed true
\endif

-- 2b. Hole B, same tenant: a report revision of another report must not pass
--     either. On 0018 the FK accepts it because the id exists.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES (
  gen_random_uuid(),
  '00000000-0000-4000-8000-0000000183a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181a1',
  '00000000-0000-4000-8000-0000000182a2',
  NULL, 900102, 'relevance-v2', 'MATCH',
  'probe 0019 other report revision', '[]'::jsonb, repeat('h', 64),
  'system');
\set p2b_state :SQLSTATE
\if :ERROR
\else
  \set p2b_state NO_ERROR
\endif
ROLLBACK;
SELECT (:'p2b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2b: match revision naming another report''s revision rejected (42501)'
\else
  \echo 'FAIL 2b: match revision naming another report''s revision allowed (state=' :p2b_state ')'
  \set failed true
\endif

-- 2c. Control: the same report revision still inserts.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES (
  gen_random_uuid(),
  '00000000-0000-4000-8000-0000000183a1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000181a1',
  '00000000-0000-4000-8000-0000000182a1',
  NULL, 900103, 'relevance-v2', 'MATCH',
  'probe 0019 own report revision', '[]'::jsonb, repeat('i', 64),
  'system');
\set p2c_ok :ERROR
\set p2c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2c_ok' = 'false' AND :'p2c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2c: own report revision accepted (INSERT 0 1)'
\else
  \echo 'FAIL 2c: own report revision was not accepted'
  \set failed true
\endif

-- 2d. Control: the 0018 override tie still holds. A revision may override its
--     own match's revision with the same report revision.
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
  NULL, 900104, 'relevance-v2', 'MATCH',
  'probe 0019 own override', '[]'::jsonb, repeat('j', 64),
  'human', '00000000-0000-4000-8000-0000000184a1');
\set p2d_ok :ERROR
\set p2d_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2d_ok' = 'false' AND :'p2d_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2d: own override revision accepted (INSERT 0 1)'
\else
  \echo 'FAIL 2d: own override revision was not accepted'
  \set failed true
\endif

-- 2e. Control: an override with no predecessor still inserts (first override).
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
  NULL, 900105, 'relevance-v2', 'MATCH',
  'probe 0019 first override', '[]'::jsonb, repeat('k', 64),
  'human', NULL);
\set p2e_ok :ERROR
\set p2e_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2e_ok' = 'false' AND :'p2e_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2e: NULL overrides_revision_id accepted (INSERT 0 1)'
\else
  \echo 'FAIL 2e: NULL overrides_revision_id was not accepted'
  \set failed true
\endif

-- 3. Tenant A feed is back to its two seeded rows after every rollback.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
SELECT (count(*) = 2 AND NOT coalesce(bool_or(title = '0018 pointer ties B1'), false)) AS ok
FROM intelligence.authorized_report_feed() \gset
ROLLBACK;
\if :ok
  \echo 'PASS 3: tenant A feed holds its two own rows, no foreign title'
\else
  \echo 'FAIL 3: tenant A feed is polluted'
  \set failed true
\endif

-- 4. Least privilege: no direct SELECT on the shared report revisions.
SELECT has_table_privilege(
         'cyberjab_app', 'intelligence.report_revisions', 'SELECT') AS rr_select
\gset
\if :rr_select
  \echo 'FAIL 4a: cyberjab_app gained SELECT on intelligence.report_revisions'
  \set failed true
\else
  \echo 'PASS 4a: cyberjab_app still cannot SELECT intelligence.report_revisions'
\endif

-- 5. The provenance helper exists with the designed contract.
SELECT (to_regprocedure(
          'intelligence.report_revision_belongs_to_report(uuid,uuid)') IS NOT NULL
       ) AS helper_exists \gset
\if :helper_exists
  \echo 'PASS 5a: provenance helper exists'
\else
  \echo 'FAIL 5a: provenance helper is missing'
  \set failed true
\endif

\if :helper_exists
  SELECT has_function_privilege(
           'cyberjab_app',
           'intelligence.report_revision_belongs_to_report(uuid,uuid)',
           'EXECUTE') AS app_exec,
         has_function_privilege(
           'public',
           'intelligence.report_revision_belongs_to_report(uuid,uuid)',
           'EXECUTE') AS public_exec
  \gset
  \if :app_exec
    \echo 'PASS 5b: cyberjab_app may execute the helper'
  \else
    \echo 'FAIL 5b: cyberjab_app may not execute the helper'
    \set failed true
  \endif
  \if :public_exec
    \echo 'FAIL 5c: PUBLIC may execute the helper'
    \set failed true
  \else
    \echo 'PASS 5c: PUBLIC may not execute the helper'
  \endif

  SELECT prosecdef AS secdef,
         provolatile AS volatility,
         (proowner = 'cyberjab_migrator'::regrole) AS owner_ok,
         (proconfig @> ARRAY['search_path=pg_catalog']) AS path_ok
  FROM pg_proc
  WHERE oid = 'intelligence.report_revision_belongs_to_report(uuid,uuid)'::regprocedure
  \gset
  SELECT (:'secdef' = 't' AND :'volatility' = 's'
          AND :'owner_ok' = 't' AND :'path_ok' = 't') AS ok \gset
  \if :ok
    \echo 'PASS 5d: helper is SECURITY DEFINER, STABLE, migrator-owned, search_path=pg_catalog'
  \else
    \echo 'FAIL 5d: helper contract is wrong (secdef=' :secdef ', volatility=' :volatility ', owner_ok=' :owner_ok ', path_ok=' :path_ok ')'
    \set failed true
  \endif

  -- 6. The helper answers the pair, not the tenant: same report true, other
  --    report false. It leaks only the existence of a UUID pair.
  SELECT intelligence.report_revision_belongs_to_report(
           '00000000-0000-4000-8000-0000000182a1',
           '00000000-0000-4000-8000-0000000181a1') AS same_report,
         intelligence.report_revision_belongs_to_report(
           '00000000-0000-4000-8000-0000000182b1',
           '00000000-0000-4000-8000-0000000181a1') AS other_report
  \gset
  \if :same_report
    \echo 'PASS 6a: helper accepts the revision of the same report'
  \else
    \echo 'FAIL 6a: helper rejected the revision of the same report'
    \set failed true
  \endif
  \if :other_report
    \echo 'FAIL 6b: helper accepted a revision of another report'
    \set failed true
  \else
    \echo 'PASS 6b: helper rejects a revision of another report'
  \endif
\endif

-- 7. RLS, grants and the 0018 policies are unchanged.
SELECT (relrowsecurity AND relforcerowsecurity) AS rls_ok
FROM pg_class WHERE oid = 'relevance.matches'::regclass
\gset
\if :rls_ok
  \echo 'PASS 7a: relevance.matches keeps enabled+forced RLS'
\else
  \echo 'FAIL 7a: relevance.matches lost enabled+forced RLS'
  \set failed true
\endif

SELECT (relrowsecurity AND relforcerowsecurity) AS rls_ok
FROM pg_class WHERE oid = 'relevance.match_revisions'::regclass
\gset
\if :rls_ok
  \echo 'PASS 7b: relevance.match_revisions keeps enabled+forced RLS'
\else
  \echo 'FAIL 7b: relevance.match_revisions lost enabled+forced RLS'
  \set failed true
\endif

SELECT has_table_privilege('cyberjab_app', 'relevance.matches', 'UPDATE') AS tbl_upd,
       has_column_privilege('cyberjab_app', 'relevance.matches',
                            'current_revision_id', 'UPDATE') AS cur_upd,
       has_column_privilege('cyberjab_app', 'relevance.matches',
                            'effective_revision_id', 'UPDATE') AS eff_upd,
       has_column_privilege('cyberjab_app', 'relevance.matches',
                            'customer_id', 'UPDATE') AS cust_upd,
       has_table_privilege('cyberjab_app', 'relevance.matches', 'INSERT') AS m_ins,
       has_table_privilege('cyberjab_app', 'relevance.matches', 'SELECT') AS m_sel,
       has_table_privilege('cyberjab_app', 'relevance.match_revisions',
                           'INSERT') AS mr_ins,
       has_table_privilege('cyberjab_app', 'relevance.match_revisions',
                           'SELECT') AS mr_sel
\gset
\if :tbl_upd
  \echo 'FAIL 7c: table-level UPDATE on relevance.matches must stay denied'
  \set failed true
\else
  \echo 'PASS 7c: table-level UPDATE on relevance.matches stays denied'
\endif
\if :cur_upd
  \echo 'PASS 7d: column UPDATE on current_revision_id stays granted'
\else
  \echo 'FAIL 7d: column UPDATE on current_revision_id was lost'
  \set failed true
\endif
\if :eff_upd
  \echo 'PASS 7e: column UPDATE on effective_revision_id stays granted'
\else
  \echo 'FAIL 7e: column UPDATE on effective_revision_id was lost'
  \set failed true
\endif
\if :cust_upd
  \echo 'FAIL 7f: column UPDATE on customer_id must stay denied'
  \set failed true
\else
  \echo 'PASS 7f: column UPDATE on customer_id stays denied'
\endif
\if :m_ins
  \echo 'PASS 7g: INSERT on relevance.matches stays granted'
\else
  \echo 'FAIL 7g: INSERT on relevance.matches was lost'
  \set failed true
\endif
\if :m_sel
  \echo 'PASS 7h: SELECT on relevance.matches stays granted'
\else
  \echo 'FAIL 7h: SELECT on relevance.matches was lost'
  \set failed true
\endif
\if :mr_ins
  \echo 'PASS 7i: INSERT on relevance.match_revisions stays granted'
\else
  \echo 'FAIL 7i: INSERT on relevance.match_revisions was lost'
  \set failed true
\endif
\if :mr_sel
  \echo 'PASS 7j: SELECT on relevance.match_revisions stays granted'
\else
  \echo 'FAIL 7j: SELECT on relevance.match_revisions was lost'
  \set failed true
\endif

SELECT count(*) = 3 AS ok
FROM pg_policies
WHERE schemaname = 'relevance'
  AND ((tablename = 'matches'
        AND policyname IN ('matches_insert', 'matches_update'))
    OR (tablename = 'match_revisions'
        AND policyname = 'match_revisions_insert'))
\gset
\if :ok
  \echo 'PASS 7k: matches_insert, matches_update and match_revisions_insert are present'
\else
  \echo 'FAIL 7k: a replacement policy is missing'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0019 INSERT-tie checks FAILED'; END $$;
\else
  \echo 'ALL 0019 INSERT-TIE CHECKS PASSED'
\endif
