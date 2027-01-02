-- Synthetic fixtures for the 0051 retention probes (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0051_retention_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000160* so cleanup removes
-- exactly these rows. The probe's own writes roll back; this seed persists two
-- tenants, four uploads (two expired, two live) and four memory records (a
-- private pair per tenant, one shared, one expired) for the read-scope checks.

\set ON_ERROR_STOP on

BEGIN;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000160a00', '0051 retention tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0051-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000160b00', '0051 retention tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0051-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000160a01', '0051-analyst-a@example.test',
   '0051 analyst A', true),
  ('00000000-0000-4000-8000-000000160b01', '0051-analyst-b@example.test',
   '0051 analyst B', true)
ON CONFLICT DO NOTHING;

INSERT INTO identity.user_roles (user_id, role_name)
VALUES
  ('00000000-0000-4000-8000-000000160a01', 'ANALYST'),
  ('00000000-0000-4000-8000-000000160b01', 'ANALYST')
ON CONFLICT DO NOTHING;

INSERT INTO identity.customer_access (user_id, customer_id, access_level)
VALUES
  ('00000000-0000-4000-8000-000000160a01',
   '00000000-0000-4000-8000-000000160a00', 'write'),
  ('00000000-0000-4000-8000-000000160b01',
   '00000000-0000-4000-8000-000000160b00', 'write')
ON CONFLICT DO NOTHING;

INSERT INTO onboarding.chat_threads (id, customer_id, title, scope_key, created_by)
VALUES
  ('00000000-0000-4000-8000-000000160a11',
   '00000000-0000-4000-8000-000000160a00', '0051 thread A', '0051-scope-a',
   '00000000-0000-4000-8000-000000160a01'),
  ('00000000-0000-4000-8000-000000160b11',
   '00000000-0000-4000-8000-000000160b00', '0051 thread B', '0051-scope-b',
   '00000000-0000-4000-8000-000000160b01')
ON CONFLICT DO NOTHING;

INSERT INTO onboarding.chat_messages (
  id, customer_id, thread_id, role, content, created_by)
VALUES
  ('00000000-0000-4000-8000-000000160a21',
   '00000000-0000-4000-8000-000000160a00',
   '00000000-0000-4000-8000-000000160a11', 'user', '0051 message A1',
   '00000000-0000-4000-8000-000000160a01'),
  ('00000000-0000-4000-8000-000000160a22',
   '00000000-0000-4000-8000-000000160a00',
   '00000000-0000-4000-8000-000000160a11', 'user', '0051 message A2',
   '00000000-0000-4000-8000-000000160a01'),
  ('00000000-0000-4000-8000-000000160b21',
   '00000000-0000-4000-8000-000000160b00',
   '00000000-0000-4000-8000-000000160b11', 'user', '0051 message B1',
   '00000000-0000-4000-8000-000000160b01'),
  ('00000000-0000-4000-8000-000000160b22',
   '00000000-0000-4000-8000-000000160b00',
   '00000000-0000-4000-8000-000000160b11', 'user', '0051 message B2',
   '00000000-0000-4000-8000-000000160b01')
ON CONFLICT DO NOTHING;

-- Two expired uploads (retention_until in the past) and two live ones. The
-- expired pair is what cleanup_expired_payloads() must redact in place.
INSERT INTO onboarding.uploaded_files (
  id, customer_id, thread_id, message_id, filename, content_type, size_bytes,
  digest, storage_ref, payload, created_by, retention_until)
VALUES
  ('00000000-0000-4000-8000-000000160a31',
   '00000000-0000-4000-8000-000000160a00',
   '00000000-0000-4000-8000-000000160a11',
   '00000000-0000-4000-8000-000000160a21', 'expired-a.log', 'text/plain', 16,
   repeat('a', 64), 'onboarding://a/expired', decode(repeat('ab', 16), 'hex'),
   '00000000-0000-4000-8000-000000160a01', now() - interval '1 day'),
  ('00000000-0000-4000-8000-000000160a32',
   '00000000-0000-4000-8000-000000160a00',
   '00000000-0000-4000-8000-000000160a11',
   '00000000-0000-4000-8000-000000160a22', 'live-a.log', 'text/plain', 16,
   repeat('b', 64), 'onboarding://a/live', decode(repeat('cd', 16), 'hex'),
   '00000000-0000-4000-8000-000000160a01', now() + interval '100 days'),
  ('00000000-0000-4000-8000-000000160b31',
   '00000000-0000-4000-8000-000000160b00',
   '00000000-0000-4000-8000-000000160b11',
   '00000000-0000-4000-8000-000000160b21', 'expired-b.log', 'text/plain', 16,
   repeat('c', 64), 'onboarding://b/expired', decode(repeat('ef', 16), 'hex'),
   '00000000-0000-4000-8000-000000160b01', now() - interval '1 day'),
  ('00000000-0000-4000-8000-000000160b32',
   '00000000-0000-4000-8000-000000160b00',
   '00000000-0000-4000-8000-000000160b11',
   '00000000-0000-4000-8000-000000160b22', 'live-b.log', 'text/plain', 16,
   repeat('d', 64), 'onboarding://b/live', decode(repeat('12', 16), 'hex'),
   '00000000-0000-4000-8000-000000160b01', now() + interval '100 days')
