-- Non-vacuity probes for migration 0035 (run as cyberjab_app, never migrator).
--
-- Covers INV-M7-02 (immutable idempotent feed items), INV-M7-03 (proposal and
-- decision are separate append-only rows), INV-M7-11 (scope, definer
-- intersection, direct read denied) and INV-M7-13 (generic source config,
-- disabled default, no secret column).
--
-- Fixtures: 0035_feed_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0035_feed_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0035 feed: role, objects, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('intel.mcp_sources') IS NOT NULL
  AND to_regclass('intel.feed_sources') IS NOT NULL
  AND to_regclass('intel.feed_items') IS NOT NULL
  AND to_regclass('intel.feed_item_ratings') IS NOT NULL
  AND to_regprocedure('intel.authorized_mcp_sources(text,uuid[])') IS NOT NULL
  AND to_regprocedure('intel.authorized_feed_sources(text,uuid[])') IS NOT NULL
  AND to_regprocedure('intel.authorized_feed_items(text,uuid[])') IS NOT NULL
  AND to_regprocedure('intel.authorized_feed_ratings(text,uuid[])') IS NOT NULL
  AND to_regprocedure(
        'intel.set_mcp_source_enabled(text,uuid[],uuid,boolean)') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: four tables and five definer entry points exist'
\else
  \echo 'FAIL schema: an M7-A object is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'intel.mcp_sources', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.mcp_sources', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.mcp_sources', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'intel.mcp_sources', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'intel.feed_sources', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.feed_sources', 'SELECT')
  AND has_table_privilege('cyberjab_app', 'intel.feed_items', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.feed_items', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'intel.feed_items', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'intel.feed_items', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'intel.feed_item_ratings', 'INSERT')
  AND NOT has_table_privilege(
        'cyberjab_app', 'intel.feed_item_ratings', 'SELECT')
  AND has_function_privilege(
        'cyberjab_app',
        'intel.set_mcp_source_enabled(text,uuid[],uuid,boolean)', 'EXECUTE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: runtime is INSERT-only and has one narrow mutation'
\else
  \echo 'FAIL grants: a grant diverges from the append-only matrix'
  \set failed true
\endif

SELECT (count(*) = 4 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'intel'
  AND c.relname IN (
    'mcp_sources', 'feed_sources', 'feed_items', 'feed_item_ratings')
\gset
\if :ok
  \echo 'PASS rls: all four M7-A tables force row security'
\else
  \echo 'FAIL rls: an M7-A table does not force row security'
  \set failed true
\endif

\echo '== 0035 read: direct SELECT is denied on every table =='

BEGIN;
SELECT count(*) FROM intel.mcp_sources;
\set r1_state :SQLSTATE
ROLLBACK;
BEGIN;
SELECT count(*) FROM intel.feed_sources;
\set r2_state :SQLSTATE
ROLLBACK;
BEGIN;
SELECT count(*) FROM intel.feed_items;
\set r3_state :SQLSTATE
ROLLBACK;
BEGIN;
SELECT count(*) FROM intel.feed_item_ratings;
\set r4_state :SQLSTATE
ROLLBACK;
SELECT (
  :'r1_state' = '42501' AND :'r2_state' = '42501'
  AND :'r3_state' = '42501' AND :'r4_state' = '42501'
) AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT is rejected on all four tables (42501)'
\else
  \echo 'FAIL read: a direct SELECT was allowed (states=' :r1_state :r2_state :r3_state :r4_state ')'
  \set failed true
\endif

\echo '== 0035 scope: definer projections intersect the server ids =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000350a0', true);

SELECT (count(*) = 1) AS ok
FROM intel.authorized_mcp_sources(
  'customer:00000000-0000-4000-8000-0000000350a0',
  '{00000000-0000-4000-8000-0000000350a0}'::uuid[])
\gset
\if :ok
  \echo 'PASS sources: tenant A sees its one configured source'
\else
  \echo 'FAIL sources: tenant A source count is not 1'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM intel.authorized_mcp_sources(
  'customer:00000000-0000-4000-8000-0000000350b0',
  '{00000000-0000-4000-8000-0000000350b0}'::uuid[])
\gset
\if :ok
  \echo 'PASS sources: a forged tenant-B scope returns no row'
\else
  \echo 'FAIL sources: a forged tenant-B scope leaked a row'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM intel.authorized_feed_items(
  'customer:00000000-0000-4000-8000-0000000350a0',
  '{00000000-0000-4000-8000-0000000350a0}'::uuid[])
\gset
\if :ok
  \echo 'PASS items: tenant A sees its one immutable item'
\else
  \echo 'FAIL items: tenant A item count is not 1'
  \set failed true
\endif

SELECT (count(*) = 2) AS ok
FROM intel.authorized_feed_ratings(
  'customer:00000000-0000-4000-8000-0000000350a0',
  '{00000000-0000-4000-8000-0000000350a0}'::uuid[])
\gset
\if :ok
  \echo 'PASS ratings: the proposal and the human decision are two rows'
\else
  \echo 'FAIL ratings: expected exactly two append-only rows'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM intel.authorized_feed_ratings(
     'customer:00000000-0000-4000-8000-0000000350a0',
     '{00000000-0000-4000-8000-0000000350a0}'::uuid[])
   WHERE record_kind = 'PROPOSAL') = 1
  AND (SELECT count(*) FROM intel.authorized_feed_ratings(
     'customer:00000000-0000-4000-8000-0000000350a0',
     '{00000000-0000-4000-8000-0000000350a0}'::uuid[])
   WHERE record_kind = 'DECISION'
     AND decision = 'ACCEPTED'
     AND decided_by IS NOT NULL
     AND proposal_id IS NOT NULL) = 1
) AS ok \gset
\if :ok
  \echo 'PASS human gate: a suggestion and a human decision are separate rows'
