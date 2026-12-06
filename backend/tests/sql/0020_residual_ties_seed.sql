-- Synthetic fixtures for the 0020 residual-tie probes (run as cyberjab_migrator).
--
-- Run AFTER backend/tests/sql/0018_pointer_ties_seed.sql: the tenants, profile
-- revisions, reports, matches and match revisions come from there. Fixed UUIDs
-- make the seed idempotent: reruns insert nothing, and the probe script only
-- ever writes inside a transaction it rolls back. No row is ever updated except
-- the match revisions this file owns, and no row is deleted here.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0018_pointer_ties_seed.sql
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0020_residual_ties_seed.sql

\set ON_ERROR_STOP on

-- Probe actors: the approver of tenant A and an author of tenant B.
INSERT INTO identity.users (id, email, display_name)
VALUES
  ('00000000-0000-4000-8000-0000000195a1', '0020-probe-a@example.test', '0020 probe A'),
  ('00000000-0000-4000-8000-0000000195b1', '0020-probe-b@example.test', '0020 probe B')
ON CONFLICT DO NOTHING;

-- PIR and inventory history for both tenants: S1 must accept only the
-- revision of the matching entity, tenant, number and digest.
INSERT INTO customers.pir_revisions (
  id, customer_id, revision_no, content, content_digest, schema_marker, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000186a1', '00000000-0000-4000-8000-0000000180a1',
   1, '{"schema":"priority-intel/v1","customer":"A"}'::jsonb, repeat('r', 64),
   'priority-intel/v1', '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000186b1', '00000000-0000-4000-8000-0000000180b1',
   1, '{"schema":"priority-intel/v1","customer":"B"}'::jsonb, repeat('s', 64),
   'priority-intel/v1', '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

INSERT INTO customers.inventory_revisions (
  id, customer_id, revision_no, content, content_digest, schema_marker, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000187a1', '00000000-0000-4000-8000-0000000180a1',
   1, '{"schema":"asset-inventory/v1","assets":[]}'::jsonb, repeat('t', 64),
   'asset-inventory/v1', '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000187b1', '00000000-0000-4000-8000-0000000180b1',
   1, '{"schema":"asset-inventory/v1","assets":[]}'::jsonb, repeat('u', 64),
   'asset-inventory/v1', '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

-- Two analyses for tenant A (one per report so uq_analyses_match holds) and one
-- for tenant B. Each analysis uses the match revision seeded by 0018.
INSERT INTO analysis.analyses (
  id, customer_id, report_id, match_revision_id, profile_revision_id, title, created_by)
VALUES
  ('00000000-0000-4000-8000-0000000188a1', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a1', '00000000-0000-4000-8000-0000000184a1',
   '00000000-0000-4000-8000-0000000185a1', '0020 probe A1',
   '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000188a2', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000181a2', '00000000-0000-4000-8000-0000000184a2',
   '00000000-0000-4000-8000-0000000185a1', '0020 probe A2',
   '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-0000000188b1', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000181b1', '00000000-0000-4000-8000-0000000184b1',
   '00000000-0000-4000-8000-0000000185b1', '0020 probe B1',
   '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

-- Pointers start NULL: the probes set them explicitly and roll back.
INSERT INTO analysis.hypotheses (id, analysis_id, customer_id, author_id, status)
VALUES
  ('00000000-0000-4000-8000-0000000189a1', '00000000-0000-4000-8000-0000000188a1',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000195a1',
   'DRAFT'),
  ('00000000-0000-4000-8000-0000000189a2', '00000000-0000-4000-8000-0000000188a2',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000195a1',
   'DRAFT'),
  ('00000000-0000-4000-8000-0000000189b1', '00000000-0000-4000-8000-0000000188b1',
   '00000000-0000-4000-8000-0000000180b1', '00000000-0000-4000-8000-0000000195b1',
   'DRAFT')
ON CONFLICT DO NOTHING;

INSERT INTO analysis.hypothesis_revisions (
  id, hypothesis_id, customer_id, revision_no, statement, rationale, alternatives,
  criteria, content_digest, author_id)
VALUES
  ('00000000-0000-4000-8000-000000018aa1', '00000000-0000-4000-8000-0000000189a1',
   '00000000-0000-4000-8000-0000000180a1', 1, 'A1 statement', 'A1 rationale', '',
   '', repeat('v', 64), '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-000000018aa2', '00000000-0000-4000-8000-0000000189a2',
   '00000000-0000-4000-8000-0000000180a1', 1, 'A2 statement', 'A2 rationale', '',
   '', repeat('w', 64), '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-000000018ab1', '00000000-0000-4000-8000-0000000189b1',
   '00000000-0000-4000-8000-0000000180b1', 1, 'B1 statement', 'B1 rationale', '',
   '', repeat('x', 64), '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

-- Two products for tenant A (hypotheses A1/A2) so a pointer can name another
-- product of the same tenant, and one product for tenant B.
INSERT INTO products.products (id, customer_id, hypothesis_id, created_by)
VALUES
  ('00000000-0000-4000-8000-000000018ba1', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000189a1', '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-000000018ba2', '00000000-0000-4000-8000-0000000180a1',
   '00000000-0000-4000-8000-0000000189a2', '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-000000018bb1', '00000000-0000-4000-8000-0000000180b1',
   '00000000-0000-4000-8000-0000000189b1', '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

INSERT INTO products.product_revisions (
  id, product_id, customer_id, revision_no, title, body, source_refs,
  content_digest, created_by)
VALUES
  ('00000000-0000-4000-8000-000000018ca1', '00000000-0000-4000-8000-000000018ba1',
   '00000000-0000-4000-8000-0000000180a1', 1, 'Product A1', 'body', '[]'::jsonb,
   repeat('y', 64), '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-000000018ca2', '00000000-0000-4000-8000-000000018ba2',
   '00000000-0000-4000-8000-0000000180a1', 1, 'Product A2', 'body', '[]'::jsonb,
   repeat('z', 64), '00000000-0000-4000-8000-0000000195a1'),
  ('00000000-0000-4000-8000-000000018cb1', '00000000-0000-4000-8000-000000018bb1',
   '00000000-0000-4000-8000-0000000180b1', 1, 'Product B1', 'body', '[]'::jsonb,
   repeat('0', 64), '00000000-0000-4000-8000-0000000195b1')
ON CONFLICT DO NOTHING;

-- A legacy-format match revision whose tenant does not match its match. 0019
-- can only insert consistent chains, but rows inherited from before 0018 exist,
-- and the 0016 reason policy trusted mr.customer_id alone. The migrator's FOR
-- ALL policy lets this fixture represent that inheritance.
INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id, profile_revision_id,
  revision_no, rule_version, outcome, rationale, factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-0000000184c1', '00000000-0000-4000-8000-0000000183b1',
   '00000000-0000-4000-8000-0000000180a1', '00000000-0000-4000-8000-0000000181b1',
   '00000000-0000-4000-8000-0000000182b1', NULL, 900001, 'relevance-v2', 'MATCH',
   'legacy mismatched chain (mr.customer=A, match.customer=B)', '[]'::jsonb,
   repeat('1', 64), 'system')
ON CONFLICT DO NOTHING;