ON CONFLICT DO NOTHING;

-- Memory records are seeded with the entity trigger disabled: the synthetic
-- entity ids are not real analysis revisions, which is irrelevant to the read
-- scope and retention filter this migration changes.
ALTER TABLE memory.records DISABLE TRIGGER trg_memory_records_entity;
INSERT INTO memory.records (
  id, customer_id, entity_type, entity_id, revision_id, source_refs,
  epistemic_class, status, scope_key, content_digest, statement, uncertainty,
  rationale, occurred_at, retention_until)
VALUES
  ('00000000-0000-4000-8000-000000160a41',
   '00000000-0000-4000-8000-000000160a00', 'HYPOTHESIS',
   '00000000-0000-4000-8000-000000160a51',
   '00000000-0000-4000-8000-000000160a52',
   ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-000000160a52","digest":"' || repeat('d', 64) || '"}]')::jsonb,
   'OBSERVATION', 'ACCEPTED', 'm15-05b-scope', repeat('d', 64),
   '0051 private memory A', 'LOW', '0051 synthetic', now(),
   now() + interval '5 years'),
  ('00000000-0000-4000-8000-000000160b41',
   '00000000-0000-4000-8000-000000160b00', 'HYPOTHESIS',
   '00000000-0000-4000-8000-000000160b51',
   '00000000-0000-4000-8000-000000160b52',
   ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-000000160b52","digest":"' || repeat('e', 64) || '"}]')::jsonb,
   'OBSERVATION', 'ACCEPTED', 'm15-05b-scope', repeat('e', 64),
   '0051 private memory B', 'LOW', '0051 synthetic', now(),
   now() + interval '5 years'),
  ('00000000-0000-4000-8000-000000160c41',
   NULL, 'CLAIM',
   '00000000-0000-4000-8000-000000160c51',
   '00000000-0000-4000-8000-000000160c52',
   ('[{"entity":"CLAIM","revisionId":"00000000-0000-4000-8000-000000160c52","digest":"' || repeat('f', 64) || '"}]')::jsonb,
   'SOURCE_ASSERTION', 'ACCEPTED', 'm15-05b-scope', repeat('f', 64),
   '0051 shared memory', 'LOW', '0051 synthetic', now(),
   now() + interval '5 years'),
  ('00000000-0000-4000-8000-000000160a42',
   '00000000-0000-4000-8000-000000160a00', 'HYPOTHESIS',
   '00000000-0000-4000-8000-000000160a53',
   '00000000-0000-4000-8000-000000160a54',
   ('[{"entity":"HYPOTHESIS","revisionId":"00000000-0000-4000-8000-000000160a54","digest":"' || repeat('1', 64) || '"}]')::jsonb,
   'DECISION', 'ACCEPTED', 'm15-05b-scope', repeat('1', 64),
   '0051 expired memory A', 'LOW', '0051 synthetic', now() - interval '10 years',
   now() - interval '1 day')
ON CONFLICT DO NOTHING;
ALTER TABLE memory.records ENABLE TRIGGER trg_memory_records_entity;

DO $$
BEGIN
  IF (SELECT version_num FROM public.alembic_version) NOT IN ('0051', '0052') THEN
    RAISE EXCEPTION '0051 seed: head is not 0051';
  END IF;
  IF (SELECT count(*) FROM onboarding.uploaded_files
      WHERE id IN ('00000000-0000-4000-8000-000000160a31',
                   '00000000-0000-4000-8000-000000160a32',
                   '00000000-0000-4000-8000-000000160b31',
                   '00000000-0000-4000-8000-000000160b32')) <> 4 THEN
    RAISE EXCEPTION '0051 seed: upload fixtures are missing';
  END IF;
  IF (SELECT count(*) FROM memory.records
      WHERE id IN ('00000000-0000-4000-8000-000000160a41',
                   '00000000-0000-4000-8000-000000160b41',
                   '00000000-0000-4000-8000-000000160c41',
                   '00000000-0000-4000-8000-000000160a42')) <> 4 THEN
    RAISE EXCEPTION '0051 seed: memory fixtures are missing';
  END IF;
  RAISE NOTICE '0051 seed: two tenants, four uploads and four memory rows are in place';
END
$$;

COMMIT;
