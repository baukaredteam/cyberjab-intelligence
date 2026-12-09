-- Remove the synthetic 0034 environment fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction.
-- The delete is scoped to the fixed 0034 UUID family, never to rows from
-- 0001-0033.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0034_environment_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE m6.generation_runs
  DISABLE TRIGGER trg_m6_generation_runs_immutable;
ALTER TABLE m6.hypothesis_proposals
  DISABLE TRIGGER trg_m6_hypothesis_proposals_immutable;
ALTER TABLE m6.environment_declarations
  DISABLE TRIGGER trg_m6_environment_declarations_immutable;
ALTER TABLE m6.technique_requirements
  DISABLE TRIGGER trg_m6_technique_requirements_immutable;

DELETE FROM m6.generation_runs
WHERE id IN (
  '00000000-0000-4000-8000-0000000345a1',
  '00000000-0000-4000-8000-0000000345b1');
DELETE FROM m6.hypothesis_proposals
WHERE id IN (
  '00000000-0000-4000-8000-0000000344a1',
  '00000000-0000-4000-8000-0000000344b1');
DELETE FROM m6.environment_declarations
WHERE id IN (
  '00000000-0000-4000-8000-0000000341a1',
  '00000000-0000-4000-8000-0000000341a2',
  '00000000-0000-4000-8000-0000000341b1');
DELETE FROM m6.technique_requirements
WHERE id = '00000000-0000-4000-8000-0000000343a1';
COMMIT;

BEGIN;
ALTER TABLE m6.generation_runs
  ENABLE TRIGGER trg_m6_generation_runs_immutable;
ALTER TABLE m6.hypothesis_proposals
  ENABLE TRIGGER trg_m6_hypothesis_proposals_immutable;
ALTER TABLE m6.environment_declarations
  ENABLE TRIGGER trg_m6_environment_declarations_immutable;
ALTER TABLE m6.technique_requirements
  ENABLE TRIGGER trg_m6_technique_requirements_immutable;
COMMIT;

DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000340a1',
  '00000000-0000-4000-8000-0000000340b1');

SELECT (
  (SELECT count(*) FROM m6.generation_runs
   WHERE id IN (
     '00000000-0000-4000-8000-0000000345a1',
     '00000000-0000-4000-8000-0000000345b1')) = 0
  AND (SELECT count(*) FROM m6.hypothesis_proposals
       WHERE id IN (
         '00000000-0000-4000-8000-0000000344a1',
         '00000000-0000-4000-8000-0000000344b1')) = 0
  AND (SELECT count(*) FROM m6.environment_declarations
       WHERE id IN (
         '00000000-0000-4000-8000-0000000341a1',
         '00000000-0000-4000-8000-0000000341a2',
         '00000000-0000-4000-8000-0000000341b1')) = 0
  AND (SELECT count(*) FROM m6.technique_requirements
       WHERE id = '00000000-0000-4000-8000-0000000343a1') = 0
  AND to_regclass('customers.organizations') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS cleanup: the 0034 fixture family is gone'
\else
  \echo 'FAIL cleanup: a 0034 fixture row remains'
  DO $$ BEGIN RAISE EXCEPTION '0034 cleanup FAILED'; END $$;
\endif
