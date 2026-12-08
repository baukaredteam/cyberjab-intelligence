-- Synthetic fixtures for the 0026 self-approval probes (run as cyberjab_migrator).
--
-- Run AFTER 0018_pointer_ties_seed.sql and 0020_residual_ties_seed.sql. This
-- seed adds the three author audit events that make 0185a1/0186a1/0187a1
-- legally approvable, then proves the migrator bypass still works. It never
-- updates or deletes an immutable row.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0026_self_approval_seed.sql

\set ON_ERROR_STOP on

INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id,
  customer_id, correlation_id)
VALUES
  ('00000000-0000-4000-8000-0000000261a1',
   '00000000-0000-4000-8000-0000000195b1', 'PROFILE_IMPORT_COMMIT',
   'profile_revision', '00000000-0000-4000-8000-0000000185a1',
   '00000000-0000-4000-8000-0000000185a1',
   '00000000-0000-4000-8000-0000000180a1', 'fixture-0026'),
  ('00000000-0000-4000-8000-0000000261a2',
   '00000000-0000-4000-8000-0000000195b1', 'PIR_COMMIT',
   'pir_revision', '00000000-0000-4000-8000-0000000186a1',
   '00000000-0000-4000-8000-0000000186a1',
   '00000000-0000-4000-8000-0000000180a1', 'fixture-0026'),
  ('00000000-0000-4000-8000-0000000261a3',
   '00000000-0000-4000-8000-0000000195b1', 'INVENTORY_COMMIT',
   'inventory_revision', '00000000-0000-4000-8000-0000000187a1',
   '00000000-0000-4000-8000-0000000187a1',
   '00000000-0000-4000-8000-0000000180a1', 'fixture-0026')
ON CONFLICT DO NOTHING;

SELECT (count(*) = 3) AS ok
FROM governance.audit_events
WHERE correlation_id = 'fixture-0026'
  AND actor_id = '00000000-0000-4000-8000-0000000195b1'
\gset
\if :ok
  \echo 'PASS seed: three author audit events are present'
\else
  \echo 'FAIL seed: author audit events are missing'
  DO $$ BEGIN RAISE EXCEPTION '0026 seed FAILED'; END $$;
\endif

-- AC5: the trusted migrator path is not constrained by the app policy. The row
-- is rolled back, so no approval history is created by the seed.
BEGIN;
INSERT INTO customers.revision_approvals (
  id, customer_id, entity_type, revision_id, revision_no, content_digest,
  decision, approver_id, rationale, correlation_id)
VALUES (
  '00000000-0000-4000-8000-0000000262a1',
  '00000000-0000-4000-8000-0000000180a1', 'pir',
  '00000000-0000-4000-8000-0000000186a1', 1, repeat('r', 64),
  'APPROVED', '00000000-0000-4000-8000-0000000195b1',
  '0026 migrator bypass', 'fixture-0026-bypass');
\set p5_ok :ERROR
\set p5_count :ROW_COUNT
ROLLBACK;
SELECT (:'p5_ok' = 'false' AND :'p5_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS seed: migrator bypass accepted INSERT 0 1 (rolled back)'
\else
  \echo 'FAIL seed: migrator bypass was refused'
  DO $$ BEGIN RAISE EXCEPTION '0026 seed FAILED'; END $$;
\endif
