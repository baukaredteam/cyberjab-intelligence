-- Non-vacuity probes for migration 0050 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0050_sync_probe.sql
--
-- Fixtures: 0050_sync_seed.sql (run as migrator first). Every check raises, so a
-- silent pass is impossible; all writes run in one transaction that is rolled
-- back. Proves: the global cache/cursor/ledger carry no tenant column, the
-- runtime is INSERT-only and reads through definer projections, RLS is enabled
-- and forced, the append-only trigger holds, and a forged tenant cannot fan out.

\set ON_ERROR_STOP on

\echo '== 0050: schema, RLS, grants, triggers, projections, surface =='

DO $$
DECLARE
  v_global text[] := ARRAY['sync_runs', 'sync_cursor', 'sync_credit_ledger'];
  v_tenant text[] := ARRAY['sync_client_fanouts'];
  v_all text[] := ARRAY[
    'sync_runs', 'sync_cursor', 'sync_credit_ledger', 'sync_client_fanouts'
  ];
  v_table text;
  v_projection text;
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0050 probe must run as cyberjab_app, not %', current_user;
  END IF;

  IF (SELECT count(*) FROM information_schema.tables
      WHERE table_schema = 'multiagent' AND table_name = ANY (v_all)) <> 4 THEN
    RAISE EXCEPTION '0050 sync tables are missing';
  END IF;

  IF (SELECT count(*) FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'multiagent' AND c.relname = ANY (v_all)
        AND c.relrowsecurity AND c.relforcerowsecurity) <> 4 THEN
    RAISE EXCEPTION '0050 RLS is not enabled and forced on all 4 tables';
  END IF;

  FOREACH v_table IN ARRAY v_all LOOP
    IF (SELECT count(*) FROM pg_policies
        WHERE schemaname = 'multiagent' AND tablename = v_table
          AND policyname = v_table || '_migrator' AND cmd = 'ALL'
          AND roles::text LIKE '%cyberjab_migrator%') <> 1 THEN
      RAISE EXCEPTION '0050 % migrator policy is missing', v_table;
    END IF;

    IF (SELECT count(*) FROM pg_policies
        WHERE schemaname = 'multiagent' AND tablename = v_table
          AND policyname = v_table || '_insert' AND cmd = 'INSERT'
          AND roles::text LIKE '%cyberjab_app%') <> 1 THEN
      RAISE EXCEPTION '0050 % insert policy is missing', v_table;
    END IF;

    IF (SELECT count(*) FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'multiagent' AND c.relname = v_table
          AND t.tgname = 'trg_multiagent_' || v_table || '_immutable'
          AND NOT t.tgisinternal AND t.tgenabled = 'O'
          AND pg_get_triggerdef(t.oid) LIKE '%BEFORE DELETE OR UPDATE%'
          AND pg_get_triggerdef(t.oid) LIKE '%app.forbid_mutation()%') <> 1 THEN
      RAISE EXCEPTION '0050 % append-only trigger is missing', v_table;
    END IF;

    IF NOT has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'INSERT')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'SELECT')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'UPDATE')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'DELETE')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'TRUNCATE')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'TRIGGER')
       OR has_table_privilege('cyberjab_app', 'multiagent.' || v_table, 'REFERENCES') THEN
      RAISE EXCEPTION '0050 grants diverge from the INSERT-only matrix on %', v_table;
    END IF;

    IF (SELECT count(*) FROM pg_class c,
           aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a
        WHERE c.oid = ('multiagent.' || v_table)::regclass AND a.grantee = 0) <> 0 THEN
      RAISE EXCEPTION '0050 left PUBLIC privileges on %', v_table;
    END IF;
  END LOOP;

  FOREACH v_table IN ARRAY v_global LOOP
    IF EXISTS (
      SELECT 1 FROM information_schema.columns
      WHERE table_schema = 'multiagent' AND table_name = v_table
        AND column_name = 'customer_id') THEN
      RAISE EXCEPTION '0050 global table % carries a customer_id', v_table;
    END IF;
  END LOOP;

  IF (SELECT count(*) FROM information_schema.columns
      WHERE table_schema = 'multiagent' AND table_name = ANY (v_all)
        AND column_name ~ '(provider|spend|api_key|secret|token|password|credential|embedding)') <> 0 THEN
    RAISE EXCEPTION '0050 sync tables carry a forbidden column';
  END IF;

  FOREACH v_projection IN ARRAY ARRAY[
    'multiagent.authorized_sync_runs()',
    'multiagent.authorized_sync_cursor()',
    'multiagent.authorized_sync_credit_ledger()',
    'multiagent.authorized_sync_client_fanouts(uuid[])'
  ] LOOP
    IF NOT has_function_privilege('cyberjab_app', v_projection, 'EXECUTE')
       OR EXISTS (
         SELECT 1 FROM pg_proc p
         WHERE p.oid = v_projection::regprocedure
           AND NOT (p.provolatile = 's' AND p.prosecdef
                    AND p.proconfig @> ARRAY['search_path=multiagent, pg_catalog'])
       )
       OR EXISTS (
         SELECT 1 FROM pg_proc p
         WHERE p.oid = v_projection::regprocedure
           AND EXISTS (
             SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
             WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')) THEN
      RAISE EXCEPTION '0050 definer projection % is missing or misconfigured', v_projection;
    END IF;
  END LOOP;

  IF pg_get_functiondef(
       'multiagent.authorized_sync_client_fanouts(uuid[])'::regprocedure)
     NOT LIKE '%current_customer_ids%' THEN
    RAISE EXCEPTION '0050 fanout projection does not intersect the server ids';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conname IN (
        'ck_multiagent_sync_runs_status', 'ck_multiagent_sync_cursor_digest',
        'ck_multiagent_sync_ledger_status', 'ck_multiagent_sync_fanouts_status',
        'ck_multiagent_sync_fanouts_reasons', 'ck_multiagent_sync_fanouts_score',
        'fk_multiagent_sync_ledger_run',
        'fk_multiagent_sync_fanouts_run', 'fk_multiagent_sync_fanouts_customer'
      ) AND convalidated) <> 9 THEN
    RAISE EXCEPTION '0050 CHECK / FK constraints are missing';
  END IF;
END
$$;

\echo '== 0050 read/write: runtime is INSERT-only, reads via definer =='

BEGIN;

SELECT set_config('app.customer_ids', '00000000-0000-4000-8000-000000150a00', true);

DO $$
DECLARE
  v_run uuid := '00000000-0000-4000-8000-000000150c01';
  v_ok boolean;
  v_n integer;
BEGIN
  INSERT INTO multiagent.sync_runs (
    id, started_at, cursor_before, cursor_after, threats_fetched,
    credits_spent, status, reason_code)
  VALUES (v_run, now(), 'sha256:' || repeat('0', 64), 'sha256:' || repeat('1', 64),
          3, 9, 'COMPLETED', 'ok');

  INSERT INTO multiagent.sync_cursor (external_id, payload_digest)
  VALUES ('TL-2027-1501', repeat('a', 64));

  INSERT INTO multiagent.sync_credit_ledger (
    sync_run_id, day_window, status, cost, spent, remaining, reason)
  VALUES (v_run, '2026-12-31', 'ALLOW', 3, 9, 441, 'allow:cost=3:2026-12-31');

  INSERT INTO multiagent.sync_client_fanouts (
    id, customer_id, sync_run_id, report_revision_id, inventory_revision_id,
    artifact_id, queue_ref, hypothesis_status, reason_codes, score)
  VALUES (
    '00000000-0000-4000-8000-000000150d01',
    '00000000-0000-4000-8000-000000150a00', v_run,
    '00000000-0000-4000-8000-000000150e01',
    '00000000-0000-4000-8000-000000150e02',
    '00000000-0000-4000-8000-000000150e03',
    'h1:00000000-0000-4000-8000-000000150a00:TL-2027-1501',
    'PASS', ARRAY[]::text[], 25);

  -- A forged tenant cannot be the target of a fan-out.
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.sync_client_fanouts (
      customer_id, sync_run_id, report_revision_id, inventory_revision_id,
      hypothesis_status, score)
    VALUES (
      '00000000-0000-4000-8000-000000150b00', v_run,
      '00000000-0000-4000-8000-000000150e11',
      '00000000-0000-4000-8000-000000150e12', 'PASS', 25);
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0050 accepted a cross-tenant fan-out INSERT';
  END IF;

  -- A fan-out that smuggles more than 32 reason codes is refused.
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.sync_client_fanouts (
      customer_id, sync_run_id, report_revision_id, inventory_revision_id,
      hypothesis_status, reason_codes, score)
    VALUES (
      '00000000-0000-4000-8000-000000150a00', v_run,
      '00000000-0000-4000-8000-000000150e21',
      '00000000-0000-4000-8000-000000150e22', 'FAIL',
      (SELECT array_agg('r' || g) FROM generate_series(1, 40) g), 0);
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0050 accepted more than 32 fan-out reason codes';
  END IF;

  -- An unknown stop status is refused.
  v_ok := false;
  BEGIN
    INSERT INTO multiagent.sync_runs (started_at, status, reason_code)
    VALUES (now(), 'DONE', 'ok');
  EXCEPTION WHEN check_violation THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0050 accepted an unknown sync-run status';
  END IF;

  -- UPDATE and DELETE are blocked by the append-only trigger.
  v_ok := false;
  BEGIN
    UPDATE multiagent.sync_runs SET status = 'FAILED' WHERE id = v_run;
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0050 let cyberjab_app UPDATE sync_runs';
  END IF;

  v_ok := false;
  BEGIN
    DELETE FROM multiagent.sync_cursor WHERE external_id = 'TL-2027-1501';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0050 let cyberjab_app DELETE sync_cursor';
  END IF;

  -- Direct SELECT is denied on every 0050 table (INSERT-only runtime).
  v_ok := false;
  BEGIN
    PERFORM count(*) FROM multiagent.sync_runs;
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0050 allowed a direct SELECT on sync_runs';
  END IF;

  v_ok := false;
  BEGIN
    PERFORM count(*) FROM multiagent.sync_client_fanouts;
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0050 allowed a direct SELECT on sync_client_fanouts';
  END IF;

  -- The definer projections expose exactly the caller's rows.
  SELECT count(*) INTO v_n FROM multiagent.authorized_sync_runs();
  IF v_n <> 1 THEN
    RAISE EXCEPTION '0050 authorized_sync_runs returned %, expected 1', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM multiagent.authorized_sync_cursor();
  IF v_n <> 1 THEN
    RAISE EXCEPTION '0050 authorized_sync_cursor returned %, expected 1', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM multiagent.authorized_sync_credit_ledger();
  IF v_n <> 1 THEN
    RAISE EXCEPTION '0050 authorized_sync_credit_ledger returned %, expected 1', v_n;
  END IF;

  SELECT count(*) INTO v_n FROM multiagent.authorized_sync_client_fanouts(
    ARRAY['00000000-0000-4000-8000-000000150a00']::uuid[]);
  IF v_n <> 1 THEN
    RAISE EXCEPTION '0050 own-tenant fanout projection returned %, expected 1', v_n;
  END IF;

  SELECT count(*) INTO v_n FROM multiagent.authorized_sync_client_fanouts(
    ARRAY['00000000-0000-4000-8000-000000150b00']::uuid[]);
  IF v_n <> 0 THEN
    RAISE EXCEPTION '0050 forged tenant-B fanout scope returned %, expected 0', v_n;
  END IF;

  IF (SELECT count(*) FROM information_schema.columns
      WHERE table_schema = 'multiagent' AND table_name = 'authorized_sync_runs') <> 0 THEN
    RAISE EXCEPTION '0050 authorized_sync_runs leaked a table';
  END IF;
END
$$;

\echo '== 0050 cursor: a reverted digest is re-insertable, latest seen_at wins =='

DO $$
DECLARE
  v_rows integer;
  v_digest varchar(64);
BEGIN
  -- Append-only: the same external_id may be re-inserted with a digest it had
  -- before (a feed flip), and the newest row by seen_at is the cursor.
  INSERT INTO multiagent.sync_cursor (external_id, payload_digest)
  VALUES ('TL-2027-1502', repeat('a', 64));
  INSERT INTO multiagent.sync_cursor (external_id, payload_digest)
  VALUES ('TL-2027-1502', repeat('b', 64));
  INSERT INTO multiagent.sync_cursor (external_id, payload_digest)
  VALUES ('TL-2027-1502', repeat('a', 64));

  SELECT count(*) INTO v_rows
  FROM multiagent.authorized_sync_cursor() c
  WHERE c.external_id = 'TL-2027-1502';
  IF v_rows <> 3 THEN
    RAISE EXCEPTION '0050 rejected a reverted cursor digest (% rows, expected 3)', v_rows;
  END IF;

  SELECT c.payload_digest INTO v_digest
  FROM multiagent.authorized_sync_cursor() c
  WHERE c.external_id = 'TL-2027-1502'
  ORDER BY c.seen_at DESC, c.id DESC
  LIMIT 1;
  IF v_digest <> repeat('a', 64) THEN
    RAISE EXCEPTION '0050 cursor kept a stale digest (%)', v_digest;
  END IF;
END
$$;

ROLLBACK;

\echo 'ALL 0050 SYNC CHECKS PASSED'
