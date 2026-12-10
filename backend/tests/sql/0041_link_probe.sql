-- Non-vacuity probes for migration 0041 (run as cyberjab_app, never migrator).
--
-- Covers INV-M8-06: the active link is the existing feed_items.report_id slot,
-- the journal is append-only with forced RLS, the definer projection never
-- widens scope, the commit helper needs a customer scope, and no report body or
-- provider secret reaches the journal.
--
-- Fixtures: 0041_link_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0041_link_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0041 link: role, objects, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('intel.feed_report_link_events') IS NOT NULL
  AND to_regprocedure('intel.authorized_feed_report_events(text,uuid[])') IS NOT NULL
  AND to_regprocedure(
        'intel.commit_feed_report_revision(uuid,text,text,text,text[],text,text[],text[],text,text)'
      ) IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: journal, projection and commit helper exist'
\else
  \echo 'FAIL schema: an M8-C object is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'intel.feed_report_link_events', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.feed_report_link_events', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.feed_report_link_events', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'intel.feed_report_link_events', 'DELETE')
  AND has_function_privilege(
        'cyberjab_app',
        'intel.authorized_feed_report_events(text,uuid[])', 'EXECUTE')
  AND has_function_privilege(
        'cyberjab_app',
        'intel.commit_feed_report_revision(uuid,text,text,text,text[],text,text[],text[],text,text)',
        'EXECUTE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: runtime is INSERT-only with two definer entry points'
\else
  \echo 'FAIL grants: a grant diverges from the append-only matrix'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM pg_proc p
   JOIN pg_namespace n ON n.oid = p.pronamespace
   JOIN LATERAL aclexplode(
     coalesce(p.proacl, acldefault('f', p.proowner))) a ON true
   WHERE n.nspname = 'intel'
     AND p.proname IN (
       'authorized_feed_report_events', 'commit_feed_report_revision')
     AND a.grantee = 0 AND a.privilege_type = 'EXECUTE') = 0
) AS ok \gset
\if :ok
  \echo 'PASS acl: PUBLIC keeps no EXECUTE on either function'
\else
  \echo 'FAIL acl: PUBLIC still has EXECUTE on a 0041 function'
  \set failed true
\endif

SELECT (c.relrowsecurity AND c.relforcerowsecurity) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'intel' AND c.relname = 'feed_report_link_events'
\gset
\if :ok
  \echo 'PASS rls: the journal forces row security'
\else
  \echo 'FAIL rls: the journal does not force row security'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM pg_trigger
   WHERE tgname = 'trg_intel_feed_report_link_events_immutable') = 1
) AS ok \gset
\if :ok
  \echo 'PASS immutable: the journal has its append-only trigger'
\else
  \echo 'FAIL immutable: the append-only trigger is missing'
  \set failed true
\endif

\echo '== 0041 journal: direct reads are denied =='

