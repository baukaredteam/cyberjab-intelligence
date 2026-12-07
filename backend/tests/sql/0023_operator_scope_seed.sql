-- Synthetic fixtures for the 0023 operator-scope probes (run as cyberjab_migrator).
--
-- The seed proves the trusted migrator path: it inserts one job, one reserved
-- adapter call and one live outbox event without setting app.operator, which is
-- exactly what the migrator FOR ALL policy must allow. The probe then proves
-- the runtime role cannot see or write them without the GUC, and that the
-- downgrade guard sees this open work. Fixed UUIDs make reruns idempotent.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0023_operator_scope_seed.sql

\set ON_ERROR_STOP on

INSERT INTO operations.ingestion_jobs (id, idempotency_key, dedupe_key, status)
VALUES (
  '00000000-0000-4000-8000-0000002301a1',
  '0023-probe-job-1', repeat('a', 64), 'QUEUED')
ON CONFLICT DO NOTHING;

INSERT INTO operations.adapter_calls (
  id, adapter_key, dedupe_key, job_id, status, invoke_count)
VALUES (
  '00000000-0000-4000-8000-0000002302a1', 'mock-v1', repeat('b', 64),
  '00000000-0000-4000-8000-0000002301a1', 'RESERVED', 1)
ON CONFLICT DO NOTHING;

INSERT INTO operations.outbox_events (
  id, job_id, event_type, dedupe_key, payload, status, attempts)
VALUES (
  '00000000-0000-4000-8000-0000002303a1',
  '00000000-0000-4000-8000-0000002301a1', 'INGESTION_RESERVED',
  repeat('c', 64), '{"probe": true}'::jsonb, 'PENDING', 0)
ON CONFLICT DO NOTHING;

SELECT (count(*) = 1) AS ok
FROM operations.ingestion_jobs
WHERE id = '00000000-0000-4000-8000-0000002301a1'
\gset
\if :ok
  \echo 'PASS seed: the migrator inserted and reads a job without app.operator'
\else
  \echo 'FAIL seed: the migrator job row is missing'
  DO $$ BEGIN RAISE EXCEPTION '0023 seed FAILED'; END $$;
\endif

SELECT (count(*) = 1) AS ok
FROM operations.adapter_calls
WHERE id = '00000000-0000-4000-8000-0000002302a1'
  AND status = 'RESERVED'
\gset
\if :ok
  \echo 'PASS seed: the migrator sees the RESERVED adapter call'
\else
  \echo 'FAIL seed: the RESERVED adapter call is missing'
  DO $$ BEGIN RAISE EXCEPTION '0023 seed FAILED'; END $$;
\endif

SELECT (count(*) = 1) AS ok
FROM operations.outbox_events
WHERE id = '00000000-0000-4000-8000-0000002303a1'
  AND status = 'PENDING'
\gset
\if :ok
  \echo 'PASS seed: the migrator sees the PENDING outbox event'
\else
  \echo 'FAIL seed: the PENDING outbox event is missing'
  DO $$ BEGIN RAISE EXCEPTION '0023 seed FAILED'; END $$;
\endif
