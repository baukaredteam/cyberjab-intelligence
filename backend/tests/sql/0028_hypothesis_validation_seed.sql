-- Synthetic fixtures for the 0028 hypothesis validation probes (run as migrator).
--
-- Self-contained tenant A/B chain: organizations, profiles, reports, source
-- ref, matches, one analysis/hypothesis/revision per tenant, an approving review
-- decision for tenant A, one shared assessment claim and one reviewed
-- observation. The probe only ever writes inside a transaction it rolls back,
-- so the seed rows are the only persistent state.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0028_hypothesis_validation_seed.sql

\set ON_ERROR_STOP on

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000282a1',
   '0028-probe-author@example.test', '0028 probe author'),
  ('00000000-0000-4000-8000-0000000282a2',
   '0028-probe-reviewer@example.test', '0028 probe reviewer')
ON CONFLICT DO NOTHING;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000280a1', '0028 validation tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0028-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000280b1', '0028 validation tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0028-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO customers.profile_revisions (
  id, customer_id, revision_no, content, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000285a1', '00000000-0000-4000-8000-0000000280a1',
   1,
   '{"schema":"organization-context/v1","company":"0028 validation A",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0028-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('p', 64)),
  ('00000000-0000-4000-8000-0000000285b1', '00000000-0000-4000-8000-0000000280b1',
   1,
   '{"schema":"organization-context/v1","company":"0028 validation B",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0028-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('q', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-0000000281a1', '0028-validation-a1'),
  ('00000000-0000-4000-8000-0000000281b1', '0028-validation-b1')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000281a2', '00000000-0000-4000-8000-0000000281a1',
   1, '0028 validation A1', 'synthetic', ARRAY['0028-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('a', 64)),
  ('00000000-0000-4000-8000-0000000281b2', '00000000-0000-4000-8000-0000000281b1',
   1, '0028 validation B1', 'synthetic', ARRAY['0028-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.source_refs (
  id, report_revision_id, source_kind, source_key)
VALUES (
  '00000000-0000-4000-8000-0000000281c1',
  '00000000-0000-4000-8000-0000000281a2',
  'synthetic-advisory', '0028-validation-a1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES
  ('00000000-0000-4000-8000-0000000283a1', '00000000-0000-4000-8000-0000000280a1',
   '00000000-0000-4000-8000-0000000281a1'),
  ('00000000-0000-4000-8000-0000000283b1', '00000000-0000-4000-8000-0000000280b1',
   '00000000-0000-4000-8000-0000000281b1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000284a1', '00000000-0000-4000-8000-0000000283a1',
   '00000000-0000-4000-8000-0000000280a1', '00000000-0000-4000-8000-0000000281a1',
   '00000000-0000-4000-8000-0000000281a2',
   '00000000-0000-4000-8000-0000000285a1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0028 seed', '[]'::jsonb, repeat('d', 64), 'system'),
  ('00000000-0000-4000-8000-0000000284b1', '00000000-0000-4000-8000-0000000283b1',
   '00000000-0000-4000-8000-0000000280b1', '00000000-0000-4000-8000-0000000281b1',
   '00000000-0000-4000-8000-0000000281b2',
   '00000000-0000-4000-8000-0000000285b1', 1, 'relevance-v2', 'MATCH',
   'synthetic 0028 seed', '[]'::jsonb, repeat('e', 64), 'system')
ON CONFLICT DO NOTHING;

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000284a1',
    effective_revision_id = '00000000-0000-4000-8000-0000000284a1'
WHERE id = '00000000-0000-4000-8000-0000000283a1';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000284b1',
    effective_revision_id = '00000000-0000-4000-8000-0000000284b1'
WHERE id = '00000000-0000-4000-8000-0000000283b1';

INSERT INTO analysis.analyses (
  id, customer_id, report_id, match_revision_id, profile_revision_id,
  title, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000286a1', '00000000-0000-4000-8000-0000000280a1',
   '00000000-0000-4000-8000-0000000281a1', '00000000-0000-4000-8000-0000000284a1',
   '00000000-0000-4000-8000-0000000285a1', '0028 validation A',
   '00000000-0000-4000-8000-0000000282a1'),
  ('00000000-0000-4000-8000-0000000286b1', '00000000-0000-4000-8000-0000000280b1',
   '00000000-0000-4000-8000-0000000281b1', '00000000-0000-4000-8000-0000000284b1',
   '00000000-0000-4000-8000-0000000285b1', '0028 validation B',
   '00000000-0000-4000-8000-0000000282a1')
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypotheses (
  id, analysis_id, customer_id, author_id, status, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-0000000287a1', '00000000-0000-4000-8000-0000000286a1',
   '00000000-0000-4000-8000-0000000280a1', '00000000-0000-4000-8000-0000000282a1',
   'APPROVED', NULL),
  ('00000000-0000-4000-8000-0000000287b1', '00000000-0000-4000-8000-0000000286b1',
   '00000000-0000-4000-8000-0000000280b1', '00000000-0000-4000-8000-0000000282a1',
   'APPROVED', NULL)
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypothesis_revisions (
  id, hypothesis_id, customer_id, revision_no, statement, rationale,
  alternatives, criteria, content_digest, author_id)
VALUES
  ('00000000-0000-4000-8000-0000000288a1', '00000000-0000-4000-8000-0000000287a1',
   '00000000-0000-4000-8000-0000000280a1', 1,
   '0028 validation hypothesis A', 'synthetic rationale', 'none', 'scope',
   repeat('1', 64), '00000000-0000-4000-8000-0000000282a1'),
  ('00000000-0000-4000-8000-0000000288b1', '00000000-0000-4000-8000-0000000287b1',
   '00000000-0000-4000-8000-0000000280b1', 1,
   '0028 validation hypothesis B', 'synthetic rationale', 'none', 'scope',
   repeat('2', 64), '00000000-0000-4000-8000-0000000282a1')
ON CONFLICT DO NOTHING;

UPDATE analysis.hypotheses
SET current_revision_id = CASE id
  WHEN '00000000-0000-4000-8000-0000000287a1'::uuid
    THEN '00000000-0000-4000-8000-0000000288a1'::uuid
  WHEN '00000000-0000-4000-8000-0000000287b1'::uuid
    THEN '00000000-0000-4000-8000-0000000288b1'::uuid
END
WHERE id IN (
  '00000000-0000-4000-8000-0000000287a1',
  '00000000-0000-4000-8000-0000000287b1');

INSERT INTO review.review_decisions (
  id, hypothesis_id, hypothesis_revision_id, reviewer_id, decision, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000289a1', '00000000-0000-4000-8000-0000000287a1',
  '00000000-0000-4000-8000-0000000288a1', '00000000-0000-4000-8000-0000000282a2',
  'APPROVE', '0028 synthetic approval')
ON CONFLICT DO NOTHING;

INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-000000028ac1', '00000000-0000-4000-8000-000000028ac2',
  1, repeat('c', 64), '0028 shared claim for observation links', 'FACT',
  'CURATED', '00000000-0000-4000-8000-0000000281c1', 1,
  '00000000-0000-4000-8000-0000000282a1')
ON CONFLICT DO NOTHING;

INSERT INTO analysis.observations (
  id, hypothesis_revision_id, customer_id, claim_id, scope, period_start,
  period_end, method, result, verifier_id)
VALUES (
  '00000000-0000-4000-8000-000000028ba1', '00000000-0000-4000-8000-0000000288a1',
  '00000000-0000-4000-8000-0000000280a1', '00000000-0000-4000-8000-000000028ac1',
  'tenant A endpoint fleet', DATE '2026-11-01', DATE '2026-11-30',
  'synthetic log review', 'OBSERVED',
  '00000000-0000-4000-8000-0000000282a1')
ON CONFLICT DO NOTHING;

SELECT (
  to_regclass('analysis.observations') IS NOT NULL
  AND to_regclass('analysis.validation_outcomes') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS seed: the 0028 tables exist'
\else
  \echo 'FAIL seed: a 0028 table is missing'
  DO $$ BEGIN RAISE EXCEPTION '0028 seed FAILED'; END $$;
\endif

SELECT (count(*) = 2) AS ok
FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000287a1',
  '00000000-0000-4000-8000-0000000287b1')
  AND status = 'APPROVED'
\gset
\if :ok
  \echo 'PASS seed: two approved hypotheses are present'
\else
  \echo 'FAIL seed: the approved hypotheses are missing'
  DO $$ BEGIN RAISE EXCEPTION '0028 seed FAILED'; END $$;
\endif
