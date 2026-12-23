-- Non-vacuity probes for migration 0045 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0045_harness_probe.sql
--
-- Fixtures: 0045_harness_seed.sql (run as migrator first). Every check raises,
-- so a silent pass is impossible; the last line is the proof. All writes run in
-- one transaction that is rolled back, so the probe leaves no rows behind.

\set ON_ERROR_STOP on

\echo '== 0045: schema flags, definers, triggers and privileges =='

DO $$
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0045 probe must run as cyberjab_app, not %', current_user;
  END IF;
  IF (SELECT count(*) FROM pg_class
      WHERE oid IN ('harness.runs'::regclass,
                    'harness.run_events'::regclass,
                    'harness.artifacts'::regclass,
                    'harness.gate_results'::regclass)
        AND relrowsecurity AND relforcerowsecurity) <> 4 THEN
    RAISE EXCEPTION '0045 RLS ENABLE+FORCE is missing';
  END IF;
  IF to_regclass('harness.execution_approvals') IS NOT NULL THEN
    RAISE EXCEPTION '0045 must not create harness.execution_approvals';
  END IF;
  IF (SELECT count(*) FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace
      WHERE n.nspname = 'harness'
        AND p.proname IN ('authorized_runs', 'authorized_run',
                          'authorized_run_events', 'authorized_artifacts',
                          'authorized_artifact', 'authorized_gate_results',
                          'create_run', 'next_run_event_seq', 'append_run_event',
                          'append_artifact', 'append_gate_result',
                          'cas_run_state', 'cas_artifact_status', 'cancel_run')
        AND p.prosecdef
        AND p.proconfig @> ARRAY['search_path=pg_catalog']) <> 14 THEN
    RAISE EXCEPTION '0045 definer functions or their fixed search_path are missing';
  END IF;
  IF (SELECT count(*) FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace
      WHERE n.nspname = 'harness'
        AND p.proname IN ('guard_run_mutation', 'guard_artifact_mutation')
        AND NOT p.prosecdef
        AND p.proconfig @> ARRAY['search_path=pg_catalog']) <> 2 THEN
    RAISE EXCEPTION '0045 guard functions are missing or wrong';
  END IF;
  IF has_table_privilege('cyberjab_app', 'harness.runs', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'harness.runs', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'harness.runs', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'harness.runs', 'DELETE')
     OR has_table_privilege('cyberjab_app', 'harness.run_events', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'harness.run_events', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'harness.run_events', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'harness.run_events', 'DELETE')
     OR has_table_privilege('cyberjab_app', 'harness.artifacts', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'harness.artifacts', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'harness.artifacts', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'harness.artifacts', 'DELETE')
     OR has_table_privilege('cyberjab_app', 'harness.gate_results', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'harness.gate_results', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'harness.gate_results', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'harness.gate_results', 'DELETE') THEN
    RAISE EXCEPTION '0045 grants a direct table privilege to cyberjab_app';
  END IF;
  IF has_function_privilege(
       'cyberjab_app', 'harness.authorized_runs(uuid[])', 'EXECUTE') IS NOT TRUE
     OR has_function_privilege(
       'cyberjab_app', 'harness.create_run(uuid, uuid, text, jsonb, uuid, text, jsonb)', 'EXECUTE') IS NOT TRUE
     OR has_function_privilege(
       'cyberjab_app', 'harness.cancel_run(uuid, uuid, uuid, text)', 'EXECUTE') IS NOT TRUE THEN
    RAISE EXCEPTION '0045 runtime cannot execute a definer function';
  END IF;
  IF (SELECT count(*) FROM pg_trigger
      WHERE tgname IN ('trg_harness_runs_guard',
                       'trg_harness_artifacts_guard',
                       'trg_harness_run_events_immutable',
                       'trg_harness_gate_results_immutable')
        AND NOT tgisinternal) <> 4 THEN
    RAISE EXCEPTION '0045 append-only or CAS guard trigger is missing';
  END IF;
  IF (SELECT count(*) FROM pg_constraint
      WHERE conname IN ('uq_profile_revisions_customer_id',
                        'uq_inventory_revisions_customer_id')
        AND contype = 'u') <> 2 THEN
    RAISE EXCEPTION '0045 additive revision UNIQUE constraints are missing';
  END IF;
  IF (SELECT count(*) FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname IN ('app', 'identity', 'customers', 'intelligence',
                          'relevance', 'analysis', 'assessment', 'review',
                          'products', 'search', 'memory', 'm6', 'intel',
                          'onboarding', 'agents', 'hunting', 'governance',
                          'operations', 'harness')
        AND pg_get_userbyid(c.relowner) = 'cyberjab_app') <> 0 THEN
    RAISE EXCEPTION '0045 runtime role owns application objects';
  END IF;
