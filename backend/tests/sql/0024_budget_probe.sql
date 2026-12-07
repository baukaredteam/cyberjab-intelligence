-- Non-vacuity probes for migration 0024 (run as cyberjab_app, never migrator).
--
-- On 0023 this file fails: operations.budget_accounts does not exist yet. On
-- 0024:
--   * without app.operator the runtime role sees no budget row and cannot
--     insert one (42501);
--   * with the GUC the probe account is visible and the counter/ledger path
--     works: RESERVATION +2, REVERSAL -1, sum(delta) = used_units = 1;
--   * the CHECK constraints reject used_units > limit_units, delta_units = 0
--     and an unknown reason with SQLSTATE 23514;
--   * the ledger is append-only for the runtime role (no UPDATE/DELETE grante);
--   * the account keeps UPDATE but never DELETE;
--   * both tables keep enabled+forced RLS and the two-policy set;
--   * the default `mock-intelligence` account exists (migration data).
--
-- All probe writes run in rolled-back transactions; the seed and cleanup files
-- own the committed fixture.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0024_budget_probe.sql

\set ON_ERROR_STOP on
\set failed false

\echo '== 0024 budget ledger and RLS probes =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- 1a. Without the GUC, RLS filters every account row.
SELECT (count(*) = 0) AS ok FROM operations.budget_accounts \gset
\if :ok
  \echo 'PASS 1a: budget_accounts is empty without app.operator (RLS filter)'
\else
  \echo 'FAIL 1a: app read budget_accounts without app.operator'
  \set failed true
\endif

-- 1b. Without the GUC, INSERT is refused by the WITH CHECK policy.
\set ON_ERROR_STOP off
BEGIN;
INSERT INTO operations.budget_accounts (
  scope_key, period_start, period_end, limit_units, used_units)
VALUES ('0024-probe-denied', now(), now() + interval '1 day', 1, 0);
\set p1b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p1b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 1b: account INSERT without app.operator rejected (42501)'
\else
  \echo 'FAIL 1b: account INSERT without app.operator allowed (state=' :p1b_state ')'
  \set failed true
\endif

-- 1c. Without the GUC the ledger is invisible too.
SELECT (count(*) = 0) AS ok FROM operations.budget_ledger_entries \gset
\if :ok
  \echo 'PASS 1c: budget_ledger_entries is empty without app.operator'
\else
  \echo 'FAIL 1c: app read the budget ledger without app.operator'
  \set failed true
\endif

-- 2a. With the GUC the seeded probe account is visible.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT coalesce(
  (SELECT id FROM operations.budget_accounts
   WHERE scope_key = '0024-probe-budget'),
  '00000000-0000-4000-8000-00000024ffff'::uuid) AS account_id
\gset
SELECT (count(*) = 1) AS ok
FROM operations.budget_accounts
WHERE id = :'account_id'
  AND scope_key = '0024-probe-budget'
\gset
\if :ok
  \echo 'PASS 2a: the probe account is visible with app.operator'
\else
  \echo 'FAIL 2a: the probe account is hidden even with app.operator'
  \set failed true
\endif

-- 2b. The ledger path balances: +2 reservation, -1 reversal, used = 1.
INSERT INTO operations.budget_ledger_entries (
  id, account_id, job_id, adapter_call_id, delta_units, reason)
VALUES
  ('00000000-0000-4000-8000-0000002402a1', :'account_id', NULL, NULL, 2, 'RESERVATION'),
  ('00000000-0000-4000-8000-0000002402a2', :'account_id', NULL, NULL, -1, 'REVERSAL');
UPDATE operations.budget_accounts
SET used_units = used_units + 1
WHERE id = :'account_id';
SELECT (sum(delta_units) = 1) AS ok
FROM operations.budget_ledger_entries
WHERE account_id = :'account_id'
\gset
\if :ok
  \echo 'PASS 2b: ledger sum is +1 after reservation and reversal'
\else
  \echo 'FAIL 2b: ledger sum is not +1'
  \set failed true
\endif
SELECT (used_units = 1) AS ok
FROM operations.budget_accounts
WHERE id = :'account_id'
\gset
\if :ok
  \echo 'PASS 2c: account used_units matches the ledger sum'
\else
  \echo 'FAIL 2c: account used_units drifted from the ledger'
  \set failed true
\endif
ROLLBACK;

-- 3a. The ceiling CHECK rejects used_units > limit_units.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
UPDATE operations.budget_accounts SET used_units = 6
WHERE scope_key = '0024-probe-budget';
\set p3a_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p3a_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS 3a: used_units above limit_units rejected (23514)'
\else
  \echo 'FAIL 3a: the ceiling CHECK did not fire (state=' :p3a_state ')'
  \set failed true
\endif

-- 3b. delta_units = 0 is rejected.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.budget_ledger_entries (
  id, account_id, delta_units, reason)
SELECT '00000000-0000-4000-8000-0000002403b1', id, 0, 'RESERVATION'
FROM operations.budget_accounts WHERE scope_key = '0024-probe-budget';
\set p3b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p3b_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS 3b: zero delta rejected (23514)'
\else
  \echo 'FAIL 3b: zero delta accepted (state=' :p3b_state ')'
  \set failed true
