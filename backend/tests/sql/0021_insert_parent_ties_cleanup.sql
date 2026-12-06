-- Remove the synthetic 0021 probe fixtures (run as cyberjab_migrator).
--
-- Run BEFORE 0020_residual_ties_cleanup.sql and 0018_pointer_ties_cleanup.sql:
-- the 0021 analyses hang off the 0018 tenants and the 0018 cleanup deletes
-- those organizations. Only the rows this file seeded are removed; the probe
-- script writes nothing outside rolled-back transactions.
--
-- Immutable triggers must be disabled to delete seeded history. PostgreSQL
-- refuses to re-enable a trigger in a transaction that has pending trigger
-- events, so the work is split into two transactions: if the delete fails, the
-- DISABLE is rolled back with it and immutability stays on.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0021_insert_parent_ties_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE relevance.match_revisions
  DISABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;

UPDATE relevance.matches
SET current_revision_id = NULL,
    effective_revision_id = NULL
WHERE id IN (
  '00000000-0000-4000-8000-0000000183a3',
  '00000000-0000-4000-8000-0000000183a4',
  '00000000-0000-4000-8000-0000000183b2',
  '00000000-0000-4000-8000-0000000183b3');

DELETE FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000189a3',
  '00000000-0000-4000-8000-0000000189b2');

DELETE FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000188a3',
  '00000000-0000-4000-8000-0000000188a4',
  '00000000-0000-4000-8000-0000000188b2',
  '00000000-0000-4000-8000-0000000188b3');

DELETE FROM relevance.match_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000184a3',
  '00000000-0000-4000-8000-0000000184a4',
  '00000000-0000-4000-8000-0000000184b2',
  '00000000-0000-4000-8000-0000000184b3');

DELETE FROM relevance.matches
WHERE id IN (
  '00000000-0000-4000-8000-0000000183a3',
  '00000000-0000-4000-8000-0000000183a4',
  '00000000-0000-4000-8000-0000000183b2',
  '00000000-0000-4000-8000-0000000183b3');

DELETE FROM intelligence.report_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000182a3',
  '00000000-0000-4000-8000-0000000182a4',
  '00000000-0000-4000-8000-0000000182b2',
  '00000000-0000-4000-8000-0000000182b3');

DELETE FROM intelligence.reports
WHERE id IN (
  '00000000-0000-4000-8000-0000000181a3',
  '00000000-0000-4000-8000-0000000181a4',
  '00000000-0000-4000-8000-0000000181b2',
  '00000000-0000-4000-8000-0000000181b3');

COMMIT;

BEGIN;

ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE relevance.match_revisions
  ENABLE TRIGGER trg_relevance_match_revisions_immutable;

COMMIT;

SELECT count(*) AS leftover_0021_analyses
FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000188a3',
  '00000000-0000-4000-8000-0000000188a4',
  '00000000-0000-4000-8000-0000000188b2',
  '00000000-0000-4000-8000-0000000188b3');
