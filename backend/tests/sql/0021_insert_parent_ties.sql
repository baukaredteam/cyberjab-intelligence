-- Non-vacuity probes for migration 0021 (run as cyberjab_app, never migrator).
--
-- On 0020 the negative INSERT probes below succeed with a pointer to another
-- entity's revision (including another tenant) and the re-parent UPDATE probes
-- succeed across tenants, which is the hole. On 0021 every negative fails with
-- SQLSTATE 42501 while the positive controls still succeed, so the refusal is
-- the new ownership check, not "everything is forbidden". Every probe runs
-- inside a transaction that is rolled back, so no data is written and
-- immutable rows are never touched.
--
-- Fixtures: 0018_pointer_ties_seed.sql, 0020_residual_ties_seed.sql, then
-- 0021_insert_parent_ties_seed.sql.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0021_insert_parent_ties.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0021 INSERT/mutable-parent tie probes =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- Expectations:
--   tenant A = ...0180a1, tenant B = ...0180b1
--   analyses A1 = ...0188a1, A4 = ...0188a4 (free), B3 = ...0188b3 (free)
--   hypotheses A1 = ...0189a1, A2 = ...0189a2, A3 = ...0189a3 (free)
--   hypothesis revisions A1 = ...018aa1, A2 = ...018aa2, B1 = ...018ab1
--   products A1 = ...018ba1
--   product revisions A1 = ...018ca1, A2 = ...018ca2, B1 = ...018cb1

-- 1a. INSERT a hypothesis already pointing at another hypothesis's revision of
--     the same tenant. 0007 checked only tenant + analysis.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198a1',
  '00000000-0000-4000-8000-0000000188a4',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000195a1', 'DRAFT',
  '00000000-0000-4000-8000-000000018aa2');
\set p1a_state :SQLSTATE
ROLLBACK;
SELECT (:'p1a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1a: hypothesis INSERT with another hypothesis''s revision rejected (42501)'
\else
  \echo 'FAIL 1a: hypothesis INSERT with another hypothesis''s revision allowed (state=' :p1a_state ')'
  \set failed true
\endif

-- 1b. INSERT a hypothesis pointing at another tenant's revision: the deferred
--     FK only checks that the id exists.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198a2',
  '00000000-0000-4000-8000-0000000188a4',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000195a1', 'DRAFT',
  '00000000-0000-4000-8000-000000018ab1');
