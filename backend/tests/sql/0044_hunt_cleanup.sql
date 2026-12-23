-- Remove the synthetic 0044 hunt-hypothesis fixtures (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0044_hunt_cleanup.sql
--
-- Only the fixed 0044 UUID family is deleted. The 0044 triggers and the 0003
-- rev immutability trigger are disabled for the delete and re-enabled after.

\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE hunting.hunt_hypotheses DISABLE TRIGGER trg_hunting_hunt_hypotheses_guard;
ALTER TABLE hunting.hunt_hypothesis_evidence
  DISABLE TRIGGER trg_hunting_hunt_hypothesis_evidence_immutable;
ALTER TABLE hunting.hunt_hypothesis_feedback
  DISABLE TRIGGER trg_hunting_hunt_hypothesis_feedback_immutable;

UPDATE hunting.hunt_hypotheses
SET feedback_ref = NULL
WHERE customer_id IN ('00000000-0000-4000-8000-000000104a00',
                      '00000000-0000-4000-8000-000000104b00');
DELETE FROM hunting.hunt_hypothesis_evidence
WHERE customer_id IN ('00000000-0000-4000-8000-000000104a00',
                      '00000000-0000-4000-8000-000000104b00');
DELETE FROM hunting.hunt_hypothesis_feedback
WHERE customer_id IN ('00000000-0000-4000-8000-000000104a00',
                      '00000000-0000-4000-8000-000000104b00');
DELETE FROM hunting.hunt_hypotheses
WHERE customer_id IN ('00000000-0000-4000-8000-000000104a00',
                      '00000000-0000-4000-8000-000000104b00');

ALTER TABLE hunting.hunt_hypothesis_feedback
  ENABLE TRIGGER trg_hunting_hunt_hypothesis_feedback_immutable;
ALTER TABLE hunting.hunt_hypothesis_evidence
  ENABLE TRIGGER trg_hunting_hunt_hypothesis_evidence_immutable;
ALTER TABLE hunting.hunt_hypotheses ENABLE TRIGGER trg_hunting_hunt_hypotheses_guard;

DELETE FROM relevance.matches
WHERE id IN ('00000000-0000-4000-8000-000000104301',
             '00000000-0000-4000-8000-000000104302');

ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
DELETE FROM intelligence.report_revisions
WHERE id IN ('00000000-0000-4000-8000-000000104201',
             '00000000-0000-4000-8000-000000104202');
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM intelligence.reports
WHERE id IN ('00000000-0000-4000-8000-000000104101',
             '00000000-0000-4000-8000-000000104102');
DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000104a01',
             '00000000-0000-4000-8000-000000104b01');
DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000104a00',
             '00000000-0000-4000-8000-000000104b00');

COMMIT;

\echo '0044 cleanup: synthetic fixtures removed'
