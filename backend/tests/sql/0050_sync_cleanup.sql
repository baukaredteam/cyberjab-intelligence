-- Remove the synthetic 0050 sync fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed organizations exist. The
-- deletes are scoped to the fixed 0050 UUID family, never to other rows.
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0050_sync_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE multiagent.sync_client_fanouts
  DISABLE TRIGGER trg_multiagent_sync_client_fanouts_immutable;

DELETE FROM multiagent.sync_client_fanouts
WHERE customer_id IN ('00000000-0000-4000-8000-000000150a00',
                      '00000000-0000-4000-8000-000000150b00');

ALTER TABLE multiagent.sync_client_fanouts
  ENABLE TRIGGER trg_multiagent_sync_client_fanouts_immutable;
COMMIT;

DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000150a00',
             '00000000-0000-4000-8000-000000150b00');

DO $$
BEGIN
  IF (SELECT count(*) FROM multiagent.sync_client_fanouts
      WHERE customer_id IN ('00000000-0000-4000-8000-000000150a00',
                            '00000000-0000-4000-8000-000000150b00')) <> 0
     OR (SELECT count(*) FROM customers.organizations
         WHERE id IN ('00000000-0000-4000-8000-000000150a00',
                      '00000000-0000-4000-8000-000000150b00')) <> 0
     OR (SELECT count(*) FROM pg_trigger t
         JOIN pg_class c ON c.oid = t.tgrelid
         JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'multiagent'
           AND t.tgname LIKE 'trg_multiagent_sync_%_immutable'
           AND t.tgenabled <> 'O') <> 0
     OR (SELECT version_num FROM public.alembic_version) <> '0051' THEN
    RAISE EXCEPTION '0050 cleanup: fixtures, triggers or head are not restored';
  END IF;
  RAISE NOTICE '0050 cleanup: fixtures removed, triggers enabled, head 0050';
END
$$;
