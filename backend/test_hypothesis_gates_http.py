"""M5.2 gate integration over the real M2 router stack.

Exercises the documented refusals: 422 GATES_BLOCKED with detail codes at
CREATE (no gate run, no row), 409 with gate_run_id at SUBMIT/APPROVE (gate run
persisted with one row per gate in fixed order), caveat acknowledgements, stale
input, telemetry evidence and customer isolation.  No provider, socket or model.
"""
from contextlib import contextmanager
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from customer_context import ContextError
from customer_registry import RegistryError
from customer_context_routes import build_router as build_context_router
from customer_registry_routes import build_router as build_registry_router, registry_response_policy
from hypothesis_gates import GATE_ORDER
from hypothesis_studio_routes import build_router as build_hypothesis_router
from test_hypothesis_studio import StudioFixture, USERS


def current_user(request: Request):
    token = request.headers.get("Authorization", "")
    if not token.startswith("Bearer "):
        raise HTTPException(401, "Verified workforce session required")
    user = USERS.get(token[7:])
    if user is None:
        raise HTTPException(401, "Verified workforce session required")
    return dict(user, mode="server")


def auth(name):
    return {"Authorization": "Bearer " + name}


class GatesHTTPTests(StudioFixture):
    def setUp(self):
        super().setUp()
        self.app = FastAPI()
        self.app.middleware("http")(registry_response_policy)
        self.app.include_router(build_registry_router(current_user, self.registry))
        self.app.include_router(build_context_router(current_user, self.context))
        self.app.include_router(build_hypothesis_router(current_user, self.context,
                                                       bundle_lookup=self.bundle))

    @contextmanager
    def client(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}):
            with TestClient(self.app) as client:
                yield client

    def payload(self, **changes):
        return {"origin_kind": "TTP_DRIVEN", "trigger_type": "CTI",
                "trigger_ref": "TL-2026-0001", "campaign_label": "oauth-abuse",
                "revision": self.revision(**changes)}

    def transition(self, created):
        return {"expected_state_version": created["state_version"],
                "expected_revision_digest": created["revision"]["revision_digest"]}

    def path(self, created, suffix=""):
        return "/api/mssp/customers/%s/hypotheses/%s%s" % (self.a, created["id"], suffix)

    def submit_path(self, created):
        return (self.path(created) + "/revisions/" + created["current_revision_id"] + "/submit")

    def test_create_gate_refusal_422_with_detail_code(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            refused = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"),
                                  json=self.payload(able={"actor": None, "behavior": "",
                                                          "location": "Entra ID",
                                                          "evidence": "Consent audit"}))
            self.assertEqual(refused.status_code, 422, refused.text)
            body = refused.json()
            self.assertEqual(body["reason_code"], "GATES_BLOCKED")
            self.assertIn("ABLE_BEHAVIOR_MISSING", body["gate_codes"])
            listed = client.get("/api/mssp/customers/%s/hypotheses" % self.a,
                                headers=auth("analyst_a"))
            self.assertEqual(listed.json()["total"], 0)
        with self.context.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM quality_gate_runs").fetchone()[0], 0)

    def test_create_gate_returns_all_failures_in_order(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            refused = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"),
                                  json=self.payload(
                                      able={"actor": None, "behavior": "", "location": "Entra ID",
                                            "evidence": "Consent audit"},
                                      smart={"specific": "", "measurable": "count",
                                             "achievable": "audit", "relevant": "",
                                             "time_bound": {"start": "2026-11-01",
                                                            "end": "2026-11-30"}}))
            self.assertEqual(refused.status_code, 422, refused.text)
            codes = refused.json()["gate_codes"]
            self.assertEqual(codes, ["ABLE_BEHAVIOR_MISSING", "SMART_SPECIFIC"])

    def test_create_window_exceeding_retention_is_422(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            refused = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"),
                                  json=self.payload(
                                      smart={"specific": "s", "measurable": "m",
                                             "achievable": "a", "relevant": "r",
                                             "time_bound": {"start": "2020-01-01",
                                                            "end": "2026-11-30"}}))
            self.assertEqual(refused.status_code, 422, refused.text)
            self.assertIn("SMART_WINDOW_EXCEEDS_RETENTION", refused.json()["gate_codes"])

    def test_submit_persists_twenty_one_gate_rows_in_order(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            self.qualify(created)
            submitted = client.post(self.submit_path(created), headers=auth("analyst_a"),
                                    json=self.transition(created))
            self.assertEqual(submitted.status_code, 200, submitted.text)
            current = submitted.json()
            gates = client.get(self.path(current, "/gates"), headers=auth("analyst_a"))
            self.assertEqual(gates.status_code, 200)
            run = gates.json()["items"][0]
            self.assertEqual(run["run_kind"], "SUBMIT")
            self.assertEqual([r["gate_code"] for r in run["results"]], list(GATE_ORDER))
            self.assertEqual(len(run["results"]), 21)
            verdicts = {r["gate_code"]: r["verdict"] for r in run["results"]}
            self.assertEqual(verdicts["ABLE_INCOMPLETE"], "PASS")
            self.assertNotIn("CHALLENGE_REQUIRED", verdicts)
            self.assertNotIn("CAVEAT_UNACKNOWLEDGED", verdicts)

    def test_submit_rubric_failure_is_409_with_gate_run(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            rubric = client.post(self.path(created, "/rubric"), headers=auth("analyst_a"),
                                 json={"specificity": 1, "testability": 2, "falsifiability": 2,
                                       "relevance": 2, "pyramid_level_score": 2,
                                       "explanation": {"specificity": "s", "testability": "t",
                                                       "falsifiability": "f", "relevance": "r",
                                                       "pyramid_level_score": "p"}})
            self.assertEqual(rubric.status_code, 201, rubric.text)
            refused = client.post(self.submit_path(created), headers=auth("analyst_a"),
                                  json=self.transition(created))
            self.assertEqual(refused.status_code, 409, refused.text)
            body = refused.json()
            self.assertEqual(body["reason_code"], "RUBRIC_BELOW_THRESHOLD")
            self.assertTrue(body["gate_run_id"])
            self.assertIn("RUBRIC_TOTAL", body["gate_codes"])
            still = client.get(self.path(created), headers=auth("analyst_a")).json()
            self.assertEqual(still["state"], "DRAFT")
            run = client.get(self.path(created, "/gates/" + body["gate_run_id"]),
                             headers=auth("analyst_a"))
            self.assertEqual(run.status_code, 200)
            self.assertEqual(len(run.json()["results"]), 21)

    def test_submit_falsifiability_missing_is_409(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"),
                                  json=self.payload(weakening_conditions=[])).json()
            refused = client.post(self.submit_path(created), headers=auth("analyst_a"),
                                  json=self.transition(created))
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertIn("FALSIFIABILITY_MISSING_WEAKENING", refused.json()["gate_codes"])

    def test_approve_requires_caveat_acknowledgement(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            self.qualify(created)
            submitted = client.post(self.submit_path(created), headers=auth("analyst_a"),
                                    json=self.transition(created)).json()
            review_path = (self.path(submitted) + "/revisions/" + submitted["current_revision_id"]
                           + "/review")
            body = {"decision": "APPROVE", "expected_state_version": submitted["state_version"],
                    "expected_revision_digest": submitted["revision"]["revision_digest"]}
            refused = client.post(review_path, headers=auth("analyst_b"), json=body)
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertEqual(refused.json()["reason_code"], "CAVEAT_UNACKNOWLEDGED")
            self.assertIn("RELEVANCE_UNKNOWN", refused.json()["gate_codes"])
            self.assertIn("PIR_INACTIVE_RISK_BASIS", refused.json()["gate_codes"])
            body["caveat_acknowledgements"] = ["RELEVANCE_UNKNOWN", "PIR_INACTIVE_RISK_BASIS"]
            approved = client.post(review_path, headers=auth("analyst_b"), json=body)
            self.assertEqual(approved.status_code, 200, approved.text)
            self.assertEqual(approved.json()["state"], "APPROVED")
            gates = client.get(self.path(approved.json(), "/gates"), headers=auth("analyst_a"))
            self.assertEqual(gates.json()["items"][0]["run_kind"], "APPROVE")
            self.assertEqual(len(gates.json()["items"][0]["results"]), 21)

    def test_telemetry_score_without_evidence_is_422(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            refused = client.post(self.path(created, "/telemetry"), headers=auth("analyst_a"),
                                  json={"data_component": "Application Log: Application Log Content",
                                        "log_source_ref": "ls-1", "visibility": "4",
                                        "device_completeness": "4", "field_completeness": "4",
                                        "timeliness": "4", "parsing_consistency": "4",
                                        "retention": "4"})
            self.assertEqual(refused.status_code, 422, refused.text)
            self.assertIn("TELEMETRY_SCORE_WITHOUT_EVIDENCE", refused.json()["gate_codes"])
            rows = client.get(self.path(created, "/telemetry"), headers=auth("analyst_a"))
            self.assertEqual(rows.json()["total"], 0)

    def test_missing_telemetry_blocks_submit_with_data_gap(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            # Rubric present and passing: only the telemetry gate may refuse.
            self.studio.create_rubric("analyst_a", self.a, created["id"],
                                      created["current_revision_id"],
                                      {"specificity": 3, "testability": 3, "falsifiability": 3,
                                       "relevance": 3, "pyramid_level_score": 3,
                                       "explanation": {field: "Synthetic analyst rationale"
                                                       for field in (
                                                           "specificity", "testability",
                                                           "falsifiability", "relevance",
                                                           "pyramid_level_score")}})
            submitted = client.post(self.submit_path(created), headers=auth("analyst_a"),
                                    json=self.transition(created))
            self.assertEqual(submitted.status_code, 409, submitted.text)
            self.assertIn("TELEMETRY_COMPONENT_MISSING", submitted.json()["gate_codes"])
            still = client.get(self.path(created), headers=auth("analyst_a")).json()
            self.assertEqual(still["state"], "DRAFT")
            run = client.get(self.path(created) + "/gates/" + submitted.json()["gate_run_id"],
                             headers=auth("analyst_a")).json()
            verdicts = {r["gate_code"]: (r["verdict"], r["detail_code"])
                        for r in run["results"]}
            self.assertEqual(verdicts["TELEMETRY_MISSING"],
                             ("DATA_GAP", "TELEMETRY_COMPONENT_MISSING"))

    def test_stale_input_is_409(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            self.propositions[self.claim_a]["object_value"] = "T1105"
            refused = client.post(self.submit_path(created), headers=auth("analyst_a"),
                                  json=self.transition(created))
            self.assertEqual(refused.status_code, 409, refused.text)
            codes = refused.json()["gate_codes"]
            self.assertTrue({"DIGEST_CLAIM_MISMATCH", "STALE_BUNDLE"} & set(codes), codes)
            still = client.get(self.path(created), headers=auth("analyst_a")).json()
            self.assertEqual(still["state"], "DRAFT")

    def test_foreign_customer_is_uniform_404_and_writes_nothing(self):
        third = self.registry.create("analyst_a", "Synthetic C", "fixture C")["id"]
        self.registry.set_grant("admin", third, "analyst_a", True)
        self.registry.set_grant("admin", third, "admin2", True)
        self.ensure_environment(third)
        foreign = self.create(actor="analyst_a", customer=third)
        with self.assertRaises(RegistryError) as denied:
            self.studio.get_hypothesis("analyst_b", third, foreign["id"])
        self.assertEqual(denied.exception.status, 404)
        with self.context.connect() as db:
            self.assertEqual(db.execute(
                "SELECT count(*) FROM hypotheses WHERE customer_id=?", (third,)).fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
