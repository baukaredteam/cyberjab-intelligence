-- Non-vacuity probes for migration 0030 (run as cyberjab_app, never migrator).
--
-- Covers INV-M5-05 (immutable, digest-bound export of an approved head
-- revision), INV-M5-02 (server-side tenant scope; a foreign row is invisible and
-- a cross-tenant insert is refused), INV-M5-11 (SELECT/INSERT only, forced RLS,
-- definer-only reads, downgrade guard) and AC-01 (no provider/spend columns).
-- Every write is rolled back.
--
-- Fixtures: 0030_approved_export_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0030_approved_export_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0030 approved export: role, table, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (to_regclass('products.export_artifacts') IS NOT NULL) AS ok \gset
\if :ok
  \echo 'PASS schema: products.export_artifacts exists'
\else
  \echo 'FAIL schema: products.export_artifacts is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'products.export_artifacts', 'SELECT')
  AND has_table_privilege('cyberjab_app', 'products.export_artifacts', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'products.export_artifacts', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'products.export_artifacts', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: the artifact table is SELECT/INSERT only for cyberjab_app'
\else
  \echo 'FAIL grants: the artifact table grants are wrong'
  \set failed true
\endif

SELECT (c.relrowsecurity AND c.relforcerowsecurity) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'products' AND c.relname = 'export_artifacts'
\gset
\if :ok
  \echo 'PASS rls: the artifact table forces row security'
\else
  \echo 'FAIL rls: the artifact table does not force row security'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM pg_constraint
WHERE conname = 'uq_export_artifacts_revision_digest_format'
  AND contype = 'u'
  AND pg_get_constraintdef(oid) LIKE '%product_id, revision_id, content_digest, format%'
\gset
\if :ok
  \echo 'PASS unique: (product_id, revision_id, content_digest, format) is unique'
\else
  \echo 'FAIL unique: the digest idempotency key is missing'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM pg_trigger
WHERE tgname = 'trg_products_export_artifacts_immutable'
  AND NOT tgisinternal
\gset
\if :ok
  \echo 'PASS immutable: the forbid_mutation trigger exists'
\else
  \echo 'FAIL immutable: the immutability trigger is missing'
  \set failed true
\endif

SELECT (
  to_regprocedure('products.authorized_export_feed()') IS NOT NULL
  AND has_function_privilege(
    'cyberjab_app', 'products.authorized_export_feed()', 'EXECUTE')
  AND NOT has_function_privilege(
    'public', 'products.authorized_export_feed()', 'EXECUTE')
) AS ok \gset
\if :ok
  \echo 'PASS definer: authorized_export_feed is callable by app, not PUBLIC'
\else
  \echo 'FAIL definer: the import feed is missing or too widely granted'
  \set failed true
\endif

\echo '== 0030 format and digest checks =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000300a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea1',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309a2',
  repeat('c', 64), 'pdf',
  '00000000-0000-4000-8000-0000000302a2', '{}'::jsonb);
\set p1_state :SQLSTATE
ROLLBACK;
SELECT (:'p1_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS format: an unknown export format is rejected (23514)'
\else
  \echo 'FAIL format: an unknown export format was accepted (state=' :p1_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000300a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea2',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309a2',
  'short', 'md',
  '00000000-0000-4000-8000-0000000302a2', '{}'::jsonb);
\set p2_state :SQLSTATE
ROLLBACK;
SELECT (:'p2_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS digest: a non-sha256 digest is rejected (23514)'
\else
  \echo 'FAIL digest: a short digest was accepted (state=' :p2_state ')'
  \set failed true
\endif

\echo '== 0030 own-scope insert, idempotency and definer read =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000300a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea3',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309a2',
  repeat('c', 64), 'md',
  '00000000-0000-4000-8000-0000000302a2',
  '{"schema":"product-export/v1","format":"md","source_refs":[]}'::jsonb);
\set p3_ok :ERROR
\set p3_count :ROW_COUNT
SELECT (:'p3_ok' = 'false' AND :'p3_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS insert: an own-scope artifact is accepted'
\else
  \echo 'FAIL insert: a valid own-scope artifact was refused'
  \set failed true
\endif

INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea4',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309a2',
  repeat('c', 64), 'md',
  '00000000-0000-4000-8000-0000000302a2', '{}'::jsonb);
