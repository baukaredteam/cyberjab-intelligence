-- Remove the synthetic 0045 harness fixtures (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0045_harness_cleanup.sql
--
-- Only the fixed 0045 UUID family (customers 105a00/105b00) is deleted. The
-- 0045 triggers, the 0044 hunting triggers and the 0003 rev immutability
-- trigger are disabled for the delete and re-enabled after.

\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE harness.gate_results DISABLE TRIGGER trg_harness_gate_results_immutable;
ALTER TABLE harness.run_events DISABLE TRIGGER trg_harness_run_events_immutable;
ALTER TABLE harness.artifacts DISABLE TRIGGER trg_harness_artifacts_guard;
ALTER TABLE harness.runs DISABLE TRIGGER trg_harness_runs_guard;

DELETE FROM harness.gate_results
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');
DELETE FROM harness.run_events
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');
DELETE FROM harness.artifacts
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');
DELETE FROM harness.runs
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');

ALTER TABLE harness.runs ENABLE TRIGGER trg_harness_runs_guard;
ALTER TABLE harness.artifacts ENABLE TRIGGER trg_harness_artifacts_guard;
ALTER TABLE harness.run_events ENABLE TRIGGER trg_harness_run_events_immutable;
ALTER TABLE harness.gate_results ENABLE TRIGGER trg_harness_gate_results_immutable;

ALTER TABLE hunting.hunt_hypotheses DISABLE TRIGGER trg_hunting_hunt_hypotheses_guard;
ALTER TABLE hunting.hunt_hypothesis_evidence
  DISABLE TRIGGER trg_hunting_hunt_hypothesis_evidence_immutable;
ALTER TABLE hunting.hunt_hypothesis_feedback
  DISABLE TRIGGER trg_hunting_hunt_hypothesis_feedback_immutable;
UPDATE hunting.hunt_hypotheses
SET feedback_ref = NULL
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');
DELETE FROM hunting.hunt_hypothesis_evidence
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');
DELETE FROM hunting.hunt_hypothesis_feedback
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');
DELETE FROM hunting.hunt_hypotheses
WHERE customer_id IN ('00000000-0000-4000-8000-000000105a00',
                      '00000000-0000-4000-8000-000000105b00');
ALTER TABLE hunting.hunt_hypothesis_feedback
  ENABLE TRIGGER trg_hunting_hunt_hypothesis_feedback_immutable;
ALTER TABLE hunting.hunt_hypothesis_evidence
  ENABLE TRIGGER trg_hunting_hunt_hypothesis_evidence_immutable;
ALTER TABLE hunting.hunt_hypotheses ENABLE TRIGGER trg_hunting_hunt_hypotheses_guard;

DELETE FROM relevance.matches
WHERE id IN ('00000000-0000-4000-8000-000000105301',
             '00000000-0000-4000-8000-000000105302',
             '00000000-0000-4000-8000-000000105303');

ALTER TABLE intelligence.report_revisions
  DISABLE TRIGGER trg_intelligence_report_revisions_immutable;
DELETE FROM intelligence.report_revisions
WHERE id IN ('00000000-0000-4000-8000-000000105201',
             '00000000-0000-4000-8000-000000105202',
             '00000000-0000-4000-8000-000000105203');
ALTER TABLE intelligence.report_revisions
  ENABLE TRIGGER trg_intelligence_report_revisions_immutable;

DELETE FROM intelligence.reports
WHERE id IN ('00000000-0000-4000-8000-000000105101',
             '00000000-0000-4000-8000-000000105102',
             '00000000-0000-4000-8000-000000105103');
DELETE FROM identity.users
WHERE id IN ('00000000-0000-4000-8000-000000105a01',
             '00000000-0000-4000-8000-000000105a02',
             '00000000-0000-4000-8000-000000105b01');
DELETE FROM customers.organizations
WHERE id IN ('00000000-0000-4000-8000-000000105a00',
             '00000000-0000-4000-8000-000000105b00');

COMMIT;

\echo '0045 cleanup: synthetic fixtures removed'
