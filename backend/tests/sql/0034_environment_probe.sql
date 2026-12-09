-- Non-vacuity probes for migration 0034 (run as cyberjab_app, never migrator).
--
-- Covers INV-M6-R4-01 (append-only declarations, exact digest), INV-M6-R4-05
-- (server scope, definer projection, direct read denied), the PROPOSED-only
-- proposal row and the closed generation-run vocabulary.
--
-- Fixtures: 0034_environment_seed.sql (run as migrator first).
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0034_environment_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0034 environment: role, tables, grants and RLS =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('m6.environment_declarations') IS NOT NULL
  AND to_regclass('m6.technique_requirements') IS NOT NULL
  AND to_regclass('m6.hypothesis_proposals') IS NOT NULL
  AND to_regclass('m6.generation_runs') IS NOT NULL
  AND to_regprocedure('m6.authorized_declarations(text,uuid[])') IS NOT NULL
  AND to_regprocedure('m6.authorized_requirements()') IS NOT NULL
  AND to_regprocedure('m6.authorized_proposals(uuid[])') IS NOT NULL
  AND to_regprocedure('m6.authorized_generation_runs(uuid[])') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: four tables and four definer projections exist'
\else
  \echo 'FAIL schema: an M6-R4 object is missing'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app',
    'm6.environment_declarations', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app',
    'm6.environment_declarations', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app',
    'm6.environment_declarations', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app',
    'm6.environment_declarations', 'DELETE')
  AND has_table_privilege('cyberjab_app',
    'm6.hypothesis_proposals', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app',
    'm6.hypothesis_proposals', 'SELECT')
  AND has_table_privilege('cyberjab_app',
    'm6.generation_runs', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app',
    'm6.generation_runs', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app',
    'm6.technique_requirements', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app',
    'm6.technique_requirements', 'SELECT')
) AS ok \gset
\if :ok
  \echo 'PASS grants: runtime is INSERT-only and the shared catalog is read-only'
\else
  \echo 'FAIL grants: a grant diverges from the append-only matrix'
  \set failed true
\endif

