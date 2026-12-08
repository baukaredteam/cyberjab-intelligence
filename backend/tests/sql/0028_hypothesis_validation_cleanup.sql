-- Remove the synthetic 0028 validation fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed chain exists. Immutable
-- triggers are disabled for the delete and re-enabled in a second transaction
-- (PostgreSQL refuses to re-enable a trigger in a transaction with pending
-- trigger events). The delete is scoped to the fixed 0028 UUID family, never
-- to rows from 0001-0027.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0028_hypothesis_validation_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE analysis.validation_outcomes
  DISABLE TRIGGER trg_analysis_validation_outcomes_immutable;
ALTER TABLE analysis.observations
  DISABLE TRIGGER trg_analysis_observations_immutable;
ALTER TABLE analysis.hypothesis_revisions
  DISABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;
ALTER TABLE review.review_decisions
  DISABLE TRIGGER trg_review_review_decisions_immutable;
ALTER TABLE assessment.claims
  DISABLE TRIGGER trg_assessment_claims_immutable;
ALTER TABLE relevance.match_revisions
  DISABLE TRIGGER trg_relevance_match_revisions_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
ALTER TABLE intelligence.source_refs
  DISABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE customers.profile_revisions
  DISABLE TRIGGER trg_customers_profile_revisions_immutable;

DELETE FROM analysis.validation_outcomes
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-0000000280b1');
DELETE FROM analysis.observations
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-0000000280b1');
DELETE FROM review.review_decisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000287a1',
  '00000000-0000-4000-8000-0000000287b1');
DELETE FROM assessment.claims
WHERE id = '00000000-0000-4000-8000-000000028ac1';
DELETE FROM analysis.hypothesis_revisions
WHERE hypothesis_id IN (
  '00000000-0000-4000-8000-0000000287a1',
  '00000000-0000-4000-8000-0000000287b1');
DELETE FROM analysis.hypotheses
WHERE id IN (
  '00000000-0000-4000-8000-0000000287a1',
  '00000000-0000-4000-8000-0000000287b1');
DELETE FROM analysis.analyses
WHERE id IN (
  '00000000-0000-4000-8000-0000000286a1',
  '00000000-0000-4000-8000-0000000286b1');
DELETE FROM relevance.match_revisions
WHERE id IN (
  '00000000-0000-4000-8000-0000000284a1',
  '00000000-0000-4000-8000-0000000284b1');
DELETE FROM relevance.matches
WHERE id IN (
  '00000000-0000-4000-8000-0000000283a1',
  '00000000-0000-4000-8000-0000000283b1');
DELETE FROM intelligence.source_refs
WHERE id = '00000000-0000-4000-8000-0000000281c1';
DELETE FROM intelligence.report_revisions
WHERE report_id IN (
  '00000000-0000-4000-8000-0000000281a1',
  '00000000-0000-4000-8000-0000000281b1');
DELETE FROM intelligence.reports
WHERE id IN (
  '00000000-0000-4000-8000-0000000281a1',
  '00000000-0000-4000-8000-0000000281b1');
DELETE FROM customers.profile_revisions
WHERE customer_id IN (
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-0000000280b1');
DELETE FROM customers.organizations
WHERE id IN (
  '00000000-0000-4000-8000-0000000280a1',
  '00000000-0000-4000-8000-0000000280b1');
COMMIT;

BEGIN;
ALTER TABLE analysis.validation_outcomes
  ENABLE TRIGGER trg_analysis_validation_outcomes_immutable;
ALTER TABLE analysis.observations
  ENABLE TRIGGER trg_analysis_observations_immutable;
ALTER TABLE analysis.hypothesis_revisions
  ENABLE TRIGGER trg_analysis_hypothesis_revisions_immutable;
ALTER TABLE review.review_decisions
  ENABLE TRIGGER trg_review_review_decisions_immutable;
ALTER TABLE assessment.claims
  ENABLE TRIGGER trg_assessment_claims_immutable;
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
  '00000000-0000-4000-8000-0000000282a1',
  '00000000-0000-4000-8000-0000000282a2');

SELECT (
  (SELECT count(*) FROM analysis.observations
   WHERE customer_id IN (
     '00000000-0000-4000-8000-0000000280a1',
     '00000000-0000-4000-8000-0000000280b1')) = 0
  AND (SELECT count(*) FROM analysis.validation_outcomes
       WHERE customer_id IN (
         '00000000-0000-4000-8000-0000000280a1',
         '00000000-0000-4000-8000-0000000280b1')) = 0
  AND to_regclass('customers.organizations') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS cleanup: the 0028 fixture family is gone'
\else
  \echo 'FAIL cleanup: a 0028 fixture row remains'
  DO $$ BEGIN RAISE EXCEPTION '0028 cleanup FAILED'; END $$;
\endif
