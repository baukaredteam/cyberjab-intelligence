-- Synthetic fixtures for the 0021 INSERT/mutable-parent probes (migrator role).
--
-- Run AFTER 0018_pointer_ties_seed.sql and 0020_residual_ties_seed.sql: the
-- tenants, profile revisions, reports, matches, analyses, hypotheses and
-- products used as cross-tenant targets come from there. Fixed UUIDs make the
-- seed idempotent: reruns insert nothing, and the probe script only ever
-- writes inside a transaction it rolls back.
--
-- Four extra analysis parents are needed so every probe is non-vacuous and no
-- unique constraint fires first:
--   A3  tenant A, free analysis + hypothesis (product re-parenting control)
--   A4  tenant A, free analysis (hypothesis INSERT probes and re-parenting)
--   B2  tenant B, free analysis + hypothesis (product cross-tenant negative)
--   B3  tenant B, free analysis (hypothesis cross-tenant negative)
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0018_pointer_ties_seed.sql
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0020_residual_ties_seed.sql
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0021_insert_parent_ties_seed.sql

\set ON_ERROR_STOP on

-- Four more reports; uq_matches_customer_report keeps one match per report.
INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-0000000181a3', '0021-parent-ties-a3'),
  ('00000000-0000-4000-8000-0000000181a4', '0021-parent-ties-a4'),
  ('00000000-0000-4000-8000-0000000181b2', '0021-parent-ties-b2'),
  ('00000000-0000-4000-8000-0000000181b3', '0021-parent-ties-b3')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000182a3', '00000000-0000-4000-8000-0000000181a3',
   1, '0021 parent ties A3', 'synthetic', ARRAY['0021-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('g', 64)),
  ('00000000-0000-4000-8000-0000000182a4', '00000000-0000-4000-8000-0000000181a4',
   1, '0021 parent ties A4', 'synthetic', ARRAY['0021-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('h', 64)),
  ('00000000-0000-4000-8000-0000000182b2', '00000000-0000-4000-8000-0000000181b2',
   1, '0021 parent ties B2', 'synthetic', ARRAY['0021-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('i', 64)),
  ('00000000-0000-4000-8000-0000000182b3', '00000000-0000-4000-8000-0000000181b3',
   1, '0021 parent ties B3', 'synthetic', ARRAY['0021-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('j', 64))
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES
  ('00000000-0000-4000-8000-0000000183a3', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a3'),
  ('00000000-0000-4000-8000-0000000183a4', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a4'),
  ('00000000-0000-4000-8000-0000000183b2', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000181b2'),
  ('00000000-0000-4000-8000-0000000183b3', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000181b3')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000184a3', '00000000-0000-4000-8000-0000000183a3',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000181a3',
   '00000000-0000-4000-8000-0000000182a3', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0021 seed', '[]'::jsonb, repeat('k', 64), 'system'),
  ('00000000-0000-4000-8000-0000000184a4', '00000000-0000-4000-8000-0000000183a4',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000181a4',
   '00000000-0000-4000-8000-0000000182a4', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0021 seed', '[]'::jsonb, repeat('l', 64), 'system'),
  ('00000000-0000-4000-8000-0000000184b2', '00000000-0000-4000-8000-0000000183b2',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000181b2',
   '00000000-0000-4000-8000-0000000182b2', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0021 seed', '[]'::jsonb, repeat('m', 64), 'system'),
  ('00000000-0000-4000-8000-0000000184b3', '00000000-0000-4000-8000-0000000183b3',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000181b3',
   '00000000-0000-4000-8000-0000000182b3', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0021 seed', '[]'::jsonb, repeat('n', 64), 'system')
ON CONFLICT DO NOTHING;

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184a3',
    effective_revision_id = '00000000-0000-4000-8000-0000000184a3'
WHERE id = '00000000-0000-4000-8000-0000000183a3';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184a4',
    effective_revision_id = '00000000-0000-4000-8000-0000000184a4'
WHERE id = '00000000-0000-4000-8000-0000000183a4';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184b2',
    effective_revision_id = '00000000-0000-4000-8000-0000000184b2'
WHERE id = '00000000-0000-4000-8000-0000000183b2';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184b3',
    effective_revision_id = '00000000-0000-4000-8000-0000000184b3'
WHERE id = '00000000-0000-4000-8000-0000000183b3';

INSERT INTO analysis.analyses (
  id, customer_id, report_id, match_revision_id, profile_revision_id, title, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000188a3', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a3', '00000000-0000-4000-8000-0000000184a3',
   '00000000-0000-4000-8000-0000000185a1', '0021 probe A3',
   '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000188a4', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a4', '00000000-0000-4000-8000-0000000184a4',
   '00000000-0000-4000-8000-0000000185a1', '0021 probe A4',
   '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000188b2', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000181b2', '00000000-0000-4000-8000-0000000184b2',
   '00000000-0000-4000-8000-0000000185b1', '0021 probe B2',
   '00000000-0000-4000-8000-0000000195b1'),
  ('00000000-0000-4000-8000-0000000188b3', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000181b3', '00000000-0000-4000-8000-0000000184b3',
   '00000000-0000-4000-8000-0000000185b1', '0021 probe B3',
   '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

-- A3 and B2 stay free of products/revisions: A3 is the same-tenant product
-- re-parenting target, B2 the cross-tenant one. Hypotheses always start NULL.
INSERT INTO analysis.hypotheses (id, analysis_id, customer_id, author_id, status)
VALUES
  ('00000000-0000-4000-8000-0000000189a3', '00000000-0000-4000-8000-0000000188a3',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000195a1',
   'DRAFT'),
  ('00000000-0000-4000-8000-0000000189b2', '00000000-0000-4000-8000-0000000188b2',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000195b1',
   'DRAFT')
ON CONFLICT DO NOTHING;
