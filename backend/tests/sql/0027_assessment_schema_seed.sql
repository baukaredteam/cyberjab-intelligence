-- Synthetic fixtures for the 0027 assessment probes (run as cyberjab_migrator).
--
-- Self-contained: one report revision, its versioned source_ref and two users.
-- The source ref is the only legal target for `assessment.claims.source_ref_id`,
-- so the probe never has to touch a provider or a live feed.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0027_assessment_schema_seed.sql

\set ON_ERROR_STOP on

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000272a1',
   '0027-probe-author@example.test', '0027 probe author'),
  ('00000000-0000-4000-8000-0000000272a2',
   '0027-probe-reviewer@example.test', '0027 probe reviewer')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES ('00000000-0000-4000-8000-0000000271a1', '0027-assessment-source')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000271b1',
  '00000000-0000-4000-8000-0000000271a1',
  1, '0027 assessment synthetic source', 'synthetic',
  ARRAY['0027-synthetic'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
  repeat('7', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.source_refs (
  id, report_revision_id, source_kind, source_key)
VALUES (
  '00000000-0000-4000-8000-0000000271c1',
  '00000000-0000-4000-8000-0000000271b1',
  'synthetic-advisory', '0027-assessment-source')
ON CONFLICT DO NOTHING;

SELECT (count(*) = 1) AS ok
FROM intelligence.source_refs
WHERE id = '00000000-0000-4000-8000-0000000271c1'
  AND report_revision_id = '00000000-0000-4000-8000-0000000271b1'
\gset
\if :ok
  \echo 'PASS seed: versioned source_ref is present'
\else
  \echo 'FAIL seed: versioned source_ref is missing'
  DO $$ BEGIN RAISE EXCEPTION '0027 seed FAILED'; END $$;
\endif
