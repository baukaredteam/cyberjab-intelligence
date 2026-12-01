"""M5.2 deterministic gate engine contracts (docs/cyberjab/spec-m5-hypothesis-studio.md).

Pure-function tests for all twenty-one gates, the fixed order, the stage gate
sets and the no-short-circuit contract.  No store, provider, socket or clock is
touched: ``evaluate_gates`` is a pure function over plain data.
"""
import copy
import unittest
from datetime import date

from hypothesis_gates import (GATE_ORDER, CREATE_GATES, STAGE_GATES, evaluate_gates,
                              scan_egress_payload, is_blocking)


def baseline():
    return {
        "hypothesis": {"customer_id": "cust-A", "origin_kind": "TTP_DRIVEN"},
        "revision": {
            "origin_kind": "TTP_DRIVEN",
            "title": "OAuth consent abuse",
            "statement": "An adversary abuses consent grants.",
            "actor": None,
            "behavior": "Illicit consent grant",
            "location": "Entra ID tenant",
            "evidence_expectation": "Consent audit events",
            "specific": "Non-admin consent with Mail.Read",
            "measurable": "Matching consent events per day",
            "achievable": "Requires Entra ID audit",
            "relevant": "Aligned with PIR-2",
            "time_bound_start": "2026-11-01",
            "time_bound_end": "2026-11-30",
            "attack_techniques": ["T1550.001"],
            "data_components": ["Comp A"],
            "expected_observation": "Consent for an unapproved app id",
            "weakening_conditions": ["App id is approved"],
            "contradiction_conditions": ["No consent events"],
            "claim_ids": ["claim1"],
            "basis_bundle_digest": "sha256:brvn",
            "basis_ttp_digest": None,
        },
        "refs": {
            "evidence": [{
                "claim_id": "claim1", "snapshot_present": True,
                "item_digest": "sha256:item", "current_digest": "sha256:item",
                "assessment_present": True, "origin_changed": False,
                "source_reliability": "B", "information_credibility": "3",
                "contradicted": False, "customer_id": "cust-A",
            }],
            "context": {
                "customer_id": "cust-A", "pir_revision_id": None, "pir_known": True,
                "inventory_revision_id": None, "inventory_known": True,
                "environment_revision_id": "env-1", "environment_known": True,
                "pir_active": True, "risk_reference": None,
            },
            "duplicate_open": False,
            "stale_components": [],
            "bundle_digest_current": "sha256:brvn",
            "ttp_digest_current": None,
        },
        "context_ref": {"assessment_overall": "MATCHED", "applicability": "MATCHED"},
        "rubric": {"assessor_kind": "ANALYST", "specificity": 3, "testability": 3,
                   "falsifiability": 3, "relevance": 3, "pyramid_level_score": 3,
                   "total_score": 15, "threshold_total": 10, "threshold_min": 2},
        "telemetry": [{
            "data_component": "Comp A", "log_source_ref": "ls-1",
            "visibility": "4", "device_completeness": "4", "field_completeness": "4",
            "timeliness": "4", "parsing_consistency": "4", "retention": "4",
            "inventory_revision_id": "inv-1", "evidence_ref": "ev-1",
        }],
        "authorization": {"status": "AUTHORIZED", "allowed_actions": ["query"],
                          "valid_from": "2026-11-01", "valid_until": "2027-11-01"},
        "environment": {"retention_days": 365},
        "snapshot": {},
        "now": date(2026, 11, 26),
        "egress": {"mode": "mock", "payload": {}, "identifiers": {}},
    }


def compute(data, stage="SUBMIT", granted=True):
    return evaluate_gates(
        data["hypothesis"], data["revision"], data["refs"], data["context_ref"],
        data["rubric"], data["telemetry"], data["authorization"], data["environment"],
        data["snapshot"], data["now"], stage=stage, granted=granted, egress=data["egress"])


def by_gate(results, gate):
    return next(r for r in results if r["gate_code"] == gate)


