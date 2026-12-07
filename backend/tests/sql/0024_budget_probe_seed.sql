-- Synthetic fixture for the 0024 budget probes (run as cyberjab_migrator).
--
-- One isolated account keeps the probe away from the `mock-intelligence`
-- account the application uses. Fixed key makes reruns idempotent.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0024_budget_probe_seed.sql

\set ON_ERROR_STOP on

INSERT INTO operations.budget_accounts (
  scope_key, period_start, period_end, limit_units, used_units)
VALUES (
  '0024-probe-budget',
  '2026-01-01T00:00:00Z',
  '2026-02-01T00:00:00Z',
  5,
  0)
ON CONFLICT (scope_key) DO UPDATE
SET period_start = EXCLUDED.period_start,
    period_end = EXCLUDED.period_end,
    limit_units = EXCLUDED.limit_units,
    used_units = EXCLUDED.used_units;

SELECT (count(*) = 1) AS ok
FROM operations.budget_accounts
WHERE scope_key = '0024-probe-budget'
  AND limit_units = 5
  AND used_units = 0
\gset
\if :ok
  \echo 'PASS seed: the migrator inserted the 0024 probe account'
\else
  \echo 'FAIL seed: the 0024 probe account is missing or not reset'
  DO $$ BEGIN RAISE EXCEPTION '0024 seed FAILED'; END $$;
\endif
