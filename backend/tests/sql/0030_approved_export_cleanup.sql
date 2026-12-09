-- Remove the synthetic 0030 export fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction
-- (PostgreSQL refuses to re-enable a trigger in a transaction with pending
-- trigger events). The delete is scoped to the fixed 0030 UUID family, never to
-- rows from 0001-0029.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0030_approved_export_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE products.export_artifacts
  DISABLE TRIGGER trg_products_export_artifacts_immutable;
ALTER TABLE products.product_revisions
  DISABLE TRIGGER trg_products_product_revisions_immutable;
ALTER TABLE analysis.hypothesis_revisions
  DISABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;
ALTER TABLE review.review_decisions
  DISABLE TRIGGER trg_review_review_decisions_immutable;
ALTER TABLE relevance.match_revisions
  DISABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE intelligence.source_refs
  DISABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE customers.profile_revisions
  DISABLE TRIGGER trg_customers_profile_revisions_immutable;

DELETE FROM products.export_artifacts
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000300b1');
DELETE FROM products.product_revisions
WHERE product_id IN (
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309b1');
DELETE FROM products.products
WHERE id IN (
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309b1');
DELETE FROM review.review_decisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000307a1',
  '00000000-0000-4000-8000-0000000307b1');
DELETE FROM analysis.hypothesis_revisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000307a1',
  '00000000-0000-4000-8000-0000000307b1');
DELETE FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000307a1',
  '00000000-0000-4000-8000-0000000307b1');
DELETE FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000306a1',
  '00000000-0000-4000-8000-0000000306b1');
DELETE FROM relevance.match_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000304a1',
  '00000000-0000-4000-8000-0000000304b1');
DELETE FROM relevance.matches
WHERE id IN (
  '00000000-0000-4000-8000-0000000303a1',
  '00000000-0000-4000-8000-0000000303b1');
DELETE FROM intelligence.source_refs
WHERE id = '00000000-0000-4000-8000-0000000301c1';
DELETE FROM intelligence.report_revisions
WHERE report_id IN (
  '00000000-0000-4000-8000-0000000301a1',
  '00000000-0000-4000-8000-0000000301b1');
DELETE FROM intelligence.reports
WHERE id IN (
  '00000000-0000-4000-8000-0000000301a1',
  '00000000-0000-4000-8000-0000000301b1');
DELETE FROM customers.profile_revisions
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000300b1');
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000300b1');
COMMIT;

BEGIN;
ALTER TABLE products.export_artifacts
  ENABLE TRIGGER trg_products_export_artifacts_immutable;
ALTER TABLE products.product_revisions
  ENABLE TRIGGER trg_products_product_revisions_immutable;
ALTER TABLE analysis.hypothesis_revisions
  ENABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;
ALTER TABLE review.review_decisions
  ENABLE TRIGGER trg_review_review_decisions_immutable;
ALTER TABLE relevance.match_revisions
  ENABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE intelligence.source_refs
  ENABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE customers.profile_revisions
  ENABLE TRIGGER trg_customers_profile_revisions_immutable;
COMMIT;

DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000302a1',
  '00000000-0000-4000-8000-0000000302a2');

SELECT (
  (SELECT count(*) FROM products.export_artifacts
   WHERE customer_id IN (
     '00000000-0000-4000-8000-0000000300a1',
     '00000000-0000-4000-8000-0000000300b1')) = 0
  AND (SELECT count(*) FROM products.products
       WHERE id IN (
         '00000000-0000-4000-8000-0000000309a1',
         '00000000-0000-4000-8000-0000000309b1')) = 0
  AND to_regclass('customers.organizations') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS cleanup: the 0030 fixture family is gone'
\else
  \echo 'FAIL cleanup: a 0030 fixture row remains'
  DO $$ BEGIN RAISE EXCEPTION '0030 cleanup FAILED'; END $$;
\endif
