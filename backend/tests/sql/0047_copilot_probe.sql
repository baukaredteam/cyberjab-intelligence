-- Non-vacuity probes for migration 0047 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0047_copilot_probe.sql
--
-- Fixtures: 0047_copilot_seed.sql (run as migrator first). Every check raises,
-- so a silent pass is impossible; the last line is the proof. All writes run
-- in one transaction that is rolled back.

\set ON_ERROR_STOP on

\echo '== 0047: schema, RLS, grants and definer privileges =='

DO $$
DECLARE
  v_table text;
  v_privilege text;
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0047 probe must run as cyberjab_app, not %', current_user;
  END IF;
  IF to_regclass('copilot.sessions') IS NULL
     OR to_regclass('copilot.messages') IS NULL
     OR to_regclass('copilot.suggestions') IS NULL THEN
    RAISE EXCEPTION '0047 copilot tables are missing';
  END IF;
  FOREACH v_table IN ARRAY ARRAY[
    'copilot.sessions', 'copilot.messages', 'copilot.suggestions'
  ]
  LOOP
    IF NOT EXISTS (
      SELECT 1 FROM pg_class c
      WHERE c.oid = v_table::regclass
        AND c.relrowsecurity AND c.relforcerowsecurity
    ) THEN
      RAISE EXCEPTION '0047 RLS is not enabled and forced on %', v_table;
    END IF;
    FOREACH v_privilege IN ARRAY ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']
    LOOP
      IF has_table_privilege('cyberjab_app', v_table, v_privilege) THEN
        RAISE EXCEPTION '0047 granted table privilege % on %', v_privilege, v_table;
      END IF;
    END LOOP;
  END LOOP;
  IF NOT has_schema_privilege('cyberjab_app', 'copilot', 'USAGE') THEN
    RAISE EXCEPTION '0047 schema usage grant is missing';
  END IF;
  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'copilot'
        AND policyname IN (
          'sessions_migrator', 'sessions_owner',
          'messages_migrator', 'messages_owner',
          'suggestions_migrator', 'suggestions_owner')) <> 6 THEN
    RAISE EXCEPTION '0047 RLS policies are missing';
  END IF;
  IF has_function_privilege(
       'cyberjab_app', 'copilot.purge_expired(timestamptz, integer)', 'EXECUTE') THEN
    RAISE EXCEPTION '0047 granted purge_expired to cyberjab_app';
  END IF;
  IF has_function_privilege(
       'cyberjab_app', 'copilot.guard_message_mutation()', 'EXECUTE')
     OR has_function_privilege(
       'cyberjab_app', 'copilot.guard_suggestion_mutation()', 'EXECUTE')
     OR has_function_privilege(
       'cyberjab_app', 'copilot.guard_session_delete()', 'EXECUTE') THEN
    RAISE EXCEPTION '0047 granted a guard function to cyberjab_app';
  END IF;
  IF NOT has_function_privilege(
       'cyberjab_app', 'copilot.authorized_sessions(uuid, uuid[])', 'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app', 'copilot.authorized_messages(uuid, uuid[], uuid)', 'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app', 'copilot.authorized_suggestions(uuid, uuid[], uuid)', 'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app',
       'copilot.create_session(uuid, uuid, text, text, uuid, uuid, text, uuid, uuid, uuid, text)',
       'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app',
       'copilot.update_session(uuid, uuid, text, text, uuid, uuid, text, uuid, uuid, uuid, '
       'text, boolean)',
       'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app', 'copilot.lock_suggestion(uuid, uuid)', 'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app',
       'copilot.append_message(uuid, uuid, text, text, uuid, text, uuid, integer, text, '
       'jsonb, jsonb, uuid)',
       'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app',
       'copilot.create_suggestion(uuid, uuid, uuid, text, uuid, uuid, uuid, uuid, uuid, '
       'text, uuid, uuid, jsonb, jsonb, text, text)',
       'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app', 'copilot.apply_suggestion(uuid, text, jsonb)', 'EXECUTE')
     OR NOT has_function_privilege(
       'cyberjab_app', 'copilot.discard_suggestion(uuid, text)', 'EXECUTE') THEN
    RAISE EXCEPTION '0047 is missing an EXECUTE grant on a definer function';
  END IF;
  IF (SELECT count(*) FROM pg_constraint
      WHERE connamespace = 'copilot'::regnamespace
        AND conname IN (
          'fk_copilot_sessions_match', 'fk_copilot_sessions_report',
          'fk_copilot_sessions_hypothesis', 'fk_copilot_sessions_run',
          'fk_copilot_sessions_thread', 'fk_copilot_suggestions_message',
          'fk_copilot_suggestions_artifact', 'fk_copilot_suggestions_inventory',
          'ck_copilot_sessions_context', 'ck_copilot_messages_author',
          'ck_copilot_suggestions_decision', 'ck_copilot_suggestions_target_cols')) <> 12 THEN
    RAISE EXCEPTION '0047 constraints are missing';
  END IF;
