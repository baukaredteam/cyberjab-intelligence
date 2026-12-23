-- Non-vacuity probes for migration 0044 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0044_hunt_probe.sql
--
-- Fixtures: 0044_hunt_seed.sql (run as migrator first). Every check raises, so
-- a silent pass is impossible; the last line is the proof. All writes run in
-- one transaction that is rolled back, so the probe is read-only against the
-- seeded fixtures.

\set ON_ERROR_STOP on

\echo '== 0044: schema flags, definers, triggers and privileges =='

DO $$
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0044 probe must run as cyberjab_app, not %', current_user;
  END IF;
  IF (SELECT count(*) FROM pg_class
      WHERE oid IN ('hunting.hunt_hypotheses'::regclass,
                    'hunting.hunt_hypothesis_evidence'::regclass,
                    'hunting.hunt_hypothesis_feedback'::regclass)
        AND relrowsecurity AND relforcerowsecurity) <> 3 THEN
    RAISE EXCEPTION '0044 RLS ENABLE+FORCE is missing';
  END IF;
  IF (SELECT count(*) FROM pg_proc
      WHERE proname IN ('authorized_hunt_hypotheses',
                        'authorized_hunt_hypothesis',
                        'authorized_hunt_hypothesis_evidence',
                        'authorized_hunt_hypothesis_feedback',
                        'insert_hunt_hypothesis',
                        'insert_hunt_hypothesis_evidence',
                        'insert_hunt_hypothesis_feedback',
                        'cas_hunt_hypothesis')
        AND prosecdef
        AND proconfig @> ARRAY['search_path=pg_catalog']) <> 8 THEN
    RAISE EXCEPTION '0044 definer functions or their fixed search_path are missing';
  END IF;
  IF has_table_privilege('cyberjab_app', 'hunting.hunt_hypotheses', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypotheses', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypotheses', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypotheses', 'DELETE')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_evidence', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_evidence', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_evidence', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_evidence', 'DELETE')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_feedback', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_feedback', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_feedback', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'hunting.hunt_hypothesis_feedback', 'DELETE') THEN
    RAISE EXCEPTION '0044 grants a direct table privilege to cyberjab_app';
  END IF;
  IF has_function_privilege(
       'cyberjab_app', 'hunting.authorized_hunt_hypotheses(uuid[])', 'EXECUTE') IS NOT TRUE
     OR has_function_privilege(
       'cyberjab_app', 'hunting.insert_hunt_hypothesis(uuid, uuid, uuid, text, text, text, text, jsonb, jsonb, text)', 'EXECUTE') IS NOT TRUE
     OR has_function_privilege(
       'cyberjab_app', 'hunting.cas_hunt_hypothesis(uuid, uuid, uuid, text, text, uuid, jsonb, uuid)', 'EXECUTE') IS NOT TRUE THEN
    RAISE EXCEPTION '0044 runtime cannot execute a definer function';
  END IF;
  IF (SELECT count(*) FROM pg_trigger
      WHERE tgname IN ('trg_hunting_hunt_hypotheses_guard',
                       'trg_hunting_hunt_hypothesis_evidence_immutable',
                       'trg_hunting_hunt_hypothesis_feedback_immutable')
        AND NOT tgisinternal) <> 3 THEN
    RAISE EXCEPTION '0044 append-only or CAS guard trigger is missing';
  END IF;
END
$$;

BEGIN;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000104a01', true);
SELECT set_config('app.customer_ids',
  '00000000-0000-4000-8000-000000104a00', true);

\echo '== 0044: idempotent hypothesis write and projections =='

DO $$
DECLARE
  v_hypothesis uuid := '00000000-0000-4000-8000-000000104401';
  v_returned uuid;
  v_revision uuid;
  v_next uuid;
