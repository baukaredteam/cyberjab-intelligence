-- Non-vacuity probes for migration 0048 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0048_intel_notification_probe.sql
--
-- Fixtures: 0048_intel_notification_seed.sql (run as migrator first). Every check
-- raises, so a silent pass is impossible; the last line is the proof. All
-- writes run in one transaction that is rolled back.

\set ON_ERROR_STOP on

\echo '== 0048: schema, constraints, policies, grants and trigger =='

DO $$
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0048 probe must run as cyberjab_app, not %', current_user;
  END IF;

  IF (SELECT count(*) FROM information_schema.columns
      WHERE table_schema = 'products' AND table_name = 'products'
        AND column_name = 'match_revision_id'
        AND data_type = 'uuid' AND is_nullable = 'YES') <> 1 THEN
    RAISE EXCEPTION '0048 products.match_revision_id is missing or not nullable uuid';
  END IF;

  IF (SELECT count(*) FROM information_schema.columns
      WHERE table_schema = 'products' AND table_name = 'feedback_triage') <> 7 THEN
    RAISE EXCEPTION '0048 products.feedback_triage columns are missing';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conname IN ('uq_match_revisions_customer_id_id',
                        'fk_products_match_revision', 'uq_products_match_revision',
                        'ck_products_product_type', 'ck_products_type_shape',
                        'pk_feedback_triage', 'fk_feedback_triage_customer',
                        'fk_feedback_triage_feedback', 'fk_feedback_triage_actor',
                        'uq_feedback_triage_feedback', 'ck_feedback_triage_verdict',
                        'ck_feedback_triage_note_length')
        AND convalidated) <> 12 THEN
    RAISE EXCEPTION '0048 constraints are missing or not validated';
  END IF;

  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_type_hunt') THEN
    RAISE EXCEPTION '0048 left the old ck_products_type_hunt constraint in place';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conrelid = 'relevance.match_revisions'::regclass
        AND conname = 'uq_match_revisions_customer_id_id'
        AND pg_get_constraintdef(oid) LIKE '%UNIQUE (customer_id, id)%') <> 1 THEN
    RAISE EXCEPTION '0048 parent UNIQUE(customer_id, id) is missing';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conrelid = 'products.products'::regclass
        AND conname = 'fk_products_match_revision'
        AND pg_get_constraintdef(oid) LIKE
            '%FOREIGN KEY (customer_id, match_revision_id) REFERENCES relevance.match_revisions(customer_id, id)%') <> 1 THEN
    RAISE EXCEPTION '0048 composite product FK is missing or wrong';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conrelid = 'products.products'::regclass
        AND conname = 'uq_products_match_revision'
        AND pg_get_constraintdef(oid) LIKE '%UNIQUE (match_revision_id)%') <> 1 THEN
    RAISE EXCEPTION '0048 UNIQUE(match_revision_id) is missing';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conrelid = 'products.products'::regclass
        AND conname = 'ck_products_product_type'
        AND pg_get_constraintdef(oid) LIKE '%INTEL_NOTIFICATION%'
        AND pg_get_constraintdef(oid) LIKE '%ANALYSIS_BRIEF%'
        AND pg_get_constraintdef(oid) LIKE '%HUNT_REPORT%') <> 1 THEN
    RAISE EXCEPTION '0048 ck_products_product_type does not allow the three types';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conrelid = 'products.products'::regclass
        AND conname = 'ck_products_type_shape'
        AND pg_get_constraintdef(oid) LIKE '%INTEL_NOTIFICATION%'
        AND pg_get_constraintdef(oid) LIKE '%match_revision_id IS NOT NULL%'
        AND pg_get_constraintdef(oid) LIKE '%match_revision_id IS NULL%'
        AND pg_get_constraintdef(oid) LIKE '%hypothesis_id IS NULL%'
        AND pg_get_constraintdef(oid) LIKE '%harness_run_id IS NULL%') <> 1 THEN
    RAISE EXCEPTION '0048 ck_products_type_shape is missing or wrong';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conrelid = 'products.feedback_triage'::regclass
        AND conname = 'ck_feedback_triage_verdict'
        AND pg_get_constraintdef(oid) LIKE '%USEFUL%'
        AND pg_get_constraintdef(oid) LIKE '%NOT_USEFUL%'
        AND pg_get_constraintdef(oid) LIKE '%NEEDS_FOLLOWUP%') <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage verdict CHECK is missing';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conrelid = 'products.feedback_triage'::regclass
        AND pg_get_constraintdef(oid) LIKE '%char_length(note) <= 2000%') <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage note length CHECK is missing';
  END IF;

  IF (SELECT count(*) FROM pg_trigger t
      JOIN pg_class c ON c.oid = t.tgrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'products' AND c.relname = 'feedback_triage'
        AND t.tgname = 'trg_products_feedback_triage_immutable'
        AND NOT t.tgisinternal AND t.tgenabled = 'O'
        AND pg_get_triggerdef(t.oid) LIKE '%BEFORE DELETE OR UPDATE ON products.feedback_triage%'
        AND pg_get_triggerdef(t.oid) LIKE '%EXECUTE FUNCTION app.forbid_mutation()%') <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage immutable trigger is missing';
  END IF;

  IF (SELECT count(*) FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'products' AND c.relname = 'feedback_triage'
        AND c.relrowsecurity AND c.relforcerowsecurity) <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage RLS is not enabled and forced';
  END IF;

  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'products' AND tablename = 'feedback_triage'
        AND policyname IN ('feedback_triage_scope', 'feedback_triage_migrator',
                           'feedback_triage_insert')) <> 3 THEN
    RAISE EXCEPTION '0048 feedback_triage policies are missing';
  END IF;

  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'products' AND tablename = 'feedback_triage'
        AND policyname = 'feedback_triage_scope' AND cmd = 'SELECT'
        AND coalesce(qual, '') LIKE '%current_customer_ids%') <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage_scope policy is wrong';
  END IF;

  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'products' AND tablename = 'feedback_triage'
        AND policyname = 'feedback_triage_migrator' AND cmd = 'ALL'
        AND roles::text LIKE '%cyberjab_migrator%') <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage_migrator policy is wrong';
  END IF;

  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'products' AND tablename = 'feedback_triage'
        AND policyname = 'feedback_triage_insert' AND cmd = 'INSERT'
        AND coalesce(with_check, '') LIKE '%feedback_tasks%'
        AND coalesce(with_check, '') LIKE '%deliveries%'
        AND coalesce(with_check, '') LIKE '%products%'
        AND coalesce(with_check, '') LIKE '%current_customer_ids%') <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage_insert policy is wrong';
  END IF;

  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'products' AND tablename = 'products'
        AND policyname IN ('products_insert', 'products_update')
        AND coalesce(qual, '') || coalesce(with_check, '') LIKE '%INTEL_NOTIFICATION%'
        AND coalesce(qual, '') || coalesce(with_check, '') LIKE '%relevance.match_revisions%'
        AND coalesce(qual, '') || coalesce(with_check, '') LIKE '%analysis.hypotheses%'
        AND coalesce(qual, '') || coalesce(with_check, '') LIKE '%harness.authorized_run%') <> 2 THEN
    RAISE EXCEPTION '0048 product RLS policies lost a branch or the INTEL tie';
  END IF;

  IF has_table_privilege('cyberjab_app', 'products.feedback_triage', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'products.feedback_triage', 'DELETE')
     OR has_table_privilege('cyberjab_app', 'products.feedback_triage', 'TRUNCATE')
     OR has_table_privilege('cyberjab_app', 'products.feedback_triage', 'REFERENCES')
     OR has_table_privilege('cyberjab_app', 'products.feedback_triage', 'TRIGGER') THEN
    RAISE EXCEPTION '0048 granted a forbidden feedback_triage privilege to cyberjab_app';
  END IF;

  IF NOT has_table_privilege('cyberjab_app', 'products.feedback_triage', 'SELECT')
     OR NOT has_table_privilege('cyberjab_app', 'products.feedback_triage', 'INSERT') THEN
    RAISE EXCEPTION '0048 feedback_triage SELECT/INSERT grants are missing';
  END IF;

  IF (SELECT count(*) FROM pg_class c,
         aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a
      WHERE c.oid = 'products.feedback_triage'::regclass AND a.grantee = 0) <> 0 THEN
    RAISE EXCEPTION '0048 left PUBLIC privileges on feedback_triage';
  END IF;
