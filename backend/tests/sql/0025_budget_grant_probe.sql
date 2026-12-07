-- Non-vacuity probes for migration 0025 (run as cyberjab_app, never migrator).
--
-- On 0024 the account still has table-level INSERT/UPDATE: the table-level
-- UPDATE check is true, INSERT is true, and `UPDATE limit_units` succeeds. On
-- 0025 table-level INSERT/UPDATE are gone, `limit_units` is migrator-only and
-- `used_units` is writable through its column grant.
--
-- The probe uses the migration-created `mock-intelligence` account and rolls
-- back every write.
--
-- Usage:
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0025_budget_grant_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0025 budget column-grant probes =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- 1. The final grant matrix: SELECT + column UPDATE(used_units) only.
SELECT (has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'SELECT')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'UPDATE')
        AND has_column_privilege('cyberjab_app', 'operations.budget_accounts', 'used_units', 'UPDATE')
        AND NOT has_column_privilege('cyberjab_app', 'operations.budget_accounts', 'limit_units', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'DELETE')) AS ok
\gset
\if :ok
  \echo 'PASS 1: budget_accounts grant is SELECT + UPDATE(used_units)'
\else
  \echo 'FAIL 1: budget_accounts grant matrix is not the 0025 one'
  \set failed true
\endif

-- 2. Raising the ceiling is denied by the missing column grant.
BEGIN;
SET LOCAL app.operator = 'true';
UPDATE operations.budget_accounts SET limit_units = limit_units + 100000
WHERE scope_key = 'mock-intelligence';
\set p2_state :SQLSTATE
ROLLBACK;
SELECT (:'p2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 2: app cannot raise limit_units (42501)'
\else
  \echo 'FAIL 2: app changed limit_units (state=' :p2_state ')'
  \set failed true
\endif

-- 3. The legitimate counter path still works and is rolled back.
BEGIN;
SET LOCAL app.operator = 'true';
UPDATE operations.budget_accounts SET used_units = used_units + 0
WHERE scope_key = 'mock-intelligence';
\set p3_count :ROW_COUNT
ROLLBACK;
SELECT (:'p3_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 3: app may move used_units through the column grant'
\else
  \echo 'FAIL 3: app could not move used_units (rows=' :p3_count ')'
  \set failed true
\endif

-- 4. The ledger stays append-only.
SELECT (has_table_privilege('cyberjab_app', 'operations.budget_ledger_entries', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_ledger_entries', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_ledger_entries', 'DELETE')) AS ok
\gset
\if :ok
  \echo 'PASS 4: budget ledger stays append-only'
\else
  \echo 'FAIL 4: budget ledger grants changed'
  \set failed true
\endif

\if :failed
  DO $$ BEGIN RAISE EXCEPTION '0025 budget-grant checks FAILED'; END $$;
\else
  \echo 'ALL 0025 BUDGET-GRANT CHECKS PASSED'
\endif
