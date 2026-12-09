-- Synthetic M7-B onboarding fixtures (run as cyberjab_migrator).
--
-- Two tenants, one thread/message/upload/suggestion per tenant. Only the
-- migration owner writes here; the runtime role has no SELECT grant.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0036_onboarding_seed.sql

\set ON_ERROR_STOP on

BEGIN;

INSERT INTO customers.organizations
  (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000360a1', 'M7-B SQL tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000360b1', 'M7-B SQL tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000361a1', 'm7b-sql-a@test.local', 'M7-B SQL A'),
  ('00000000-0000-4000-8000-0000000361b1', 'm7b-sql-b@test.local', 'M7-B SQL B')
ON CONFLICT DO NOTHING;

INSERT INTO onboarding.chat_threads
  (id, customer_id, title, scope_key, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000362a1',
   '00000000-0000-4000-8000-0000000360a1', 'Tenant A onboarding',
   'customer:00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000361a1'),
  ('00000000-0000-4000-8000-0000000362b1',
   '00000000-0000-4000-8000-0000000360b1', 'Tenant B onboarding',
   'customer:00000000-0000-4000-8000-0000000360b1',
   '00000000-0000-4000-8000-0000000361b1')
ON CONFLICT DO NOTHING;

INSERT INTO onboarding.chat_messages
  (id, customer_id, thread_id, role, content, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000363a1',
   '00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000362a1', 'user',
   'synthetic tenant A upload', '00000000-0000-4000-8000-0000000361a1'),
  ('00000000-0000-4000-8000-0000000363b1',
   '00000000-0000-4000-8000-0000000360b1',
   '00000000-0000-4000-8000-0000000362b1', 'user',
   'synthetic tenant B upload', '00000000-0000-4000-8000-0000000361b1')
ON CONFLICT DO NOTHING;

INSERT INTO onboarding.uploaded_files
  (id, customer_id, thread_id, message_id, filename, content_type,
   size_bytes, digest, storage_ref, payload, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000364a1',
   '00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000362a1',
   '00000000-0000-4000-8000-0000000363a1',
   'synthetic.ndjson', 'application/x-ndjson',
   octet_length(convert_to('{"srcport": 1, "dstport": 2}', 'UTF8')),
   repeat('a', 64), 'onboarding://synthetic/a',
   convert_to('{"srcport": 1, "dstport": 2}', 'UTF8'),
   '00000000-0000-4000-8000-0000000361a1'),
  ('00000000-0000-4000-8000-0000000364b1',
   '00000000-0000-4000-8000-0000000360b1',
   '00000000-0000-4000-8000-0000000362b1',
   '00000000-0000-4000-8000-0000000363b1',
   'synthetic.ndjson', 'application/x-ndjson',
   octet_length(convert_to('{"srcport": 3, "dstport": 4}', 'UTF8')),
   repeat('b', 64), 'onboarding://synthetic/b',
   convert_to('{"srcport": 3, "dstport": 4}', 'UTF8'),
   '00000000-0000-4000-8000-0000000361b1')
ON CONFLICT DO NOTHING;

INSERT INTO onboarding.field_suggestions
  (id, customer_id, thread_id, upload_id, source_category, product,
   detected_format, source_digest, suggestion, proposed_by, status,
   rationale, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000365a1',
   '00000000-0000-4000-8000-0000000360a1',
   '00000000-0000-4000-8000-0000000362a1',
   '00000000-0000-4000-8000-0000000364a1',
   'firewall', 'Synthetic Firewall', 'ndjson', repeat('c', 64),
   '{"sourceCategory":"firewall","product":"Synthetic Firewall","fields":'
   '[{"name":"srcport","type":"int","examples":["1"],"aliases":[],'
   '"pii":false},{"name":"dstport","type":"int","examples":["2"],'
   '"aliases":[],"pii":false}]}'::jsonb,
   'parser', 'PROPOSED', 'deterministic parser',
   '00000000-0000-4000-8000-0000000361a1'),
  ('00000000-0000-4000-8000-0000000365b1',
   '00000000-0000-4000-8000-0000000360b1',
   '00000000-0000-4000-8000-0000000362b1',
   '00000000-0000-4000-8000-0000000364b1',
   'firewall', 'Synthetic Firewall', 'ndjson', repeat('d', 64),
   '{"sourceCategory":"firewall","product":"Synthetic Firewall","fields":'
   '[{"name":"srcport","type":"int","examples":["3"],"aliases":[],'
   '"pii":false},{"name":"dstport","type":"int","examples":["4"],'
   '"aliases":[],"pii":false}]}'::jsonb,
   'parser', 'PROPOSED', 'deterministic parser',
   '00000000-0000-4000-8000-0000000361b1')
ON CONFLICT DO NOTHING;

COMMIT;

SELECT '0036 onboarding seed complete' AS result;