END
$$;

BEGIN;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000108a01', true);
SELECT set_config('app.customer_ids', '00000000-0000-4000-8000-000000108a00', true);

\echo '== 0048: INTEL_NOTIFICATION chain, shape, uniqueness and RLS =='

DO $$
DECLARE
  v_product uuid := '00000000-0000-4000-8000-000000108801';
  v_revision uuid := '00000000-0000-4000-8000-000000108802';
  v_revision2 uuid := '00000000-0000-4000-8000-000000108807';
  v_export uuid := '00000000-0000-4000-8000-000000108803';
  v_delivery uuid := '00000000-0000-4000-8000-000000108804';
  v_feedback uuid := '00000000-0000-4000-8000-000000108805';
  v_triage uuid := '00000000-0000-4000-8000-000000108806';
  v_other_triage uuid := '00000000-0000-4000-8000-000000108808';
  v_run uuid := '00000000-0000-4000-8000-000000108701';
  v_hunt_product uuid := '00000000-0000-4000-8000-000000108811';
  v_hunt_revision uuid := '00000000-0000-4000-8000-000000108812';
  v_b_product uuid := '00000000-0000-4000-8000-000000108821';
  v_b_revision uuid := '00000000-0000-4000-8000-000000108822';
  v_b_export uuid := '00000000-0000-4000-8000-000000108823';
  v_b_delivery uuid := '00000000-0000-4000-8000-000000108824';
  v_b_feedback uuid := '00000000-0000-4000-8000-000000108825';
  v_b_triage uuid := '00000000-0000-4000-8000-000000108826';
  v_ok boolean;
  v_seen uuid[];