BEGIN
  v_returned := hunting.insert_hunt_hypothesis(
    v_hypothesis,
    '00000000-0000-4000-8000-000000104a00',
    '00000000-0000-4000-8000-000000104101',
    repeat('a', 64),
    'T1059.001',
    'windows_sysmon',
    'Synthetic hunt hypothesis statement.',
    '{"sourceReliability":"B","informationCredibility":"2","confidence":"MODERATE"}'::jsonb,
    '{"query":"SELECT * FROM events","mapping":[{"sigmaField":"EventID","qradarField":"event_id","source":"DETERMINISTIC"}],"staticCheck":"PASS","note":"static"}'::jsonb,
    repeat('c', 64)
  );
  IF v_returned <> v_hypothesis THEN
    RAISE EXCEPTION '0044 insert did not return the hypothesis id';
  END IF;

  -- Duplicate content is idempotent: it returns the first id, no second row.
  v_returned := hunting.insert_hunt_hypothesis(
    '00000000-0000-4000-8000-000000104402',
    '00000000-0000-4000-8000-000000104a00',
    '00000000-0000-4000-8000-000000104101',
    repeat('a', 64),
    'T1059.001',
    'windows_sysmon',
    'Synthetic hunt hypothesis statement.',
    '{"sourceReliability":"B","informationCredibility":"2","confidence":"MODERATE"}'::jsonb,
    '{"query":"SELECT * FROM events","mapping":[],"staticCheck":"PASS","note":"static"}'::jsonb,
    repeat('c', 64)
  );
  IF v_returned <> v_hypothesis THEN
    RAISE EXCEPTION '0044 duplicate insert was not idempotent';
  END IF;

  IF (SELECT count(*) FROM hunting.authorized_hunt_hypotheses(
        ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[])) <> 1 THEN
    RAISE EXCEPTION '0044 own hypothesis list is not exactly one row';
  END IF;
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis(
        v_hypothesis, ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[])
      WHERE status = 'PROPOSED'
        AND report_digest = repeat('a', 64)
        AND technique_id = 'T1059.001'
        AND admiralty->>'confidence' = 'MODERATE'
        AND aql->>'staticCheck' = 'PASS') <> 1 THEN
    RAISE EXCEPTION '0044 own hypothesis was not projected with its fields';
  END IF;

  -- Verified evidence is projected; unverified evidence stays hidden.
  PERFORM hunting.insert_hunt_hypothesis_evidence(
    '00000000-0000-4000-8000-000000104501',
    '00000000-0000-4000-8000-000000104a00',
    v_hypothesis,
    'Synthetic sentence used as a verbatim hunt evidence quote.',
    '00000000-0000-4000-8000-000000104201',
    0,
    true
  );
  PERFORM hunting.insert_hunt_hypothesis_evidence(
    '00000000-0000-4000-8000-000000104502',
    '00000000-0000-4000-8000-000000104a00',
    v_hypothesis,
    'Unverified quote.',
    '00000000-0000-4000-8000-000000104201',
    1,
    false
  );
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence(
        ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[],
        v_hypothesis)
      WHERE quote = 'Synthetic sentence used as a verbatim hunt evidence quote.'
        AND verified) <> 1 THEN
    RAISE EXCEPTION '0044 verified evidence is not projected';
  END IF;
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence(
        ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[],
        v_hypothesis)) <> 1 THEN
    RAISE EXCEPTION '0044 unverified evidence leaked into the projection';
  END IF;

  -- Append-only feedback via the reviewer account.
  PERFORM hunting.insert_hunt_hypothesis_feedback(
    '00000000-0000-4000-8000-000000104601',
    '00000000-0000-4000-8000-000000104a00',
    v_hypothesis,
    'ACCEPT',
    'aviation',
    'T1059.001',
    'Accepted statement.',
    '00000000-0000-4000-8000-000000104a01'
  );
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_feedback(
        ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[],
        v_hypothesis)
      WHERE kind = 'ACCEPT'
        AND accepted_statement = 'Accepted statement.'
        AND reviewer_id = '00000000-0000-4000-8000-000000104a01') <> 1 THEN
    RAISE EXCEPTION '0044 own feedback is not projected';
  END IF;

  -- CAS: stale revision is refused and the matching revision rotates the token.
  SELECT revision_id INTO v_revision
  FROM hunting.authorized_hunt_hypothesis(
    v_hypothesis, ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[]);
  BEGIN
    PERFORM hunting.cas_hunt_hypothesis(
      v_hypothesis,
      '00000000-0000-4000-8000-000000104a00',
      gen_random_uuid(),
      'IN_REVIEW', NULL, NULL, NULL, NULL);
    RAISE EXCEPTION '0044 accepted a stale CAS revision';
  EXCEPTION WHEN serialization_failure THEN
    NULL;
  END;
  v_next := hunting.cas_hunt_hypothesis(
    v_hypothesis,
    '00000000-0000-4000-8000-000000104a00',
    v_revision,
    'IN_REVIEW',
    'Reviewer note.',
    NULL,
    NULL,
    '00000000-0000-4000-8000-000000104601'
  );
  IF v_next = v_revision THEN
    RAISE EXCEPTION '0044 CAS did not rotate the revision id';
  END IF;
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis(
        v_hypothesis, ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[])
      WHERE status = 'IN_REVIEW'
        AND note = 'Reviewer note.'
        AND feedback_ref = '00000000-0000-4000-8000-000000104601') <> 1 THEN
    RAISE EXCEPTION '0044 CAS did not persist the review fields';
  END IF;
END
$$;

\echo '== 0044: tenant isolation, negative checks and append-only =='