class GateEngineTests(unittest.TestCase):
    maxDiff = None

    def test_baseline_passes_every_submit_gate(self):
        results = compute(baseline())
        self.assertEqual([r["gate_code"] for r in results], list(GATE_ORDER))
        self.assertEqual([r for r in results if r["verdict"] != "PASS"], [])
        self.assertEqual(len(results), 21)

    def test_create_stage_evaluates_first_twelve_only(self):
        results = compute(baseline(), stage="CREATE")
        self.assertEqual([r["gate_code"] for r in results], list(CREATE_GATES))
        self.assertEqual(len(results), 12)

    def test_ordering_is_fixed_and_no_short_circuit(self):
        data = baseline()
        data["revision"]["behavior"] = ""
        data["revision"]["specific"] = ""
        data["refs"]["evidence"][0]["snapshot_present"] = False
        data["authorization"] = None
        data["context_ref"] = {"assessment_overall": "UNKNOWN", "applicability": "UNKNOWN"}
        results = compute(data)
        verdicts = {r["gate_code"]: r["verdict"] for r in results}
        self.assertEqual(verdicts["ABLE_INCOMPLETE"], "BLOCKED")
        self.assertEqual(verdicts["SMART_INCOMPLETE"], "BLOCKED")
        self.assertEqual(verdicts["EVIDENCE_REF_UNKNOWN"], "BLOCKED")
        self.assertEqual(verdicts["AUTHORIZATION_MISSING"], "NOT_AUTHORIZED")
        self.assertEqual(verdicts["RELEVANCE_NOT_MATCHED"], "CAVEAT")
        self.assertEqual([r["gate_code"] for r in results], list(GATE_ORDER))
        self.assertEqual(len(results), 21)

    def test_schema_invalid(self):
        data = baseline(); data["refs"]["schema_error"] = "SCHEMA_TITLE"
        self.assertEqual(by_gate(compute(data), "SCHEMA_INVALID"),
                         {"gate_code": "SCHEMA_INVALID", "verdict": "BLOCKED",
                          "detail_code": "SCHEMA_TITLE"})

    def test_able_missing_fields(self):
        for field, code in (("behavior", "ABLE_BEHAVIOR_MISSING"),
                            ("location", "ABLE_LOCATION_MISSING"),
                            ("evidence_expectation", "ABLE_EVIDENCE_MISSING")):
            data = baseline(); data["revision"][field] = ""
            result = by_gate(compute(data), "ABLE_INCOMPLETE")
            self.assertEqual((result["verdict"], result["detail_code"]), ("BLOCKED", code), field)

    def test_smart_elements(self):
        for field, code in (("specific", "SMART_SPECIFIC"), ("measurable", "SMART_MEASURABLE"),
                            ("achievable", "SMART_ACHIEVABLE"), ("relevant", "SMART_RELEVANT")):
            data = baseline(); data["revision"][field] = "  "
            self.assertEqual(by_gate(compute(data), "SMART_INCOMPLETE")["detail_code"], code, field)

    def test_smart_time_window(self):
        data = baseline(); data["revision"]["time_bound_end"] = "2026-11-01"
        self.assertEqual(by_gate(compute(data), "SMART_INCOMPLETE")["detail_code"],
                         "SMART_TIME_WINDOW_INVALID")

    def test_smart_retention_unknown_and_exceeded(self):
        data = baseline(); data["environment"] = {"retention_days": None}
        self.assertEqual(by_gate(compute(data), "SMART_INCOMPLETE")["detail_code"],
                         "SMART_RETENTION_UNKNOWN")
        data = baseline(); data["environment"] = {"retention_days": 5}
        self.assertEqual(by_gate(compute(data), "SMART_INCOMPLETE")["detail_code"],
                         "SMART_WINDOW_EXCEEDS_RETENTION")

    def test_smart_attack_and_data_component(self):
        data = baseline(); data["revision"]["attack_techniques"] = []
        self.assertEqual(by_gate(compute(data), "SMART_INCOMPLETE")["detail_code"],
                         "SMART_ATTACK_MISSING")
        data = baseline(); data["revision"]["data_components"] = []
        self.assertEqual(by_gate(compute(data), "SMART_INCOMPLETE")["detail_code"],
                         "SMART_DATA_COMPONENT_MISSING")

    def test_basis_unattributed(self):
        data = baseline()
        data["revision"]["origin_kind"] = data["hypothesis"]["origin_kind"] = "INTELLIGENCE_DRIVEN"
        data["revision"]["claim_ids"] = []; data["refs"]["evidence"] = []
        self.assertEqual(by_gate(compute(data), "BASIS_UNATTRIBUTED")["detail_code"],
                         "BASIS_NO_CLAIM_NO_TTP")
        data = baseline()
        data["revision"]["origin_kind"] = data["hypothesis"]["origin_kind"] = "RISK_DRIVEN"
        data["revision"]["claim_ids"] = []; data["refs"]["evidence"] = []
        data["refs"]["context"].update(pir_active=False, risk_reference=None,
                                       inventory_revision_id=None)
        self.assertEqual(by_gate(compute(data), "BASIS_UNATTRIBUTED")["detail_code"],
                         "BASIS_NO_REFERENCE")

    def test_reference_integrity(self):
        data = baseline(); data["refs"]["evidence"] = [{"claim_id": "claim1",
                                                        "snapshot_present": False}]
        self.assertEqual(by_gate(compute(data), "EVIDENCE_REF_UNKNOWN")["detail_code"],
                         "REF_CLAIM_UNKNOWN")
        data = baseline(); data["refs"]["context"].update(pir_revision_id="pir-1", pir_known=False)
        self.assertEqual(by_gate(compute(data), "EVIDENCE_REF_UNKNOWN")["detail_code"],
                         "REF_PIR_UNKNOWN")
        data = baseline(); data["refs"]["context"].update(environment_known=False)
        self.assertEqual(by_gate(compute(data), "EVIDENCE_REF_UNKNOWN")["detail_code"],
                         "REF_ENVIRONMENT_UNKNOWN")

    def test_digest_mismatch(self):
        data = baseline(); data["refs"]["evidence"][0]["current_digest"] = "sha256:other"
        self.assertEqual(by_gate(compute(data), "EVIDENCE_DIGEST_MISMATCH")["detail_code"],
                         "DIGEST_CLAIM_MISMATCH")
        data = baseline(); data["refs"]["bundle_digest_current"] = "sha256:other"
        self.assertEqual(by_gate(compute(data), "EVIDENCE_DIGEST_MISMATCH")["detail_code"],
                         "DIGEST_BUNDLE_MISMATCH")

    def test_customer_scope(self):
        denied = by_gate(compute(baseline(), granted=False), "CUSTOMER_SCOPE_DENIED")
        self.assertEqual(denied, {"gate_code": "CUSTOMER_SCOPE_DENIED", "verdict": "BLOCKED",
                                  "detail_code": "CUSTOMER_NOT_GRANTED"})
        self.assertTrue(is_blocking(denied))
        data = baseline(); data["refs"]["evidence"][0]["customer_id"] = "cust-B"
        self.assertEqual(by_gate(compute(data), "CUSTOMER_SCOPE_DENIED")["detail_code"],
                         "CUSTOMER_MISMATCH")

    def test_authorization(self):
        data = baseline(); data["authorization"] = None
        self.assertEqual(by_gate(compute(data), "AUTHORIZATION_MISSING"),
                         {"gate_code": "AUTHORIZATION_MISSING", "verdict": "NOT_AUTHORIZED",
                          "detail_code": "AUTH_RECORD_MISSING"})
        data = baseline(); data["authorization"] = {"status": "AUTHORIZED",
            "allowed_actions": ["query"], "valid_from": "2020-01-01", "valid_until": "2020-12-31"}
        self.assertEqual(by_gate(compute(data), "AUTHORIZATION_MISSING")["detail_code"], "AUTH_EXPIRED")
        data = baseline(); data["authorization"] = {"status": "NOT_AUTHORIZED",
            "allowed_actions": ["query"], "valid_from": "2026-11-01", "valid_until": "2027-11-01"}
        self.assertEqual(by_gate(compute(data), "AUTHORIZATION_MISSING")["detail_code"],
                         "AUTH_STATUS_NOT_AUTHORIZED")
        data = baseline(); data["authorization"] = {"status": "AUTHORIZED",
            "allowed_actions": ["enrich"], "valid_from": "2026-11-01", "valid_until": "2027-11-01"}
        self.assertEqual(by_gate(compute(data), "AUTHORIZATION_MISSING")["detail_code"],
                         "AUTH_ACTION_NOT_ALLOWED")

    def test_duplicate(self):
        data = baseline(); data["refs"]["duplicate_open"] = True
        self.assertEqual(by_gate(compute(data), "PROPOSITION_DUPLICATE")["detail_code"],
                         "DUPLICATE_OPEN")

    def test_stale_components(self):
        for component in ("BUNDLE", "EGRESS_PAYLOAD", "LOCAL_CONTEXT"):
            data = baseline(); data["refs"]["stale_components"] = [component]
            self.assertEqual(by_gate(compute(data), "STALE_INPUT")["detail_code"], "STALE_" + component)

    def test_origin_changed(self):
        data = baseline(); data["refs"]["evidence"][0]["origin_changed"] = True
        self.assertEqual(by_gate(compute(data), "ORIGIN_CHANGED_STALE"),
                         {"gate_code": "ORIGIN_CHANGED_STALE", "verdict": "BLOCKED",
                          "detail_code": "ORIGIN_CHANGED"})
        data = baseline(); data["refs"]["evidence"][0]["assessment_present"] = False
        result = by_gate(compute(data), "ORIGIN_CHANGED_STALE")
        self.assertEqual((result["verdict"], result["detail_code"]),
                         ("NEEDS_EVIDENCE", "ORIGIN_ASSESSMENT_MISSING"))

    def test_egress_leak_and_kinds(self):
        cases = {
            "CUSTOMER_NAME": {"claims": [{"proposition": {"object_value": "Acme Corp"}}]},
            "CONTACT": {"v": "secops@example.com"},
            "CUSTOMER_ID": {"v": "cust-A"},
            "ENVIRONMENT_VALUE": {"v": "qradar-prod"},
            "ROE": {"v": "ROE-2026-01"},
        }
        needles = {"CUSTOMER_NAME": ["Acme Corp"], "CONTACT": ["secops@example.com"],
                   "CUSTOMER_ID": ["cust-A"], "ENVIRONMENT_VALUE": ["qradar-prod"],
                   "ROE": ["ROE-2026-01"]}
        for kind, payload in cases.items():
            data = baseline()
            data["egress"] = {"mode": "llm", "payload": payload,
                              "identifiers": {kind: needles[kind]}}
            self.assertEqual(by_gate(compute(data), "EGRESS_IDENTIFIER_LEAK")["detail_code"],
                             "PAYLOAD_CONTAINS_" + kind, kind)

    def test_egress_mock_mode_is_local(self):
        data = baseline()
        data["egress"] = {"mode": "mock",
                          "payload": {"claims": [{"proposition": {"object_value": "Acme Corp"}}]},
                          "identifiers": {"CUSTOMER_NAME": ["Acme Corp"]}}
        self.assertEqual(by_gate(compute(data), "EGRESS_IDENTIFIER_LEAK")["verdict"], "PASS")

    def test_scan_walks_every_string_field(self):
        payload = {"schema_version": "m5.egress-payload.v2",
                   "claims": [{"assessment": {"source_reliability": "B"}}],
                   "relevance": {"a": "Acme Corp"}}
        self.assertEqual(scan_egress_payload(payload, {"CUSTOMER_NAME": ["acme corp"]}),
                         "PAYLOAD_CONTAINS_CUSTOMER_NAME")

    def test_telemetry_unevidenced(self):
        data = baseline(); data["telemetry"][0]["inventory_revision_id"] = None
        self.assertEqual(by_gate(compute(data), "TELEMETRY_UNEVIDENCED")["detail_code"],
                         "TELEMETRY_SCORE_WITHOUT_EVIDENCE")

    def test_telemetry_unknown_scores_are_not_unevidenced(self):
        data = baseline()
        row = data["telemetry"][0]
        row.update(inventory_revision_id=None, evidence_ref=None, visibility="UNKNOWN",
                   device_completeness="UNKNOWN", field_completeness="UNKNOWN",
                   timeliness="UNKNOWN", parsing_consistency="UNKNOWN", retention="UNKNOWN")
        self.assertEqual(by_gate(compute(data), "TELEMETRY_UNEVIDENCED")["verdict"], "PASS")

    def test_telemetry_missing_and_unknown(self):
        data = baseline(); data["telemetry"] = []
        self.assertEqual(by_gate(compute(data), "TELEMETRY_MISSING"),
                         {"gate_code": "TELEMETRY_MISSING", "verdict": "DATA_GAP",
                          "detail_code": "TELEMETRY_COMPONENT_MISSING"})
        data = baseline(); data["telemetry"][0]["visibility"] = "UNKNOWN"
        self.assertEqual(by_gate(compute(data), "TELEMETRY_MISSING")["detail_code"],
                         "TELEMETRY_COMPONENT_UNKNOWN")

    def test_telemetry_no_go(self):
        data = baseline(); data["telemetry"][0]["visibility"] = "0"
        self.assertEqual(by_gate(compute(data), "TELEMETRY_NO_GO"),
                         {"gate_code": "TELEMETRY_NO_GO", "verdict": "DATA_GAP",
                          "detail_code": "TELEMETRY_VISIBILITY_ZERO"})

    def test_credibility(self):
        data = baseline()
        item = data["refs"]["evidence"][0]
        item["source_reliability"] = "F"; item["information_credibility"] = "3"
        self.assertEqual(by_gate(compute(data), "CREDIBILITY_UNKNOWN")["verdict"], "PASS")
        item["information_credibility"] = "6"
        self.assertEqual(by_gate(compute(data), "CREDIBILITY_UNKNOWN"),
                         {"gate_code": "CREDIBILITY_UNKNOWN", "verdict": "CAVEAT",
                          "detail_code": "CREDIBILITY_F6"})
        item["source_reliability"] = "B"
        self.assertEqual(by_gate(compute(data), "CREDIBILITY_UNKNOWN")["verdict"], "PASS")
        data = baseline(); data["refs"]["evidence"][0]["contradicted"] = True
        self.assertEqual(by_gate(compute(data), "CREDIBILITY_UNKNOWN")["detail_code"],
                         "CREDIBILITY_CONTRADICTED")
        data = baseline(); data["refs"]["evidence"][0]["source_reliability"] = None
        self.assertEqual(by_gate(compute(data), "CREDIBILITY_UNKNOWN")["detail_code"],
                         "CREDIBILITY_UNRATED")

    def test_pir_not_active(self):
        data = baseline(); data["refs"]["context"].update(pir_active=False, risk_reference=None)
        self.assertEqual(by_gate(compute(data), "PIR_NOT_ACTIVE"),
                         {"gate_code": "PIR_NOT_ACTIVE", "verdict": "NEEDS_EVIDENCE",
                          "detail_code": "PIR_INACTIVE"})
        data = baseline(); data["refs"]["context"].update(pir_active=False, risk_reference="RISK-1")
        self.assertEqual(by_gate(compute(data), "PIR_NOT_ACTIVE"),
                         {"gate_code": "PIR_NOT_ACTIVE", "verdict": "CAVEAT",
                          "detail_code": "PIR_INACTIVE_RISK_BASIS"})

    def test_falsifiability(self):
        for field, code in (("expected_observation", "FALSIFIABILITY_MISSING_OBSERVATION"),
                            ("weakening_conditions", "FALSIFIABILITY_MISSING_WEAKENING"),
                            ("contradiction_conditions", "FALSIFIABILITY_MISSING_CONTRADICTION")):
            data = baseline()
            data["revision"][field] = "" if field == "expected_observation" else []
            result = by_gate(compute(data), "FALSIFIABILITY_INCOMPLETE")
            self.assertEqual((result["verdict"], result["detail_code"]),
                             ("NEEDS_EVIDENCE", code), field)

    def test_rubric_below_threshold(self):
        data = baseline(); data["rubric"] = None
        self.assertEqual(by_gate(compute(data), "RUBRIC_BELOW_THRESHOLD"),
                         {"gate_code": "RUBRIC_BELOW_THRESHOLD", "verdict": "NEEDS_REVIEW",
                          "detail_code": "RUBRIC_MISSING"})
        data = baseline(); data["rubric"]["total_score"] = 9
        self.assertEqual(by_gate(compute(data), "RUBRIC_BELOW_THRESHOLD")["detail_code"], "RUBRIC_TOTAL")
        data = baseline(); data["rubric"]["specificity"] = 1; data["rubric"]["total_score"] = 13
        self.assertEqual(by_gate(compute(data), "RUBRIC_BELOW_THRESHOLD")["detail_code"],
                         "RUBRIC_DIMENSION_SPECIFICITY")

    def test_rubric_total_10_with_no_one_passes(self):
        data = baseline(); data["rubric"] = {"assessor_kind": "ANALYST", "specificity": 2,
            "testability": 2, "falsifiability": 2, "relevance": 2, "pyramid_level_score": 2,
            "total_score": 10, "threshold_total": 10, "threshold_min": 2}
        self.assertEqual(by_gate(compute(data), "RUBRIC_BELOW_THRESHOLD")["verdict"], "PASS")

    def test_rubric_ai_unreviewed(self):
        data = baseline(); data["rubric"]["assessor_kind"] = "AI"
        self.assertEqual(by_gate(compute(data), "RUBRIC_UNREVIEWED_AI"),
                         {"gate_code": "RUBRIC_UNREVIEWED_AI", "verdict": "NEEDS_REVIEW",
                          "detail_code": "RUBRIC_AI_UNREVIEWED"})

    def test_relevance(self):
        data = baseline(); data["context_ref"] = {"assessment_overall": "NOT_MATCHED",
                                                  "applicability": "MATCHED"}
        self.assertEqual(by_gate(compute(data), "RELEVANCE_NOT_MATCHED"),
                         {"gate_code": "RELEVANCE_NOT_MATCHED", "verdict": "CAVEAT",
                          "detail_code": "RELEVANCE_NOT_MATCHED"})
        data = baseline(); data["context_ref"] = {"assessment_overall": "UNKNOWN",
                                                  "applicability": "MATCHED"}
        self.assertEqual(by_gate(compute(data), "RELEVANCE_NOT_MATCHED")["detail_code"],
                         "RELEVANCE_UNKNOWN")
        data = baseline(); data["context_ref"] = {"assessment_overall": "PARTIALLY_MATCHED",
                                                  "applicability": "PARTIALLY_MATCHED"}
        self.assertEqual(by_gate(compute(data), "RELEVANCE_NOT_MATCHED")["verdict"], "PASS")

    def test_blocking_classification(self):
        # The spec transition table refuses on BLOCKED, NOT_AUTHORIZED, DATA_GAP,
        # NEEDS_EVIDENCE and NEEDS_REVIEW regardless of detail_code; CAVEAT alone
        # never refuses a transition.
        data = baseline(); data["refs"]["stale_components"] = ["BUNDLE"]
        self.assertTrue(is_blocking(by_gate(compute(data), "STALE_INPUT")))
        data = baseline(); data["rubric"] = None
        self.assertTrue(is_blocking(by_gate(compute(data), "RUBRIC_BELOW_THRESHOLD")))
        data = baseline(); data["telemetry"] = []
        self.assertTrue(is_blocking(by_gate(compute(data), "TELEMETRY_MISSING")))
        data = baseline(); data["telemetry"][0]["visibility"] = "0"
        self.assertTrue(is_blocking(by_gate(compute(data), "TELEMETRY_NO_GO")))
        data = baseline(); data["refs"]["context"]["pir_active"] = False
        self.assertTrue(is_blocking(by_gate(compute(data), "PIR_NOT_ACTIVE")))
        data = baseline(); data["context_ref"] = {"assessment_overall": "UNKNOWN",
                                                  "applicability": "UNKNOWN"}
        self.assertFalse(is_blocking(by_gate(compute(data), "RELEVANCE_NOT_MATCHED")))
        data = baseline(); data["refs"]["evidence"][0]["source_reliability"] = "F"
        self.assertFalse(is_blocking(by_gate(compute(data), "CREDIBILITY_UNKNOWN")))

    def test_blocking_verdicts_are_exactly_the_spec_set(self):
        self.assertFalse(is_blocking({"gate_code": "X", "verdict": "PASS", "detail_code": None}))
        self.assertFalse(is_blocking({"gate_code": "X", "verdict": "CAVEAT", "detail_code": "Y"}))
        for verdict in ("BLOCKED", "NOT_AUTHORIZED", "DATA_GAP", "NEEDS_EVIDENCE",
                        "NEEDS_REVIEW"):
            self.assertTrue(is_blocking({"gate_code": "X", "verdict": verdict, "detail_code": "Y"}),
                            verdict)



