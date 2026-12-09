-- Non-vacuity probes for migration 0033 (run as cyberjab_app, never migrator).
--
-- Covers INV-M5-09 (shared/private records, five epistemic classes, typed links,
-- append-only), INV-M5-10 (scope history = own customer + shared, deterministic
-- order, no cross-tenant row), INV-M5-02 (RLS scope, direct read denied) and
-- INV-M5-04 (exact revision/digest). Every write is rolled back.
--
-- Fixtures: 0033_memory_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0033_memory_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0033 memory: role, tables, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('memory.records') IS NOT NULL
  AND to_regclass('memory.relationships') IS NOT NULL
  AND to_regprocedure('memory.authorized_history(text,uuid[])') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: records, relationships and authorized_history exist'
\else
  \echo 'FAIL schema: a 0033 object is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'memory.records', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'memory.records', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'memory.records', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'memory.records', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'memory.relationships', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'memory.relationships', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'memory.relationships', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'memory.relationships', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: both memory tables are INSERT-only for cyberjab_app'
\else
  \echo 'FAIL grants: a memory table is not INSERT-only'
  \set failed true
\endif

SELECT (count(*) = 2 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'memory' AND c.relname IN ('records', 'relationships')
\gset
\if :ok
  \echo 'PASS rls: both memory tables force row security'
\else
  \echo 'FAIL rls: a memory table does not force row security'
  \set failed true
\endif

SELECT (count(*) = 2) AS ok
FROM pg_constraint
WHERE conname IN ('fk_memory_links_from_customer', 'fk_memory_links_to_customer')
  AND contype = 'f'
\gset
\if :ok
  \echo 'PASS tenant: composite link FKs are present'
\else
  \echo 'FAIL tenant: a composite link FK is missing'
  \set failed true
\endif

\echo '== 0033 scope history: own rows + shared, deterministic (AC-10) =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);

SELECT (count(*) = 3) AS ok
FROM memory.authorized_history(
  '0033-probe', '{00000000-0000-4000-8000-0000000330a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS history: tenant A sees two private rows plus one shared row'
\else
  \echo 'FAIL history: tenant A row count is not 3'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM memory.authorized_history(
  '0033-probe', '{00000000-0000-4000-8000-0000000330a1}'::uuid[])
WHERE customer_id = '00000000-0000-4000-8000-0000000330b1'
\gset
\if :ok
  \echo 'PASS history: a tenant-B private row is not visible to tenant A'
\else
  \echo 'FAIL history: a tenant-B private row leaked into tenant A'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM memory.authorized_history(
  '0033-probe', '{00000000-0000-4000-8000-0000000330a1}'::uuid[])
WHERE id = '00000000-0000-4000-8000-000000033dc1'
\gset
\if :ok
  \echo 'PASS history: the shared claim row is visible to tenant A'
\else
  \echo 'FAIL history: the shared claim row is missing'
  \set failed true
\endif

SELECT (
  (SELECT array_agg(id ORDER BY occurred_at, id)
   FROM memory.authorized_history(
     '0033-probe', '{00000000-0000-4000-8000-0000000330a1}'::uuid[]))
  = (SELECT array_agg(id ORDER BY occurred_at, id)
     FROM memory.authorized_history(
       '0033-probe', '{00000000-0000-4000-8000-0000000330a1}'::uuid[]))
) AS ok
\gset
\if :ok
  \echo 'PASS history: a repeated call returns the same set and order'
\else
  \echo 'FAIL history: a repeated call returned a different set'
  \set failed true
\endif

SELECT (
  (SELECT content_digest FROM memory.authorized_history(
     '0033-probe', '{00000000-0000-4000-8000-0000000330a1}'::uuid[])
   WHERE id = '00000000-0000-4000-8000-000000033da1')
  = repeat('a', 64)
  AND (SELECT source_refs->0->>'digest' FROM memory.authorized_history(
     '0033-probe', '{00000000-0000-4000-8000-0000000330a1}'::uuid[])
   WHERE id = '00000000-0000-4000-8000-000000033da1') = repeat('1', 64)
) AS ok
\gset
\if :ok
  \echo 'PASS lineage: the history returns the exact revision digest'
\else
  \echo 'FAIL lineage: the exact revision digest is missing'
  \set failed true
\endif
ROLLBACK;

\echo '== 0033 records: five classes, exact references, append-only =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);
INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES (
  '00000000-0000-4000-8000-000000033da3',
  '00000000-0000-4000-8000-0000000330a1', 'HYPOTHESIS',
  '00000000-0000-4000-8000-0000000337a1',
  '00000000-0000-4000-8000-0000000338a1',
  ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338a1","digest":"' || repeat('1', 64) || '"}]')::jsonb,
  'UNKNOWN', 'ACCEPTED', '0033-probe', repeat('f', 64),
  'tenant A unknown', 'HIGH', 'synthetic probe', now(),
  now() + interval '5 years');
\set p1_ok :ERROR
\set p1_count :ROW_COUNT
ROLLBACK;
SELECT (:'p1_ok' = 'false' AND :'p1_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS class: the fifth epistemic class is accepted'
\else
  \echo 'FAIL class: the fifth epistemic class was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);
INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES (
  '00000000-0000-4000-8000-000000033da4',
  '00000000-0000-4000-8000-0000000330a1', 'HYPOTHESIS',
  '00000000-0000-4000-8000-0000000337a1',
  '00000000-0000-4000-8000-0000000338a1',
  ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338a1","digest":"' || repeat('1', 64) || '"}]')::jsonb,
  'RULE', 'ACCEPTED', '0033-probe', repeat('f', 64),
  'sixth class', 'LOW', 'synthetic probe', now(),
  now() + interval '5 years');
\set p2_state :SQLSTATE
ROLLBACK;
SELECT (:'p2_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS class: a sixth epistemic class is rejected (23514)'
\else
  \echo 'FAIL class: a sixth epistemic class was accepted (state=' :p2_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);
INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES (
  '00000000-0000-4000-8000-000000033dc2', NULL, 'CLAIM',
  '00000000-0000-4000-8000-000000033ac2',
  '00000000-0000-4000-8000-000000033ac1',
  ('[{"entity":"CLAIM","revisionId":"00000000-0000-4000-8000-000000033ac1","digest":"' || repeat('c', 64) || '"}]')::jsonb,
  'SOURCE_ASSERTION', 'ACCEPTED', '0033-probe', repeat('9', 64),
  'shared source assertion', 'LOW', 'synthetic probe', now(),
  now() + interval '5 years');
\set p3_ok :ERROR
\set p3_count :ROW_COUNT
ROLLBACK;
SELECT (:'p3_ok' = 'false' AND :'p3_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS shared: a shared claim record is accepted'
\else
  \echo 'FAIL shared: a shared claim record was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);
INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES (
  '00000000-0000-4000-8000-000000033da5',
  '00000000-0000-4000-8000-0000000330b1', 'HYPOTHESIS',
  '00000000-0000-4000-8000-0000000337b1',
  '00000000-0000-4000-8000-0000000338b1',
  ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338b1","digest":"' || repeat('2', 64) || '"}]')::jsonb,
  'DECISION', 'ACCEPTED', '0033-probe', repeat('8', 64),
  'cross tenant write', 'LOW', 'synthetic probe', now(),
  now() + interval '5 years');
\set p4_state :SQLSTATE
ROLLBACK;
SELECT (:'p4_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS tenant: tenant A cannot write a tenant-B record (42501)'
\else
  \echo 'FAIL tenant: a cross-tenant record was accepted (state=' :p4_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);
INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES (
  '00000000-0000-4000-8000-000000033da6',
  '00000000-0000-4000-8000-0000000330a1', 'HYPOTHESIS',
  '00000000-0000-4000-8000-0000000337a1',
  '00000000-0000-4000-8000-0000000338a1',
  ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338b1","digest":"' || repeat('2', 64) || '"}]')::jsonb,
  'OBSERVATION', 'ACCEPTED', '0033-probe', repeat('7', 64),
  'cross tenant source', 'LOW', 'synthetic probe', now(),
  now() + interval '5 years');
\set p5_state :SQLSTATE
ROLLBACK;
SELECT (:'p5_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS tenant: a tenant-A record cannot cite a tenant-B source (42501)'
\else
  \echo 'FAIL tenant: a cross-tenant source ref was accepted (state=' :p5_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);
INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES (
  '00000000-0000-4000-8000-000000033da7',
  '00000000-0000-4000-8000-0000000330a1', 'HYPOTHESIS',
  '00000000-0000-4000-8000-0000000337a1',
  '00000000-0000-4000-8000-0000000338a1',
  ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338a1","digest":"' || repeat('1', 64) || '"}]')::jsonb,
  'HYPOTHESIS', 'ACCEPTED', '0033-probe', repeat('6', 64),
  'link source record', 'LOW', 'synthetic probe', now(),
  now() + interval '5 years');
INSERT INTO memory.relationships (
  id, customer_id, from_record_id, to_record_id, link_type, created_by,
  occurred_at)
VALUES (
  '00000000-0000-4000-8000-000000033ea1',
  '00000000-0000-4000-8000-0000000330a1',
  '00000000-0000-4000-8000-000000033da7',
  '00000000-0000-4000-8000-000000033da1',
  'SUPPORTS', '00000000-0000-4000-8000-0000000332a2', now());
\set p6_ok :ERROR
\set p6_count :ROW_COUNT
ROLLBACK;
SELECT (:'p6_ok' = 'false' AND :'p6_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS link: a same-tenant typed link is accepted'
\else
  \echo 'FAIL link: a same-tenant typed link was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000330a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000332a2', true);
INSERT INTO memory.relationships (
  id, customer_id, from_record_id, to_record_id, link_type, created_by,
  occurred_at)
VALUES (
  '00000000-0000-4000-8000-000000033ea2',
  '00000000-0000-4000-8000-0000000330a1',
  '00000000-0000-4000-8000-000000033da1',
  '00000000-0000-4000-8000-000000033db1',
  'RELATES_TO', '00000000-0000-4000-8000-0000000332a2', now());
\set p7_state :SQLSTATE
ROLLBACK;
SELECT (:'p7_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS link: a cross-tenant typed link is rejected (42501)'
\else
  \echo 'FAIL link: a cross-tenant typed link was accepted (state=' :p7_state ')'
  \set failed true
\endif

BEGIN;
SELECT count(*) FROM memory.records;
\set p8_state :SQLSTATE
ROLLBACK;
SELECT (:'p8_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on records is rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on records was allowed (state=' :p8_state ')'
  \set failed true
\endif

BEGIN;
UPDATE memory.records SET status = 'REJECTED'
WHERE id = '00000000-0000-4000-8000-000000033da1';
\set p9_state :SQLSTATE
ROLLBACK;
SELECT (:'p9_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on records is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on records was allowed (state=' :p9_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM memory.records
WHERE id = '00000000-0000-4000-8000-000000033da1';
\set p10_state :SQLSTATE
ROLLBACK;
SELECT (:'p10_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on records is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on records was allowed (state=' :p10_state ')'
  \set failed true
\endif

\echo '== 0033 no STIX/TAXII and no vector/embedding column =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'memory'
  AND column_name ~ '(stix|taxii|embedding|vector|provider|spend|credential)'
\gset
\if :ok
  \echo 'PASS surface: the memory tables carry no forbidden column'
\else
  \echo 'FAIL surface: the memory tables carry a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0033 relational memory checks FAILED'; END $$;
\else
  \echo 'ALL 0033 RELATIONAL MEMORY CHECKS PASSED'
\endif
