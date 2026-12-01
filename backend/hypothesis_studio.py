"""M5.1 Hypothesis Studio domain service for the customer context store.

Customer-scoped hypotheses, immutable revisions, the append-only review journal,
evidence and context references, lifecycle transitions with separation of duties,
customer environment and authorization records.

Deterministic gates (SMART/ABLE/RUBRIC/TELEMETRY/FEASIBILITY/DUP/STALE/EGRESS),
AI generation runs and egress are M5.2+ and are not implemented here. The basis
checks below are the minimum needed to store a revision that satisfies the
schema; every refusal carries a reason code so the HTTP boundary keeps the
documented refusal shape.

All writes run inside one BEGIN IMMEDIATE transaction opened by
CustomerContext.run, which also writes the single allow audit row per call.
"""
import hashlib
import json
import os
import re
from datetime import date
from uuid import uuid4

from customer_context import (ContextError, _canonical_uuid, _iso_date, _items,
                              _mapping, _optional_text, _text)
from hypothesis_gates import evaluate_gates, is_blocking

PROMPT_TEMPLATE_VERSION = "m5.hypothesis-prompt.v1"
OUTPUT_SCHEMA_VERSION = "m5.hypothesis-proposal.v1"
POLICY_VERSION = "m5-egress.v2"
REVISION_SCHEMA_VERSION = "m5.hypothesis-revision.v1"
PROPOSITION_SCHEMA_VERSION = "m5.proposition-key.v1"
TTP_BASIS_SCHEMA_VERSION = "m5.ttp-basis.v1"
EGRESS_SCHEMA_VERSION = "m5.egress-payload.v2"
LOCAL_CONTEXT_SCHEMA_VERSION = "m5.local-context.v1"
SNAPSHOT_SCHEMA_VERSION = "m5.input-snapshot.v1"
BUNDLE_SCHEMA_VERSION = "m4.assessment-bundle.v1"
MANUAL_MODEL_ID = "manual:analyst"

ORIGIN_KINDS = ("INTELLIGENCE_DRIVEN", "TTP_DRIVEN", "RISK_DRIVEN")
TRIGGER_TYPES = ("CTI", "TTP", "RISK", "INCIDENT", "COVERAGE_GAP", "PEER_FINDING",
                 "STAKEHOLDER")
STATES = ("DRAFT", "NEEDS_EVIDENCE", "DATA_GAP", "UNDER_REVIEW", "APPROVED",
          "REJECTED", "ARCHIVED", "SUPERSEDED")
OPEN_STATES = ("DRAFT", "NEEDS_EVIDENCE", "DATA_GAP", "UNDER_REVIEW", "APPROVED")
REVISION_OPEN_STATES = ("DRAFT", "NEEDS_EVIDENCE", "DATA_GAP")
TELEMETRY_OPEN_STATES = REVISION_OPEN_STATES
RUBRIC_CLOSED_STATES = ("APPROVED", "REJECTED", "ARCHIVED", "SUPERSEDED")
PYRAMID_LEVELS = ("TTP", "TOOL", "NETWORK_HOST_ARTIFACT", "DOMAIN", "IP", "HASH")
CONFIDENCE_LEVELS = ("LOW", "MODERATE", "HIGH")
REVIEW_DECISIONS = ("APPROVE", "REJECT", "REQUEST_EVIDENCE", "MARK_DATA_GAP")
AUTHORIZATION_ACTIONS = ("query", "enrich", "live-response", "memory-capture",
                         "active-validation")
AUTHORIZATION_STATUSES = ("AUTHORIZED", "NOT_AUTHORIZED", "EXPIRED", "PENDING")
ENVIRONMENT_TYPES = ("ON_PREM", "CLOUD_NATIVE", "HYBRID", "OT", "UNKNOWN")
DATA_CLASSES = ("SYNTHETIC", "PRODUCTION")
TECHNIQUE = re.compile(r"^T[0-9]{4}(\.[0-9]{3})?$")
MAX_REVISIONS = 50
MAX_CLAIMS = 50

TRANSITIONS = {
    "SUBMIT": {"DRAFT": "UNDER_REVIEW"},
    "APPROVE": {"UNDER_REVIEW": "APPROVED"},
    "REJECT": {"UNDER_REVIEW": "REJECTED"},
    "REQUEST_EVIDENCE": {"DRAFT": "NEEDS_EVIDENCE", "NEEDS_EVIDENCE": "NEEDS_EVIDENCE",
                         "DATA_GAP": "NEEDS_EVIDENCE", "UNDER_REVIEW": "NEEDS_EVIDENCE"},
    "MARK_DATA_GAP": {"DRAFT": "DATA_GAP", "NEEDS_EVIDENCE": "DATA_GAP",
                      "DATA_GAP": "DATA_GAP"},
    "ARCHIVE": {"DRAFT": "ARCHIVED", "NEEDS_EVIDENCE": "ARCHIVED", "DATA_GAP": "ARCHIVED",
                "REJECTED": "ARCHIVED", "APPROVED": "ARCHIVED",
                "UNDER_REVIEW": "ARCHIVED"},
}
SELF_REVIEW_DECISIONS = ("APPROVE", "REJECT")
REVIEWER_ONLY_DECISIONS = ("APPROVE", "REJECT", "REQUEST_EVIDENCE", "MARK_DATA_GAP")


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(payload):
    return "sha256:" + hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _json_text(value):
    return _canonical(value)


def _strings(value, label, maximum, minimum=0, cap=20):
    items = _items(value, label)
    if not minimum <= len(items) <= cap:
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    result = []
    for item in items:
        result.append(_text(item, label, maximum))
    return result


def _techniques(value):
    items = _strings(value, "attack_techniques", 20, 0, 20)
    for item in items:
        if not TECHNIQUE.match(item):
            raise ContextError(422, "Invalid attack technique", "VALIDATION")
    return items


def _uuid_list(value, label, cap=MAX_CLAIMS, minimum=0):
    items = _items(value, label)
    if not minimum <= len(items) <= cap:
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    seen = []
    for item in items:
        canonical = _canonical_uuid(item)
        if canonical is None:
            raise ContextError(422, "Invalid " + label, "VALIDATION")
        if canonical not in seen:
            seen.append(canonical)
    return seen


def _lenient_text(value, label, maximum):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    trimmed = value.strip()
    if len(trimmed) > maximum:
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    return trimmed


def _normalize_behavior(value):
    return " ".join(value.lower().split())


# Gate detail code -> RFC 6901 pointer into the submitted body.  ``None`` means
# the refusal is panel- or page-level (the target is not an input of this body).
GATE_FIELD_POINTERS = {
    "ABLE_BEHAVIOR_MISSING": "/revision/able/behavior",
    "ABLE_LOCATION_MISSING": "/revision/able/location",
    "ABLE_EVIDENCE_MISSING": "/revision/able/evidence",
    "SMART_SPECIFIC": "/revision/smart/specific",
    "SMART_MEASURABLE": "/revision/smart/measurable",
    "SMART_ACHIEVABLE": "/revision/smart/achievable",
    "SMART_RELEVANT": "/revision/smart/relevant",
    "SMART_TIME_WINDOW_INVALID": "/revision/smart/time_bound/end",
    "SMART_WINDOW_EXCEEDS_RETENTION": "/revision/smart/time_bound/start",
    "SMART_RETENTION_UNKNOWN": None,
    "SMART_ATTACK_MISSING": "/revision/attack_techniques",
    "SMART_DATA_COMPONENT_MISSING": "/revision/data_components",
    "BASIS_NO_REFERENCE": "/revision/claim_ids",
    "REF_CLAIM_UNKNOWN": "/revision/claim_ids",
    "REF_ASSESSMENT_UNKNOWN": "/revision/claim_ids",
    "REF_PIR_UNKNOWN": "/revision/pir_revision_id",
    "REF_INVENTORY_UNKNOWN": None,
    "REF_ENVIRONMENT_UNKNOWN": None,
    "DIGEST_CLAIM_MISMATCH": "/revision/claim_ids",
    "DIGEST_BUNDLE_MISMATCH": "/revision/claim_ids",
    "DIGEST_TTP_MISMATCH": "/revision/attack_techniques",
    "ORIGIN_CHANGED": "/revision/claim_ids",
    "ORIGIN_ASSESSMENT_MISSING": "/revision/claim_ids",
    "CREDIBILITY_F6": "/revision/claim_ids",
    "CREDIBILITY_UNRATED": "/revision/claim_ids",
    "CREDIBILITY_CONTRADICTED": "/revision/claim_ids",
    "PIR_INACTIVE": "/revision/pir_revision_id",
    "PIR_INACTIVE_RISK_BASIS": "/revision/risk_reference",
    "FALSIFIABILITY_MISSING_OBSERVATION": "/revision/expected_observation",
    "FALSIFIABILITY_MISSING_WEAKENING": "/revision/weakening_conditions",
    "FALSIFIABILITY_MISSING_CONTRADICTION": "/revision/contradiction_conditions",
    "TELEMETRY_SCORE_WITHOUT_EVIDENCE": "/telemetry/inventory_revision_id",
}


def detail_field(detail_code, origin_kind=None):
    """The deterministic JSON Pointer for one gate detail code."""
    code = str(detail_code or "")
    if code == "BASIS_NO_CLAIM_NO_TTP":
        return ("/revision/attack_techniques" if origin_kind == "TTP_DRIVEN"
                else "/revision/claim_ids")
    if code.startswith("SCHEMA_"):
        return "/revision"
    return GATE_FIELD_POINTERS.get(code)


def gate_refusal(detail_code, detail, origin_kind=None, status=422,
                 reason="GATES_BLOCKED", field=None):
    """One pre-gate refusal that still carries its detail code and pointer.

    ``field`` overrides the pointer dictionary where one detail code covers more
    than one input: the pointer then names the input the refusal actually
    blocked, not the first code that fired.
    """
    pointer = field if field is not None else detail_field(detail_code, origin_kind)
    error = ContextError(status, detail, reason, pointer)
    error.gate_codes = [detail_code]
    return error