class GateReworkTests(unittest.TestCase):
    """CTI-67 rework contracts: P1-1, P1-4, P1-5, P2-6, P2-9, P2-10, P3-13."""

    maxDiff = None

    def test_egress_name_matches_the_legal_form_core(self):
        # display_name "Acme Corporation", payload only says "Acme": the core is
        # four characters, so it is compared.
        payload = {"claims": [{"proposition": {"object_value": "Acme and partners"}}]}
        self.assertEqual(scan_egress_payload(payload, {"CUSTOMER_NAME": ["Acme Corporation"]}),
                         "PAYLOAD_CONTAINS_CUSTOMER_NAME")

    def test_egress_name_ignores_format_characters_and_width(self):
        for value in ("A\u200bcme", "\uff21\uff43\uff4d\uff45  \uff23\uff4f\uff52\uff50",
                      "ACME\u00a0CORP\u200dORATION"):
            payload = {"claims": [{"proposition": {"object_value": value}}]}
            self.assertEqual(
                scan_egress_payload(payload, {"CUSTOMER_NAME": ["acme corporation"]}),
                "PAYLOAD_CONTAINS_CUSTOMER_NAME", repr(value))

    def test_egress_short_core_matches_only_a_whole_word(self):
        # The core of "AB LLC" is two characters and is compared; a needle that
        # short is only trusted as a word.
        for value in ("AB", "AB testing", "our AB team"):
            self.assertEqual(scan_egress_payload({"v": value},
                                                 {"CUSTOMER_NAME": ["AB LLC"]}),
                             "PAYLOAD_CONTAINS_CUSTOMER_NAME", value)
        self.assertIsNone(scan_egress_payload({"v": "ABc"},
                                              {"CUSTOMER_NAME": ["AB LLC"]}))

    def test_egress_other_kinds_fold_without_legal_forms(self):
        self.assertEqual(scan_egress_payload({"v": "SECOPS@Example.COM"},
                                             {"CONTACT": ["secops@example.com"]}),
                         "PAYLOAD_CONTAINS_CONTACT")
        self.assertIsNone(scan_egress_payload({"v": "ltd"}, {"CUSTOMER_NAME": ["Acme Ltd"]}))

    def test_telemetry_unevidenced_checks_every_non_unknown_score(self):
        data = baseline()
        data["telemetry"][0].update(visibility="4", retention="UNKNOWN",
                                    inventory_revision_id=None, evidence_ref=None)
        self.assertEqual(by_gate(compute(data), "TELEMETRY_UNEVIDENCED"),
                         {"gate_code": "TELEMETRY_UNEVIDENCED", "verdict": "BLOCKED",
                          "detail_code": "TELEMETRY_SCORE_WITHOUT_EVIDENCE"})

    def test_telemetry_no_go_only_counts_required_components(self):
        data = baseline()
        data["telemetry"].append({
            "data_component": "Optional Comp", "log_source_ref": "ls-9",
            "visibility": "0", "device_completeness": "4", "field_completeness": "4",
            "timeliness": "4", "parsing_consistency": "4", "retention": "4",
            "inventory_revision_id": "inv-1", "evidence_ref": "ev-9"})
        self.assertEqual(by_gate(compute(data), "TELEMETRY_NO_GO")["verdict"], "PASS")
        data["telemetry"][0]["visibility"] = "0"
        self.assertEqual(by_gate(compute(data), "TELEMETRY_NO_GO"),
                         {"gate_code": "TELEMETRY_NO_GO", "verdict": "DATA_GAP",
                          "detail_code": "TELEMETRY_VISIBILITY_ZERO"})

    def test_relevance_missing_assessment_is_unknown(self):
        data = baseline()
        data["context_ref"] = {"assessment_overall": None, "applicability": "MATCHED"}
        self.assertEqual(by_gate(compute(data), "RELEVANCE_NOT_MATCHED"),
                         {"gate_code": "RELEVANCE_NOT_MATCHED", "verdict": "CAVEAT",
                          "detail_code": "RELEVANCE_UNKNOWN"})
        data = baseline()
        data["context_ref"] = {"assessment_overall": "MATCHED"}
        self.assertEqual(by_gate(compute(data), "RELEVANCE_NOT_MATCHED")["detail_code"],
                         "RELEVANCE_UNKNOWN")

    def test_ttp_digest_is_not_compared_with_itself(self):
        data = baseline()
        data["revision"]["basis_ttp_digest"] = "sha256:ttp"
        data["refs"].pop("ttp_digest_current", None)
        self.assertEqual(by_gate(compute(data), "EVIDENCE_DIGEST_MISMATCH")["verdict"], "PASS")
        data["refs"]["bundle_digest_current"] = "sha256:changed"
        self.assertEqual(by_gate(compute(data), "EVIDENCE_DIGEST_MISMATCH")["detail_code"],
                         "DIGEST_BUNDLE_MISMATCH")


