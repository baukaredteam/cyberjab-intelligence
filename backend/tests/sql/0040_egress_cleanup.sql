-- Remove the synthetic 0040 egress fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled afterwards. The delete is
-- scoped to the fixed 0040 UUID family, never to rows from 0001-0039.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0040_egress_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE intel.mcp_egress_audit
  DISABLE TRIGGER trg_intel_mcp_egress_audit_immutable;
ALTER TABLE intel.mcp_sources
  DISABLE TRIGGER trg_intel_mcp_sources_immutable;

DELETE FROM intel.mcp_egress_audit
WHERE id IN (
  '00000000-0000-4000-8000-0000000402a1',
  '00000000-0000-4000-8000-0000000402b1');
DELETE FROM intel.mcp_sources
WHERE id IN (
  '00000000-0000-4000-8000-000000040a01',
  '00000000-0000-4000-8000-000000040b01');
COMMIT;

BEGIN;
ALTER TABLE intel.mcp_egress_audit
  ENABLE TRIGGER trg_intel_mcp_egress_audit_immutable;
ALTER TABLE intel.mcp_sources
  ENABLE TRIGGER trg_intel_mcp_sources_immutable;
COMMIT;

BEGIN;
DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000405a1',
  '00000000-0000-4000-8000-0000000405a2');
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-000000040a00',
  '00000000-0000-4000-8000-000000040b00');
COMMIT;
