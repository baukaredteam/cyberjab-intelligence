-- Synthetic fixtures for the 0044 hunt-hypothesis probes (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0044_hunt_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000104* so cleanup can remove
-- exactly these rows. Report revisions and match rows are seeded here; the
-- hypothesis, its evidence and feedback are written by the probe through the
-- SECURITY DEFINER functions, so the probe exercises the real write path.

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000104a00', '0044 hunt tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0044-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000104b00', '0044 hunt tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0044-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000104a01', '0044-reviewer-a@example.test',
   '0044 reviewer A', true),
  ('00000000-0000-4000-8000-000000104b01', '0044-reviewer-b@example.test',
   '0044 reviewer B', true)
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-000000104101', 'feed:0044-hunt-probe-a'),
  ('00000000-0000-4000-8000-000000104102', 'feed:0044-hunt-probe-b')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-000000104201',
   '00000000-0000-4000-8000-000000104101', 1,
   '0044 hunt report A', 'Synthetic sentence used as a verbatim hunt evidence quote.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('a', 64)),
  ('00000000-0000-4000-8000-000000104202',
   '00000000-0000-4000-8000-000000104102', 1,
   '0044 hunt report B', 'Synthetic sentence used as a verbatim hunt evidence quote.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-000000104301',
   '00000000-0000-4000-8000-000000104a00',
   '00000000-0000-4000-8000-000000104101', NULL),
  ('00000000-0000-4000-8000-000000104302',
   '00000000-0000-4000-8000-000000104b00',
   '00000000-0000-4000-8000-000000104102', NULL)
ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF (SELECT count(*) FROM customers.organizations
      WHERE id IN ('00000000-0000-4000-8000-000000104a00',
                   '00000000-0000-4000-8000-000000104b00')) = 2
     AND (SELECT count(*) FROM identity.users
          WHERE id IN ('00000000-0000-4000-8000-000000104a01',
                       '00000000-0000-4000-8000-000000104b01')) = 2
     AND (SELECT count(*) FROM intelligence.reports
          WHERE id IN ('00000000-0000-4000-8000-000000104101',
                       '00000000-0000-4000-8000-000000104102')) = 2
     AND (SELECT count(*) FROM intelligence.report_revisions
          WHERE id IN ('00000000-0000-4000-8000-000000104201',
                       '00000000-0000-4000-8000-000000104202')) = 2
     AND (SELECT count(*) FROM relevance.matches
          WHERE id IN ('00000000-0000-4000-8000-000000104301',
                       '00000000-0000-4000-8000-000000104302')) = 2
     AND (SELECT version_num FROM public.alembic_version) IN ('0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051') THEN
    RAISE NOTICE '0044 seed: rows and head are in place';
  ELSE
    RAISE EXCEPTION '0044 seed: fixtures or the 0044 schema are missing';
  END IF;
END
$$;
