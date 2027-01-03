-- Exercise the 0051 retention purge, then remove the synthetic fixtures
-- (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0051_retention_cleanup.sql
--
-- The seed leaves two expired uploads; this script redacts them in place with
-- the owner-only definer, proves the row/digest/audit survive and the live
-- uploads are untouched, then deletes the fixed 0051 UUID family.

\set ON_ERROR_STOP on

\echo '== 0051 cleanup: redact expired payloads in place, keep structure/digest/audit =='

BEGIN;

DO $$
DECLARE
  v_cleared integer;
  v_ok boolean;
BEGIN
  -- Without the transaction-local waiver the guard refuses every mutation.
  v_ok := false;
  BEGIN
    UPDATE onboarding.uploaded_files SET payload = NULL
    WHERE id = '00000000-0000-4000-8000-000000160a31';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0051 guard let the owner mutate an upload without a waiver';
  END IF;

  v_ok := false;
  BEGIN
    DELETE FROM onboarding.uploaded_files
    WHERE id = '00000000-0000-4000-8000-000000160a31';
  EXCEPTION WHEN insufficient_privilege THEN v_ok := true;
  END;
  IF NOT v_ok THEN
    RAISE EXCEPTION '0051 guard let the owner delete an upload';
  END IF;

  SELECT rows_cleared INTO v_cleared
  FROM onboarding.cleanup_expired_payloads(now(), 100);
  IF v_cleared <> 2 THEN
    RAISE EXCEPTION '0051 cleanup cleared % rows, expected 2', v_cleared;
  END IF;

  -- The redacted rows keep their identity, digest, size, reference and creator;
  -- only the payload is gone and the marker is set.
  IF (SELECT count(*) FROM onboarding.uploaded_files
      WHERE id IN ('00000000-0000-4000-8000-000000160a31',
                   '00000000-0000-4000-8000-000000160b31')
        AND payload IS NULL
        AND payload_cleared_at IS NOT NULL
        AND size_bytes = 16
        AND char_length(digest) = 64
        AND storage_ref LIKE 'onboarding://%') <> 2 THEN
    RAISE EXCEPTION '0051 cleanup broke the redacted upload structure or digest';
  END IF;

  -- The live uploads are untouched.
  IF (SELECT count(*) FROM onboarding.uploaded_files
      WHERE id IN ('00000000-0000-4000-8000-000000160a32',
                   '00000000-0000-4000-8000-000000160b32')
        AND payload IS NOT NULL
        AND payload_cleared_at IS NULL) <> 2 THEN
    RAISE EXCEPTION '0051 cleanup redacted a live upload';
  END IF;

  -- One audit row per redaction, carrying the original digest and size.
  IF (SELECT count(*) FROM onboarding.payload_cleanup_events
      WHERE upload_id IN ('00000000-0000-4000-8000-000000160a31',
                          '00000000-0000-4000-8000-000000160b31')
        AND size_bytes = 16
        AND char_length(digest) = 64) <> 2 THEN
    RAISE EXCEPTION '0051 cleanup audit rows are missing or incomplete';
  END IF;

  IF (SELECT count(*) FROM onboarding.payload_cleanup_events e
      JOIN onboarding.uploaded_files f ON f.id = e.upload_id
      WHERE e.digest <> f.digest) <> 0 THEN
    RAISE EXCEPTION '0051 cleanup audit digest diverges from the upload digest';
  END IF;

  -- The audit is tenant-scoped and visible to its own tenant.
  PERFORM set_config('app.customer_ids', '00000000-0000-4000-8000-000000160a00', true);
  IF (SELECT count(*) FROM onboarding.authorized_upload_cleanups(
        ARRAY['00000000-0000-4000-8000-000000160a00']::uuid[])) <> 1 THEN
    RAISE EXCEPTION '0051 cleanup audit is not visible to its tenant';
  END IF;
  IF (SELECT count(*) FROM onboarding.authorized_upload_cleanups(
        ARRAY['00000000-0000-4000-8000-000000160b00']::uuid[])) <> 0 THEN
    RAISE EXCEPTION '0051 cleanup audit leaked to another tenant';
  END IF;
END
$$;

COMMIT;

\echo '== 0051 cleanup: remove the synthetic fixtures =='

BEGIN;

ALTER TABLE onboarding.uploaded_files
  DISABLE TRIGGER trg_onboarding_uploaded_files_mutation;
ALTER TABLE onboarding.payload_cleanup_events
  DISABLE TRIGGER trg_onboarding_payload_cleanup_events_immutable;
ALTER TABLE onboarding.chat_messages
  DISABLE TRIGGER trg_onboarding_chat_messages_immutable;
ALTER TABLE onboarding.chat_threads
  DISABLE TRIGGER trg_onboarding_chat_threads_immutable;
ALTER TABLE memory.records DISABLE TRIGGER trg_memory_records_immutable;

DELETE FROM onboarding.payload_cleanup_events
WHERE customer_id IN ('00000000-0000-4000-8000-000000160a00',
                      '00000000-0000-4000-8000-000000160b00');
DELETE FROM onboarding.uploaded_files
WHERE customer_id IN ('00000000-0000-4000-8000-000000160a00',
                      '00000000-0000-4000-8000-000000160b00');
DELETE FROM onboarding.chat_messages
WHERE customer_id IN ('00000000-0000-4000-8000-000000160a00',
                      '00000000-0000-4000-8000-000000160b00');
DELETE FROM onboarding.chat_threads
WHERE customer_id IN ('00000000-0000-4000-8000-000000160a00',
                      '00000000-0000-4000-8000-000000160b00');
DELETE FROM memory.records
WHERE customer_id IN ('00000000-0000-4000-8000-000000160a00',
                      '00000000-0000-4000-8000-000000160b00')
   OR customer_id IS NULL AND id = '00000000-0000-4000-8000-000000160c41';

ALTER TABLE onboarding.uploaded_files
  ENABLE TRIGGER trg_onboarding_uploaded_files_mutation;
ALTER TABLE onboarding.payload_cleanup_events
  ENABLE TRIGGER trg_onboarding_payload_cleanup_events_immutable;
ALTER TABLE onboarding.chat_messages
  ENABLE TRIGGER trg_onboarding_chat_messages_immutable;
ALTER TABLE onboarding.chat_threads
  ENABLE TRIGGER trg_onboarding_chat_threads_immutable;
ALTER TABLE memory.records ENABLE TRIGGER trg_memory_records_immutable;

COMMIT;

DELETE FROM identity.customer_access
WHERE user_id IN ('00000000-0000-4000-8000-000000160a01',
                  '00000000-0000-4000-8000-000000160b01');
DELETE FROM identity.user_roles
WHERE user_id IN ('00000000-0000-4000-8000-000000160a01',
                  '00000000-0000-4000-8000-000000160b01');
DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000160a01',
             '00000000-0000-4000-8000-000000160b01');
DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000160a00',
             '00000000-0000-4000-8000-000000160b00');

DO $$
BEGIN
  IF (SELECT count(*) FROM onboarding.uploaded_files
      WHERE customer_id IN ('00000000-0000-4000-8000-000000160a00',
                            '00000000-0000-4000-8000-000000160b00')) <> 0
     OR (SELECT count(*) FROM onboarding.payload_cleanup_events
         WHERE customer_id IN ('00000000-0000-4000-8000-000000160a00',
                               '00000000-0000-4000-8000-000000160b00')) <> 0
     OR (SELECT count(*) FROM memory.records
         WHERE id IN ('00000000-0000-4000-8000-000000160a41',
                      '00000000-0000-4000-8000-000000160b41',
                      '00000000-0000-4000-8000-000000160c41',
                      '00000000-0000-4000-8000-000000160a42')) <> 0
     OR EXISTS (
       SELECT 1 FROM pg_trigger t
       JOIN pg_class c ON c.oid = t.tgrelid
       JOIN pg_namespace n ON n.oid = c.relnamespace
       WHERE n.nspname IN ('onboarding', 'memory')
         AND c.relname IN ('uploaded_files', 'payload_cleanup_events',
                           'chat_messages', 'chat_threads', 'records')
         AND NOT t.tgisinternal AND t.tgenabled <> 'O')
     OR (SELECT version_num FROM public.alembic_version) <> '0051' THEN
    RAISE EXCEPTION '0051 cleanup: fixtures, triggers or head are not restored';
  END IF;
  RAISE NOTICE '0051 cleanup: fixtures removed, triggers enabled, head 0051';
END
$$;
