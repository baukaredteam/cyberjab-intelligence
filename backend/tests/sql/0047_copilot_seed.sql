-- Synthetic fixtures for the 0047 copilot schema probes (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0047_copilot_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000107* so cleanup removes
-- exactly these rows. The probe runs as cyberjab_app inside one transaction
-- that is rolled back; sessions, messages and suggestions are written only
-- through the SECURITY DEFINER functions.

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000107a00', '0047 copilot tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0047-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000107b00', '0047 copilot tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0047-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000107a01', '0047-analyst-a@example.test',
   '0047 analyst A', true),
  ('00000000-0000-4000-8000-000000107a02', '0047-reviewer-a@example.test',
   '0047 reviewer A', true),
  ('00000000-0000-4000-8000-000000107b01', '0047-analyst-b@example.test',
   '0047 analyst B', true)
ON CONFLICT DO NOTHING;

INSERT INTO identity.user_roles (user_id, role_name)
VALUES
  ('00000000-0000-4000-8000-000000107a01', 'ANALYST'),
  ('00000000-0000-4000-8000-000000107a02', 'REVIEWER'),
  ('00000000-0000-4000-8000-000000107b01', 'ANALYST')
ON CONFLICT DO NOTHING;

INSERT INTO identity.customer_access (user_id, customer_id, access_level)
VALUES
  ('00000000-0000-4000-8000-000000107a01', '00000000-0000-4000-8000-000000107a00', 'write'),
  ('00000000-0000-4000-8000-000000107a02', '00000000-0000-4000-8000-000000107a00', 'write'),
  ('00000000-0000-4000-8000-000000107b01', '00000000-0000-4000-8000-000000107b00', 'write')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-000000107101', 'feed:0047-copilot-probe-a'),
  ('00000000-0000-4000-8000-000000107102', 'feed:0047-copilot-probe-b')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-000000107201',
   '00000000-0000-4000-8000-000000107101', 1,
   '0047 copilot report A', 'Synthetic copilot probe report A.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('a', 64)),
  ('00000000-0000-4000-8000-000000107202',
   '00000000-0000-4000-8000-000000107102', 1,
   '0047 copilot report B', 'Synthetic copilot probe report B.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-000000107301',
   '00000000-0000-4000-8000-000000107a00',
   '00000000-0000-4000-8000-000000107101', NULL),
  ('00000000-0000-4000-8000-000000107302',
   '00000000-0000-4000-8000-000000107b00',
   '00000000-0000-4000-8000-000000107102', NULL)
ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF (SELECT count(*) FROM customers.organizations
      WHERE id IN ('00000000-0000-4000-8000-000000107a00',
                   '00000000-0000-4000-8000-000000107b00')) = 2
     AND (SELECT count(*) FROM identity.users
          WHERE id IN ('00000000-0000-4000-8000-000000107a01',
                       '00000000-0000-4000-8000-000000107a02',
                       '00000000-0000-4000-8000-000000107b01')) = 3
     AND (SELECT count(*) FROM intelligence.reports
          WHERE id IN ('00000000-0000-4000-8000-000000107101',
                       '00000000-0000-4000-8000-000000107102')) = 2
     AND (SELECT count(*) FROM intelligence.report_revisions
          WHERE id IN ('00000000-0000-4000-8000-000000107201',
                       '00000000-0000-4000-8000-000000107202')) = 2
     AND (SELECT count(*) FROM relevance.matches
          WHERE id IN ('00000000-0000-4000-8000-000000107301',
                       '00000000-0000-4000-8000-000000107302')) = 2
     AND (SELECT version_num FROM public.alembic_version) IN ('0047', '0048', '0049', '0050', '0051') THEN
    RAISE NOTICE '0047 seed: rows and head are in place';
  ELSE
    RAISE EXCEPTION '0047 seed: fixtures or the 0047 schema are missing';
  END IF;
END
$$;