END
$$;

BEGIN;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000105a01', true);
SELECT set_config('app.customer_ids',
  '00000000-0000-4000-8000-000000105a00', true);

\echo '== 0045: create_run idempotency, events, artifacts, gates and CAS =='

DO $$
DECLARE
  v_customer constant uuid := '00000000-0000-4000-8000-000000105a00';
  v_analyst constant uuid := '00000000-0000-4000-8000-000000105a01';
  v_reviewer constant uuid := '00000000-0000-4000-8000-000000105a02';
  v_report constant uuid := '00000000-0000-4000-8000-000000105101';
  v_revision constant uuid := '00000000-0000-4000-8000-000000105201';
  v_run constant uuid := '00000000-0000-4000-8000-000000105701';
  v_artifact1 constant uuid := '00000000-0000-4000-8000-000000105801';
  v_child constant uuid := '00000000-0000-4000-8000-000000105802';
  v_artifact3 constant uuid := '00000000-0000-4000-8000-000000105803';
  v_returned uuid;
  v_created boolean;
  v_rev uuid;
  v_next uuid;
  v_artifact_rev uuid;
BEGIN
  SELECT r.run_id, r.created INTO v_returned, v_created
  FROM harness.create_run(
    v_run, v_customer, 'REPORT_REVISION',
    jsonb_build_object('reportId', v_report),
    v_analyst, repeat('1', 64),
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":8}'::jsonb) r;
  IF v_returned <> v_run OR NOT v_created THEN
    RAISE EXCEPTION '0045 create_run did not create the run';
  END IF;

  SELECT r.run_id, r.created INTO v_returned, v_created
  FROM harness.create_run(
    '00000000-0000-4000-8000-000000105799', v_customer, 'REPORT_REVISION',
    jsonb_build_object('reportId', v_report),
    v_analyst, repeat('1', 64),
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":8}'::jsonb) r;
  IF v_returned <> v_run OR v_created THEN
    RAISE EXCEPTION '0045 duplicate create_run was not idempotent';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_runs(ARRAY[v_customer]::uuid[])) <> 1 THEN
    RAISE EXCEPTION '0045 own run list is not exactly one row';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_run(v_run, ARRAY[v_customer]::uuid[])
      WHERE status = 'RUNNING' AND current_stage = 'S0'
        AND idempotency_key = repeat('1', 64)) <> 1 THEN
    RAISE EXCEPTION '0045 own run was not projected with its fields';
  END IF;

  BEGIN
    PERFORM harness.create_run(
      gen_random_uuid(), v_customer, 'REPORT_REVISION',
      jsonb_build_object('reportId', v_report),
      v_analyst, repeat('2', 64),
      '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10}'::jsonb);
    RAISE EXCEPTION '0045 accepted a budget without maxStages';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  IF harness.next_run_event_seq(v_customer, v_run) <> 2 THEN
    RAISE EXCEPTION '0045 next_run_event_seq did not return 2 after RUN_CREATED';
  END IF;
  BEGIN
    PERFORM harness.append_run_event(
      gen_random_uuid(), v_customer, v_run, 3, 'S0', 'STAGE_STARTED',
      NULL, v_analyst, 'USER', '{}'::jsonb);
    RAISE EXCEPTION '0045 accepted a non-gapless event seq';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_run_event(
      gen_random_uuid(), v_customer, v_run, 2, 'S0', 'STAGE_STARTED',
      NULL, v_analyst, 'USER', '{"token":"synthetic"}'::jsonb);
    RAISE EXCEPTION '0045 accepted a forbidden event payload key';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  PERFORM harness.append_run_event(
    '00000000-0000-4000-8000-000000105702', v_customer, v_run, 2, 'S0',
    'STAGE_STARTED', NULL, v_analyst, 'USER', '{"stageCode":"S0"}'::jsonb);
  IF harness.next_run_event_seq(v_customer, v_run) <> 3 THEN
    RAISE EXCEPTION '0045 gapless seq did not advance to 3';
  END IF;

  v_returned := harness.append_artifact(
    v_artifact1, v_customer, v_run, 'S0', 'RUN_CONTEXT', 1, NULL,
    '{"schemaVersion":1,"note":"synthetic"}'::jsonb, repeat('c', 64),
    v_report, v_revision, repeat('a', 64), NULL, NULL, v_analyst);
  IF v_returned <> v_artifact1 THEN
    RAISE EXCEPTION '0045 append_artifact did not return the artifact id';
  END IF;
  v_returned := harness.append_artifact(
    gen_random_uuid(), v_customer, v_run, 'S0', 'RUN_CONTEXT', 1, NULL,
    '{"schemaVersion":1}'::jsonb, repeat('c', 64),
    v_report, v_revision, repeat('a', 64), NULL, NULL, v_analyst);
  IF v_returned <> v_artifact1 THEN
    RAISE EXCEPTION '0045 duplicate append_artifact was not idempotent';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_artifacts(v_run, ARRAY[v_customer]::uuid[])) <> 1 THEN
    RAISE EXCEPTION '0045 duplicate artifact produced a second row';
  END IF;
  BEGIN
    PERFORM harness.append_artifact(
      gen_random_uuid(), v_customer, v_run, 'S1', 'INTEL_BRIEF', 1, NULL,
      '{}'::jsonb, repeat('d', 64), v_report,
      '00000000-0000-4000-8000-000000105203', repeat('a', 64),
      NULL, NULL, v_analyst);
    RAISE EXCEPTION '0045 P2-1 accepted a revision of another report';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_artifact(
      gen_random_uuid(), v_customer, v_run, 'S0', 'RUN_CONTEXT', 1, NULL,
      '{}'::jsonb, 'not-a-digest', NULL, NULL, NULL, NULL, NULL, v_analyst);
    RAISE EXCEPTION '0045 accepted a malformed artifact digest';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_artifact(
      gen_random_uuid(), v_customer, v_run, 'S1', 'INTEL_BRIEF', 1, NULL,
      '{}'::jsonb, repeat('d', 64), v_report, NULL, NULL, NULL, NULL, v_analyst);
    RAISE EXCEPTION '0045 accepted partially set report pins';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_artifact(
      gen_random_uuid(), v_customer, v_run, 'S0', 'RUN_CONTEXT', 1, NULL,
      '{}'::jsonb, repeat('d', 64), NULL, NULL, NULL, NULL, NULL, v_analyst);
    RAISE EXCEPTION '0045 accepted two active artifacts of the same type';
  EXCEPTION WHEN unique_violation THEN
    NULL;
  END;
  v_returned := harness.append_artifact(
    v_child, v_customer, v_run, 'S0', 'RUN_CONTEXT', 1, v_artifact1,
    '{"schemaVersion":1,"note":"revision"}'::jsonb, repeat('e', 64),
    v_report, v_revision, repeat('a', 64), NULL, NULL, v_analyst);
  IF v_returned <> v_child THEN
    RAISE EXCEPTION '0045 revision artifact with parent was refused';
  END IF;
  v_returned := harness.append_artifact(
    v_artifact3, v_customer, v_run, 'S2', 'HYPOTHESIS_PROPOSAL', 1, NULL,
    '{"schemaVersion":1}'::jsonb, repeat('9', 64),
    v_report, v_revision, repeat('a', 64), NULL, NULL, v_analyst);
  IF v_returned <> v_artifact3 THEN
    RAISE EXCEPTION '0045 second artifact type was refused';
  END IF;

  PERFORM harness.append_gate_result(
    '00000000-0000-4000-8000-000000105901', v_customer, v_run, v_artifact1,
    'G0', 'PASS', 'PROVENANCE_OK', '{}'::jsonb, NULL);
  BEGIN
    PERFORM harness.append_gate_result(
      gen_random_uuid(), v_customer, v_run, v_artifact1,
      'G0', 'PASS', 'PROVENANCE_OK', '{"token":"synthetic"}'::jsonb, NULL);
    RAISE EXCEPTION '0045 accepted a forbidden gate detail key';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  SELECT revision_id INTO v_artifact_rev
  FROM harness.authorized_artifact(v_artifact1, ARRAY[v_customer]::uuid[]);
  BEGIN
    PERFORM harness.cas_artifact_status(
      v_customer, v_artifact1, gen_random_uuid(), 'ACCEPTED');
    RAISE EXCEPTION '0045 accepted a stale artifact CAS revision';
  EXCEPTION WHEN serialization_failure THEN
    NULL;
  END;
  v_next := harness.cas_artifact_status(
    v_customer, v_artifact1, v_artifact_rev, 'ACCEPTED');
  IF v_next = v_artifact_rev THEN
    RAISE EXCEPTION '0045 artifact CAS did not rotate the revision';
  END IF;
  v_next := harness.cas_artifact_status(
    v_customer, v_artifact1, v_next, 'SUPERSEDED');
  IF (SELECT count(*) FROM harness.authorized_artifact(
        v_artifact1, ARRAY[v_customer]::uuid[])
      WHERE status = 'SUPERSEDED') <> 1 THEN
    RAISE EXCEPTION '0045 artifact CAS did not persist SUPERSEDED';
  END IF;

  SELECT revision_id INTO v_artifact_rev
  FROM harness.authorized_artifact(v_artifact3, ARRAY[v_customer]::uuid[]);
  BEGIN
    PERFORM harness.append_gate_result(
      gen_random_uuid(), v_customer, v_run, v_artifact3, 'H1', 'ACCEPT',
      'REVIEWED', jsonb_build_object('expectedArtifactDigest', repeat('9', 64)),
      v_analyst);
    RAISE EXCEPTION '0045 accepted a self-review';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  PERFORM set_config('app.user_id', v_reviewer::text, true);
  BEGIN
    PERFORM harness.append_gate_result(
      gen_random_uuid(), v_customer, v_run, v_artifact3, 'H1', 'ACCEPT',
      'REVIEWED', '{}'::jsonb, v_reviewer);
    RAISE EXCEPTION '0045 accepted a human gate without expectedArtifactDigest';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_gate_result(
      gen_random_uuid(), v_customer, v_run, v_artifact3, 'H1', 'ACCEPT',
      'REVIEWED', jsonb_build_object('expectedArtifactDigest', repeat('0', 64)),
      v_reviewer);
    RAISE EXCEPTION '0045 accepted a stale artifact digest';
  EXCEPTION WHEN serialization_failure THEN
    NULL;
  END;
  PERFORM harness.append_gate_result(
    gen_random_uuid(), v_customer, v_run, v_artifact3, 'H1', 'REQUEST_CHANGES',
    'FORMAT_FIX', jsonb_build_object('expectedArtifactDigest', repeat('9', 64)),
    v_reviewer);
  PERFORM harness.append_gate_result(
    '00000000-0000-4000-8000-000000105902', v_customer, v_run, v_artifact3,
    'H1', 'ACCEPT', 'REVIEWED',
    jsonb_build_object(
      'expectedArtifactDigest', repeat('9', 64),
      'expectedArtifactId', v_artifact3::text,
      'expectedRevisionId', v_artifact_rev::text,
      'round', 1),
    v_reviewer);
  BEGIN
    PERFORM harness.append_gate_result(
      gen_random_uuid(), v_customer, v_run, v_artifact3, 'H1', 'REJECT',
      'REVIEWED', jsonb_build_object('expectedArtifactDigest', repeat('9', 64)),
      v_reviewer);
    RAISE EXCEPTION '0045 accepted a second final human decision';
  EXCEPTION WHEN serialization_failure THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_gate_result(
      gen_random_uuid(), v_customer, v_run, v_artifact3, 'H1', 'REQUEST_CHANGES',
      'FORMAT_FIX', jsonb_build_object('expectedArtifactDigest', repeat('9', 64)),
      v_reviewer);
    RAISE EXCEPTION '0045 P2-2 accepted REQUEST_CHANGES after a final decision';
  EXCEPTION WHEN serialization_failure THEN
    NULL;
  END;
  PERFORM set_config('app.user_id', v_analyst::text, true);

  SELECT revision_id INTO v_rev
  FROM harness.authorized_run(v_run, ARRAY[v_customer]::uuid[]);
  BEGIN
    PERFORM harness.cas_run_state(
      v_customer, v_run, gen_random_uuid(), 'RUNNING', 'S1');
    RAISE EXCEPTION '0045 accepted a stale run CAS revision';
  EXCEPTION WHEN serialization_failure THEN
    NULL;
  END;
  v_next := harness.cas_run_state(v_customer, v_run, v_rev, 'RUNNING', 'S1');
  IF v_next = v_rev THEN
    RAISE EXCEPTION '0045 run CAS did not rotate the revision';
  END IF;
  BEGIN
    PERFORM harness.cas_run_state(v_customer, v_run, v_next, 'RUNNING', 'S0');
    RAISE EXCEPTION '0045 accepted a backward run stage transition';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  v_next := harness.cas_run_state(v_customer, v_run, v_next, 'RUNNING', 'S2');
  v_next := harness.cas_run_state(v_customer, v_run, v_next, 'WAITING_HUMAN', 'S2');
  BEGIN
    PERFORM harness.cas_run_state(v_customer, v_run, v_next, 'NO_GO', 'S2');
    RAISE EXCEPTION '0045 accepted WAITING_HUMAN -> NO_GO';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  v_next := harness.cas_run_state(v_customer, v_run, v_next, 'RUNNING', 'S3');

  v_next := harness.cancel_run(v_customer, v_run, v_analyst, 'USER_CANCELLED');
  IF (SELECT count(*) FROM harness.authorized_run(v_run, ARRAY[v_customer]::uuid[])
      WHERE status = 'CANCELLED' AND current_stage = 'DONE'
        AND revision_id = v_next) <> 1 THEN
    RAISE EXCEPTION '0045 cancel_run did not persist CANCELLED/DONE';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_run_events(
        v_run, ARRAY[v_customer]::uuid[])
      WHERE event_type = 'CANCELLED' AND seq = 3
        AND payload->>'reasonCode' = 'USER_CANCELLED') <> 1 THEN
    RAISE EXCEPTION '0045 cancel_run did not append the gapless CANCELLED event';
  END IF;
  IF (SELECT count(*) FROM governance.audit_events
      WHERE action = 'HARNESS_RUN_CANCELLED'
        AND correlation_id = v_run::text
        AND object_id = v_run) <> 1 THEN
    RAISE EXCEPTION '0045 cancel_run did not mirror to governance.audit_events';
  END IF;
  BEGIN
    PERFORM harness.cancel_run(v_customer, v_run, v_analyst, 'USER_CANCELLED');
    RAISE EXCEPTION '0045 cancelled an already terminal run';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_artifact(
      gen_random_uuid(), v_customer, v_run, 'S4', 'QUERY_DRAFT', 1, NULL,
      '{}'::jsonb, repeat('7', 64), NULL, NULL, NULL, NULL, NULL, v_analyst);
    RAISE EXCEPTION '0045 accepted an artifact into a cancelled run';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_run_event(
      gen_random_uuid(), v_customer, v_run, 4, 'S3', 'KILLED', NULL,
      v_analyst, 'USER', '{}'::jsonb);
    RAISE EXCEPTION '0045 P2-3 accepted an event on a terminal run';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.append_gate_result(
      gen_random_uuid(), v_customer, v_run, NULL, 'G5', 'PASS',
      'COVERAGE_CONFIRMED', '{}'::jsonb, NULL);
    RAISE EXCEPTION '0045 P2-3 accepted a gate result on a terminal run';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
