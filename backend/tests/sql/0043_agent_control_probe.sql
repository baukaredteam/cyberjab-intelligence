-- Non-vacuity probes for migration 0043 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -f backend/tests/sql/0043_agent_control_probe.sql
--
-- Fixtures: 0043_agent_control_seed.sql (run as migrator first). Every check
-- raises, so a silent pass is impossible; the last line is the proof. The
-- writes run in one transaction that is rolled back, so the probe is read-only
-- against the seeded fixtures.

\set ON_ERROR_STOP on

\echo '== 0043: schema flags, definers and privileges =='

DO $$
BEGIN
  IF (SELECT count(*) FROM pg_class
      WHERE oid IN ('agents.agent_sessions'::regclass,
                    'agents.analyst_keys'::regclass,
                    'agents.agent_enabled'::regclass)
        AND relrowsecurity AND relforcerowsecurity) <> 3 THEN
    RAISE EXCEPTION '0043 RLS ENABLE+FORCE is missing';
  END IF;

  IF (SELECT count(*) FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace
      WHERE n.nspname = 'agents'
        AND p.proname IN ('authorized_sessions', 'insert_session_for_run',
                          'authorized_analyst_keys', 'upsert_analyst_key',
                          'authorized_agent_enabled', 'set_agent_enabled')
        AND p.prosecdef
        AND p.proconfig @> ARRAY['search_path=pg_catalog']) <> 6 THEN
    RAISE EXCEPTION '0043 definer functions or their fixed search_path are missing';
  END IF;

  IF has_table_privilege('cyberjab_app', 'agents.agent_sessions', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'agents.agent_sessions', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'agents.analyst_keys', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'agents.analyst_keys', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'agents.agent_enabled', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'agents.agent_enabled', 'INSERT') THEN
    RAISE EXCEPTION '0043 grants a direct table privilege to cyberjab_app';
  END IF;
END
$$;

BEGIN;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000093a01', true);
SELECT set_config('app.customer_ids',
  '00000000-0000-4000-8000-000000093a00', true);

\echo '== 0043: session write and tenant/user isolation =='

DO $$
DECLARE
  v_session uuid := '00000000-0000-4000-8000-000000093a40';
