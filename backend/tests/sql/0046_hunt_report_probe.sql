-- Non-vacuity probes for migration 0046 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0046_hunt_report_probe.sql
--
-- Fixtures: 0046_hunt_report_seed.sql (run as migrator first). Every check
-- raises, so a silent pass is impossible; the last line is the proof. All
-- writes run in one transaction that is rolled back.

\set ON_ERROR_STOP on

\echo '== 0046: columns, constraints and RLS policies =='

DO $$
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0046 probe must run as cyberjab_app, not %', current_user;
  END IF;
  IF (SELECT count(*) FROM information_schema.columns
      WHERE table_schema = 'products' AND table_name = 'products'
        AND column_name IN ('product_type', 'harness_run_id')) <> 2 THEN
    RAISE EXCEPTION '0046 product columns are missing';
  END IF;
  IF (SELECT is_nullable FROM information_schema.columns
      WHERE table_schema = 'products' AND table_name = 'products'
        AND column_name = 'hypothesis_id') <> 'YES' THEN
    RAISE EXCEPTION '0046 hypothesis_id is still NOT NULL';
  END IF;
  IF (SELECT column_default FROM information_schema.columns
      WHERE table_schema = 'products' AND table_name = 'products'
        AND column_name = 'product_type') NOT LIKE '%ANALYSIS_BRIEF%' THEN
    RAISE EXCEPTION '0046 product_type default is missing';
  END IF;
  IF (SELECT count(*) FROM pg_constraint
      WHERE conname IN ('ck_products_type_shape', 'ck_products_product_type',
                        'fk_products_harness_run')
        AND convalidated) <> 3 THEN
    RAISE EXCEPTION '0046 constraints are missing or not validated';
  END IF;
  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'products' AND tablename = 'products'
        AND policyname IN ('products_insert', 'products_update')
        AND coalesce(qual, '') || coalesce(with_check, '')
            LIKE '%HUNT_REPORT%'
        AND coalesce(qual, '') || coalesce(with_check, '')
            LIKE '%harness.authorized_run%') <> 2 THEN
    RAISE EXCEPTION '0046 product RLS policies do not enforce the HUNT_REPORT tie';
  END IF;
  IF has_table_privilege('cyberjab_app', 'harness.runs', 'SELECT') THEN
    RAISE EXCEPTION '0046 reopened a direct harness table grant';
  END IF;
END
$$;

BEGIN;

SELECT set_config('app.user_id', '00000000-0000-4000-8000-000000106a01', true);
SELECT set_config('app.customer_ids', '00000000-0000-4000-8000-000000106a00', true);

\echo '== 0046: HUNT_REPORT insert, revision pointer and invalids =='

DO $$
DECLARE
  v_product uuid := '00000000-0000-4000-8000-000000106801';
  v_revision uuid := '00000000-0000-4000-8000-000000106802';
  v_run_a uuid := '00000000-0000-4000-8000-000000106701';
  v_run_b uuid := '00000000-0000-4000-8000-000000106702';
BEGIN
  -- A run of tenant B is created under tenant B's scope.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000106b01', true);
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000106b00', true);
  PERFORM harness.create_run(
    v_run_b, '00000000-0000-4000-8000-000000106b00', 'ANALYST_QUESTION',
    jsonb_build_object('analystQuestionDigest', repeat('b', 64)),
    '00000000-0000-4000-8000-000000106b01', repeat('2', 64),
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":8}'::jsonb);

  -- Tenant A creates its own run and a HUNT_REPORT product row.
  PERFORM set_config('app.user_id', '00000000-0000-4000-8000-000000106a01', true);
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000106a00', true);
  PERFORM harness.create_run(
    v_run_a, '00000000-0000-4000-8000-000000106a00', 'ANALYST_QUESTION',
    jsonb_build_object('analystQuestionDigest', repeat('a', 64)),
    '00000000-0000-4000-8000-000000106a01', repeat('1', 64),
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":8}'::jsonb);

  INSERT INTO products.products (
    id, customer_id, hypothesis_id, product_type, harness_run_id,
    created_by, current_revision_id)
  VALUES (
    v_product, '00000000-0000-4000-8000-000000106a00', NULL, 'HUNT_REPORT',
    v_run_a, '00000000-0000-4000-8000-000000106a01', NULL);

  INSERT INTO products.product_revisions (
    id, product_id, customer_id, revision_no, title, body, source_refs,
    content_digest, created_by)
  VALUES (
    v_revision, v_product, '00000000-0000-4000-8000-000000106a00', 1,
    '0046 HUNT_REPORT draft', 'Synthetic draft body',
    '[{"artifactId":"00000000-0000-4000-8000-000000106901","digest":"1"}]'::jsonb,
    repeat('c', 64), '00000000-0000-4000-8000-000000106a01');

  UPDATE products.products
  SET current_revision_id = v_revision
  WHERE id = v_product;

  IF (SELECT product_type FROM products.products WHERE id = v_product)
     <> 'HUNT_REPORT' THEN
    RAISE EXCEPTION '0046 HUNT_REPORT row was not inserted';
  END IF;
  IF (SELECT current_revision_id FROM products.products WHERE id = v_product)
     <> v_revision THEN
    RAISE EXCEPTION '0046 products_update policy refused the revision pointer';
  END IF;

  -- An unknown product_type is refused by the CHECK.
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000106a00', NULL, 'BRIEF',
      v_run_a, '00000000-0000-4000-8000-000000106a01');
    RAISE EXCEPTION '0046 accepted an unknown product_type';
  EXCEPTION
    WHEN check_violation OR insufficient_privilege THEN NULL;
  END;

  -- HUNT_REPORT without a harness run is refused.
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000106a00', NULL,
      'HUNT_REPORT', NULL, '00000000-0000-4000-8000-000000106a01');
    RAISE EXCEPTION '0046 accepted HUNT_REPORT without a run';
  EXCEPTION
    WHEN check_violation OR insufficient_privilege THEN NULL;
  END;

  -- ANALYSIS_BRIEF cannot carry a harness run.
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000106a00', NULL,
      'ANALYSIS_BRIEF', v_run_a, '00000000-0000-4000-8000-000000106a01');
    RAISE EXCEPTION '0046 accepted ANALYSIS_BRIEF with a run';
  EXCEPTION
    WHEN check_violation OR insufficient_privilege THEN NULL;
  END;

  -- A HUNT_REPORT cannot reference the other tenant's run.
  BEGIN
    INSERT INTO products.products (
      id, customer_id, hypothesis_id, product_type, harness_run_id, created_by)
    VALUES (
      gen_random_uuid(), '00000000-0000-4000-8000-000000106a00', NULL,
      'HUNT_REPORT', v_run_b, '00000000-0000-4000-8000-000000106a01');
    RAISE EXCEPTION '0046 accepted a cross-tenant run reference';
  EXCEPTION
    WHEN insufficient_privilege OR foreign_key_violation THEN NULL;
  END;
END
$$;

ROLLBACK;

\echo 'ALL 0046 HUNT_REPORT CHECKS PASSED'
