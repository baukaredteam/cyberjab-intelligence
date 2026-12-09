-- Non-vacuity probes for migration 0031 (run as cyberjab_app, never migrator).
--
-- Covers INV-M5-06 (human-recorded delivery only, append-only, no outbox),
-- INV-M5-07 (DRAFT feedback task, no send path), INV-M5-02 (server-side tenant
-- scope) and INV-M5-11 (SELECT/INSERT only, forced RLS, definer reads, guard).
-- Every write is rolled back.
--
-- Fixtures: 0031_delivery_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0031_delivery_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0031 delivery/feedback: role, tables, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (to_regclass('products.deliveries') IS NOT NULL
        AND to_regclass('products.feedback_tasks') IS NOT NULL) AS ok \gset
\if :ok
  \echo 'PASS schema: products.deliveries and products.feedback_tasks exist'
\else
  \echo 'FAIL schema: a 0031 table is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'products.deliveries', 'SELECT')
  AND has_table_privilege('cyberjab_app', 'products.deliveries', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'products.deliveries', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'products.deliveries', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'products.feedback_tasks', 'SELECT')
  AND has_table_privilege('cyberjab_app', 'products.feedback_tasks', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'products.feedback_tasks', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'products.feedback_tasks', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: both tables are SELECT/INSERT only for cyberjab_app'
\else
  \echo 'FAIL grants: a delivery/feedback grant is wrong'
  \set failed true
\endif

SELECT (bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'products' AND c.relname IN ('deliveries', 'feedback_tasks')
\gset
\if :ok
  \echo 'PASS rls: both tables force row security'
\else
  \echo 'FAIL rls: a 0031 table does not force row security'
  \set failed true
\endif

SELECT (count(*) = 2) AS ok
FROM pg_trigger
WHERE tgname IN (
  'trg_products_deliveries_immutable',
  'trg_products_feedback_tasks_immutable')
  AND NOT tgisinternal
\gset
\if :ok
  \echo 'PASS immutable: both forbid_mutation triggers exist'
\else
  \echo 'FAIL immutable: an immutability trigger is missing'
  \set failed true
\endif

SELECT (count(*) = 2) AS ok
FROM pg_constraint
WHERE conname IN ('uq_deliveries_export', 'uq_feedback_tasks_delivery')
  AND contype = 'u'
\gset
\if :ok
  \echo 'PASS unique: export_id and delivery_id idempotency keys exist'
\else
  \echo 'FAIL unique: an idempotency key is missing'
  \set failed true
\endif

SELECT (
  to_regprocedure('products.authorized_delivery_feed()') IS NOT NULL
  AND to_regprocedure('products.authorized_feedback_feed()') IS NOT NULL
  AND has_function_privilege(
    'cyberjab_app', 'products.authorized_delivery_feed()', 'EXECUTE')
  AND has_function_privilege(
    'cyberjab_app', 'products.authorized_feedback_feed()', 'EXECUTE')
  AND NOT has_function_privilege(
    'public', 'products.authorized_delivery_feed()', 'EXECUTE')
  AND NOT has_function_privilege(
    'public', 'products.authorized_feedback_feed()', 'EXECUTE')
) AS ok \gset
\if :ok
  \echo 'PASS definer: feeds are callable by app, not PUBLIC'
\else
  \echo 'FAIL definer: a delivery/feedback feed is missing or too widely granted'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM pg_constraint
WHERE conname = 'fk_deliveries_export'
  AND confrelid = to_regclass('products.export_artifacts')
\gset
\if :ok
  \echo 'PASS lineage: deliveries.export_id references products.export_artifacts'
\else
  \echo 'FAIL lineage: the export artifact foreign key is missing'
  \set failed true
\endif

SELECT (
  to_regclass('operations.outbox_events') IS NULL
  OR NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE confrelid = to_regclass('operations.outbox_events')
      AND conrelid IN (
        to_regclass('products.deliveries'),
        to_regclass('products.feedback_tasks')))
) AS ok \gset
\if :ok
  \echo 'PASS outbox: no delivery/feedback foreign key points at outbox_events'
\else
  \echo 'FAIL outbox: a 0031 table references operations.outbox_events'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM information_schema.columns
WHERE table_schema = 'products'
  AND table_name IN ('deliveries', 'feedback_tasks')
  AND column_name ~ '(provider|spend|price|currency|token|credential|stix|taxii|score|transport)'
\gset
\if :ok
  \echo 'PASS surface: neither table carries a provider/spend/transport column'
\else
  \echo 'FAIL surface: a 0031 table carries a forbidden column'
  \set failed true
\endif

\echo '== 0031 check constraints =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
INSERT INTO products.deliveries (
  id, customer_id, product_id, revision_id, export_id, actor_id,
  channel_code, occurred_at, note)
VALUES (
  '00000000-0000-4000-8000-0000000310df',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319a2',
  '00000000-0000-4000-8000-000000031ea2',
  '00000000-0000-4000-8000-0000000312a2',
  'AUTOMATIC', now(), 'synthetic');
\set c1_state :SQLSTATE
ROLLBACK;
SELECT (:'c1_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS channel: a non-human channel is rejected (23514)'
\else
  \echo 'FAIL channel: a non-human channel was accepted (state=' :c1_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
INSERT INTO products.deliveries (
  id, customer_id, product_id, revision_id, export_id, actor_id,
  channel_code, occurred_at, note)
VALUES (
  '00000000-0000-4000-8000-0000000310df',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319a2',
  '00000000-0000-4000-8000-000000031ea2',
  '00000000-0000-4000-8000-0000000312a2',
  'HUMAN_RECORDED', now(), repeat('n', 2001));
\set c2_state :SQLSTATE
ROLLBACK;
SELECT (:'c2_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS note: an over-long note is rejected (23514)'
\else
  \echo 'FAIL note: an over-long note was accepted (state=' :c2_state ')'
  \set failed true
\endif

\echo '== 0031 own-scope insert and definer read =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
INSERT INTO products.deliveries (
  id, customer_id, product_id, revision_id, export_id, actor_id,
  channel_code, occurred_at, note)
VALUES (
  '00000000-0000-4000-8000-0000000310df',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319a2',
  '00000000-0000-4000-8000-000000031ea2',
  '00000000-0000-4000-8000-0000000312a2',
  'HUMAN_RECORDED', '2026-12-07 15:00:00+00', 'synthetic own-scope');
\set d_own :ROW_COUNT
INSERT INTO products.feedback_tasks (
  id, customer_id, delivery_id, status, due_at, occurred_at, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000310ff',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310df',
  'DRAFT', '2026-12-07 17:00:00+00', '2026-12-07 15:00:00+00',
  '00000000-0000-4000-8000-0000000312a2');
\set f_own :ROW_COUNT
SELECT count(*) AS n FROM products.deliveries \gset
SELECT count(*) AS feed_n FROM products.authorized_delivery_feed() \gset
SELECT count(*) AS feedback_n FROM products.authorized_feedback_feed() \gset
SELECT count(*) AS foreign_n
FROM products.authorized_delivery_feed()
WHERE customer_id = '00000000-0000-4000-8000-0000000310b1' \gset
ROLLBACK;
SELECT (
  :'d_own' = '1' AND :'f_own' = '1' AND :'n' = '2'
  AND :'feed_n' = '2' AND :'feedback_n' = '2' AND :'foreign_n' = '0'
) AS ok \gset
\if :ok
  \echo 'PASS read: the A scope sees exactly its own deliveries through the definer'
\else
  \echo 'FAIL read: the definer or RLS widened the read'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310b1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
SELECT count(*) AS n FROM products.deliveries \gset
SELECT count(*) AS n2 FROM products.feedback_tasks \gset
ROLLBACK;
SELECT (:'n' = '0' AND :'n2' = '0') AS ok \gset
\if :ok
  \echo 'PASS scope: tenant B does not see tenant-A delivery or feedback'
\else
  \echo 'FAIL scope: a tenant-B read saw tenant-A delivery state'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
INSERT INTO products.feedback_tasks (
  id, customer_id, delivery_id, status, due_at, occurred_at, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000310fe',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310d1',
  'DRAFT', '2026-12-07 17:00:00+00', '2026-12-07 15:00:00+00',
  '00000000-0000-4000-8000-0000000312a2');
\set u1_state :SQLSTATE
ROLLBACK;
SELECT (:'u1_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS recovery: a second feedback task for the same delivery is refused (23505)'
\else
  \echo 'FAIL recovery: a duplicate feedback task was accepted (state=' :u1_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
INSERT INTO products.deliveries (
  id, customer_id, product_id, revision_id, export_id, actor_id,
  channel_code, occurred_at, note)
VALUES (
  '00000000-0000-4000-8000-0000000310df',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319a2',
  '00000000-0000-4000-8000-000000031ea2',
  '00000000-0000-4000-8000-0000000312a2',
  'HUMAN_RECORDED', now(), 'synthetic');
INSERT INTO products.feedback_tasks (
  id, customer_id, delivery_id, status, due_at, occurred_at, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000310ff',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310df',
  'SENT', now() + interval '2 hours', now(),
  '00000000-0000-4000-8000-0000000312a2');
\set u2_state :SQLSTATE
ROLLBACK;
SELECT (:'u2_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS draft-only: a non-DRAFT feedback status is rejected (23514)'
\else
  \echo 'FAIL draft-only: a non-DRAFT status was accepted (state=' :u2_state ')'
  \set failed true
\endif

\echo '== 0031 cross-tenant insert and immutability =='

BEGIN;
SELECT set_config(
  'app.customer_ids',
  '00000000-0000-4000-8000-0000000310a1,00000000-0000-4000-8000-0000000310b1',
  true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
INSERT INTO products.deliveries (
  id, customer_id, product_id, revision_id, export_id, actor_id,
  channel_code, occurred_at, note)
VALUES (
  '00000000-0000-4000-8000-0000000310de',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319a2',
  '00000000-0000-4000-8000-000000031eb1',
  '00000000-0000-4000-8000-0000000312a2',
  'HUMAN_RECORDED', now(), 'cross-tenant');
\set x1_state :SQLSTATE
ROLLBACK;
SELECT (:'x1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS tenant: a tenant-A delivery cannot cite a tenant-B export (42501)'
\else
  \echo 'FAIL tenant: a cross-tenant delivery was accepted (state=' :x1_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310b1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
INSERT INTO products.feedback_tasks (
  id, customer_id, delivery_id, status, due_at, occurred_at, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000310fd',
  '00000000-0000-4000-8000-0000000310b1',
  '00000000-0000-4000-8000-0000000310d1',
  'DRAFT', '2026-12-07 17:00:00+00', '2026-12-07 15:00:00+00',
  '00000000-0000-4000-8000-0000000312a2');
\set x2_state :SQLSTATE
ROLLBACK;
SELECT (:'x2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS tenant: a feedback task cannot cite another tenant delivery (42501)'
\else
  \echo 'FAIL tenant: a cross-tenant feedback task was accepted (state=' :x2_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
UPDATE products.deliveries SET note = 'rewritten'
WHERE id = '00000000-0000-4000-8000-0000000310d1';
\set x3_state :SQLSTATE
ROLLBACK;
SELECT (:'x3_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on a delivery is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on a delivery was allowed (state=' :x3_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000310a1', true);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000312a2', true);
DELETE FROM products.feedback_tasks
WHERE id = '00000000-0000-4000-8000-0000000310f1';
\set x4_state :SQLSTATE
ROLLBACK;
SELECT (:'x4_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on a feedback task is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on a feedback task was allowed (state=' :x4_state ')'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0031 delivery/feedback checks FAILED'; END $$;
\else
  \echo 'ALL 0031 DELIVERY/FEEDBACK CHECKS PASSED'
\endif
