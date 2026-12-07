-- Remove the synthetic 0022 probe fixtures (run as cyberjab_migrator).
--
-- Run BEFORE 0020_residual_ties_cleanup.sql and 0018_pointer_ties_cleanup.sql:
-- the 0022 analyses hang off the 0018 tenants, and the 0018 cleanup deletes
-- those organizations. Only the rows this file seeded are removed; the probe
-- script writes nothing outside rolled-back transactions.
--
-- Immutable triggers must be disabled to delete the seeded match/report
-- history. PostgreSQL refuses to re-enable a trigger in a transaction that has
-- pending trigger events, so the work is split into two transactions: if the
-- delete fails, the DISABLE is rolled back with it and immutability stays on.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0022_tenant_move_guard_cleanup.sql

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
  '00000000-0000-4000-8000-0000000223a1',
  '00000000-0000-4000-8000-0000000223a2',
  '00000000-0000-4000-8000-0000000223b1',
  '00000000-0000-4000-8000-0000000223b2');

DELETE FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000229a1',
  '00000000-0000-4000-8000-0000000229b2');

DELETE FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000228a1',
  '00000000-0000-4000-8000-0000000228a2',
  '00000000-0000-4000-8000-0000000228b1',
  '00000000-0000-4000-8000-0000000228b2');

DELETE FROM relevance.match_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000224a1',
  '00000000-0000-4000-8000-0000000224a2',
  '00000000-0000-4000-8000-0000000224b1',
  '00000000-0000-4000-8000-0000000224b2');

DELETE FROM relevance.matches
WHERE id IN (
  '00000000-0000-4000-8000-0000000223a1',
  '00000000-0000-4000-8000-0000000223a2',
  '00000000-0000-4000-8000-0000000223b1',
  '00000000-0000-4000-8000-0000000223b2');

DELETE FROM intelligence.report_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000222a1',
  '00000000-0000-4000-8000-0000000222a2',
  '00000000-0000-4000-8000-0000000222b1',
  '00000000-0000-4000-8000-0000000222b2');

DELETE FROM intelligence.reports
WHERE id IN (
  '00000000-0000-4000-8000-0000000221a1',
  '00000000-0000-4000-8000-0000000221a2',
  '00000000-0000-4000-8000-0000000221b1',
  '00000000-0000-4000-8000-0000000221b2');

COMMIT;

BEGIN;

ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE relevance.match_revisions
  ENABLE TRIGGER trg_relevance_match_revisions_immutable;

COMMIT;

SELECT count(*) AS leftover_0022_analyses
FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000228a1',
  '00000000-0000-4000-8000-0000000228a2',
  '00000000-0000-4000-8000-0000000228b1',
  '00000000-0000-4000-8000-0000000228b2');
