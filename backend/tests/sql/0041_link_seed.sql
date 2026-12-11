-- Synthetic fixtures for the 0041 link probes (run as cyberjab_migrator).
--
-- Tenant A has one minimal feed chain whose item already points at report A,
-- plus one LINKED and one NO_MATCH journal row. Tenant B has its own feed chain
-- and one LINKED journal row, so the probe can prove scope never widens.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0041_link_seed.sql

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000041a00', '0041 link tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0041-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000041b00', '0041 link tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0041-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES ('00000000-0000-4000-8000-0000000411a1', 'feed:0041-probe-report-a')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000412a1',
  '00000000-0000-4000-8000-0000000411a1', 1,
  '0041 synthetic linked report', 'A synthetic report used by the 0041 probe.',
  ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
  repeat('a', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.source_refs (id, report_revision_id, source_kind, source_key)
VALUES (
  '00000000-0000-4000-8000-0000000412b1',
  '00000000-0000-4000-8000-0000000412a1', 'threadlinqs-feed',
  'feed:0041-probe-report-a')
ON CONFLICT DO NOTHING;

INSERT INTO intel.mcp_sources (
  id, customer_id, scope_key, url, auth_mode, auth_secret_ref, tool_allowlist,
  sync_schedule, enabled, source_reliability, status)
VALUES
  ('00000000-0000-4000-8000-0000000410a1',
   '00000000-0000-4000-8000-000000041a00',
   'customer:00000000-0000-4000-8000-000000041a00',
   'https://intel.threadlinqs.com/mcp', 'cimd_oauth',
   'vault://m8c/synthetic/probe-a', ARRAY['list_reports'],
   '*/15 * * * *', true, 'B', 'ACTIVE'),
  ('00000000-0000-4000-8000-0000000410b1',
   '00000000-0000-4000-8000-000000041b00',
   'customer:00000000-0000-4000-8000-000000041b00',
   'https://intel.threadlinqs.com/mcp', 'token_header',
   'vault://m8c/synthetic/probe-b', ARRAY['list_reports'],
   'interval:15m', false, 'D', 'PAUSED')
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_sources (
  id, customer_id, scope_key, mcp_source_id, channel_key, source_reliability,
  status)
VALUES
  ('00000000-0000-4000-8000-0000000411b1',
   '00000000-0000-4000-8000-000000041a00',
   'customer:00000000-0000-4000-8000-000000041a00',
   '00000000-0000-4000-8000-0000000410a1', 'primary', 'B', 'ACTIVE'),
  ('00000000-0000-4000-8000-0000000411c1',
   '00000000-0000-4000-8000-000000041b00',
   'customer:00000000-0000-4000-8000-000000041b00',
   '00000000-0000-4000-8000-0000000410b1', 'primary', 'D', 'PAUSED')
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_items (
  id, customer_id, scope_key, source_id, external_id, content_digest, raw, tlp,
  report_id)
VALUES
  ('00000000-0000-4000-8000-0000000413a1',
   '00000000-0000-4000-8000-000000041a00',
   'customer:00000000-0000-4000-8000-000000041a00',
   '00000000-0000-4000-8000-0000000411b1', '0041-probe-report-a',
   repeat('a', 64), '{"title":"0041 synthetic linked report"}'::jsonb, 'CLEAR',
   '00000000-0000-4000-8000-0000000411a1'),
  ('00000000-0000-4000-8000-0000000413b1',
   '00000000-0000-4000-8000-000000041b00',
   'customer:00000000-0000-4000-8000-000000041b00',
   '00000000-0000-4000-8000-0000000411c1', '0041-probe-report-b',
   repeat('b', 64), '{"title":"0041 synthetic unlinked report B"}'::jsonb,
   'CLEAR', NULL)
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_report_link_events (
  id, customer_id, scope_key, feed_item_digest, report_id, report_digest, status)
VALUES
  ('00000000-0000-4000-8000-0000000414a1',
   '00000000-0000-4000-8000-000000041a00',
   'customer:00000000-0000-4000-8000-000000041a00',
   repeat('a', 64), '00000000-0000-4000-8000-0000000411a1', repeat('a', 64),
   'LINKED'),
  ('00000000-0000-4000-8000-0000000414a2',
   '00000000-0000-4000-8000-000000041a00',
   'customer:00000000-0000-4000-8000-000000041a00',
   repeat('c', 64), NULL, NULL, 'NO_MATCH'),
  ('00000000-0000-4000-8000-0000000414b1',
   '00000000-0000-4000-8000-000000041b00',
   'customer:00000000-0000-4000-8000-000000041b00',
   repeat('b', 64), '00000000-0000-4000-8000-0000000411a1', repeat('a', 64),
   'LINKED')
ON CONFLICT DO NOTHING;

SELECT (
  to_regclass('intel.feed_report_link_events') IS NOT NULL
  AND to_regprocedure('intel.authorized_feed_report_events(text,uuid[])') IS NOT NULL
  AND to_regprocedure(
        'intel.commit_feed_report_revision(uuid,text,text,text,text[],text,text[],text[],text,text)'
      ) IS NOT NULL
) AS ok \gset
\if :ok
  \echo '0041 seed: rows and schema are in place'
\else
  \echo '0041 seed: link schema is missing'
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0041 seed failed'; END $$;
\endif
