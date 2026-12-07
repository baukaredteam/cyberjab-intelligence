-- Non-vacuity probes for migration 0022 (run as cyberjab_app, never migrator).
--
-- The design note assumed a lone `UPDATE ... SET customer_id=B` still succeeds
-- on 0021. It does not: 0021's mutable-parent WITH CHECK compares the new
-- tenant with the parent row and refuses it (42501 from RLS). The real hole is
-- the combined move -- change `customer_id` and re-parent to the other
-- tenant's free analysis/hypothesis in the same UPDATE. On 0021 that returns
-- UPDATE 1 and the row (with its lineage) crosses tenants; on 0022 the new
-- BEFORE trigger refuses it with 42501 before RLS runs. The lone-column probes
-- stay as defense-in-depth checks.
--
-- Positives keep the legal paths: status, same-tenant parent, NULL pointer and
-- own-revision pointer all stay UPDATE 1. Every probe runs inside a
-- transaction that is rolled back, so no data is written and immutable rows
-- are never touched.
--
-- Fixtures: 0018_pointer_ties_seed.sql, 0020_residual_ties_seed.sql, then
-- 0022_tenant_move_guard_seed.sql.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0022_tenant_move_guard.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0022 tenant-move guard probes =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- Expectations:
--   tenant A = ...0180a1, tenant B = ...0180b1
--   hypothesis A1 = ...0189a1 (tenant A), product A1 = ...018ba1 (tenant A)
--   free A analysis = ...0228a1, free A hypothesis = ...0229a1
--   free B analysis = ...0228b1, free B hypothesis = ...0229b2

-- 1a. The actual hole: move the hypothesis and its parent to tenant B in one
--     UPDATE. 0021 accepts it because every NEW value is in scope and the
--     parent matches the new tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1,00000000-0000-4000-8000-0000000180b1';
UPDATE analysis.hypotheses
SET customer_id = '00000000-0000-4000-8000-0000000180b1',
    analysis_id = '00000000-0000-4000-8000-0000000228b1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p1a_state :SQLSTATE
