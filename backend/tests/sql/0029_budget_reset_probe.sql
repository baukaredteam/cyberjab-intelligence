-- Non-vacuity probes for migration 0029 (run as cyberjab_app, never migrator).
--
-- On 0026 this file fails: the new columns/table do not exist. On 0029:
--   * the account carries the Toronto reset defaults and the abstract cost model;
--   * the ledger terminal_error set is closed and composite rows are accepted;
--   * provider_reset_windows is invisible without `app.operator`, refuses INSERT
--     without the GUC, enforces UNIQUE(scope_key, reset_at) and is append-only
--     for the runtime role;
--   * the frozen operator job status set is unchanged: `DEFERRED` is a derived
--     state (`deferred_until` on a FAILED job), not a new status value;
--   * `ck_budget_accounts_ceiling` and `used_units = sum(delta_units)` still hold.
--
-- All probe writes run in rolled-back transactions; the seed and cleanup files
-- own the committed fixture.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0029_budget_reset_probe.sql

\set ON_ERROR_STOP on
\set failed false

\echo '== 0029 provider budget and reset-window probes =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

-- 1. Schema contract: the new columns and the window table exist.
SELECT (
  (SELECT count(*) FROM information_schema.columns
   WHERE table_schema = 'operations' AND table_name = 'budget_accounts'
     AND column_name IN ('reset_timezone','reset_at','cost_model')) = 3
  AND (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'operations' AND table_name = 'budget_ledger_entries'
         AND column_name IN ('cost_code','tool_family','composite','terminal_error')) = 4
  AND (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'operations' AND table_name = 'ingestion_jobs'
         AND column_name = 'deferred_until') = 1
  AND (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'operations' AND table_name = 'provider_reset_windows'
         AND column_name IN ('scope_key','reset_at','timezone','used_units')) = 4
) AS ok \gset
\if :ok
  \echo 'PASS 1: the 0029 columns and provider_reset_windows exist'
\else
  \echo 'FAIL 1: a 0029 column or the window table is missing'
  \set failed true
\endif

-- 2. Defaults: Toronto timezone, abstract cost model, no reset yet.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT (reset_timezone = 'America/Toronto'
        AND cost_model = 'abstract-unit'
        AND reset_at IS NULL) AS ok
FROM operations.budget_accounts
WHERE scope_key = '0029-probe-budget'
\gset
\if :ok
  \echo 'PASS 2a: the probe account carries Toronto + abstract-unit defaults'
\else
  \echo 'FAIL 2a: the probe account defaults changed'
  \set failed true
\endif
SELECT coalesce(
  (SELECT id FROM operations.budget_accounts
   WHERE scope_key = '0029-probe-budget'),
  '00000000-0000-4000-8000-00000029ffff'::uuid) AS account_id
\gset
ROLLBACK;

-- 3a. The terminal_error set is closed.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.budget_ledger_entries (
  id, account_id, delta_units, reason, terminal_error)
VALUES ('00000000-0000-4000-8000-0000002903a1', :'account_id', 1,
        'RESERVATION', 'SPEND_LIMIT');
\set p3a_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p3a_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS 3a: an unknown terminal_error is rejected (23514)'
\else
  \echo 'FAIL 3a: an unknown terminal_error was accepted (state=' :p3a_state ')'
  \set failed true
\endif

-- 3b. A known terminal code is accepted.
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.budget_ledger_entries (
  id, account_id, delta_units, reason, terminal_error)
VALUES ('00000000-0000-4000-8000-0000002903b1', :'account_id', 1,
        'RESERVATION', 'CREDITS_REQUIRED');
SELECT (terminal_error = 'CREDITS_REQUIRED') AS ok
FROM operations.budget_ledger_entries
WHERE id = '00000000-0000-4000-8000-0000002903b1'
\gset
\if :ok
  \echo 'PASS 3b: a terminal code is accepted on a ledger row'