BEGIN
  INSERT INTO products.products (
    id, customer_id, hypothesis_id, product_type, harness_run_id,
    match_revision_id, created_by, current_revision_id)
  VALUES (
    v_product, '00000000-0000-4000-8000-000000108a00', NULL,
    'INTEL_NOTIFICATION', NULL, '00000000-0000-4000-8000-000000108401',
    '00000000-0000-4000-8000-000000108a01', NULL);

  INSERT INTO products.product_revisions (
    id, product_id, customer_id, revision_no, title, body, source_refs,
    content_digest, created_by)
  VALUES (
    v_revision, v_product, '00000000-0000-4000-8000-000000108a00', 1,
    '0048 intel notification', 'Synthetic notification body',
    ('[{"entity":"report","revision_id":"00000000-0000-4000-8000-000000108201","digest":"' || repeat('a', 64) || '"},{"entity":"match","revision_id":"00000000-0000-4000-8000-000000108401","digest":"' || repeat('c', 64) || '"}]')::jsonb,
    repeat('f', 64), '00000000-0000-4000-8000-000000108a01');

  UPDATE products.products SET current_revision_id = v_revision WHERE id = v_product;

  IF (SELECT product_type FROM products.products WHERE id = v_product)
     <> 'INTEL_NOTIFICATION' THEN
    RAISE EXCEPTION '0048 INTEL_NOTIFICATION product was not inserted';
  END IF;
  IF (SELECT current_revision_id FROM products.products WHERE id = v_product)
     <> v_revision THEN
    RAISE EXCEPTION '0048 products_update refused the INTEL revision pointer';
  END IF;

  INSERT INTO products.product_revisions (
    id, product_id, customer_id, revision_no, title, body, source_refs,
    content_digest, created_by)
  VALUES (
    v_revision2, v_product, '00000000-0000-4000-8000-000000108a00', 2,
    '0048 intel notification v2', 'Synthetic notification body v2', '[]'::jsonb,
    repeat('9', 64), '00000000-0000-4000-8000-000000108a01');

  UPDATE products.products SET current_revision_id = v_revision2 WHERE id = v_product;

  IF (SELECT current_revision_id FROM products.products WHERE id = v_product)
     <> v_revision2 THEN
    RAISE EXCEPTION '0048 products_update refused the second INTEL revision pointer';
  END IF;

  UPDATE products.products SET current_revision_id = v_revision WHERE id = v_product;

  -- One product per match revision.
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', NULL,
      'INTEL_NOTIFICATION', NULL, '00000000-0000-4000-8000-000000108401',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN unique_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted a second product for the same match revision';
  END IF;

  -- An INTEL_NOTIFICATION without a match revision is refused.
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', NULL,
      'INTEL_NOTIFICATION', NULL, NULL, '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation OR insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted INTEL_NOTIFICATION without a match revision';
  END IF;

  -- An INTEL_NOTIFICATION cannot carry a hypothesis reference.
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00',
      gen_random_uuid(), 'INTEL_NOTIFICATION', NULL,
      '00000000-0000-4000-8000-000000108403',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation OR foreign_key_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted INTEL_NOTIFICATION with a hypothesis';
  END IF;

  -- An unknown product type is refused.
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', NULL,
      'BRIEF', NULL, '00000000-0000-4000-8000-000000108403',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation OR insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted an unknown product type';
  END IF;

  PERFORM harness.create_run(
    v_run, '00000000-0000-4000-8000-000000108a00', 'ANALYST_QUESTION',
    jsonb_build_object('analystQuestionDigest', repeat('a', 64)),
    '00000000-0000-4000-8000-000000108a01', repeat('1', 64),
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":8}'::jsonb);

  -- INTEL_NOTIFICATION cannot carry a harness run.
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', NULL,
      'INTEL_NOTIFICATION', v_run, '00000000-0000-4000-8000-000000108403',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted INTEL_NOTIFICATION with a harness run';
  END IF;

  -- HUNT_REPORT cannot carry a match revision.
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', NULL,
      'HUNT_REPORT', v_run, '00000000-0000-4000-8000-000000108403',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted HUNT_REPORT with a match revision';
  END IF;

  -- ANALYSIS_BRIEF cannot carry a match revision.
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', NULL,
      'ANALYSIS_BRIEF', NULL, '00000000-0000-4000-8000-000000108403',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation OR insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted ANALYSIS_BRIEF with a match revision';
  END IF;

  -- The existing HUNT_REPORT branch of the product policies still works.
  INSERT INTO products.products (
    id, customer_id, hypothesis_id, product_type, harness_run_id,
    match_revision_id, created_by, current_revision_id)
  VALUES (
    v_hunt_product, '00000000-0000-4000-8000-000000108a00', NULL,
    'HUNT_REPORT', v_run, NULL, '00000000-0000-4000-8000-000000108a01', NULL);
  INSERT INTO products.product_revisions (
    id, product_id, customer_id, revision_no, title, body, source_refs,
    content_digest, created_by)
  VALUES (
    v_hunt_revision, v_hunt_product, '00000000-0000-4000-8000-000000108a00', 1,
    '0048 hunt report', 'Synthetic hunt report body', '[]'::jsonb,
    repeat('8', 64), '00000000-0000-4000-8000-000000108a01');
  UPDATE products.products SET current_revision_id = v_hunt_revision
  WHERE id = v_hunt_product;
  IF (SELECT current_revision_id FROM products.products WHERE id = v_hunt_product)
     <> v_hunt_revision THEN
    RAISE EXCEPTION '0048 products_update refused the existing HUNT_REPORT branch';
  END IF;

  -- Cross-tenant match revision: RLS and the composite FK refuse it.
  PERFORM set_config('app.customer_ids',
    '00000000-0000-4000-8000-000000108a00,00000000-0000-4000-8000-000000108b00', true);
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', NULL,
      'INTEL_NOTIFICATION', NULL, '00000000-0000-4000-8000-000000108402',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted another tenant match revision';
  END IF;

  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000108a00', true);
  v_ok := false;
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id,
      match_revision_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108b00', NULL,
      'INTEL_NOTIFICATION', NULL, '00000000-0000-4000-8000-000000108402',
      '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 filed an INTEL product under another tenant';
  END IF;

  -- Export, delivery and feedback task of the INTEL chain, then the triage row.
  INSERT INTO products.export_artifacts (
    id, customer_id, product_id, revision_id, content_digest, format, actor_id, payload)
  VALUES (
    v_export, '00000000-0000-4000-8000-000000108a00', v_product, v_revision,
    repeat('7', 64), 'md', '00000000-0000-4000-8000-000000108a01', '{}'::jsonb);
  INSERT INTO products.deliveries (
    id, customer_id, product_id, revision_id, export_id, actor_id)
  VALUES (
    v_delivery, '00000000-0000-4000-8000-000000108a00', v_product, v_revision,
    v_export, '00000000-0000-4000-8000-000000108a01');
  INSERT INTO products.feedback_tasks (
    id, customer_id, delivery_id, due_at, created_by)
  VALUES (
    v_feedback, '00000000-0000-4000-8000-000000108a00', v_delivery,
    now() + interval '2 hours', '00000000-0000-4000-8000-000000108a01');
  INSERT INTO products.feedback_triage (
    id, customer_id, feedback_id, verdict, note, actor_id)
  VALUES (
    v_triage, '00000000-0000-4000-8000-000000108a00', v_feedback,
    'USEFUL', NULL, '00000000-0000-4000-8000-000000108a01');

  IF (SELECT status FROM products.feedback_tasks WHERE id = v_feedback) <> 'DRAFT' THEN
    RAISE EXCEPTION '0048 changed feedback_tasks.status away from DRAFT';
  END IF;
  IF (SELECT count(*) FROM products.feedback_triage WHERE id = v_triage) <> 1 THEN
    RAISE EXCEPTION '0048 feedback_triage row was not inserted';
  END IF;

  -- One triage row per feedback task.
  v_ok := false;
  BEGIN
    INSERT INTO products.feedback_triage (
      id, customer_id, feedback_id, verdict, actor_id)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', v_feedback,
      'USEFUL', '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN unique_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted a second triage row for one feedback task';
  END IF;

  -- Verdict and note CHECK constraints.
  v_ok := false;
  BEGIN
    INSERT INTO products.feedback_triage (
      id, customer_id, feedback_id, verdict, actor_id)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', v_feedback,
      'MAYBE', '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted an invalid triage verdict';
  END IF;

  v_ok := false;
  BEGIN
    INSERT INTO products.feedback_triage (
      id, customer_id, feedback_id, verdict, note, actor_id)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000108a00', v_feedback,
      'USEFUL', repeat('x', 2001), '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 accepted an overlong triage note';
  END IF;

  -- cyberjab_app cannot UPDATE or DELETE triage rows.
  v_ok := false;
  BEGIN
    UPDATE products.feedback_triage SET verdict = 'NOT_USEFUL' WHERE id = v_triage;
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 let cyberjab_app update feedback_triage';
  END IF;

  v_ok := false;
  BEGIN
    DELETE FROM products.feedback_triage WHERE id = v_triage;
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 let cyberjab_app delete feedback_triage';
  END IF;

  -- Tenant B chain, then a triage row written under B.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000108b01', true);
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000108b00', true);

  INSERT INTO products.products (
    id, customer_id, hypothesis_id, product_type, harness_run_id,
    match_revision_id, created_by, current_revision_id)
  VALUES (
    v_b_product, '00000000-0000-4000-8000-000000108b00', NULL,
    'INTEL_NOTIFICATION', NULL, '00000000-0000-4000-8000-000000108402',
    '00000000-0000-4000-8000-000000108b01', NULL);
  INSERT INTO products.product_revisions (
    id, product_id, customer_id, revision_no, title, body, source_refs,
    content_digest, created_by)
  VALUES (
    v_b_revision, v_b_product, '00000000-0000-4000-8000-000000108b00', 1,
    '0048 intel notification B', 'Synthetic notification body B', '[]'::jsonb,
    repeat('6', 64), '00000000-0000-4000-8000-000000108b01');
  UPDATE products.products SET current_revision_id = v_b_revision WHERE id = v_b_product;
  INSERT INTO products.export_artifacts (
    id, customer_id, product_id, revision_id, content_digest, format, actor_id, payload)
  VALUES (
    v_b_export, '00000000-0000-4000-8000-000000108b00', v_b_product, v_b_revision,
    repeat('5', 64), 'md', '00000000-0000-4000-8000-000000108b01', '{}'::jsonb);
  INSERT INTO products.deliveries (
    id, customer_id, product_id, revision_id, export_id, actor_id)
  VALUES (
    v_b_delivery, '00000000-0000-4000-8000-000000108b00', v_b_product, v_b_revision,
    v_b_export, '00000000-0000-4000-8000-000000108b01');
  INSERT INTO products.feedback_tasks (
    id, customer_id, delivery_id, due_at, created_by)
  VALUES (
    v_b_feedback, '00000000-0000-4000-8000-000000108b00', v_b_delivery,
    now() + interval '2 hours', '00000000-0000-4000-8000-000000108b01');
  INSERT INTO products.feedback_triage (
    id, customer_id, feedback_id, verdict, note, actor_id)
  VALUES (
    v_b_triage, '00000000-0000-4000-8000-000000108b00', v_b_feedback,
    'NEEDS_FOLLOWUP', 'needs a follow-up', '00000000-0000-4000-8000-000000108b01');

  -- A caller with both tenants still cannot attach triage to the other tenant's task.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000108a01', true);
  PERFORM set_config('app.customer_ids',
    '00000000-0000-4000-8000-000000108a00,00000000-0000-4000-8000-000000108b00', true);
  v_ok := false;
  BEGIN
    INSERT INTO products.feedback_triage (
      id, customer_id, feedback_id, verdict, actor_id)
    VALUES (
      v_other_triage, '00000000-0000-4000-8000-000000108a00', v_b_feedback,
      'USEFUL', '00000000-0000-4000-8000-000000108a01');
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0048 attached triage to another tenant feedback task';
  END IF;

  -- Tenant-scoped SELECT sees only its own triage row.
  SELECT array_agg(id ORDER BY id) INTO v_seen FROM products.feedback_triage;
  IF v_seen <> ARRAY[v_triage, v_b_triage] THEN
    RAISE EXCEPTION '0048 feedback_triage SELECT leaked across tenants: %', v_seen;
  END IF;
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000108a00', true);
  SELECT array_agg(id ORDER BY id) INTO v_seen FROM products.feedback_triage;
  IF v_seen <> ARRAY[v_triage] THEN
    RAISE EXCEPTION '0048 tenant A saw foreign triage rows: %', v_seen;
  END IF;
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000108b00', true);
  SELECT array_agg(id ORDER BY id) INTO v_seen FROM products.feedback_triage;
  IF v_seen <> ARRAY[v_b_triage] THEN
    RAISE EXCEPTION '0048 tenant B saw foreign triage rows: %', v_seen;
  END IF;
END
$$;

ROLLBACK;

\echo 'ALL 0048 INTEL NOTIFICATION CHECKS PASSED'
