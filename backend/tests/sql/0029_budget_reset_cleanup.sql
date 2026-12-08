-- Cleanup for the 0029 provider-budget probes (run as cyberjab_migrator).
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0029_budget_reset_cleanup.sql

\set ON_ERROR_STOP on

DELETE FROM operations.provider_reset_windows
WHERE scope_key = '0029-probe-budget';

DELETE FROM operations.budget_ledger_entries
WHERE account_id IN (
  SELECT id FROM operations.budget_accounts WHERE scope_key = '0029-probe-budget'
);

DELETE FROM operations.adapter_calls
WHERE job_id IN (
  SELECT id FROM operations.ingestion_jobs
  WHERE idempotency_key LIKE '0029-probe:%'
);

DELETE FROM operations.ingestion_jobs
WHERE idempotency_key LIKE '0029-probe:%';

DELETE FROM operations.budget_accounts
WHERE scope_key = '0029-probe-budget';

SELECT (count(*) = 0) AS ok
FROM operations.budget_accounts
WHERE scope_key = '0029-probe-budget'
\gset
\if :ok
  \echo 'PASS cleanup: the 0029 probe fixture is gone'
\else
  \echo 'FAIL cleanup: the 0029 probe account remains'
  DO $$ BEGIN RAISE EXCEPTION '0029 cleanup FAILED'; END $$;
\endif