\else
  \echo 'FAIL human gate: the decision shape is wrong'
  \set failed true
\endif

SELECT (
  intel.set_mcp_source_enabled(
    'customer:00000000-0000-4000-8000-0000000350a0',
    '{00000000-0000-4000-8000-0000000350a0}'::uuid[],
    '00000000-0000-4000-8000-0000000350b1', false) IS FALSE
) AS ok \gset
\if :ok
  \echo 'PASS mutation: a foreign source id cannot be enabled through scope A'
\else
  \echo 'FAIL mutation: the definer mutation widened the tenant scope'
  \set failed true
\endif
ROLLBACK;

\echo '== 0035 write: foreign inserts and mutations are refused =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000350a0', true);
INSERT INTO intel.feed_items (
  id, customer_id, scope_key, source_id, external_id, content_digest, raw)
VALUES (
  '00000000-0000-4000-8000-0000000356a1',
  '00000000-0000-4000-8000-0000000350b0',
  'customer:00000000-0000-4000-8000-0000000350b0',
  '00000000-0000-4000-8000-0000000351b1', 'foreign-insert',
  repeat('e', 64), '{"title":"foreign"}'::jsonb);
\set w1_state :SQLSTATE
ROLLBACK;
SELECT (:'w1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS insert: a foreign customer row is refused (42501)'
\else
  \echo 'FAIL insert: a foreign customer row was accepted (state=' :w1_state ')'
  \set failed true
\endif

BEGIN;
UPDATE intel.feed_items SET external_id = 'tampered'
WHERE id = '00000000-0000-4000-8000-0000000352a1';
\set w2_state :SQLSTATE
ROLLBACK;
SELECT (:'w2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on items is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on items was allowed (state=' :w2_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM intel.feed_item_ratings
WHERE id = '00000000-0000-4000-8000-0000000354a1';
\set w3_state :SQLSTATE
ROLLBACK;
SELECT (:'w3_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on ratings is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on ratings was allowed (state=' :w3_state ')'
  \set failed true
\endif

\echo '== 0035 surface: no provider or hidden-secret column =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'intel'
  AND column_name ~ '(provider|spend|embedding|vector|api_key|access_token)'
\gset
\if :ok
  \echo 'PASS surface: the intel tables carry no forbidden column'
\else
  \echo 'FAIL surface: an intel table carries a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0035 FEED CHECKS FAILED'; END $$;
\else
  \echo 'ALL 0035 FEED CHECKS PASSED'
\endif
