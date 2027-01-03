-- Synthetic fixtures for the 0043 agent-control probes (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0043_agent_control_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000093* so cleanup can remove
-- exactly these rows. The run is inserted here; the session, the toggle and
-- the analyst key rows are written by the probe through the SECURITY DEFINER
-- functions, so the probe exercises the real write path.

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000093a00', '0043 agent tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0043-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000093b00', '0043 agent tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0043-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000093a01', '0043-analyst-a@example.test',
   '0043 analyst A', true),
  ('00000000-0000-4000-8000-000000093b01', '0043-analyst-b@example.test',
   '0043 analyst B', true)
ON CONFLICT DO NOTHING;

-- A widened role: the 0037 CHECK is replaced by 0043 and accepts log_parser.
INSERT INTO agents.agent_definitions (
  revision_id, customer_id, definition_id, version, name, role, system_prompt,
  skills, model, tool_allowlist, customer_scope, guardrails, output_schema,
  status, created_by
) VALUES (
  '00000000-0000-4000-8000-000000093a11',
  '00000000-0000-4000-8000-000000093a00',
  '00000000-0000-4000-8000-000000093a10', 1, '0043 log parser',
  'log_parser', 'synthetic prompt',
  '[]'::jsonb, 'in-process', ARRAY['read_raw_log'],
  '00000000-0000-4000-8000-000000093a00',
  '{}'::jsonb, '{}'::jsonb, 'PROPOSED',
  '00000000-0000-4000-8000-000000093a01'
) ON CONFLICT DO NOTHING;

INSERT INTO agents.workers (
  id, customer_id, definition_id, definition_version, trigger, limits,
  status, created_by
) VALUES (
  '00000000-0000-4000-8000-000000093a20',
  '00000000-0000-4000-8000-000000093a00',
  '00000000-0000-4000-8000-000000093a10', 1, 'manual',
  '{"maxTokens": 1000, "maxCost": 1, "maxToolCalls": 4,
    "maxDurationSeconds": 60}'::jsonb,
  'ACTIVE', '00000000-0000-4000-8000-000000093a01'
) ON CONFLICT DO NOTHING;

INSERT INTO agents.agent_runs (
  id, customer_id, worker_id, definition_id, definition_version,
  input_digest, prompt_version, model, tool_calls, tokens, cost, status, reason
) VALUES (
  '00000000-0000-4000-8000-000000093a30',
  '00000000-0000-4000-8000-000000093a00',
  '00000000-0000-4000-8000-000000093a20',
  '00000000-0000-4000-8000-000000093a10', 1,
  repeat('a', 64), 1, 'in-process', '[]'::jsonb, 0, 0,
  'completed', '0043 synthetic run'
) ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF (SELECT count(*) FROM customers.organizations
      WHERE id IN ('00000000-0000-4000-8000-000000093a00',
                   '00000000-0000-4000-8000-000000093b00')) = 2
     AND (SELECT count(*) FROM identity.users
          WHERE id IN ('00000000-0000-4000-8000-000000093a01',
                       '00000000-0000-4000-8000-000000093b01')) = 2
     AND (SELECT count(*) FROM agents.agent_definitions
          WHERE revision_id = '00000000-0000-4000-8000-000000093a11') = 1
     AND (SELECT count(*) FROM agents.workers
          WHERE id = '00000000-0000-4000-8000-000000093a20') = 1
     AND (SELECT count(*) FROM agents.agent_runs
          WHERE id = '00000000-0000-4000-8000-000000093a30') = 1
     AND (SELECT version_num FROM public.alembic_version) IN ('0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051') THEN
    RAISE NOTICE '0043 seed: rows and head are in place';
  ELSE
    RAISE EXCEPTION '0043 seed: fixtures or the 0043 schema are missing';
  END IF;
END
$$;