\else
  \echo 'FAIL 3b: a terminal code was not stored'
  \set failed true
\endif
ROLLBACK;

-- 4. A composite batch is one row with its cost facts.
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.budget_ledger_entries (
  id, account_id, delta_units, reason, cost_code, tool_family, composite)
VALUES ('00000000-0000-4000-8000-0000002904a1', :'account_id', 1,
        'RESERVATION', 'threat-batch', 'get_threat', true);
SELECT (delta_units = 1 AND composite AND tool_family = 'get_threat'
        AND cost_code = 'threat-batch' AND terminal_error = 'NONE') AS ok
FROM operations.budget_ledger_entries
WHERE id = '00000000-0000-4000-8000-0000002904a1'
\gset
\if :ok
  \echo 'PASS 4: one composite ledger row carries one unit and its cost facts'
\else
  \echo 'FAIL 4: the composite ledger row is wrong'
  \set failed true
\endif
ROLLBACK;

-- 5a. Without the GUC the window table hides a row that exists (RLS filter).
-- The seed lives in this transaction so the zero count proves the policy, not
-- an empty table.
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.provider_reset_windows (
  id, scope_key, reset_at, timezone, used_units)
VALUES ('00000000-0000-4000-8000-0000002905a1', '0029-probe-budget',
        '2026-12-11T05:00:00Z', 'America/Toronto', 0);
SELECT (count(*) = 1) AS seeded
FROM operations.provider_reset_windows
WHERE id = '00000000-0000-4000-8000-0000002905a1'
\gset
SET LOCAL app.operator = 'false';
SELECT (count(*) = 0) AS ok
FROM operations.provider_reset_windows
WHERE id = '00000000-0000-4000-8000-0000002905a1'
\gset
\if :seeded
  \if :ok
    \echo 'PASS 5a: provider_reset_windows hides a seeded row without app.operator'
  \else
    \echo 'FAIL 5a: the runtime role saw the seeded window without app.operator'
    \set failed true
  \endif
\else
  \echo 'FAIL 5a: the seeded window was invisible even with app.operator'
  \set failed true
\endif
ROLLBACK;

-- 5b. Without the GUC an INSERT is refused by the WITH CHECK policy.
\set ON_ERROR_STOP off
BEGIN;
INSERT INTO operations.provider_reset_windows (
  id, scope_key, reset_at, timezone, used_units)
VALUES ('00000000-0000-4000-8000-0000002905b1', '0029-probe-budget',
        '2026-12-08T05:00:00Z', 'America/Toronto', 0);
\set p5b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p5b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 5b: a window INSERT without app.operator is rejected (42501)'
\else
  \echo 'FAIL 5b: a window INSERT without app.operator was allowed (state=' :p5b_state ')'
  \set failed true
\endif

-- 6a. Two windows may coexist; the same (scope_key, reset_at) is unique.
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.provider_reset_windows (
  id, scope_key, reset_at, timezone, used_units)
VALUES
  ('00000000-0000-4000-8000-0000002906a1', '0029-probe-budget',
   '2026-12-08T05:00:00Z', 'America/Toronto', 1),
  ('00000000-0000-4000-8000-0000002906a2', '0029-probe-budget',
   '2026-12-09T05:00:00Z', 'America/Toronto', 0);
SELECT (count(*) = 2) AS ok
FROM operations.provider_reset_windows
WHERE scope_key = '0029-probe-budget'
\gset
\if :ok
  \echo 'PASS 6a: two distinct reset windows coexist'
\else
  \echo 'FAIL 6a: the two windows were not inserted'
  \set failed true
\endif
ROLLBACK;

\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.provider_reset_windows (
  id, scope_key, reset_at, timezone, used_units)
VALUES ('00000000-0000-4000-8000-0000002906a3', '0029-probe-budget',
        '2026-12-08T05:00:00Z', 'America/Toronto', 0)
