"""Additive M5.1 Hypothesis Studio schema objects for customer_private/context.db.

Every statement is CREATE ... IF NOT EXISTS so that the existing
CustomerContext._ensure_schema path adds the objects to a version-1 store in one
transaction and writes exactly one schema.ensure audit event. PRAGMA
user_version stays 1; no existing table is altered and no backfill runs.

Kept out of customer_context.SCHEMA on purpose: the existing M2/M4 legacy-store
tests rebuild a pre-M5 store from SCHEMA and require the M5 objects to be absent
from it. customer_context._apply_schema executes SCHEMA followed by
M5_SCHEMA, so both the version-0 initialize path and the ensure path see the
same object set.
"""

HYPOTHESIS_STATES = ("'DRAFT'", "'NEEDS_EVIDENCE'", "'DATA_GAP'", "'UNDER_REVIEW'",
                     "'APPROVED'", "'REJECTED'", "'ARCHIVED'", "'SUPERSEDED'")
ORIGIN_KINDS = ("'INTELLIGENCE_DRIVEN'", "'TTP_DRIVEN'", "'RISK_DRIVEN'")
TRIGGER_TYPES = ("'CTI'", "'TTP'", "'RISK'", "'INCIDENT'", "'COVERAGE_GAP'",
                 "'PEER_FINDING'", "'STAKEHOLDER'")
REVIEW_DECISIONS = ("'CREATE'", "'SUBMIT'", "'APPROVE'", "'REJECT'",
                    "'REQUEST_EVIDENCE'", "'MARK_DATA_GAP'", "'ARCHIVE'", "'SUPERSEDE'")
GATE_VERDICTS = ("'PASS'", "'CAVEAT'", "'BLOCKED'", "'NOT_AUTHORIZED'", "'DATA_GAP'",
                 "'NEEDS_EVIDENCE'", "'NEEDS_REVIEW'")


def _in(values):
    return "(" + ",".join(values) + ")"


def _append_only(table):
    return [
        "CREATE TRIGGER IF NOT EXISTS {t}_append_only_update BEFORE UPDATE ON {t} "
        "BEGIN SELECT RAISE(ABORT,'{t} is append-only'); END".format(t=table),
        "CREATE TRIGGER IF NOT EXISTS {t}_append_only_delete BEFORE DELETE ON {t} "
        "BEGIN SELECT RAISE(ABORT,'{t} is append-only'); END".format(t=table),
    ]


def _abort(message):
    return "BEGIN SELECT RAISE(ABORT,'%s'); END" % message


