-- Non-vacuity probes for migration 0049 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0049_multiagent_probe.sql
--
-- Fixtures: 0049_multiagent_seed.sql (run as migrator first). Every check
-- raises, so a silent pass is impossible; the last line is the proof. All
-- writes run in one transaction that is rolled back.

\set ON_ERROR_STOP on

\echo '== 0049: schema, tables, RLS, grants, triggers, projections =='

DO $$
DECLARE
  v_table text;
  v_expected text[] := ARRAY[
    'agent_profiles', 'agent_memory', 'provider_keys', 'candidate_runs',
    'worker_tasks', 'hypothesis_candidates', 'model_calls', 'consolidations'
  ];
  v_short text;
  v_projection text;
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0049 probe must run as cyberjab_app, not %', current_user;
  END IF;

  IF (SELECT count(*) FROM information_schema.tables
      WHERE table_schema = 'multiagent' AND table_name = ANY (v_expected)) <> 8 THEN
    RAISE EXCEPTION '0049 multiagent tables are missing';
  END IF;

  IF (SELECT count(*) FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'multiagent' AND c.relname = ANY (v_expected)
        AND c.relrowsecurity AND c.relforcerowsecurity) <> 8 THEN
    RAISE EXCEPTION '0049 multiagent RLS is not enabled and forced on all 8 tables';
  END IF;

  FOREACH v_table IN ARRAY v_expected LOOP
    IF (SELECT count(*) FROM pg_policies
        WHERE schemaname = 'multiagent' AND tablename = v_table
          AND policyname = v_table || '_migrator' AND cmd = 'ALL'
          AND roles::text LIKE '%cyberjab_migrator%') <> 1 THEN
      RAISE EXCEPTION '0049 % migrator policy is missing', v_table;
    END IF;

    IF (SELECT count(*) FROM pg_policies
        WHERE schemaname = 'multiagent' AND tablename = v_table
          AND policyname IN (v_table || '_scope', v_table || '_insert')
          AND roles::text LIKE '%cyberjab_app%'
          AND coalesce(qual, '') || coalesce(with_check, '')
              LIKE '%current_customer_ids%') <> 2 THEN
      RAISE EXCEPTION '0049 % scoped SELECT/INSERT policies are missing', v_table;
    END IF;

    IF (SELECT count(*) FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'multiagent' AND c.relname = v_table
          AND t.tgname = 'trg_multiagent_' || v_table || '_immutable'
          AND NOT t.tgisinternal AND t.tgenabled = 'O'
          AND pg_get_triggerdef(t.oid) LIKE '%BEFORE DELETE OR UPDATE%'
          AND pg_get_triggerdef(t.oid) LIKE '%app.forbid_mutation()%') <> 1 THEN
      RAISE EXCEPTION '0049 % append-only trigger is missing', v_table;
    END IF;

    IF has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'UPDATE')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'DELETE')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'TRUNCATE')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'TRIGGER')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'REFERENCES') THEN
      RAISE EXCEPTION '0049 granted a forbidden mutation privilege on %', v_table;
    END IF;

    IF NOT has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'SELECT')
       OR NOT has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'INSERT') THEN
      RAISE EXCEPTION '0049 SELECT/INSERT grants are missing on %', v_table;
    END IF;

    IF (SELECT count(*) FROM pg_class c,
           aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a
        WHERE c.oid = ('multiagent.' || v_table)::regclass AND a.grantee = 0) <> 0 THEN
      RAISE EXCEPTION '0049 left PUBLIC privileges on %', v_table;
    END IF;
  END LOOP;

  FOREACH v_short IN ARRAY ARRAY[
    'profiles', 'memory', 'provider_keys', 'candidate_runs',
    'worker_tasks', 'candidates', 'model_calls', 'consolidations'
  ] LOOP
    v_projection := 'multiagent.authorized_' || v_short || '(uuid[])';
    IF (SELECT count(*) FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'multiagent'
          AND p.proname = 'authorized_' || v_short
          AND p.provolatile = 's' AND p.prosecdef
          AND p.proconfig @> ARRAY['search_path=multiagent, pg_catalog']
          AND pg_get_functiondef(p.oid) LIKE '%current_customer_ids()%') <> 1 THEN
      RAISE EXCEPTION '0049 definer projection % is missing or misconfigured', v_projection;
    END IF;
    IF NOT has_function_privilege('cyberjab_app', v_projection, 'EXECUTE')
       OR EXISTS (
         SELECT 1 FROM pg_proc p
         WHERE p.oid = v_projection::regprocedure
           AND EXISTS (
             SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
             WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')) THEN
      RAISE EXCEPTION '0049 function privileges are wrong for %', v_projection;
    END IF;
  END LOOP;

  IF (SELECT count(*) FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace
      WHERE n.nspname = 'multiagent' AND p.proname = 'key_ref_for_provider'
        AND p.prosecdef AND p.proconfig @> ARRAY['search_path=multiagent, pg_catalog']) <> 1 THEN
    RAISE EXCEPTION '0049 internal key_ref_for_provider projection is missing';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conname IN (
        'ck_multiagent_profiles_role', 'ck_multiagent_profiles_provider',
        'ck_multiagent_memory_entry_type', 'ck_multiagent_keys_ref',
        'ck_multiagent_keys_mask', 'ck_multiagent_runs_status',
        'ck_multiagent_runs_budget', 'ck_multiagent_tasks_status',
        'ck_multiagent_candidates_class', 'ck_multiagent_candidates_status',
        'ck_multiagent_calls_status', 'ck_multiagent_calls_request_bytes',
        'ck_multiagent_consolidations_strategy',
        'fk_multiagent_profiles_definition', 'fk_multiagent_tasks_run',
        'uq_multiagent_keys_tenant_provider', 'uq_multiagent_tasks_idempotency',
        'uq_multiagent_consolidations_run'
      ) AND convalidated) <> 18 THEN
    RAISE EXCEPTION '0049 CHECK / composite FK / UNIQUE constraints are missing';
  END IF;
END
$$;

BEGIN;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000109a01', true);
SELECT set_config('app.customer_ids', '00000000-0000-4000-8000-000000109a00', true);

\echo '== Probe 1: cyberjab_app cannot UPDATE or DELETE multiagent rows =='

DO $$
DECLARE
  v_ok boolean;
BEGIN
  v_ok := false;
  BEGIN
    UPDATE multiagent.provider_keys SET key_mask = '************'
    WHERE id = '00000000-0000-4000-8000-000000109a51';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 let cyberjab_app UPDATE provider_keys';
  END IF;

  v_ok := false;
  BEGIN
    DELETE FROM multiagent.provider_keys
    WHERE id = '00000000-0000-4000-8000-000000109a51';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 let cyberjab_app DELETE provider_keys';
  END IF;

  v_ok := false;
  BEGIN
    UPDATE multiagent.candidate_runs SET status = 'FAILED'
    WHERE id = '00000000-0000-4000-8000-000000109a21';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 let cyberjab_app UPDATE candidate_runs';
  END IF;

  v_ok := false;
  BEGIN
    DELETE FROM multiagent.agent_profiles
    WHERE revision_id = '00000000-0000-4000-8000-000000109a11';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 let cyberjab_app DELETE agent_profiles';
  END IF;
END
$$;

\echo '== Probe 2/3: cross-tenant INSERT rejected; definer with foreign p_customer_ids = 0 rows =='

DO $$
DECLARE
  v_ok boolean;
  v_n integer;
BEGIN
  -- Seeded tenant B row must be invisible to a tenant A caller.
  IF EXISTS (SELECT 1 FROM multiagent.agent_profiles
             WHERE revision_id = '00000000-0000-4000-8000-000000109b11') THEN
    RAISE EXCEPTION '0049 tenant A read a tenant B agent_profiles row';
  END IF;

  IF (SELECT count(*) FROM multiagent.authorized_profiles(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0
     OR (SELECT count(*) FROM multiagent.authorized_memory(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0
     OR (SELECT count(*) FROM multiagent.authorized_provider_keys(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0
     OR (SELECT count(*) FROM multiagent.authorized_candidate_runs(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0
     OR (SELECT count(*) FROM multiagent.authorized_worker_tasks(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0
     OR (SELECT count(*) FROM multiagent.authorized_candidates(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0
     OR (SELECT count(*) FROM multiagent.authorized_model_calls(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0
     OR (SELECT count(*) FROM multiagent.authorized_consolidations(
        ARRAY['00000000-0000-4000-8000-000000109b00']::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0049 definer projection leaked tenant B rows to tenant A';
  END IF;

  -- Cross-tenant INSERT under B while app scope is only A.
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.agent_profiles (
      customer_id, profile_id, version, definition_id, definition_version,
      role_specialty, provider_alias, routing_policy, memory_policy, created_by
    ) VALUES (
      '00000000-0000-4000-8000-000000109b00',
      '00000000-0000-4000-8000-000000109a91', 1,
      '00000000-0000-4000-8000-000000109b12', 1,
      'cti_analyst', 'in_contour', '{}'::jsonb, '{}'::jsonb,
      '00000000-0000-4000-8000-000000109a01');
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a cross-tenant agent_profiles INSERT';
  END IF;

  v_ok := false;
  BEGIN
    INSERT INTO multiagent.provider_keys (
      customer_id, user_id, provider_alias, api_key_ref)
    VALUES (
      '00000000-0000-4000-8000-000000109b00',
      '00000000-0000-4000-8000-000000109a01', 'in_contour',
      'vault://cyberjab/customers/00000000-0000-4000-8000-000000109b00/keys/k');
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a cross-tenant provider_keys INSERT';
  END IF;

  -- Even when the caller holds both tenants, a profile of A cannot bind to B's definition.
  PERFORM set_config('app.customer_ids',
    '00000000-0000-4000-8000-000000109a00,00000000-0000-4000-8000-000000109b00', true);
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.agent_profiles (
      customer_id, profile_id, version, definition_id, definition_version,
      role_specialty, provider_alias, routing_policy, memory_policy, created_by
    ) VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109a92', 1,
      '00000000-0000-4000-8000-000000109b12', 1,
      'cti_analyst', 'in_contour', '{}'::jsonb, '{}'::jsonb,
      '00000000-0000-4000-8000-000000109a01');
  EXCEPTION WHEN foreign_key_violation OR insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a foreign-tenant agent_definition binding';
  END IF;

  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000109a00', true);
  SELECT count(*) INTO v_n FROM multiagent.authorized_profiles(
    ARRAY['00000000-0000-4000-8000-000000109a00']::uuid[]);
  IF v_n <> 1 THEN
    RAISE EXCEPTION '0049 own-tenant definer projection returned % rows, expected 1', v_n;
  END IF;
END
$$;

\echo '== Probe 4: composite FK rejects a worker task on a foreign candidate run =='

DO $$
DECLARE
  v_ok boolean;
BEGIN
  PERFORM set_config('app.customer_ids',
    '00000000-0000-4000-8000-000000109a00,00000000-0000-4000-8000-000000109b00', true);
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.worker_tasks (
      customer_id, candidate_run_id, agent_profile_id, profile_version,
      role_specialty, input_digest, status)
    VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109b21',
      '00000000-0000-4000-8000-000000109a11', 1,
      'cti_analyst', repeat('1', 64), 'QUEUED');
  EXCEPTION WHEN foreign_key_violation OR insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a worker task on a foreign tenant candidate run';
  END IF;
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000109a00', true);
END
$$;

\echo '== Probe 5: non-vault:// refs, invalid mask, oversized request and bad digests rejected =='

DO $$
DECLARE
  v_ok boolean;
BEGIN
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.provider_keys (
      customer_id, user_id, provider_alias, api_key_ref)
    VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109a01', 'in_contour', 'sk-plaintext-secret');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a non-vault:// provider key ref';
  END IF;

  v_ok := false;
  BEGIN
    INSERT INTO multiagent.provider_keys (
      customer_id, user_id, provider_alias, api_key_ref, key_mask)
    VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109a01', 'in_contour',
      'vault://cyberjab/customers/00000000-0000-4000-8000-000000109a00/keys/k',
      'sk-1234');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a key mask other than ************';
  END IF;

  v_ok := false;
  BEGIN
    INSERT INTO multiagent.model_calls (
      customer_id, analyst_id, candidate_run_id, provider_alias, endpoint_ref,
      prompt_digest, request_bytes, status, api_key_ref)
    VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109a01',
      '00000000-0000-4000-8000-000000109a21', 'in_contour',
      'in-contour://pinned/v1/chat/completions', repeat('a', 64), 262145, 'DENIED',
      'plain-key-value');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted an oversized request_bytes or non-vault ref in model_calls';
  END IF;

  v_ok := false;
  BEGIN
    INSERT INTO multiagent.agent_memory (
      customer_id, agent_profile_id, profile_version, entry_type,
      content_digest, payload, created_by)
    VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109a11', 1,
      'REPORT_PROCESSED', 'NOT-A-DIGEST', '{}'::jsonb,
      '00000000-0000-4000-8000-000000109a01');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a malformed content_digest';
  END IF;

  v_ok := false;
  BEGIN
    INSERT INTO multiagent.candidate_runs (
      customer_id, analyst_id, report_revision_id, report_digest,
      inventory_revision_id, inventory_digest, pir_revision_id, pir_digest,
      yaml_snapshot_digest, budget, status)
    VALUES (
      '00000000-0000-4000-8000-000000109a00',
      '00000000-0000-4000-8000-000000109a01',
      '00000000-0000-4000-8000-000000109a22', repeat('a', 64),
      '00000000-0000-4000-8000-000000109a31', repeat('c', 64),
      '00000000-0000-4000-8000-000000109a41', repeat('e', 64),
      repeat('0', 64),
      '{"maxTokens":10,"maxCost":1,"maxToolCalls":2,"maxDurationSeconds":60,"extra":1}'::jsonb,
      'QUEUED');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0049 accepted a non-closed budget object';
  END IF;
END
$$;

\echo '== Positive path: append one row per table and read via authorized_* =='

DO $$
DECLARE
  v_run uuid := '00000000-0000-4000-8000-000000109a21';
  v_profile uuid := '00000000-0000-4000-8000-000000109a12';
  v_task uuid := '00000000-0000-4000-8000-000000109a61';
  v_candidate uuid := '00000000-0000-4000-8000-000000109a62';
  v_call uuid := '00000000-0000-4000-8000-000000109a63';
  v_consolidation uuid := '00000000-0000-4000-8000-000000109a64';
  v_key_ref text := 'vault://cyberjab/customers/00000000-0000-4000-8000-000000109a00/analysts/00000000-0000-4000-8000-000000109a01/in_contour-key';
  v_cids uuid[] := ARRAY['00000000-0000-4000-8000-000000109a00']::uuid[];
BEGIN
  INSERT INTO multiagent.provider_keys (
    id, customer_id, user_id, provider_alias, api_key_ref)
  VALUES (
    '00000000-0000-4000-8000-000000109a51',
    '00000000-0000-4000-8000-000000109a00',
    '00000000-0000-4000-8000-000000109a01', 'in_contour', v_key_ref);

  INSERT INTO multiagent.candidate_runs (
    id, customer_id, analyst_id, report_revision_id, report_digest,
    inventory_revision_id, inventory_digest, pir_revision_id, pir_digest,
    yaml_snapshot_digest, status, routing_snapshot, budget)
  VALUES (
    v_run, '00000000-0000-4000-8000-000000109a00',
    '00000000-0000-4000-8000-000000109a01',
    '00000000-0000-4000-8000-000000109a22', repeat('a', 64),
    '00000000-0000-4000-8000-000000109a31', repeat('c', 64),
    '00000000-0000-4000-8000-000000109a41', repeat('e', 64),
    repeat('0', 64), 'RUNNING', '{}'::jsonb,
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxDurationSeconds":600}'::jsonb);

  INSERT INTO multiagent.agent_memory (
    id, customer_id, agent_profile_id, profile_version, candidate_run_id,
    report_revision_id, entry_type, content_digest, payload, created_by)
  VALUES (
    '00000000-0000-4000-8000-000000109a52',
    '00000000-0000-4000-8000-000000109a00', v_profile, 1, v_run,
    '00000000-0000-4000-8000-000000109a22', 'REPORT_PROCESSED',
    repeat('1', 64), '{"fact":"synthetic"}', '00000000-0000-4000-8000-000000109a01');

  INSERT INTO multiagent.worker_tasks (
    id, customer_id, candidate_run_id, agent_profile_id, profile_version,
    role_specialty, input_digest, status)
  VALUES (
    v_task, '00000000-0000-4000-8000-000000109a00', v_run, v_profile, 1,
    'cti_analyst', repeat('2', 64), 'QUEUED');

  INSERT INTO multiagent.hypothesis_candidates (
    id, customer_id, candidate_run_id, worker_task_id, report_revision_id,
    report_digest, technique_id, hypothesis_class, content_digest,
    candidate_body, validation_status)
  VALUES (
    v_candidate, '00000000-0000-4000-8000-000000109a00', v_run, v_task,
    '00000000-0000-4000-8000-000000109a22', repeat('a', 64),
    'T1059.001', 'FLAMES', repeat('3', 64),
    '{"statement":"synthetic"}', 'PENDING');

  INSERT INTO multiagent.model_calls (
    id, customer_id, analyst_id, candidate_run_id, worker_task_id,
    provider_alias, endpoint_ref, prompt_digest, request_bytes,
    response_digest, status, api_key_ref)
  VALUES (
    v_call, '00000000-0000-4000-8000-000000109a00',
    '00000000-0000-4000-8000-000000109a01', v_run, v_task,
    'in_contour', 'in-contour://pinned/v1/chat/completions',
    repeat('4', 64), 1024, repeat('5', 64), 'OK', v_key_ref);

  INSERT INTO multiagent.consolidations (
    id, customer_id, candidate_run_id, strategy, input_digests,
    output_digest, selected_candidate_ids, rejected_candidate_ids)
  VALUES (
    v_consolidation, '00000000-0000-4000-8000-000000109a00', v_run,
    'DEDUP_RANK', jsonb_build_array(repeat('3', 64)),
    repeat('6', 64), ARRAY[v_candidate], ARRAY[]::uuid[]);

  IF (SELECT count(*) FROM multiagent.authorized_memory(v_cids)) <> 1
     OR (SELECT count(*) FROM multiagent.authorized_provider_keys(v_cids)) <> 1
     OR (SELECT count(*) FROM multiagent.authorized_candidate_runs(v_cids)) <> 1
     OR (SELECT count(*) FROM multiagent.authorized_worker_tasks(v_cids)) <> 1
     OR (SELECT count(*) FROM multiagent.authorized_candidates(v_cids)) <> 1
     OR (SELECT count(*) FROM multiagent.authorized_model_calls(v_cids)) <> 1
     OR (SELECT count(*) FROM multiagent.authorized_consolidations(v_cids)) <> 1 THEN
    RAISE EXCEPTION '0049 own-tenant definer projections missed a row';
  END IF;

  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'multiagent' AND table_name = 'authorized_provider_keys'
  ) THEN
    RAISE EXCEPTION '0049 authorized_provider_keys leaked a table';
  END IF;

  IF (SELECT api_key_ref_present FROM multiagent.authorized_provider_keys(v_cids)) IS DISTINCT FROM true
     OR (SELECT key_mask FROM multiagent.authorized_provider_keys(v_cids)) <> '************' THEN
    RAISE EXCEPTION '0049 authorized_provider_keys must expose only presence and mask';
  END IF;

  IF multiagent.key_ref_for_provider(
       '00000000-0000-4000-8000-000000109a00',
       '00000000-0000-4000-8000-000000109a01', 'in_contour') <> v_key_ref THEN
    RAISE EXCEPTION '0049 key_ref_for_provider did not return the caller vault ref';
  END IF;

  IF multiagent.key_ref_for_provider(
       '00000000-0000-4000-8000-000000109b00',
       '00000000-0000-4000-8000-000000109a01', 'in_contour') IS NOT NULL THEN
    RAISE EXCEPTION '0049 key_ref_for_provider leaked a foreign tenant vault ref';
  END IF;
END
$$;

ROLLBACK;

\echo 'ALL 0049 MULTIAGENT CHECKS PASSED'
