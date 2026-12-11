-- Remove the synthetic 0042 projection fixtures (run as cyberjab_migrator).
--
-- Only the fixed 0042 UUID family is deleted. Immutable triggers are disabled
-- for the delete and re-enabled afterwards.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0042_tenant_report_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE intel.feed_report_link_events
  DISABLE TRIGGER trg_intel_feed_report_link_events_immutable;
ALTER TABLE intelligence.source_refs
  DISABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM relevance.matches
WHERE id = '00000000-0000-4000-8000-000000042301';
DELETE FROM intel.feed_report_link_events
WHERE id IN (
  '00000000-0000-4000-8000-000000042401',
  '00000000-0000-4000-8000-000000042402',
  '00000000-0000-4000-8000-000000042403',
  '00000000-0000-4000-8000-000000042404',
  '00000000-0000-4000-8000-000000042405');
DELETE FROM intelligence.source_refs
WHERE report_revision_id IN (
  '00000000-0000-4000-8000-000000042201',
  '00000000-0000-4000-8000-000000042202',
  '00000000-0000-4000-8000-000000042203',
  '00000000-0000-4000-8000-000000042204',
  '00000000-0000-4000-8000-000000042205',
  '00000000-0000-4000-8000-000000042206');
DELETE FROM intelligence.report_revisions
WHERE id IN (
  '00000000-0000-4000-8000-000000042201',
  '00000000-0000-4000-8000-000000042202',
  '00000000-0000-4000-8000-000000042203',
  '00000000-0000-4000-8000-000000042204',
  '00000000-0000-4000-8000-000000042205',
  '00000000-0000-4000-8000-000000042206');
DELETE FROM intelligence.reports
WHERE id IN (
  '00000000-0000-4000-8000-000000042101',
  '00000000-0000-4000-8000-000000042102',
  '00000000-0000-4000-8000-000000042103',
  '00000000-0000-4000-8000-000000042104');
COMMIT;

BEGIN;
ALTER TABLE intel.feed_report_link_events
  ENABLE TRIGGER trg_intel_feed_report_link_events_immutable;
ALTER TABLE intelligence.source_refs
  ENABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
COMMIT;

BEGIN;
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-000000042a00',
  '00000000-0000-4000-8000-000000042b00');
COMMIT;

\echo '0042 cleanup: synthetic fixtures removed'
