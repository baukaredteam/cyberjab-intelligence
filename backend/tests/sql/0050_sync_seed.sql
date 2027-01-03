-- Synthetic fixtures for the 0050 sync-worker probes (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0050_sync_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000150* so cleanup removes
-- exactly these rows. The probe rolls its own writes back, so only the two
-- organizations persist here.

\set ON_ERROR_STOP on

BEGIN;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000150a00', '0050 sync tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0050-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000150b00', '0050 sync tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0050-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF (SELECT version_num FROM public.alembic_version) <> '0051' THEN
    RAISE EXCEPTION '0050 seed: head is not 0050';
  END IF;
  IF (SELECT count(*) FROM customers.organizations
      WHERE id IN ('00000000-0000-4000-8000-000000150a00',
                   '00000000-0000-4000-8000-000000150b00')) <> 2 THEN
    RAISE EXCEPTION '0050 seed: fixtures are missing';
  END IF;
  RAISE NOTICE '0050 seed: two tenants and head 0050 are in place';
END
$$;

COMMIT;