\set p4_state :SQLSTATE
ROLLBACK;
SELECT (:'p4_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS idempotency: the same digest and format cannot be duplicated (23505)'
\else
  \echo 'FAIL idempotency: a duplicate artifact was accepted (state=' :p4_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000300a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea5',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309a2',
  repeat('c', 64), 'md',
  '00000000-0000-4000-8000-0000000302a2',
  '{"schema":"product-export/v1","format":"md","source_refs":[]}'::jsonb);
\set p5_own :ROW_COUNT
SELECT count(*) AS n FROM products.export_artifacts \gset
SELECT count(*) AS feed_n FROM products.authorized_export_feed() \gset
SELECT count(*) AS foreign_n
FROM products.authorized_export_feed()
WHERE customer_id = '00000000-0000-4000-8000-0000000300b1' \gset
ROLLBACK;
SELECT (
  :'p5_own' = '1' AND :'n' = '1' AND :'feed_n' = '1' AND :'foreign_n' = '0'
) AS ok \gset
\if :ok
  \echo 'PASS read: the A scope sees exactly its own artifact through the definer'
\else
  \echo 'FAIL read: the definer or RLS widened the read'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000300b1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
SELECT count(*) AS n FROM products.export_artifacts \gset
ROLLBACK;
SELECT (:'n' = '0') AS ok \gset
\if :ok
  \echo 'PASS scope: tenant B does not see the tenant-A artifact'
\else
  \echo 'FAIL scope: a tenant-B read saw a tenant-A artifact'
  \set failed true
\endif

\echo '== 0030 cross-tenant insert and immutability =='

BEGIN;
SELECT set_config(
  'app.customer_ids',
  '00000000-0000-4000-8000-0000000300a1,00000000-0000-4000-8000-0000000300b1',
  true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea6',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309b1',
  '00000000-0000-4000-8000-0000000309b2',
  repeat('c', 64), 'md',
  '00000000-0000-4000-8000-0000000302a2', '{}'::jsonb);
\set p6_state :SQLSTATE
ROLLBACK;
SELECT (:'p6_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS tenant: a tenant-A artifact cannot cite a tenant-B product (42501)'
\else
  \echo 'FAIL tenant: a cross-tenant artifact was accepted (state=' :p6_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000300a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea7',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309a2',
  repeat('c', 64), 'md',
  '00000000-0000-4000-8000-0000000302a2',
  '{"schema":"product-export/v1","format":"md","source_refs":[]}'::jsonb);
UPDATE products.export_artifacts SET format = 'json'
WHERE id = '00000000-0000-4000-8000-000000030ea7';
\set p7_state :SQLSTATE
ROLLBACK;
SELECT (:'p7_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on an artifact is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on an artifact was allowed (state=' :p7_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000300a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000302a2', true);
INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES (
  '00000000-0000-4000-8000-000000030ea8',
  '00000000-0000-4000-8000-0000000300a1',
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309a2',
  repeat('c', 64), 'md',
  '00000000-0000-4000-8000-0000000302a2',
  '{"schema":"product-export/v1","format":"md","source_refs":[]}'::jsonb);
DELETE FROM products.export_artifacts
WHERE id = '00000000-0000-4000-8000-000000030ea8';
\set p8_state :SQLSTATE
ROLLBACK;
SELECT (:'p8_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on an artifact is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on an artifact was allowed (state=' :p8_state ')'
  \set failed true
\endif

\echo '== 0030 no provider surface =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'products'
  AND table_name = 'export_artifacts'
  AND column_name ~ '(provider|spend|price|currency|token|credential|stix|taxii|score)'
\gset
\if :ok
  \echo 'PASS surface: the artifact table carries no provider/spend column'
\else
  \echo 'FAIL surface: the artifact table carries a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0030 approved export checks FAILED'; END $$;
\else
  \echo 'ALL 0030 APPROVED EXPORT CHECKS PASSED'
\endif
