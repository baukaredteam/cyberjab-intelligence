-- Remove the synthetic 0031 delivery fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction
-- (PostgreSQL refuses to re-enable a trigger in a transaction with pending
-- trigger events). The delete is scoped to the fixed 0031 UUID family, never to
-- rows from 0001-0030.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0031_delivery_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE products.feedback_tasks
  DISABLE TRIGGER trg_products_feedback_tasks_immutable;
ALTER TABLE products.deliveries
  DISABLE TRIGGER trg_products_deliveries_immutable;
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

DELETE FROM products.feedback_tasks
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310b1');
DELETE FROM products.deliveries
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310b1');
DELETE FROM products.export_artifacts
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310b1');
DELETE FROM products.product_revisions
WHERE product_id IN (
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319b1');
DELETE FROM products.products
WHERE id IN (
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319b1');
DELETE FROM review.review_decisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000317a1',
  '00000000-0000-4000-8000-0000000317b1');
DELETE FROM analysis.hypothesis_revisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000317a1',
  '00000000-0000-4000-8000-0000000317b1');
DELETE FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000317a1',
  '00000000-0000-4000-8000-0000000317b1');
DELETE FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000316a1',
  '00000000-0000-4000-8000-0000000316b1');
DELETE FROM relevance.match_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000314a1',
  '00000000-0000-4000-8000-0000000314b1');
DELETE FROM relevance.matches
WHERE id IN (
  '00000000-0000-4000-8000-0000000313a1',
  '00000000-0000-4000-8000-0000000313b1');
DELETE FROM intelligence.source_refs
WHERE id = '00000000-0000-4000-8000-0000000311c1';
DELETE FROM intelligence.report_revisions
WHERE report_id IN (
  '00000000-0000-4000-8000-0000000311a1',
  '00000000-0000-4000-8000-0000000311b1');
DELETE FROM intelligence.reports
WHERE id IN (
  '00000000-0000-4000-8000-0000000311a1',
  '00000000-0000-4000-8000-0000000311b1');
DELETE FROM customers.profile_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000315a1',
  '00000000-0000-4000-8000-0000000315b1');
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310b1');
DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000312a1',
  '00000000-0000-4000-8000-0000000312a2');
COMMIT;

BEGIN;
ALTER TABLE products.feedback_tasks
  ENABLE TRIGGER trg_products_feedback_tasks_immutable;
ALTER TABLE products.deliveries
  ENABLE TRIGGER trg_products_deliveries_immutable;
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

\echo '0031 delivery fixtures removed'
