-- Synthetic fixtures for the 0049 multiagent probes (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0049_multiagent_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000109* so cleanup removes
-- exactly these rows. The probe's own writes are rolled back; only the two
-- agent_profiles rows and one tenant-B candidate_runs row persist here.

\set ON_ERROR_STOP on

BEGIN;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000109a00', '0049 multiagent tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0049-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000109b00', '0049 multiagent tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0049-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000109a01', '0049-analyst-a@example.test',
   '0049 analyst A', true),
  ('00000000-0000-4000-8000-000000109b01', '0049-analyst-b@example.test',
   '0049 analyst B', true)
ON CONFLICT DO NOTHING;

INSERT INTO identity.user_roles (user_id, role_name)
VALUES
  ('00000000-0000-4000-8000-000000109a01', 'ANALYST'),
  ('00000000-0000-4000-8000-000000109b01', 'ANALYST')
ON CONFLICT DO NOTHING;

INSERT INTO identity.customer_access (user_id, customer_id, access_level)
VALUES
  ('00000000-0000-4000-8000-000000109a01',
   '00000000-0000-4000-8000-000000109a00', 'write'),
  ('00000000-0000-4000-8000-000000109b01',
   '00000000-0000-4000-8000-000000109b00', 'write')
ON CONFLICT DO NOTHING;

INSERT INTO agents.agent_definitions (
  revision_id, customer_id, definition_id, version, name, role, system_prompt,
  skills, model, tool_allowlist, customer_scope, guardrails, output_schema,
  status, created_by)
VALUES
  ('00000000-0000-4000-8000-000000109a11',
   '00000000-0000-4000-8000-000000109a00',
   '00000000-0000-4000-8000-000000109a12', 1, '0049 def A',
   'hypothesis_generator', 'Synthetic 0049 definition A.',
   '[]'::jsonb, 'synthetic-model', ARRAY['extract_ttps'],
   '00000000-0000-4000-8000-000000109a00', '{}'::jsonb, '{}'::jsonb,
   'PROPOSED', '00000000-0000-4000-8000-000000109a01'),
  ('00000000-0000-4000-8000-000000109b11',
   '00000000-0000-4000-8000-000000109b00',
   '00000000-0000-4000-8000-000000109b12', 1, '0049 def B',
   'hypothesis_generator', 'Synthetic 0049 definition B.',
   '[]'::jsonb, 'synthetic-model', ARRAY['extract_ttps'],
   '00000000-0000-4000-8000-000000109b00', '{}'::jsonb, '{}'::jsonb,
   'PROPOSED', '00000000-0000-4000-8000-000000109b01')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-000000109a21', 'feed:0049-probe-a'),
  ('00000000-0000-4000-8000-000000109b21', 'feed:0049-probe-b')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-000000109a22',
   '00000000-0000-4000-8000-000000109a21', 1,
   '0049 probe report A', 'Synthetic 0049 report A.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('a', 64)),
  ('00000000-0000-4000-8000-000000109b22',
   '00000000-0000-4000-8000-000000109b21', 1,
   '0049 probe report B', 'Synthetic 0049 report B.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO customers.inventory_revisions (
  id, customer_id, revision_no, content, content_digest, schema_marker, created_by)
VALUES
  ('00000000-0000-4000-8000-000000109a31',
   '00000000-0000-4000-8000-000000109a00', 1,
   '{"sources":[]}'::jsonb, repeat('c', 64), 'synthetic-v1',
   '00000000-0000-4000-8000-000000109a01'),
  ('00000000-0000-4000-8000-000000109b31',
   '00000000-0000-4000-8000-000000109b00', 1,
   '{"sources":[]}'::jsonb, repeat('d', 64), 'synthetic-v1',
   '00000000-0000-4000-8000-000000109b01')
ON CONFLICT DO NOTHING;

INSERT INTO customers.pir_revisions (
  id, customer_id, revision_no, content, content_digest, schema_marker, created_by)
VALUES
  ('00000000-0000-4000-8000-000000109a41',
   '00000000-0000-4000-8000-000000109a00', 1,
   '{"priority":[]}'::jsonb, repeat('e', 64), 'synthetic-v1',
   '00000000-0000-4000-8000-000000109a01'),
  ('00000000-0000-4000-8000-000000109b41',
   '00000000-0000-4000-8000-000000109b00', 1,
   '{"priority":[]}'::jsonb, repeat('f', 64), 'synthetic-v1',
   '00000000-0000-4000-8000-000000109b01')