\endif

-- 3c. The reason set is closed.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.budget_ledger_entries (
  id, account_id, delta_units, reason)
SELECT '00000000-0000-4000-8000-0000002403c1', id, 1, 'SPEND'
FROM operations.budget_accounts WHERE scope_key = '0024-probe-budget';
\set p3c_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p3c_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS 3c: an unknown reason rejected (23514)'
\else
  \echo 'FAIL 3c: an unknown reason was accepted (state=' :p3c_state ')'
  \set failed true
\endif

-- 4a. Ledger history is append-only for the runtime role.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.budget_ledger_entries (
  id, account_id, delta_units, reason)
SELECT '00000000-0000-4000-8000-0000002404a1', id, 1, 'RESERVATION'
FROM operations.budget_accounts WHERE scope_key = '0024-probe-budget';
UPDATE operations.budget_ledger_entries SET delta_units = 2
WHERE id = '00000000-0000-4000-8000-0000002404a1';
\set p4a_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p4a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4a: ledger UPDATE denied (42501)'
\else
  \echo 'FAIL 4a: ledger UPDATE was allowed (state=' :p4a_state ')'
  \set failed true
\endif

\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
DELETE FROM operations.budget_ledger_entries;
\set p4b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p4b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4b: ledger DELETE denied (42501)'
\else
  \echo 'FAIL 4b: ledger DELETE was allowed (state=' :p4b_state ')'
  \set failed true
\endif

-- 4c. Account grants: SELECT + column UPDATE(used_units), never INSERT/DELETE
--     and never UPDATE(limit_units): the runtime role cannot raise its ceiling.
SELECT (has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'SELECT')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'UPDATE')
        AND has_column_privilege('cyberjab_app', 'operations.budget_accounts', 'used_units', 'UPDATE')
        AND NOT has_column_privilege('cyberjab_app', 'operations.budget_accounts', 'limit_units', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_accounts', 'DELETE')
        AND has_table_privilege('cyberjab_app', 'operations.budget_ledger_entries', 'SELECT')
        AND has_table_privilege('cyberjab_app', 'operations.budget_ledger_entries', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_ledger_entries', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'operations.budget_ledger_entries', 'DELETE')) AS ok
\gset
\if :ok
  \echo 'PASS 4c: budget grant matrix is least-privilege (column UPDATE only)'
\else
  \echo 'FAIL 4c: budget grants changed'
  \set failed true
\endif

-- 4d. The runtime role cannot raise the limit, but can move used_units.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
UPDATE operations.budget_accounts SET limit_units = limit_units + 100000
WHERE scope_key = '0024-probe-budget';
\set p4d_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p4d_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 4d: app cannot raise limit_units (42501)'
\else
  \echo 'FAIL 4d: app raised limit_units (state=' :p4d_state ')'
  \set failed true
\endif

BEGIN;
SET LOCAL app.operator = 'true';
UPDATE operations.budget_accounts SET used_units = used_units + 1
WHERE scope_key = '0024-probe-budget';
\set p4e_count :ROW_COUNT
ROLLBACK;
SELECT (:'p4e_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS 4e: app may move used_units (column grant, rolled back)'
\else
  \echo 'FAIL 4e: app could not move used_units (rows=' :p4e_count ')'
  \set failed true
\endif

-- 5a. Both tables keep enabled+forced RLS.
SELECT bool_and(relrowsecurity AND relforcerowsecurity) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'operations'
  AND c.relname IN ('budget_accounts', 'budget_ledger_entries')
\gset
\if :ok
  \echo 'PASS 5a: budget tables keep enabled+forced RLS'
\else
  \echo 'FAIL 5a: a budget table lost enabled+forced RLS'
  \set failed true
\endif

-- 5b. Each budget table has its migrator and operator policy.
SELECT (count(*) = 4
        AND count(*) FILTER (WHERE policyname LIKE '%\_migrator') = 2
        AND count(*) FILTER (WHERE policyname LIKE '%\_operator') = 2) AS ok
FROM pg_policies
WHERE schemaname = 'operations'
  AND tablename IN ('budget_accounts', 'budget_ledger_entries')
\gset
\if :ok
  \echo 'PASS 5b: two migrator and two operator policies are present'
\else
  \echo 'FAIL 5b: the budget policy set changed'
  \set failed true
\endif

-- 6. The migration created the single default account.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT (count(*) = 1) AS ok
FROM operations.budget_accounts
WHERE scope_key = 'mock-intelligence'
\gset
ROLLBACK;
\if :ok
  \echo 'PASS 6: the mock-intelligence account exists'
\else
  \echo 'FAIL 6: the mock-intelligence account is missing'
  \set failed true
\endif

\if :failed
  DO $$ BEGIN RAISE EXCEPTION '0024 budget checks FAILED'; END $$;
\else
  \echo 'ALL 0024 BUDGET CHECKS PASSED'
\endif