M5_SCHEMA = []
M5_SCHEMA += [
    "CREATE TABLE IF NOT EXISTS hypothesis_campaign_groups ("
    "id TEXT PRIMARY KEY, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 200), "
    "created_at TEXT NOT NULL, created_by TEXT NOT NULL, "
    "UNIQUE(customer_id, label))",
    "CREATE TRIGGER IF NOT EXISTS hypothesis_campaign_groups_identity_immutable "
    "BEFORE UPDATE ON hypothesis_campaign_groups WHEN NEW.id != OLD.id OR "
    "NEW.customer_id != OLD.customer_id OR NEW.created_at != OLD.created_at OR "
    "NEW.created_by != OLD.created_by " + _abort("Campaign group identity is immutable"),
    "CREATE TRIGGER IF NOT EXISTS hypothesis_campaign_groups_delete_blocked "
    "BEFORE DELETE ON hypothesis_campaign_groups WHEN EXISTS (SELECT 1 FROM hypotheses "
    "WHERE campaign_group_id = OLD.id) " + _abort("Campaign group is referenced"),

    "CREATE TABLE IF NOT EXISTS hypotheses ("
    "id TEXT PRIMARY KEY, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "campaign_group_id TEXT REFERENCES hypothesis_campaign_groups(id), "
    "origin_kind TEXT NOT NULL CHECK(origin_kind IN " + _in(ORIGIN_KINDS) + "), "
    "trigger_type TEXT NOT NULL CHECK(trigger_type IN " + _in(TRIGGER_TYPES) + "), "
    "trigger_ref TEXT NOT NULL CHECK(length(trigger_ref) BETWEEN 1 AND 200), "
    "proposition_key TEXT NOT NULL CHECK(length(proposition_key) = 64 AND "
    "proposition_key NOT GLOB '*[^0-9a-f]*'), "
    "state TEXT NOT NULL CHECK(state IN " + _in(HYPOTHESIS_STATES) + "), "
    "state_version INTEGER NOT NULL CHECK(state_version >= 1), "
    "current_revision_id TEXT REFERENCES hypothesis_revisions(id), "
    "superseded_by_hypothesis_id TEXT REFERENCES hypotheses(id), "
    "created_at TEXT NOT NULL, created_by TEXT NOT NULL, "
    "updated_at TEXT NOT NULL, updated_by TEXT NOT NULL)",
    "CREATE UNIQUE INDEX IF NOT EXISTS open_hypothesis_proposition "
    "ON hypotheses(customer_id, proposition_key) "
    "WHERE state IN ('DRAFT','NEEDS_EVIDENCE','DATA_GAP','UNDER_REVIEW','APPROVED')",
    "CREATE INDEX IF NOT EXISTS hypotheses_customer_state "
    "ON hypotheses(customer_id, state, updated_at DESC, id)",
    "CREATE INDEX IF NOT EXISTS hypotheses_customer_campaign "
    "ON hypotheses(customer_id, campaign_group_id, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS hypotheses_superseded_by "
    "ON hypotheses(superseded_by_hypothesis_id) WHERE superseded_by_hypothesis_id IS NOT NULL",
    "CREATE TRIGGER IF NOT EXISTS hypotheses_identity_immutable "
    "BEFORE UPDATE ON hypotheses WHEN NEW.id != OLD.id OR NEW.customer_id != OLD.customer_id "
    "OR NEW.origin_kind != OLD.origin_kind OR NEW.trigger_type != OLD.trigger_type "
    "OR NEW.trigger_ref != OLD.trigger_ref OR NEW.proposition_key != OLD.proposition_key "
    "OR NEW.created_at != OLD.created_at OR NEW.created_by != OLD.created_by "
    + _abort("Hypothesis identity is immutable"),
    "CREATE TRIGGER IF NOT EXISTS hypotheses_campaign_scope_insert "
    "BEFORE INSERT ON hypotheses WHEN NEW.campaign_group_id IS NOT NULL AND NOT EXISTS "
    "(SELECT 1 FROM hypothesis_campaign_groups WHERE id = NEW.campaign_group_id "
    "AND customer_id = NEW.customer_id) " + _abort("Campaign group scope is invalid"),
    "CREATE TRIGGER IF NOT EXISTS hypotheses_campaign_scope_update "
    "BEFORE UPDATE OF campaign_group_id ON hypotheses WHEN NEW.campaign_group_id IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM hypothesis_campaign_groups WHERE id = NEW.campaign_group_id "
    "AND customer_id = NEW.customer_id) " + _abort("Campaign group scope is invalid"),
]
M5_SCHEMA += [
    "CREATE TABLE IF NOT EXISTS hypothesis_revisions ("
    "id TEXT PRIMARY KEY, "
    "hypothesis_id TEXT NOT NULL REFERENCES hypotheses(id), "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "revision INTEGER NOT NULL CHECK(revision >= 1), "
    "title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200), "
    "statement TEXT NOT NULL CHECK(length(statement) BETWEEN 1 AND 2000), "
    "actor TEXT CHECK(actor IS NULL OR length(actor) BETWEEN 1 AND 200), "
    "behavior TEXT NOT NULL CHECK(length(behavior) BETWEEN 1 AND 500), "
    "location TEXT NOT NULL CHECK(length(location) BETWEEN 1 AND 500), "
    "evidence_expectation TEXT NOT NULL CHECK(length(evidence_expectation) BETWEEN 1 AND 1000), "
    "specific TEXT NOT NULL CHECK(length(specific) BETWEEN 1 AND 1000), "
    "measurable TEXT NOT NULL CHECK(length(measurable) BETWEEN 1 AND 1000), "
    "achievable TEXT NOT NULL CHECK(length(achievable) BETWEEN 1 AND 1000), "
    "relevant TEXT NOT NULL CHECK(length(relevant) BETWEEN 1 AND 1000), "
    "time_bound_start TEXT NOT NULL, time_bound_end TEXT NOT NULL, "
    "attack_techniques_json TEXT NOT NULL, research_references_json TEXT NOT NULL, "
    "coverage_gap_reason TEXT CHECK(coverage_gap_reason IS NULL OR "
    "length(coverage_gap_reason) BETWEEN 1 AND 500), "
    "pyramid_level TEXT NOT NULL CHECK(pyramid_level IN ('TTP','TOOL','NETWORK_HOST_ARTIFACT',"
    "'DOMAIN','IP','HASH')), "
    "data_components_json TEXT NOT NULL, "
    "expected_observation TEXT NOT NULL CHECK(length(expected_observation) BETWEEN 1 AND 1000), "
    "benign_explanation TEXT NOT NULL CHECK(length(benign_explanation) BETWEEN 1 AND 1000), "
    "weakening_conditions_json TEXT NOT NULL, contradiction_conditions_json TEXT NOT NULL, "
    "confidence_level TEXT NOT NULL CHECK(confidence_level IN ('LOW','MODERATE','HIGH')), "
    "confidence_rationale TEXT NOT NULL CHECK(length(confidence_rationale) BETWEEN 1 AND 2000), "
    "scope_environment TEXT NOT NULL CHECK(length(scope_environment) BETWEEN 1 AND 200), "
    "scope_exclusions_json TEXT NOT NULL, "
    "basis_bundle_digest TEXT, basis_ttp_digest TEXT, "
    "input_snapshot_id TEXT NOT NULL REFERENCES input_snapshots(id), "
    "author_kind TEXT NOT NULL CHECK(author_kind IN ('ANALYST','AI')), "
    "author_id TEXT NOT NULL, "
    "generation_run_id TEXT REFERENCES generation_runs(id), "
    "supersedes_id TEXT REFERENCES hypothesis_revisions(id), "
    "revision_digest TEXT NOT NULL, created_at TEXT NOT NULL, "
    "UNIQUE(hypothesis_id, revision), "
    "CHECK(time_bound_end > time_bound_start), "
    "CHECK(basis_bundle_digest IS NULL OR basis_bundle_digest LIKE 'sha256:%'), "
    "CHECK(basis_ttp_digest IS NULL OR basis_ttp_digest LIKE 'sha256:%'), "
    "CHECK(revision_digest LIKE 'sha256:%'), "
    "CHECK(author_kind != 'AI' OR generation_run_id IS NOT NULL))",
    "CREATE INDEX IF NOT EXISTS hypothesis_revisions_hypothesis "
    "ON hypothesis_revisions(hypothesis_id, revision DESC)",
    "CREATE INDEX IF NOT EXISTS hypothesis_revisions_customer "
    "ON hypothesis_revisions(customer_id, created_at DESC)",
    "CREATE TRIGGER IF NOT EXISTS hypothesis_revisions_supersedes_previous "
    "BEFORE INSERT ON hypothesis_revisions WHEN NEW.supersedes_id IS NOT NULL AND NOT EXISTS "
    "(SELECT 1 FROM hypothesis_revisions p WHERE p.id = NEW.supersedes_id "
    "AND p.hypothesis_id = NEW.hypothesis_id AND p.revision = NEW.revision - 1) "
    + _abort("Superseded revision must be the immediately previous revision"),

    "CREATE TABLE IF NOT EXISTS hypothesis_evidence_refs ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, "
    "revision_id TEXT NOT NULL REFERENCES hypothesis_revisions(id), "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "claim_id TEXT NOT NULL, evidence_record_id TEXT NOT NULL, "
    "assessment_id TEXT, assessment_version INTEGER CHECK(assessment_version IS NULL OR "
    "assessment_version >= 1), "
    "assessment_state TEXT NOT NULL CHECK(assessment_state IN ('RATED','NEEDS_EVIDENCE','UNRATED')), "
    "claim_review_state TEXT NOT NULL CHECK(claim_review_state IN ('ACCEPTED','NEEDS_EVIDENCE')), "
    "source_reliability TEXT CHECK(source_reliability IS NULL OR source_reliability IN "
    "('A','B','C','D','E','F')), "
    "information_credibility TEXT CHECK(information_credibility IS NULL OR "
    "information_credibility IN ('1','2','3','4','5','6')), "
    "analyst_confidence TEXT CHECK(analyst_confidence IS NULL OR analyst_confidence IN "
    "('LOW','MODERATE','HIGH')), "
    "origin_key TEXT NOT NULL CHECK(length(origin_key) BETWEEN 3 AND 200), "
    "proposition_independent_lines INTEGER NOT NULL CHECK(proposition_independent_lines >= 0), "
    "item_digest TEXT NOT NULL CHECK(item_digest LIKE 'sha256:%'), created_at TEXT NOT NULL, "
    "UNIQUE(revision_id, claim_id), "
    "CHECK((assessment_id IS NULL) = (source_reliability IS NULL) AND "
    "(assessment_id IS NULL) = (information_credibility IS NULL)))",
    "CREATE INDEX IF NOT EXISTS hypothesis_evidence_refs_hypothesis "
    "ON hypothesis_evidence_refs(hypothesis_id, revision_id)",
    "CREATE INDEX IF NOT EXISTS hypothesis_evidence_refs_claim "
    "ON hypothesis_evidence_refs(customer_id, claim_id)",

    "CREATE TABLE IF NOT EXISTS hypothesis_context_refs ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, "
    "revision_id TEXT NOT NULL UNIQUE REFERENCES hypothesis_revisions(id), "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "pir_id TEXT, pir_revision_id TEXT, "
    "pir_priority TEXT CHECK(pir_priority IS NULL OR pir_priority IN ('P1','P2','P3')), "
    "pir_alignment TEXT NOT NULL CHECK(pir_alignment IN ('ALIGNED','PARTIAL','NOT_ALIGNED','UNKNOWN')), "
    "applicability TEXT NOT NULL CHECK(applicability IN ('MATCHED','PARTIALLY_MATCHED',"
    "'NOT_MATCHED','UNKNOWN')), "
    "assessment_overall TEXT NOT NULL CHECK(assessment_overall IN ('MATCHED',"
    "'PARTIALLY_MATCHED','NOT_MATCHED','UNKNOWN')), "
    "telemetry_feasibility TEXT NOT NULL CHECK(telemetry_feasibility IN ('AVAILABLE',"
    "'PARTIAL','UNAVAILABLE','UNKNOWN')), "
    "inventory_revision_id TEXT, relevance_assessment_id TEXT, "
    "business_impact TEXT CHECK(business_impact IS NULL OR business_impact IN ('MATCHED',"
    "'PARTIALLY_MATCHED','NOT_MATCHED','UNKNOWN')), "
    "exposure_state TEXT NOT NULL CHECK(exposure_state IN ('UNKNOWN','KNOWN','STALE')), "
    "risk_reference TEXT CHECK(risk_reference IS NULL OR length(risk_reference) BETWEEN 1 AND 200), "
    "created_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS hypothesis_context_refs_hypothesis "
    "ON hypothesis_context_refs(hypothesis_id)",
    "CREATE TRIGGER IF NOT EXISTS hypothesis_context_refs_scope_insert "
    "BEFORE INSERT ON hypothesis_context_refs WHEN NEW.pir_revision_id IS NOT NULL AND NOT EXISTS "
    "(SELECT 1 FROM pir_revisions r JOIN pirs p ON p.id=r.pir_id "
    "WHERE r.id=NEW.pir_revision_id AND p.customer_id=NEW.customer_id) "
    + _abort("PIR revision scope is invalid"),
]
M5_SCHEMA += [
    "CREATE TABLE IF NOT EXISTS rubric_assessments ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "specificity INTEGER NOT NULL CHECK(specificity BETWEEN 1 AND 3), "
    "testability INTEGER NOT NULL CHECK(testability BETWEEN 1 AND 3), "
    "falsifiability INTEGER NOT NULL CHECK(falsifiability BETWEEN 1 AND 3), "
    "relevance INTEGER NOT NULL CHECK(relevance BETWEEN 1 AND 3), "
    "pyramid_level_score INTEGER NOT NULL CHECK(pyramid_level_score BETWEEN 1 AND 3), "
    "total_score INTEGER NOT NULL CHECK(total_score BETWEEN 5 AND 15), "
    "threshold_total INTEGER NOT NULL DEFAULT 10, threshold_min INTEGER NOT NULL DEFAULT 2, "
    "passed INTEGER NOT NULL CHECK(passed IN (0,1)), explanation_json TEXT NOT NULL, "
    "assessor_kind TEXT NOT NULL CHECK(assessor_kind IN ('AI','ANALYST')), "
    "assessor_id TEXT NOT NULL, model_id TEXT, prompt_template_version TEXT, "
    "reviews_assessment_id TEXT REFERENCES rubric_assessments(id), created_at TEXT NOT NULL, "
    "CHECK(total_score = specificity + testability + falsifiability + relevance + pyramid_level_score), "
    "CHECK(passed = (CASE WHEN total_score >= threshold_total AND specificity >= threshold_min "
    "AND testability >= threshold_min AND falsifiability >= threshold_min AND relevance >= "
    "threshold_min AND pyramid_level_score >= threshold_min THEN 1 ELSE 0 END)), "
    "CHECK(assessor_kind != 'AI' OR (model_id IS NOT NULL AND prompt_template_version IS NOT NULL)))",
    "CREATE INDEX IF NOT EXISTS rubric_assessments_revision "
    "ON rubric_assessments(revision_id, created_at)",

    "CREATE TABLE IF NOT EXISTS quality_gate_runs ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "run_kind TEXT NOT NULL CHECK(run_kind IN ('CREATE','SUBMIT','APPROVE','REPLAY')), "
    "actor_id TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS quality_gate_results ("
    "id TEXT PRIMARY KEY, gate_run_id TEXT NOT NULL REFERENCES quality_gate_runs(id), "
    "hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "gate_code TEXT NOT NULL, verdict TEXT NOT NULL CHECK(verdict IN " + _in(GATE_VERDICTS) + "), "
    "detail_code TEXT CHECK(detail_code IS NULL OR length(detail_code) BETWEEN 1 AND 100), "
    "created_at TEXT NOT NULL, UNIQUE(gate_run_id, gate_code))",

    "CREATE TABLE IF NOT EXISTS telemetry_assessments ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "data_component TEXT NOT NULL CHECK(length(data_component) BETWEEN 1 AND 200), "
    "log_source_ref TEXT NOT NULL CHECK(length(log_source_ref) BETWEEN 1 AND 200), "
    "visibility TEXT NOT NULL CHECK(visibility IN ('0','1','2','3','4','5','UNKNOWN')), "
    "device_completeness TEXT NOT NULL CHECK(device_completeness IN ('0','1','2','3','4','5','UNKNOWN')), "
    "field_completeness TEXT NOT NULL CHECK(field_completeness IN ('0','1','2','3','4','5','UNKNOWN')), "
    "timeliness TEXT NOT NULL CHECK(timeliness IN ('0','1','2','3','4','5','UNKNOWN')), "
    "parsing_consistency TEXT NOT NULL CHECK(parsing_consistency IN ('0','1','2','3','4','5','UNKNOWN')), "
    "retention TEXT NOT NULL CHECK(retention IN ('0','1','2','3','4','5','UNKNOWN')), "
    "retention_days INTEGER CHECK(retention_days IS NULL OR retention_days >= 0), "
    "required_days INTEGER CHECK(required_days IS NULL OR required_days >= 0), "
    "inventory_revision_id TEXT, evidence_ref TEXT, created_at TEXT NOT NULL, "
    "created_by TEXT NOT NULL, UNIQUE(revision_id, data_component, log_source_ref), "
    "CHECK((visibility = 'UNKNOWN' AND device_completeness = 'UNKNOWN' AND "
    "field_completeness = 'UNKNOWN' AND timeliness = 'UNKNOWN' AND "
    "parsing_consistency = 'UNKNOWN' AND retention = 'UNKNOWN') OR "
    "(inventory_revision_id IS NOT NULL AND evidence_ref IS NOT NULL)))",

    "CREATE TABLE IF NOT EXISTS feasibility_assessments ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "decision TEXT NOT NULL CHECK(decision IN ('GO','CONDITIONAL','NO_GO','UNKNOWN',"
    "'NOT_AUTHORIZED')), "
    "caveat_code TEXT CHECK(caveat_code IS NULL OR length(caveat_code) BETWEEN 1 AND 100), "
    "caveat_note TEXT CHECK(caveat_note IS NULL OR length(caveat_note) BETWEEN 1 AND 1000), "
    "authorization_record_id TEXT, telemetry_summary_json TEXT NOT NULL, "
    "decided_by TEXT NOT NULL, created_at TEXT NOT NULL, "
    "CHECK(decision != 'CONDITIONAL' OR (caveat_code IS NOT NULL AND caveat_note IS NOT NULL)))",
]
M5_SCHEMA += [
    "CREATE TABLE IF NOT EXISTS customer_environment ("
    "id TEXT PRIMARY KEY, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "revision INTEGER NOT NULL CHECK(revision >= 1), "
    "environment_type TEXT NOT NULL CHECK(environment_type IN ('ON_PREM','CLOUD_NATIVE',"
    "'HYBRID','OT','UNKNOWN')), "
    "siem_product TEXT CHECK(siem_product IS NULL OR length(siem_product) BETWEEN 1 AND 100), "
    "siem_version TEXT CHECK(siem_version IS NULL OR length(siem_version) BETWEEN 1 AND 50), "
    "edr_product TEXT CHECK(edr_product IS NULL OR length(edr_product) BETWEEN 1 AND 100), "
    "edr_version TEXT CHECK(edr_version IS NULL OR length(edr_version) BETWEEN 1 AND 50), "
    "retention_days INTEGER CHECK(retention_days IS NULL OR retention_days BETWEEN 0 AND 3650), "
    "telemetry_retention_note TEXT CHECK(telemetry_retention_note IS NULL OR "
    "length(telemetry_retention_note) BETWEEN 1 AND 500), "
    "roe_reference TEXT NOT NULL CHECK(length(roe_reference) BETWEEN 1 AND 200), "
    "data_handling_json TEXT NOT NULL, "
    "escalation_owner TEXT NOT NULL CHECK(length(escalation_owner) BETWEEN 1 AND 200), "
    "data_class TEXT NOT NULL CHECK(data_class IN ('SYNTHETIC','PRODUCTION')), "
    "created_at TEXT NOT NULL, created_by TEXT NOT NULL, "
    "supersedes_id TEXT REFERENCES customer_environment(id), "
    "UNIQUE(customer_id, revision))",
    "CREATE INDEX IF NOT EXISTS customer_environment_customer "
    "ON customer_environment(customer_id, revision DESC)",

    "CREATE TABLE IF NOT EXISTS authorization_records ("
    "id TEXT PRIMARY KEY, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "revision INTEGER NOT NULL CHECK(revision >= 1), "
    "status TEXT NOT NULL CHECK(status IN ('AUTHORIZED','NOT_AUTHORIZED','EXPIRED','PENDING')), "
    "allowed_actions_json TEXT NOT NULL, "
    "valid_from TEXT NOT NULL, valid_until TEXT NOT NULL, "
    "environment_revision_id TEXT NOT NULL REFERENCES customer_environment(id), "
    "created_at TEXT NOT NULL, created_by TEXT NOT NULL, "
    "supersedes_id TEXT REFERENCES authorization_records(id), "
    "UNIQUE(customer_id, revision), CHECK(valid_until >= valid_from))",
    "CREATE INDEX IF NOT EXISTS authorization_records_customer "
    "ON authorization_records(customer_id, revision DESC)",

    "CREATE TABLE IF NOT EXISTS challenge_notes ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "generation_run_id TEXT NOT NULL REFERENCES generation_runs(id), "
    "provider_kind TEXT NOT NULL CHECK(provider_kind IN ('MOCK','LLM')), "
    "provider_id TEXT NOT NULL, model_id TEXT, "
    "prompt_template_version TEXT NOT NULL, output_schema_version TEXT NOT NULL, "
    "policy_version TEXT NOT NULL, note_json TEXT NOT NULL, "
    "note_digest TEXT NOT NULL CHECK(note_digest LIKE 'sha256:%'), created_at TEXT NOT NULL, "
    "UNIQUE(revision_id, generation_run_id))",

    "CREATE TABLE IF NOT EXISTS hypothesis_waivers ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL REFERENCES hypotheses(id), "
    "revision_id TEXT NOT NULL REFERENCES hypothesis_revisions(id), "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "reason_code TEXT NOT NULL CHECK(reason_code = 'CHALLENGE_WAIVER'), "
    "note TEXT NOT NULL CHECK(length(note) BETWEEN 1 AND 2000), "
    "actor_id TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(revision_id))",
]
M5_SCHEMA += [
    "CREATE TABLE IF NOT EXISTS generation_runs ("
    "id TEXT PRIMARY KEY, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "customer_token TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('SINGLE','MULTI')), "
    "run_type TEXT NOT NULL CHECK(run_type IN ('GENERATE','CHALLENGE')), "
    "batch_id TEXT, campaign_group_id TEXT, "
    "trigger_type TEXT NOT NULL CHECK(trigger_type IN " + _in(TRIGGER_TYPES) + "), "
    "trigger_ref TEXT NOT NULL CHECK(length(trigger_ref) BETWEEN 1 AND 200), "
    "provider_kind TEXT NOT NULL CHECK(provider_kind IN ('MOCK','LLM')), "
    "provider_id TEXT NOT NULL, model_id TEXT NOT NULL, "
    "prompt_template_version TEXT NOT NULL, output_schema_version TEXT NOT NULL, "
    "policy_version TEXT NOT NULL, dataset_version TEXT, "
    "input_snapshot_id TEXT REFERENCES input_snapshots(id), "
    "status TEXT NOT NULL CHECK(status IN ('RUNNING','SUCCEEDED','FAILED','REFUSED','TIMED_OUT')), "
    "error_code TEXT CHECK(error_code IS NULL OR length(error_code) BETWEEN 1 AND 100), "
    "token_input INTEGER CHECK(token_input IS NULL OR token_input >= 0), "
    "token_output INTEGER CHECK(token_output IS NULL OR token_output >= 0), "
    "duration_ms INTEGER CHECK(duration_ms IS NULL OR duration_ms >= 0), "
    "created_at TEXT NOT NULL, created_by TEXT NOT NULL, finished_at TEXT, "
    "CHECK(provider_kind != 'MOCK' OR (dataset_version IS NOT NULL AND "
    "model_id = 'mock:' || dataset_version)))",
    "CREATE UNIQUE INDEX IF NOT EXISTS generation_runs_token ON generation_runs(customer_token)",
    "CREATE UNIQUE INDEX IF NOT EXISTS generation_runs_one_running "
    "ON generation_runs(customer_id) WHERE status = 'RUNNING'",
    "CREATE INDEX IF NOT EXISTS generation_runs_actor_window "
    "ON generation_runs(customer_id, created_by, created_at)",
    "CREATE INDEX IF NOT EXISTS generation_runs_batch "
    "ON generation_runs(batch_id) WHERE batch_id IS NOT NULL",

    "CREATE TABLE IF NOT EXISTS input_snapshots ("
    "id TEXT PRIMARY KEY, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "schema_version TEXT NOT NULL CHECK(schema_version = 'm5.input-snapshot.v1'), "
    "bundle_schema_version TEXT NOT NULL CHECK(bundle_schema_version = 'm4.assessment-bundle.v1'), "
    "bundle_digest TEXT, "
    "egress_payload_digest TEXT NOT NULL CHECK(egress_payload_digest LIKE 'sha256:%'), "
    "local_context_digest TEXT NOT NULL CHECK(local_context_digest LIKE 'sha256:%'), "
    "snapshot_digest TEXT NOT NULL CHECK(snapshot_digest LIKE 'sha256:%'), "
    "egress_payload_json TEXT NOT NULL, "
    "claim_count INTEGER NOT NULL CHECK(claim_count BETWEEN 0 AND 200), "
    "model_id TEXT NOT NULL, prompt_template_version TEXT NOT NULL, "
    "output_schema_version TEXT NOT NULL, policy_version TEXT NOT NULL, "
    "dataset_version TEXT, created_at TEXT NOT NULL, "
    "CHECK(bundle_digest IS NULL OR bundle_digest LIKE 'sha256:%'))",

    "CREATE TABLE IF NOT EXISTS hypothesis_reviews ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "from_state TEXT CHECK(from_state IS NULL OR from_state IN " + _in(HYPOTHESIS_STATES) + "), "
    "to_state TEXT NOT NULL CHECK(to_state IN " + _in(HYPOTHESIS_STATES) + "), "
    "decision TEXT NOT NULL CHECK(decision IN " + _in(REVIEW_DECISIONS) + "), "
    "reason_code TEXT CHECK(reason_code IS NULL OR length(reason_code) BETWEEN 1 AND 100), "
    "note TEXT CHECK(note IS NULL OR length(note) BETWEEN 1 AND 2000), "
    "acknowledged_caveats_json TEXT, supersede_target_id TEXT REFERENCES hypotheses(id), "
    "actor_id TEXT NOT NULL, request_id TEXT NOT NULL, created_at TEXT NOT NULL, "
    "CHECK(from_state IS NOT NULL OR decision = 'CREATE'), "
    "CHECK(decision NOT IN ('REJECT','REQUEST_EVIDENCE','MARK_DATA_GAP') OR "
    "(reason_code IS NOT NULL AND note IS NOT NULL)))",
    "CREATE INDEX IF NOT EXISTS hypothesis_reviews_hypothesis "
    "ON hypothesis_reviews(hypothesis_id, created_at, id)",

    "CREATE TABLE IF NOT EXISTS hypothesis_handoffs ("
    "id TEXT PRIMARY KEY, hypothesis_id TEXT NOT NULL, revision_id TEXT NOT NULL, "
    "customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), "
    "handoff_code TEXT NOT NULL CHECK(handoff_code = 'M6_HUNT_PLANNING'), "
    "snapshot_digest TEXT NOT NULL, revision_digest TEXT NOT NULL, "
    "approved_by TEXT NOT NULL, created_at TEXT NOT NULL, "
    "UNIQUE(revision_id, handoff_code))",
]

for _table in ("hypothesis_revisions", "hypothesis_evidence_refs", "hypothesis_context_refs",
               "rubric_assessments", "quality_gate_runs", "quality_gate_results",
               "telemetry_assessments", "feasibility_assessments", "customer_environment",
               "authorization_records", "challenge_notes", "hypothesis_waivers",
               "generation_runs", "input_snapshots", "hypothesis_reviews",
               "hypothesis_handoffs"):
    M5_SCHEMA.extend(_append_only(_table))
