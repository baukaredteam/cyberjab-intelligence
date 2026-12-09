-- Remove the synthetic 0035 feed fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled afterwards. The delete is
-- scoped to the fixed 0035 UUID family, never to rows from 0001-0034.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0035_feed_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE intel.feed_item_ratings
  DISABLE TRIGGER trg_intel_feed_item_ratings_immutable;
ALTER TABLE intel.feed_items
  DISABLE TRIGGER trg_intel_feed_items_immutable;
ALTER TABLE intel.feed_sources
  DISABLE TRIGGER trg_intel_feed_sources_immutable;
ALTER TABLE intel.mcp_sources
  DISABLE TRIGGER trg_intel_mcp_sources_immutable;
ALTER TABLE governance.audit_events
  DISABLE TRIGGER trg_governance_audit_events_immutable;

DELETE FROM intel.feed_item_ratings
WHERE id IN (
  '00000000-0000-4000-8000-0000000354a1',
  '00000000-0000-4000-8000-0000000353a1');
DELETE FROM intel.feed_items
WHERE id IN (
  '00000000-0000-4000-8000-0000000352a1',
  '00000000-0000-4000-8000-0000000352b1');
DELETE FROM intel.feed_sources
WHERE id IN (
  '00000000-0000-4000-8000-0000000351a1',
  '00000000-0000-4000-8000-0000000351b1');
DELETE FROM intel.mcp_sources
WHERE id IN (
  '00000000-0000-4000-8000-0000000350a1',
  '00000000-0000-4000-8000-0000000350b1');
DELETE FROM governance.audit_events
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000350a0',
  '00000000-0000-4000-8000-0000000350b0');
COMMIT;

BEGIN;
ALTER TABLE intel.feed_item_ratings
  ENABLE TRIGGER trg_intel_feed_item_ratings_immutable;
ALTER TABLE intel.feed_items
  ENABLE TRIGGER trg_intel_feed_items_immutable;
ALTER TABLE intel.feed_sources
  ENABLE TRIGGER trg_intel_feed_sources_immutable;
ALTER TABLE intel.mcp_sources
  ENABLE TRIGGER trg_intel_mcp_sources_immutable;
ALTER TABLE governance.audit_events
  ENABLE TRIGGER trg_governance_audit_events_immutable;
COMMIT;

BEGIN;
DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000355a1',
  '00000000-0000-4000-8000-0000000355a2');
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000350a0',
  '00000000-0000-4000-8000-0000000350b0');
COMMIT;
