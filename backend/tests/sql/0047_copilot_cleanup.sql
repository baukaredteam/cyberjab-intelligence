-- Remove the synthetic 0047 copilot fixtures (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0047_copilot_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;

SELECT set_config('app.copilot_purge', 'true', true);

DELETE FROM copilot.suggestions
WHERE customer_id IN ('00000000-0000-4000-8000-000000107a00',
                      '00000000-0000-4000-8000-000000107b00');

DELETE FROM copilot.messages
WHERE customer_id IN ('00000000-0000-4000-8000-000000107a00',
                      '00000000-0000-4000-8000-000000107b00');

DELETE FROM copilot.sessions
WHERE customer_id IN ('00000000-0000-4000-8000-000000107a00',
                      '00000000-0000-4000-8000-000000107b00');

DELETE FROM relevance.matches
WHERE id IN ('00000000-0000-4000-8000-000000107301',
             '00000000-0000-4000-8000-000000107302');

ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM intelligence.report_revisions
WHERE id IN ('00000000-0000-4000-8000-000000107201',
             '00000000-0000-4000-8000-000000107202');

ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM intelligence.reports
WHERE id IN ('00000000-0000-4000-8000-000000107101',
             '00000000-0000-4000-8000-000000107102');

DELETE FROM identity.customer_access
WHERE customer_id IN ('00000000-0000-4000-8000-000000107a00',
                      '00000000-0000-4000-8000-000000107b00');

DELETE FROM identity.user_roles
WHERE user_id IN ('00000000-0000-4000-8000-000000107a01',
                  '00000000-0000-4000-8000-000000107a02',
                  '00000000-0000-4000-8000-000000107b01');

DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000107a01',
             '00000000-0000-4000-8000-000000107a02',
             '00000000-0000-4000-8000-000000107b01');

DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000107a00',
             '00000000-0000-4000-8000-000000107b00');

COMMIT;

\echo '0047 cleanup: synthetic fixtures removed'
