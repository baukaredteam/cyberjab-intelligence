-- Synthetic fixtures for the 0035 feed/Admiralty probes (run as migrator).
--
-- Two tenants: A has a source, channel, item, one rule proposal and one human
-- decision; B exists only to prove the scope never widens. The probe never
-- commits a write, so these rows are the only persistent state.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0035_feed_seed.sql

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000350a0', '0035 feed tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0035-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000350b0', '0035 feed tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0035-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000355a1', '0035-author@test.local',
   '0035 author'),
  ('00000000-0000-4000-8000-0000000355a2', '0035-reviewer@test.local',
   '0035 reviewer')
ON CONFLICT DO NOTHING;

INSERT INTO intel.mcp_sources (
  id, customer_id, scope_key, url, auth_mode, auth_secret_ref, tool_allowlist,
  sync_schedule, enabled, source_reliability, status)
VALUES
  ('00000000-0000-4000-8000-0000000350a1',
   '00000000-0000-4000-8000-0000000350a0',
   'customer:00000000-0000-4000-8000-0000000350a0',
   'https://intel.threadlinqs.com/mcp', 'cimd_oauth',
   'vault://m7a/synthetic/probe', ARRAY['list_reports', 'get_report'],
   '*/15 * * * *', true, 'B', 'ACTIVE'),
  ('00000000-0000-4000-8000-0000000350b1',
   '00000000-0000-4000-8000-0000000350b0',
   'customer:00000000-0000-4000-8000-0000000350b0',
   'https://intel.threadlinqs.com/mcp', 'token_header',
   'vault://m7a/synthetic/probe-b', ARRAY['list_reports'],
   'interval:15m', false, 'D', 'PAUSED')
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_sources (
  id, customer_id, scope_key, mcp_source_id, channel_key, source_reliability,
  status)
VALUES
  ('00000000-0000-4000-8000-0000000351a1',
   '00000000-0000-4000-8000-0000000350a0',
   'customer:00000000-0000-4000-8000-0000000350a0',
   '00000000-0000-4000-8000-0000000350a1', 'primary', 'B', 'ACTIVE'),
  ('00000000-0000-4000-8000-0000000351b1',
   '00000000-0000-4000-8000-0000000350b0',
   'customer:00000000-0000-4000-8000-0000000350b0',
   '00000000-0000-4000-8000-0000000350b1', 'primary', 'D', 'PAUSED')
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_items (
  id, customer_id, scope_key, source_id, external_id, content_digest, raw, tlp)
VALUES
  ('00000000-0000-4000-8000-0000000352a1',
   '00000000-0000-4000-8000-0000000350a0',
   'customer:00000000-0000-4000-8000-0000000350a0',
   '00000000-0000-4000-8000-0000000351a1', 'probe-report-a',
   repeat('a', 64),
   ('{"title":"0035 synthetic report","indicators":["198.51.100.10"],'
    '"ttps":["T1071"],"references":["https://example.invalid/0035"]}')::jsonb,
   'CLEAR'),
  ('00000000-0000-4000-8000-0000000352b1',
   '00000000-0000-4000-8000-0000000350b0',
   'customer:00000000-0000-4000-8000-0000000350b0',
   '00000000-0000-4000-8000-0000000351b1', 'probe-report-b',
   repeat('b', 64), '{"title":"0035 synthetic report B"}'::jsonb, 'CLEAR')
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_item_ratings (
  id, customer_id, scope_key, item_id, record_kind, source_reliability,
  credibility, proposed_by, author_id, rationale, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000353a1',
   '00000000-0000-4000-8000-0000000350a0',
   'customer:00000000-0000-4000-8000-0000000350a0',
   '00000000-0000-4000-8000-0000000352a1', 'PROPOSAL', 'B', '2', 'ai',
   '00000000-0000-4000-8000-0000000355a1', '0035 synthetic AI proposal',
   repeat('c', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_item_ratings (
  id, customer_id, scope_key, item_id, record_kind, proposal_id,
  source_reliability, credibility, proposed_by, author_id, decided_by,
  decision, rationale, content_digest)
VALUES
  ('00000000-0000-4000-8000-0000000354a1',
   '00000000-0000-4000-8000-0000000350a0',
   'customer:00000000-0000-4000-8000-0000000350a0',
   '00000000-0000-4000-8000-0000000352a1', 'DECISION',
   '00000000-0000-4000-8000-0000000353a1', 'B', '2', 'ai',
   '00000000-0000-4000-8000-0000000355a1',
   '00000000-0000-4000-8000-0000000355a2', 'ACCEPTED',
   '0035 synthetic human decision', repeat('d', 64))
ON CONFLICT DO NOTHING;

SELECT (
  to_regclass('intel.mcp_sources') IS NOT NULL
  AND to_regclass('intel.feed_sources') IS NOT NULL
  AND to_regclass('intel.feed_items') IS NOT NULL
  AND to_regclass('intel.feed_item_ratings') IS NOT NULL
) AS ok \gset
\if :ok
  \echo '0035 seed: rows and schema are in place'
\else
  \echo '0035 seed: intel schema is missing'
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0035 seed failed'; END $$;
\endif
