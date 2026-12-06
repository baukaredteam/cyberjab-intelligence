-- Remove the synthetic 0018 probe fixtures (run as cyberjab_migrator).
--
-- The probes only write inside rolled-back transactions, but the seed rows are
-- committed so the app-role session can see them. This cleanup removes exactly
-- those rows, so a later full test run sees the database it had before.
--
-- Immutable triggers must be disabled to delete seeded history. PostgreSQL
-- refuses to re-enable a trigger in a transaction that has pending trigger
-- events, so the work is split into two transactions: if the delete fails, the
-- DISABLE is rolled back with it and immutability stays on. Only a migrator
-- test session runs this file, and no other writer should run between them.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0018_pointer_ties_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE relevance.match_reasons
  DISABLE TRIGGER trg_relevance_match_reasons_immutable;
ALTER TABLE relevance.match_revisions
  DISABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE customers.profile_revisions
  DISABLE TRIGGER trg_customers_profile_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;

-- Pointers must be cleared before their immutable revisions can go. Matches
-- against a probe report are removed too: a recompute may have created them
-- for a fixture tenant before the probe ran.
UPDATE relevance.matches
SET current_revision_id = NULL,
    effective_revision_id = NULL
WHERE customer_id IN (
        '00000000-0000-4000-8000-0000000180a1',
        '00000000-0000-4000-8000-0000000180b1')
   OR report_id IN (
        '00000000-0000-4000-8000-0000000181a1',
        '00000000-0000-4000-8000-0000000181a2',
        '00000000-0000-4000-8000-0000000181b1');

DELETE FROM relevance.match_reasons
WHERE match_revision_id IN (
  SELECT id FROM relevance.match_revisions
  WHERE customer_id IN (
          '00000000-0000-4000-8000-0000000180a1',
          '00000000-0000-4000-8000-0000000180b1')
     OR report_id IN (
          '00000000-0000-4000-8000-0000000181a1',
          '00000000-0000-4000-8000-0000000181a2',
          '00000000-0000-4000-8000-0000000181b1'));

DELETE FROM relevance.match_revisions
WHERE customer_id IN (
        '00000000-0000-4000-8000-0000000180a1',
        '00000000-0000-4000-8000-0000000180b1')
   OR report_id IN (
        '00000000-0000-4000-8000-0000000181a1',
        '00000000-0000-4000-8000-0000000181a2',
        '00000000-0000-4000-8000-0000000181b1');

DELETE FROM relevance.matches
WHERE customer_id IN (
        '00000000-0000-4000-8000-0000000180a1',
        '00000000-0000-4000-8000-0000000180b1')
   OR report_id IN (
        '00000000-0000-4000-8000-0000000181a1',
        '00000000-0000-4000-8000-0000000181a2',
        '00000000-0000-4000-8000-0000000181b1');

DELETE FROM customers.profile_revisions
WHERE customer_id IN (
        '00000000-0000-4000-8000-0000000180a1',
        '00000000-0000-4000-8000-0000000180b1');

DELETE FROM intelligence.report_revisions
WHERE report_id IN (
        '00000000-0000-4000-8000-0000000181a1',
        '00000000-0000-4000-8000-0000000181a2',
        '00000000-0000-4000-8000-0000000181b1');

DELETE FROM intelligence.reports
WHERE id IN (
        '00000000-0000-4000-8000-0000000181a1',
        '00000000-0000-4000-8000-0000000181a2',
        '00000000-0000-4000-8000-0000000181b1');

DELETE FROM customers.organizations
WHERE id IN (
        '00000000-0000-4000-8000-0000000180a1',
        '00000000-0000-4000-8000-0000000180b1');

COMMIT;

BEGIN;

ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE customers.profile_revisions
  ENABLE TRIGGER trg_customers_profile_revisions_immutable;
ALTER TABLE relevance.match_revisions
  ENABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE relevance.match_reasons
  ENABLE TRIGGER trg_relevance_match_reasons_immutable;

COMMIT;

SELECT count(*) AS leftover_0018_orgs
FROM customers.organizations
WHERE id IN (
        '00000000-0000-4000-8000-0000000180a1',
        '00000000-0000-4000-8000-0000000180b1');
