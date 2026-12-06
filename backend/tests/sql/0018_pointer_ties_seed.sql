-- Synthetic fixtures for the 0018 pointer-tie probes (run as cyberjab_migrator).
--
-- Fixed UUIDs make the seed idempotent: reruns insert nothing, and the probe
-- script only ever writes inside a transaction it rolls back. No row is ever
-- deleted, because match revisions are immutable for every role.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0018_pointer_ties_seed.sql

\set ON_ERROR_STOP on

-- Tenant A owns two matches (different reports: uq_matches_customer_report).
-- Tenant B owns one match and one revision used as the cross-tenant target.
INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000180a1', '0018 pointer ties tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0018-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000180b1', '0018 pointer ties tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0018-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

-- recompute_all walks every organization and requires a profile; the probe
-- tenants must not break a later recompute/test run.
INSERT INTO customers.profile_revisions (
  id, customer_id, revision_no, content, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000185a1', '00000000-0000-4000-8000-0000000180a1',
   1,
   '{"schema":"organization-context/v1","company":"0018 pointer ties A",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0018-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('p', 64)),
  ('00000000-0000-4000-8000-0000000185b1', '00000000-0000-4000-8000-0000000180b1',
   1,
   '{"schema":"organization-context/v1","company":"0018 pointer ties B",'
   '"sector":"aviation","geo":["Kazakhstan"],'
   '"platforms":["0018-synthetic"],"siem":"qradar"}'::jsonb,
   repeat('q', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-0000000181a1', '0018-pointer-ties-a1'),
  ('00000000-0000-4000-8000-0000000181a2', '0018-pointer-ties-a2'),
  ('00000000-0000-4000-8000-0000000181b1', '0018-pointer-ties-b1')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000182a1', '00000000-0000-4000-8000-0000000181a1',
   1, '0018 pointer ties A1', 'synthetic', ARRAY['0018-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('a', 64)),
  ('00000000-0000-4000-8000-0000000182a2', '00000000-0000-4000-8000-0000000181a2',
   1, '0018 pointer ties A2', 'synthetic', ARRAY['0018-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('b', 64)),
  ('00000000-0000-4000-8000-0000000182b1', '00000000-0000-4000-8000-0000000181b1',
   1, '0018 pointer ties B1', 'synthetic', ARRAY['0018-synthetic'],
   'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], repeat('c', 64))
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id)
VALUES
  ('00000000-0000-4000-8000-0000000183a1', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a1'),
  ('00000000-0000-4000-8000-0000000183a2', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a2'),
  ('00000000-0000-4000-8000-0000000183b1', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000181b1')
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome,
  rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000184a1', '00000000-0000-4000-8000-0000000183a1',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000181a1',
   '00000000-0000-4000-8000-0000000182a1', NULL, 1, 'relevance-v2', 'MATCH',
   'synthetic 0018 seed', '[]'::jsonb, repeat('d', 64), 'system'),
  ('00000000-0000-4000-8000-0000000184a2', '00000000-0000-4000-8000-0000000183a2',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000181a2',
   '00000000-0000-4000-8000-0000000182a2', NULL, 1, 'relevance-v2', 'NO_MATCH',
   'synthetic 0018 seed', '[]'::jsonb, repeat('e', 64), 'system'),
  ('00000000-0000-4000-8000-0000000184b1', '00000000-0000-4000-8000-0000000183b1',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000181b1',
   '00000000-0000-4000-8000-0000000182b1', NULL, 1, 'relevance-v2', 'UNKNOWN',
   'synthetic 0018 seed', '[]'::jsonb, repeat('f', 64), 'system')
ON CONFLICT DO NOTHING;

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184a1',
    effective_revision_id = '00000000-0000-4000-8000-0000000184a1'
WHERE id = '00000000-0000-4000-8000-0000000183a1';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184a2',
    effective_revision_id = '00000000-0000-4000-8000-0000000184a2'
WHERE id = '00000000-0000-4000-8000-0000000183a2';

UPDATE relevance.matches
SET current_revision_id = '00000000-0000-4000-8000-0000000184b1',
    effective_revision_id = '00000000-0000-4000-8000-0000000184b1'
WHERE id = '00000000-0000-4000-8000-0000000183b1';