END
$$;

\echo '== 0045: tenant isolation =='

DO $$
DECLARE
  v_customer_a constant uuid := '00000000-0000-4000-8000-000000105a00';
  v_customer_b constant uuid := '00000000-0000-4000-8000-000000105b00';
  v_analyst_a constant uuid := '00000000-0000-4000-8000-000000105a01';
  v_analyst_b constant uuid := '00000000-0000-4000-8000-000000105b01';
  v_run_a constant uuid := '00000000-0000-4000-8000-000000105701';
  v_artifact1 constant uuid := '00000000-0000-4000-8000-000000105801';
BEGIN
  PERFORM set_config('app.user_id', v_analyst_b::text, true);
  PERFORM set_config('app.customer_ids', v_customer_b::text, true);
  IF (SELECT count(*) FROM harness.authorized_runs(ARRAY[v_customer_a]::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0045 run list leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_run(v_run_a, ARRAY[v_customer_b]::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0045 single run leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_run_events(v_run_a, ARRAY[v_customer_b]::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0045 run events leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_artifacts(v_run_a, ARRAY[v_customer_b]::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0045 artifacts leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_artifact(v_artifact1, ARRAY[v_customer_b]::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0045 single artifact leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM harness.authorized_gate_results(v_run_a, ARRAY[v_customer_b]::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0045 gate results leaked to another tenant';
  END IF;
  BEGIN
    PERFORM harness.create_run(
      gen_random_uuid(), v_customer_a, 'REPORT_REVISION',
      jsonb_build_object('reportId', '00000000-0000-4000-8000-000000105101'),
      v_analyst_b, repeat('3', 64),
      '{"maxTokens":1,"maxCost":1,"maxToolCalls":1,"maxStages":1}'::jsonb);
    RAISE EXCEPTION '0045 accepted a write outside the caller tenant';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  BEGIN
    PERFORM harness.cas_run_state(
      v_customer_a, v_run_a, gen_random_uuid(), 'RUNNING', 'S1');
    RAISE EXCEPTION '0045 accepted a CAS outside the caller tenant';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  BEGIN
    UPDATE harness.runs SET status = 'FAILED' WHERE id = v_run_a;
    RAISE EXCEPTION '0045 allowed a direct run UPDATE';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  BEGIN
    DELETE FROM harness.run_events WHERE run_id = v_run_a;
    RAISE EXCEPTION '0045 allowed a direct run_events DELETE';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  PERFORM set_config('app.user_id', v_analyst_a::text, true);
  PERFORM set_config('app.customer_ids', v_customer_a::text, true);
END
$$;

\echo '== 0045: P3-01 substring check in hunting.insert_hunt_hypothesis_evidence =='

DO $$
DECLARE
  v_customer constant uuid := '00000000-0000-4000-8000-000000105a00';
  v_analyst constant uuid := '00000000-0000-4000-8000-000000105a01';
  v_report constant uuid := '00000000-0000-4000-8000-000000105101';
  v_revision constant uuid := '00000000-0000-4000-8000-000000105201';
  v_revision_b constant uuid := '00000000-0000-4000-8000-000000105202';
  v_hypothesis uuid;
  v_quote constant text :=
    'Synthetic sentence used as a verbatim hunt evidence quote.';
BEGIN
  v_hypothesis := hunting.insert_hunt_hypothesis(
    '00000000-0000-4000-8000-000000105401', v_customer, v_report,
    repeat('a', 64), 'T1059.001', 'windows_sysmon',
    'Synthetic 0045 harness hypothesis statement.',
    '{"sourceReliability":"B","informationCredibility":"2","confidence":"MODERATE"}'::jsonb,
    '{"query":"SELECT * FROM events","mapping":[],"staticCheck":"PASS"}'::jsonb,
    repeat('8', 64));

  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_evidence(
      gen_random_uuid(), v_customer, v_hypothesis,
      'Fabricated sentence absent from the report.', v_revision, 0, true);
    RAISE EXCEPTION '0045 P3-01 accepted a fabricated verified quote';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence(
        ARRAY[v_customer]::uuid[], v_hypothesis)) <> 0 THEN
    RAISE EXCEPTION '0045 P3-01 left a row after a fabricated quote';
  END IF;

  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_evidence(
      gen_random_uuid(), v_customer, v_hypothesis,
      lower(v_quote), v_revision, 1, true);
    RAISE EXCEPTION '0045 P3-01 accepted a case-changed verified quote';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_evidence(
      gen_random_uuid(), v_customer, v_hypothesis,
      ' ' || v_quote, v_revision, 2, true);
    RAISE EXCEPTION '0045 P3-01 accepted a whitespace-padded verified quote';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_evidence(
      gen_random_uuid(), v_customer, v_hypothesis,
      '   ', v_revision, 3, true);
    RAISE EXCEPTION '0045 P3-01 accepted a blank verified quote';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  PERFORM hunting.insert_hunt_hypothesis_evidence(
    '00000000-0000-4000-8000-000000105501', v_customer, v_hypothesis,
    v_quote, v_revision, 0, true);
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence(
        ARRAY[v_customer]::uuid[], v_hypothesis)
      WHERE quote = v_quote AND verified) <> 1 THEN
    RAISE EXCEPTION '0045 P3-01 exact substring was not projected';
  END IF;

  PERFORM hunting.insert_hunt_hypothesis_evidence(
    gen_random_uuid(), v_customer, v_hypothesis, v_quote, v_revision, 1, false);
  PERFORM hunting.insert_hunt_hypothesis_evidence(
    gen_random_uuid(), v_customer, v_hypothesis, v_quote, v_revision, 2, NULL);
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence(
        ARRAY[v_customer]::uuid[], v_hypothesis)) <> 1 THEN
    RAISE EXCEPTION '0045 P3-01 unverified evidence leaked into the projection';
  END IF;

  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_evidence(
      gen_random_uuid(), v_customer, v_hypothesis,
      v_quote, v_revision_b, 3, true);
    RAISE EXCEPTION '0045 P3-01 accepted a foreign evidence revision';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
END
$$;

ROLLBACK;

\echo 'ALL 0045 HARNESS CHECKS PASSED'
