-- Synthetic fixtures for the 0034 environment/hypothesis probes (run as migrator).
--
-- Two tenants with append-only declaration revisions plus one shared technique
-- requirement, one proposal per tenant and one generation run per tenant. The
-- probe never commits a write, so these rows are the only persistent state.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0034_environment_seed.sql

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-0000000340a1', '0034 environment tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0034-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-0000000340b1', '0034 environment tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0034-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO m6.technique_requirements (
  id, technique_id, required_sources, required_fields)
VALUES (
  '00000000-0000-4000-8000-0000000343a1', 'T1059',
  ARRAY['endpoint-telemetry'], ARRAY['process_name', 'command_line'])
ON CONFLICT DO NOTHING;

INSERT INTO m6.environment_declarations (
  id, customer_id, revision_no, declaration_digest, scope_key,
  source_names, field_names, provenance, declaration)
VALUES
  ('00000000-0000-4000-8000-0000000341a1',
   '00000000-0000-4000-8000-0000000340a1', 1, repeat('a', 64),
   'customer:00000000-0000-4000-8000-0000000340a1',
   ARRAY['endpoint-telemetry'], ARRAY['process_name', 'command_line'],
   'declared',
   ('{"version":1,"provenance":"declared","sources":'
    '[{"name":"endpoint-telemetry","scope":"edr-endpoint",'
    '"fields":["process_name","command_line"]}],"fields":'
    '[{"name":"process_name","type":"text","aliases":[],"values":[]},'
    '{"name":"command_line","type":"text","aliases":[],"values":[]}]}')::jsonb),
  ('00000000-0000-4000-8000-0000000341a2',
   '00000000-0000-4000-8000-0000000340a1', 2, repeat('b', 64),
   'customer:00000000-0000-4000-8000-0000000340a1',
   ARRAY['endpoint-telemetry'], ARRAY['process_name', 'command_line'],
   'corrected',
   ('{"version":1,"provenance":"corrected","sources":'
    '[{"name":"endpoint-telemetry","scope":"edr-endpoint",'
    '"fields":["process_name","command_line"]}],"fields":'
    '[{"name":"process_name","type":"text","aliases":[],"values":[]},'
    '{"name":"command_line","type":"text","aliases":[],"values":[]}]}')::jsonb),
  ('00000000-0000-4000-8000-0000000341b1',
   '00000000-0000-4000-8000-0000000340b1', 1, repeat('c', 64),
   'customer:00000000-0000-4000-8000-0000000340b1',
   ARRAY['identity-events'], ARRAY['user_name'],
   'declared',
   ('{"version":1,"provenance":"declared","sources":'
    '[{"name":"identity-events","scope":"identity-provider",'
    '"fields":["user_name"]}],"fields":'
    '[{"name":"user_name","type":"text","aliases":[],"values":[]}]}')::jsonb)
ON CONFLICT DO NOTHING;

INSERT INTO m6.hypothesis_proposals (
  id, customer_id, declaration_revision_id, declaration_digest, technique_id,
  discriminator, discriminator_digest, title, log_sources, rationale,
  content_digest, status)
VALUES
  ('00000000-0000-4000-8000-0000000344a1',
   '00000000-0000-4000-8000-0000000340a1',
   '00000000-0000-4000-8000-0000000341a1', repeat('a', 64), 'T1059',
   'process_name is powershell.exe followed by an encoded command',
   repeat('1', 64), '0034 synthetic proposal A',
   ARRAY['endpoint-telemetry'], 'synthetic rationale', repeat('d', 64),
   'PROPOSED'),
  ('00000000-0000-4000-8000-0000000344b1',
   '00000000-0000-4000-8000-0000000340b1',
   '00000000-0000-4000-8000-0000000341b1', repeat('c', 64), 'T1078',
   'user_name authenticates from an unusual source_ip',
   repeat('2', 64), '0034 synthetic proposal B',
   ARRAY['identity-events'], 'synthetic rationale', repeat('e', 64),
   'PROPOSED')
ON CONFLICT DO NOTHING;

INSERT INTO m6.generation_runs (
  id, customer_id, declaration_revision_id, declaration_digest, technique_id,
  discriminator_digest, status, reason, proposal_ids)
VALUES
  ('00000000-0000-4000-8000-0000000345a1',
   '00000000-0000-4000-8000-0000000340a1',
   '00000000-0000-4000-8000-0000000341a1', repeat('a', 64), 'T1059',
   repeat('1', 64), 'generated', 'synthetic one proposal',
   ARRAY['00000000-0000-4000-8000-0000000344a1']::uuid[]),
  ('00000000-0000-4000-8000-0000000345b1',
   '00000000-0000-4000-8000-0000000340b1',
   '00000000-0000-4000-8000-0000000341b1', repeat('c', 64), 'T1078',
   repeat('2', 64), 'paused', 'synthetic cap reached',
   ARRAY[]::uuid[])
ON CONFLICT DO NOTHING;

SELECT (
  to_regclass('m6.environment_declarations') IS NOT NULL
  AND to_regclass('m6.technique_requirements') IS NOT NULL
  AND to_regclass('m6.hypothesis_proposals') IS NOT NULL
  AND to_regclass('m6.generation_runs') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS seed: the four M6-R4 tables exist'
\else
  \echo 'FAIL seed: an M6-R4 table is missing'
  DO $$ BEGIN RAISE EXCEPTION '0034 seed FAILED'; END $$;
\endif

SELECT (
  (SELECT count(*) FROM m6.environment_declarations
   WHERE customer_id IN (
     '00000000-0000-4000-8000-0000000340a1',
     '00000000-0000-4000-8000-0000000340b1')) = 3
  AND (SELECT count(*) FROM m6.technique_requirements
       WHERE technique_id = 'T1059') = 1
  AND (SELECT count(*) FROM m6.hypothesis_proposals
       WHERE id IN (
         '00000000-0000-4000-8000-0000000344a1',
         '00000000-0000-4000-8000-0000000344b1')) = 2
  AND (SELECT count(*) FROM m6.generation_runs
       WHERE id IN (
         '00000000-0000-4000-8000-0000000345a1',
         '00000000-0000-4000-8000-0000000345b1')) = 2
) AS ok \gset
\if :ok
  \echo 'PASS seed: three declarations, two proposals and two runs are present'
\else
  \echo 'FAIL seed: an M6-R4 fixture row is missing'
  DO $$ BEGIN RAISE EXCEPTION '0034 seed FAILED'; END $$;
\endif
