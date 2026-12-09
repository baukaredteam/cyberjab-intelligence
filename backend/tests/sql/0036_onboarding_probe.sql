-- Non-vacuity probes for migration 0036 (run as cyberjab_app, never migrator).
--
-- Covers M7-B: append-only chat/upload/suggestion tables, bounded upload,
-- one file per message, PROPOSED-only suggestions, ENABLE+FORCE RLS, definer
-- projections bound to app.current_customer_ids() and 404-equivalent scope.
--
-- Fixtures: 0036_onboarding_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0036_onboarding_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0036 onboarding: role, tables, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('onboarding.chat_threads') IS NOT NULL
  AND to_regclass('onboarding.chat_messages') IS NOT NULL
  AND to_regclass('onboarding.uploaded_files') IS NOT NULL
  AND to_regclass('onboarding.field_suggestions') IS NOT NULL
  AND to_regprocedure('onboarding.authorized_threads(uuid[])') IS NOT NULL
  AND to_regprocedure('onboarding.authorized_messages(uuid[],uuid)') IS NOT NULL
  AND to_regprocedure('onboarding.authorized_uploads(uuid[],uuid)') IS NOT NULL
  AND to_regprocedure('onboarding.authorized_suggestions(uuid[],uuid)') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: four tables and four definer projections exist'
\else
  \echo 'FAIL schema: an onboarding object is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'onboarding.chat_threads', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'onboarding.chat_threads', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'onboarding.chat_threads', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'onboarding.chat_threads', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'onboarding.chat_messages', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'onboarding.chat_messages', 'SELECT')
  AND has_table_privilege('cyberjab_app', 'onboarding.uploaded_files', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'onboarding.uploaded_files', 'SELECT')
  AND has_table_privilege('cyberjab_app', 'onboarding.field_suggestions', 'INSERT')
  AND has_table_privilege('cyberjab_app', 'onboarding.field_suggestions', 'SELECT')
) AS ok \gset
\if :ok
  \echo 'PASS grants: runtime is INSERT+SELECT; UPDATE/DELETE are revoked'
\else
  \echo 'FAIL grants: a grant diverges from the append-only matrix'
  \set failed true
\endif

SELECT (count(*) = 4 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'onboarding'
  AND c.relname IN ('chat_threads', 'chat_messages', 'uploaded_files',
                    'field_suggestions')
\gset
\if :ok
  \echo 'PASS rls: all four onboarding tables force row security'
\else
  \echo 'FAIL rls: an onboarding table does not force row security'
  \set failed true
\endif

BEGIN;
SELECT (count(*) = 0) AS ok FROM onboarding.field_suggestions \gset
ROLLBACK;
\if :ok
  \echo 'PASS read: a direct SELECT without server scope returns 0 rows'
\else
  \echo 'FAIL read: a direct SELECT exposed rows without server scope'
  \set failed true
\endif

\echo '== 0036 scope: definer projections are bound to server ids =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000360a1', true);

