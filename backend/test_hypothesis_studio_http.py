"""Synthetic M5.1 HTTP boundary contracts over the real M2 router stack.

No provider, socket, QRadar or AI call is attempted: the workforce dependency is
deterministic and the evidence bundle is a local fixture.
"""
from contextlib import contextmanager
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from customer_context_routes import build_router as build_context_router
from customer_registry_routes import build_router as build_registry_router, registry_response_policy
import hypothesis_studio_routes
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


class HypothesisHTTPTests(StudioFixture):
    def setUp(self):
        super().setUp()
        self.app = FastAPI()
        self.app.middleware("http")(registry_response_policy)
        self.app.include_router(build_registry_router(current_user, self.registry))
        self.app.include_router(build_context_router(current_user, self.context))
        self.app.include_router(build_hypothesis_router(current_user, self.context,
                                                       bundle_lookup=self.bundle))

    @contextmanager
    def client(self, mode="server"):
        with patch.dict(os.environ, {"MANTIS_MODE": mode}):
            with TestClient(self.app) as client:
                yield client

    def payload(self, **changes):
        return {"origin_kind": "TTP_DRIVEN", "trigger_type": "CTI",
                "trigger_ref": "TL-2026-0001", "campaign_label": "oauth-abuse",
                "revision": self.revision(**changes)}

    def test_session_mode_and_customer_grant(self):
        with self.client() as client:
            self.assertEqual(client.get("/api/mssp/customers/%s/hypotheses" % self.a
                                        ).status_code, 401)
            foreign = client.get("/api/mssp/customers/%s/hypotheses" % self.a,
                                 headers=auth("admin"))
            self.assertEqual(foreign.status_code, 404)
            self.assertEqual(foreign.json(), {"detail": "Customer not found"})
            allowed = client.get("/api/mssp/customers/%s/hypotheses" % self.a,
                                 headers=auth("analyst_a"))
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(allowed.headers["Cache-Control"], "no-store")
            self.assertTrue(allowed.headers["X-Request-ID"])
        with self.client(mode="workstation") as client:
            self.assertEqual(client.get("/api/mssp/customers/%s/hypotheses" % self.a,
                                        headers=auth("analyst_a")).status_code, 403)

    def test_create_read_list_and_validation(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload())
            self.assertEqual(created.status_code, 201, created.text)
            body = created.json()
            self.assertEqual(body["state"], "DRAFT")
            self.assertEqual(body["revision"]["claim_ids"], [self.claim_a])
            detail = client.get("/api/mssp/customers/%s/hypotheses/%s"
                                % (self.a, body["id"]), headers=auth("analyst_a"))
            self.assertEqual(detail.status_code, 200)
            listed = client.get("/api/mssp/customers/%s/hypotheses" % self.a,
                                headers=auth("analyst_a"), params={"state": "DRAFT"})
            self.assertEqual(listed.json()["total"], 1)
            missing = client.get("/api/mssp/customers/%s/hypotheses/%s"
                                 % (self.a, "not-a-uuid"), headers=auth("analyst_a"))
            self.assertEqual(missing.status_code, 404)
            invalid = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"),
                                  json=dict(self.payload(), unexpected=True))
            self.assertEqual(invalid.status_code, 422)

    def test_submit_review_and_refusal_codes(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            transition = {"expected_state_version": 1,
                          "expected_revision_digest": created["revision"]["revision_digest"]}
            path = "/api/mssp/customers/%s/hypotheses/%s/revisions/%s" % (
                self.a, created["id"], created["current_revision_id"])
            self.qualify(created)
            submitted = client.post(path + "/submit", headers=auth("analyst_a"), json=transition)
            self.assertEqual(submitted.status_code, 200, submitted.text)
            current = submitted.json()
            review = {"decision": "APPROVE",
                      "expected_state_version": current["state_version"],
                      "expected_revision_digest": current["revision"]["revision_digest"],
                      "caveat_acknowledgements": ["RELEVANCE_UNKNOWN",
                                                  "PIR_INACTIVE_RISK_BASIS"]}
            denied = client.post(path + "/review", headers=auth("analyst_a"), json=review)
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(denied.json()["reason_code"], "SEPARATION_OF_DUTIES")
            approved = client.post(path + "/review", headers=auth("analyst_b"), json=review)
            self.assertEqual(approved.status_code, 200, approved.text)
            self.assertEqual(approved.json()["state"], "APPROVED")
            repeated = client.post(path + "/submit", headers=auth("analyst_a"),
                                   json={"expected_state_version":
                                             approved.json()["state_version"],
                                         "expected_revision_digest":
                                             approved.json()["revision"]["revision_digest"]})
            self.assertEqual(repeated.status_code, 409)
            self.assertEqual(repeated.json()["reason_code"], "ILLEGAL_TRANSITION")

    def test_stale_state_is_409_without_a_review_row(self):
        self.ensure_environment(self.a)
        with self.client() as client:
            created = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                  headers=auth("analyst_a"), json=self.payload()).json()
            path = "/api/mssp/customers/%s/hypotheses/%s/revisions/%s/submit" % (
                self.a, created["id"], created["current_revision_id"])
            stale = client.post(path, headers=auth("analyst_a"),
                                json={"expected_state_version": 9,
                                      "expected_revision_digest":
                                          created["revision"]["revision_digest"]})
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(stale.json()["reason_code"], "STALE_STATE")
            self.assertEqual(len(self.reviews(created["id"])), 1)

    def test_environment_and_authorization_routes(self):
        environment = {"environment_type": "HYBRID", "roe_reference": "ROE-2026-01",
                       "data_handling": {"egress_allowed": False, "allowed_fields": [],
                                         "residency": "KZ"},
                       "escalation_owner": "soc-lead", "data_class": "SYNTHETIC"}
        with self.client() as client:
            denied = client.post("/api/mssp/customers/%s/environment-records" % self.a,
                                 headers=auth("analyst_a"), json=environment)
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(denied.json()["reason_code"], "FORBIDDEN_ROLE")
            created = client.post("/api/mssp/customers/%s/environment-records" % self.a,
                                  headers=auth("admin2"), json=environment)
            self.assertEqual(created.status_code, 201, created.text)
            record = {"status": "AUTHORIZED", "allowed_actions": ["query"],
                      "valid_from": "2026-11-01", "valid_until": "2027-11-01",
                      "environment_revision_id": created.json()["id"]}
            authorization = client.post("/api/mssp/customers/%s/authorization-records" % self.a,
                                        headers=auth("admin2"), json=record)
            self.assertEqual(authorization.status_code, 201, authorization.text)
            listed = client.get("/api/mssp/customers/%s/authorization-records" % self.a,
                                headers=auth("analyst_a"))
            self.assertEqual(listed.json()["total"], 1)
            history = client.get("/api/mssp/customers/%s/hypothesis-audit" % self.a,
                                 headers=auth("analyst_a"))
            self.assertEqual(history.status_code, 200)
            self.assertGreaterEqual(history.json()["total"], 2)

    def test_p2_2_foreign_pir_is_422_with_the_field_pointer(self):
        self.grant_pir_manage()
        foreign = self.pir(self.b, "analyst_b")
        with self.client() as client:
            denied = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                 headers=auth("analyst_a"),
                                 json=self.payload(pir_revision_id=foreign))
            self.assertEqual(denied.status_code, 422, denied.text)
            body = denied.json()
            self.assertEqual(body["reason_code"], "VALIDATION")
            self.assertEqual(body["detail"], "Unknown PIR revision for this customer")
            self.assertEqual(body["field"], "/revision/pir_revision_id")

    def test_p3_3_m5_reads_shared_intel_read_only_and_never_creates_it(self):
        calls = []
        real = hypothesis_studio_routes.SharedIntel

        def factory(*args, **kwargs):
            calls.append(kwargs)
            return real(*args, **kwargs)

        missing = self.root / "intel" / "intel.db"
        with patch.object(hypothesis_studio_routes, "INTEL_DB_PATH", missing), \
                patch.object(hypothesis_studio_routes, "SharedIntel", factory):
            app = FastAPI()
            app.include_router(build_hypothesis_router(current_user, self.context))
            with patch.dict(os.environ, {"MANTIS_MODE": "server"}):
                with TestClient(app) as client:
                    listed = client.get("/api/mssp/customers/%s/hypotheses" % self.a,
                                        headers=auth("analyst_a"))
                    self.assertEqual(listed.status_code, 200, listed.text)
                    self.assertTrue(calls)
                    self.assertIs(calls[0]["read_only"], True)
                    refused = client.post("/api/mssp/customers/%s/hypotheses" % self.a,
                                          headers=auth("analyst_a"), json=self.payload())
                    self.assertEqual(refused.status_code, 503, refused.text)
                    self.assertEqual(refused.json()["reason_code"], "STORE_UNAVAILABLE")
        self.assertFalse(missing.exists())
        self.assertFalse(missing.parent.exists())