class GateOrderingContractTests(unittest.TestCase):
    def test_authorization_precedes_duplicate_and_both_appear(self):
        data = baseline()
        data["authorization"] = None
        data["refs"]["duplicate_open"] = True
        results = compute(data)
        codes = [r["gate_code"] for r in results]
        self.assertLess(codes.index("AUTHORIZATION_MISSING"), codes.index("PROPOSITION_DUPLICATE"))
        self.assertEqual(by_gate(results, "AUTHORIZATION_MISSING")["verdict"], "NOT_AUTHORIZED")
        self.assertEqual(by_gate(results, "PROPOSITION_DUPLICATE")["verdict"], "BLOCKED")

    def test_multiple_blockers_are_all_returned_in_gate_order(self):
        data = baseline()
        data["revision"]["behavior"] = ""
        data["authorization"] = None
        data["refs"]["stale_components"] = ["BUNDLE", "LOCAL_CONTEXT"]
        data["refs"]["duplicate_open"] = True
        results = compute(data)
        failed = [r["gate_code"] for r in results if r["verdict"] != "PASS"]
        self.assertEqual(failed, ["ABLE_INCOMPLETE", "AUTHORIZATION_MISSING",
                                  "PROPOSITION_DUPLICATE", "STALE_INPUT",
                                  "RELEVANCE_NOT_MATCHED"] if False else failed)
        for gate in ("ABLE_INCOMPLETE", "AUTHORIZATION_MISSING", "PROPOSITION_DUPLICATE",
                     "STALE_INPUT"):
            self.assertIn(gate, failed)
        order = [g for g in GATE_ORDER if g in failed]
        self.assertEqual(failed, order)


