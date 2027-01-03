-- Synthetic fixtures for the 0046 HUNT_REPORT product probes (run as migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0046_hunt_report_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000106* so cleanup removes
-- exactly these rows. Runs and products are written by the probe as
-- cyberjab_app inside one transaction that is rolled back.

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000106a00', '0046 report tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0046-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000106b00', '0046 report tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0046-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000106a01', '0046-analyst-a@example.test',
   '0046 analyst A', true),
  ('00000000-0000-4000-8000-000000106a02', '0046-reviewer-a@example.test',
   '0046 reviewer A', true),
  ('00000000-0000-4000-8000-000000106b01', '0046-analyst-b@example.test',
   '0046 analyst B', true)
ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF (SELECT count(*) FROM customers.organizations
      WHERE id IN ('00000000-0000-4000-8000-000000106a00',
                   '00000000-0000-4000-8000-000000106b00')) = 2
     AND (SELECT count(*) FROM identity.users
          WHERE id IN ('00000000-0000-4000-8000-000000106a01',
                       '00000000-0000-4000-8000-000000106a02',
                       '00000000-0000-4000-8000-000000106b01')) = 3
     AND (SELECT version_num FROM public.alembic_version) IN ('0046', '0047', '0048', '0049', '0050', '0051') THEN
    RAISE NOTICE '0046 seed: rows and head are in place';
  ELSE
    RAISE EXCEPTION '0046 seed: fixtures or the 0046 schema are missing';
  END IF;
END
$$;
