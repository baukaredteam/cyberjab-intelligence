-- Non-vacuity probes for migration 0032 (run as cyberjab_app, never migrator).
--
-- Covers INV-M5-08 (bounded scoped FTS, revoked source gone in the same TX),
-- INV-M5-02 (server scope, forced RLS, definer-only reads), INV-M5-01
-- (no denylist term in a result) and INV-M5-14 (no vector/embedding storage).
-- Fixtures: 0032_fts_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0032_fts_probe.sql

\encoding UTF8
\set ON_ERROR_STOP off
\set failed false

\set org_a '0c74040a-7420-54db-81a6-ae82da757b64'
\set org_b '185fbc6c-e185-5672-a63d-87776eb518dd'

\echo '== 0032 scoped FTS: role and schema =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('search.search_documents') IS NOT NULL
  AND to_regclass('search.revocations') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: search.search_documents and search.revocations exist'
\else
  \echo 'FAIL schema: a 0032 relation is missing'
  \set failed true
\endif

\echo '== 0032 grants, forced RLS and append-only surface =='

SELECT (
  has_table_privilege('cyberjab_app', 'search.search_documents', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'search.search_documents', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'search.search_documents', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'search.search_documents', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'search.revocations', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'search.revocations', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'search.revocations', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'search.revocations', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: both 0032 tables are INSERT-only for cyberjab_app'
\else
  \echo 'FAIL grants: a 0032 table is readable or mutable by the app role'
  \set failed true
\endif

SELECT (count(*) = 2 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'search' AND c.relname IN ('search_documents', 'revocations')
\gset
\if :ok
  \echo 'PASS rls: both 0032 tables have ENABLE+FORCE row security'
\else
  \echo 'FAIL rls: a 0032 table does not force row security'
  \set failed true
\endif

BEGIN;
SELECT count(*) FROM search.search_documents;
\set p1_state :SQLSTATE
ROLLBACK;
SELECT (:'p1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on search_documents rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on search_documents allowed (state=' :p1_state ')'
  \set failed true
\endif

BEGIN;
SELECT count(*) FROM search.revocations;
\set p2_state :SQLSTATE
ROLLBACK;
SELECT (:'p2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on revocations rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on revocations allowed (state=' :p2_state ')'
  \set failed true
\endif

BEGIN;
UPDATE search.search_documents SET title = 'mutated';
\set p3_state :SQLSTATE
ROLLBACK;
SELECT (:'p3_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on search_documents rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on search_documents allowed (state=' :p3_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM search.revocations;
\set p4_state :SQLSTATE
ROLLBACK;
SELECT (:'p4_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on revocations rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on revocations allowed (state=' :p4_state ')'
  \set failed true
\endif

\echo '== 0032 generated tsvector, GIN and no vector columns =='

SELECT (
  a.attgenerated = 's'
  AND a.atttypid = 'tsvector'::regtype
) AS ok
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'search'
  AND c.relname = 'search_documents'
  AND a.attname = 'search_vector'
\gset
\if :ok
  \echo 'PASS tsvector: search_vector is GENERATED ALWAYS STORED'
\else
  \echo 'FAIL tsvector: search_vector is not a stored generated tsvector'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM pg_indexes
WHERE schemaname = 'search'
  AND tablename = 'search_documents'
  AND indexdef LIKE '%USING gin%'
  AND indexdef LIKE '%search_vector%'
\gset
\if :ok
  \echo 'PASS gin: a GIN index serves search_vector'
\else
  \echo 'FAIL gin: the GIN index on search_vector is missing'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM information_schema.columns
WHERE table_schema = 'search'
  AND (
    data_type = 'vector'
    OR column_name ~* 'embedding'
    OR (column_name ~* 'vector' AND column_name <> 'search_vector')
  )
\gset
\if :ok
  \echo 'PASS vector: the search schema has no vector or embedding column'
\else
  \echo 'FAIL vector: a vector or embedding column exists'
  \set failed true
\endif

SELECT (count(*) = 2 AND bool_and(p.prosecdef)
        AND bool_and(p.proconfig::text LIKE '%search_path=search, pg_catalog%')) AS ok
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'search'
  AND p.proname IN ('authorized_search', 'authorized_hit_ids')
\gset
\if :ok
  \echo 'PASS definer: both search projections are SECURITY DEFINER with a fixed search_path'
\else
  \echo 'FAIL definer: a search projection is not a hardened definer'
  \set failed true
\endif

\echo '== 0032 scope: the caller sees only the ids it passed =='

SELECT (count(*) = 60) AS ok
FROM search.authorized_search('northwind', ARRAY[:'org_a']::uuid[])
\gset
\if :ok
  \echo 'PASS scope: the Northwind id set returns its 60 synthetic documents'
\else
  \echo 'FAIL scope: the Northwind id set returned an unexpected count'
  \set failed true
\endif

SELECT (count(*) = 5) AS ok
FROM search.authorized_search('northwind', ARRAY[:'org_b']::uuid[])
\gset
\if :ok
  \echo 'PASS scope: the Meridian id set returns only its 5 synthetic documents'
\else
  \echo 'FAIL scope: the Meridian id set returned an unexpected count'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM search.authorized_search('northwind', ARRAY[:'org_a']::uuid[])
WHERE entity_id IN (
  '00000000-0000-4000-8000-000000032061'::uuid,
  '00000000-0000-4000-8000-000000032062'::uuid,
  '00000000-0000-4000-8000-000000032063'::uuid,
  '00000000-0000-4000-8000-000000032064'::uuid,
  '00000000-0000-4000-8000-000000032065'::uuid
)
\gset
\if :ok
  \echo 'PASS cross-scope: no Meridian document leaks into the Northwind result'
\else
  \echo 'FAIL cross-scope: a Meridian document appeared in the Northwind result'
  \set failed true
\endif

\echo '== 0032 exact lineage, Cyrillic and identifier tokens =='

SELECT (
  count(*) = 1
  AND bool_and(entity_id = '00000000-0000-4000-8000-000000032001'::uuid)
  AND bool_and(revision_id = '00000000-0000-4000-8000-000000032101'::uuid)
  AND bool_and(content_digest = repeat('01', 32))
  AND bool_and(source_refs LIKE '%00000000-0000-4000-8000-000000032101%')
) AS ok
FROM search.authorized_search('northwind', ARRAY[:'org_a']::uuid[])
WHERE entity_id = '00000000-0000-4000-8000-000000032001'
\gset
\if :ok
  \echo 'PASS lineage: a hit pins the exact revision, digest and source refs'
\else
  \echo 'FAIL lineage: a hit lost its exact revision, digest or source refs'
  \set failed true
\endif

SELECT (count(*) = 1 AND bool_and(title LIKE '%Кибератака%')) AS ok
FROM search.authorized_search('кибератака', ARRAY[:'org_a']::uuid[])
\gset
\if :ok
  \echo 'PASS cyrillic: the simple-config tsvector matches a Cyrillic word'
\else
  \echo 'FAIL cyrillic: a Cyrillic query did not match its document'
  \set failed true
\endif

SELECT (count(*) = 1 AND bool_and(title LIKE 'CVE-2026-0001%')) AS ok
FROM search.authorized_search('CVE-2026-0001', ARRAY[:'org_a']::uuid[])
\gset
\if :ok
  \echo 'PASS identifier: the simple-config tsvector matches CVE-2026-0001'
\else
  \echo 'FAIL identifier: an identifier-shaped query did not match'
  \set failed true
\endif

\echo '== 0032 revocation is visible in the same transaction =='

BEGIN;
SELECT set_config('app.customer_ids', :'org_a', true);
SELECT (count(*) = 1)::text AS before_revoke
FROM search.authorized_search('northwind', ARRAY[:'org_a']::uuid[])
WHERE entity_id = '00000000-0000-4000-8000-000000032001' \gset
INSERT INTO search.revocations (customer_id, entity_type, entity_id, revision_id)
VALUES (
  :'org_a', 'REPORT',
  '00000000-0000-4000-8000-000000032001',
  '00000000-0000-4000-8000-000000032101');
SELECT (count(*) = 0)::text AS after_revoke
FROM search.authorized_search('northwind', ARRAY[:'org_a']::uuid[])
WHERE entity_id = '00000000-0000-4000-8000-000000032001' \gset
SELECT (count(*) = 0)::text AS after_revoke_resolve
FROM search.authorized_hit_ids(
  ARRAY['00000000-0000-4000-8000-000000032001']::uuid[],
  ARRAY[:'org_a']::uuid[]) \gset
ROLLBACK;
SELECT (
  :'before_revoke' = 'true'
  AND :'after_revoke' = 'true'
  AND :'after_revoke_resolve' = 'true'
) AS ok \gset
\if :ok
  \echo 'PASS revoke: the row is visible before and gone after the revocation in one TX'
\else
  \echo 'FAIL revoke: revocation visibility or the second resolution is wrong'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM search.authorized_hit_ids(
  ARRAY['00000000-0000-4000-8000-000000032001']::uuid[],
  ARRAY[:'org_b']::uuid[])
\gset
\if :ok
  \echo 'PASS resolve: a foreign customer id set resolves no hit'
\else
  \echo 'FAIL resolve: a foreign customer id set resolved a hit'
  \set failed true
\endif

\echo '== 0032 INSERT policy and analyst output hygiene =='

BEGIN;
SELECT set_config('app.customer_ids', :'org_a', true);
INSERT INTO search.search_documents (
  customer_id, entity_type, entity_id, revision_id, content_digest, title, body)
VALUES (
  :'org_b', 'REPORT',
  '00000000-0000-4000-8000-0000000320fe',
  '00000000-0000-4000-8000-0000000321fe',
  repeat('fe', 32), 'foreign insert', 'must be rejected');
\set p5_state :SQLSTATE
ROLLBACK;
SELECT (:'p5_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS insert: a document for another customer is rejected (42501)'
\else
  \echo 'FAIL insert: a cross-customer document was accepted (state=' :p5_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config('app.customer_ids', :'org_a', true);
INSERT INTO search.search_documents (
  customer_id, entity_type, entity_id, revision_id, content_digest, title, body)
VALUES (
  :'org_a', 'REPORT',
  '00000000-0000-4000-8000-0000000320fe',
  '00000000-0000-4000-8000-0000000321fe',
  repeat('fe', 32), 'own insert', 'a scoped insert is allowed');
\set p6_ok :ERROR
ROLLBACK;
SELECT (:'p6_ok' = 'false') AS ok \gset
\if :ok
  \echo 'PASS insert: a document inside the caller scope is accepted'
\else
  \echo 'FAIL insert: a document inside the caller scope was rejected'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM search.authorized_search('northwind', ARRAY[:'org_a']::uuid[])
WHERE title ILIKE ANY (ARRAY[
  '%Threadlinqs%', '%threadlinqs.com%', '%intel.threadlinqs.com%',
  '%tl-creds%', '%Threadlinqs Purple%'])
   OR snippet ILIKE ANY (ARRAY[
  '%Threadlinqs%', '%threadlinqs.com%', '%intel.threadlinqs.com%',
  '%tl-creds%', '%Threadlinqs Purple%'])
\gset
\if :ok
  \echo 'PASS denylist: no result title or snippet contains a denylist term'
\else
  \echo 'FAIL denylist: a result leaked a denylist term'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0032 scoped FTS checks FAILED'; END $$;
\else
  \echo 'ALL 0032 SCOPED FTS CHECKS PASSED'
\endif