ON CONFLICT DO NOTHING;
INSERT INTO operations.provider_reset_windows (
  id, scope_key, reset_at, timezone, used_units)
VALUES ('00000000-0000-4000-8000-0000002906a4', '0029-probe-budget',
        '2026-12-08T05:00:00Z', 'America/Toronto', 0);
\set p6b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p6b_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS 6b: a duplicate (scope_key, reset_at) is rejected (23505)'
\else
  \echo 'FAIL 6b: a duplicate window was accepted (state=' :p6b_state ')'
  \set failed true
\endif

-- 7. Window history is append-only for the runtime role.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.provider_reset_windows (
  id, scope_key, reset_at, timezone, used_units)
VALUES ('00000000-0000-4000-8000-0000002907a1', '0029-probe-budget',
        '2026-12-10T05:00:00Z', 'America/Toronto', 0);
UPDATE operations.provider_reset_windows SET used_units = 2
WHERE id = '00000000-0000-4000-8000-0000002907a1';
\set p7a_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p7a_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 7a: window UPDATE denied (42501)'
\else
  \echo 'FAIL 7a: window UPDATE was allowed (state=' :p7a_state ')'
  \set failed true
\endif

\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
DELETE FROM operations.provider_reset_windows;
\set p7b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p7b_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS 7b: window DELETE denied (42501)'
\else
  \echo 'FAIL 7b: window DELETE was allowed (state=' :p7b_state ')'
  \set failed true
\endif

-- 8. Window grants, RLS and policy set.
SELECT (has_table_privilege('cyberjab_app', 'operations.provider_reset_windows', 'SELECT')
        AND has_table_privilege('cyberjab_app', 'operations.provider_reset_windows', 'INSERT')
        AND NOT has_table_privilege('cyberjab_app', 'operations.provider_reset_windows', 'UPDATE')
        AND NOT has_table_privilege('cyberjab_app', 'operations.provider_reset_windows', 'DELETE')
        AND has_column_privilege('cyberjab_app', 'operations.budget_accounts', 'used_units', 'UPDATE')
        AND has_column_privilege('cyberjab_app', 'operations.budget_accounts', 'reset_at', 'UPDATE')
        AND NOT has_column_privilege('cyberjab_app', 'operations.budget_accounts', 'limit_units', 'UPDATE')) AS ok
\gset
\if :ok
  \echo 'PASS 8a: window and budget-account grants stay least-privilege'
\else
  \echo 'FAIL 8a: a grant widened or narrowed unexpectedly'
  \set failed true
\endif

SELECT bool_and(relrowsecurity AND relforcerowsecurity) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'operations' AND c.relname = 'provider_reset_windows'
\gset
\if :ok
  \echo 'PASS 8b: provider_reset_windows keeps enabled+forced RLS'
\else
  \echo 'FAIL 8b: provider_reset_windows lost forced RLS'
  \set failed true
\endif

SELECT (count(*) = 2
        AND count(*) FILTER (WHERE policyname = 'provider_reset_windows_migrator') = 1
        AND count(*) FILTER (WHERE policyname = 'provider_reset_windows_operator') = 1) AS ok
FROM pg_policies
WHERE schemaname = 'operations' AND tablename = 'provider_reset_windows'
\gset
\if :ok
  \echo 'PASS 8c: the window table has its migrator and operator policies'
\else
  \echo 'FAIL 8c: the window policy set changed'
  \set failed true
\endif

-- 9a. A FAILED job may carry the derived deferral marker.
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.ingestion_jobs (
  id, idempotency_key, dedupe_key, status, error_category, deferred_until)
VALUES ('00000000-0000-4000-8000-0000002909a1', '0029-probe:deferred',
        'probe-0029-deferred', 'FAILED', 'BUDGET_EXHAUSTED',
        '2030-01-01T05:00:00Z');