BEGIN
  PERFORM agents.insert_session_for_run(
    v_session,
    '00000000-0000-4000-8000-000000093a00',
    '00000000-0000-4000-8000-000000093a10',
    1,
    '00000000-0000-4000-8000-000000093a20',
    '00000000-0000-4000-8000-000000093a30',
    '00000000-0000-4000-8000-000000093a01',
    'vault://vault-a/analyst-a/cloud-llm',
    repeat('a', 64),
    repeat('b', 64),
    'completed',
    120
  );

  IF (SELECT count(*) FROM agents.authorized_sessions(
        ARRAY['00000000-0000-4000-8000-000000093a00']::uuid[])
      WHERE id = v_session
        AND api_key_ref_present
        AND output_digest = repeat('b', 64)
        AND cost_tokens = 120) <> 1 THEN
    RAISE EXCEPTION '0043 own session is not projected';
  END IF;

  -- A second analyst of the same tenant must not see it.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000093b01', true);
  IF (SELECT count(*) FROM agents.authorized_sessions(
        ARRAY['00000000-0000-4000-8000-000000093a00']::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0043 session leaked to another user';
  END IF;

  -- The owner in the wrong tenant scope must not see it either.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000093a01', true);
  IF (SELECT count(*) FROM agents.authorized_sessions(
        ARRAY['00000000-0000-4000-8000-000000093b00']::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0043 session leaked to another tenant';
  END IF;

  -- The raw key never enters the database.
  BEGIN
    PERFORM agents.insert_session_for_run(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000093a00',
      '00000000-0000-4000-8000-000000093a10', 1,
      '00000000-0000-4000-8000-000000093a20',
      '00000000-0000-4000-8000-000000093a30',
      '00000000-0000-4000-8000-000000093a01',
      'sk-live-0043-raw-key', repeat('a', 64), NULL, 'completed', 0);
    RAISE EXCEPTION '0043 accepted a raw api key';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  -- A session for another user is refused.
  BEGIN
    PERFORM agents.insert_session_for_run(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000093a00',
      '00000000-0000-4000-8000-000000093a10', 1,
      '00000000-0000-4000-8000-000000093a20',
      '00000000-0000-4000-8000-000000093a30',
      '00000000-0000-4000-8000-000000093b01',
      'vault://vault-a/analyst-b/cloud-llm', repeat('a', 64), NULL,
      'completed', 0);
    RAISE EXCEPTION '0043 accepted another user as the session owner';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  -- A foreign (other tenant) run cannot be attached.
  BEGIN
    PERFORM agents.insert_session_for_run(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000093b00',
      '00000000-0000-4000-8000-000000093a10', 1,
      '00000000-0000-4000-8000-000000093a20',
      '00000000-0000-4000-8000-000000093a30',
      '00000000-0000-4000-8000-000000093a01',
      'vault://vault-a/analyst-a/cloud-llm', repeat('a', 64), NULL,
      'completed', 0);
    RAISE EXCEPTION '0043 accepted a run outside the caller tenant';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  -- A tampered idempotency tuple (different definition version) is refused.
  BEGIN
    PERFORM agents.insert_session_for_run(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000093a00',
      '00000000-0000-4000-8000-000000093a10', 2,
      '00000000-0000-4000-8000-000000093a20',
      '00000000-0000-4000-8000-000000093a30',
      '00000000-0000-4000-8000-000000093a01',
      'vault://vault-a/analyst-a/cloud-llm', repeat('a', 64), NULL,
      'completed', 0);
    RAISE EXCEPTION '0043 accepted a forged run tuple';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
END
$$;

\echo '== 0043: analyst key and enabled toggle =='

DO $$
BEGIN
  IF agents.upsert_analyst_key(
       '00000000-0000-4000-8000-000000093a00',
       'vault://vault-a/analyst-a/cloud-llm') <> 'vault://vault-a/analyst-a/cloud-llm' THEN
    RAISE EXCEPTION '0043 analyst key upsert did not return the ref';
  END IF;

  IF (SELECT count(*) FROM agents.authorized_analyst_keys(
        ARRAY['00000000-0000-4000-8000-000000093a00']::uuid[])
      WHERE api_key_ref = 'vault://vault-a/analyst-a/cloud-llm') <> 1 THEN
    RAISE EXCEPTION '0043 own analyst key is not projected';
  END IF;

  IF (SELECT count(*) FROM agents.authorized_analyst_keys(
        ARRAY['00000000-0000-4000-8000-000000093b00']::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0043 analyst key leaked to another tenant';
  END IF;

  -- Rotation keeps one row and the newest ref.
  PERFORM agents.upsert_analyst_key(
    '00000000-0000-4000-8000-000000093a00',
    'vault://vault-a/analyst-a/cloud-llm-v2');
  IF (SELECT count(*) FROM agents.authorized_analyst_keys(
        ARRAY['00000000-0000-4000-8000-000000093a00']::uuid[])) <> 1
     OR (SELECT api_key_ref FROM agents.authorized_analyst_keys(
           ARRAY['00000000-0000-4000-8000-000000093a00']::uuid[]))
        <> 'vault://vault-a/analyst-a/cloud-llm-v2' THEN
    RAISE EXCEPTION '0043 analyst key rotation did not replace the ref';
  END IF;

  -- A raw key is refused by the writer too.
  BEGIN
    PERFORM agents.upsert_analyst_key(
      '00000000-0000-4000-8000-000000093a00', 'sk-live-0043-raw-key');
    RAISE EXCEPTION '0043 analyst key writer accepted a raw key';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  PERFORM agents.set_agent_enabled(
    '00000000-0000-4000-8000-000000093a00',
    '00000000-0000-4000-8000-000000093a10', false);
  IF (SELECT enabled FROM agents.authorized_agent_enabled(
        ARRAY['00000000-0000-4000-8000-000000093a00']::uuid[])
      WHERE definition_id = '00000000-0000-4000-8000-000000093a10') IS NOT FALSE THEN
    RAISE EXCEPTION '0043 enabled toggle did not persist';
  END IF;

  -- A widened role is accepted (the seed row is log_parser) and an unknown
  -- role is still refused.
  BEGIN
    INSERT INTO agents.agent_definitions (
      revision_id, customer_id, definition_id, version, name, role,
      system_prompt, skills, model, tool_allowlist, customer_scope, guardrails,
      output_schema, status, created_by
    ) VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000093a00',
      gen_random_uuid(), 2, '0043 unknown role', 'unknown_role',
      'synthetic prompt', '[]'::jsonb, 'in-process', ARRAY['read_raw_log'],
      '00000000-0000-4000-8000-000000093a00', '{}'::jsonb, '{}'::jsonb,
      'PROPOSED', '00000000-0000-4000-8000-000000093a01');
    RAISE EXCEPTION '0043 accepted an unknown agent role';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
END
$$;

ROLLBACK;

\echo 'ALL 0043 AGENT CONTROL CHECKS PASSED'