SELECT (count(*) = 4 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'm6'
  AND c.relname IN ('environment_declarations', 'technique_requirements',
                    'hypothesis_proposals', 'generation_runs')
\gset
\if :ok
  \echo 'PASS rls: all four M6-R4 tables force row security'
\else
  \echo 'FAIL rls: an M6-R4 table does not force row security'
  \set failed true
\endif

BEGIN;
SELECT count(*) FROM m6.environment_declarations;
\set d1_state :SQLSTATE
ROLLBACK;
SELECT (:'d1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on declarations is rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on declarations was allowed (state=' :d1_state ')'
  \set failed true
\endif

\echo '== 0034 scope: definer projections are bound to server ids =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340a1', true);

SELECT (count(*) = 2) AS ok
FROM m6.authorized_declarations(
  'customer:00000000-0000-4000-8000-0000000340a1',
  '{00000000-0000-4000-8000-0000000340a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS declarations: tenant A sees its two revisions'
\else
  \echo 'FAIL declarations: tenant A revision count is not 2'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM m6.authorized_declarations(
  'customer:00000000-0000-4000-8000-0000000340a1',
  '{00000000-0000-4000-8000-0000000340a1}'::uuid[])
WHERE customer_id = '00000000-0000-4000-8000-0000000340b1'
\gset
\if :ok
  \echo 'PASS declarations: a tenant-B row is not visible to tenant A'
\else
  \echo 'FAIL declarations: a tenant-B row leaked into tenant A'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM m6.authorized_declarations(
  'customer:00000000-0000-4000-8000-0000000340b1',
  '{00000000-0000-4000-8000-0000000340a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS declarations: a foreign scope key returns no row'
\else
  \echo 'FAIL declarations: a foreign scope key returned a row'
  \set failed true
\endif

SELECT (
  (SELECT count(*) FROM m6.authorized_requirements()) = 1
  AND (SELECT count(*) FROM m6.authorized_requirements()
       WHERE technique_id = 'T1059'
         AND required_sources @> ARRAY['endpoint-telemetry']
         AND required_fields @> ARRAY['process_name']) = 1
) AS ok \gset
\if :ok
  \echo 'PASS requirements: the shared synthetic catalog is readable by definer'
\else
  \echo 'FAIL requirements: the shared catalog is missing or wrong'
  \set failed true
\endif

-- Negative probe (INV-M6-R4-05): the server scope is tenant A, but the caller
-- asks for tenant B. The definer must intersect with app.current_customer_ids()
-- and return nothing instead of leaking tenant B through its own p_customer_ids.
SELECT (count(*) = 0) AS ok
FROM m6.authorized_declarations(
  'customer:00000000-0000-4000-8000-0000000340b1',
  '{00000000-0000-4000-8000-0000000340b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS declarations: a forged tenant-B scope under tenant A returns no row'
\else
  \echo 'FAIL declarations: tenant A read tenant B through a forged argument'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM m6.authorized_proposals(
  '{00000000-0000-4000-8000-0000000340b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS proposals: a forged tenant-B argument under tenant A returns no row'
\else
  \echo 'FAIL proposals: tenant A read tenant B through a forged argument'
  \set failed true
\endif

SELECT (count(*) = 0) AS ok
FROM m6.authorized_generation_runs(
  '{00000000-0000-4000-8000-0000000340b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS runs: a forged tenant-B argument under tenant A returns no row'
\else
  \echo 'FAIL runs: tenant A read tenant B through a forged argument'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM m6.authorized_proposals(
  '{00000000-0000-4000-8000-0000000340a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS proposals: tenant A sees exactly one proposal'
\else
  \echo 'FAIL proposals: tenant A proposal count is not 1'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM m6.authorized_proposals(
  '{00000000-0000-4000-8000-0000000340a1}'::uuid[])
WHERE status = 'PROPOSED' AND technique_id = 'T1059'
\gset
\if :ok
  \echo 'PASS proposals: the stored status is PROPOSED'
\else
  \echo 'FAIL proposals: the stored status diverges from PROPOSED'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM m6.authorized_generation_runs(
  '{00000000-0000-4000-8000-0000000340a1}'::uuid[])
\gset
\if :ok
  \echo 'PASS runs: tenant A sees its own generation run'
\else
  \echo 'FAIL runs: the tenant-A generation run is missing or mis-scoped'
  \set failed true
\endif

SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340b1', true);

SELECT (count(*) = 1) AS ok
FROM m6.authorized_generation_runs(
  '{00000000-0000-4000-8000-0000000340b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS runs: tenant B sees its own generation run under its server scope'
\else
  \echo 'FAIL runs: the tenant-B generation run is missing or mis-scoped'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM m6.authorized_declarations(
  'customer:00000000-0000-4000-8000-0000000340b1',
  '{00000000-0000-4000-8000-0000000340b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS declarations: tenant B sees its own revision under its server scope'
\else
  \echo 'FAIL declarations: the tenant-B revision is missing or mis-scoped'
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM m6.authorized_proposals(
  '{00000000-0000-4000-8000-0000000340b1}'::uuid[])
\gset
\if :ok
  \echo 'PASS proposals: tenant B sees its own proposal under its server scope'
\else
  \echo 'FAIL proposals: the tenant-B proposal is missing or mis-scoped'
  \set failed true
\endif
ROLLBACK;

\echo '== 0034 writes: append-only, scope and closed vocabularies =='

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340a1', true);
INSERT INTO m6.environment_declarations (
  id, customer_id, revision_no, declaration_digest, scope_key,
  source_names, field_names, provenance, declaration)
VALUES (
  '00000000-0000-4000-8000-0000000341a3',
  '00000000-0000-4000-8000-0000000340a1', 3, repeat('f', 64),
  'customer:00000000-0000-4000-8000-0000000340a1',
  ARRAY['endpoint-telemetry'], ARRAY['process_name'], 'declared',
  '{"version":1,"provenance":"declared","sources":[],"fields":[]}'::jsonb);
\set w1_ok :ERROR
\set w1_count :ROW_COUNT
ROLLBACK;
SELECT (:'w1_ok' = 'false' AND :'w1_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS write: an own-tenant declaration revision is appended'
\else
  \echo 'FAIL write: an own-tenant declaration revision was refused'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340a1', true);
INSERT INTO m6.environment_declarations (
  id, customer_id, revision_no, declaration_digest, scope_key,
  source_names, field_names, provenance, declaration)
VALUES (
  '00000000-0000-4000-8000-0000000341b2',
  '00000000-0000-4000-8000-0000000340b1', 2, repeat('9', 64),
  'customer:00000000-0000-4000-8000-0000000340b1',
  ARRAY['identity-events'], ARRAY['user_name'], 'declared',
  '{"version":1,"provenance":"declared","sources":[],"fields":[]}'::jsonb);
\set w2_state :SQLSTATE
ROLLBACK;
SELECT (:'w2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS scope: tenant A cannot write a tenant-B declaration (42501)'
\else
  \echo 'FAIL scope: a cross-tenant declaration was accepted (state=' :w2_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340a1', true);
INSERT INTO m6.hypothesis_proposals (
  id, customer_id, declaration_revision_id, declaration_digest, technique_id,
  discriminator, discriminator_digest, title, log_sources, rationale,
  content_digest, status)
VALUES (
  '00000000-0000-4000-8000-0000000344a2',
  '00000000-0000-4000-8000-0000000340a1',
  '00000000-0000-4000-8000-0000000341a1', repeat('a', 64), 'T1059',
  'synthetic accepted probe', repeat('3', 64), '0034 accepted probe',
  ARRAY['endpoint-telemetry'], 'synthetic rationale', repeat('f', 64),
  'ACCEPTED');
\set w3_state :SQLSTATE
ROLLBACK;
SELECT (:'w3_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS status: a proposal cannot be written as ACCEPTED (23514)'
\else
  \echo 'FAIL status: a non-PROPOSED proposal was accepted (state=' :w3_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340a1', true);
INSERT INTO m6.hypothesis_proposals (
  id, customer_id, declaration_revision_id, declaration_digest, technique_id,
  discriminator, discriminator_digest, title, log_sources, rationale,
  content_digest, status)
VALUES (
  '00000000-0000-4000-8000-0000000344a3',
  '00000000-0000-4000-8000-0000000340a1',
  '00000000-0000-4000-8000-0000000341a1', repeat('a', 64), 'T1059',
  'different text with the same exact key', repeat('1', 64),
  '0034 duplicate probe', ARRAY['endpoint-telemetry'],
  'synthetic rationale', repeat('7', 64), 'PROPOSED');
\set w4_state :SQLSTATE
ROLLBACK;
SELECT (:'w4_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS dedup: the exact proposal key is unique (23505)'
\else
  \echo 'FAIL dedup: a duplicate exact proposal key was accepted (state=' :w4_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340a1', true);
INSERT INTO m6.generation_runs (
  id, customer_id, declaration_revision_id, declaration_digest, technique_id,
  discriminator_digest, status, reason, proposal_ids)
VALUES (
  '00000000-0000-4000-8000-0000000345a2',
  '00000000-0000-4000-8000-0000000340a1',
  '00000000-0000-4000-8000-0000000341a1', repeat('a', 64), 'T1059',
  repeat('1', 64), 'bogus', 'synthetic bad status', ARRAY[]::uuid[]);
\set w5_state :SQLSTATE
ROLLBACK;
SELECT (:'w5_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS run: an unknown status is rejected (23514)'
\else
  \echo 'FAIL run: an unknown status was accepted (state=' :w5_state ')'
  \set failed true
\endif

BEGIN;
SELECT set_config(
  'app.customer_ids', '00000000-0000-4000-8000-0000000340a1', true);
INSERT INTO m6.generation_runs (
  id, customer_id, declaration_revision_id, declaration_digest, technique_id,
  discriminator_digest, status, reason, proposal_ids)
VALUES (
  '00000000-0000-4000-8000-0000000345a3',
  '00000000-0000-4000-8000-0000000340a1',
  '00000000-0000-4000-8000-0000000341a1', repeat('a', 64), 'T1059',
  repeat('1', 64), 'requested', 'synthetic over cap',
  ARRAY['00000000-0000-4000-8000-0000000344a1',
        '00000000-0000-4000-8000-0000000344a2',
        '00000000-0000-4000-8000-0000000344a3',
        '00000000-0000-4000-8000-0000000344a4']::uuid[]);
\set w6_state :SQLSTATE
ROLLBACK;
SELECT (:'w6_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS cap: a run cannot list more than three proposals (23514)'
\else
  \echo 'FAIL cap: an over-cap run was accepted (state=' :w6_state ')'
  \set failed true
\endif

BEGIN;
UPDATE m6.environment_declarations SET revision_no = 99
WHERE id = '00000000-0000-4000-8000-0000000341a1';
\set w7_state :SQLSTATE
ROLLBACK;
SELECT (:'w7_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on declarations is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on declarations was allowed (state=' :w7_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM m6.environment_declarations
WHERE id = '00000000-0000-4000-8000-0000000341a1';
\set w8_state :SQLSTATE
ROLLBACK;
SELECT (:'w8_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on declarations is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on declarations was allowed (state=' :w8_state ')'
  \set failed true
\endif

BEGIN;
UPDATE m6.hypothesis_proposals SET title = 'changed'
WHERE id = '00000000-0000-4000-8000-0000000344a1';
\set w9_state :SQLSTATE
ROLLBACK;
SELECT (:'w9_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on proposals is rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on proposals was allowed (state=' :w9_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM m6.generation_runs
WHERE id = '00000000-0000-4000-8000-0000000345a1';
\set w10_state :SQLSTATE
ROLLBACK;
SELECT (:'w10_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on generation runs is rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on generation runs was allowed (state=' :w10_state ')'
  \set failed true
\endif

\echo '== 0034 surface: no provider, vector or extra source columns =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema = 'm6'
  AND column_name ~ '(stix|taxii|embedding|vector|provider|spend|credential)'
\gset
\if :ok
  \echo 'PASS surface: the M6-R4 tables carry no forbidden column'
\else
  \echo 'FAIL surface: an M6-R4 table carries a forbidden column'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0034 environment checks FAILED'; END $$;
\else
  \echo 'ALL 0034 ENVIRONMENT CHECKS PASSED'
\endif
