-- Non-vacuity probes for migration 0051 (run as cyberjab_app, never migrator).
--
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0051_retention_probe.sql
--
-- Fixtures: 0051_retention_seed.sql (run as migrator first). Every check raises,
-- so a silent pass is impossible; all writes run in one transaction that is
-- rolled back. Proves: the retention columns/constraints, the append-only
-- redaction-only guard, the owner-only cleanup, the tenant-scoped cleanup audit,
-- ENABLE+FORCE RLS on the new table, and the tenant-scoped shared-memory read.

\set ON_ERROR_STOP on

\echo '== 0051: schema, RLS, grants, triggers, definer projections =='

DO $$
DECLARE
  v_ok boolean;
BEGIN
  IF current_user <> 'cyberjab_app' THEN
    RAISE EXCEPTION '0051 probe must run as cyberjab_app, not %', current_user;
  END IF;

  IF (SELECT count(*) FROM information_schema.tables
      WHERE table_schema = 'onboarding'
        AND table_name = 'payload_cleanup_events') <> 1 THEN
    RAISE EXCEPTION '0051 payload_cleanup_events table is missing';
  END IF;

  IF (SELECT count(*) FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'onboarding' AND c.relname = 'payload_cleanup_events'
        AND c.relrowsecurity AND c.relforcerowsecurity) <> 1 THEN
    RAISE EXCEPTION '0051 RLS is not enabled and forced on payload_cleanup_events';
  END IF;

  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'onboarding' AND tablename = 'payload_cleanup_events'
        AND policyname = 'payload_cleanup_events_migrator' AND cmd = 'ALL'
        AND roles::text LIKE '%cyberjab_migrator%') <> 1 THEN
    RAISE EXCEPTION '0051 payload_cleanup_events migrator policy is missing';
  END IF;

  IF (SELECT count(*) FROM pg_policies
      WHERE schemaname = 'onboarding' AND tablename = 'payload_cleanup_events'
        AND policyname = 'payload_cleanup_events_scope' AND cmd = 'SELECT'
        AND roles::text LIKE '%cyberjab_app%') <> 1 THEN
    RAISE EXCEPTION '0051 payload_cleanup_events scope policy is missing';
  END IF;

  IF NOT has_table_privilege('cyberjab_app', 'onboarding.payload_cleanup_events', 'SELECT')
     OR has_table_privilege('cyberjab_app', 'onboarding.payload_cleanup_events', 'INSERT')
     OR has_table_privilege('cyberjab_app', 'onboarding.payload_cleanup_events', 'UPDATE')
     OR has_table_privilege('cyberjab_app', 'onboarding.payload_cleanup_events', 'DELETE') THEN
    RAISE EXCEPTION '0051 payload_cleanup_events grants are not SELECT-only';
  END IF;

  IF (SELECT count(*) FROM pg_class c,
         aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a
      WHERE c.oid = 'onboarding.payload_cleanup_events'::regclass
        AND a.grantee = 0) <> 0 THEN
    RAISE EXCEPTION '0051 left PUBLIC privileges on payload_cleanup_events';
  END IF;

  IF (SELECT count(*) FROM pg_trigger t
      JOIN pg_class c ON c.oid = t.tgrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'onboarding' AND c.relname = 'payload_cleanup_events'
        AND t.tgname = 'trg_onboarding_payload_cleanup_events_immutable'
        AND NOT t.tgisinternal AND t.tgenabled = 'O'
        AND pg_get_triggerdef(t.oid) LIKE '%app.forbid_mutation()%') <> 1 THEN
    RAISE EXCEPTION '0051 payload_cleanup_events append-only trigger is missing';
  END IF;

  IF (SELECT count(*) FROM information_schema.columns
      WHERE table_schema = 'onboarding' AND table_name = 'uploaded_files'
        AND column_name = 'retention_until' AND is_nullable = 'NO') <> 1 THEN
    RAISE EXCEPTION '0051 uploaded_files.retention_until is missing or nullable';
  END IF;

  IF (SELECT count(*) FROM information_schema.columns
      WHERE table_schema = 'onboarding' AND table_name = 'uploaded_files'
        AND column_name IN ('payload', 'payload_cleared_at')
        AND is_nullable = 'YES') <> 2 THEN
    RAISE EXCEPTION '0051 uploaded_files payload columns are not nullable';
  END IF;

  IF (SELECT count(*) FROM pg_constraint
      WHERE conname IN ('ck_onboarding_uploads_payload',
                        'ck_onboarding_uploads_cleared')
        AND convalidated) <> 2 THEN
    RAISE EXCEPTION '0051 uploaded_files payload CHECK constraints are missing';
  END IF;

  IF pg_get_constraintdef(
       (SELECT oid FROM pg_constraint WHERE conname = 'ck_onboarding_uploads_cleared'))
     NOT LIKE '%payload_cleared_at%' THEN
    RAISE EXCEPTION '0051 cleared-payload CHECK does not tie payload to the marker';
  END IF;

  IF (SELECT count(*) FROM pg_trigger t
      JOIN pg_class c ON c.oid = t.tgrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'onboarding' AND c.relname = 'uploaded_files'
        AND t.tgname = 'trg_onboarding_uploaded_files_mutation'
        AND NOT t.tgisinternal AND t.tgenabled = 'O'
        AND pg_get_triggerdef(t.oid) LIKE '%BEFORE DELETE OR UPDATE%'
        AND pg_get_triggerdef(t.oid) LIKE '%onboarding.guard_upload_mutation()%') <> 1 THEN
    RAISE EXCEPTION '0051 redaction guard trigger is missing';
  END IF;

  IF (SELECT count(*) FROM pg_trigger t
      JOIN pg_class c ON c.oid = t.tgrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'onboarding' AND c.relname = 'uploaded_files'
        AND t.tgname = 'trg_onboarding_uploaded_files_immutable') <> 0 THEN
    RAISE EXCEPTION '0051 left the plain append-only trigger in place';
  END IF;

  IF NOT has_function_privilege(
       'cyberjab_app', 'onboarding.authorized_upload_cleanups(uuid[])', 'EXECUTE')
     OR EXISTS (
       SELECT 1 FROM pg_proc p
       WHERE p.oid = 'onboarding.authorized_upload_cleanups(uuid[])'::regprocedure
         AND NOT (p.provolatile = 's' AND p.prosecdef
                  AND p.proconfig @> ARRAY['search_path=onboarding, pg_catalog']))
     OR EXISTS (
       SELECT 1 FROM pg_proc p
       WHERE p.oid = 'onboarding.authorized_upload_cleanups(uuid[])'::regprocedure
         AND EXISTS (
           SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
           WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')) THEN
    RAISE EXCEPTION '0051 cleanup audit projection is missing or misconfigured';
  END IF;

  IF has_function_privilege(
       'cyberjab_app',
       'onboarding.cleanup_expired_payloads(timestamptz, integer)', 'EXECUTE') THEN
    RAISE EXCEPTION '0051 let cyberjab_app run the owner-only payload cleanup';
  END IF;

  IF pg_get_functiondef(
       'onboarding.cleanup_expired_payloads(timestamptz, integer)'::regprocedure)
     NOT LIKE '%app.onboarding_payload_cleanup%' THEN
    RAISE EXCEPTION '0051 cleanup does not set the redaction waiver';
  END IF;

  IF NOT has_function_privilege(
       'cyberjab_app', 'memory.authorized_history(text, uuid[])', 'EXECUTE') THEN
    RAISE EXCEPTION '0051 revoked the runtime memory read';
  END IF;

  IF pg_get_functiondef('memory.authorized_history(text, uuid[])'::regprocedure)
     NOT LIKE '%current_customer_ids%'
     OR pg_get_functiondef('memory.authorized_history(text, uuid[])'::regprocedure)
        NOT LIKE '%retention_until > now()%' THEN
    RAISE EXCEPTION '0051 memory read lacks the session scope or retention filter';
  END IF;
END
$$;

\echo '== 0051 read/write: RLS scope, redaction-only guard, shared-memory scope =='

BEGIN;

SELECT set_config('app.customer_ids', '00000000-0000-4000-8000-000000160a00', true);

DO $$
DECLARE
  v_n integer;
  v_ok boolean;
BEGIN
  -- Direct reads are tenant-scoped: only tenant A's two uploads are visible.
  SELECT count(*) INTO v_n FROM onboarding.uploaded_files;
  IF v_n <> 2 THEN
    RAISE EXCEPTION '0051 RLS returned % upload rows, expected 2', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM onboarding.uploaded_files
  WHERE customer_id = '00000000-0000-4000-8000-000000160b00';
  IF v_n <> 0 THEN
    RAISE EXCEPTION '0051 exposed % tenant-B upload rows', v_n;
  END IF;

  -- The runtime role cannot redact or delete an upload.
  v_ok := false;
  BEGIN
    UPDATE onboarding.uploaded_files
    SET payload = NULL, payload_cleared_at = now()
    WHERE id = '00000000-0000-4000-8000-000000160a31';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0051 let cyberjab_app redact an upload payload';
  END IF;

  v_ok := false;
  BEGIN
    DELETE FROM onboarding.uploaded_files
    WHERE id = '00000000-0000-4000-8000-000000160a31';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0051 let cyberjab_app delete an upload';
  END IF;

  -- The cleanup audit is empty and stays tenant-scoped.
  SELECT count(*) INTO v_n FROM onboarding.authorized_upload_cleanups(
    ARRAY['00000000-0000-4000-8000-000000160a00']::uuid[]);
  IF v_n <> 0 THEN
    RAISE EXCEPTION '0051 cleanup audit returned % rows, expected 0', v_n;
  END IF;
  SELECT count(*) INTO v_n FROM onboarding.authorized_upload_cleanups(
    ARRAY['00000000-0000-4000-8000-000000160b00']::uuid[]);
  IF v_n <> 0 THEN
    RAISE EXCEPTION '0051 forged tenant-B cleanup scope returned % rows', v_n;
  END IF;

  -- Shared memory is readable, the caller's private record too, the expired one
  -- and the other tenant are not.
  SELECT count(*) INTO v_n FROM memory.authorized_history(
    'm15-05b-scope', ARRAY['00000000-0000-4000-8000-000000160a00']::uuid[]);
  IF v_n <> 2 THEN
    RAISE EXCEPTION '0051 own-tenant memory read returned %, expected 2', v_n;
  END IF;

  -- A forged tenant list cannot widen the read past the session scope.
  SELECT count(*) INTO v_n FROM memory.authorized_history(
    'm15-05b-scope',
    ARRAY['00000000-0000-4000-8000-000000160a00',
          '00000000-0000-4000-8000-000000160b00']::uuid[]);
  IF v_n <> 2 THEN
    RAISE EXCEPTION '0051 forged memory scope returned %, expected 2', v_n;
  END IF;

  -- Only the shared record survives a request for the other tenant alone.
  SELECT count(*) INTO v_n FROM memory.authorized_history(
    'm15-05b-scope', ARRAY['00000000-0000-4000-8000-000000160b00']::uuid[]);
  IF v_n <> 1 THEN
    RAISE EXCEPTION '0051 cross-tenant memory read returned %, expected 1', v_n;
  END IF;

  IF (SELECT count(*) FROM memory.authorized_history(
        'm15-05b-scope',
        ARRAY['00000000-0000-4000-8000-000000160a00']::uuid[])
      WHERE customer_id = '00000000-0000-4000-8000-000000160b00') <> 0 THEN
    RAISE EXCEPTION '0051 memory read leaked a private row of another tenant';
  END IF;
END
$$;

ROLLBACK;

\echo 'ALL 0051 RETENTION CHECKS PASSED'