SELECT (deferred_until IS NOT NULL) AS ok
FROM operations.ingestion_jobs
WHERE id = '00000000-0000-4000-8000-0000002909a1'
\gset
\if :ok
  \echo 'PASS 9a: a FAILED job carries deferred_until (derived DEFERRED)'
\else
  \echo 'FAIL 9a: deferred_until was not stored'
  \set failed true
\endif
ROLLBACK;

-- 9b. The frozen operator status set is unchanged: DEFERRED is not a status.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.ingestion_jobs (
  id, idempotency_key, dedupe_key, status, deferred_until)
VALUES ('00000000-0000-4000-8000-0000002909b1', '0029-probe:status',
        'probe-0029-status', 'DEFERRED', '2030-01-01T05:00:00Z');
\set p9b_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p9b_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS 9b: DEFERRED is not a job status (23514); the operator enum is frozen'
\else
  \echo 'FAIL 9b: the job status set changed (state=' :p9b_state ')'
  \set failed true
\endif

-- 9c. Only a FAILED job may carry a deferral.
\set ON_ERROR_STOP off
BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.ingestion_jobs (
  id, idempotency_key, dedupe_key, status, deferred_until)
VALUES ('00000000-0000-4000-8000-0000002909c1', '0029-probe:queued',
        'probe-0029-queued', 'QUEUED', '2030-01-01T05:00:00Z');
\set p9c_state :SQLSTATE
ROLLBACK;
\set ON_ERROR_STOP on
SELECT (:'p9c_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS 9c: a QUEUED job cannot carry deferred_until (23514)'
\else
  \echo 'FAIL 9c: a QUEUED job carried a deferral (state=' :p9c_state ')'
  \set failed true
\endif

-- 10. The account ceiling and the ledger invariant are unchanged.
SELECT (pg_get_constraintdef(oid) LIKE '%used_units <= limit_units%') AS ok
FROM pg_constraint
WHERE conname = 'ck_budget_accounts_ceiling'
\gset
\if :ok
  \echo 'PASS 10a: ck_budget_accounts_ceiling still caps the lifetime counter'
\else
  \echo 'FAIL 10a: the ceiling constraint changed'
  \set failed true
\endif

BEGIN;
SET LOCAL app.operator = 'true';
INSERT INTO operations.budget_ledger_entries (
  id, account_id, delta_units, reason)
VALUES
  ('00000000-0000-4000-8000-0000002910a1', :'account_id', 2, 'RESERVATION'),
  ('00000000-0000-4000-8000-0000002910a2', :'account_id', -1, 'REVERSAL');
UPDATE operations.budget_accounts
SET used_units = used_units + 1
WHERE id = :'account_id';
SELECT (sum(delta_units) = 1) AS ok
FROM operations.budget_ledger_entries
WHERE account_id = :'account_id'
\gset
\if :ok
  \echo 'PASS 10b: ledger sum is +1 after reservation and reversal'
\else
  \echo 'FAIL 10b: ledger sum is not +1'
  \set failed true
\endif
SELECT (used_units = 1) AS ok
FROM operations.budget_accounts
WHERE id = :'account_id'
\gset
\if :ok
  \echo 'PASS 10c: account used_units still matches the ledger sum'
\else
  \echo 'FAIL 10c: account used_units drifted from the ledger'
  \set failed true
\endif
ROLLBACK;

-- 11. The migration itself created no window rows.
BEGIN;
SET LOCAL app.operator = 'true';
SELECT (count(*) = 0) AS ok
FROM operations.provider_reset_windows
WHERE scope_key = '0029-probe-budget'
\gset
\if :ok
  \echo 'PASS 11: the migration inserted no reset-window rows'
\else
  \echo 'FAIL 11: the migration inserted a reset-window row'
  \set failed true
\endif
ROLLBACK;

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0029 provider budget checks FAILED'; END $$;
\else
  \echo 'ALL 0029 PROVIDER BUDGET CHECKS PASSED'
\endif
