-- Remove the synthetic 0049 multiagent fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction.
-- The delete is scoped to the fixed 0049 UUID family, never to other rows.
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0049_multiagent_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE multiagent.consolidations DISABLE TRIGGER trg_multiagent_consolidations_immutable;
ALTER TABLE multiagent.model_calls DISABLE TRIGGER trg_multiagent_model_calls_immutable;
ALTER TABLE multiagent.hypothesis_candidates DISABLE TRIGGER trg_multiagent_hypothesis_candidates_immutable;
ALTER TABLE multiagent.worker_tasks DISABLE TRIGGER trg_multiagent_worker_tasks_immutable;
ALTER TABLE multiagent.candidate_runs DISABLE TRIGGER trg_multiagent_candidate_runs_immutable;
ALTER TABLE multiagent.provider_keys DISABLE TRIGGER trg_multiagent_provider_keys_immutable;
ALTER TABLE multiagent.agent_memory DISABLE TRIGGER trg_multiagent_agent_memory_immutable;
ALTER TABLE multiagent.agent_profiles DISABLE TRIGGER trg_multiagent_agent_profiles_immutable;

DELETE FROM multiagent.consolidations
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM multiagent.model_calls
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM multiagent.hypothesis_candidates
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM multiagent.worker_tasks
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM multiagent.candidate_runs
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM multiagent.provider_keys
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM multiagent.agent_memory
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM multiagent.agent_profiles
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
COMMIT;

BEGIN;
ALTER TABLE multiagent.consolidations ENABLE TRIGGER trg_multiagent_consolidations_immutable;
ALTER TABLE multiagent.model_calls ENABLE TRIGGER trg_multiagent_model_calls_immutable;
ALTER TABLE multiagent.hypothesis_candidates ENABLE TRIGGER trg_multiagent_hypothesis_candidates_immutable;
ALTER TABLE multiagent.worker_tasks ENABLE TRIGGER trg_multiagent_worker_tasks_immutable;
ALTER TABLE multiagent.candidate_runs ENABLE TRIGGER trg_multiagent_candidate_runs_immutable;
ALTER TABLE multiagent.provider_keys ENABLE TRIGGER trg_multiagent_provider_keys_immutable;
ALTER TABLE multiagent.agent_memory ENABLE TRIGGER trg_multiagent_agent_memory_immutable;
ALTER TABLE multiagent.agent_profiles ENABLE TRIGGER trg_multiagent_agent_profiles_immutable;
COMMIT;

BEGIN;
ALTER TABLE customers.pir_revisions
  DISABLE TRIGGER trg_customers_pir_revisions_immutable;
ALTER TABLE customers.inventory_revisions
  DISABLE TRIGGER trg_customers_inventory_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE agents.agent_definitions
  DISABLE TRIGGER trg_agents_agent_definitions_immutable;

DELETE FROM customers.pir_revisions
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM customers.inventory_revisions
WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM intelligence.report_revisions
WHERE id IN ('00000000-0000-4000-8000-000000109a22',
             '00000000-0000-4000-8000-000000109b22');
DELETE FROM intelligence.reports
WHERE id IN ('00000000-0000-4000-8000-000000109a21',
             '00000000-0000-4000-8000-000000109b21');
DELETE FROM agents.agent_definitions
WHERE revision_id IN ('00000000-0000-4000-8000-000000109a11',
                      '00000000-0000-4000-8000-000000109b11');

ALTER TABLE customers.pir_revisions
  ENABLE TRIGGER trg_customers_pir_revisions_immutable;
ALTER TABLE customers.inventory_revisions
  ENABLE TRIGGER trg_customers_inventory_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE agents.agent_definitions
  ENABLE TRIGGER trg_agents_agent_definitions_immutable;
COMMIT;
DELETE FROM identity.customer_access
WHERE user_id IN ('00000000-0000-4000-8000-000000109a01',
                  '00000000-0000-4000-8000-000000109b01')
  AND customer_id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00');
DELETE FROM identity.user_roles
WHERE user_id IN ('00000000-0000-4000-8000-000000109a01',
                  '00000000-0000-4000-8000-000000109b01');
DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000109a01',
             '00000000-0000-4000-8000-000000109b01');
DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000109a00',
             '00000000-0000-4000-8000-000000109b00');

DO $$
BEGIN
  IF (SELECT count(*) FROM multiagent.agent_profiles
      WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                            '00000000-0000-4000-8000-000000109b00')) <> 0
     OR (SELECT count(*) FROM multiagent.candidate_runs
         WHERE customer_id IN ('00000000-0000-4000-8000-000000109a00',
                               '00000000-0000-4000-8000-000000109b00')) <> 0
     OR (SELECT count(*) FROM customers.organizations
         WHERE id IN ('00000000-0000-4000-8000-000000109a00',
                      '00000000-0000-4000-8000-000000109b00')) <> 0
     OR (SELECT count(*) FROM pg_trigger t
         JOIN pg_class c ON c.oid = t.tgrelid
         JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'multiagent'
           AND t.tgname LIKE 'trg_multiagent_%_immutable'
           AND t.tgenabled <> 'O') <> 0
     OR (SELECT version_num FROM public.alembic_version) NOT IN ('0049', '0050', '0051') THEN
    RAISE EXCEPTION '0049 cleanup: fixtures, triggers or head are not restored';
  END IF;
  RAISE NOTICE '0049 cleanup: fixtures removed, triggers enabled, head 0049';
END
$$;
