-- Remove the synthetic 0041 link fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled afterwards. The delete is
-- scoped to the fixed 0041 UUID family, never to rows from 0001-0040.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0041_link_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE intel.feed_report_link_events
  DISABLE TRIGGER trg_intel_feed_report_link_events_immutable;
ALTER TABLE intel.feed_items
  DISABLE TRIGGER trg_intel_feed_items_immutable;
ALTER TABLE intel.feed_sources
  DISABLE TRIGGER trg_intel_feed_sources_immutable;
ALTER TABLE intel.mcp_sources
  DISABLE TRIGGER trg_intel_mcp_sources_immutable;
ALTER TABLE intelligence.source_refs
  DISABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM intel.feed_report_link_events
WHERE id IN (
  '00000000-0000-4000-8000-0000000414a1',
  '00000000-0000-4000-8000-0000000414a2',
  '00000000-0000-4000-8000-0000000414b1');
DELETE FROM intel.feed_items
WHERE id IN (
  '00000000-0000-4000-8000-0000000413a1',
  '00000000-0000-4000-8000-0000000413b1');
DELETE FROM intel.feed_sources
WHERE id IN (
  '00000000-0000-4000-8000-0000000411b1',
  '00000000-0000-4000-8000-0000000411c1');
DELETE FROM intel.mcp_sources
WHERE id IN (
  '00000000-0000-4000-8000-0000000410a1',
  '00000000-0000-4000-8000-0000000410b1');
DELETE FROM intelligence.source_refs
WHERE id IN ('00000000-0000-4000-8000-0000000412b1');
DELETE FROM intelligence.report_revisions
WHERE id IN ('00000000-0000-4000-8000-0000000412a1');
DELETE FROM intelligence.reports
WHERE id IN ('00000000-0000-4000-8000-0000000411a1');
COMMIT;

BEGIN;
ALTER TABLE intel.feed_report_link_events
  ENABLE TRIGGER trg_intel_feed_report_link_events_immutable;
ALTER TABLE intel.feed_items
  ENABLE TRIGGER trg_intel_feed_items_immutable;
ALTER TABLE intel.feed_sources
  ENABLE TRIGGER trg_intel_feed_sources_immutable;
ALTER TABLE intel.mcp_sources
  ENABLE TRIGGER trg_intel_mcp_sources_immutable;
ALTER TABLE intelligence.source_refs
  ENABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
COMMIT;

BEGIN;
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-000000041a00',
  '00000000-0000-4000-8000-000000041b00');
COMMIT;
