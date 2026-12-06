-- Remove the synthetic 0020 probe fixtures (run as cyberjab_migrator).
--
-- The probes only write inside rolled-back transactions, but the seed rows are
-- committed so the app-role session can see them. This cleanup removes exactly
-- those fixed ids and nothing seeded by 0018; run it before
-- 0018_pointer_ties_cleanup.sql, because the 0020 analyses reference the 0018
-- match revisions.
--
-- Immutable triggers must be disabled to delete seeded history. PostgreSQL
-- refuses to re-enable a trigger in a transaction that has pending trigger
-- events, so the work is split into two transactions: if the delete fails, the
-- DISABLE is rolled back with it and immutability stays on.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0020_residual_ties_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE analysis.hypothesis_revisions
  DISABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;
ALTER TABLE products.product_revisions
  DISABLE TRIGGER trg_products_product_revisions_immutable;
ALTER TABLE customers.pir_revisions
  DISABLE TRIGGER trg_customers_pir_revisions_immutable;
ALTER TABLE customers.inventory_revisions
  DISABLE TRIGGER trg_customers_inventory_revisions_immutable;
ALTER TABLE relevance.match_revisions
  DISABLE TRIGGER trg_relevance_match_revisions_immutable;

-- Pointers first: the deferred FK still checks at commit.
UPDATE analysis.hypotheses
SET current_revision_id = NULL
WHERE id IN (
  '00000000-0000-4000-8000-0000000189a1',
  '00000000-0000-4000-8000-0000000189a2',
  '00000000-0000-4000-8000-0000000189b1');

UPDATE products.products
SET current_revision_id = NULL
WHERE id IN (
  '00000000-0000-4000-8000-000000018ba1',
  '00000000-0000-4000-8000-000000018ba2',
  '00000000-0000-4000-8000-000000018bb1');

DELETE FROM products.product_revisions
WHERE product_id IN (
  '00000000-0000-4000-8000-000000018ba1',
  '00000000-0000-4000-8000-000000018ba2',
  '00000000-0000-4000-8000-000000018bb1');

DELETE FROM products.products
WHERE id IN (
  '00000000-0000-4000-8000-000000018ba1',
  '00000000-0000-4000-8000-000000018ba2',
  '00000000-0000-4000-8000-000000018bb1');

DELETE FROM analysis.hypothesis_revisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000189a1',
  '00000000-0000-4000-8000-0000000189a2',
  '00000000-0000-4000-8000-0000000189b1');

DELETE FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000189a1',
  '00000000-0000-4000-8000-0000000189a2',
  '00000000-0000-4000-8000-0000000189b1');

DELETE FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000188a1',
  '00000000-0000-4000-8000-0000000188a2',
  '00000000-0000-4000-8000-0000000188b1');

-- The inherited mismatched chain the S2 probe uses.
DELETE FROM relevance.match_reasons
WHERE match_revision_id = '00000000-0000-4000-8000-0000000184c1';

DELETE FROM relevance.match_revisions
WHERE id = '00000000-0000-4000-8000-0000000184c1';

DELETE FROM customers.pir_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000186a1',
  '00000000-0000-4000-8000-0000000186b1');

DELETE FROM customers.inventory_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000187a1',
  '00000000-0000-4000-8000-0000000187b1');

DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000195a1',
  '00000000-0000-4000-8000-0000000195b1');

COMMIT;

BEGIN;

ALTER TABLE relevance.match_revisions
  ENABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE customers.inventory_revisions
  ENABLE TRIGGER trg_customers_inventory_revisions_immutable;
ALTER TABLE customers.pir_revisions
  ENABLE TRIGGER trg_customers_pir_revisions_immutable;
ALTER TABLE products.product_revisions
  ENABLE TRIGGER trg_products_product_revisions_immutable;
ALTER TABLE analysis.hypothesis_revisions
  ENABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;

COMMIT;

SELECT count(*) AS leftover_0020_users
FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000195a1',
  '00000000-0000-4000-8000-0000000195b1');
