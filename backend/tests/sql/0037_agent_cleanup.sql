-- Remove the synthetic 0037 agent-studio fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction.
-- The delete is scoped to the fixed 0037 UUID family, never to rows from
-- 0001-0036.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0037_agent_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE agents.agent_runs
  DISABLE TRIGGER trg_agents_agent_runs_immutable;
ALTER TABLE agents.workers
  DISABLE TRIGGER trg_agents_workers_immutable;
ALTER TABLE agents.agent_definitions
  DISABLE TRIGGER trg_agents_agent_definitions_immutable;
ALTER TABLE agents.skills
  DISABLE TRIGGER trg_agents_skills_immutable;

DELETE FROM agents.agent_runs
WHERE id IN (
  '00000000-0000-4000-8000-0000000375a1',
  '00000000-0000-4000-8000-0000000375b1');
DELETE FROM agents.workers
WHERE id IN (
  '00000000-0000-4000-8000-0000000374a1',
  '00000000-0000-4000-8000-0000000374b1');
DELETE FROM agents.agent_definitions
WHERE definition_id IN (
  '00000000-0000-4000-8000-0000000372f1',
  '00000000-0000-4000-8000-0000000372f2');
DELETE FROM agents.skills
WHERE skill_id IN (
  '00000000-0000-4000-8000-0000000373a1',
  '00000000-0000-4000-8000-0000000373a2',
  '00000000-0000-4000-8000-0000000373b1');
COMMIT;

BEGIN;
ALTER TABLE agents.agent_runs
  ENABLE TRIGGER trg_agents_agent_runs_immutable;
ALTER TABLE agents.workers
  ENABLE TRIGGER trg_agents_workers_immutable;
ALTER TABLE agents.agent_definitions
  ENABLE TRIGGER trg_agents_agent_definitions_immutable;
ALTER TABLE agents.skills
  ENABLE TRIGGER trg_agents_skills_immutable;
COMMIT;

DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000371a1',
  '00000000-0000-4000-8000-0000000371b1');

DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000370a1',
  '00000000-0000-4000-8000-0000000370b1');

SELECT (
  (SELECT count(*) FROM agents.agent_definitions
   WHERE definition_id IN (
     '00000000-0000-4000-8000-0000000372f1',
     '00000000-0000-4000-8000-0000000372f2')) = 0
  AND (SELECT count(*) FROM agents.agent_runs
   WHERE id IN (
     '00000000-0000-4000-8000-0000000375a1',
     '00000000-0000-4000-8000-0000000375b1')) = 0
  AND (SELECT count(*) FROM customers.organizations
   WHERE id IN (
     '00000000-0000-4000-8000-0000000370a1',
     '00000000-0000-4000-8000-0000000370b1')) = 0
) AS cleanup_ok;