SELECT (count(*) = 1) AS ok
FROM onboarding.authorized_threads(
  '{00000000-0000-4000-8000-0000000360a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS threads: tenant A sees exactly its own thread'
\else
  \echo 'FAIL threads: tenant A thread count is not 1'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM onboarding.authorized_threads(
  '{00000000-0000-4000-8000-0000000360a1}'::uuid[])
WHERE customer_id = '00000000-0000-4000-8000-0000000360b1'
\gset
\if :ok
  \echo 'PASS threads: a tenant-B thread is not visible to tenant A'
\else
  \echo 'FAIL threads: a tenant-B thread leaked into tenant A'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM onboarding.authorized_threads(
  '{00000000-0000-4000-8000-0000000360b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS threads: a forged tenant-B argument under tenant A returns no row'
\else
  \echo 'FAIL threads: tenant A read tenant B through a forged argument'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM onboarding.authorized_messages(
  '{00000000-0000-4000-8000-0000000360a1}'::uuid[],
  '00000000-0000-4000-8000-0000000362a1'::uuid)
\gset
\if :ok
  \echo 'PASS messages: tenant A sees its own message'
\else
  \echo 'FAIL messages: the tenant-A message is missing or mis-scoped'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM onboarding.authorized_messages(
  '{00000000-0000-4000-8000-0000000360a1}'::uuid[],
  '00000000-0000-4000-8000-0000000362b1'::uuid)
\gset
\if :ok
  \echo 'PASS messages: a foreign thread id returns no row'
\else
  \echo 'FAIL messages: a foreign thread id returned a row'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM onboarding.authorized_uploads(
  '{00000000-0000-4000-8000-0000000360a1}'::uuid[], NULL)
\gset
\if :ok
  \echo 'PASS uploads: tenant A sees its own upload through the definer'
\else
  \echo 'FAIL uploads: the tenant-A upload is missing or mis-scoped'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM onboarding.authorized_suggestions(
  '{00000000-0000-4000-8000-0000000360a1}'::uuid[], NULL)
WHERE status = 'PROPOSED'
\gset
\if :ok
  \echo 'PASS suggestions: tenant A sees one proposal stored as PROPOSED'
\else
  \echo 'FAIL suggestions: the tenant-A proposal is missing or not PROPOSED'
  \set failed true
\endif
ROLLBACK;

\echo '== 0036 writes: append-only, scope and bounded upload =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000360a1', true);
INSERT INTO onboarding.chat_threads
  (id, customer_id, title, scope_key, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000362a2',
   '00000000-0000-4000-8000-0000000360a1', 'own-tenant probe',
   'customer:00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000361a1');
\set w1_ok :ERROR
\set w1_count :ROW_COUNT
ROLLBACK;
SELECT (:'w1_ok' = 'false' AND :'w1_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS write: an own-tenant thread is appended'
\else
  \echo 'FAIL write: an own-tenant thread was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000360a1', true);
INSERT INTO onboarding.chat_threads
  (id, customer_id, title, scope_key, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000362b2',
   '00000000-0000-4000-8000-0000000360b1', 'cross-tenant probe',
   'customer:00000000-0000-4000-8000-0000000360b1',
   '00000000-0000-4000-8000-0000000361b1');
\set w2_state :SQLSTATE
ROLLBACK;
SELECT (:'w2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS scope: tenant A cannot write a tenant-B thread (42501)'
\else
  \echo 'FAIL scope: a cross-tenant thread was accepted (state=' :w2_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000360a1', true);
INSERT INTO onboarding.chat_messages
  (id, customer_id, thread_id, role, content, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000363a2',
   '00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000362b1', 'user',
   'foreign thread probe', '00000000-0000-4000-8000-0000000361a1');
\set w3_state :SQLSTATE
ROLLBACK;
SELECT (:'w3_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS scope: a message cannot be attached to a foreign thread (42501)'
\else
  \echo 'FAIL scope: a foreign-thread message was accepted (state=' :w3_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000360a1', true);
INSERT INTO onboarding.uploaded_files
  (id, customer_id, thread_id, message_id, filename, content_type,
   size_bytes, digest, storage_ref, payload, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000364a2',
   '00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000362a1',
   '00000000-0000-4000-8000-0000000363a1',
   'oversize.log', 'text/plain',
   1048577, repeat('e', 64), 'onboarding://synthetic/oversize',
   convert_to('x', 'UTF8'),
   '00000000-0000-4000-8000-0000000361a1');
\set w4_state :SQLSTATE
ROLLBACK;
SELECT (:'w4_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS bound: an oversize upload is rejected (23514)'
\else
  \echo 'FAIL bound: an oversize upload was accepted (state=' :w4_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000360a1', true);
INSERT INTO onboarding.uploaded_files
  (id, customer_id, thread_id, message_id, filename, content_type,
   size_bytes, digest, storage_ref, payload, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000364a3',
   '00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000362a1',
   '00000000-0000-4000-8000-0000000363a1',
   'second.log', 'text/plain',
   octet_length(convert_to('second', 'UTF8')), repeat('f', 64),
   'onboarding://synthetic/second', convert_to('second', 'UTF8'),
   '00000000-0000-4000-8000-0000000361a1');
\set w5_state :SQLSTATE
ROLLBACK;
SELECT (:'w5_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS one-file: a second upload on the same message is rejected (23505)'
\else
  \echo 'FAIL one-file: a second upload was accepted (state=' :w5_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000360a1', true);
INSERT INTO onboarding.field_suggestions
  (id, customer_id, thread_id, upload_id, source_category, product,
   detected_format, source_digest, suggestion, proposed_by, status,
   rationale, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000365a2',
   '00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000362a1',
   '00000000-0000-4000-8000-0000000364a1',
   'firewall', 'Synthetic Firewall', 'ndjson', repeat('9', 64),
   '{"sourceCategory":"firewall","product":"Synthetic Firewall","fields":'
   '[{"name":"srcport","type":"int","examples":["1"],"aliases":[],"pii":false}]}',
   'parser', 'ACCEPTED', 'invalid status',
   '00000000-0000-4000-8000-0000000361a1');
\set w6_state :SQLSTATE
ROLLBACK;
SELECT (:'w6_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS status: a suggestion cannot be written as ACCEPTED (23514)'
\else
  \echo 'FAIL status: a non-PROPOSED suggestion was accepted (state=' :w6_state ')'
  \set failed true
\endif

BEGIN;
UPDATE onboarding.chat_threads SET title = 'changed'
WHERE id = '00000000-0000-4000-8000-0000000362a1';
\set w7_state :SQLSTATE
ROLLBACK;
SELECT (:'w7_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on a thread is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on a thread was allowed (state=' :w7_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM onboarding.field_suggestions
WHERE id = '00000000-0000-4000-8000-0000000365a1';
\set w8_state :SQLSTATE
ROLLBACK;
SELECT (:'w8_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on a suggestion is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on a suggestion was allowed (state=' :w8_state ')'
  \set failed true
\endif

\echo '== 0036 surface: no provider, vector or secret column =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'onboarding'
  AND column_name ~ '(stix|taxii|embedding|vector|provider|spend|credential|password|token)'
\gset
\if :ok
  \echo 'PASS surface: onboarding tables carry no forbidden column'
\else
  \echo 'FAIL surface: an onboarding table carries a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0036 onboarding checks FAILED'; END $$;
\else
  \echo 'ALL 0036 ONBOARDING CHECKS PASSED'
\endif