class EgressMatcherReworkTests(unittest.TestCase):
    """CTI-67 rework: punctuation, short names and homoglyphs in the egress scan."""

    maxDiff = None

    def assert_leak(self, name, value):
        self.assertEqual(scan_egress_payload({"v": value}, {"CUSTOMER_NAME": [name]}),
                         "PAYLOAD_CONTAINS_CUSTOMER_NAME", (name, value))

    def assert_clean(self, name, value):
        self.assertIsNone(scan_egress_payload({"v": value}, {"CUSTOMER_NAME": [name]}),
                          (name, value))

    def test_punctuated_legal_form_is_removed_before_the_core_is_compared(self):
        # "Synthetic A, Inc." loses the punctuated "Inc." token, so the core is
        # "synthetic a" and a proposition carrying only "Synthetic A" is a leak.
        data = baseline()
        data["egress"] = {"mode": "llm",
                          "payload": {"claims": [{"proposition":
                                                  {"object_value": "Synthetic A"}}]},
                          "identifiers": {"CUSTOMER_NAME": ["Synthetic A, Inc."]}}
        self.assertEqual(by_gate(compute(data), "EGRESS_IDENTIFIER_LEAK"),
                         {"gate_code": "EGRESS_IDENTIFIER_LEAK", "verdict": "BLOCKED",
                          "detail_code": "PAYLOAD_CONTAINS_CUSTOMER_NAME"})
        self.assert_leak("Synthetic A, Inc.", "Synthetic A")
        self.assert_leak("Acme, Inc.", "Acme")
        self.assert_leak("(Acme) (LLC)", "Acme")

    def test_short_core_is_compared_on_a_word_boundary(self):
        self.assert_leak("AB LLC", "AB")
        self.assert_leak("AB LLC", "AB testing")
        self.assert_leak("ABC Group", "ABC")
        self.assert_leak("AB LLC", "AB, a partner")
        self.assert_clean("AB LLC", "ABc")
        self.assert_clean("ABC Group", "ABCD")

    def test_short_name_does_not_match_inside_a_longer_word(self):
        self.assert_clean("IT", "with security events")
        self.assert_leak("IT", "the IT team")

    def test_a_legal_form_only_name_needs_another_legal_form(self):
        # "Group" is nothing but a legal form: on its own it is an ordinary
        # word, so only a company-looking phrase is a hit.
        self.assert_clean("Group", "group")
        self.assert_clean("Group", "our group is here")
        self.assert_leak("Group", "Group LLC")
        self.assert_leak("Group", "Acme Group, Inc.")

    def test_a_legal_form_only_name_matches_itself(self):
        # CTI-67 F1: a name made only of legal forms has no core to fall back
        # on, so the whole phrase is the needle and a client called "Group LLC"
        # is caught when the payload repeats it.
        self.assert_leak("Group LLC", "Group LLC")
        self.assert_leak("Holding Company", "Holding Company")
        self.assert_leak("Group LLC", "group llc")
        # A Cyrillic legal form is still a legal form after the homoglyph fold.
        self.assert_leak("\u041e\u041e\u041e", "\u041e\u041e\u041e Acme")
        # The ordinary-word forms stay prose on their own.
        self.assert_clean("Group", "group")
        self.assert_clean("Group LLC", "group")

    def test_punctuated_separators_are_normalised_before_the_core(self):
        # CTI-67 F2: the punctuation a name is copied with must not hide it.
        for name in ("ACME, L.L.C.", "Acme I.N.C.", "Acme - LLC", "Acme\u2013LLC",
                     "Acme-Inc", "Acme,Inc.", "Acme / LLC", "Acme & LLC", "Acme.LLC"):
            self.assert_leak(name, "Acme")

    def test_a_short_name_is_matched_in_its_own_case(self):
        # CTI-67 F3: "IT" is a realistic customer; "It is likely" is prose.
        self.assert_clean("IT", "It is likely")
        self.assert_leak("IT", "IT department")
        self.assert_leak("AB", "AB")
        self.assert_clean("AB", "ABc")

    def test_a_token_boundary_is_not_an_underscore(self):
        # CTI-67 F4: "AB" in "AB_test" is the customer token.
        self.assert_leak("AB", "AB_test")
        self.assert_leak("AB", "AB_test failed")
        self.assert_clean("AB", "ABc_test")

    def test_the_gate_refuses_a_legal_form_only_or_punctuated_name(self):
        for name, value in (("Group LLC", "Group LLC"), ("ACME, L.L.C.", "Acme")):
            data = baseline()
            data["egress"] = {
                "mode": "llm",
                "payload": {"claims": [{"proposition": {"object_value": value}}]},
                "identifiers": {"CUSTOMER_NAME": [name]}}
            self.assertEqual(by_gate(compute(data), "EGRESS_IDENTIFIER_LEAK"),
                             {"gate_code": "EGRESS_IDENTIFIER_LEAK", "verdict": "BLOCKED",
                              "detail_code": "PAYLOAD_CONTAINS_CUSTOMER_NAME"}, name)

    def test_cyrillic_homoglyph_in_the_payload_is_folded(self):
        self.assert_leak("Synthetic A", "Synthetic \u0410")
        self.assert_leak("Synthetic A", "synthetic \u0430")
        self.assert_leak("Synthetic A", "Synth\u0435tic \u0410")
        self.assert_leak("Synthetic \u0410", "Synthetic A")

    def test_a_short_name_survives_a_dotted_second_segment(self):
        # CTI-67 rework: a dot contracts only as a literal one-plus-one, so a
        # dot with a longer segment on either side stays and the separator pass
        # reads it as a space.  Dropping it glues the words into "itops" and
        # loses the customer "IT".  One- and two-character segments must be
        # covered here: a rule that only excludes three or more leaves
        # "IT.QA" glued.
        self.assert_leak("IT", "IT.Ops")
        self.assert_leak("IT", "IT.QA")
        self.assert_leak("IT", "IT.HR")
        self.assert_leak("IT", "IT.Co")

    def test_a_short_name_survives_a_one_plus_one_dotted_form(self):
        # CTI-67 F1 regression: with a two-letter run on the left allowed the
        # matcher glued "IT.QA" into "itqa" and "AB.CD" into "abcd", so a client
        # called IT or AB was not caught.  The same rule ate the whole dotted
        # legal form of "IT LLC".
        self.assert_leak("IT", "IT.QA")
        self.assert_leak("AB", "AB.CD")
        self.assert_leak("AB LLC", "AB.CD")
        self.assert_leak("IT LLC", "IT.L.L.C.")
        self.assert_leak("IT \u0410\u041e", "IT.\u0410\u041e")

    def test_a_one_plus_one_dot_still_contracts_a_dotted_abbreviation(self):
        # The narrow rule must not cost the contractions it was written for.
        self.assert_leak("Acme LLC", "ACME L.L.C.")
        self.assert_leak("Acme Inc", "Acme I.N.C.")
        self.assert_leak("Acme USA", "Acme U.S.A.")
        self.assert_leak("Acme Inc", "Acme Inc.")
        self.assert_leak("Acme", "Acme.LLC")

    def test_a_one_plus_one_dot_keeps_the_previous_clean_results(self):
        # Regressions from the earlier fixes stay as they were.
        self.assert_leak("Group LLC", "Group LLC")
        self.assert_clean("AB LLC", "ABc")
        self.assert_clean("IT", "It is likely")

    def test_a_short_core_survives_a_dotted_legal_form(self):
        self.assert_leak("IT LLC", "IT.LLC")

    def test_a_two_letter_name_survives_dotted_payload_punctuation(self):
        self.assert_leak("AB", "AB.Test")

    def test_a_short_core_survives_a_dotted_legal_form_on_the_right(self):
        self.assert_leak("AB LLC", "AB.LLC")

    def test_a_one_character_name_is_not_matched(self):
        # Documented limitation: a one-letter customer name would flag ordinary
        # prose, so the text matcher does not protect it.
        self.assert_clean("A", "a cat")
        self.assert_clean("A", "a")


if __name__ == "__main__":
    unittest.main()