DO $$
DECLARE
  v_hypothesis uuid := '00000000-0000-4000-8000-000000104401';
BEGIN
  -- Tenant B sees nothing of tenant A, even when it forges A's id argument.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000104b01', true);
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000104b00', true);
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypotheses(
        ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0044 hypothesis leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis(
        v_hypothesis, ARRAY['00000000-0000-4000-8000-000000104b00']::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0044 single hypothesis leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence(
        ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[],
        v_hypothesis)) <> 0 THEN
    RAISE EXCEPTION '0044 evidence leaked to another tenant';
  END IF;
  IF (SELECT count(*) FROM hunting.authorized_hunt_hypothesis_feedback(
        ARRAY['00000000-0000-4000-8000-000000104a00']::uuid[],
        v_hypothesis)) <> 0 THEN
    RAISE EXCEPTION '0044 feedback leaked to another tenant';
  END IF;

  -- A foreign tenant cannot write into tenant A.
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000104a00',
      '00000000-0000-4000-8000-000000104101',
      repeat('a', 64), 'T1059.002', 'windows_sysmon', 'Forged tenant write.',
      '{"sourceReliability":"B","informationCredibility":"2","confidence":"MODERATE"}'::jsonb,
      '{"query":"SELECT 1","mapping":[],"staticCheck":"PASS"}'::jsonb,
      repeat('d', 64));
    RAISE EXCEPTION '0044 accepted a write outside the caller tenant';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  -- Back to tenant A for the remaining negative and append-only checks.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000104a01', true);
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000104a00', true);

  -- A foreign report revision cannot be attached.
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000104a00',
      '00000000-0000-4000-8000-000000104102',
      repeat('b', 64), 'T1059.002', 'windows_sysmon', 'Foreign report.',
      '{"sourceReliability":"B","informationCredibility":"2","confidence":"MODERATE"}'::jsonb,
      '{"query":"SELECT 1","mapping":[],"staticCheck":"PASS"}'::jsonb,
      repeat('d', 64));
    RAISE EXCEPTION '0044 accepted a foreign report revision';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  -- Evidence must cite a revision of the hypothesis report and digest.
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_evidence(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000104a00',
      v_hypothesis,
      'Foreign revision quote.',
      '00000000-0000-4000-8000-000000104202',
      2,
      true);
    RAISE EXCEPTION '0044 accepted a foreign evidence revision';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  -- CHECK invariants: technique, quote length, accepted statement presence.
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000104a00',
      '00000000-0000-4000-8000-000000104101',
      repeat('a', 64), 'T123', 'windows_sysmon', 'Bad technique.',
      '{"sourceReliability":"B","informationCredibility":"2","confidence":"MODERATE"}'::jsonb,
      '{"query":"SELECT 1","mapping":[],"staticCheck":"PASS"}'::jsonb,
      repeat('e', 64));
    RAISE EXCEPTION '0044 accepted an invalid ATT&CK technique';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_evidence(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000104a00',
      v_hypothesis,
      repeat('x', 2001),
      '00000000-0000-4000-8000-000000104201',
      3,
      true);
    RAISE EXCEPTION '0044 accepted a quote longer than 2000 characters';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_feedback(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000104a00',
      v_hypothesis,
      'ACCEPT',
      'aviation',
      'T1059.001',
      NULL,
      '00000000-0000-4000-8000-000000104a01');
    RAISE EXCEPTION '0044 accepted ACCEPT without an accepted statement';
  EXCEPTION WHEN check_violation THEN
    NULL;
  END;

  -- The reviewer must be the authenticated caller.
  BEGIN
    PERFORM hunting.insert_hunt_hypothesis_feedback(
      gen_random_uuid(),
      '00000000-0000-4000-8000-000000104a00',
      v_hypothesis,
      'NOTE',
      'aviation',
      'T1059.001',
      NULL,
      '00000000-0000-4000-8000-000000104b01');
    RAISE EXCEPTION '0044 accepted a reviewer other than the caller';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;

  -- No direct mutation path exists for the runtime role.
  BEGIN
    UPDATE hunting.hunt_hypothesis_evidence SET verified = false;
    RAISE EXCEPTION '0044 allowed direct evidence UPDATE';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  BEGIN
    UPDATE hunting.hunt_hypotheses SET status = 'ACCEPTED';
    RAISE EXCEPTION '0044 allowed direct hypothesis UPDATE';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
  BEGIN
    DELETE FROM hunting.hunt_hypothesis_feedback;
    RAISE EXCEPTION '0044 allowed direct feedback DELETE';
  EXCEPTION WHEN insufficient_privilege THEN
    NULL;
  END;
END
$$;

ROLLBACK;

\echo 'ALL 0044 HUNT HYPOTHESIS CHECKS PASSED'
