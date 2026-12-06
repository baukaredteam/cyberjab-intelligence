-- Non-vacuity probes for migration 0019, slice 1 (run as cyberjab_app, never
-- migrator).
--
-- On 0018 the negative probes below succeed (INSERT 0 1) and the planted match
-- changes the feed, which is the hole. On 0019 slice 1 they fail with SQLSTATE
-- 42501 while the positive controls still succeed. Every probe runs inside a
-- transaction that is rolled back, so no data is written and immutable revision
-- rows are never touched. Fixtures come from 0018_pointer_ties_seed.sql.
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