END
$$;

BEGIN;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000107a01', true);
SELECT set_config('app.customer_ids', '00000000-0000-4000-8000-000000107a00', true);

\echo '== 0047: sessions, messages, suggestions, CAS and isolation =='

DO $$
DECLARE
  v_customer_a constant uuid := '00000000-0000-4000-8000-000000107a00';
  v_customer_b constant uuid := '00000000-0000-4000-8000-000000107b00';
  v_user_a constant uuid := '00000000-0000-4000-8000-000000107a01';
  v_user_b constant uuid := '00000000-0000-4000-8000-000000107b01';
  v_report_a constant uuid := '00000000-0000-4000-8000-000000107101';
  v_report_b constant uuid := '00000000-0000-4000-8000-000000107102';
  v_revision_a constant uuid := '00000000-0000-4000-8000-000000107201';
  v_revision_b constant uuid := '00000000-0000-4000-8000-000000107202';
  v_client uuid := '00000000-0000-4000-8000-000000107901';
  v_session uuid;
  v_report_session uuid;
  v_user_msg uuid;
  v_assistant_msg uuid;
  v_repeat uuid;
  v_suggestion uuid;
  v_second uuid;
  v_seq integer;
  v_status text;
  v_title text;
BEGIN
  -- Another user cannot be impersonated through the definer writer.
  BEGIN
    PERFORM copilot.create_session(
      v_customer_a, v_user_b, 'x', 'CLIENT', NULL::uuid, NULL::uuid, NULL::text,
      NULL::uuid, NULL::uuid, NULL::uuid, NULL::text);
    RAISE EXCEPTION '0047 accepted another user as the session owner';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;

  -- Tenant B cannot create a session in tenant A.
  BEGIN
    PERFORM copilot.create_session(
      v_customer_b, v_user_b, 'x', 'CLIENT', NULL::uuid, NULL::uuid, NULL::text,
      NULL::uuid, NULL::uuid, NULL::uuid, NULL::text);
    RAISE EXCEPTION '0047 accepted a session outside the tenant scope';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;

  SELECT id INTO v_session
  FROM copilot.create_session(
    v_customer_a, v_user_a, 'Новый диалог', 'CLIENT', NULL::uuid, NULL::uuid,
    NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text);
  IF v_session IS NULL THEN
    RAISE EXCEPTION '0047 create_session returned no row';
  END IF;

  SELECT id INTO v_report_session
  FROM copilot.create_session(
    v_customer_a, v_user_a, '0047 report dialog', 'REPORT', v_report_a,
    v_revision_a, repeat('a', 64), NULL::uuid, NULL::uuid, NULL::uuid, repeat('e', 64));
  IF v_report_session IS NULL THEN
    RAISE EXCEPTION '0047 report session was not created';
  END IF;

  -- A report matched to another tenant is refused by the composite FK.
  BEGIN
    PERFORM copilot.create_session(
      v_customer_a, v_user_a, 'x', 'REPORT', v_report_b, v_revision_b,
      repeat('b', 64), NULL::uuid, NULL::uuid, NULL::uuid, repeat('e', 64));
    RAISE EXCEPTION '0047 accepted a cross-tenant report pin';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;

  -- A revision digest that does not belong to the pinned revision is refused.
  BEGIN
    PERFORM copilot.create_session(
      v_customer_a, v_user_a, 'x', 'REPORT', v_report_a, v_revision_a,
      repeat('b', 64), NULL::uuid, NULL::uuid, NULL::uuid, repeat('e', 64));
    RAISE EXCEPTION '0047 accepted a mismatched report digest';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;

  -- REPORT without the pinned tuple is refused by the context CHECK.
  BEGIN
    PERFORM copilot.create_session(
      v_customer_a, v_user_a, 'x', 'REPORT', NULL::uuid, NULL::uuid, NULL::text,
      NULL::uuid, NULL::uuid, NULL::uuid, NULL::text);
    RAISE EXCEPTION '0047 accepted REPORT without its context pin';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  IF (SELECT count(*) FROM copilot.authorized_sessions(v_user_a, ARRAY[v_customer_a]) s
      WHERE s.id IN (v_session, v_report_session)) <> 2 THEN
    RAISE EXCEPTION '0047 authorized_sessions did not return the owner sessions';
  END IF;
  IF EXISTS (
    SELECT 1 FROM copilot.authorized_sessions(v_user_b, ARRAY[v_customer_b]) s
    WHERE s.id IN (v_session, v_report_session)
  ) THEN
    RAISE EXCEPTION '0047 authorized_sessions leaked across tenants';
  END IF;

  SELECT id, seq INTO v_user_msg, v_seq
  FROM copilot.append_message(
    v_customer_a, v_session, 'user', 'human', v_user_a, NULL::text, NULL::uuid,
    NULL::integer, 'Первый вопрос 0047', '{"kind":"CLIENT"}'::jsonb, '[]'::jsonb, v_client);
  IF v_user_msg IS NULL OR v_seq <> 1 THEN
    RAISE EXCEPTION '0047 append_message did not assign seq 1';
  END IF;
  SELECT title INTO v_title
  FROM copilot.authorized_sessions(v_user_a, ARRAY[v_customer_a]) s
  WHERE s.id = v_session;
  IF v_title <> 'Первый вопрос 0047' THEN
    RAISE EXCEPTION '0047 first user message did not rename the default dialog';
  END IF;

  -- Replaying the same client message id returns the same row and adds none.
  SELECT id INTO v_repeat
  FROM copilot.append_message(
    v_customer_a, v_session, 'user', 'human', v_user_a, NULL::text, NULL::uuid,
    NULL::integer, 'Повтор', '{"kind":"CLIENT"}'::jsonb, '[]'::jsonb, v_client);
  IF v_repeat IS DISTINCT FROM v_user_msg THEN
    RAISE EXCEPTION '0047 client message id replay returned a different row';
  END IF;
  IF (SELECT count(*) FROM copilot.authorized_messages(
        v_user_a, ARRAY[v_customer_a], v_session)) <> 1 THEN
    RAISE EXCEPTION '0047 client message id replay inserted a duplicate';
  END IF;

  SELECT id, seq INTO v_assistant_msg, v_seq
  FROM copilot.append_message(
    v_customer_a, v_session, 'assistant', 'agent', NULL::uuid, 'copilot', NULL::uuid,
    NULL::integer, 'Ответ 0047', '{"kind":"CLIENT"}'::jsonb,
    ('[{"tool":"explain_relevance","toolClass":"READ","verdict":"ALLOW","argsDigest":"'
      || repeat('1', 64) || '","resultDigest":"' || repeat('2', 64)
      || '","durationMs":3}]')::jsonb,
    NULL::uuid);
  IF v_assistant_msg IS NULL OR v_seq <> 2 THEN
    RAISE EXCEPTION '0047 append_message did not assign seq 2';
  END IF;
  IF (SELECT count(*) FROM copilot.authorized_messages(
        v_user_a, ARRAY[v_customer_a], v_session)) <> 2 THEN
    RAISE EXCEPTION '0047 authorized_messages did not return both messages';
  END IF;
  IF (SELECT count(*) FROM copilot.authorized_messages(
        v_user_b, ARRAY[v_customer_b], v_session)) <> 0 THEN
    RAISE EXCEPTION '0047 authorized_messages leaked across tenants';
  END IF;

  SELECT id INTO v_suggestion
  FROM copilot.create_suggestion(
    v_customer_a, v_session, v_assistant_msg, 'NOTE', NULL::uuid, NULL::uuid,
    NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, NULL::uuid, NULL::uuid,
    '{"targetKind":"NOTE","targetId":"0047-note"}'::jsonb, '{"text":"0047 note"}'::jsonb,
    repeat('f', 64), 'copilot');
  IF NOT EXISTS (
    SELECT 1 FROM copilot.authorized_suggestions(v_user_a, ARRAY[v_customer_a], v_session) g
    WHERE g.id = v_suggestion AND g.status = 'PROPOSED'
  ) THEN
    RAISE EXCEPTION '0047 create_suggestion did not store a PROPOSED suggestion';
  END IF;

  -- Suggestions may only attach to an assistant message in the same session.
  BEGIN
    PERFORM copilot.create_suggestion(
      v_customer_a, v_session, v_user_msg, 'NOTE', NULL::uuid, NULL::uuid, NULL::uuid,
      NULL::uuid, NULL::uuid, NULL::text, NULL::uuid, NULL::uuid, '{}'::jsonb, '{}'::jsonb,
      repeat('f', 64), 'copilot');
    RAISE EXCEPTION '0047 accepted a suggestion on a user message';
  EXCEPTION WHEN check_violation THEN NULL;
  END;

  IF NOT EXISTS (
    SELECT 1 FROM copilot.lock_suggestion(v_suggestion, v_customer_a) g
    WHERE g.id = v_suggestion
  ) THEN
    RAISE EXCEPTION '0047 lock_suggestion did not return the owner suggestion';
  END IF;

  PERFORM set_config('app.user_id', v_user_b::text, true);
  PERFORM set_config('app.customer_ids', v_customer_b::text, true);
  IF EXISTS (
    SELECT 1 FROM copilot.lock_suggestion(v_suggestion, v_customer_b) g
    WHERE g.id = v_suggestion
  ) THEN
    RAISE EXCEPTION '0047 lock_suggestion leaked across tenants';
  END IF;
  PERFORM set_config('app.user_id', v_user_a::text, true);
  PERFORM set_config('app.customer_ids', v_customer_a::text, true);

  -- CAS: a wrong digest and a repeated apply both raise serialization_failure.
  BEGIN
    PERFORM copilot.apply_suggestion(v_suggestion, repeat('0', 64), '{"kind":"AUDIT_NOTE"}'::jsonb);
    RAISE EXCEPTION '0047 apply accepted a wrong digest';
  EXCEPTION WHEN serialization_failure THEN NULL;
  END;
  SELECT status INTO v_status
  FROM copilot.apply_suggestion(v_suggestion, repeat('f', 64), '{"kind":"AUDIT_NOTE"}'::jsonb);
  IF v_status <> 'APPLIED' THEN
    RAISE EXCEPTION '0047 apply_suggestion did not move the row to APPLIED';
  END IF;
  BEGIN
    PERFORM copilot.apply_suggestion(v_suggestion, repeat('f', 64), '{"kind":"AUDIT_NOTE"}'::jsonb);
    RAISE EXCEPTION '0047 repeated apply succeeded';
  EXCEPTION WHEN serialization_failure THEN NULL;
  END;

  SELECT id INTO v_second
  FROM copilot.create_suggestion(
    v_customer_a, v_session, v_assistant_msg, 'NOTE', NULL::uuid, NULL::uuid,
    NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, NULL::uuid, NULL::uuid,
    '{"targetKind":"NOTE","targetId":"0047-note-2"}'::jsonb, '{"text":"0047 note 2"}'::jsonb,
    repeat('3', 64), 'copilot');
  BEGIN
    PERFORM copilot.discard_suggestion(v_second, repeat('4', 64));
    RAISE EXCEPTION '0047 discard accepted a wrong digest';
  EXCEPTION WHEN serialization_failure THEN NULL;
  END;
  SELECT status INTO v_status FROM copilot.discard_suggestion(v_second, repeat('3', 64));
  IF v_status <> 'DISCARDED' THEN
    RAISE EXCEPTION '0047 discard_suggestion did not move the row to DISCARDED';
  END IF;
  BEGIN
    PERFORM copilot.discard_suggestion(v_second, repeat('3', 64));
    RAISE EXCEPTION '0047 repeated discard succeeded';
  EXCEPTION WHEN serialization_failure THEN NULL;
  END;

  -- Archived sessions reject new messages.
  SELECT status INTO v_status
  FROM copilot.update_session(
    v_customer_a, v_report_session, NULL, NULL, NULL::uuid, NULL::uuid, NULL::text,
    NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, true);
  IF v_status <> 'ARCHIVED' THEN
    RAISE EXCEPTION '0047 update_session did not archive the session';
  END IF;
  BEGIN
    PERFORM copilot.append_message(
      v_customer_a, v_report_session, 'user', 'human', v_user_a, NULL::text, NULL::uuid,
      NULL::integer, 'x', '{"kind":"CLIENT"}'::jsonb, '[]'::jsonb, NULL::uuid);
    RAISE EXCEPTION '0047 appended a message to an archived session';
  EXCEPTION WHEN check_violation THEN
    IF SQLERRM NOT LIKE '%copilot:session_archived:%' THEN
      RAISE;
    END IF;
  END;

  -- cyberjab_app has no direct table privilege on copilot.sessions.
  BEGIN
    PERFORM count(*) FROM copilot.sessions;
    RAISE EXCEPTION '0047 cyberjab_app read copilot.sessions directly';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
END
$$;

ROLLBACK;

\echo 'ALL 0047 COPILOT CHECKS PASSED'
