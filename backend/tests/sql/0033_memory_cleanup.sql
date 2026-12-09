-- Remove the synthetic 0033 memory fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction.
-- The delete is scoped to the fixed 0033 UUID family, never to rows from
-- 0001-0032.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0033_memory_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE memory.relationships
  DISABLE TRIGGER trg_memory_relationships_immutable;
ALTER TABLE memory.records
  DISABLE TRIGGER trg_memory_records_immutable;
ALTER TABLE assessment.claims
  DISABLE TRIGGER trg_assessment_claims_immutable;
ALTER TABLE analysis.hypothesis_revisions
  DISABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;
ALTER TABLE relevance.match_revisions
  DISABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE intelligence.source_refs
  DISABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE customers.profile_revisions
  DISABLE TRIGGER trg_customers_profile_revisions_immutable;

DELETE FROM memory.relationships
WHERE from_record_id IN (
    '00000000-0000-4000-8000-000000033da1',
    '00000000-0000-4000-8000-000000033da2',
    '00000000-0000-4000-8000-000000033db1',
    '00000000-0000-4000-8000-000000033dc1')
   OR to_record_id IN (
    '00000000-0000-4000-8000-000000033da1',
    '00000000-0000-4000-8000-000000033da2',
    '00000000-0000-4000-8000-000000033db1',
    '00000000-0000-4000-8000-000000033dc1');
DELETE FROM memory.records
WHERE id IN (
  '00000000-0000-4000-8000-000000033da1',
  '00000000-0000-4000-8000-000000033da2',
  '00000000-0000-4000-8000-000000033db1',
  '00000000-0000-4000-8000-000000033dc1');
DELETE FROM assessment.claims
WHERE id = '00000000-0000-4000-8000-000000033ac1';
DELETE FROM analysis.hypothesis_revisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000337a1',
  '00000000-0000-4000-8000-0000000337b1');
DELETE FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000337a1',
  '00000000-0000-4000-8000-0000000337b1');
DELETE FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000336a1',
  '00000000-0000-4000-8000-0000000336b1');
DELETE FROM relevance.match_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000334a1',
  '00000000-0000-4000-8000-0000000334b1');
DELETE FROM relevance.matches
WHERE id IN (
  '00000000-0000-4000-8000-0000000333a1',
  '00000000-0000-4000-8000-0000000333b1');
DELETE FROM intelligence.source_refs
WHERE id = '00000000-0000-4000-8000-0000000331c1';
DELETE FROM intelligence.report_revisions
WHERE report_id IN (
  '00000000-0000-4000-8000-0000000331a1',
  '00000000-0000-4000-8000-0000000331b1');
DELETE FROM intelligence.reports
WHERE id IN (
  '00000000-0000-4000-8000-0000000331a1',
  '00000000-0000-4000-8000-0000000331b1');
DELETE FROM customers.profile_revisions
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000330a1',
  '00000000-0000-4000-8000-0000000330b1');
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000330a1',
  '00000000-0000-4000-8000-0000000330b1');
COMMIT;

BEGIN;
ALTER TABLE memory.relationships
  ENABLE TRIGGER trg_memory_relationships_immutable;
ALTER TABLE memory.records
  ENABLE TRIGGER trg_memory_records_immutable;
ALTER TABLE assessment.claims
  ENABLE TRIGGER trg_assessment_claims_immutable;
ALTER TABLE analysis.hypothesis_revisions
  ENABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;
ALTER TABLE relevance.match_revisions
  ENABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE intelligence.source_refs
  ENABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE customers.profile_revisions
  ENABLE TRIGGER trg_customers_profile_revisions_immutable;
COMMIT;

DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000332a1',
  '00000000-0000-4000-8000-0000000332a2');

SELECT (
  (SELECT count(*) FROM memory.records
   WHERE id IN (
     '00000000-0000-4000-8000-000000033da1',
     '00000000-0000-4000-8000-000000033da2',
     '00000000-0000-4000-8000-000000033db1',
     '00000000-0000-4000-8000-000000033dc1')) = 0
  AND (SELECT count(*) FROM memory.relationships
       WHERE from_record_id IN (
         '00000000-0000-4000-8000-000000033da1',
         '00000000-0000-4000-8000-000000033da2',
         '00000000-0000-4000-8000-000000033db1',
         '00000000-0000-4000-8000-000000033dc1')) = 0
  AND to_regclass('customers.organizations') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS cleanup: the 0033 fixture family is gone'
\else
  \echo 'FAIL cleanup: a 0033 fixture row remains'
  DO $$ BEGIN RAISE EXCEPTION '0033 cleanup FAILED'; END $$;
\endif
