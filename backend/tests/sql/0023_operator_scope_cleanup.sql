-- Remove the synthetic 0023 probe fixtures (run as cyberjab_migrator).
--
-- The probe leaves two committed revisions in intelligence.* (plus their
-- source refs) and the seed leaves one job, one adapter call and one event.
-- Report/source history is append-only for every role, so the immutable
-- triggers are disabled for the delete and re-enabled in a second transaction:
-- PostgreSQL refuses to re-enable a trigger in a transaction that has pending
-- trigger events, and a failed delete rolls the DISABLE back with it.
--
-- Only rows under the 0023 probe namespace are removed; the probe's own writes
-- outside those names are all rolled back.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0023_operator_scope_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE intelligence.source_refs
  DISABLE TRIGGER trg_intelligence_source_refs_immutable;

DELETE FROM intelligence.source_refs
WHERE report_revision_id IN (
  SELECT rr.id
  FROM intelligence.report_revisions rr
  JOIN intelligence.reports r ON r.id = rr.report_id
  WHERE r.source_key LIKE '0023-probe-%');

DELETE FROM intelligence.report_revisions
WHERE report_id IN (
  SELECT r.id FROM intelligence.reports r
  WHERE r.source_key LIKE '0023-probe-%');

DELETE FROM intelligence.reports
WHERE source_key LIKE '0023-probe-%';

DELETE FROM operations.outbox_events
WHERE job_id IN (
  '00000000-0000-4000-8000-0000002301a1');

DELETE FROM operations.adapter_calls
WHERE job_id IN (
  '00000000-0000-4000-8000-0000002301a1');

DELETE FROM operations.ingestion_jobs
WHERE id IN (
  '00000000-0000-4000-8000-0000002301a1');

COMMIT;

BEGIN;

ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE intelligence.source_refs
  ENABLE TRIGGER trg_intelligence_source_refs_immutable;

COMMIT;

SELECT count(*) AS leftover_0023_reports
FROM intelligence.reports
WHERE source_key LIKE '0023-probe-%';

SELECT count(*) AS leftover_0023_jobs
FROM operations.ingestion_jobs
WHERE id = '00000000-0000-4000-8000-0000002301a1';
