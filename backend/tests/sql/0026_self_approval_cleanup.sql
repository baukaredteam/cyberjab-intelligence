-- Remove the synthetic 0026 author audit fixtures (run as cyberjab_migrator).
--
-- Only the three fixed audit rows are removed. Approval probe writes are all
-- rolled back, so no approval history exists. Audit history is immutable for
-- every role, so the trigger is disabled for the delete and re-enabled in a
-- second transaction (PostgreSQL refuses to re-enable a trigger in a transaction
-- with pending trigger events).
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0026_self_approval_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE governance.audit_events
  DISABLE TRIGGER trg_governance_audit_events_immutable;
DELETE FROM governance.audit_events
WHERE id IN (
  '00000000-0000-4000-8000-0000000261a1',
  '00000000-0000-4000-8000-0000000261a2',
  '00000000-0000-4000-8000-0000000261a3',
  '00000000-0000-4000-8000-0000000261a4',
  '00000000-0000-4000-8000-0000000261a5');
COMMIT;

BEGIN;
ALTER TABLE governance.audit_events
  ENABLE TRIGGER trg_governance_audit_events_immutable;
COMMIT;

SELECT count(*) AS leftover_0026_audit_rows
FROM governance.audit_events
WHERE correlation_id = 'fixture-0026';
