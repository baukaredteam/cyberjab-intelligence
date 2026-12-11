-- Synthetic fixtures for the 0040 egress probes (run as cyberjab_migrator).
--
-- Two tenants: A has an enabled egress policy and one audit row; B has a
-- default-off source and one audit row, so the probe can prove scope never
-- widens. The probe rolls every write back; these rows are the only persistent
-- state.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0040_egress_seed.sql

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000040a00', '0040 egress tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0040-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000040b00', '0040 egress tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0040-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000405a1', '0040-author@test.local',
   '0040 author'),
  ('00000000-0000-4000-8000-0000000405a2', '0040-reviewer@test.local',
   '0040 reviewer')
ON CONFLICT DO NOTHING;

INSERT INTO intel.mcp_sources (
  id, customer_id, scope_key, url, auth_mode, auth_secret_ref, tool_allowlist,
  sync_schedule, enabled, source_reliability, status, egress_enabled,
  destination_allowlist, query_profile_ref, max_attempts, timeout_ms,
  rate_per_minute, max_concurrency)
VALUES
  ('00000000-0000-4000-8000-000000040a01',
   '00000000-0000-4000-8000-000000040a00',
   'customer:00000000-0000-4000-8000-000000040a00',
   'https://intel.threadlinqs.com/mcp', 'cimd_oauth',
   'vault://m8a/synthetic/probe', ARRAY['search_reports'],
   '*/15 * * * *', true, 'B', 'ACTIVE', true,
   ARRAY['intel.threadlinqs.com/mcp'], 'm8a/synthetic/query-profile',
   2, 5000, 6, 1),
  ('00000000-0000-4000-8000-000000040b01',
   '00000000-0000-4000-8000-000000040b00',
   'customer:00000000-0000-4000-8000-000000040b00',
   'https://api.example.com/mcp', 'token_header',
   'vault://m8a/synthetic/probe-b', ARRAY['get_report'],
   'interval:15m', false, 'D', 'PAUSED', false,
   ARRAY[]::text[], '', 1, 5000, 6, 1)
ON CONFLICT DO NOTHING;

INSERT INTO intel.mcp_egress_audit (
  id, customer_id, scope_key, source_id, tool, query_digest, destination_host,
  status, bytes_out, bytes_in, attempts, tlp_decision)
VALUES
  ('00000000-0000-4000-8000-0000000402a1',
   '00000000-0000-4000-8000-000000040a00',
   'customer:00000000-0000-4000-8000-000000040a00',
   '00000000-0000-4000-8000-000000040a01', 'search_reports',
   repeat('a', 64), 'intel.threadlinqs.com', 'OK', 32, 0, 1, 'UNKNOWN'),
  ('00000000-0000-4000-8000-0000000402b1',
   '00000000-0000-4000-8000-000000040b00',
   'customer:00000000-0000-4000-8000-000000040b00',
   '00000000-0000-4000-8000-000000040b01', 'get_report',
   repeat('b', 64), 'api.example.com', 'DENIED', 0, 0, 1, 'UNKNOWN')
ON CONFLICT DO NOTHING;

SELECT (
  to_regclass('intel.mcp_egress_audit') IS NOT NULL
  AND to_regprocedure('intel.authorized_egress_audit(text,uuid[])') IS NOT NULL
  AND to_regprocedure('intel.authorized_egress_policy(text,uuid[])') IS NOT NULL
) AS ok \gset
\if :ok
  \echo '0040 seed: rows and schema are in place'
\else
  \echo '0040 seed: egress schema is missing'
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0040 seed failed'; END $$;
\endif
