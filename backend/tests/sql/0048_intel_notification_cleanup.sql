-- Remove the synthetic 0048 INTEL_NOTIFICATION / feedback_triage fixtures
-- (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0048_intel_notification_cleanup.sql
--
-- Only the fixed 0048 UUID family (customers 108a00/108b00) is deleted. The
-- probe writes only inside a rolled-back transaction, so no product rows remain.

\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE relevance.match_revisions
  DISABLE TRIGGER trg_relevance_match_revisions_immutable;

DELETE FROM relevance.match_revisions
WHERE customer_id IN ('00000000-0000-4000-8000-000000108a00',
                      '00000000-0000-4000-8000-000000108b00');

DELETE FROM relevance.matches
WHERE id IN ('00000000-0000-4000-8000-000000108301',
             '00000000-0000-4000-8000-000000108302');

SET CONSTRAINTS ALL IMMEDIATE;

ALTER TABLE relevance.match_revisions
  ENABLE TRIGGER trg_relevance_match_revisions_immutable;

ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM intelligence.report_revisions
WHERE id IN ('00000000-0000-4000-8000-000000108201',
             '00000000-0000-4000-8000-000000108202');

ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM intelligence.reports
WHERE id IN ('00000000-0000-4000-8000-000000108101',
             '00000000-0000-4000-8000-000000108102');

DELETE FROM identity.customer_access
WHERE customer_id IN ('00000000-0000-4000-8000-000000108a00',
                      '00000000-0000-4000-8000-000000108b00');

DELETE FROM identity.user_roles
WHERE user_id IN ('00000000-0000-4000-8000-000000108a01',
                  '00000000-0000-4000-8000-000000108a02',
                  '00000000-0000-4000-8000-000000108b01');

DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000108a01',
             '00000000-0000-4000-8000-000000108a02',
             '00000000-0000-4000-8000-000000108b01');

DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000108a00',
             '00000000-0000-4000-8000-000000108b00');

COMMIT;

\echo '0048 cleanup: synthetic fixtures removed'
