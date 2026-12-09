-- Remove the synthetic 0036 onboarding fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction.
-- The delete is scoped to the fixed 0036 UUID family, never to rows from
-- 0001-0035.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0036_onboarding_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE onboarding.field_suggestions
  DISABLE TRIGGER trg_onboarding_field_suggestions_immutable;
ALTER TABLE onboarding.uploaded_files
  DISABLE TRIGGER trg_onboarding_uploaded_files_immutable;
ALTER TABLE onboarding.chat_messages
  DISABLE TRIGGER trg_onboarding_chat_messages_immutable;
ALTER TABLE onboarding.chat_threads
  DISABLE TRIGGER trg_onboarding_chat_threads_immutable;

DELETE FROM onboarding.field_suggestions
WHERE id IN (
  '00000000-0000-4000-8000-0000000365a1',
  '00000000-0000-4000-8000-0000000365b1');
DELETE FROM onboarding.uploaded_files
WHERE id IN (
  '00000000-0000-4000-8000-0000000364a1',
  '00000000-0000-4000-8000-0000000364b1');
DELETE FROM onboarding.chat_messages
WHERE id IN (
  '00000000-0000-4000-8000-0000000363a1',
  '00000000-0000-4000-8000-0000000363b1');
DELETE FROM onboarding.chat_threads
WHERE id IN (
  '00000000-0000-4000-8000-0000000362a1',
  '00000000-0000-4000-8000-0000000362b1');
COMMIT;

BEGIN;
ALTER TABLE onboarding.field_suggestions
  ENABLE TRIGGER trg_onboarding_field_suggestions_immutable;
ALTER TABLE onboarding.uploaded_files
  ENABLE TRIGGER trg_onboarding_uploaded_files_immutable;
ALTER TABLE onboarding.chat_messages
  ENABLE TRIGGER trg_onboarding_chat_messages_immutable;
ALTER TABLE onboarding.chat_threads
  ENABLE TRIGGER trg_onboarding_chat_threads_immutable;
COMMIT;

DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000361a1',
  '00000000-0000-4000-8000-0000000361b1');

DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000360a1',
  '00000000-0000-4000-8000-0000000360b1');

SELECT (
  (SELECT count(*) FROM onboarding.chat_threads
   WHERE id IN (
     '00000000-0000-4000-8000-0000000362a1',
     '00000000-0000-4000-8000-0000000362b1')) = 0
  AND (SELECT count(*) FROM onboarding.field_suggestions
   WHERE id IN (
     '00000000-0000-4000-8000-0000000365a1',
     '00000000-0000-4000-8000-0000000365b1')) = 0
  AND (SELECT count(*) FROM customers.organizations
   WHERE id IN (
     '00000000-0000-4000-8000-0000000360a1',
     '00000000-0000-4000-8000-0000000360b1')) = 0
) AS cleanup_ok;