BEGIN;
SELECT count(*) FROM intel.feed_report_link_events;
\set r1_state :SQLSTATE
ROLLBACK;
SELECT (:'r1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on the journal is rejected (42501)'
\else
  \echo 'FAIL read: a direct SELECT was allowed (state=' :r1_state ')'
  \set failed true
\endif

\echo '== 0041 scope: projection intersects the server ids =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);

SELECT (count(*) = 2 AND bool_and(customer_id =
        '00000000-0000-4000-8000-000000041a00'::uuid)) AS ok
FROM intel.authorized_feed_report_events(
  'customer:00000000-0000-4000-8000-000000041a00',
  '{00000000-0000-4000-8000-000000041a00}'::uuid[])
\gset
\if :ok
  \echo 'PASS events: tenant A sees exactly its two journal rows'
\else
  \echo 'FAIL events: tenant A journal scope is wrong'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM intel.authorized_feed_report_events(
  'customer:00000000-0000-4000-8000-000000041a00',
  '{00000000-0000-4000-8000-000000041b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS events: a forged tenant-B scope returns no row'
\else
  \echo 'FAIL events: a forged tenant-B scope leaked a row'
  \set failed true
\endif
SELECT (count(*) = 1 AND bool_and(report_version = 1)) AS ok
FROM intel.authorized_feed_report_events(
  'customer:00000000-0000-4000-8000-000000041a00',
  '{00000000-0000-4000-8000-000000041a00}'::uuid[])
WHERE status = 'LINKED'
\gset
\if :ok
  \echo 'PASS version: a LINKED event derives revision 1 from the revision table'
\else
  \echo 'FAIL version: the derived revision number is wrong'
  \set failed true
\endif

SELECT (count(*) = 1 AND bool_and(report_version IS NULL)) AS ok
FROM intel.authorized_feed_report_events(
  'customer:00000000-0000-4000-8000-000000041a00',
  '{00000000-0000-4000-8000-000000041a00}'::uuid[])
WHERE status = 'NO_MATCH'
\gset
\if :ok
  \echo 'PASS version: a NO_MATCH event derives no revision'
\else
  \echo 'FAIL version: a NO_MATCH event derived a revision'
  \set failed true
\endif

SELECT (
  count(*) = 1
  AND bool_and(report_id = '00000000-0000-4000-8000-0000000411a1'::uuid)
) AS ok
FROM intel.authorized_feed_items(
  'customer:00000000-0000-4000-8000-000000041a00',
  '{00000000-0000-4000-8000-000000041a00}'::uuid[])
WHERE id = '00000000-0000-4000-8000-0000000413a1'
\gset
\if :ok
  \echo 'PASS active link: authorized_feed_items returns the existing report_id'
\else
  \echo 'FAIL active link: authorized_feed_items lost the report_id'
  \set failed true
\endif
ROLLBACK;

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041b00', true);

SELECT (count(*) = 1 AND bool_and(status = 'LINKED')) AS ok
FROM intel.authorized_feed_report_events(
  'customer:00000000-0000-4000-8000-000000041b00',
  '{00000000-0000-4000-8000-000000041b00}'::uuid[])
\gset
\if :ok
  \echo 'PASS events: tenant B sees only its own LINKED row'
\else
  \echo 'FAIL events: tenant B journal scope is wrong'
  \set failed true
\endif

SELECT (count(*) = 1 AND bool_and(report_id IS NULL)) AS ok
FROM intel.authorized_feed_items(
  'customer:00000000-0000-4000-8000-000000041b00',
  '{00000000-0000-4000-8000-000000041b00}'::uuid[])
WHERE id = '00000000-0000-4000-8000-0000000413b1'
\gset
\if :ok
  \echo 'PASS active link: an unlinked item keeps a null report_id'
\else
  \echo 'FAIL active link: the unlinked item gained a report_id'
  \set failed true
\endif
ROLLBACK;

\echo '== 0041 helper: service flag, scope, key and digest are required =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
SELECT linked_revision_no FROM intel.commit_feed_report_revision(
  '00000000-0000-4000-8000-0000000415b1', 'feed:0041-probe-noflag',
  'no flag', 'This call must be refused without the ingestion flag.',
  ARRAY[]::text[], 'partial', ARRAY[]::text[], ARRAY[]::text[],
  repeat('d', 64), 'threadlinqs-feed');
\set h0_state :SQLSTATE
ROLLBACK;
SELECT (:'h0_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS helper: a scoped session without the flag is refused (42501)'
\else
  \echo 'FAIL helper: a scoped session without the flag was accepted (state=' :h0_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
SELECT set_config('app.feed_ingest', 'true', true);
SELECT linked_revision_no FROM intel.commit_feed_report_revision(
  '00000000-0000-4000-8000-0000000415a1', 'feed:0041-probe-new',
  '0041 new report', 'A fresh synthetic report for the probe.',
  ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'],
  ARRAY['Kazakhstan'], repeat('d', 64), 'threadlinqs-feed')
\gset
SELECT (:'linked_revision_no' = '1') AS ok \gset
\if :ok
  \echo 'PASS helper: a flagged new source commits revision 1'
\else
  \echo 'FAIL helper: the first revision number is not 1'
  \set failed true
\endif

SELECT linked_revision_no FROM intel.commit_feed_report_revision(
  '00000000-0000-4000-8000-0000000415a1', 'feed:0041-probe-new',
  '0041 new report', 'A changed synthetic report for the probe.',
  ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'],
  ARRAY['Kazakhstan'], repeat('e', 64), 'threadlinqs-feed')
\gset
SELECT (:'linked_revision_no' = '2') AS ok \gset
\if :ok
  \echo 'PASS helper: a new digest appends revision 2'
\else
  \echo 'FAIL helper: the second revision number is not 2'
  \set failed true
\endif
ROLLBACK;

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
SELECT set_config('app.feed_ingest', 'true', true);
SELECT linked_revision_no FROM intel.commit_feed_report_revision(
  '00000000-0000-4000-8000-0000000415c1', 'other:0041-probe-key',
  'bad key', 'This call must be refused for a non-feed source key.',
  ARRAY[]::text[], 'partial', ARRAY[]::text[], ARRAY[]::text[],
  repeat('d', 64), 'threadlinqs-feed');
\set h2_state :SQLSTATE
ROLLBACK;

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
SELECT set_config('app.feed_ingest', 'true', true);
SELECT linked_revision_no FROM intel.commit_feed_report_revision(
  '00000000-0000-4000-8000-0000000415d1', 'feed:0041-probe-digest',
  'bad digest', 'This call must be refused for a non-sha256 digest.',
  ARRAY[]::text[], 'partial', ARRAY[]::text[], ARRAY[]::text[],
  'NOT-A-DIGEST', 'threadlinqs-feed');
\set h3_state :SQLSTATE
ROLLBACK;
SELECT (:'h2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS helper: a non-feed source key is refused (42501)'
\else
  \echo 'FAIL helper: a non-feed source key was accepted (state=' :h2_state ')'
  \set failed true
\endif
SELECT (:'h3_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS helper: a non-sha256 digest is refused (42501)'
\else
  \echo 'FAIL helper: a non-sha256 digest was accepted (state=' :h3_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config('app.feed_ingest', 'true', true);
SELECT set_config('app.customer_ids', '', true);
SELECT linked_revision_no FROM intel.commit_feed_report_revision(
  '00000000-0000-4000-8000-0000000416a1', 'feed:0041-probe-noscope',
  'no scope', 'This call must be refused.',
  ARRAY[]::text[], 'partial', ARRAY[]::text[], ARRAY[]::text[],
  repeat('f', 64), 'threadlinqs-feed');
\set h1_state :SQLSTATE
ROLLBACK;
SELECT (:'h1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS helper: a flagged but unscoped commit is refused (42501)'
\else
  \echo 'FAIL helper: a flagged but unscoped commit was accepted (state=' :h1_state ')'
  \set failed true
\endif

\echo '== 0041 write: own insert allowed, foreign insert refused, immutable =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
INSERT INTO intel.feed_report_link_events (
  id, customer_id, scope_key, feed_item_digest, report_id, report_digest, status)
VALUES (
  '00000000-0000-4000-8000-0000000417a1',
  '00000000-0000-4000-8000-000000041a00',
  'customer:00000000-0000-4000-8000-000000041a00',
  repeat('d', 64), NULL, NULL, 'NO_MATCH');
\set w0_state :SQLSTATE
ROLLBACK;
SELECT (:'w0_state' = '00000') AS ok \gset
\if :ok
  \echo 'PASS insert: the runtime may append an own-tenant journal row'
\else
  \echo 'FAIL insert: an own-tenant journal insert was refused (state=' :w0_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
INSERT INTO intel.feed_report_link_events (
  id, customer_id, scope_key, feed_item_digest, report_id, report_digest, status)
VALUES (
  '00000000-0000-4000-8000-0000000417b1',
  '00000000-0000-4000-8000-000000041b00',
  'customer:00000000-0000-4000-8000-000000041b00',
  repeat('e', 64), NULL, NULL, 'NO_MATCH');
\set w1_state :SQLSTATE
ROLLBACK;
SELECT (:'w1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS insert: a foreign customer journal row is refused (42501)'
\else
  \echo 'FAIL insert: a foreign customer journal row was accepted (state=' :w1_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
INSERT INTO intel.feed_report_link_events (
  id, customer_id, scope_key, feed_item_digest, report_id, report_digest, status)
VALUES (
  '00000000-0000-4000-8000-0000000417c1',
  '00000000-0000-4000-8000-000000041a00',
  'customer:00000000-0000-4000-8000-000000041a00',
  repeat('d', 64), NULL, NULL, 'LINKED');
\set w2_state :SQLSTATE
ROLLBACK;
SELECT (:'w2_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS status: a LINKED row without a report is refused (23514)'
\else
  \echo 'FAIL status: a LINKED row without a report was accepted (state=' :w2_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-000000041a00', true);
INSERT INTO intel.feed_report_link_events (
  id, customer_id, scope_key, feed_item_digest, report_id, report_digest, status)
VALUES (
  '00000000-0000-4000-8000-0000000417d1',
  '00000000-0000-4000-8000-000000041a00',
  'customer:00000000-0000-4000-8000-000000041a00',
  repeat('d', 64), NULL, NULL, 'BOGUS');
\set w3_state :SQLSTATE
ROLLBACK;
SELECT (:'w3_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS status: an unknown journal status is refused (23514)'
\else
  \echo 'FAIL status: an unknown journal status was accepted (state=' :w3_state ')'
  \set failed true
\endif

BEGIN;
UPDATE intel.feed_report_link_events SET status = 'NO_MATCH'
WHERE id = '00000000-0000-4000-8000-0000000414a1';
\set w4_state :SQLSTATE
ROLLBACK;
SELECT (:'w4_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on the journal is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on the journal was allowed (state=' :w4_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM intel.feed_report_link_events
WHERE id = '00000000-0000-4000-8000-0000000414a1';
\set w5_state :SQLSTATE
ROLLBACK;
SELECT (:'w5_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on the journal is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on the journal was allowed (state=' :w5_state ')'
  \set failed true
\endif

\echo '== 0041 surface: no report body, token or provider column =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'intel' AND table_name = 'feed_report_link_events'
  AND column_name ~ '(token|provider|secret|api_key|query_text|report_body|raw)'
\gset
\if :ok
  \echo 'PASS surface: the journal carries no forbidden column'
\else
  \echo 'FAIL surface: the journal carries a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0041 LINK CHECKS FAILED'; END $$;
\else
  \echo 'ALL 0041 LINK CHECKS PASSED'
\endif
