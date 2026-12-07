-- Synthetic fixtures for the 0022 tenant-move probes (run as cyberjab_migrator).
--
-- Run AFTER 0018_pointer_ties_seed.sql and 0020_residual_ties_seed.sql: the
-- two tenants, their profile revisions, actors, hypotheses and products come
-- from there. This file adds the free parent rows the positive and negative
-- controls need, in its own 022* UUID namespace:
--
--   A / analysis 0228a1  free (hypothesis re-parent target, tenant A)
--   A / analysis 0228a2  + free hypothesis 0229a1 (product re-parent target)
--   B / analysis 0228b1  free (cross-tenant hypothesis move target)
--   B / analysis 0228b2  + free hypothesis 0229b2 (cross-tenant product move)
--
-- Fixed UUIDs make the seed idempotent: reruns insert nothing, and the probe
-- only ever writes inside a transaction it rolls back.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0018_pointer_ties_seed.sql
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0020_residual_ties_seed.sql
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0022_tenant_move_guard_seed.sql

\set ON_ERROR_STOP on

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-0000000221a1', '0022-tenant-move-a1'),
  ('00000000-0000-4000-8000-0000000221a2', '0022-tenant-move-a2'),
  ('00000000-0000-4000-8000-0000000221b1', '0022-tenant-move-b1'),
  ('00000000-0000-4000-8000-0000000221b2', '0022-tenant-move-b2')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000222a1', '00000000-0000-4000-8000-0000000221a1',
   1, '0022 tenant move A1', 'synthetic', ARRAY['0022-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('2', 64)),
  ('00000000-0000-4000-8000-0000000222a2', '00000000-0000-4000-8000-0000000221a2',
   1, '0022 tenant move A2', 'synthetic', ARRAY['0022-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('3', 64)),
  ('00000000-0000-4000-8000-0000000222b1', '00000000-0000-4000-8000-0000000221b1',
   1, '0022 tenant move B1', 'synthetic', ARRAY['0022-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('4', 64)),
  ('00000000-0000-4000-8000-0000000222b2', '00000000-0000-4000-8000-0000000221b2',
   1, '0022 tenant move B2', 'synthetic', ARRAY['0022-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('5', 64))
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES
  ('00000000-0000-4000-8000-0000000223a1', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000221a1'),
  ('00000000-0000-4000-8000-0000000223a2', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000221a2'),
  ('00000000-0000-4000-8000-0000000223b1', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000221b1'),
  ('00000000-0000-4000-8000-0000000223b2', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000221b2')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000224a1', '00000000-0000-4000-8000-0000000223a1',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000221a1',
   '00000000-0000-4000-8000-0000000222a1', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0022 seed', '[]'::jsonb, repeat('6', 64), 'system'),
  ('00000000-0000-4000-8000-0000000224a2', '00000000-0000-4000-8000-0000000223a2',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000221a2',
   '00000000-0000-4000-8000-0000000222a2', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0022 seed', '[]'::jsonb, repeat('7', 64), 'system'),
  ('00000000-0000-4000-8000-0000000224b1', '00000000-0000-4000-8000-0000000223b1',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000221b1',
   '00000000-0000-4000-8000-0000000222b1', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0022 seed', '[]'::jsonb, repeat('8', 64), 'system'),
  ('00000000-0000-4000-8000-0000000224b2', '00000000-0000-4000-8000-0000000223b2',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000221b2',
   '00000000-0000-4000-8000-0000000222b2', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0022 seed', '[]'::jsonb, repeat('9', 64), 'system')
ON CONFLICT DO NOTHING;

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000224a1',
    effective_revision_id = '00000000-0000-4000-8000-0000000224a1'
WHERE id = '00000000-0000-4000-8000-0000000223a1';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000224a2',
    effective_revision_id = '00000000-0000-4000-8000-0000000224a2'
WHERE id = '00000000-0000-4000-8000-0000000223a2';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000224b1',
    effective_revision_id = '00000000-0000-4000-8000-0000000224b1'
WHERE id = '00000000-0000-4000-8000-0000000223b1';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000224b2',
    effective_revision_id = '00000000-0000-4000-8000-0000000224b2'
WHERE id = '00000000-0000-4000-8000-0000000223b2';

INSERT INTO analysis.analyses (
  id, customer_id, report_id, match_revision_id, profile_revision_id, title, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000228a1', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000221a1', '00000000-0000-4000-8000-0000000224a1',
   '00000000-0000-4000-8000-0000000185a1', '0022 probe A free',
   '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000228a2', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000221a2', '00000000-0000-4000-8000-0000000224a2',
   '00000000-0000-4000-8000-0000000185a1', '0022 probe A product target',
   '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000228b1', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000221b1', '00000000-0000-4000-8000-0000000224b1',
   '00000000-0000-4000-8000-0000000185b1', '0022 probe B free',
   '00000000-0000-4000-8000-0000000195b1'),
  ('00000000-0000-4000-8000-0000000228b2', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000221b2', '00000000-0000-4000-8000-0000000224b2',
   '00000000-0000-4000-8000-0000000185b1', '0022 probe B product target',
   '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypotheses (id, analysis_id, customer_id, author_id, status)
VALUES
  ('00000000-0000-4000-8000-0000000229a1', '00000000-0000-4000-8000-0000000228a2',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000195a1',
   'DRAFT'),
  ('00000000-0000-4000-8000-0000000229b2', '00000000-0000-4000-8000-0000000228b2',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000195b1',
   'DRAFT')
ON CONFLICT DO NOTHING;

-- Migrator bypass control: the trusted role must still be able to move a row
-- (fixtures and cleanup depend on it). This runs on the seeded A1 rows and is
-- rolled back, so it changes nothing.
BEGIN;

UPDATE analysis.hypotheses
SET customer_id = '00000000-0000-4000-8000-0000000180b1'
WHERE id = '00000000-0000-4000-8000-0000000189a1';
\set migrator_hypothesis :ROW_COUNT

UPDATE products.products
SET customer_id = '00000000-0000-4000-8000-0000000180b1'
WHERE id = '00000000-0000-4000-8000-000000018ba1';
\set migrator_product :ROW_COUNT

ROLLBACK;

SELECT (:'migrator_hypothesis' = '1' AND :'migrator_product' = '1') AS ok \gset
\if :ok
  \echo 'PASS migrator: customer_id move bypassed the guard (UPDATE 1, rolled back)'
\else
  \echo 'FAIL migrator: customer_id move was blocked or matched no row'
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0022 migrator bypass check FAILED'; END $$;
\endif
