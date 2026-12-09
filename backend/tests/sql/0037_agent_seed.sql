-- Synthetic M7-C agent-studio fixtures (run as cyberjab_migrator).
--
-- Two tenants with one definition version, one approved skill (tenant A also
-- has a PENDING skill), one worker and one run each. Only the migration owner
-- writes here; the runtime role reads through the definer projections.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0037_agent_seed.sql

\set ON_ERROR_STOP on

BEGIN;

INSERT INTO customers.organizations
  (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000370a1', 'M7-C SQL tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000370b1', 'M7-C SQL tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000371a1', 'm7c-sql-a@test.local', 'M7-C SQL A'),
  ('00000000-0000-4000-8000-0000000371b1', 'm7c-sql-b@test.local', 'M7-C SQL B')
ON CONFLICT DO NOTHING;

INSERT INTO agents.skills
  (customer_id, skill_id, version, name, content, content_digest, review_state,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000373a1', 1, 'Approved triage skill',
   'synthetic approved skill', repeat('a', 64), 'APPROVED',
   '00000000-0000-4000-8000-0000000371a1'),
  ('00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000373a2', 1, 'Pending triage skill',
   'synthetic pending skill', repeat('b', 64), 'PENDING',
   '00000000-0000-4000-8000-0000000371a1'),
  ('00000000-0000-4000-8000-0000000370b1',
   '00000000-0000-4000-8000-0000000373b1', 1, 'Tenant B skill',
   'synthetic tenant B skill', repeat('c', 64), 'APPROVED',
   '00000000-0000-4000-8000-0000000371b1')
ON CONFLICT DO NOTHING;

INSERT INTO agents.agent_definitions
  (customer_id, definition_id, version, name, role, system_prompt, skills,
   model, tool_allowlist, customer_scope, guardrails, output_schema, status,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000372f1', 1, 'SQL triager',
   'intel_ingest_triager', 'synthetic triage prompt',
   '[{"skillId":"00000000-0000-4000-8000-0000000373a1","version":1}]'::jsonb,
   'neutral-triager', ARRAY['read_feed_item', 'propose_hypothesis'],
   '00000000-0000-4000-8000-0000000370a1', '{"maxFindings": 5}'::jsonb,
   '{"type":"object","additionalProperties":false,"properties":'
   '{"hypothesis":{"type":"string"}}}'::jsonb,
   'PROPOSED', '00000000-0000-4000-8000-0000000371a1'),
  ('00000000-0000-4000-8000-0000000370b1',
   '00000000-0000-4000-8000-0000000372f2', 1, 'SQL triager B',
   'intel_ingest_triager', 'synthetic tenant B prompt',
   '[{"skillId":"00000000-0000-4000-8000-0000000373b1","version":1}]'::jsonb,
   'neutral-triager', ARRAY['read_feed_item'],
   '00000000-0000-4000-8000-0000000370b1', '{}'::jsonb,
   '{"type":"object","additionalProperties":false,"properties":'
   '{"hypothesis":{"type":"string"}}}'::jsonb,
   'PROPOSED', '00000000-0000-4000-8000-0000000371b1')
ON CONFLICT DO NOTHING;

INSERT INTO agents.workers
  (id, customer_id, definition_id, definition_version, trigger, limits, status,
   created_by)
VALUES
  ('00000000-0000-4000-8000-0000000374a1',
   '00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000372f1', 1, 'manual',
   '{"maxTokens": 4096, "maxCost": 0.25, "maxToolCalls": 4, '
   '"maxDurationSeconds": 120}'::jsonb, 'ACTIVE',
   '00000000-0000-4000-8000-0000000371a1'),
  ('00000000-0000-4000-8000-0000000374b1',
   '00000000-0000-4000-8000-0000000370b1',
   '00000000-0000-4000-8000-0000000372f2', 1, 'manual',
   '{"maxTokens": 4096, "maxCost": 0.25, "maxToolCalls": 4, '
   '"maxDurationSeconds": 120}'::jsonb, 'ACTIVE',
   '00000000-0000-4000-8000-0000000371b1')
ON CONFLICT DO NOTHING;

INSERT INTO agents.agent_runs
  (id, customer_id, worker_id, definition_id, definition_version, input_digest,
   prompt_version, model, tool_calls, tokens, cost, status, reason,
   result_digest)
VALUES
  ('00000000-0000-4000-8000-0000000375a1',
   '00000000-0000-4000-8000-0000000370a1',
   '00000000-0000-4000-8000-0000000374a1',
   '00000000-0000-4000-8000-0000000372f1', 1, repeat('d', 64), 1,
   'neutral-triager', '[]'::jsonb, 32, 0.000064, 'completed',
   'synthetic completed run', repeat('e', 64)),
  ('00000000-0000-4000-8000-0000000375b1',
   '00000000-0000-4000-8000-0000000370b1',
   '00000000-0000-4000-8000-0000000374b1',
   '00000000-0000-4000-8000-0000000372f2', 1, repeat('f', 64), 1,
   'neutral-triager', '[]'::jsonb, 0, 0.000000, 'paused',
   'synthetic paused run', NULL)
ON CONFLICT DO NOTHING;

COMMIT;

SELECT '0037 agent seed complete' AS result;