ROLLBACK;
SELECT (:'p1a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1a: hypothesis tenant+parent move rejected (42501)'
\else
  \echo 'FAIL 1a: hypothesis tenant+parent move allowed (state=' :p1a_state ')'
  \set failed true
\endif

-- 1b. Same class on the product: change tenant and hypothesis together.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1,00000000-0000-4000-8000-0000000180b1';
UPDATE products.products
SET customer_id = '00000000-0000-4000-8000-0000000180b1',
    hypothesis_id = '00000000-0000-4000-8000-0000000229b2'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p1b_state :SQLSTATE
ROLLBACK;
SELECT (:'p1b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1b: product tenant+hypothesis move rejected (42501)'
\else
  \echo 'FAIL 1b: product tenant+hypothesis move allowed (state=' :p1b_state ')'
  \set failed true
\endif

-- 1c/1d. Defense in depth: a lone customer_id change never crosses a tenant.
--     0021 already refuses it through the parent tie; 0022 additionally
--     refuses it in the trigger.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1,00000000-0000-4000-8000-0000000180b1';
UPDATE analysis.hypotheses
SET customer_id = '00000000-0000-4000-8000-0000000180b1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p1c_state :SQLSTATE
ROLLBACK;
SELECT (:'p1c_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1c: lone hypothesis customer_id move rejected (42501)'
\else
  \echo 'FAIL 1c: lone hypothesis customer_id move allowed (state=' :p1c_state ')'
  \set failed true
\endif

BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1,00000000-0000-4000-8000-0000000180b1';
UPDATE products.products
SET customer_id = '00000000-0000-4000-8000-0000000180b1'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p1d_state :SQLSTATE
ROLLBACK;
SELECT (:'p1d_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1d: lone product customer_id move rejected (42501)'
\else
  \echo 'FAIL 1d: lone product customer_id move allowed (state=' :p1d_state ')'
  \set failed true
\endif

-- 2a. Control: the review status update stays legal.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET status = 'UNDER_REVIEW'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p2a_ok :ERROR
\set p2a_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2a_ok' = 'false' AND :'p2a_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2a: status-only hypothesis update accepted (UPDATE 1)'
\else
  \echo 'FAIL 2a: status-only hypothesis update was not accepted'
  \set failed true
\endif

-- 2b. Control: moving a hypothesis to another analysis of the same tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET analysis_id = '00000000-0000-4000-8000-0000000228a1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p2b_ok :ERROR
\set p2b_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2b_ok' = 'false' AND :'p2b_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2b: same-tenant hypothesis re-parenting accepted (UPDATE 1)'
\else
  \echo 'FAIL 2b: same-tenant hypothesis re-parenting was not accepted'
  \set failed true
\endif

-- 2c. Control: the NULL pointer stays writable (insert-then-point shape).
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET current_revision_id = NULL
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p2c_ok :ERROR
\set p2c_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2c_ok' = 'false' AND :'p2c_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2c: NULL hypothesis pointer update accepted (UPDATE 1)'
\else
  \echo 'FAIL 2c: NULL hypothesis pointer update was not accepted'
  \set failed true
\endif

-- 2d. Control: the own-revision pointer stays writable through 0019-0021.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE analysis.hypotheses
SET current_revision_id = '00000000-0000-4000-8000-000000018aa1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set p2d_ok :ERROR
\set p2d_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2d_ok' = 'false' AND :'p2d_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2d: own-revision hypothesis pointer accepted (UPDATE 1)'
\else
  \echo 'FAIL 2d: own-revision hypothesis pointer was not accepted'
  \set failed true
\endif

-- 2e. Control: moving a product to another hypothesis of the same tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE products.products
SET hypothesis_id = '00000000-0000-4000-8000-0000000229a1'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p2e_ok :ERROR
\set p2e_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2e_ok' = 'false' AND :'p2e_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2e: same-tenant product re-parenting accepted (UPDATE 1)'
\else
  \echo 'FAIL 2e: same-tenant product re-parenting was not accepted'
  \set failed true
\endif

-- 2f. Control: the product own-revision pointer stays writable.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1';
UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-000000018ca1'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set p2f_ok :ERROR
\set p2f_count :ROW_COUNT
ROLLBACK;
SELECT (:'p2f_ok' = 'false' AND :'p2f_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 2f: product own-revision pointer accepted (UPDATE 1)'
\else
  \echo 'FAIL 2f: product own-revision pointer was not accepted'
  \set failed true
\endif

-- 3. Both guard triggers exist, are enabled, fire on UPDATE OF customer_id and
--    call the fixed-search_path function.
SELECT count(*) = 2 AS ok
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT t.tgisinternal
  AND t.tgenabled = 'O'
  AND ((n.nspname = 'analysis' AND c.relname = 'hypotheses'
        AND t.tgname = 'trg_hypotheses_tenant_immutable')
    OR (n.nspname = 'products' AND c.relname = 'products'
        AND t.tgname = 'trg_products_tenant_immutable'))
  AND position('BEFORE UPDATE OF customer_id' in pg_get_triggerdef(t.oid)) > 0
  AND position('app.forbid_tenant_move()' in pg_get_triggerdef(t.oid)) > 0
\gset
\if :ok
  \echo 'PASS 3a: both tenant-move triggers exist, enabled and column-scoped'
\else
  \echo 'FAIL 3a: a tenant-move trigger is missing or malformed'
  \set failed true
\endif

SELECT (count(*) = 1
        AND bool_and(NOT prosecdef)
        AND bool_and(proconfig @> ARRAY['search_path=pg_catalog'])) AS ok
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'app' AND p.proname = 'forbid_tenant_move'
\gset
\if :ok
  \echo 'PASS 3b: guard function is invoker-rights with search_path=pg_catalog'
\else
  \echo 'FAIL 3b: guard function has the wrong security configuration'
  \set failed true
\endif

-- 4. The guard did not relax earlier hardening: RLS stays enabled+forced, the
--    0019-0021 policies keep their parent/pointer checks and the immutable
--    revision triggers are still installed.
SELECT bool_and(relrowsecurity AND relforcerowsecurity) AS ok
FROM pg_class
WHERE oid IN (
  'analysis.hypotheses'::regclass,
  'products.products'::regclass)
\gset
\if :ok
  \echo 'PASS 4a: hypotheses and products keep enabled+forced RLS'
\else
  \echo 'FAIL 4a: a table lost enabled+forced RLS'
  \set failed true
\endif

SELECT (position('r.hypothesis_id = hypotheses.id' in with_check) > 0
        AND position('a.customer_id = hypotheses.customer_id' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'analysis' AND tablename = 'hypotheses'
  AND policyname = 'hypotheses_update'
\gset
\if :ok
  \echo 'PASS 4b: 0020/0021 hypothesis pointer and parent checks are intact'
\else
  \echo 'FAIL 4b: hypotheses_update lost a 0020/0021 check'
  \set failed true
\endif

SELECT (position('r.product_id = products.id' in with_check) > 0
        AND position('h.customer_id = products.customer_id' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'products' AND tablename = 'products'
  AND policyname = 'products_update'
\gset
\if :ok
  \echo 'PASS 4c: 0020/0021 product pointer and parent checks are intact'
\else
  \echo 'FAIL 4c: products_update lost a 0020/0021 check'
  \set failed true
\endif

SELECT (position('current_revision_id IS NULL' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'analysis' AND tablename = 'hypotheses'
  AND policyname = 'hypotheses_insert'
\gset
\if :ok
  \echo 'PASS 4d: 0021 NULL-pointer INSERT rule on hypotheses is intact'
\else
  \echo 'FAIL 4d: hypotheses_insert lost its 0021 NULL-pointer rule'
  \set failed true
\endif

SELECT (position('current_revision_id IS NULL' in with_check) > 0) AS ok
FROM pg_policies
WHERE schemaname = 'products' AND tablename = 'products'
  AND policyname = 'products_insert'
\gset
\if :ok
  \echo 'PASS 4e: 0021 NULL-pointer INSERT rule on products is intact'
\else
  \echo 'FAIL 4e: products_insert lost its 0021 NULL-pointer rule'
  \set failed true
\endif

SELECT count(*) = 2 AS ok
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT t.tgisinternal
  AND t.tgenabled = 'O'
  AND ((n.nspname = 'analysis' AND c.relname = 'hypothesis_revisions'
        AND t.tgname = 'trg_analysis_hypothesis_revisions_immutable')
    OR (n.nspname = 'products' AND c.relname = 'product_revisions'
        AND t.tgname = 'trg_products_product_revisions_immutable'))
\gset
\if :ok
  \echo 'PASS 4f: immutable revision triggers are still installed'
\else
  \echo 'FAIL 4f: an immutable revision trigger is missing'
  \set failed true
\endif

-- 5. Least privilege is unchanged.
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
  \echo 'PASS 5a: hypotheses and products keep SELECT/INSERT/UPDATE, no DELETE'
\else
  \echo 'FAIL 5a: hypotheses or products grants changed'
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
  \echo 'PASS 5b: the column-level UPDATE grants are intact'
\else
  \echo 'FAIL 5b: a column-level UPDATE grant changed'
  \set failed true
\endif

-- 5c. relevance.matches keeps its 0016 grant shape: pointers only, no
--     customer_id, and no new trigger (out of 0022 scope).
SELECT (has_column_privilege('cyberjab_app', 'relevance.matches',
                             'current_revision_id', 'UPDATE')
        AND has_column_privilege('cyberjab_app', 'relevance.matches',
                                 'effective_revision_id', 'UPDATE')
        AND NOT has_column_privilege('cyberjab_app', 'relevance.matches',
                                     'customer_id', 'UPDATE')) AS ok
\gset
\if :ok
  \echo 'PASS 5c: relevance.matches still has pointer-only UPDATE'
\else
  \echo 'FAIL 5c: relevance.matches UPDATE grants changed'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT t.tgisinternal
  AND n.nspname = 'relevance' AND c.relname = 'matches'
  AND position('customer_id' in pg_get_triggerdef(t.oid)) > 0
\gset
\if :ok
  \echo 'PASS 5d: relevance.matches was left untouched (no tenant trigger)'
\else
  \echo 'FAIL 5d: an unexpected trigger was added to relevance.matches'
  \set failed true
\endif

-- 6. The negative probes are not vacuous: their targets exist, are free and
--    really belong to the other tenant.
BEGIN;
SET LOCAL app.customer_ids = '00000000-0000-4000-8000-0000000180a1,00000000-0000-4000-8000-0000000180b1';
SELECT (EXISTS (SELECT 1 FROM analysis.analyses
                WHERE id = '00000000-0000-4000-8000-0000000228b1'
                  AND customer_id = '00000000-0000-4000-8000-0000000180b1'
                  AND NOT EXISTS (SELECT 1 FROM analysis.hypotheses
                                  WHERE analysis_id = '00000000-0000-4000-8000-0000000228b1'))
        AND EXISTS (SELECT 1 FROM analysis.hypotheses
                    WHERE id = '00000000-0000-4000-8000-0000000229b2'
                      AND customer_id = '00000000-0000-4000-8000-0000000180b1'
                      AND NOT EXISTS (SELECT 1 FROM products.products
                                      WHERE hypothesis_id = '00000000-0000-4000-8000-0000000229b2'))
        AND EXISTS (SELECT 1 FROM analysis.analyses
                    WHERE id = '00000000-0000-4000-8000-0000000228a1'
                      AND customer_id = '00000000-0000-4000-8000-0000000180a1'
                      AND NOT EXISTS (SELECT 1 FROM analysis.hypotheses
                                      WHERE analysis_id = '00000000-0000-4000-8000-0000000228a1'))
        AND EXISTS (SELECT 1 FROM analysis.hypotheses
                    WHERE id = '00000000-0000-4000-8000-0000000229a1'
                      AND customer_id = '00000000-0000-4000-8000-0000000180a1'
                      AND NOT EXISTS (SELECT 1 FROM products.products
                                      WHERE hypothesis_id = '00000000-0000-4000-8000-0000000229a1'))
        AND EXISTS (SELECT 1 FROM analysis.hypotheses
                    WHERE id = '00000000-0000-4000-8000-0000000189a1'
                      AND customer_id = '00000000-0000-4000-8000-0000000180a1')
        AND EXISTS (SELECT 1 FROM products.products
                    WHERE id = '00000000-0000-4000-8000-000000018ba1'
                      AND customer_id = '00000000-0000-4000-8000-0000000180a1'))
       AS ok
\gset
ROLLBACK;
\if :ok
  \echo 'PASS 6: negative/positive targets exist, are free and are foreign'
\else
  \echo 'FAIL 6: a target is missing, occupied or in the wrong tenant'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0022 tenant-move checks FAILED'; END $$;
\else
  \echo 'ALL 0022 TENANT-MOVE CHECKS PASSED'
\endif