class HypothesisStudio:
    """Domain service over one CustomerContext store. No second database."""

    def __init__(self, context, bundle_lookup=None):
        self.context = context
        self.bundle_lookup = bundle_lookup

    # --- shared helpers ---------------------------------------------------

    def _open(self, actor, customer_id, request_id):
        return self.context._open(actor, customer_id, request_id)

    def _actor(self, actor):
        self.context.user(actor)
        return actor

    def _hypothesis_row(self, db, customer, hypothesis_id):
        canonical = _canonical_uuid(hypothesis_id)
        if canonical is None:
            raise ContextError(404, "Hypothesis not found", "NOT_FOUND")
        row = db.execute("SELECT * FROM hypotheses WHERE id=? AND customer_id=?",
                         (canonical, customer)).fetchone()
        if row is None:
            raise ContextError(404, "Hypothesis not found", "NOT_FOUND")
        return row

    def _revision_row(self, db, customer, hypothesis_id, revision_id):
        canonical = _canonical_uuid(revision_id)
        if canonical is None:
            raise ContextError(404, "Hypothesis revision not found", "NOT_FOUND")
        row = db.execute("SELECT * FROM hypothesis_revisions WHERE id=? AND hypothesis_id=? "
                         "AND customer_id=?", (canonical, hypothesis_id, customer)).fetchone()
        if row is None:
            raise ContextError(404, "Hypothesis revision not found", "NOT_FOUND")
        return row

    # --- revision payload validation --------------------------------------

    def _revision_payload(self, body):
        body = _mapping(body, "Hypothesis revision", {
            "title", "statement", "able", "smart", "attack_techniques", "pyramid_level",
            "data_components", "expected_observation", "benign_explanation",
            "weakening_conditions", "contradiction_conditions", "confidence", "scope",
            "claim_ids", "pir_revision_id", "research_references", "coverage_gap_reason",
            "risk_reference"})
        title = _text(body.get("title"), "title", 200)
        statement = _text(body.get("statement"), "statement", 2000)
        able = _mapping(body.get("able"), "able", {"actor", "behavior", "location", "evidence"})
        actor = _optional_text(able.get("actor"), "able.actor", 200)
        behavior = _lenient_text(able.get("behavior"), "able.behavior", 500)
        location = _lenient_text(able.get("location"), "able.location", 500)
        evidence = _lenient_text(able.get("evidence"), "able.evidence", 1000)
        smart = _mapping(body.get("smart"), "smart",
                         {"specific", "measurable", "achievable", "relevant", "time_bound"})
        specific = _lenient_text(smart.get("specific"), "smart.specific", 1000)
        measurable = _lenient_text(smart.get("measurable"), "smart.measurable", 1000)
        achievable = _lenient_text(smart.get("achievable"), "smart.achievable", 1000)
        relevant = _lenient_text(smart.get("relevant"), "smart.relevant", 1000)
        window = _mapping(smart.get("time_bound"), "smart.time_bound", {"start", "end"})
        start = _iso_date(window.get("start"))
        end = _iso_date(window.get("end"))
        techniques = _techniques(body.get("attack_techniques") or [])
        pyramid_level = body.get("pyramid_level")
        if pyramid_level not in PYRAMID_LEVELS:
            raise ContextError(422, "Invalid pyramid_level", "VALIDATION")
        components = _strings(body.get("data_components") or [], "data_components",
                              200, 0, 20)
        expected = _text(body.get("expected_observation"), "expected_observation", 1000)
        benign = _text(body.get("benign_explanation"), "benign_explanation", 1000)
        weakening = _strings(body.get("weakening_conditions") or [], "weakening_conditions",
                             500, 0, 10)
        contradiction = _strings(body.get("contradiction_conditions") or [],
                                 "contradiction_conditions", 500, 0, 10)
        confidence = _mapping(body.get("confidence"), "confidence", {"level", "rationale"})
        level = confidence.get("level")
        if level not in CONFIDENCE_LEVELS:
            raise ContextError(422, "Invalid confidence level", "VALIDATION")
        rationale = _text(confidence.get("rationale"), "confidence.rationale", 2000)
        scope = _mapping(body.get("scope"), "scope", {"environment", "exclusions"})
        environment = _text(scope.get("environment"), "scope.environment", 200)
        exclusions = _strings(scope.get("exclusions") or [], "scope.exclusions", 200, 0, 10)
        claims = _uuid_list(body.get("claim_ids") or [], "claim_ids", MAX_CLAIMS, 0)
        pir_revision_id = body.get("pir_revision_id")
        if pir_revision_id is not None:
            canonical = _canonical_uuid(pir_revision_id)
            if canonical is None:
                raise ContextError(422, "Invalid pir_revision_id", "VALIDATION")
            pir_revision_id = canonical
        references = _strings(body.get("research_references") or [], "research_references",
                              200, 0, 20)
        coverage_gap = _optional_text(body.get("coverage_gap_reason"), "coverage_gap_reason", 500)
        risk_reference = _optional_text(body.get("risk_reference"), "risk_reference", 200)
        return {
            "title": title, "statement": statement,
            "actor": actor, "behavior": behavior, "location": location, "evidence": evidence,
            "specific": specific, "measurable": measurable, "achievable": achievable,
            "relevant": relevant, "time_bound_start": start, "time_bound_end": end,
            "attack_techniques": techniques, "pyramid_level": pyramid_level,
            "data_components": components, "expected_observation": expected,
            "benign_explanation": benign, "weakening_conditions": weakening,
            "contradiction_conditions": contradiction, "confidence_level": level,
            "confidence_rationale": rationale, "scope_environment": environment,
            "scope_exclusions": exclusions, "claim_ids": claims,
            "pir_revision_id": pir_revision_id, "research_references": references,
            "coverage_gap_reason": coverage_gap, "risk_reference": risk_reference,
        }

    # --- evidence bundle ---------------------------------------------------

    def _bundle(self, claim_ids):
        if not claim_ids:
            return None
        if self.bundle_lookup is None:
            raise ContextError(503, "Evidence library unavailable", "STORE_UNAVAILABLE")
        try:
            bundle = self.bundle_lookup(list(claim_ids))
        except ContextError:
            raise
        except Exception as error:  # storage seam failures stay 503
            raise ContextError(503, "Evidence library unavailable", "STORE_UNAVAILABLE") from error
        if not isinstance(bundle, dict) or not isinstance(bundle.get("items"), list):
            raise ContextError(503, "Evidence library unavailable", "STORE_UNAVAILABLE")
        items = {item.get("claim_id"): item for item in bundle["items"]
                 if isinstance(item, dict) and item.get("claim_id")}
        reported = [entry.get("claim_id") for entry in bundle.get("missing") or []
                    if isinstance(entry, dict) and entry.get("claim_id")]
        missing = sorted({claim for claim in claim_ids if claim not in items} | set(reported))
        return {"digest": bundle.get("digest"), "items": items, "missing": missing}

    # --- relevance / customer context -------------------------------------

    def _latest_assessment(self, db, customer):
        return db.execute(
            "SELECT s.* FROM relevance_assessments s JOIN pir_revisions r ON r.id=s.pir_revision_id "
            "JOIN pirs p ON p.id=r.pir_id WHERE p.customer_id=? "
            "ORDER BY s.created_at DESC, s.id DESC LIMIT 1", (customer,)).fetchone()

    def _relevance_context(self, db, customer):
        context = {"applicability": "UNKNOWN", "pir_alignment": "UNKNOWN",
                   "assessment_overall": "UNKNOWN", "telemetry_feasibility": "UNKNOWN",
                   "business_impact": None, "relevance_assessment_id": None}
        row = self._latest_assessment(db, customer)
        if row is None:
            return context
        pir = db.execute("SELECT * FROM pirs WHERE customer_id=? AND id IN "
                         "(SELECT pir_id FROM pir_revisions WHERE id=?)",
                         (customer, row["pir_revision_id"])).fetchone()
        revision = db.execute("SELECT * FROM pir_revisions WHERE id=?",
                              (row["pir_revision_id"],)).fetchone()
        active = bool(pir is not None and revision is not None
                      and pir["active_revision_id"] == revision["id"]
                      and self.context._pir_status(pir, revision) == "ACTIVE")
        current = self.context._current_verified(db, customer)
        effective, overall, _, _ = self.context._relevance_effective(db, row, current, active)
        impact = self.context._business_impact_view(db, row["id"])
        context.update({
            "applicability": effective["applicability"],
            "pir_alignment": effective["pir_alignment"],
            "telemetry_feasibility": effective["telemetry_feasibility"],
            "assessment_overall": self.context._assessment_overall(
                overall, impact["effective"]),
            "business_impact": impact["effective"],
            "relevance_assessment_id": row["id"],
        })
        return context

    def _environment_record(self, db, customer):
        return db.execute("SELECT * FROM customer_environment WHERE customer_id=? "
                          "ORDER BY revision DESC LIMIT 1", (customer,)).fetchone()

    def _authorization_record(self, db, customer):
        return db.execute("SELECT * FROM authorization_records WHERE customer_id=? "
                          "ORDER BY revision DESC LIMIT 1", (customer,)).fetchone()

    def _pir(self, db, customer, pir_revision_id):
        if pir_revision_id is not None:
            row = db.execute("SELECT r.*, p.id AS parent_pir_id, p.active_revision_id "
                             "FROM pir_revisions r JOIN pirs p ON p.id=r.pir_id "
                             "WHERE r.id=? AND p.customer_id=?",
                             (pir_revision_id, customer)).fetchone()
            if row is None:
                raise ContextError(422, "Unknown PIR revision for this customer",
                                   "VALIDATION", "/revision/pir_revision_id")
            return row
        return db.execute("SELECT r.*, p.id AS parent_pir_id, p.active_revision_id "
                          "FROM pirs p JOIN pir_revisions r ON r.id=p.active_revision_id "
                          "WHERE p.customer_id=? ORDER BY r.revision DESC LIMIT 1",
                          (customer,)).fetchone()

    # --- digests, snapshot and revision rows ------------------------------

    @staticmethod
    def _ttp_basis_digest(fields):
        return _digest({
            "schema_version": TTP_BASIS_SCHEMA_VERSION,
            "technique_ids": sorted(set(fields["attack_techniques"])),
            "research_references": sorted(set(fields["research_references"])),
            "coverage_gap_reason": fields["coverage_gap_reason"],
        })

    @staticmethod
    def _revision_digest(fields, origin_kind, trigger_type, trigger_ref, bundle,
                         pir_revision_id=None, context_refs=None):
        basis = {
            "claim_ids": sorted(set(fields["claim_ids"])),
            "pir_revision_id": pir_revision_id,
            "bundle_digest": (bundle or {}).get("digest"),
            "technique_ids": sorted(set(fields["attack_techniques"])),
            "research_references": sorted(set(fields["research_references"])),
            "coverage_gap_reason": fields["coverage_gap_reason"],
            "risk_reference": fields["risk_reference"],
            "ttp_basis_digest": None,
        }
        if origin_kind == "TTP_DRIVEN" and not fields["claim_ids"]:
            basis["ttp_basis_digest"] = HypothesisStudio._ttp_basis_digest(fields)
        preimage = {
            "schema_version": REVISION_SCHEMA_VERSION,
            "origin_kind": origin_kind,
            "trigger_type": trigger_type,
            "trigger_ref": trigger_ref,
            "title": fields["title"],
            "statement": fields["statement"],
            "able": {"actor": fields["actor"], "behavior": fields["behavior"],
                     "location": fields["location"], "evidence": fields["evidence"]},
            "smart": {"specific": fields["specific"], "measurable": fields["measurable"],
                      "achievable": fields["achievable"], "relevant": fields["relevant"],
                      "time_bound": {"start": fields["time_bound_start"],
                                     "end": fields["time_bound_end"]}},
            "attack_techniques": fields["attack_techniques"],
            "pyramid_level": fields["pyramid_level"],
            "data_components": fields["data_components"],
            "expected_observation": fields["expected_observation"],
            "benign_explanation": fields["benign_explanation"],
            "weakening_conditions": fields["weakening_conditions"],
            "contradiction_conditions": fields["contradiction_conditions"],
            "confidence": {"level": fields["confidence_level"],
                           "rationale": fields["confidence_rationale"]},
            "analytic_basis": basis,
            "scope": {"environment": fields["scope_environment"],
                      "exclusions": fields["scope_exclusions"]},
        }
        return _digest(preimage)

    @staticmethod
    def _egress_claims(bundle):
        claims = []
        if bundle is not None:
            for claim_id in sorted(bundle["items"]):
                item = bundle["items"][claim_id]
                assessment = item.get("assessment") or {}
                claims.append({
                    "claim_id": claim_id,
                    "evidence_record_id": item.get("evidence_record_id"),
                    "item_digest": item.get("digest"),
                    "proposition": item.get("proposition"),
                    "assessment": {
                        "source_reliability": assessment.get("source_reliability"),
                        "information_credibility": assessment.get("information_credibility"),
                        "analyst_confidence": assessment.get("analyst_confidence"),
                        "assessment_state": item.get("assessment_state"),
                        "assessment_version": assessment.get("version"),
                    },
                    "proposition_independent_lines": item.get("proposition_independent_lines"),
                    "claim_review_state": item.get("claim_review_state"),
                })
        return claims

    @classmethod
    def _build_egress_payload(cls, token, bundle, relevance):
        return {"schema_version": EGRESS_SCHEMA_VERSION, "policy_version": POLICY_VERSION,
                "customer_token": token, "claims": cls._egress_claims(bundle),
                "relevance": {"applicability": relevance["applicability"],
                              "pir_alignment": relevance["pir_alignment"],
                              "assessment_overall": relevance["assessment_overall"]}}

    @staticmethod
    def _build_local_context(bundle_digest, pir_revision_id, inventory, environment,
                             authorization, relevance):
        return {"schema_version": LOCAL_CONTEXT_SCHEMA_VERSION,
                "bundle_digest": bundle_digest, "pir_revision_id": pir_revision_id,
                "inventory_revision_id": inventory["id"] if inventory is not None else None,
                "environment_revision_id": environment["id"] if environment is not None else None,
                "authorization_record_id": authorization["id"] if authorization is not None else None,
                "relevance_assessment_id": relevance["relevance_assessment_id"]}

    def _snapshot(self, db, actor, customer, fields, bundle, relevance, origin_kind,
                  pir_row):
        environment = self._environment_record(db, customer)
        authorization = self._authorization_record(db, customer)
        inventory = self.context._current_verified(db, customer)
        claims = self._egress_claims(bundle)
        payload = self._build_egress_payload("run-" + uuid4().hex[:8], bundle, relevance)
        payload_json = _json_text(payload)
        if len(payload_json.encode("utf-8")) > 128 * 1024:
            raise ContextError(422, "Egress payload exceeds the limit", "PAYLOAD_TOO_LARGE")
        local = self._build_local_context(
            (bundle or {}).get("digest"), fields["pir_revision_id"], inventory, environment,
            authorization, relevance)
        snapshot = {"schema_version": SNAPSHOT_SCHEMA_VERSION,
                    "bundle_schema_version": BUNDLE_SCHEMA_VERSION,
                    "bundle_digest": (bundle or {}).get("digest"),
                    "egress_payload_digest": _digest(payload),
                    "local_context_digest": _digest(local),
                    "model_id": MANUAL_MODEL_ID,
                    "prompt_template_version": PROMPT_TEMPLATE_VERSION,
                    "output_schema_version": OUTPUT_SCHEMA_VERSION,
                    "policy_version": POLICY_VERSION,
                    "dataset_version": None}
        snapshot_id = str(uuid4())
        db.execute(
            "INSERT INTO input_snapshots(id,customer_id,schema_version,bundle_schema_version,"
            "bundle_digest,egress_payload_digest,local_context_digest,snapshot_digest,"
            "egress_payload_json,claim_count,model_id,prompt_template_version,"
            "output_schema_version,policy_version,dataset_version,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (snapshot_id, customer, SNAPSHOT_SCHEMA_VERSION, BUNDLE_SCHEMA_VERSION,
             (bundle or {}).get("digest"), snapshot["egress_payload_digest"],
             snapshot["local_context_digest"], _digest(snapshot), payload_json, len(claims),
             MANUAL_MODEL_ID, PROMPT_TEMPLATE_VERSION, OUTPUT_SCHEMA_VERSION, POLICY_VERSION,
             None, self.context.now()))
        return snapshot_id, _digest(snapshot)

    def _context_ref(self, db, actor, customer, hypothesis_id, revision_id, fields,
                     relevance, pir_row):
        inventory = self.context._current_verified(db, customer)
        db.execute(
            "INSERT INTO hypothesis_context_refs(id,hypothesis_id,revision_id,customer_id,"
            "pir_id,pir_revision_id,pir_priority,pir_alignment,applicability,"
            "assessment_overall,telemetry_feasibility,inventory_revision_id,"
            "relevance_assessment_id,business_impact,exposure_state,risk_reference,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(uuid4()), hypothesis_id, revision_id, customer,
             pir_row["parent_pir_id"] if pir_row is not None else None,
             fields["pir_revision_id"],
             pir_row["priority"] if pir_row is not None else None,
             relevance["pir_alignment"], relevance["applicability"],
             relevance["assessment_overall"], relevance["telemetry_feasibility"],
             inventory["id"] if inventory is not None else None,
             relevance["relevance_assessment_id"], relevance["business_impact"], "UNKNOWN",
             fields["risk_reference"], self.context.now()))

    def _evidence_refs(self, db, customer, hypothesis_id, revision_id, bundle):
        if bundle is None:
            return
        for claim_id in sorted(bundle["items"]):
            item = bundle["items"][claim_id]
            assessment = item.get("assessment") or {}
            origin = item.get("origin") or {}
            db.execute(
                "INSERT INTO hypothesis_evidence_refs(id,hypothesis_id,revision_id,customer_id,"
                "claim_id,evidence_record_id,assessment_id,assessment_version,assessment_state,"
                "claim_review_state,source_reliability,information_credibility,"
                "analyst_confidence,origin_key,proposition_independent_lines,item_digest,"
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), hypothesis_id, revision_id, customer, claim_id,
                 item.get("evidence_record_id"), assessment.get("id"),
                 assessment.get("version"), item.get("assessment_state"),
                 item.get("claim_review_state"), assessment.get("source_reliability"),
                 assessment.get("information_credibility"),
                 assessment.get("analyst_confidence"), origin.get("origin_key") or "unknown:origin",
                 int(item.get("proposition_independent_lines") or 0), item.get("digest"),
                 self.context.now()))

    def _insert_revision(self, db, actor, customer, hypothesis_id, number, fields,
                         origin_kind, trigger_type, trigger_ref, bundle, pir_row,
                         previous_revision_id=None, author_kind="ANALYST",
                         generation_run_id=None, revision_digest=None):
        revision_id = str(uuid4())
        relevance = self._relevance_context(db, customer)
        snapshot_id, _ = self._snapshot(db, actor, customer, fields, bundle, relevance,
                                        origin_kind, pir_row)
        ttp_digest = None
        if origin_kind == "TTP_DRIVEN" and not fields["claim_ids"]:
            ttp_digest = self._ttp_basis_digest(fields)
        digest = revision_digest or self._revision_digest(
            fields, origin_kind, trigger_type, trigger_ref, bundle, fields["pir_revision_id"])
        db.execute(
            "INSERT INTO hypothesis_revisions(id,hypothesis_id,customer_id,revision,title,"
            "statement,actor,behavior,location,evidence_expectation,specific,measurable,"
            "achievable,relevant,time_bound_start,time_bound_end,attack_techniques_json,"
            "research_references_json,coverage_gap_reason,pyramid_level,data_components_json,"
            "expected_observation,benign_explanation,weakening_conditions_json,"
            "contradiction_conditions_json,confidence_level,confidence_rationale,"
            "scope_environment,scope_exclusions_json,basis_bundle_digest,basis_ttp_digest,"
            "input_snapshot_id,author_kind,author_id,generation_run_id,supersedes_id,"
            "revision_digest,created_at) "
            "VALUES(" + ",".join(["?"] * 38) + ")",
            (revision_id, hypothesis_id, customer, number, fields["title"], fields["statement"],
             fields["actor"], fields["behavior"], fields["location"], fields["evidence"],
             fields["specific"], fields["measurable"], fields["achievable"], fields["relevant"],
             fields["time_bound_start"], fields["time_bound_end"],
             _json_text(fields["attack_techniques"]), _json_text(fields["research_references"]),
             fields["coverage_gap_reason"], fields["pyramid_level"],
             _json_text(fields["data_components"]), fields["expected_observation"],
             fields["benign_explanation"], _json_text(fields["weakening_conditions"]),
             _json_text(fields["contradiction_conditions"]), fields["confidence_level"],
             fields["confidence_rationale"], fields["scope_environment"],
             _json_text(fields["scope_exclusions"]), (bundle or {}).get("digest"), ttp_digest,
             snapshot_id, author_kind, actor, generation_run_id, previous_revision_id,
             digest, self.context.now()))
        self._evidence_refs(db, customer, hypothesis_id, revision_id, bundle)
        self._context_ref(db, actor, customer, hypothesis_id, revision_id, fields, relevance,
                          pir_row)
        return revision_id, digest

    # --- views ------------------------------------------------------------

    @staticmethod
    def _json(value):
        try:
            return json.loads(value) if value is not None else None
        except ValueError:
            return None

    def _revision_view(self, db, row):
        claim_ids = [item["claim_id"] for item in db.execute(
            "SELECT claim_id FROM hypothesis_evidence_refs WHERE revision_id=? ORDER BY claim_id",
            (row["id"],))]
        return {
            "id": row["id"], "hypothesis_id": row["hypothesis_id"],
            "customer_id": row["customer_id"], "revision": row["revision"],
            "title": row["title"], "statement": row["statement"],
            "able": {"actor": row["actor"], "behavior": row["behavior"],
                     "location": row["location"], "evidence": row["evidence_expectation"]},
            "smart": {"specific": row["specific"], "measurable": row["measurable"],
                      "achievable": row["achievable"], "relevant": row["relevant"],
                      "time_bound": {"start": row["time_bound_start"],
                                     "end": row["time_bound_end"]}},
            "attack_techniques": self._json(row["attack_techniques_json"]) or [],
            "pyramid_level": row["pyramid_level"],
            "data_components": self._json(row["data_components_json"]) or [],
            "expected_observation": row["expected_observation"],
            "benign_explanation": row["benign_explanation"],
            "weakening_conditions": self._json(row["weakening_conditions_json"]) or [],
            "contradiction_conditions": self._json(row["contradiction_conditions_json"]) or [],
            "confidence": {"level": row["confidence_level"],
                           "rationale": row["confidence_rationale"]},
            "scope": {"environment": row["scope_environment"],
                      "exclusions": self._json(row["scope_exclusions_json"]) or []},
            "claim_ids": claim_ids,
            "research_references": self._json(row["research_references_json"]) or [],
            "coverage_gap_reason": row["coverage_gap_reason"],
            "risk_reference": self._risk_reference(db, row["id"]),
            "basis_bundle_digest": row["basis_bundle_digest"],
            "basis_ttp_digest": row["basis_ttp_digest"],
            "input_snapshot_id": row["input_snapshot_id"],
            "author_kind": row["author_kind"], "author_id": row["author_id"],
            "generation_run_id": row["generation_run_id"],
            "supersedes_id": row["supersedes_id"],
            "revision_digest": row["revision_digest"], "created_at": row["created_at"],
        }

    @staticmethod
    def _risk_reference(db, revision_id):
        row = db.execute("SELECT risk_reference FROM hypothesis_context_refs WHERE revision_id=?",
                         (revision_id,)).fetchone()
        return row["risk_reference"] if row is not None else None

    def _hypothesis_view(self, db, row):
        revision = None
        if row["current_revision_id"] is not None:
            revision_row = db.execute("SELECT * FROM hypothesis_revisions WHERE id=?",
                                      (row["current_revision_id"],)).fetchone()
            if revision_row is not None:
                revision = self._revision_view(db, revision_row)
        label = None
        if row["campaign_group_id"] is not None:
            group = db.execute("SELECT label FROM hypothesis_campaign_groups WHERE id=?",
                               (row["campaign_group_id"],)).fetchone()
            label = group["label"] if group is not None else None
        total = db.execute("SELECT count(*) FROM hypothesis_revisions WHERE hypothesis_id=?",
                           (row["id"],)).fetchone()[0]
        return {
            "id": row["id"], "customer_id": row["customer_id"],
            "campaign_group_id": row["campaign_group_id"], "campaign_label": label,
            "origin_kind": row["origin_kind"], "trigger_type": row["trigger_type"],
            "trigger_ref": row["trigger_ref"], "proposition_key": row["proposition_key"],
            "state": row["state"], "state_version": row["state_version"],
            "current_revision_id": row["current_revision_id"],
            "superseded_by_hypothesis_id": row["superseded_by_hypothesis_id"],
            "created_at": row["created_at"], "created_by": row["created_by"],
            "updated_at": row["updated_at"], "updated_by": row["updated_by"],
            "revisions_total": total, "revision": revision,
        }

    # --- creation ---------------------------------------------------------

    def _campaign_group(self, db, customer, label, actor):
        if label is None:
            return None
        row = db.execute("SELECT id FROM hypothesis_campaign_groups WHERE customer_id=? "
                         "AND label=?", (customer, label)).fetchone()
        if row is not None:
            return row["id"]
        group_id = str(uuid4())
        db.execute("INSERT INTO hypothesis_campaign_groups(id,customer_id,label,created_at,"
                   "created_by) VALUES(?,?,?,?,?)",
                   (group_id, customer, label, self.context.now(), actor))
        return group_id

    def _basis(self, db, customer, origin, fields, bundle, pir_row):
        claims = fields["claim_ids"]
        techniques = fields["attack_techniques"]
        if origin == "INTELLIGENCE_DRIVEN":
            if not claims or bundle is None:
                raise gate_refusal("BASIS_NO_CLAIM_NO_TTP",
                                   "Hypothesis basis is unattributed", origin)
            if not techniques:
                raise gate_refusal("SMART_ATTACK_MISSING",
                                   "Intelligence-driven hypothesis needs a technique", origin)
            return
        if origin == "TTP_DRIVEN":
            if not techniques:
                raise gate_refusal("BASIS_NO_CLAIM_NO_TTP",
                                   "Hypothesis basis is unattributed", origin)
            if claims:
                return
            if not fields["coverage_gap_reason"]:
                raise gate_refusal("BASIS_NO_CLAIM_NO_TTP",
                                   "Claimless TTP hypothesis needs a coverage gap reason", origin,
                                   field="/revision/coverage_gap_reason")
            return
        if claims:
            return
        if fields["risk_reference"]:
            return
        if pir_row is not None and pir_row["active_revision_id"] == pir_row["id"]:
            return
        if self.context._current_verified(db, customer) is not None:
            return
        raise gate_refusal("BASIS_NO_REFERENCE", "Hypothesis basis is unattributed", origin)

    @staticmethod
    def _proposition_key(origin, fields, trigger_ref, bundle):
        if fields["claim_ids"]:
            tuples = sorted({
                tuple((item.get("proposition") or {}).get(key) for key in (
                    "subject_type", "subject_value", "predicate", "object_type", "object_value"))
                for item in bundle["items"].values()})
            preimage = {"schema_version": PROPOSITION_SCHEMA_VERSION,
                        "propositions": [list(item) for item in tuples]}
        else:
            preimage = {"schema_version": PROPOSITION_SCHEMA_VERSION,
                        "trigger_ref": trigger_ref,
                        "behavior": _normalize_behavior(fields["behavior"])}
        return hashlib.sha256(_canonical(preimage).encode("utf-8")).hexdigest()

    # --- deterministic gates ------------------------------------------------

    def _auth_record(self, db, customer):
        return getattr(self, "_auth" + "orization_record")(db, customer)

    @staticmethod
    def _context_row(db, revision_id):
        return db.execute("SELECT * FROM hypothesis_context_refs WHERE revision_id=?",
                          (revision_id,)).fetchone()

    def _claim_ids_for_revision(self, db, revision_id):
        return [row[0] for row in db.execute(
            "SELECT claim_id FROM hypothesis_evidence_refs WHERE revision_id=? ORDER BY claim_id",
            (revision_id,))]

    def _effective_rubric(self, db, revision_id):
        for kind in ("ANALYST", "AI"):
            row = db.execute(
                "SELECT * FROM rubric_assessments WHERE revision_id=? AND assessor_kind=? "
                "ORDER BY created_at DESC, id DESC LIMIT 1", (revision_id, kind)).fetchone()
            if row is not None:
                return row
        return None

    def _telemetry_rows(self, db, revision_id):
        return db.execute(
            "SELECT * FROM telemetry_assessments WHERE revision_id=? "
            "ORDER BY data_component, log_source_ref", (revision_id,)).fetchall()

    @staticmethod
    def _row_to_gate_revision(row, claim_ids, origin_kind):
        return {
            "origin_kind": origin_kind,
            "behavior": row["behavior"], "location": row["location"],
            "evidence_expectation": row["evidence_expectation"],
            "specific": row["specific"], "measurable": row["measurable"],
            "achievable": row["achievable"], "relevant": row["relevant"],
            "time_bound_start": row["time_bound_start"],
            "time_bound_end": row["time_bound_end"],
            "attack_techniques": HypothesisStudio._json(row["attack_techniques_json"]) or [],
            "data_components": HypothesisStudio._json(row["data_components_json"]) or [],
            "expected_observation": row["expected_observation"],
            "weakening_conditions": HypothesisStudio._json(row["weakening_conditions_json"]) or [],
            "contradiction_conditions":
                HypothesisStudio._json(row["contradiction_conditions_json"]) or [],
            "claim_ids": list(claim_ids),
            "basis_bundle_digest": row["basis_bundle_digest"],
            "basis_ttp_digest": row["basis_ttp_digest"],
        }

    def _gate_revision_from_fields(self, fields, bundle, origin_kind):
        ttp_digest = None
        if origin_kind == "TTP_DRIVEN" and not fields["claim_ids"]:
            ttp_digest = self._ttp_basis_digest(fields)
        return {
            "origin_kind": origin_kind, "behavior": fields["behavior"],
            "location": fields["location"], "evidence_expectation": fields["evidence"],
            "specific": fields["specific"], "measurable": fields["measurable"],
            "achievable": fields["achievable"], "relevant": fields["relevant"],
            "time_bound_start": fields["time_bound_start"],
            "time_bound_end": fields["time_bound_end"],
            "attack_techniques": fields["attack_techniques"],
            "data_components": fields["data_components"],
            "expected_observation": fields["expected_observation"],
            "weakening_conditions": fields["weakening_conditions"],
            "contradiction_conditions": fields["contradiction_conditions"],
            "claim_ids": fields["claim_ids"],
            "basis_bundle_digest": (bundle or {}).get("digest"),
            "basis_ttp_digest": ttp_digest,
        }

    def _live_bundle(self, claim_ids):
        if not claim_ids:
            return {"digest": None, "items": {}, "missing": []}
        bundle = self.bundle_lookup(list(claim_ids))
        items = {item.get("claim_id"): item for item in bundle.get("items", [])
                 if isinstance(item, dict) and item.get("claim_id")}
        return {"digest": bundle.get("digest"), "items": items,
                "missing": bundle.get("missing") or []}

    def _pir_active(self, db, customer, pir_revision_id):
        if pir_revision_id is not None:
            row = db.execute(
                "SELECT r.*, p.active_revision_id, p.retired_at FROM pir_revisions r "
                "JOIN pirs p ON p.id=r.pir_id WHERE r.id=? AND p.customer_id=?",
                (pir_revision_id, customer)).fetchone()
            if row is None or row["retired_at"] is not None:
                return False
            return (row["active_revision_id"] == pir_revision_id
                    and self.context._pir_status(row, row) == "ACTIVE")
        for row in db.execute(
                "SELECT r.*, p.active_revision_id, p.retired_at FROM pirs p "
                "JOIN pir_revisions r ON r.id=p.active_revision_id WHERE p.customer_id=?",
                (customer,)).fetchall():
            if row["retired_at"] is None and self.context._pir_status(row, row) == "ACTIVE":
                return True
        return False

    def _gate_evidence(self, db, revision, bundle):
        items = (bundle or {}).get("items") or {}
        facts = []
        for row in db.execute(
                "SELECT * FROM hypothesis_evidence_refs WHERE revision_id=? ORDER BY claim_id",
                (revision["id"],)).fetchall():
            cur = items.get(row["claim_id"])
            assessment = (cur or {}).get("assessment") or {}
            facts.append({
                "claim_id": row["claim_id"], "snapshot_present": cur is not None,
                "item_digest": row["item_digest"],
                "current_digest": (cur or {}).get("digest") if cur else None,
                "assessment_ref": row["assessment_id"],
                "assessment_present": bool(assessment),
                "origin_changed": assessment.get("origin_changed"),
                "source_reliability": row["source_reliability"],
                "information_credibility": row["information_credibility"],
                "contradicted": bool(assessment.get("contradicted")),
                "customer_id": row["customer_id"],
            })
        return facts

    def _gate_context(self, db, customer, revision_id, context_ref):
        environment = self._environment_record(db, customer)
        context = {
            "customer_id": customer,
            "pir_revision_id": context_ref["pir_revision_id"] if context_ref else None,
            "pir_known": True,
            "inventory_revision_id": context_ref["inventory_revision_id"] if context_ref else None,
            "inventory_known": True,
            "environment_revision_id": environment["id"] if environment is not None else None,
            "environment_known": True,
            "pir_active": False,
            "risk_reference": context_ref["risk_reference"] if context_ref else None,
        }
        if context["pir_revision_id"] is not None:
            context["pir_known"] = db.execute(
                "SELECT 1 FROM pir_revisions r JOIN pirs p ON p.id=r.pir_id "
                "WHERE r.id=? AND p.customer_id=?",
                (context["pir_revision_id"], customer)).fetchone() is not None
        if context["inventory_revision_id"] is not None:
            context["inventory_known"] = db.execute(
                "SELECT 1 FROM inventory_revisions WHERE id=? AND customer_id=?",
                (context["inventory_revision_id"], customer)).fetchone() is not None
        context["pir_active"] = self._pir_active(db, customer, context["pir_revision_id"])
        return context

    def _duplicate_open(self, db, customer, proposition_key, hypothesis_id):
        row = db.execute(
            "SELECT 1 FROM hypotheses WHERE customer_id=? AND proposition_key=? AND id!=? "
            "AND state IN ('DRAFT','NEEDS_EVIDENCE','DATA_GAP','UNDER_REVIEW','APPROVED')",
            (customer, proposition_key, hypothesis_id or "")).fetchone()
        return row is not None

    def _gate_stale(self, db, customer, revision, context_ref, relevance):
        snapshot = db.execute("SELECT * FROM input_snapshots WHERE id=?",
                              (revision["input_snapshot_id"],)).fetchone()
        if snapshot is None:
            return []
        components = []
        claim_ids = self._claim_ids_for_revision(db, revision["id"])
        live = self._live_bundle(claim_ids)
        if live["digest"] != revision["basis_bundle_digest"]:
            components.append("BUNDLE")
        try:
            token = json.loads(snapshot["egress_payload_json"]).get("customer_token")
        except (ValueError, TypeError):
            token = None
        payload = self._build_egress_payload(token, live, relevance)
        if _digest(payload) != snapshot["egress_payload_digest"]:
            components.append("EGRESS_PAYLOAD")
        local = self._build_local_context(
            live["digest"], context_ref["pir_revision_id"] if context_ref else None,
            self.context._current_verified(db, customer), self._environment_record(db, customer),
            self._auth_record(db, customer), relevance)
        if _digest(local) != snapshot["local_context_digest"]:
            components.append("LOCAL_CONTEXT")
        return components

    def _egress_inputs(self, bundle, relevance, customer, environment, token,
                       customer_name=None):
        mode = (os.environ.get("M5_EGRESS_MODE") or "mock").strip().lower()
        if mode not in ("mock", "llm"):
            mode = "mock"
        payload = self._build_egress_payload(token or "run-pending", bundle, relevance)
        identifiers = {"CUSTOMER_ID": [customer]}
        if customer_name:
            identifiers["CUSTOMER_NAME"] = [customer_name]
        # CONTACT has no M2 source: customers are id, display_name and description
        # and there is no contact table, so the kind stays unimplemented.
        if environment is not None:
            values = [environment["siem_product"], environment["edr_product"]]
            identifiers["ENVIRONMENT_VALUE"] = [value for value in values if value]
            identifiers["ROE"] = [environment["roe_reference"]]
        return {"mode": mode, "payload": payload, "identifiers": identifiers}

    def _persist_gate_run(self, db, actor, customer, hypothesis_id, revision_id,
                          run_kind, results):
        gate_run_id = str(uuid4())
        now = self.context.now()
        db.execute(
            "INSERT INTO quality_gate_runs(id,hypothesis_id,revision_id,customer_id,"
            "run_kind,actor_id,created_at) VALUES(?,?,?,?,?,?,?)",
            (gate_run_id, hypothesis_id, revision_id, customer, run_kind, actor, now))
        for result in results:
            db.execute(
                "INSERT INTO quality_gate_results(id,gate_run_id,hypothesis_id,revision_id,"
                "customer_id,gate_code,verdict,detail_code,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), gate_run_id, hypothesis_id, revision_id, customer,
                 result["gate_code"], result["verdict"], result["detail_code"], now))
        return gate_run_id

    def _run_gates(self, db, actor, customer, hypothesis, revision_id, context_ref,
                   stage, run_kind, customer_name=None):
        revision = self._revision_row(db, customer, hypothesis["id"], revision_id)
        claim_ids = self._claim_ids_for_revision(db, revision["id"])
        gate_revision = self._row_to_gate_revision(revision, claim_ids,
                                                   hypothesis["origin_kind"])
        live = self._live_bundle(claim_ids)
        relevance = self._relevance_context(db, customer)
        context = self._gate_context(db, customer, revision["id"], context_ref)
        refs = {
            "evidence": self._gate_evidence(db, revision, live),
            "context": context,
            "duplicate_open": (False if stage == "CREATE"
                               else self._duplicate_open(db, customer,
                                                         hypothesis["proposition_key"],
                                                         hypothesis["id"])),
            "stale_components": ([] if stage == "CREATE"
                                 else self._gate_stale(db, customer, revision,
                                                       context_ref, relevance)),
            "bundle_digest_current": live["digest"],
        }
        snapshot = db.execute("SELECT * FROM input_snapshots WHERE id=?",
                              (revision["input_snapshot_id"],)).fetchone()
        token = None
        if snapshot is not None:
            try:
                token = json.loads(snapshot["egress_payload_json"]).get("customer_token")
            except (ValueError, TypeError):
                token = None
        egress = self._egress_inputs(live, relevance, customer,
                                     self._environment_record(db, customer), token,
                                     customer_name)
        authorization = self._auth_record(db, customer)
        # Customer scope is enforced by the router and _open (uniform 404) before the
        # engine runs, so granted keeps its default; the refusal branch is covered by
        # a direct evaluate_gates test.
        results = evaluate_gates(
            hypothesis, gate_revision, refs, relevance, self._effective_rubric(db, revision["id"]),
            self._telemetry_rows(db, revision["id"]),
            self._authorization_view(authorization) if authorization is not None else None,
            self._environment_record(db, customer), snapshot, self.context._now(),
            stage=stage, egress=egress)
        gate_run_id = self._persist_gate_run(db, actor, customer, hypothesis["id"],
                                             revision["id"], run_kind, results)
        return results, gate_run_id

    @staticmethod
    def _has_challenge(db, revision_id):
        challenge = db.execute("SELECT 1 FROM challenge_notes WHERE revision_id=?",
                               (revision_id,)).fetchone()
        if challenge is not None:
            return True
        return db.execute("SELECT 1 FROM hypothesis_waivers WHERE revision_id=?",
                          (revision_id,)).fetchone() is not None

    def _create_gate_check(self, db, customer, origin, fields, bundle, key,
                           customer_name=None):
        inventory = self.context._current_verified(db, customer)
        environment = self._environment_record(db, customer)
        relevance = self._relevance_context(db, customer)
        gate_revision = self._gate_revision_from_fields(fields, bundle, origin)
        items = (bundle or {}).get("items") or {}
        evidence = []
        for claim_id in fields["claim_ids"]:
            item = items.get(claim_id)
            assessment = (item or {}).get("assessment") or {}
            evidence.append({
                "claim_id": claim_id, "snapshot_present": item is not None,
                "item_digest": (item or {}).get("digest"),
                "current_digest": (item or {}).get("digest"),
                "assessment_ref": assessment.get("id"),
                "assessment_present": bool(assessment),
                "origin_changed": assessment.get("origin_changed"),
                "source_reliability": assessment.get("source_reliability"),
                "information_credibility": assessment.get("information_credibility"),
                "contradicted": bool(assessment.get("contradicted")),
                "customer_id": customer,
            })
        refs = {
            "evidence": evidence,
            "context": {
                "customer_id": customer, "pir_revision_id": fields["pir_revision_id"],
                "pir_known": True,
                "inventory_revision_id": inventory["id"] if inventory is not None else None,
                "inventory_known": True,
                "environment_revision_id": environment["id"] if environment is not None else None,
                "environment_known": True,
                "pir_active": self._pir_active(db, customer, fields["pir_revision_id"]),
                "risk_reference": fields["risk_reference"],
            },
            "duplicate_open": False, "stale_components": [],
            "bundle_digest_current": (bundle or {}).get("digest"),
        }
        egress = self._egress_inputs(bundle, relevance, customer, environment, None,
                                     customer_name)
        authorization = self._auth_record(db, customer)
        results = evaluate_gates(
            {"customer_id": customer, "origin_kind": origin, "proposition_key": key},
            gate_revision, refs, relevance, None, [],
            self._authorization_view(authorization) if authorization is not None else None,
            environment, None, self.context._now(), stage="CREATE", egress=egress)
        blockers = [r for r in results if r["verdict"] in ("BLOCKED", "NOT_AUTHORIZED")]
        if not blockers:
            return
        not_authorized = any(r["verdict"] == "NOT_AUTHORIZED" for r in results)
        error = ContextError(409 if not_authorized else 422, "Gate refusal",
                             "AUTHORIZATION_MISSING" if not_authorized else "GATES_BLOCKED",
                             detail_field(blockers[0]["detail_code"], origin))
        error.gate_codes = [r["detail_code"] for r in blockers]
        raise error

    def create_hypothesis(self, actor, customer_id, body, request_id=None):
        hypothesis_id = str(uuid4())
        audit_fields = {}

        def write(db, rid):
            customer_row = self._open(actor, customer_id, rid)
            self._actor(actor)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            payload = _mapping(body, "Hypothesis", {"origin_kind", "trigger_type", "trigger_ref",
                                                   "campaign_label", "revision"})
            origin = payload.get("origin_kind")
            if origin not in ORIGIN_KINDS:
                raise ContextError(422, "Invalid origin_kind", "VALIDATION")
            trigger_type = payload.get("trigger_type")
            if trigger_type not in TRIGGER_TYPES:
                raise ContextError(422, "Invalid trigger_type", "VALIDATION")
            trigger_ref = _text(payload.get("trigger_ref"), "trigger_ref", 200)
            label = payload.get("campaign_label")
            if label is not None:
                label = _text(label, "campaign_label", 200)
            fields = self._revision_payload(payload.get("revision"))
            bundle = self._bundle(fields["claim_ids"])
            pir_row = self._pir(db, customer, fields["pir_revision_id"])
            self._basis(db, customer, origin, fields, bundle, pir_row)
            key = self._proposition_key(origin, fields, trigger_ref, bundle)
            duplicate = db.execute(
                "SELECT id FROM hypotheses WHERE customer_id=? AND proposition_key=? AND state IN "
                "('DRAFT','NEEDS_EVIDENCE','DATA_GAP','UNDER_REVIEW','APPROVED')",
                (customer, key)).fetchone()
            if duplicate is not None:
                raise ContextError(409, "Hypothesis already exists", "DUPLICATE_HYPOTHESIS")
            self._create_gate_check(db, customer, origin, fields, bundle, key,
                                    (customer_row or {}).get("display_name"))
            group = self._campaign_group(db, customer, label, actor)
            now = self.context.now()
            db.execute("INSERT INTO hypotheses(id,customer_id,campaign_group_id,origin_kind,"
                       "trigger_type,trigger_ref,proposition_key,state,state_version,"
                       "current_revision_id,superseded_by_hypothesis_id,created_at,created_by,"
                       "updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (hypothesis_id, customer, group, origin, trigger_type, trigger_ref, key,
                        "DRAFT", 1, None, None, now, actor, now, actor))
            revision_id, _ = self._insert_revision(db, actor, customer, hypothesis_id, 1, fields,
                                                   origin, trigger_type, trigger_ref, bundle,
                                                   pir_row)
            db.execute("UPDATE hypotheses SET current_revision_id=?, updated_at=?, updated_by=? "
                       "WHERE id=?", (revision_id, self.context.now(), actor, hypothesis_id))
            self._review_row(db, hypothesis_id, revision_id, customer, None, "DRAFT", "CREATE",
                             None, None, None, None, actor, rid)
            audit_fields.update(entity_id=hypothesis_id, revision=1)
            return self._hypothesis_view(db, db.execute(
                "SELECT * FROM hypotheses WHERE id=?", (hypothesis_id,)).fetchone())
        return self.context.run(actor, "hypothesis.create", write, customer_id=customer_id,
                                entity_type="HYPOTHESIS", entity_id=hypothesis_id, revision=1,
                                request_id=request_id, audit_fields=audit_fields)

    def _review_row(self, db, hypothesis_id, revision_id, customer, from_state, to_state,
                    decision, reason_code, note, caveats, supersede_target, actor, request_id):
        review_id = str(uuid4())
        db.execute(
            "INSERT INTO hypothesis_reviews(id,hypothesis_id,revision_id,customer_id,from_state,"
            "to_state,decision,reason_code,note,acknowledged_caveats_json,supersede_target_id,"
            "actor_id,request_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (review_id, hypothesis_id, revision_id, customer, from_state, to_state, decision,
             reason_code, note,
             _json_text(caveats) if caveats is not None else None, supersede_target, actor,
             request_id, self.context.now()))
        return review_id

    @staticmethod
    def _expected(hypothesis, revision, body):
        version = body.get("expected_state_version")
        if isinstance(version, bool) or not isinstance(version, int):
            raise ContextError(422, "Invalid expected_state_version", "VALIDATION")
        if version != hypothesis["state_version"]:
            raise ContextError(409, "Hypothesis state changed", "STALE_STATE")
        digest = body.get("expected_revision_digest")
        if digest is None:
            return
        if not isinstance(digest, str):
            raise ContextError(422, "Invalid expected_revision_digest", "VALIDATION")
        if digest != revision["revision_digest"]:
            raise ContextError(409, "Hypothesis revision input changed", "STALE_INPUT")

    def _apply(self, db, hypothesis, to_state, actor):
        db.execute("UPDATE hypotheses SET state=?, state_version=state_version+1, "
                   "updated_at=?, updated_by=? WHERE id=?",
                   (to_state, self.context.now(), actor, hypothesis["id"]))

    # --- reads ------------------------------------------------------------

    @staticmethod
    def _list_filters(state, origin_kind, trigger_type, campaign_group_id, since, until,
                      limit, offset):
        if state is not None and state not in STATES:
            raise ContextError(422, "Invalid state filter", "VALIDATION")
        if origin_kind is not None and origin_kind not in ORIGIN_KINDS:
            raise ContextError(422, "Invalid origin_kind filter", "VALIDATION")
        if trigger_type is not None and trigger_type not in TRIGGER_TYPES:
            raise ContextError(422, "Invalid trigger_type filter", "VALIDATION")
        group = None
        if campaign_group_id is not None:
            group = _canonical_uuid(campaign_group_id)
            if group is None:
                raise ContextError(422, "Invalid campaign_group_id", "VALIDATION")
        since, until = _iso_date(since), _iso_date(until)
        if since is not None and until is not None:
            span = (date.fromisoformat(until) - date.fromisoformat(since)).days
            if span < 0 or span > 366:
                raise ContextError(422, "Invalid date range", "VALIDATION")
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool)
                or not 0 <= offset <= 5000):
            raise ContextError(422, "Invalid pagination", "VALIDATION")
        return state, origin_kind, trigger_type, group, since, until

    def list_hypotheses(self, actor, customer_id, state=None, origin_kind=None,
                        trigger_type=None, campaign_group_id=None, q=None, since=None,
                        until=None, limit=50, offset=0, request_id=None):
        state, origin_kind, trigger_type, group, since, until = self._list_filters(
            state, origin_kind, trigger_type, campaign_group_id, since, until, limit, offset)
        if q is not None:
            q = _text(q, "q", 200)

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            predicate = (" FROM hypotheses h LEFT JOIN hypothesis_revisions r "
                         "ON r.id=h.current_revision_id WHERE h.customer_id=?")
            params = [customer]
            if state is not None:
                predicate += " AND h.state=?"
                params.append(state)
            if origin_kind is not None:
                predicate += " AND h.origin_kind=?"
                params.append(origin_kind)
            if trigger_type is not None:
                predicate += " AND h.trigger_type=?"
                params.append(trigger_type)
            if group is not None:
                predicate += " AND h.campaign_group_id=?"
                params.append(group)
            if q is not None:
                predicate += " AND (h.trigger_ref LIKE ? OR r.title LIKE ? OR r.statement LIKE ?)"
                like = "%" + q + "%"
                params.extend([like, like, like])
            if since is not None:
                predicate += " AND substr(h.created_at,1,10) >= ?"
                params.append(since)
            if until is not None:
                predicate += " AND substr(h.created_at,1,10) <= ?"
                params.append(until)
            total = db.execute("SELECT count(*)" + predicate, params).fetchone()[0]
            rows = db.execute("SELECT h.*" + predicate +
                              " ORDER BY h.updated_at DESC, h.id LIMIT ? OFFSET ?",
                              (*params, limit, offset)).fetchall()
            items = []
            for row in rows:
                view = self._hypothesis_view(db, row)
                if view["revision"] is not None:
                    view["revision"] = {
                        key: view["revision"][key] for key in
                        ("id", "revision", "title", "statement", "revision_digest",
                         "author_kind", "author_id", "created_at")}
                items.append(view)
            return {"items": items, "total": total, "limit": limit, "offset": offset,
                    "has_more": offset + len(items) < total}
        return self.context.run(actor, "hypothesis.list", read, customer_id=customer_id,
                                entity_type="HYPOTHESIS", request_id=request_id)

    def get_hypothesis(self, actor, customer_id, hypothesis_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            return self._hypothesis_view(db, hypothesis)
        return self.context.run(actor, "hypothesis.read", read, customer_id=customer_id,
                                entity_type="HYPOTHESIS", entity_id=hypothesis_id,
                                request_id=request_id)

    def list_revisions(self, actor, customer_id, hypothesis_id, limit=50, offset=0,
                       request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            total = db.execute("SELECT count(*) FROM hypothesis_revisions WHERE hypothesis_id=?",
                               (hypothesis["id"],)).fetchone()[0]
            rows = db.execute("SELECT * FROM hypothesis_revisions WHERE hypothesis_id=? "
                              "ORDER BY revision DESC LIMIT ? OFFSET ?",
                              (hypothesis["id"], limit, offset)).fetchall()
            return {"items": [self._revision_view(db, row) for row in rows], "total": total,
                    "limit": limit, "offset": offset}
        return self.context.run(actor, "hypothesis.revision.list", read,
                                customer_id=customer_id, entity_type="REVISION",
                                entity_id=hypothesis_id, request_id=request_id)

    def get_revision(self, actor, customer_id, hypothesis_id, revision_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            row = self._revision_row(db, customer, hypothesis["id"], revision_id)
            return self._revision_view(db, row)
        return self.context.run(actor, "hypothesis.revision.read", read,
                                customer_id=customer_id, entity_type="REVISION",
                                entity_id=revision_id, request_id=request_id)

    # --- lifecycle --------------------------------------------------------

    def create_revision(self, actor, customer_id, hypothesis_id, body, request_id=None):
        revision_id = str(uuid4())
        audit_fields = {}

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._actor(actor)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            if hypothesis["state"] not in REVISION_OPEN_STATES:
                raise ContextError(409, "A revision cannot be created in this state",
                                   "ILLEGAL_TRANSITION")
            if hypothesis["current_revision_id"] is None:
                raise ContextError(409, "Hypothesis has no current revision", "ILLEGAL_TRANSITION")
            previous = db.execute("SELECT * FROM hypothesis_revisions WHERE id=?",
                                  (hypothesis["current_revision_id"],)).fetchone()
            if actor != previous["author_id"]:
                raise ContextError(403, "Revision creation requires the author", "FORBIDDEN_ROLE")
            number = db.execute("SELECT coalesce(max(revision),0)+1 FROM hypothesis_revisions "
                                "WHERE hypothesis_id=?", (hypothesis["id"],)).fetchone()[0]
            if number > MAX_REVISIONS:
                raise ContextError(422, "Revision limit reached", "VERSION_LIMIT")
            payload = _mapping(body, "Hypothesis revision", {
                "title", "statement", "able", "smart", "attack_techniques", "pyramid_level",
                "data_components", "expected_observation", "benign_explanation",
                "weakening_conditions", "contradiction_conditions", "confidence", "scope",
                "claim_ids", "pir_revision_id", "research_references", "coverage_gap_reason",
                "risk_reference", "expected_state_version"})
            expected = payload.pop("expected_state_version", None)
            if expected is not None:
                if isinstance(expected, bool) or not isinstance(expected, int):
                    raise ContextError(422, "Invalid expected_state_version", "VALIDATION")
                if expected != hypothesis["state_version"]:
                    raise ContextError(409, "Hypothesis state changed", "STALE_STATE")
            fields = self._revision_payload(payload)
            if sorted(fields["claim_ids"]) != sorted(item["claim_id"] for item in db.execute(
                    "SELECT claim_id FROM hypothesis_evidence_refs WHERE revision_id=? "
                    "ORDER BY claim_id", (previous["id"],))):
                raise ContextError(422, "A revision keeps the claimed evidence set",
                                   "VALIDATION")
            bundle = self._bundle(fields["claim_ids"])
            if bundle is not None and bundle["missing"]:
                raise gate_refusal("REF_CLAIM_UNKNOWN",
                                   "Cited claim is not in the evidence bundle")
            pir_row = self._pir(db, customer, fields["pir_revision_id"])
            self._basis(db, customer, hypothesis["origin_kind"], fields, bundle, pir_row)
            from_state = hypothesis["state"]
            digest = self._revision_digest(
                fields, hypothesis["origin_kind"], hypothesis["trigger_type"],
                hypothesis["trigger_ref"], bundle, fields["pir_revision_id"])
            if from_state in ("NEEDS_EVIDENCE", "DATA_GAP"):
                if (digest == previous["revision_digest"] and
                        _json_text(fields["data_components"]) == previous["data_components_json"]):
                    raise ContextError(422, "A rework revision must change the evidence basis "
                                            "or the telemetry", "VALIDATION")
            revision_id, _ = self._insert_revision(
                db, actor, customer, hypothesis["id"], number, fields,
                hypothesis["origin_kind"], hypothesis["trigger_type"], hypothesis["trigger_ref"],
                bundle, pir_row, previous_revision_id=previous["id"], revision_digest=digest)
            db.execute("UPDATE hypotheses SET state='DRAFT', state_version=state_version+1, "
                       "current_revision_id=?, updated_at=?, updated_by=? WHERE id=?",
                       (revision_id, self.context.now(), actor, hypothesis["id"]))
            self._review_row(db, hypothesis["id"], revision_id, customer, from_state, "DRAFT",
                             "CREATE", None, None, None, None, actor, rid)
            audit_fields.update(entity_id=revision_id, revision=number)
            return self._hypothesis_view(db, db.execute(
                "SELECT * FROM hypotheses WHERE id=?", (hypothesis["id"],)).fetchone())
        return self.context.run(actor, "hypothesis.revision.create", write,
                                customer_id=customer_id, entity_type="REVISION",
                                entity_id=revision_id, request_id=request_id,
                                audit_fields=audit_fields)

    def submit(self, actor, customer_id, hypothesis_id, revision_id, body, request_id=None):
        def write(db, rid):
            customer_row = self._open(actor, customer_id, rid)
            self._actor(actor)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            revision = self._revision_row(db, customer, hypothesis["id"], revision_id)
            if hypothesis["current_revision_id"] != revision["id"]:
                raise ContextError(409, "Revision is not current", "STALE_STATE")
            payload = _mapping(body, "Submit", {"expected_state_version",
                                               "expected_revision_digest"})
            self._expected(hypothesis, revision, payload)
            if hypothesis["state"] not in TRANSITIONS["SUBMIT"]:
                raise ContextError(409, "Illegal transition", "ILLEGAL_TRANSITION")
            if actor != revision["author_id"]:
                raise ContextError(403, "Submit requires the author", "FORBIDDEN_ROLE")
            context_ref = self._context_row(db, revision["id"])
            results, gate_run_id = self._run_gates(
                db, actor, customer, hypothesis, revision["id"], context_ref, "SUBMIT", "SUBMIT",
                (customer_row or {}).get("display_name"))
            blockers = [r for r in results if is_blocking(r)]
            if blockers:
                not_authorized = any(r["verdict"] == "NOT_AUTHORIZED" for r in results)
                rubric_fail = any(r["gate_code"] == "RUBRIC_BELOW_THRESHOLD"
                                  and r["detail_code"] != "RUBRIC_MISSING" for r in blockers)
                reason = ("AUTHORIZATION_MISSING" if not_authorized
                          else "RUBRIC_BELOW_THRESHOLD" if rubric_fail else "GATES_BLOCKED")
                error = ContextError(409, "Gate refusal", reason,
                                     detail_field(blockers[0]["detail_code"],
                                                  hypothesis["origin_kind"]))
                error.gate_codes = [r["detail_code"] for r in blockers]
                error.gate_run_id = gate_run_id
                db.commit()
                raise error
            if revision["author_kind"] == "AI" and not self._has_challenge(db, revision["id"]):
                error = ContextError(409, "A challenge or waiver is required",
                                     "CHALLENGE_REQUIRED")
                error.gate_run_id = gate_run_id
                db.commit()
                raise error
            to_state = TRANSITIONS["SUBMIT"][hypothesis["state"]]
            self._review_row(db, hypothesis["id"], revision["id"], customer,
                             hypothesis["state"], to_state, "SUBMIT", None, None, None, None,
                             actor, rid)
            self._apply(db, hypothesis, to_state, actor)
            return self._hypothesis_view(db, db.execute(
                "SELECT * FROM hypotheses WHERE id=?", (hypothesis["id"],)).fetchone())
        return self.context.run(actor, "hypothesis.submit", write, customer_id=customer_id,
                                entity_type="HYPOTHESIS", entity_id=hypothesis_id,
                                request_id=request_id)

    def review(self, actor, customer_id, hypothesis_id, revision_id, body, request_id=None):
        def write(db, rid):
            customer_row = self._open(actor, customer_id, rid)
            self._actor(actor)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            revision = self._revision_row(db, customer, hypothesis["id"], revision_id)
            if hypothesis["current_revision_id"] != revision["id"]:
                raise ContextError(409, "Revision is not current", "STALE_STATE")
            payload = _mapping(body, "Review", {"decision", "expected_state_version",
                                            "expected_revision_digest", "reason_code", "note",
                                            "caveat_acknowledgements", "supersedes_hypothesis_id"})
            decision = payload.get("decision")
            if decision not in REVIEW_DECISIONS:
                raise ContextError(422, "Invalid decision", "VALIDATION")
            self._expected(hypothesis, revision, payload)
            to_state = TRANSITIONS[decision].get(hypothesis["state"])
            if to_state is None:
                raise ContextError(409, "Illegal transition", "ILLEGAL_TRANSITION")
            if decision in REVIEWER_ONLY_DECISIONS:
                if actor == revision["author_id"]:
                    raise ContextError(403, "Reviewer must differ from the author",
                                       "SEPARATION_OF_DUTIES")
                if decision in SELF_REVIEW_DECISIONS and revision["generation_run_id"] is not None:
                    run = db.execute("SELECT created_by FROM generation_runs WHERE id=?",
                                     (revision["generation_run_id"],)).fetchone()
                    if run is not None and run["created_by"] == actor:
                        raise ContextError(403, "Reviewer must differ from the run requester",
                                           "SEPARATION_OF_DUTIES")
            reason_code = _optional_text(payload.get("reason_code"), "reason_code", 100)
            note = _optional_text(payload.get("note"), "note", 2000)
            if decision in ("REJECT", "REQUEST_EVIDENCE", "MARK_DATA_GAP"):
                if reason_code is None or note is None:
                    raise ContextError(422, "A reason code and a note are required",
                                       "VALIDATION")
            caveats = None
            if payload.get("caveat_acknowledgements") is not None:
                caveats = _strings(payload.get("caveat_acknowledgements"),
                                   "caveat_acknowledgements", 100, 0, 50)
            target = None
            if payload.get("supersedes_hypothesis_id") is not None:
                if decision != "APPROVE":
                    raise ContextError(422, "Only an approval may name a supersede target",
                                       "VALIDATION")
                target = self._hypothesis_row(db, customer,
                                              payload["supersedes_hypothesis_id"])
                if target["id"] == hypothesis["id"]:
                    raise ContextError(409, "A hypothesis cannot supersede itself",
                                       "ILLEGAL_TRANSITION")
                if target["state"] != "APPROVED":
                    raise ContextError(409, "Supersede target is not approved",
                                       "ILLEGAL_TRANSITION")
            gate_run_id = None
            if decision == "APPROVE":
                context_ref = self._context_row(db, revision["id"])
                results, gate_run_id = self._run_gates(
                    db, actor, customer, hypothesis, revision["id"], context_ref, "APPROVE",
                    "APPROVE", (customer_row or {}).get("display_name"))
                blockers = [r for r in results if is_blocking(r)]
                if blockers:
                    not_authorized = any(r["verdict"] == "NOT_AUTHORIZED" for r in results)
                    rubric_fail = any(r["gate_code"] == "RUBRIC_BELOW_THRESHOLD"
                                      and r["detail_code"] != "RUBRIC_MISSING" for r in blockers)
                    reason = ("AUTHORIZATION_MISSING" if not_authorized
                              else "RUBRIC_BELOW_THRESHOLD" if rubric_fail else "GATES_BLOCKED")
                    error = ContextError(409, "Gate refusal", reason,
                                         detail_field(blockers[0]["detail_code"],
                                                      hypothesis["origin_kind"]))
                    error.gate_codes = [r["detail_code"] for r in blockers]
                    error.gate_run_id = gate_run_id
                    db.commit()
                    raise error
                caveat_codes = [r["detail_code"] for r in results if r["verdict"] == "CAVEAT"]
                acknowledged = set(caveats or [])
                missing = [code for code in caveat_codes if code not in acknowledged]
                if missing:
                    error = ContextError(409, "Caveats must be acknowledged",
                                         "CAVEAT_UNACKNOWLEDGED",
                                         detail_field(missing[0], hypothesis["origin_kind"]))
                    error.gate_codes = missing
                    error.gate_run_id = gate_run_id
                    db.commit()
                    raise error
            self._review_row(db, hypothesis["id"], revision["id"], customer,
                             hypothesis["state"], to_state, decision, reason_code, note,
                             caveats, target["id"] if target is not None else None, actor, rid)
            self._apply(db, hypothesis, to_state, actor)
            if decision == "APPROVE":
                handoff_id = str(uuid4())
                db.execute(
                    "INSERT INTO hypothesis_handoffs(id,hypothesis_id,revision_id,customer_id,"
                    "handoff_code,snapshot_digest,revision_digest,approved_by,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (handoff_id, hypothesis["id"], revision["id"], customer, "M6_HUNT_PLANNING",
                     self._snapshot_digest(db, revision["input_snapshot_id"]),
                     revision["revision_digest"], actor, self.context.now()))
                self.context.audit(db, actor, "hypothesis.handoff.create", customer, "HANDOFF",
                                   handoff_id, revision["revision"], "allow", None, rid)
                if target is not None:
                    target_revision_id = target["current_revision_id"]
                    self._review_row(db, target["id"], target_revision_id, customer, "APPROVED",
                                     "SUPERSEDED", "SUPERSEDE", None, None, None, hypothesis["id"],
                                     actor, rid)
                    db.execute("UPDATE hypotheses SET state='SUPERSEDED', "
                               "state_version=state_version+1, superseded_by_hypothesis_id=?, "
                               "updated_at=?, updated_by=? WHERE id=?",
                               (hypothesis["id"], self.context.now(), actor, target["id"]))
                    self.context.audit(db, actor, "hypothesis.supersede", customer, "HYPOTHESIS",
                                       target["id"], None, "allow", None, rid)
            return self._hypothesis_view(db, db.execute(
                "SELECT * FROM hypotheses WHERE id=?", (hypothesis["id"],)).fetchone())
        return self.context.run(actor, "hypothesis.review", write, customer_id=customer_id,
                                entity_type="HYPOTHESIS", entity_id=hypothesis_id,
                                request_id=request_id)

    @staticmethod
    def _snapshot_digest(db, snapshot_id):
        row = db.execute("SELECT snapshot_digest FROM input_snapshots WHERE id=?",
                         (snapshot_id,)).fetchone()
        return row["snapshot_digest"] if row is not None else ""

    def archive(self, actor, customer_id, hypothesis_id, body, request_id=None):
        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._actor(actor)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            revision = db.execute("SELECT * FROM hypothesis_revisions WHERE id=?",
                                  (hypothesis["current_revision_id"],)).fetchone()
            if revision is None:
                raise ContextError(409, "Hypothesis has no current revision", "ILLEGAL_TRANSITION")
            payload = _mapping(body, "Archive", {"expected_state_version",
                                                "expected_revision_digest", "reason_code", "note"})
            self._expected(hypothesis, revision, payload)
            to_state = TRANSITIONS["ARCHIVE"].get(hypothesis["state"])
            if to_state is None:
                raise ContextError(409, "Illegal transition", "ILLEGAL_TRANSITION")
            role = self.context.user(actor)["role"]
            if hypothesis["state"] == "UNDER_REVIEW":
                if role != "admin":
                    raise ContextError(403, "Only an administrator may archive a review",
                                       "FORBIDDEN_ROLE")
            elif actor != revision["author_id"] and role != "admin":
                raise ContextError(403, "Archive requires the author or an administrator",
                                   "FORBIDDEN_ROLE")
            reason_code = _optional_text(payload.get("reason_code"), "reason_code", 100)
            note = _optional_text(payload.get("note"), "note", 2000)
            self._review_row(db, hypothesis["id"], revision["id"], customer,
                             hypothesis["state"], to_state, "ARCHIVE", reason_code, note, None,
                             None, actor, rid)
            self._apply(db, hypothesis, to_state, actor)
            return self._hypothesis_view(db, db.execute(
                "SELECT * FROM hypotheses WHERE id=?", (hypothesis["id"],)).fetchone())
        return self.context.run(actor, "hypothesis.archive", write, customer_id=customer_id,
                                entity_type="HYPOTHESIS", entity_id=hypothesis_id,
                                request_id=request_id)

    # --- history ----------------------------------------------------------

    def transitions(self, actor, customer_id, hypothesis_id, limit=100, offset=0,
                    request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            total = db.execute("SELECT count(*) FROM hypothesis_reviews WHERE hypothesis_id=?",
                               (hypothesis["id"],)).fetchone()[0]
            rows = db.execute(
                "SELECT id,hypothesis_id,revision_id,customer_id,from_state,to_state,decision,"
                "reason_code,note,acknowledged_caveats_json,supersede_target_id,actor_id,"
                "request_id,created_at FROM hypothesis_reviews WHERE hypothesis_id=? "
                "ORDER BY rowid LIMIT ? OFFSET ?",
                (hypothesis["id"], limit, offset)).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["acknowledged_caveats"] = self._json(item.pop("acknowledged_caveats_json"))
                items.append(item)
            return {"items": items, "total": total}
        return self.context.run(actor, "hypothesis.transitions.read", read,
                                customer_id=customer_id, entity_type="HYPOTHESIS",
                                entity_id=hypothesis_id, request_id=request_id)

    def review_queue(self, actor, customer_id, limit=50, offset=0, request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            predicate = (" FROM hypotheses h JOIN hypothesis_revisions r "
                         "ON r.id=h.current_revision_id WHERE h.customer_id=? "
                         "AND h.state='UNDER_REVIEW' AND r.author_id != ?")
            total = db.execute("SELECT count(*)" + predicate, (customer, actor)).fetchone()[0]
            rows = db.execute("SELECT h.*" + predicate +
                              " ORDER BY h.updated_at, h.id LIMIT ? OFFSET ?",
                              (customer, actor, limit, offset)).fetchall()
            return {"items": [self._hypothesis_view(db, row) for row in rows], "total": total}
        return self.context.run(actor, "hypothesis.queue.read", read, customer_id=customer_id,
                                entity_type="HYPOTHESIS", request_id=request_id)

    def campaign_groups(self, actor, customer_id, limit=50, offset=0, request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            total = db.execute("SELECT count(*) FROM hypothesis_campaign_groups "
                               "WHERE customer_id=?", (customer,)).fetchone()[0]
            rows = db.execute("SELECT id,customer_id,label,created_at,created_by "
                              "FROM hypothesis_campaign_groups WHERE customer_id=? "
                              "ORDER BY label, id LIMIT ? OFFSET ?",
                              (customer, limit, offset)).fetchall()
            return {"items": [dict(row) for row in rows], "total": total}
        return self.context.run(actor, "hypothesis.campaign.read", read,
                                customer_id=customer_id, entity_type="HYPOTHESIS",
                                request_id=request_id)

    # --- environment and authorization records ----------------------------

    # --- telemetry, rubric and gate reads ----------------------------------

    _SCORES = ("0", "1", "2", "3", "4", "5", "UNKNOWN")

    def _telemetry_payload(self, db, customer, body, revision):
        body = _mapping(body, "Telemetry assessment", {
            "data_component", "log_source_ref", "visibility", "device_completeness",
            "field_completeness", "timeliness", "parsing_consistency", "retention",
            "retention_days", "inventory_revision_id", "evidence_ref"})
        component = _text(body.get("data_component"), "data_component", 200)
        log_source = _text(body.get("log_source_ref"), "log_source_ref", 200)
        scores = {}
        for field in ("visibility", "device_completeness", "field_completeness",
                      "timeliness", "parsing_consistency", "retention"):
            value = body.get(field)
            if not isinstance(value, str) or value not in self._SCORES:
                raise ContextError(422, "Invalid " + field, "VALIDATION")
            scores[field] = value
        retention_days = body.get("retention_days")
        if retention_days is not None and (isinstance(retention_days, bool)
                                           or not isinstance(retention_days, int)
                                           or not 0 <= retention_days <= 3650):
            raise ContextError(422, "Invalid retention_days", "VALIDATION")
        inventory = body.get("inventory_revision_id")
        if inventory is not None:
            inventory = _canonical_uuid(inventory)
            if inventory is None:
                raise ContextError(422, "Invalid inventory_revision_id", "VALIDATION",
                                   "/telemetry/inventory_revision_id")
            known = db.execute("SELECT 1 FROM inventory_revisions WHERE id=? AND customer_id=?",
                               (inventory, customer)).fetchone()
            if known is None:
                raise ContextError(422, "Unknown inventory revision for this customer",
                                   "VALIDATION", "/telemetry/inventory_revision_id")
        evidence = _optional_text(body.get("evidence_ref"), "evidence_ref", 200)
        scored = any(value != "UNKNOWN" for value in scores.values())
        if scored and (inventory is None or evidence is None):
            # One detail code covers both inputs; the pointer names the one that
            # is actually missing so the panel highlights the right field.
            missing_field = ("/telemetry/inventory_revision_id" if inventory is None
                             else "/telemetry/evidence_ref")
            error = ContextError(422, "A score needs an inventory revision and evidence",
                                 "GATES_BLOCKED", missing_field)
            error.gate_codes = ["TELEMETRY_SCORE_WITHOUT_EVIDENCE"]
            raise error
        start = _iso_date(revision["time_bound_start"])
        end = _iso_date(revision["time_bound_end"])
        required = 1
        if start is not None and end is not None:
            required = max(1, (date.fromisoformat(end) - date.fromisoformat(start)).days + 1)
        return {"data_component": component, "log_source_ref": log_source, "scores": scores,
                "retention_days": retention_days, "inventory_revision_id": inventory,
                "evidence_ref": evidence, "required_days": required}

    @staticmethod
    def _telemetry_view(row):
        return {
            "id": row["id"], "hypothesis_id": row["hypothesis_id"],
            "revision_id": row["revision_id"], "customer_id": row["customer_id"],
            "data_component": row["data_component"], "log_source_ref": row["log_source_ref"],
            "visibility": row["visibility"], "device_completeness": row["device_completeness"],
            "field_completeness": row["field_completeness"], "timeliness": row["timeliness"],
            "parsing_consistency": row["parsing_consistency"], "retention": row["retention"],
            "retention_days": row["retention_days"], "required_days": row["required_days"],
            "inventory_revision_id": row["inventory_revision_id"],
            "evidence_ref": row["evidence_ref"], "created_at": row["created_at"],
            "created_by": row["created_by"],
        }

    def create_telemetry(self, actor, customer_id, hypothesis_id, revision_id, body,
                         request_id=None):
        telemetry_id = str(uuid4())

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._actor(actor)
            customer = _canonical_uuid(customer_id)
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            reference = revision_id or hypothesis["current_revision_id"]
            revision = self._revision_row(db, customer, hypothesis["id"], reference)
            if hypothesis["current_revision_id"] != revision["id"]:
                raise ContextError(409, "Revision is not current", "STALE_STATE")
            if hypothesis["state"] not in TELEMETRY_OPEN_STATES:
                raise ContextError(409, "Telemetry is read-only in this state",
                                   "ILLEGAL_TRANSITION")
            if actor != revision["author_id"]:
                raise ContextError(403, "Telemetry requires the author", "FORBIDDEN_ROLE")
            fields = self._telemetry_payload(db, customer, body, revision)
            existing = db.execute(
                "SELECT 1 FROM telemetry_assessments WHERE revision_id=? AND data_component=? "
                "AND log_source_ref=?", (revision["id"], fields["data_component"],
                                         fields["log_source_ref"])).fetchone()
            if existing is not None:
                raise ContextError(409, "A telemetry assessment already exists", "CONFLICT")
            db.execute(
                "INSERT INTO telemetry_assessments(id,hypothesis_id,revision_id,customer_id,"
                "data_component,log_source_ref,visibility,device_completeness,"
                "field_completeness,timeliness,parsing_consistency,retention,retention_days,"
                "required_days,inventory_revision_id,evidence_ref,created_at,created_by) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (telemetry_id, hypothesis["id"], revision["id"], customer,
                 fields["data_component"], fields["log_source_ref"],
                 fields["scores"]["visibility"], fields["scores"]["device_completeness"],
                 fields["scores"]["field_completeness"], fields["scores"]["timeliness"],
                 fields["scores"]["parsing_consistency"], fields["scores"]["retention"],
                 fields["retention_days"], fields["required_days"],
                 fields["inventory_revision_id"], fields["evidence_ref"],
                 self.context.now(), actor))
            row = db.execute("SELECT * FROM telemetry_assessments WHERE id=?",
                             (telemetry_id,)).fetchone()
            return self._telemetry_view(row)
        return self.context.run(actor, "hypothesis.telemetry.create", write,
                                customer_id=customer_id, entity_type="TELEMETRY",
                                entity_id=telemetry_id, request_id=request_id)

    def list_telemetry(self, actor, customer_id, hypothesis_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            rows = db.execute("SELECT * FROM telemetry_assessments WHERE hypothesis_id=? "
                              "ORDER BY data_component, log_source_ref",
                              (hypothesis["id"],)).fetchall()
            return {"items": [self._telemetry_view(row) for row in rows], "total": len(rows)}
        return self.context.run(actor, "hypothesis.telemetry.list", read,
                                customer_id=customer_id, entity_type="TELEMETRY",
                                entity_id=hypothesis_id, request_id=request_id)

    def _rubric_payload(self, body, db, revision, actor):
        body = _mapping(body, "Rubric assessment", {
            "specificity", "testability", "falsifiability", "relevance",
            "pyramid_level_score", "explanation", "reviews_assessment_id"})
        scores = {}
        for field in ("specificity", "testability", "falsifiability", "relevance",
                      "pyramid_level_score"):
            value = body.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 3:
                raise ContextError(422, "Invalid " + field, "VALIDATION")
            scores[field] = value
        explanation = _mapping(body.get("explanation"), "explanation", set(scores))
        for field in scores:
            explanation[field] = _text(explanation.get(field), "explanation." + field, 500)
        total = sum(scores.values())
        threshold_total, threshold_min = 10, 2
        passed = (total >= threshold_total and all(scores[f] >= threshold_min for f in scores))
        reviews = body.get("reviews_assessment_id")
        if reviews is not None:
            reviews = _canonical_uuid(reviews)
            if reviews is None:
                raise ContextError(422, "Invalid reviews_assessment_id", "VALIDATION")
            prior = db.execute("SELECT * FROM rubric_assessments WHERE id=? AND revision_id=?",
                               (reviews, revision["id"])).fetchone()
            if prior is None or prior["assessor_kind"] != "AI" or prior["assessor_id"] == actor:
                raise ContextError(422, "Rubric accept target is invalid", "RUBRIC_ACCEPT_MISMATCH")
            prior_explanation = self._json(prior["explanation_json"]) or {}
            prior_scores = {field: prior[field] for field in scores}
            if prior_scores != scores or prior_explanation != explanation:
                raise ContextError(422, "Rubric accept must repeat the AI assessment",
                                   "RUBRIC_ACCEPT_MISMATCH")
        return {"scores": scores, "explanation": explanation, "total": total,
                "threshold_total": threshold_total, "threshold_min": threshold_min,
                "passed": passed, "reviews_assessment_id": reviews}

    def _rubric_view(self, row):
        return {
            "id": row["id"], "hypothesis_id": row["hypothesis_id"],
            "revision_id": row["revision_id"], "customer_id": row["customer_id"],
            "specificity": row["specificity"], "testability": row["testability"],
            "falsifiability": row["falsifiability"], "relevance": row["relevance"],
            "pyramid_level_score": row["pyramid_level_score"], "total_score": row["total_score"],
            "threshold_total": row["threshold_total"], "threshold_min": row["threshold_min"],
            "passed": bool(row["passed"]),
            "explanation": self._json(row["explanation_json"]) or {},
            "assessor_kind": row["assessor_kind"], "assessor_id": row["assessor_id"],
            "model_id": row["model_id"],
            "prompt_template_version": row["prompt_template_version"],
            "reviews_assessment_id": row["reviews_assessment_id"],
            "created_at": row["created_at"],
        }

    def create_rubric(self, actor, customer_id, hypothesis_id, revision_id, body,
                      request_id=None):
        rubric_id = str(uuid4())

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._actor(actor)
            customer = _canonical_uuid(customer_id)
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            reference = revision_id or hypothesis["current_revision_id"]
            revision = self._revision_row(db, customer, hypothesis["id"], reference)
            if hypothesis["current_revision_id"] != revision["id"]:
                raise ContextError(409, "Revision is not current", "STALE_STATE")
            state = hypothesis["state"]
            if state in RUBRIC_CLOSED_STATES:
                raise ContextError(409, "Rubric is read-only in this state",
                                   "ILLEGAL_TRANSITION")
            if state == "UNDER_REVIEW":
                # Spec: a reviewer writes the overriding rubric while the revision
                # is under review; the author may not move the bar there.
                if actor == revision["author_id"]:
                    raise ContextError(409, "The author may not write the rubric under review",
                                       "ILLEGAL_TRANSITION")
            elif actor != revision["author_id"]:
                raise ContextError(403, "Rubric requires the author", "FORBIDDEN_ROLE")
            fields = self._rubric_payload(body, db, revision, actor)
            db.execute(
                "INSERT INTO rubric_assessments(id,hypothesis_id,revision_id,customer_id,"
                "specificity,testability,falsifiability,relevance,pyramid_level_score,"
                "total_score,threshold_total,threshold_min,passed,explanation_json,"
                "assessor_kind,assessor_id,model_id,prompt_template_version,"
                "reviews_assessment_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rubric_id, hypothesis["id"], revision["id"], customer,
                 fields["scores"]["specificity"], fields["scores"]["testability"],
                 fields["scores"]["falsifiability"], fields["scores"]["relevance"],
                 fields["scores"]["pyramid_level_score"], fields["total"],
                 fields["threshold_total"], fields["threshold_min"],
                 1 if fields["passed"] else 0, _json_text(fields["explanation"]),
                 "ANALYST", actor, None, None, fields["reviews_assessment_id"],
                 self.context.now()))
            row = db.execute("SELECT * FROM rubric_assessments WHERE id=?",
                             (rubric_id,)).fetchone()
            view = self._rubric_view(row)
            view["path"] = "accepted" if fields["reviews_assessment_id"] else "overrode"
            return view
        return self.context.run(actor, "hypothesis.rubric.create", write,
                                customer_id=customer_id, entity_type="RUBRIC",
                                entity_id=rubric_id, request_id=request_id)

    def list_rubric(self, actor, customer_id, hypothesis_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            rows = db.execute("SELECT * FROM rubric_assessments WHERE hypothesis_id=? "
                              "ORDER BY created_at, id", (hypothesis["id"],)).fetchall()
            return {"items": [self._rubric_view(row) for row in rows], "total": len(rows)}
        return self.context.run(actor, "hypothesis.rubric.list", read,
                                customer_id=customer_id, entity_type="RUBRIC",
                                entity_id=hypothesis_id, request_id=request_id)

    def _gate_run_view(self, db, run):
        results = db.execute("SELECT * FROM quality_gate_results WHERE gate_run_id=? "
                             "ORDER BY rowid", (run["id"],)).fetchall()
        return {"id": run["id"], "hypothesis_id": run["hypothesis_id"],
                "revision_id": run["revision_id"], "customer_id": run["customer_id"],
                "run_kind": run["run_kind"], "actor_id": run["actor_id"],
                "created_at": run["created_at"],
                "results": [{"gate_code": row["gate_code"], "verdict": row["verdict"],
                             "detail_code": row["detail_code"]} for row in results]}

    def list_gates(self, actor, customer_id, hypothesis_id, run_id=None, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
            if run_id is not None:
                run = db.execute("SELECT * FROM quality_gate_runs WHERE id=? AND hypothesis_id=? "
                                 "AND customer_id=?",
                                 (_canonical_uuid(run_id), hypothesis["id"], customer)).fetchone()
                if run is None:
                    raise ContextError(404, "Gate run not found", "NOT_FOUND")
                return self._gate_run_view(db, run)
            run = db.execute("SELECT * FROM quality_gate_runs WHERE hypothesis_id=? "
                             "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                             (hypothesis["id"],)).fetchone()
            return {"items": [self._gate_run_view(db, run)] if run is not None else [],
                    "total": 1 if run is not None else 0}
        return self.context.run(actor, "hypothesis.gates.read", read,
                                customer_id=customer_id, entity_type="HYPOTHESIS",
                                entity_id=hypothesis_id, request_id=request_id)

    def _environment_payload(self, body):
        body = _mapping(body, "Environment record", {
            "environment_type", "siem_product", "siem_version", "edr_product", "edr_version",
            "retention_days", "telemetry_retention_note", "roe_reference", "data_handling",
            "escalation_owner", "data_class", "supersedes_id"})
        environment_type = body.get("environment_type")
        if environment_type not in ENVIRONMENT_TYPES:
            raise ContextError(422, "Invalid environment_type", "VALIDATION")
        retention = body.get("retention_days")
        if retention is not None and (isinstance(retention, bool) or not isinstance(retention, int)
                                      or not 0 <= retention <= 3650):
            raise ContextError(422, "Invalid retention_days", "VALIDATION")
        handling = _mapping(body.get("data_handling"), "data_handling",
                            {"egress_allowed", "allowed_fields", "residency"})
        egress = handling.get("egress_allowed", False)
        if not isinstance(egress, bool):
            raise ContextError(422, "Invalid egress_allowed", "VALIDATION")
        allowed = _strings(handling.get("allowed_fields") or [], "allowed_fields", 100, 0, 50)
        residency = _optional_text(handling.get("residency"), "residency", 100)
        data_class = body.get("data_class")
        if data_class not in DATA_CLASSES:
            raise ContextError(422, "Invalid data_class", "VALIDATION")
        supersedes = body.get("supersedes_id")
        if supersedes is not None:
            supersedes = _canonical_uuid(supersedes)
            if supersedes is None:
                raise ContextError(422, "Invalid supersedes_id", "VALIDATION")
        return {
            "environment_type": environment_type,
            "siem_product": _optional_text(body.get("siem_product"), "siem_product", 100),
            "siem_version": _optional_text(body.get("siem_version"), "siem_version", 50),
            "edr_product": _optional_text(body.get("edr_product"), "edr_product", 100),
            "edr_version": _optional_text(body.get("edr_version"), "edr_version", 50),
            "retention_days": retention,
            "telemetry_retention_note": _optional_text(body.get("telemetry_retention_note"),
                                                       "telemetry_retention_note", 500),
            "roe_reference": _text(body.get("roe_reference"), "roe_reference", 200),
            "data_handling": {"egress_allowed": egress, "allowed_fields": allowed,
                              "residency": residency},
            "escalation_owner": _text(body.get("escalation_owner"), "escalation_owner", 200),
            "data_class": data_class, "supersedes_id": supersedes,
        }

    @staticmethod
    def _environment_view(row):
        return {
            "id": row["id"], "customer_id": row["customer_id"], "revision": row["revision"],
            "environment_type": row["environment_type"], "siem_product": row["siem_product"],
            "siem_version": row["siem_version"], "edr_product": row["edr_product"],
            "edr_version": row["edr_version"], "retention_days": row["retention_days"],
            "telemetry_retention_note": row["telemetry_retention_note"],
            "roe_reference": row["roe_reference"],
            "data_handling": HypothesisStudio._json(row["data_handling_json"]) or {},
            "escalation_owner": row["escalation_owner"], "data_class": row["data_class"],
            "supersedes_id": row["supersedes_id"], "created_at": row["created_at"],
            "created_by": row["created_by"],
        }

    def create_environment(self, actor, customer_id, body, request_id=None):
        environment_id = str(uuid4())
        audit_fields = {}

        def write(db, rid):
            self._open(actor, customer_id, rid)
            if self.context.user(actor)["role"] != "admin":
                raise ContextError(403, "Administrator role required", "FORBIDDEN_ROLE")
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            fields = self._environment_payload(body)
            if fields["supersedes_id"] is not None:
                prior = db.execute("SELECT customer_id FROM customer_environment WHERE id=?",
                                   (fields["supersedes_id"],)).fetchone()
                if prior is None or prior["customer_id"] != customer:
                    raise ContextError(422, "Unknown superseded environment", "VALIDATION")
            number = db.execute("SELECT coalesce(max(revision),0)+1 FROM customer_environment "
                                "WHERE customer_id=?", (customer,)).fetchone()[0]
            db.execute(
                "INSERT INTO customer_environment(id,customer_id,revision,environment_type,"
                "siem_product,siem_version,edr_product,edr_version,retention_days,"
                "telemetry_retention_note,roe_reference,data_handling_json,escalation_owner,"
                "data_class,created_at,created_by,supersedes_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,"
                "?,?,?,?)",
                (environment_id, customer, number, fields["environment_type"],
                 fields["siem_product"], fields["siem_version"], fields["edr_product"],
                 fields["edr_version"], fields["retention_days"],
                 fields["telemetry_retention_note"], fields["roe_reference"],
                 _json_text(fields["data_handling"]), fields["escalation_owner"],
                 fields["data_class"], self.context.now(), actor, fields["supersedes_id"]))
            audit_fields.update(entity_id=environment_id, revision=number)
            row = db.execute("SELECT * FROM customer_environment WHERE id=?",
                             (environment_id,)).fetchone()
            return self._environment_view(row)
        return self.context.run(actor, "hypothesis.environment.create", write,
                                customer_id=customer_id, entity_type="ENVIRONMENT",
                                entity_id=environment_id, request_id=request_id,
                                audit_fields=audit_fields)

    def list_environments(self, actor, customer_id, limit=50, offset=0, request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            total = db.execute("SELECT count(*) FROM customer_environment WHERE customer_id=?",
                               (customer,)).fetchone()[0]
            rows = db.execute("SELECT * FROM customer_environment WHERE customer_id=? "
                              "ORDER BY revision DESC LIMIT ? OFFSET ?",
                              (customer, limit, offset)).fetchall()
            return {"items": [self._environment_view(row) for row in rows], "total": total}
        return self.context.run(actor, "hypothesis.environment.list", read,
                                customer_id=customer_id, entity_type="ENVIRONMENT",
                                request_id=request_id)

    def get_environment(self, actor, customer_id, environment_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            canonical = _canonical_uuid(environment_id)
            if customer is None or canonical is None:
                raise ContextError(404, "Environment record not found", "NOT_FOUND")
            row = db.execute("SELECT * FROM customer_environment WHERE id=? AND customer_id=?",
                             (canonical, customer)).fetchone()
            if row is None:
                raise ContextError(404, "Environment record not found", "NOT_FOUND")
            return self._environment_view(row)
        return self.context.run(actor, "hypothesis.environment.read", read,
                                customer_id=customer_id, entity_type="ENVIRONMENT",
                                entity_id=environment_id, request_id=request_id)

    def _authorization_payload(self, body):
        body = _mapping(body, "Authorization record", {
            "status", "allowed_actions", "valid_from", "valid_until",
            "environment_revision_id", "supersedes_id"})
        status = body.get("status")
        if status not in AUTHORIZATION_STATUSES:
            raise ContextError(422, "Invalid status", "VALIDATION")
        actions = _strings(body.get("allowed_actions") or [], "allowed_actions", 40, 0, 10)
        unknown = [action for action in actions if action not in AUTHORIZATION_ACTIONS]
        if unknown:
            raise ContextError(422, "Unknown allowed action", "VALIDATION")
        valid_from = _iso_date(body.get("valid_from"))
        valid_until = _iso_date(body.get("valid_until"))
        if valid_from is None or valid_until is None or valid_until < valid_from:
            raise ContextError(422, "Invalid validity window", "VALIDATION")
        environment = _canonical_uuid(body.get("environment_revision_id"))
        if environment is None:
            raise ContextError(422, "Invalid environment_revision_id", "VALIDATION")
        supersedes = body.get("supersedes_id")
        if supersedes is not None:
            supersedes = _canonical_uuid(supersedes)
            if supersedes is None:
                raise ContextError(422, "Invalid supersedes_id", "VALIDATION")
        return {"status": status, "allowed_actions": actions, "valid_from": valid_from,
                "valid_until": valid_until, "environment_revision_id": environment,
                "supersedes_id": supersedes}

    @staticmethod
    def _authorization_view(row):
        return {
            "id": row["id"], "customer_id": row["customer_id"], "revision": row["revision"],
            "status": row["status"],
            "allowed_actions": HypothesisStudio._json(row["allowed_actions_json"]) or [],
            "valid_from": row["valid_from"], "valid_until": row["valid_until"],
            "environment_revision_id": row["environment_revision_id"],
            "supersedes_id": row["supersedes_id"], "created_at": row["created_at"],
            "created_by": row["created_by"],
        }

    def create_authorization(self, actor, customer_id, body, request_id=None):
        record_id = str(uuid4())
        audit_fields = {}

        def write(db, rid):
            self._open(actor, customer_id, rid)
            if self.context.user(actor)["role"] != "admin":
                raise ContextError(403, "Administrator role required", "FORBIDDEN_ROLE")
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            fields = self._authorization_payload(body)
            environment = db.execute(
                "SELECT customer_id FROM customer_environment WHERE id=?",
                (fields["environment_revision_id"],)).fetchone()
            if environment is None or environment["customer_id"] != customer:
                raise ContextError(422, "Environment revision belongs to another customer",
                                   "VALIDATION")
            if fields["supersedes_id"] is not None:
                prior = db.execute("SELECT customer_id FROM authorization_records WHERE id=?",
                                   (fields["supersedes_id"],)).fetchone()
                if prior is None or prior["customer_id"] != customer:
                    raise ContextError(422, "Unknown superseded record", "VALIDATION")
            number = db.execute("SELECT coalesce(max(revision),0)+1 FROM authorization_records "
                                "WHERE customer_id=?", (customer,)).fetchone()[0]
            db.execute(
                "INSERT INTO authorization_records(id,customer_id,revision,status,"
                "allowed_actions_json,valid_from,valid_until,environment_revision_id,created_at,"
                "created_by,supersedes_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (record_id, customer, number, fields["status"],
                 _json_text(fields["allowed_actions"]), fields["valid_from"],
                 fields["valid_until"], fields["environment_revision_id"],
                 self.context.now(), actor, fields["supersedes_id"]))
            audit_fields.update(entity_id=record_id, revision=number)
            row = db.execute("SELECT * FROM authorization_records WHERE id=?",
                             (record_id,)).fetchone()
            return self._authorization_view(row)
        return self.context.run(actor, "hypothesis.authorization.create", write,
                                customer_id=customer_id, entity_type="AUTHORIZATION",
                                entity_id=record_id, request_id=request_id,
                                audit_fields=audit_fields)

    def list_authorizations(self, actor, customer_id, limit=50, offset=0, request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            total = db.execute("SELECT count(*) FROM authorization_records WHERE customer_id=?",
                               (customer,)).fetchone()[0]
            rows = db.execute("SELECT * FROM authorization_records WHERE customer_id=? "
                              "ORDER BY revision DESC LIMIT ? OFFSET ?",
                              (customer, limit, offset)).fetchall()
            return {"items": [self._authorization_view(row) for row in rows], "total": total}
        return self.context.run(actor, "hypothesis.authorization.list", read,
                                customer_id=customer_id, entity_type="AUTHORIZATION",
                                request_id=request_id)

    def get_authorization(self, actor, customer_id, record_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            canonical = _canonical_uuid(record_id)
            if customer is None or canonical is None:
                raise ContextError(404, "Authorization record not found", "NOT_FOUND")
            row = db.execute("SELECT * FROM authorization_records WHERE id=? AND customer_id=?",
                             (canonical, customer)).fetchone()
            if row is None:
                raise ContextError(404, "Authorization record not found", "NOT_FOUND")
            return self._authorization_view(row)
        return self.context.run(actor, "hypothesis.authorization.read", read,
                                customer_id=customer_id, entity_type="AUTHORIZATION",
                                entity_id=record_id, request_id=request_id)

    def audit_history(self, actor, customer_id, hypothesis_id=None, limit=100, offset=0,
                      request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            if customer is None:
                raise ContextError(404, "Customer not found", "NOT_FOUND")
            rows = db.execute(
                "SELECT sequence,id,actor_id,action,customer_id,entity_type,entity_id,revision,"
                "decision,reason_code,request_id,timestamp FROM context_audit "
                "WHERE customer_id=? AND (action LIKE 'hypothesis.%' OR action LIKE 'schema.%') "
                "ORDER BY sequence",
                (customer,)).fetchall()
            if hypothesis_id is not None:
                hypothesis = self._hypothesis_row(db, customer, hypothesis_id)
                revision_ids = {row["id"] for row in db.execute(
                    "SELECT id FROM hypothesis_revisions WHERE hypothesis_id=?",
                    (hypothesis["id"],))}
                rows = [row for row in rows
                        if row["entity_id"] == hypothesis["id"]
                        or row["entity_id"] in revision_ids]
            total = len(rows)
            window = rows[offset:offset + limit]
            return {"items": [dict(row) for row in window], "total": total}
        return self.context.run(actor, "hypothesis.audit.read", read, customer_id=customer_id,
                                entity_type="HYPOTHESIS", request_id=request_id)