\set p1b_state :SQLSTATE
ROLLBACK;
SELECT (:'p1b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1b: hypothesis INSERT with another tenant''s revision rejected (42501)'
\else
  \echo 'FAIL 1b: hypothesis INSERT with another tenant''s revision allowed (state=' :p1b_state ')'
  \set failed true
\endif

-- 1c. Control: analysis.start() inserts the hypothesis with the pointer NULL.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198a3',
  '00000000-0000-4000-8000-0000000188a4',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000195a1', 'DRAFT', NULL);
\set p1c_ok :ERROR
\set p1c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1c_ok' = 'false' AND :'p1c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1c: hypothesis INSERT with a NULL pointer accepted (INSERT 0 1)'
\else
  \echo 'FAIL 1c: hypothesis INSERT with a NULL pointer was not accepted'
  \set failed true
\endif

-- 1d. Control: the full analysis.start() shape, NULL INSERT then its own
--     revision through the checked UPDATE.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198a4',
  '00000000-0000-4000-8000-0000000188a4',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000195a1', 'DRAFT', NULL);
INSERT INTO analysis.hypothesis_revisions (
  id, hypothesis_id, customer_id, revision_no, statement, rationale,
  alternatives, criteria, content_digest, author_id)
VALUES (
  '00000000-0000-4000-8000-0000000199a1',
  '00000000-0000-4000-8000-0000000198a4',
  '00000000-0000-4000-8000-0000000180a1', 1, '0021 statement', '0021 rationale',
  '', '', repeat('o', 64), '00000000-0000-4000-8000-0000000195a1');
UPDATE analysis.hypotheses
SET current_revision_id = '00000000-0000-4000-8000-0000000199a1'
WHERE id = '00000000-0000-4000-8000-0000000198a4';
\set p1d_ok :ERROR
\set p1d_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1d_ok' = 'false' AND :'p1d_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 1d: NULL INSERT then own revision UPDATE accepted (UPDATE 1)'
\else
  \echo 'FAIL 1d: the legal NULL INSERT then own revision UPDATE was not accepted'
  \set failed true
\endif

-- 2a. INSERT a product already pointing at another product's revision of the
--     same tenant. 0011 checked only tenant + hypothesis.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO products.products (
  id, customer_id, hypothesis_id, created_by, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198b1',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000189a3',
  '00000000-0000-4000-8000-0000000195a1',
  '00000000-0000-4000-8000-000000018ca2');
\set p2a_state :SQLSTATE
ROLLBACK;
SELECT (:'p2a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2a: product INSERT with another product''s revision rejected (42501)'
\else
  \echo 'FAIL 2a: product INSERT with another product''s revision allowed (state=' :p2a_state ')'
  \set failed true
\endif

-- 2b. INSERT a product pointing at another tenant's product revision.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO products.products (
  id, customer_id, hypothesis_id, created_by, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198b2',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000189a3',
  '00000000-0000-4000-8000-0000000195a1',
  '00000000-0000-4000-8000-000000018cb1');
\set p2b_state :SQLSTATE
ROLLBACK;
SELECT (:'p2b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2b: product INSERT with another tenant''s revision rejected (42501)'
\else
  \echo 'FAIL 2b: product INSERT with another tenant''s revision allowed (state=' :p2b_state ')'
  \set failed true
\endif

-- 2c. Control: products.draft() inserts the product with the pointer NULL.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO products.products (
  id, customer_id, hypothesis_id, created_by, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198b3',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000189a3',
  '00000000-0000-4000-8000-0000000195a1', NULL);
\set p2c_ok :ERROR
\set p2c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2c_ok' = 'false' AND :'p2c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2c: product INSERT with a NULL pointer accepted (INSERT 0 1)'
\else
  \echo 'FAIL 2c: product INSERT with a NULL pointer was not accepted'
  \set failed true
\endif

-- 2d. Control: NULL INSERT, its revision, then the pointer through the checked
--     UPDATE, which is exactly products.draft().
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
INSERT INTO products.products (
  id, customer_id, hypothesis_id, created_by, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-0000000198b4',
  '00000000-0000-4000-8000-0000000180a1',
  '00000000-0000-4000-8000-0000000189a3',
  '00000000-0000-4000-8000-0000000195a1', NULL);
INSERT INTO products.product_revisions (
  id, product_id, customer_id, revision_no, title, body, source_refs,
  content_digest, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000199b1',
  '00000000-0000-4000-8000-0000000198b4',
  '00000000-0000-4000-8000-0000000180a1', 1, '0021 draft', 'body', '[]'::jsonb,
  repeat('p', 64), '00000000-0000-4000-8000-0000000195a1');
UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-0000000199b1'
WHERE id = '00000000-0000-4000-8000-0000000198b4';
\set p2d_ok :ERROR
\set p2d_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2d_ok' = 'false' AND :'p2d_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2d: NULL INSERT then own revision UPDATE accepted (UPDATE 1)'
\else
  \echo 'FAIL 2d: the legal NULL INSERT then own revision UPDATE was not accepted'
  \set failed true
\endif

-- 3a. Re-parent a hypothesis to another tenant's analysis. 0020 checked only
--     the revision pointer, so the mutable analysis_id was trusted.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET analysis_id = '00000000-0000-4000-8000-0000000188b3'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3a_state :SQLSTATE
ROLLBACK;
SELECT (:'p3a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 3a: hypothesis re-parented to another tenant rejected (42501)'
\else
  \echo 'FAIL 3a: hypothesis re-parented to another tenant allowed (state=' :p3a_state ')'
  \set failed true
\endif

-- 3b. Control: moving to another analysis of the same tenant stays legal.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET analysis_id = '00000000-0000-4000-8000-0000000188a4'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3b_ok :ERROR
\set p3b_count :ROW_COUNT
ROLLBACK;
SELECT (:'p3b_ok' = 'false' AND :'p3b_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 3b: same-tenant hypothesis re-parenting accepted (UPDATE 1)'
\else
  \echo 'FAIL 3b: same-tenant hypothesis re-parenting was not accepted'
  \set failed true
\endif

-- 3c. Control: the status-only review update (no FK or pointer change).
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET status = 'UNDER_REVIEW'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3c_ok :ERROR
\set p3c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p3c_ok' = 'false' AND :'p3c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 3c: status-only hypothesis update accepted (UPDATE 1)'
\else
  \echo 'FAIL 3c: status-only hypothesis update was not accepted'
  \set failed true
\endif

-- 3d. Control: the 0020 pointer check is preserved for the own revision.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET current_revision_id = '00000000-0000-4000-8000-000000018aa1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p3d_ok :ERROR
\set p3d_count :ROW_COUNT
ROLLBACK;
SELECT (:'p3d_ok' = 'false' AND :'p3d_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 3d: hypothesis own-revision pointer still accepted (UPDATE 1)'
\else
  \echo 'FAIL 3d: hypothesis own-revision pointer was not accepted'
  \set failed true
\endif

-- 4a. Re-parent a product to another tenant's hypothesis.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE products.products
SET hypothesis_id = '00000000-0000-4000-8000-0000000189b2'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p4a_state :SQLSTATE
ROLLBACK;
SELECT (:'p4a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4a: product re-parented to another tenant rejected (42501)'
\else
  \echo 'FAIL 4a: product re-parented to another tenant allowed (state=' :p4a_state ')'
  \set failed true
\endif

-- 4b. Control: moving to another hypothesis of the same tenant stays legal.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE products.products
SET hypothesis_id = '00000000-0000-4000-8000-0000000189a3'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p4b_ok :ERROR
\set p4b_count :ROW_COUNT
ROLLBACK;
SELECT (:'p4b_ok' = 'false' AND :'p4b_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 4b: same-tenant product re-parenting accepted (UPDATE 1)'
\else
  \echo 'FAIL 4b: same-tenant product re-parenting was not accepted'
  \set failed true
\endif

-- 4c. Control: the 0020 pointer check is preserved for the own revision.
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
  \echo 'PASS 4c: product own-revision pointer still accepted (UPDATE 1)'
\else
  \echo 'FAIL 4c: product own-revision pointer was not accepted'
  \set failed true
\endif

-- 5. RLS stays enabled and forced on both tables, and the four replaced
--    policies are present.
SELECT bool_and(relrowsecurity AND relforcerowsecurity) AS ok
FROM pg_class
WHERE oid IN (
  'analysis.hypotheses'::regclass,
  'products.products'::regclass)
\gset
\if :ok
  \echo 'PASS 5a: hypotheses and products keep enabled+forced RLS'
\else
  \echo 'FAIL 5a: a table lost enabled+forced RLS'
  \set failed true
\endif

SELECT count(*) = 4 AS ok
FROM pg_policies
WHERE (schemaname = 'analysis' AND tablename = 'hypotheses'
       AND policyname IN ('hypotheses_insert', 'hypotheses_update'))
   OR (schemaname = 'products' AND tablename = 'products'
       AND policyname IN ('products_insert', 'products_update'))
\gset
\if :ok
  \echo 'PASS 5b: the four replacement policies are present'
\else
  \echo 'FAIL 5b: a replacement policy is missing'
  \set failed true
\endif

-- 5c. No earlier hardening was relaxed: 0019 still requires NULL match
--     pointers and the provenance helper, 0020 still checks the entity pointer.
SELECT (position('current_revision_id IS NULL' in with_check) > 0
        AND position('effective_revision_id IS NULL' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'relevance' AND tablename = 'matches'
  AND policyname = 'matches_insert'
\gset
\if :ok
  \echo 'PASS 5c: 0019 NULL-pointer rule on matches_insert is intact'
\else
  \echo 'FAIL 5c: matches_insert lost its 0019 NULL-pointer rule'
  \set failed true
\endif

SELECT (position('report_revision_belongs_to_report' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'relevance' AND tablename = 'match_revisions'
  AND policyname = 'match_revisions_insert'
\gset
\if :ok
  \echo 'PASS 5d: 0019 provenance helper check on match_revisions_insert is intact'
\else
  \echo 'FAIL 5d: match_revisions_insert lost the 0019 provenance check'
  \set failed true
\endif

SELECT (position('r.hypothesis_id = hypotheses.id' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'analysis' AND tablename = 'hypotheses'
  AND policyname = 'hypotheses_update'
\gset
\if :ok
  \echo 'PASS 5e: 0020 hypothesis pointer check is intact'
\else
  \echo 'FAIL 5e: hypotheses_update lost the 0020 pointer check'
  \set failed true
\endif

SELECT (position('r.product_id = products.id' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'products' AND tablename = 'products'
  AND policyname = 'products_update'
\gset
\if :ok
  \echo 'PASS 5f: 0020 product pointer check is intact'
\else
  \echo 'FAIL 5f: products_update lost the 0020 pointer check'
  \set failed true
\endif

-- 6. Least privilege is unchanged: SELECT/INSERT/UPDATE, never DELETE, and the
--    column-level UPDATE grants survive.
SELECT (has_table_privilege('cyberjab_app', 'analysis.hypotheses', 'INSERT')
        AND has_table_privilege('cyberjab_app', 'analysis.hypotheses', 'SELECT')
        AND has_table_privilege('cyberjab_app', 'analysis.hypotheses', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'analysis.hypotheses', 'DELETE')
        AND has_table_privilege('cyberjab_app', 'products.products', 'INSERT')
        AND has_table_privilege('cyberjab_app', 'products.products', 'SELECT')
        AND has_table_privilege('cyberjab_app', 'products.products', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'products.products', 'DELETE'))
       AS ok
\gset
\if :ok
  \echo 'PASS 6a: hypotheses and products keep SELECT/INSERT/UPDATE, no DELETE'
\else
  \echo 'FAIL 6a: hypotheses or products grants changed'
  \set failed true
\endif

SELECT (has_column_privilege('cyberjab_app', 'analysis.hypotheses',
                             'analysis_id', 'UPDATE')
        AND has_column_privilege('cyberjab_app', 'analysis.hypotheses',
                                 'current_revision_id', 'UPDATE')
        AND has_column_privilege('cyberjab_app', 'products.products',
                                 'hypothesis_id', 'UPDATE')
        AND has_column_privilege('cyberjab_app', 'products.products',
                                 'current_revision_id', 'UPDATE'))
       AS ok
\gset
\if :ok
  \echo 'PASS 6b: the column-level UPDATE grants are intact'
\else
  \echo 'FAIL 6b: a column-level UPDATE grant changed'
  \set failed true
\endif

-- 7. The negative probes above are not vacuous: their targets exist, belong to
--    another entity, and the cross-tenant targets really are the other tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1,00000000-0000-4000-8000-0000000180b1';
SELECT (EXISTS (SELECT 1 FROM analysis.hypothesis_revisions
                WHERE id = '00000000-0000-4000-8000-000000018aa2'
                  AND hypothesis_id = '00000000-0000-4000-8000-0000000189a2')
        AND EXISTS (SELECT 1 FROM products.product_revisions
                    WHERE id = '00000000-0000-4000-8000-000000018ca2'
                      AND product_id = '00000000-0000-4000-8000-000000018ba2')
        AND EXISTS (SELECT 1 FROM analysis.analyses
                    WHERE id = '00000000-0000-4000-8000-0000000188b3'
                      AND customer_id = '00000000-0000-4000-8000-0000000180b1')
        AND EXISTS (SELECT 1 FROM analysis.hypotheses
                    WHERE id = '00000000-0000-4000-8000-0000000189b2'
                      AND customer_id = '00000000-0000-4000-8000-0000000180b1'))
       AS ok
\gset
ROLLBACK;
\if :ok
  \echo 'PASS 7: negative-probe targets exist and are foreign'
\else
  \echo 'FAIL 7: a negative-probe target is missing or not foreign'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0021 INSERT/parent-tie checks FAILED'; END $$;
\else
  \echo 'ALL 0021 INSERT/PARENT-TIE CHECKS PASSED'
\endif
