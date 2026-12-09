-- Synthetic fixtures for the 0030 approved-export probes (run as migrator).
--
-- Self-contained tenant A/B chain: users, organizations, profiles, reports,
-- source ref, matches, one approved analysis/hypothesis/revision, an approving
-- review decision, and one product with a head revision per tenant. Tenant B
-- exists only so the probe can attempt a cross-tenant artifact. The probe rolls
-- every write back; this seed is the only persistent state.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0030_approved_export_seed.sql

\set ON_ERROR_STOP on

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000302a1',
   '0030-probe-author@example.test', '0030 probe author'),
  ('00000000-0000-4000-8000-0000000302a2',
   '0030-probe-reviewer@example.test', '0030 probe reviewer')
ON CONFLICT DO NOTHING;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000300a1', '0030 export tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0030-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000300b1', '0030 export tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0030-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO customers.profile_revisions (
  id, customer_id, revision_no, content, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000305a1', '00000000-0000-4000-8000-0000000300a1',
   1,
   '{"schema":"organization-context/v1","company":"0030 export A",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0030-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('p', 64)),
  ('00000000-0000-4000-8000-0000000305b1', '00000000-0000-4000-8000-0000000300b1',
   1,
   '{"schema":"organization-context/v1","company":"0030 export B",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0030-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('q', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-0000000301a1', '0030-export-a1'),
  ('00000000-0000-4000-8000-0000000301b1', '0030-export-b1')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000301a2', '00000000-0000-4000-8000-0000000301a1',
   1, '0030 export A1', 'synthetic', ARRAY['0030-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('a', 64)),
  ('00000000-0000-4000-8000-0000000301b2', '00000000-0000-4000-8000-0000000301b1',
   1, '0030 export B1', 'synthetic', ARRAY['0030-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.source_refs (
  id, report_revision_id, source_kind, source_key)
VALUES (
  '00000000-0000-4000-8000-0000000301c1',
  '00000000-0000-4000-8000-0000000301a2',
  'synthetic-advisory', '0030-export-a1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES
  ('00000000-0000-4000-8000-0000000303a1', '00000000-0000-4000-8000-0000000300a1',
   '00000000-0000-4000-8000-0000000301a1'),
  ('00000000-0000-4000-8000-0000000303b1', '00000000-0000-4000-8000-0000000300b1',
   '00000000-0000-4000-8000-0000000301b1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000304a1', '00000000-0000-4000-8000-0000000303a1',
   '00000000-0000-4000-8000-0000000300a1', '00000000-0000-4000-8000-0000000301a1',
   '00000000-0000-4000-8000-0000000301a2',
   '00000000-0000-4000-8000-0000000305a1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0030 seed', '[]'::jsonb, repeat('d', 64), 'system'),
  ('00000000-0000-4000-8000-0000000304b1', '00000000-0000-4000-8000-0000000303b1',
   '00000000-0000-4000-8000-0000000300b1', '00000000-0000-4000-8000-0000000301b1',
   '00000000-0000-4000-8000-0000000301b2',
   '00000000-0000-4000-8000-0000000305b1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0030 seed', '[]'::jsonb, repeat('e', 64), 'system')
ON CONFLICT DO NOTHING;

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000304a1',
    effective_revision_id = '00000000-0000-4000-8000-0000000304a1'
WHERE id = '00000000-0000-4000-8000-0000000303a1';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000304b1',
    effective_revision_id = '00000000-0000-4000-8000-0000000304b1'
WHERE id = '00000000-0000-4000-8000-0000000303b1';

INSERT INTO analysis.analyses (
  id, customer_id, report_id, match_revision_id, profile_revision_id,
  title, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000306a1', '00000000-0000-4000-8000-0000000300a1',
   '00000000-0000-4000-8000-0000000301a1', '00000000-0000-4000-8000-0000000304a1',
   '00000000-0000-4000-8000-0000000305a1', '0030 export A',
   '00000000-0000-4000-8000-0000000302a1'),
  ('00000000-0000-4000-8000-0000000306b1', '00000000-0000-4000-8000-0000000300b1',
   '00000000-0000-4000-8000-0000000301b1', '00000000-0000-4000-8000-0000000304b1',
   '00000000-0000-4000-8000-0000000305b1', '0030 export B',
   '00000000-0000-4000-8000-0000000302a1')
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-0000000307a1', '00000000-0000-4000-8000-0000000306a1',
   '00000000-0000-4000-8000-0000000300a1', '00000000-0000-4000-8000-0000000302a1',
   'APPROVED', NULL),
  ('00000000-0000-4000-8000-0000000307b1', '00000000-0000-4000-8000-0000000306b1',
   '00000000-0000-4000-8000-0000000300b1', '00000000-0000-4000-8000-0000000302a1',
   'APPROVED', NULL)
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypothesis_revisions (
  id, hypothesis_id, customer_id, revision_no, statement, rationale,
  alternatives, criteria, content_digest, author_id)
VALUES
  ('00000000-0000-4000-8000-0000000308a1', '00000000-0000-4000-8000-0000000307a1',
   '00000000-0000-4000-8000-0000000300a1', 1,
   '0030 export hypothesis A', 'synthetic rationale', 'none', 'scope',
   repeat('1', 64), '00000000-0000-4000-8000-0000000302a1'),
  ('00000000-0000-4000-8000-0000000308b1', '00000000-0000-4000-8000-0000000307b1',
   '00000000-0000-4000-8000-0000000300b1', 1,
   '0030 export hypothesis B', 'synthetic rationale', 'none', 'scope',
   repeat('2', 64), '00000000-0000-4000-8000-0000000302a1')
ON CONFLICT DO NOTHING;

UPDATE analysis.hypotheses
SET current_revision_id = CASE id
  WHEN '00000000-0000-4000-8000-0000000307a1'::uuid
    THEN '00000000-0000-4000-8000-0000000308a1'::uuid
  WHEN '00000000-0000-4000-8000-0000000307b1'::uuid
    THEN '00000000-0000-4000-8000-0000000308b1'::uuid
END
WHERE id IN (
  '00000000-0000-4000-8000-0000000307a1',
  '00000000-0000-4000-8000-0000000307b1');

INSERT INTO review.review_decisions (
  id, hypothesis_id, hypothesis_revision_id, reviewer_id, decision, rationale)
VALUES (
  '00000000-0000-4000-8000-000000030aa1', '00000000-0000-4000-8000-0000000307a1',
  '00000000-0000-4000-8000-0000000308a1', '00000000-0000-4000-8000-0000000302a2',
  'APPROVE', '0030 synthetic approval')
ON CONFLICT DO NOTHING;

INSERT INTO products.products (
  id, customer_id, hypothesis_id, created_by, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-0000000309a1', '00000000-0000-4000-8000-0000000300a1',
   '00000000-0000-4000-8000-0000000307a1', '00000000-0000-4000-8000-0000000302a1',
   NULL),
  ('00000000-0000-4000-8000-0000000309b1', '00000000-0000-4000-8000-0000000300b1',
   '00000000-0000-4000-8000-0000000307b1', '00000000-0000-4000-8000-0000000302a1',
   NULL)
ON CONFLICT DO NOTHING;

INSERT INTO products.product_revisions (
  id, product_id, customer_id, revision_no, title, body, source_refs,
  content_digest, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000309a2', '00000000-0000-4000-8000-0000000309a1',
   '00000000-0000-4000-8000-0000000300a1', 1, '0030 export draft A',
   'Synthetic notification body for the approved export probe.',
   ('[{"entity":"report","revision_id":"00000000-0000-4000-8000-0000000301a2",'
    '"digest":"' || repeat('a', 64) || '"},'
    '{"entity":"profile","revision_id":"00000000-0000-4000-8000-0000000305a1",'
    '"digest":"' || repeat('p', 64) || '"},'
    '{"entity":"match","revision_id":"00000000-0000-4000-8000-0000000304a1",'
    '"digest":"' || repeat('d', 64) || '"},'
    '{"entity":"hypothesis","revision_id":"00000000-0000-4000-8000-0000000308a1",'
    '"digest":"' || repeat('1', 64) || '"}]')::jsonb,
   repeat('c', 64), '00000000-0000-4000-8000-0000000302a1'),
  ('00000000-0000-4000-8000-0000000309b2', '00000000-0000-4000-8000-0000000309b1',
   '00000000-0000-4000-8000-0000000300b1', 1, '0030 export draft B',
   'Synthetic notification body for the tenant-B export probe.',
   ('[{"entity":"report","revision_id":"00000000-0000-4000-8000-0000000301b2",'
    '"digest":"' || repeat('b', 64) || '"},'
    '{"entity":"profile","revision_id":"00000000-0000-4000-8000-0000000305b1",'
    '"digest":"' || repeat('q', 64) || '"},'
    '{"entity":"match","revision_id":"00000000-0000-4000-8000-0000000304b1",'
    '"digest":"' || repeat('e', 64) || '"},'
    '{"entity":"hypothesis","revision_id":"00000000-0000-4000-8000-0000000308b1",'
    '"digest":"' || repeat('2', 64) || '"}]')::jsonb,
   repeat('f', 64), '00000000-0000-4000-8000-0000000302a1')
ON CONFLICT DO NOTHING;

UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-0000000309a2'
WHERE id = '00000000-0000-4000-8000-0000000309a1';

UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-0000000309b2'
WHERE id = '00000000-0000-4000-8000-0000000309b1';

SELECT (to_regclass('products.export_artifacts') IS NOT NULL) AS ok \gset
\if :ok
  \echo 'PASS seed: products.export_artifacts exists'
\else
  \echo 'FAIL seed: products.export_artifacts is missing'
  DO $$ BEGIN RAISE EXCEPTION '0030 seed FAILED'; END $$;
\endif

SELECT (count(*) = 2) AS ok
FROM products.products
WHERE id IN (
  '00000000-0000-4000-8000-0000000309a1',
  '00000000-0000-4000-8000-0000000309b1')
  AND current_revision_id IS NOT NULL
\gset
\if :ok
  \echo 'PASS seed: two head product revisions are present'
\else
  \echo 'FAIL seed: the head product revisions are missing'
  DO $$ BEGIN RAISE EXCEPTION '0030 seed FAILED'; END $$;
\endif
