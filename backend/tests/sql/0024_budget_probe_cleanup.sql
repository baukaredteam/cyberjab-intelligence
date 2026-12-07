-- Remove the synthetic 0024 probe account and ledger rows (run as cyberjab_migrator).
--
-- Probe writes are rolled back; only the seed account can remain. Delete the
-- ledger first (FK), then the account. The default `mock-intelligence` account
-- belongs to the migration and is never touched.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0024_budget_probe_cleanup.sql

\set ON_ERROR_STOP on

DELETE FROM operations.budget_ledger_entries
WHERE account_id IN (
  SELECT id FROM operations.budget_accounts
  WHERE scope_key = '0024-probe-budget');

DELETE FROM operations.budget_accounts
WHERE scope_key = '0024-probe-budget';

SELECT count(*) AS leftover_0024_probe_accounts
FROM operations.budget_accounts
WHERE scope_key = '0024-probe-budget';
