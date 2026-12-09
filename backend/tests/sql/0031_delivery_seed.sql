-- Synthetic fixtures for the 0031 delivery/feedback probes (run as migrator).
--
-- Self-contained tenant A/B chain: users, organizations, profiles, reports,
-- source ref, matches, approved analysis/hypothesis/revision, a review
-- decision, one product with a head revision and two immutable export
-- artifacts per tenant, plus one human delivery and its DRAFT feedback task for
-- tenant A. Tenant B exists only so the probe can attempt a cross-tenant write.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0031_delivery_seed.sql

\set ON_ERROR_STOP on

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000312a1',
   '0031-probe-author@example.test', '0031 probe author'),
  ('00000000-0000-4000-8000-0000000312a2',
   '0031-probe-reviewer@example.test', '0031 probe reviewer')
ON CONFLICT DO NOTHING;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000310a1', '0031 delivery tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0031-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000310b1', '0031 delivery tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0031-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO customers.profile_revisions (
  id, customer_id, revision_no, content, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000315a1', '00000000-0000-4000-8000-0000000310a1',
   1,
   '{"schema":"organization-context/v1","company":"0031 delivery A",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0031-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('p', 64)),
  ('00000000-0000-4000-8000-0000000315b1', '00000000-0000-4000-8000-0000000310b1',
   1,
   '{"schema":"organization-context/v1","company":"0031 delivery B",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0031-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('q', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-0000000311a1', '0031-delivery-a1'),
  ('00000000-0000-4000-8000-0000000311b1', '0031-delivery-b1')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000311a2', '00000000-0000-4000-8000-0000000311a1',
   1, '0031 delivery A1', 'synthetic', ARRAY['0031-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('a', 64)),
  ('00000000-0000-4000-8000-0000000311b2', '00000000-0000-4000-8000-0000000311b1',
   1, '0031 delivery B1', 'synthetic', ARRAY['0031-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.source_refs (
  id, report_revision_id, source_kind, source_key)
VALUES (
  '00000000-0000-4000-8000-0000000311c1',
  '00000000-0000-4000-8000-0000000311a2',
  'synthetic-advisory', '0031-delivery-a1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES
  ('00000000-0000-4000-8000-0000000313a1', '00000000-0000-4000-8000-0000000310a1',
   '00000000-0000-4000-8000-0000000311a1'),
  ('00000000-0000-4000-8000-0000000313b1', '00000000-0000-4000-8000-0000000310b1',
   '00000000-0000-4000-8000-0000000311b1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000314a1', '00000000-0000-4000-8000-0000000313a1',
   '00000000-0000-4000-8000-0000000310a1', '00000000-0000-4000-8000-0000000311a1',
   '00000000-0000-4000-8000-0000000311a2',
   '00000000-0000-4000-8000-0000000315a1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0031 seed', '[]'::jsonb, repeat('d', 64), 'system'),
  ('00000000-0000-4000-8000-0000000314b1', '00000000-0000-4000-8000-0000000313b1',
   '00000000-0000-4000-8000-0000000310b1', '00000000-0000-4000-8000-0000000311b1',
   '00000000-0000-4000-8000-0000000311b2',
   '00000000-0000-4000-8000-0000000315b1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0031 seed', '[]'::jsonb, repeat('e', 64), 'system')
ON CONFLICT DO NOTHING;

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000314a1',
    effective_revision_id = '00000000-0000-4000-8000-0000000314a1'
WHERE id = '00000000-0000-4000-8000-0000000313a1';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000314b1',
    effective_revision_id = '00000000-0000-4000-8000-0000000314b1'
WHERE id = '00000000-0000-4000-8000-0000000313b1';

INSERT INTO analysis.analyses (
  id, customer_id, report_id, match_revision_id, profile_revision_id,
  title, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000316a1', '00000000-0000-4000-8000-0000000310a1',
   '00000000-0000-4000-8000-0000000311a1', '00000000-0000-4000-8000-0000000314a1',
   '00000000-0000-4000-8000-0000000315a1', '0031 delivery A',
   '00000000-0000-4000-8000-0000000312a1'),
  ('00000000-0000-4000-8000-0000000316b1', '00000000-0000-4000-8000-0000000310b1',
   '00000000-0000-4000-8000-0000000311b1', '00000000-0000-4000-8000-0000000314b1',
   '00000000-0000-4000-8000-0000000315b1', '0031 delivery B',
   '00000000-0000-4000-8000-0000000312a1')
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-0000000317a1', '00000000-0000-4000-8000-0000000316a1',
   '00000000-0000-4000-8000-0000000310a1', '00000000-0000-4000-8000-0000000312a1',
   'APPROVED', NULL),
  ('00000000-0000-4000-8000-0000000317b1', '00000000-0000-4000-8000-0000000316b1',
   '00000000-0000-4000-8000-0000000310b1', '00000000-0000-4000-8000-0000000312a1',
   'APPROVED', NULL)
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypothesis_revisions (
  id, hypothesis_id, customer_id, revision_no, statement, rationale,
  alternatives, criteria, content_digest, author_id)
VALUES
  ('00000000-0000-4000-8000-0000000318a1', '00000000-0000-4000-8000-0000000317a1',
   '00000000-0000-4000-8000-0000000310a1', 1,
   '0031 delivery hypothesis A', 'synthetic rationale', 'none', 'scope',
   repeat('1', 64), '00000000-0000-4000-8000-0000000312a1'),
  ('00000000-0000-4000-8000-0000000318b1', '00000000-0000-4000-8000-0000000317b1',
   '00000000-0000-4000-8000-0000000310b1', 1,
   '0031 delivery hypothesis B', 'synthetic rationale', 'none', 'scope',
   repeat('2', 64), '00000000-0000-4000-8000-0000000312a1')
ON CONFLICT DO NOTHING;

UPDATE analysis.hypotheses
SET current_revision_id = CASE id
  WHEN '00000000-0000-4000-8000-0000000317a1'::uuid
    THEN '00000000-0000-4000-8000-0000000318a1'::uuid
  WHEN '00000000-0000-4000-8000-0000000317b1'::uuid
    THEN '00000000-0000-4000-8000-0000000318b1'::uuid
END
WHERE id IN (
  '00000000-0000-4000-8000-0000000317a1',
  '00000000-0000-4000-8000-0000000317b1');

INSERT INTO review.review_decisions (
  id, hypothesis_id, hypothesis_revision_id, reviewer_id, decision, rationale)
VALUES (
  '00000000-0000-4000-8000-000000031aa1', '00000000-0000-4000-8000-0000000317a1',
  '00000000-0000-4000-8000-0000000318a1', '00000000-0000-4000-8000-0000000312a2',
  'APPROVE', '0031 synthetic approval')
ON CONFLICT DO NOTHING;

INSERT INTO products.products (
  id, customer_id, hypothesis_id, created_by, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-0000000319a1', '00000000-0000-4000-8000-0000000310a1',
   '00000000-0000-4000-8000-0000000317a1', '00000000-0000-4000-8000-0000000312a1',
   NULL),
  ('00000000-0000-4000-8000-0000000319b1', '00000000-0000-4000-8000-0000000310b1',
   '00000000-0000-4000-8000-0000000317b1', '00000000-0000-4000-8000-0000000312a1',
   NULL)
ON CONFLICT DO NOTHING;

INSERT INTO products.product_revisions (
  id, product_id, customer_id, revision_no, title, body, source_refs,
  content_digest, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000319a2', '00000000-0000-4000-8000-0000000319a1',
   '00000000-0000-4000-8000-0000000310a1', 1, '0031 delivery draft A',
   'Synthetic notification body for the delivery probe.',
   ('[{"entity":"report","revision_id":"00000000-0000-4000-8000-0000000311a2",'
    '"digest":"' || repeat('a', 64) || '"},'
    '{"entity":"profile","revision_id":"00000000-0000-4000-8000-0000000315a1",'
    '"digest":"' || repeat('p', 64) || '"},'
    '{"entity":"match","revision_id":"00000000-0000-4000-8000-0000000314a1",'
    '"digest":"' || repeat('d', 64) || '"},'
    '{"entity":"hypothesis","revision_id":"00000000-0000-4000-8000-0000000318a1",'
    '"digest":"' || repeat('1', 64) || '"}]')::jsonb,
   repeat('c', 64), '00000000-0000-4000-8000-0000000312a1'),
  ('00000000-0000-4000-8000-0000000319b2', '00000000-0000-4000-8000-0000000319b1',
   '00000000-0000-4000-8000-0000000310b1', 1, '0031 delivery draft B',
   'Synthetic notification body for the tenant-B delivery probe.',
   ('[{"entity":"report","revision_id":"00000000-0000-4000-8000-0000000311b2",'
    '"digest":"' || repeat('b', 64) || '"},'
    '{"entity":"profile","revision_id":"00000000-0000-4000-8000-0000000315b1",'
    '"digest":"' || repeat('q', 64) || '"},'
    '{"entity":"match","revision_id":"00000000-0000-4000-8000-0000000314b1",'
    '"digest":"' || repeat('e', 64) || '"},'
    '{"entity":"hypothesis","revision_id":"00000000-0000-4000-8000-0000000318b1",'
    '"digest":"' || repeat('2', 64) || '"}]')::jsonb,
   repeat('f', 64), '00000000-0000-4000-8000-0000000312a1')
ON CONFLICT DO NOTHING;

UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-0000000319a2'
WHERE id = '00000000-0000-4000-8000-0000000319a1';

UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-0000000319b2'
WHERE id = '00000000-0000-4000-8000-0000000319b1';

INSERT INTO products.export_artifacts (
  id, customer_id, product_id, revision_id, content_digest, format,
  actor_id, payload)
VALUES
  ('00000000-0000-4000-8000-000000031ea1',
   '00000000-0000-4000-8000-0000000310a1',
   '00000000-0000-4000-8000-0000000319a1',
   '00000000-0000-4000-8000-0000000319a2',
   repeat('c', 64), 'md', '00000000-0000-4000-8000-0000000312a2',
   '{"schema":"product-export/v1","format":"md","source_refs":[]}'::jsonb),
  ('00000000-0000-4000-8000-000000031ea2',
   '00000000-0000-4000-8000-0000000310a1',
   '00000000-0000-4000-8000-0000000319a1',
   '00000000-0000-4000-8000-0000000319a2',
   repeat('c', 64), 'json', '00000000-0000-4000-8000-0000000312a2',
   '{"schema":"product-export/v1","format":"json","source_refs":[]}'::jsonb),
  ('00000000-0000-4000-8000-000000031eb1',
   '00000000-0000-4000-8000-0000000310b1',
   '00000000-0000-4000-8000-0000000319b1',
   '00000000-0000-4000-8000-0000000319b2',
   repeat('f', 64), 'md', '00000000-0000-4000-8000-0000000312a2',
   '{"schema":"product-export/v1","format":"md","source_refs":[]}'::jsonb)
ON CONFLICT DO NOTHING;

INSERT INTO products.deliveries (
  id, customer_id, product_id, revision_id, export_id, actor_id,
  channel_code, occurred_at, note)
VALUES (
  '00000000-0000-4000-8000-0000000310d1',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000319a1',
  '00000000-0000-4000-8000-0000000319a2',
  '00000000-0000-4000-8000-000000031ea1',
  '00000000-0000-4000-8000-0000000312a2',
  'HUMAN_RECORDED', '2026-12-07 15:00:00+00', 'synthetic delivery')
ON CONFLICT DO NOTHING;

INSERT INTO products.feedback_tasks (
  id, customer_id, delivery_id, status, due_at, occurred_at, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000310f1',
  '00000000-0000-4000-8000-0000000310a1',
  '00000000-0000-4000-8000-0000000310d1',
  'DRAFT', '2026-12-07 17:00:00+00', '2026-12-07 15:00:00+00',
  '00000000-0000-4000-8000-0000000312a2')
ON CONFLICT DO NOTHING;

SELECT (to_regclass('products.deliveries') IS NOT NULL
        AND to_regclass('products.feedback_tasks') IS NOT NULL) AS ok \gset
\if :ok
  \echo 'PASS seed: delivery and feedback tables exist'
\else
  \echo 'FAIL seed: 0031 tables are missing'
  DO $$ BEGIN RAISE EXCEPTION '0031 seed FAILED'; END $$;
\endif

SELECT (count(*) = 1) AS ok
FROM products.deliveries
WHERE id = '00000000-0000-4000-8000-0000000310d1'
  AND channel_code = 'HUMAN_RECORDED'
\gset
\if :ok
  \echo 'PASS seed: one human delivery is present'
\else
  \echo 'FAIL seed: the human delivery is missing'
  DO $$ BEGIN RAISE EXCEPTION '0031 seed FAILED'; END $$;
\endif

SELECT (count(*) = 1) AS ok
FROM products.feedback_tasks
WHERE delivery_id = '00000000-0000-4000-8000-0000000310d1'
  AND status = 'DRAFT'
\gset
\if :ok
  \echo 'PASS seed: one DRAFT feedback task is present'
\else
  \echo 'FAIL seed: the DRAFT feedback task is missing'
  DO $$ BEGIN RAISE EXCEPTION '0031 seed FAILED'; END $$;
\endif
