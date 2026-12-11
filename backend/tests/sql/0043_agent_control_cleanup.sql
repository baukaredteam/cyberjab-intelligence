-- Remove the synthetic 0043 agent-control fixtures (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0043_agent_control_cleanup.sql
--
-- Only the fixed 0043 UUID family is deleted. The 0037 immutability triggers
-- are disabled for the delete and re-enabled afterwards, exactly like the
-- 0041/0042 cleanup scripts.

ALTER TABLE agents.agent_definitions DISABLE TRIGGER trg_agents_agent_definitions_immutable;
ALTER TABLE agents.workers DISABLE TRIGGER trg_agents_workers_immutable;
ALTER TABLE agents.agent_runs DISABLE TRIGGER trg_agents_agent_runs_immutable;

DELETE FROM agents.agent_runs
WHERE id = '00000000-0000-4000-8000-000000093a30';
DELETE FROM agents.workers
WHERE id = '00000000-0000-4000-8000-000000093a20';
DELETE FROM agents.agent_definitions
WHERE revision_id = '00000000-0000-4000-8000-000000093a11';
DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000093a01',
             '00000000-0000-4000-8000-000000093b01');
DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000093a00',
             '00000000-0000-4000-8000-000000093b00');

ALTER TABLE agents.agent_runs ENABLE TRIGGER trg_agents_agent_runs_immutable;
ALTER TABLE agents.workers ENABLE TRIGGER trg_agents_workers_immutable;
ALTER TABLE agents.agent_definitions ENABLE TRIGGER trg_agents_agent_definitions_immutable;

\echo '0043 cleanup: synthetic fixtures removed'
