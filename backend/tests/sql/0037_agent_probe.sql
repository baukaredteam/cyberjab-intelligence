-- Non-vacuity probes for migration 0037 (run as cyberjab_app, never migrator).
--
-- Covers M7-C: append-only definitions/skills/workers/runs, PROPOSED-only
-- definitions, run idempotency, ENABLE+FORCE RLS, definer projections bound to
-- app.current_customer_ids() and 404-equivalent scope.
--
-- Fixtures: 0037_agent_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0037_agent_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0037 agents: role, objects, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('agents.agent_definitions') IS NOT NULL
  AND to_regclass('agents.skills') IS NOT NULL
  AND to_regclass('agents.workers') IS NOT NULL
  AND to_regclass('agents.agent_runs') IS NOT NULL
  AND to_regprocedure('agents.authorized_definitions(uuid[])') IS NOT NULL
  AND to_regprocedure('agents.authorized_skills(uuid[])') IS NOT NULL
  AND to_regprocedure('agents.authorized_workers(uuid[])') IS NOT NULL
  AND to_regprocedure('agents.authorized_runs(uuid[])') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: four tables and four definer projections exist'
\else
  \echo 'FAIL schema: an agent-studio object is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'agents.agent_definitions', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'agents.agent_definitions', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'agents.agent_definitions', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'agents.agent_definitions', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'agents.skills', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'agents.skills', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'agents.skills', 'UPDATE')
  AND has_table_privilege('cyberjab_app', 'agents.workers', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'agents.workers', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'agents.workers', 'UPDATE')
  AND has_table_privilege('cyberjab_app', 'agents.agent_runs', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'agents.agent_runs', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'agents.agent_runs', 'UPDATE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: runtime is INSERT+SELECT; UPDATE/DELETE are revoked'
\else
  \echo 'FAIL grants: a grant diverges from the append-only matrix'
  \set failed true
\endif

SELECT (count(*) = 4 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'agents'
  AND c.relname IN ('agent_definitions', 'skills', 'workers', 'agent_runs')
\gset
\if :ok
  \echo 'PASS rls: all four agent tables force row security'
\else
  \echo 'FAIL rls: an agent table does not force row security'
  \set failed true
\endif

BEGIN;
SELECT (
  (SELECT count(*) FROM agents.agent_definitions) = 0
  AND (SELECT count(*) FROM agents.skills) = 0
  AND (SELECT count(*) FROM agents.workers) = 0
  AND (SELECT count(*) FROM agents.agent_runs) = 0
) AS ok \gset
ROLLBACK;
\if :ok
  \echo 'PASS read: a direct SELECT without server scope returns 0 rows'
\else
  \echo 'FAIL read: a direct SELECT exposed rows without server scope'
  \set failed true
\endif

\echo '== 0037 scope: definer projections are bound to server ids =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);

SELECT (count(*) = 1) AS ok
FROM agents.authorized_definitions(
  '{00000000-0000-4000-8000-0000000370a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS definitions: tenant A sees exactly its own definition'
\else
  \echo 'FAIL definitions: tenant A definition count is not 1'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM agents.authorized_definitions(
  '{00000000-0000-4000-8000-0000000370b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS definitions: a forged tenant-B argument under tenant A returns no row'
\else
  \echo 'FAIL definitions: tenant A read tenant B through a forged argument'
  \set failed true
\endif

SELECT (count(*) = 2) AS ok
FROM agents.authorized_skills(
  '{00000000-0000-4000-8000-0000000370a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS skills: tenant A sees its approved and pending skill'
\else
  \echo 'FAIL skills: tenant A skill count is not 2'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM agents.authorized_workers(
  '{00000000-0000-4000-8000-0000000370a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS workers: tenant A sees its own worker'
\else
  \echo 'FAIL workers: the tenant-A worker is missing or mis-scoped'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM agents.authorized_runs(
  '{00000000-0000-4000-8000-0000000370a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS runs: tenant A sees its own append-only run'
\else
  \echo 'FAIL runs: the tenant-A run is missing or mis-scoped'
  \set failed true
\endif
ROLLBACK;

\echo '== 0037 writes: append-only, scope, idempotency and bounds =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);
INSERT INTO agents.agent_definitions
  (customer_id, definition_id, version, name, role, system_prompt, skills,
   model, tool_allowlist, customer_scope, guardrails, output_schema, status,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000372a3', 1, 'own-tenant probe',
   'hunt_planner', 'synthetic probe prompt', '[]'::jsonb, 'neutral-probe',
   ARRAY['read_feed_item'], '00000000-0000-4000-8000-0000000370a1',
   '{}'::jsonb,
   '{"type":"object","additionalProperties":false,"properties":{}}'::jsonb,
   'PROPOSED', '00000000-0000-4000-8000-0000000371a1');
\set w1_ok :ERROR
\set w1_count :ROW_COUNT
ROLLBACK;
SELECT (:'w1_ok' = 'false' AND :'w1_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS write: an own-tenant PROPOSED definition is appended'
\else
  \echo 'FAIL write: an own-tenant definition was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);
INSERT INTO agents.agent_definitions
  (customer_id, definition_id, version, name, role, system_prompt, skills,
   model, tool_allowlist, customer_scope, guardrails, output_schema, status,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000370b1',
   '00000000-0000-4000-8000-0000000372b3', 1, 'cross-tenant probe',
   'hunt_planner', 'synthetic probe prompt', '[]'::jsonb, 'neutral-probe',
   ARRAY['read_feed_item'], '00000000-0000-4000-8000-0000000370b1',
   '{}'::jsonb,
   '{"type":"object","additionalProperties":false,"properties":{}}'::jsonb,
   'PROPOSED', '00000000-0000-4000-8000-0000000371b1');
\set w2_state :SQLSTATE
ROLLBACK;
SELECT (:'w2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS scope: tenant A cannot write a tenant-B definition (42501)'
\else
  \echo 'FAIL scope: a cross-tenant definition was accepted (state=' :w2_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);
INSERT INTO agents.agent_definitions
  (customer_id, definition_id, version, name, role, system_prompt, skills,
   model, tool_allowlist, customer_scope, guardrails, output_schema, status,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000372a4', 1, 'approved probe',
   'hunt_planner', 'synthetic probe prompt', '[]'::jsonb, 'neutral-probe',
   ARRAY['read_feed_item'], '00000000-0000-4000-8000-0000000370a1',
   '{}'::jsonb,
   '{"type":"object","additionalProperties":false,"properties":{}}'::jsonb,
   'APPROVED', '00000000-0000-4000-8000-0000000371a1');
\set w3_state :SQLSTATE
ROLLBACK;
SELECT (:'w3_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS status: a definition cannot be written as APPROVED (23514)'
\else
  \echo 'FAIL status: a non-PROPOSED definition was accepted (state=' :w3_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);
INSERT INTO agents.agent_definitions
  (customer_id, definition_id, version, name, role, system_prompt, skills,
   model, tool_allowlist, customer_scope, guardrails, output_schema, status,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000372a5', 1, 'scope probe',
   'hunt_planner', 'synthetic probe prompt', '[]'::jsonb, 'neutral-probe',
   ARRAY['read_feed_item'], '00000000-0000-4000-8000-0000000370b1',
   '{}'::jsonb,
   '{"type":"object","additionalProperties":false,"properties":{}}'::jsonb,
   'PROPOSED', '00000000-0000-4000-8000-0000000371a1');
\set w4_state :SQLSTATE
ROLLBACK;
SELECT (:'w4_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS scope: a customer_scope different from the tenant is rejected (23514)'
\else
  \echo 'FAIL scope: a forged customer_scope was stored (state=' :w4_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);
INSERT INTO agents.workers
  (id, customer_id, definition_id, definition_version, trigger, limits, status,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000374a3',
   '00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000372f2', 1, 'manual',
   '{"maxTokens": 1, "maxCost": 0, "maxToolCalls": 0, '
   '"maxDurationSeconds": 1}'::jsonb, 'ACTIVE',
   '00000000-0000-4000-8000-0000000371a1');
\set w5_state :SQLSTATE
ROLLBACK;
SELECT (:'w5_state' = '42501' OR :'w5_state' = '23503') AS ok \gset
\if :ok
  \echo 'PASS tie: a worker cannot bind a foreign definition (42501/23503)'
\else
  \echo 'FAIL tie: a foreign definition binding was accepted (state=' :w5_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);
INSERT INTO agents.agent_runs
  (id, customer_id, worker_id, definition_id, definition_version, input_digest,
   prompt_version, model, tool_calls, tokens, cost, status, reason,
   result_digest)
VALUES
  ('00000000-0000-4000-8000-0000000375a2',
   '00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000374a1',
   '00000000-0000-4000-8000-0000000372f1', 1, repeat('d', 64), 1,
   'neutral-triager', '[]'::jsonb, 0, 0, 'completed',
   'duplicate idempotency probe', NULL);
\set w6_state :SQLSTATE
ROLLBACK;
SELECT (:'w6_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS idempotency: a duplicate (worker, input_digest, version) is rejected (23505)'
\else
  \echo 'FAIL idempotency: a duplicate run was accepted (state=' :w6_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000370a1', true);
INSERT INTO agents.agent_runs
  (id, customer_id, worker_id, definition_id, definition_version, input_digest,
   prompt_version, model, tool_calls, tokens, cost, status, reason,
   result_digest)
VALUES
  ('00000000-0000-4000-8000-0000000375a3',
   '00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000374a1',
   '00000000-0000-4000-8000-0000000372f1', 1, repeat('9', 64), 1,
   'neutral-triager', '[]'::jsonb, 0, 0, 'continued',
   'invalid status probe', NULL);
\set w7_state :SQLSTATE
ROLLBACK;
SELECT (:'w7_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS status: an unknown run status is rejected (23514)'
\else
  \echo 'FAIL status: an unknown run status was accepted (state=' :w7_state ')'
  \set failed true
\endif

BEGIN;
UPDATE agents.agent_definitions SET name = 'changed'
WHERE definition_id = '00000000-0000-4000-8000-0000000372f1';
\set w8_state :SQLSTATE
ROLLBACK;
SELECT (:'w8_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on a definition is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on a definition was allowed (state=' :w8_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM agents.agent_runs
WHERE id = '00000000-0000-4000-8000-0000000375a1';
\set w9_state :SQLSTATE
ROLLBACK;
SELECT (:'w9_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on a run is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on a run was allowed (state=' :w9_state ')'
  \set failed true
\endif

\echo '== 0037 surface: no provider, vector or secret column =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'agents'
  AND column_name ~ '^(stix|taxii|embedding|vector|provider|provider_name|spend|credential|password|secret|api_key|raw_error)$'
\gset
\if :ok
  \echo 'PASS surface: agent tables carry no forbidden column'
\else
  \echo 'FAIL surface: an agent table carries a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0037 agent checks FAILED'; END $$;
\else
  \echo 'ALL 0037 AGENT CHECKS PASSED'
\endif
