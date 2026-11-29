"""CTI-56 M4.1 HTTP boundary tests: auth, status matrix, queue and concurrency.

Scenarios 15-21, 23, 36 and the response half of 37 from
docs/cyberjab/spec-m4-assessment.md. The concurrency test runs a real uvicorn
server, not only the in-process TestClient.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
import httpx
import uvicorn

from customer_registry_routes import registry_response_policy
from shared_intel import SharedIntel
from shared_intel_routes import build_router

FIXTURES = Path(__file__).resolve().parent / "test_data" / "threadlinqs"


def get_user(request: Request):
    name = request.headers.get("x-test-user")
    if not name:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"id": name, "username": name,
            "role": "admin" if name == "admin" else "analyst", "mode": "server"}


def require_admin_user(user=Depends(get_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator role required.")
    return user


def app_for(store):
    app = FastAPI()
    app.middleware("http")(registry_response_policy)
    app.include_router(build_router(get_user, require_admin_user, store=store))
    return app


def rating_body(evidence_id=None, claim_id=None, reliability="B", credibility="2",
                confidence="MODERATE", rationale="vendor report repeated", **extra):
    body = {"source_reliability": reliability, "information_credibility": credibility,
            "analyst_confidence": confidence, "rationale": rationale}
    if evidence_id is not None:
        body["evidence_record_id"] = evidence_id
    if claim_id is not None:
        body["claim_id"] = claim_id
    body.update(extra)
    return body


class AdmiraltyHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "intel.db"
        self.fixtures = Path(self.temp.name) / "fixtures"
        shutil.copytree(FIXTURES, self.fixtures)
        self.store = SharedIntel(self.path, fixture_dir=self.fixtures)
        self.env = patch.dict(os.environ, {"MANTIS_MODE": "server"}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = TestClient(app_for(self.store))
        self.author = {"x-test-user": "author"}
        self.reviewer = {"x-test-user": "reviewer"}
        self.other = {"x-test-user": "other"}

    def import_fixture(self, name="threat-minimal"):
        self.store.import_run("admin", "FIXTURE", {"fixture": name})

    def evidence_id(self):
        return self.store.list_evidence("analyst")["items"][0]["id"]

    def claim_id(self):
        evidence = self.store.get_evidence("analyst", self.evidence_id())
        return evidence["claims"][0]["id"]

    def post_rating(self, headers=None, **kwargs):
        return self.client.post("/api/mssp/intel/assessments", headers=headers or self.author,
                                json=rating_body(self.evidence_id(), **kwargs))

    def post_review(self, subject_type, subject_id, decision, headers=None, **kwargs):
        body = {"subject_type": subject_type, "subject_id": subject_id, "decision": decision}
        body.update(kwargs)
        return self.client.post("/api/mssp/intel/reviews", headers=headers or self.reviewer,
                                json=body)

    def audit_count(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT COUNT(*) FROM shared_audit").fetchone()[0]

    def review_count(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]

    def assessment_count(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT COUNT(*) FROM admiralty_assessments").fetchone()[0]

    # -- scenario 36 -------------------------------------------------------

    def test_every_new_route_requires_a_session_and_writes_nothing(self):
        self.import_fixture()
        evidence_id = self.evidence_id()
        requests = [
            ("post", "/api/mssp/intel/assessments", rating_body(evidence_id)),
            ("get", "/api/mssp/intel/assessments?evidence_id=" + evidence_id, None),
            ("get", "/api/mssp/intel/assessments/" + str(uuid4()), None),
            ("get", "/api/mssp/intel/reviews", None),
            ("post", "/api/mssp/intel/reviews",
             {"subject_type": "ADMIRALTY", "subject_id": str(uuid4()), "decision": "ACCEPT"}),
        ]
        before = self.audit_count()
        for method, path, body in requests:
            response = (self.client.get(path) if method == "get"
                        else self.client.post(path, json=body))
            self.assertEqual(response.status_code, 401, path)
        self.assertEqual(self.audit_count(), before)
        self.assertEqual(self.assessment_count(), 0)
        self.assertEqual(self.review_count(), 0)

    def test_every_new_route_is_blocked_in_workstation_mode(self):
        self.import_fixture()
        evidence_id = self.evidence_id()
        requests = [
            ("post", "/api/mssp/intel/assessments", rating_body(evidence_id)),
            ("get", "/api/mssp/intel/assessments?evidence_id=" + evidence_id, None),
            ("get", "/api/mssp/intel/assessments/" + str(uuid4()), None),
            ("get", "/api/mssp/intel/reviews", None),
            ("post", "/api/mssp/intel/reviews",
             {"subject_type": "ADMIRALTY", "subject_id": str(uuid4()), "decision": "ACCEPT"}),
        ]
        before = self.audit_count()
        with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
            for method, path, body in requests:
                response = (self.client.get(path, headers=self.author) if method == "get"
                            else self.client.post(path, headers=self.author, json=body))
                self.assertEqual(response.status_code, 403, path)
                self.assertEqual(response.json()["reason_code"], "DEPLOYMENT_MODE")
        self.assertEqual(self.audit_count(), before)
        self.assertEqual(self.assessment_count(), 0)
        self.assertEqual(self.review_count(), 0)

    # -- scenario 15 -------------------------------------------------------

    def test_invalid_body_values_return_the_closed_refusal_shape(self):
        self.import_fixture()
        evidence_id = self.evidence_id()
        bodies = [
            rating_body(evidence_id, reliability="G"),
            rating_body(evidence_id, credibility="0"),
            rating_body(evidence_id, credibility="7"),
            rating_body(evidence_id, credibility=1),
            rating_body(evidence_id, rationale=""),
            {**rating_body(evidence_id), "unknown_key": "x"},
            {**rating_body(evidence_id), "author_kind": "AUTOMATION"},
            {**rating_body(evidence_id), "claim_id": str(uuid4())},
            rating_body(evidence_id, supersedes_id="not-a-uuid"),
        ]
        for body in bodies:
            response = self.client.post("/api/mssp/intel/assessments", headers=self.author,
                                        json=body)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["reason_code"], "VALIDATION")
            self.assertIsInstance(response.json()["detail"], str)
        self.assertEqual(self.assessment_count(), 0)

    def test_review_note_and_decision_validation(self):
        self.import_fixture()
        rating = self.post_rating().json()
        without_note = self.client.post(
            "/api/mssp/intel/reviews", headers=self.reviewer,
            json={"subject_type": "ADMIRALTY", "subject_id": rating["id"],
                  "decision": "REJECT"})
        self.assertEqual(without_note.status_code, 422)
        self.assertEqual(without_note.json()["reason_code"], "VALIDATION")
        bad_decision = self.post_review("ADMIRALTY", rating["id"], "MAYBE")
        self.assertEqual(bad_decision.status_code, 422)
        bad_reason = self.post_review("ADMIRALTY", rating["id"], "REJECT",
                                      note="note", reason_code="FREE_TEXT")
        self.assertEqual(bad_reason.status_code, 422)

    # -- limits and target filters ----------------------------------------

    def test_query_limits_and_target_filters(self):
        self.import_fixture()
        evidence_id = self.evidence_id()
        claim_id = self.claim_id()
        base = "/api/mssp/intel/assessments"
        both = self.client.get(base + "?evidence_id=" + evidence_id + "&claim_id=" + claim_id,
                               headers=self.author)
        self.assertEqual(both.status_code, 422)
        self.assertEqual(both.json()["reason_code"], "VALIDATION")
        neither = self.client.get(base, headers=self.author)
        self.assertEqual(neither.status_code, 422)
        for query in ("?evidence_id=%s&offset=5001" % evidence_id,
                      "?evidence_id=%s&limit=101" % evidence_id,
                      "?evidence_id=%s&limit=0" % evidence_id,
                      "?evidence_id=%s&offset=-1" % evidence_id):
            response = self.client.get(base + query, headers=self.author)
            self.assertEqual(response.status_code, 422, query)
            self.assertEqual(response.json()["reason_code"], "VALIDATION")
        range_ = self.client.get(
            "/api/mssp/intel/reviews?since=2025-01-01&until=2026-01-03", headers=self.author)
        self.assertEqual(range_.status_code, 422)
        long_claim = self.client.get(base + "?claim_id=" + "a" * 37, headers=self.author)
        self.assertEqual(long_claim.status_code, 422)
        malformed_claim = self.client.get(base + "?claim_id=not-a-uuid", headers=self.author)
        self.assertEqual(malformed_claim.status_code, 404)

    # -- create, version and detail ---------------------------------------

    def test_create_is_201_then_idempotent_200_then_409(self):
        self.import_fixture()
        first = self.post_rating()
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.headers["Cache-Control"], "no-store")
        self.assertTrue(first.headers["X-Request-ID"])
        payload = first.json()
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["review_state"], "PROPOSED")

        repeat = self.post_rating()
        self.assertEqual(repeat.status_code, 200, repeat.text)
        self.assertEqual(repeat.json()["id"], payload["id"])
        self.assertEqual(self.assessment_count(), 1)

        conflict = self.post_rating(rationale="different judgment")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["reason_code"], "NOT_LATEST_VERSION")

        second = self.post_rating(rationale="corrected judgment",
                                  supersedes_id=payload["id"])
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(second.json()["version"], 2)

        detail = self.client.get("/api/mssp/intel/assessments/" + payload["id"],
                                 headers=self.author)
        self.assertEqual(detail.status_code, 200)
        self.assertFalse(detail.json()["latest_version"])
        history = self.client.get(
            "/api/mssp/intel/assessments?evidence_id=" + self.evidence_id(), headers=self.author)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual([item["version"] for item in history.json()["items"]], [2, 1])
        self.assertEqual(history.json()["total"], 2)

        stale = self.post_review("ADMIRALTY", payload["id"], "ACCEPT")
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["reason_code"], "NOT_LATEST_VERSION")

    # -- review lifecycle and queue ---------------------------------------

    def test_review_self_ban_queue_and_filters(self):
        self.import_fixture()
        rating = self.post_rating().json()
        denied = self.post_review("ADMIRALTY", rating["id"], "ACCEPT", headers=self.author)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json(), {"detail": "Authors cannot review their own proposal",
                                         "reason_code": "SEPARATION_OF_DUTIES"})

        queue = self.client.get("/api/mssp/intel/reviews?subject_type=ADMIRALTY",
                                headers=self.author)
        self.assertEqual(queue.status_code, 200, queue.text)
        self.assertEqual(queue.json()["total"], 1)
        item = queue.json()["items"][0]
        self.assertEqual(item["subject_id"], rating["id"])
        self.assertEqual(item["state"], "PROPOSED")
        self.assertEqual(item["origin_key"], "provider:threadlinqs")
        self.assertEqual(item["author_id"], "author")

        accepted = self.post_review("ADMIRALTY", rating["id"], "ACCEPT")
        self.assertEqual(accepted.status_code, 201, accepted.text)
        self.assertEqual(accepted.json()["review_state"], "ACCEPTED")
        self.assertEqual(self.client.get(
            "/api/mssp/intel/reviews?subject_type=ADMIRALTY", headers=self.author
        ).json()["total"], 0)
        accepted_queue = self.client.get(
            "/api/mssp/intel/reviews?subject_type=ADMIRALTY&state=ACCEPTED",
            headers=self.author)
        self.assertEqual(accepted_queue.json()["total"], 1)
        by_evidence = self.client.get(
            "/api/mssp/intel/reviews?subject_type=ADMIRALTY&state=ACCEPTED&evidence_id="
            + self.evidence_id(), headers=self.author)
        self.assertEqual(by_evidence.json()["total"], 1)
        by_origin = self.client.get(
            "/api/mssp/intel/reviews?subject_type=ADMIRALTY&state=ACCEPTED"
            "&origin=provider:threadlinqs", headers=self.author)
        self.assertEqual(by_origin.json()["total"], 1)
        no_origin = self.client.get(
            "/api/mssp/intel/reviews?subject_type=ADMIRALTY&origin=vendor-report:acme",
            headers=self.author)
        self.assertEqual(no_origin.json()["total"], 0)

    def test_claim_review_returns_recorded_and_effective_state(self):
        self.import_fixture()
        claim_id = self.claim_id()
        response = self.post_review("CLAIM", claim_id, "ACCEPT", headers=self.author)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["review_state"], "ACCEPTED")
        self.assertEqual(response.json()["recorded_review_state"], "PROPOSED")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT review_state FROM evidence_claims WHERE id=?",
                (claim_id,)).fetchone()[0], "PROPOSED")
        queue = self.client.get(
            "/api/mssp/intel/reviews?subject_type=CLAIM&state=ACCEPTED", headers=self.author)
        self.assertEqual(queue.json()["total"], 1)
        item = queue.json()["items"][0]
        self.assertIsNone(item["author_id"])
        self.assertEqual(item["claim_id"], claim_id)

    # -- scenario 37: response keys and provider text ---------------------

    def test_responses_carry_no_score_keys_and_no_provider_text(self):
        self.import_fixture()
        rating = self.post_rating().json()
        title = "Synthetic ransomware intrusion"
        summary = "Synthetic summary used to verify bounded ingestion and provenance."
        bodies = [rating,
                  self.client.get("/api/mssp/intel/assessments/" + rating["id"],
                                  headers=self.author).json(),
                  self.client.get("/api/mssp/intel/assessments?evidence_id=" +
                                  self.evidence_id(), headers=self.author).json(),
                  self.client.get("/api/mssp/intel/reviews", headers=self.author).json()]
        rendered = json.dumps(bodies)
        for forbidden in ("score", "average", "percent", "probability", "combined",
                          "rating_value", "title", "summary", "body"):
            self.assertNotIn('"' + forbidden + '"', rendered)
        self.assertNotIn(title, rendered)
        self.assertNotIn(summary, rendered)
        self.assertNotIn("customer", rendered.lower())

    # -- 404 and tombstone -------------------------------------------------

    def test_unknown_and_tombstoned_targets_are_uniform_404(self):
        self.import_fixture()
        evidence_id = self.evidence_id()
        rating = self.post_rating().json()
        unknown = self.client.get("/api/mssp/intel/assessments/" + str(uuid4()),
                                  headers=self.author)
        malformed = self.client.get("/api/mssp/intel/assessments/not-a-uuid",
                                    headers=self.author)
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(malformed.status_code, 404)
        self.assertEqual(unknown.json(), malformed.json())
        self.store.tombstone("admin", evidence_id)
        after_delete = self.client.get("/api/mssp/intel/assessments/" + rating["id"],
                                       headers=self.author)
        listing = self.client.get(
            "/api/mssp/intel/assessments?evidence_id=" + evidence_id, headers=self.author)
        self.assertEqual(after_delete.status_code, 404)
        self.assertEqual(listing.status_code, 404)
        self.assertEqual(after_delete.json(), listing.json())

    # -- scenario 21: real server concurrency -----------------------------

    def test_two_concurrent_reviews_on_a_live_server(self):
        self.import_fixture()
        rating = self.post_rating().json()
        app = app_for(self.store)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.close()
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                               log_level="error"))
        server_thread = threading.Thread(target=server.run, daemon=True)
        server_thread.start()
        self.addCleanup(self._stop_server, server, server_thread)
        deadline = time.time() + 15
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(server.started, "uvicorn did not start")

        barrier = threading.Barrier(2)
        original = SharedIntel._review_snapshot

        def synchronized(snapshot_self, db, subject_type, subject_id):
            result = original(snapshot_self, db, subject_type, subject_id)
            if not getattr(threading.current_thread(), "cti56_waited", False):
                threading.current_thread().cti56_waited = True
                barrier.wait(timeout=10)
            return result

        url = "http://127.0.0.1:%d/api/mssp/intel/reviews" % port
        body = {"subject_type": "ADMIRALTY", "subject_id": rating["id"],
                "decision": "ACCEPT"}
        results = []

        def decide(actor):
            with httpx.Client(timeout=20) as client:
                response = client.post(url, headers={"x-test-user": actor}, json=body)
                results.append((response.status_code, response.json()))

        with patch.object(SharedIntel, "_review_snapshot", synchronized):
            threads = [threading.Thread(target=decide, args=(actor,))
                       for actor in ("reviewer-a", "reviewer-b")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(20)
        self.assertEqual(len(results), 2)
        statuses = sorted(status for status, _ in results)
        self.assertEqual(statuses, [201, 409])
        conflict = [payload for status, payload in results if status == 409][0]
        self.assertEqual(conflict["reason_code"], "CONFLICT")
        self.assertEqual(self.review_count(), 1)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM shared_audit WHERE action='admiralty.review' "
                "AND decision='allow'").fetchone()[0], 1)

    @staticmethod
    def _stop_server(server, thread):
        server.should_exit = True
        thread.join(10)


if __name__ == "__main__":
    unittest.main()
