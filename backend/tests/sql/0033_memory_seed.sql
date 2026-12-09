-- Synthetic fixtures for the 0033 relational-memory probes (run as migrator).
--
-- Self-contained tenant A/B chain mirroring 0028 plus four memory rows: two
-- private decisions for tenant A (same exact revision, different epistemic
-- classes), one private decision for tenant B and one explicitly shared claim
-- decision. The probe never commits a write, so these rows are the only
-- persistent state.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0033_memory_seed.sql

\set ON_ERROR_STOP on

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000332a1',
   '0033-probe-author@example.test', '0033 probe author'),
  ('00000000-0000-4000-8000-0000000332a2',
   '0033-probe-reviewer@example.test', '0033 probe reviewer')
ON CONFLICT DO NOTHING;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000330a1', '0033 memory tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0033-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000330b1', '0033 memory tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0033-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO customers.profile_revisions (
  id, customer_id, revision_no, content, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000335a1', '00000000-0000-4000-8000-0000000330a1',
   1,
   '{"schema":"organization-context/v1","company":"0033 memory A",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0033-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('p', 64)),
  ('00000000-0000-4000-8000-0000000335b1', '00000000-0000-4000-8000-0000000330b1',
   1,
   '{"schema":"organization-context/v1","company":"0033 memory B",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0033-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('q', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-0000000331a1', '0033-memory-a1'),
  ('00000000-0000-4000-8000-0000000331b1', '0033-memory-b1')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000331a2', '00000000-0000-4000-8000-0000000331a1',
   1, '0033 memory A1', 'synthetic', ARRAY['0033-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('a', 64)),
  ('00000000-0000-4000-8000-0000000331b2', '00000000-0000-4000-8000-0000000331b1',
   1, '0033 memory B1', 'synthetic', ARRAY['0033-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.source_refs (
  id, report_revision_id, source_kind, source_key)
VALUES (
  '00000000-0000-4000-8000-0000000331c1',
  '00000000-0000-4000-8000-0000000331a2',
  'synthetic-advisory', '0033-memory-a1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES
  ('00000000-0000-4000-8000-0000000333a1', '00000000-0000-4000-8000-0000000330a1',
   '00000000-0000-4000-8000-0000000331a1'),
  ('00000000-0000-4000-8000-0000000333b1', '00000000-0000-4000-8000-0000000330b1',
   '00000000-0000-4000-8000-0000000331b1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000334a1', '00000000-0000-4000-8000-0000000333a1',
   '00000000-0000-4000-8000-0000000330a1', '00000000-0000-4000-8000-0000000331a1',
   '00000000-0000-4000-8000-0000000331a2',
   '00000000-0000-4000-8000-0000000335a1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0033 seed', '[]'::jsonb, repeat('d', 64), 'system'),
  ('00000000-0000-4000-8000-0000000334b1', '00000000-0000-4000-8000-0000000333b1',
   '00000000-0000-4000-8000-0000000330b1', '00000000-0000-4000-8000-0000000331b1',
   '00000000-0000-4000-8000-0000000331b2',
   '00000000-0000-4000-8000-0000000335b1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0033 seed', '[]'::jsonb, repeat('e', 64), 'system')
ON CONFLICT DO NOTHING;

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000334a1',
    effective_revision_id = '00000000-0000-4000-8000-0000000334a1'
WHERE id = '00000000-0000-4000-8000-0000000333a1';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000334b1',
    effective_revision_id = '00000000-0000-4000-8000-0000000334b1'
WHERE id = '00000000-0000-4000-8000-0000000333b1';

INSERT INTO analysis.analyses (
  id, customer_id, report_id, match_revision_id, profile_revision_id,
  title, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000336a1', '00000000-0000-4000-8000-0000000330a1',
   '00000000-0000-4000-8000-0000000331a1', '00000000-0000-4000-8000-0000000334a1',
   '00000000-0000-4000-8000-0000000335a1', '0033 memory A',
   '00000000-0000-4000-8000-0000000332a1'),
  ('00000000-0000-4000-8000-0000000336b1', '00000000-0000-4000-8000-0000000330b1',
   '00000000-0000-4000-8000-0000000331b1', '00000000-0000-4000-8000-0000000334b1',
   '00000000-0000-4000-8000-0000000335b1', '0033 memory B',
   '00000000-0000-4000-8000-0000000332a1')
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-0000000337a1', '00000000-0000-4000-8000-0000000336a1',
   '00000000-0000-4000-8000-0000000330a1', '00000000-0000-4000-8000-0000000332a1',
   'APPROVED', NULL),
  ('00000000-0000-4000-8000-0000000337b1', '00000000-0000-4000-8000-0000000336b1',
   '00000000-0000-4000-8000-0000000330b1', '00000000-0000-4000-8000-0000000332a1',
   'APPROVED', NULL)
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypothesis_revisions (
  id, hypothesis_id, customer_id, revision_no, statement, rationale,
  alternatives, criteria, content_digest, author_id)
VALUES
  ('00000000-0000-4000-8000-0000000338a1', '00000000-0000-4000-8000-0000000337a1',
   '00000000-0000-4000-8000-0000000330a1', 1,
   '0033 memory hypothesis A', 'synthetic rationale', 'none', 'scope',
   repeat('1', 64), '00000000-0000-4000-8000-0000000332a1'),
  ('00000000-0000-4000-8000-0000000338b1', '00000000-0000-4000-8000-0000000337b1',
   '00000000-0000-4000-8000-0000000330b1', 1,
   '0033 memory hypothesis B', 'synthetic rationale', 'none', 'scope',
   repeat('2', 64), '00000000-0000-4000-8000-0000000332a1')
ON CONFLICT DO NOTHING;

UPDATE analysis.hypotheses
SET current_revision_id = CASE id
  WHEN '00000000-0000-4000-8000-0000000337a1'::uuid
    THEN '00000000-0000-4000-8000-0000000338a1'::uuid
  WHEN '00000000-0000-4000-8000-0000000337b1'::uuid
    THEN '00000000-0000-4000-8000-0000000338b1'::uuid
END
WHERE id IN (
  '00000000-0000-4000-8000-0000000337a1',
  '00000000-0000-4000-8000-0000000337b1');

INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-000000033ac1',
  '00000000-0000-4000-8000-000000033ac2',
  1, repeat('c', 64), '0033 shared claim for memory', 'FACT',
  'CURATED', '00000000-0000-4000-8000-0000000331c1', 1,
  '00000000-0000-4000-8000-0000000332a1')
ON CONFLICT DO NOTHING;

INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES
  ('00000000-0000-4000-8000-000000033da1', '00000000-0000-4000-8000-0000000330a1',
   'HYPOTHESIS', '00000000-0000-4000-8000-0000000337a1',
   '00000000-0000-4000-8000-0000000338a1',
   ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338a1","digest":"' || repeat('1', 64) || '"}]')::jsonb,
   'DECISION', 'ACCEPTED', '0033-probe', repeat('a', 64),
   'tenant A decision', 'LOW', 'synthetic probe',
   '2026-12-08T12:00:01Z', '2031-12-08T12:00:01Z'),
  ('00000000-0000-4000-8000-000000033da2', '00000000-0000-4000-8000-0000000330a1',
   'HYPOTHESIS', '00000000-0000-4000-8000-0000000337a1',
   '00000000-0000-4000-8000-0000000338a1',
   ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338a1","digest":"' || repeat('1', 64) || '"}]')::jsonb,
   'OBSERVATION', 'ACCEPTED', '0033-probe', repeat('b', 64),
   'tenant A observation', 'MODERATE', 'synthetic probe',
   '2026-12-08T12:00:02Z', '2031-12-08T12:00:02Z'),
  ('00000000-0000-4000-8000-000000033db1', '00000000-0000-4000-8000-0000000330b1',
   'HYPOTHESIS', '00000000-0000-4000-8000-0000000337b1',
   '00000000-0000-4000-8000-0000000338b1',
   ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-0000000338b1","digest":"' || repeat('2', 64) || '"}]')::jsonb,
   'DECISION', 'ACCEPTED', '0033-probe', repeat('d', 64),
   'tenant B decision', 'LOW', 'synthetic probe',
   '2026-12-08T12:00:03Z', '2031-12-08T12:00:03Z'),
  ('00000000-0000-4000-8000-000000033dc1', NULL,
   'CLAIM', '00000000-0000-4000-8000-000000033ac2',
   '00000000-0000-4000-8000-000000033ac1',
   ('[{"entity":"CLAIM","revisionId":"00000000-0000-4000-8000-000000033ac1","digest":"' || repeat('c', 64) || '"}]')::jsonb,
   'DECISION', 'ACCEPTED', '0033-probe', repeat('c', 64),
   'shared claim decision', 'LOW', 'synthetic probe',
   '2026-12-08T12:00:04Z', '2031-12-08T12:00:04Z')
ON CONFLICT DO NOTHING;

SELECT (
  to_regclass('memory.records') IS NOT NULL
  AND to_regclass('memory.relationships') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS seed: the 0033 memory tables exist'
\else
  \echo 'FAIL seed: a 0033 memory table is missing'
  DO $$ BEGIN RAISE EXCEPTION '0033 seed FAILED'; END $$;
\endif

SELECT (count(*) = 4) AS ok FROM memory.records
WHERE id IN (
  '00000000-0000-4000-8000-000000033da1',
  '00000000-0000-4000-8000-000000033da2',
  '00000000-0000-4000-8000-000000033db1',
  '00000000-0000-4000-8000-000000033dc1')
\gset
\if :ok
  \echo 'PASS seed: four memory rows are present'
\else
  \echo 'FAIL seed: the memory rows are missing'
  DO $$ BEGIN RAISE EXCEPTION '0033 seed FAILED'; END $$;
\endif
