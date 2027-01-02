-- Synthetic fixtures for the 0042 tenant projection probes (run as migrator).
--
-- Four fixed reports cover the M8-F matrix:
--   * 42101 shared: revision 1 belongs to tenant A, revision 2 to tenant B.
--   * 42102 anomaly: revision 1 belongs to tenant B, revision 2 to tenant A.
--   * 42103 legacy: one operator-style revision, no LINKED event, a
--     relevance.matches row for tenant A only.
--   * 42104 foreign: one revision linked to tenant B only.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0042_tenant_report_seed.sql

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000042a00', '0042 projection tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0042-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000042b00', '0042 projection tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0042-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-000000042101', 'feed:0042-probe-shared'),
  ('00000000-0000-4000-8000-000000042102', 'feed:0042-probe-anomaly'),
  ('00000000-0000-4000-8000-000000042103', 'operator:0042-probe-legacy'),
  ('00000000-0000-4000-8000-000000042104', 'feed:0042-probe-foreign')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-000000042201',
   '00000000-0000-4000-8000-000000042101', 1,
   '0042 shared report A', 'Tenant A revision of the shared report.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('a', 64)),
  ('00000000-0000-4000-8000-000000042202',
   '00000000-0000-4000-8000-000000042101', 2,
   '0042 shared report B', 'Tenant B revision of the shared report.',
   ARRAY['synthetic-vpn'], 'exhaustive', ARRAY['aviation'],
   ARRAY['Kazakhstan'], repeat('b', 64)),
  ('00000000-0000-4000-8000-000000042203',
   '00000000-0000-4000-8000-000000042102', 1,
   '0042 anomaly report B', 'Tenant B fetched first.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('d', 64)),
  ('00000000-0000-4000-8000-000000042204',
   '00000000-0000-4000-8000-000000042102', 2,
   '0042 anomaly report A', 'Tenant A fetched second.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('c', 64)),
  ('00000000-0000-4000-8000-000000042205',
   '00000000-0000-4000-8000-000000042103', 1,
   '0042 legacy operator report', 'An operator revision with no LINKED event.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('e', 64)),
  ('00000000-0000-4000-8000-000000042206',
   '00000000-0000-4000-8000-000000042104', 1,
   '0042 foreign report', 'A revision linked to tenant B only.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('f', 64))
ON CONFLICT DO NOTHING;

INSERT INTO intel.feed_report_link_events (
  id, customer_id, scope_key, feed_item_digest, report_id, report_digest, status)
VALUES
  ('00000000-0000-4000-8000-000000042401',
   '00000000-0000-4000-8000-000000042a00',
   'customer:00000000-0000-4000-8000-000000042a00',
   repeat('a', 64), '00000000-0000-4000-8000-000000042101', repeat('a', 64),
   'LINKED'),
  ('00000000-0000-4000-8000-000000042402',
   '00000000-0000-4000-8000-000000042b00',
   'customer:00000000-0000-4000-8000-000000042b00',
   repeat('b', 64), '00000000-0000-4000-8000-000000042101', repeat('b', 64),
   'LINKED'),
  ('00000000-0000-4000-8000-000000042403',
   '00000000-0000-4000-8000-000000042b00',
   'customer:00000000-0000-4000-8000-000000042b00',
   repeat('d', 64), '00000000-0000-4000-8000-000000042102', repeat('d', 64),
   'LINKED'),
  ('00000000-0000-4000-8000-000000042404',
   '00000000-0000-4000-8000-000000042a00',
   'customer:00000000-0000-4000-8000-000000042a00',
   repeat('c', 64), '00000000-0000-4000-8000-000000042102', repeat('c', 64),
   'LINKED'),
  ('00000000-0000-4000-8000-000000042405',
   '00000000-0000-4000-8000-000000042b00',
   'customer:00000000-0000-4000-8000-000000042b00',
   repeat('f', 64), '00000000-0000-4000-8000-000000042104', repeat('f', 64),
   'LINKED')
ON CONFLICT DO NOTHING;

-- The legacy revision keeps the M7 report-level gate: a match row for tenant A
-- and no LINKED event.
INSERT INTO relevance.matches (id, customer_id, report_id, current_revision_id)
VALUES (
  '00000000-0000-4000-8000-000000042301',
  '00000000-0000-4000-8000-000000042a00',
  '00000000-0000-4000-8000-000000042103', NULL)
ON CONFLICT DO NOTHING;

SELECT (
  to_regprocedure('intelligence.authorized_latest_report(uuid)') IS NOT NULL
  AND to_regprocedure(
        'intelligence.authorized_latest_report(uuid,uuid[])') IS NOT NULL
  AND (SELECT count(*) FROM intel.feed_report_link_events
       WHERE report_id = '00000000-0000-4000-8000-000000042103') = 0
  -- 0043, 0044, 0045, 0046 and 0047 are additive to the 0042 projection, so the fixtures stay
  -- valid on either head; extend this list when the next migration lands.
  AND (SELECT version_num FROM public.alembic_version) IN ('0042', '0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')
) AS ok \gset
\if :ok
  \echo '0042 seed: rows, functions and head are in place'
\else
  \echo '0042 seed: fixtures or 0042 schema are missing'
  DO $$ BEGIN RAISE EXCEPTION '0042 seed failed'; END $$;
\endif
