-- Remove the synthetic 0046 HUNT_REPORT fixtures (run as migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0046_hunt_report_cleanup.sql
--
-- Only the fixed 0046 UUID family (customers 106a00/106b00) is deleted. The
-- probe writes only inside a rolled-back transaction, so no product rows remain.

\set ON_ERROR_STOP on

BEGIN;

DELETE FROM identity.user_roles
WHERE user_id IN ('00000000-0000-4000-8000-000000106a01',
                  '00000000-0000-4000-8000-000000106a02',
                  '00000000-0000-4000-8000-000000106b01');
DELETE FROM identity.customer_access
WHERE user_id IN ('00000000-0000-4000-8000-000000106a01',
                  '00000000-0000-4000-8000-000000106a02',
                  '00000000-0000-4000-8000-000000106b01')
   OR customer_id IN ('00000000-0000-4000-8000-000000106a00',
                      '00000000-0000-4000-8000-000000106b00');
DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000106a01',
             '00000000-0000-4000-8000-000000106a02',
             '00000000-0000-4000-8000-000000106b01');
DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000106a00',
             '00000000-0000-4000-8000-000000106b00');

COMMIT;

\echo '0046 cleanup: synthetic fixtures removed'
