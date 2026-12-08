-- Remove the synthetic 0027 fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so normally only the seed rows exist. The
-- delete is still scoped to this family: claims that point at the 0027 source
-- ref, their evidence/ratings, then the immutable source rows and the two users.
-- Immutable triggers are disabled for the delete and re-enabled in a second
-- transaction (PostgreSQL refuses to re-enable a trigger in a transaction with
-- pending trigger events).
--
-- Run while the database is at 0027 or later; after a downgrade the 0027 tables
-- and this fixture family are gone with them.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0027_assessment_schema_cleanup.sql

\set ON_ERROR_STOP on

BEGIN;
ALTER TABLE assessment.claims
  DISABLE TRIGGER trg_assessment_claims_immutable;
ALTER TABLE assessment.evidence
  DISABLE TRIGGER trg_assessment_evidence_immutable;
ALTER TABLE assessment.admiralty_ratings
  DISABLE TRIGGER trg_assessment_admiralty_ratings_immutable;
ALTER TABLE review.assessment_reviews
  DISABLE TRIGGER trg_review_assessment_reviews_immutable;

DELETE FROM review.assessment_reviews
WHERE reviewer_id = '00000000-0000-4000-8000-0000000272a2';
DELETE FROM assessment.admiralty_ratings
WHERE claim_id IN (
  SELECT id FROM assessment.claims
  WHERE source_ref_id = '00000000-0000-4000-8000-0000000271c1');
DELETE FROM assessment.evidence
WHERE claim_id IN (
  SELECT id FROM assessment.claims
  WHERE source_ref_id = '00000000-0000-4000-8000-0000000271c1');
DELETE FROM assessment.claims
WHERE source_ref_id = '00000000-0000-4000-8000-0000000271c1';
COMMIT;

BEGIN;
ALTER TABLE assessment.claims
  ENABLE TRIGGER trg_assessment_claims_immutable;
ALTER TABLE assessment.evidence
  ENABLE TRIGGER trg_assessment_evidence_immutable;
ALTER TABLE assessment.admiralty_ratings
  ENABLE TRIGGER trg_assessment_admiralty_ratings_immutable;
ALTER TABLE review.assessment_reviews
  ENABLE TRIGGER trg_review_assessment_reviews_immutable;
COMMIT;

BEGIN;
ALTER TABLE intelligence.source_refs
  DISABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
DELETE FROM intelligence.source_refs
WHERE id = '00000000-0000-4000-8000-0000000271c1';
DELETE FROM intelligence.report_revisions
WHERE id = '00000000-0000-4000-8000-0000000271b1';
COMMIT;

BEGIN;
ALTER TABLE intelligence.source_refs
  ENABLE TRIGGER trg_intelligence_source_refs_immutable;
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;
COMMIT;

DELETE FROM intelligence.reports
WHERE id = '00000000-0000-4000-8000-0000000271a1';
DELETE FROM identity.users
WHERE id IN (
  '00000000-0000-4000-8000-0000000272a1',
  '00000000-0000-4000-8000-0000000272a2');

SELECT count(*) AS leftover_0027_claims
FROM assessment.claims
WHERE source_ref_id = '00000000-0000-4000-8000-0000000271c1';