ON CONFLICT DO NOTHING;

INSERT INTO multiagent.agent_profiles (
  revision_id, customer_id, profile_id, version, definition_id,
  definition_version, role_specialty, provider_alias, routing_policy,
  memory_policy, created_by)
VALUES
  ('00000000-0000-4000-8000-000000109a11',
   '00000000-0000-4000-8000-000000109a00',
   '00000000-0000-4000-8000-000000109a12', 1,
   '00000000-0000-4000-8000-000000109a12', 1,
   'cti_analyst', 'in_contour', '{}'::jsonb, '{}'::jsonb,
   '00000000-0000-4000-8000-000000109a01'),
  ('00000000-0000-4000-8000-000000109b11',
   '00000000-0000-4000-8000-000000109b00',
   '00000000-0000-4000-8000-000000109b12', 1,
   '00000000-0000-4000-8000-000000109b12', 1,
   'threat_hunter', 'in_contour', '{}'::jsonb, '{}'::jsonb,
   '00000000-0000-4000-8000-000000109b01')
ON CONFLICT DO NOTHING;

INSERT INTO multiagent.candidate_runs (
  id, customer_id, analyst_id, report_revision_id, report_digest,
  inventory_revision_id, inventory_digest, pir_revision_id, pir_digest,
  yaml_snapshot_digest, status, budget)
VALUES
  ('00000000-0000-4000-8000-000000109b21',
   '00000000-0000-4000-8000-000000109b00',
   '00000000-0000-4000-8000-000000109b01',
   '00000000-0000-4000-8000-000000109b22', repeat('b', 64),
   '00000000-0000-4000-8000-000000109b31', repeat('d', 64),
   '00000000-0000-4000-8000-000000109b41', repeat('f', 64),
   repeat('0', 64), 'QUEUED',
   '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxDurationSeconds":600}'::jsonb)
ON CONFLICT DO NOTHING;

DO $$
DECLARE
  v_ok boolean;
BEGIN
  -- The append-only trigger fires even for the schema owner.
  v_ok := false;
  BEGIN
    UPDATE multiagent.agent_profiles SET provider_alias = 'openai'
    WHERE revision_id = '00000000-0000-4000-8000-000000109a11';
  EXCEPTION WHEN insufficient_privilege THEN
    IF SQLERRM LIKE '%append-only%' THEN v_ok := true; END IF;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 seed: app.forbid_mutation() did not block UPDATE';
  END IF;

  v_ok := false;
  BEGIN
    DELETE FROM multiagent.agent_profiles
    WHERE revision_id = '00000000-0000-4000-8000-000000109a11';
  EXCEPTION WHEN insufficient_privilege THEN
    IF SQLERRM LIKE '%append-only%' THEN v_ok := true; END IF;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 seed: app.forbid_mutation() did not block DELETE';
  END IF;

  -- Composite FK pins the definition to the same tenant, even for the owner.
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.agent_profiles (
      customer_id, profile_id, version, definition_id, definition_version,
      role_specialty, provider_alias, routing_policy, memory_policy, created_by)
    VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109a93', 1,
      '00000000-0000-4000-8000-000000109b12', 1,
      'cti_analyst', 'in_contour', '{}'::jsonb, '{}'::jsonb,
      '00000000-0000-4000-8000-000000109a01');
  EXCEPTION WHEN foreign_key_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 seed: composite FK did not reject a foreign definition';
  END IF;

  IF (SELECT version_num FROM public.alembic_version) NOT IN ('0049', '0050', '0051')
     OR (SELECT count(*) FROM multiagent.agent_profiles
         WHERE revision_id IN ('00000000-0000-4000-8000-000000109a11',
                               '00000000-0000-4000-8000-000000109b11')) <> 2
     OR (SELECT count(*) FROM multiagent.candidate_runs
         WHERE id = '00000000-0000-4000-8000-000000109b21') <> 1 THEN
    RAISE EXCEPTION '0049 seed: fixtures or head are missing';
  END IF;

  RAISE NOTICE '0049 seed: rows, immutability, composite FK and head are in place';
END
$$;

COMMIT;
