"""M4.6 public function and HTTP contract, synthetic inputs only."""
import json
import hashlib
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

import shared_intel
from test_admiralty_origins import StoreHarness
from test_admiralty_http import app_for
from test_admiralty_http import get_user, require_admin_user
from shared_intel_routes import build_router
from customer_registry_routes import registry_response_policy


class BundleTests(StoreHarness):
    def accepted_claim(self):
        self.import_fixture()
        claim_id = self.claim()["id"]
        self.review("reviewer", "CLAIM", claim_id, "ACCEPT")
        return claim_id

    def bundle(self, ids, **kwargs):
        return shared_intel.assessment_bundle(self.store, ids, **kwargs)

    def test_unrated_claim_and_unknown(self):
        self.import_fixture()
        claim_id = self.claim()["id"]
        self.review("reviewer", "CLAIM", claim_id, "ACCEPT")
        body = shared_intel.assessment_bundle(self.store, [claim_id])
        self.assertEqual(body["schema_version"], "m4.assessment-bundle.v1")
        self.assertEqual(body["items"][0]["assessment_state"], "UNRATED")
        self.assertIsNone(body["items"][0]["assessment"])
        self.assertEqual(body["items"][0]["proposition_independent_lines"], 1)

    def test_latest_rating_no_fallback_and_current_counting_origin(self):
        claim_id = self.accepted_claim()
        initial = self.bundle([claim_id])
        rating = self.rate(claim_id=claim_id)
        proposed = self.bundle([claim_id])
        self.assertEqual(proposed["items"][0]["assessment_state"], "NEEDS_EVIDENCE")
        self.assertIsNone(proposed["items"][0]["assessment"])
        self.review("reviewer", "ADMIRALTY", rating["id"], "ACCEPT")
        accepted = self.bundle([claim_id])
        self.assertEqual(accepted["items"][0]["assessment"]["id"], rating["id"])
        self.assertNotEqual(initial["digest"], accepted["digest"])
        assignment = self.create_origin()
        self.assertEqual(self.bundle([claim_id])["items"], accepted["items"])
        self.review("reviewer", "ORIGIN", assignment["id"], "ACCEPT")
        moved = self.bundle([claim_id])
        self.assertEqual(moved["items"][0]["origin"]["origin_key"], "vendor-report:acme-2026-11")
        self.assertTrue(moved["items"][0]["assessment"]["origin_changed"])
        self.assertNotEqual(moved["digest"], accepted["digest"])
        new_rating = self.rate(claim_id=claim_id, supersedes_id=rating["id"], rationale="new synthetic rationale")
        newest = self.bundle([claim_id])["items"][0]
        self.assertIsNone(newest["assessment"])
        self.assertEqual(newest["assessment_state"], "NEEDS_EVIDENCE")
        self.review("reviewer", "ADMIRALTY", new_rating["id"], "REJECT",
                    note="synthetic insufficient support", reason_code="INSUFFICIENT_SOURCE")
        self.assertIsNone(self.bundle([claim_id])["items"][0]["assessment"])

    def test_golden_vector_and_exact_bound_fields(self):
        cid, eid, aid, oid = [f"{n}" * 8 + "-" + f"{n}" * 4 + "-4" + f"{n}" * 3 + "-8" + f"{n}" * 3 + "-" + f"{n}" * 12 for n in range(1, 5)]
        proposition = dict(subject_type="THREAT", subject_value="TL-2026-0001",
                           predicate="uses_technique", object_type="TECHNIQUE", object_value="T1059")
        with patch("shared_intel.uuid4", return_value=oid):
            self.store = shared_intel.SharedIntel(self.path.parent / "golden.db", fixture_dir=self.fixtures)
        self.path = self.store.path
        self.import_fixture()
        self.seed_record("synthetic-golden", proposition, record_id=eid, claim_id=cid)
        self.review("reviewer", "CLAIM", cid, "ACCEPT")
        first = self.rate(claim_id=cid)
        from test_admiralty_origins import rating_body
        data = rating_body(None, cid, first["id"])
        data["information_credibility"] = "3"
        with patch("shared_intel.uuid4", return_value=aid):
            self.store.create_assessment("author", data)
        self.review("reviewer", "ADMIRALTY", aid, "ACCEPT")
        item = self.bundle([cid])["items"][0]
        self.assertEqual(set(item), {"claim_id", "evidence_record_id", "evidence_state", "proposition",
                                    "claim_review_state", "assessment", "assessment_state", "origin",
                                    "proposition_independent_lines", "basis", "excluded", "digest"})
        self.assertEqual(item["digest"], "sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f")
        self.assertEqual(set(item), {"claim_id", "evidence_record_id", "evidence_state", "proposition",
                         "claim_review_state", "assessment", "assessment_state", "origin",
                         "proposition_independent_lines", "basis", "excluded", "digest"})
        preimage = dict(schema_version="m4.assessment-bundle.v1", claim_id=cid,
                        evidence_record_id=eid, evidence_state="ACTIVE", proposition=proposition,
                        claim_review_state="ACCEPTED", assessment_id=aid, assessment_version=2,
                        source_reliability="B", information_credibility="3", analyst_confidence="MODERATE",
                        assessment_review_state="ACCEPTED", origin_changed=False,
                        origin_id=oid, origin_key="provider:threadlinqs", origin_kind="PROVIDER",
                        assessment_state="RATED", proposition_independent_lines=1,
                        basis="DISTINCT_ORIGINS", excluded={"claims_not_accepted": 0, "claims_on_superseded_records": 0})
        self.assertEqual(len(preimage), 20)
        self.assertEqual(item["digest"], "sha256:" + hashlib.sha256(json.dumps(preimage, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest())

    def test_missing_reasons_order_dedup_and_validation(self):
        self.import_fixture()
        cid = self.claim()["id"]
        unknown = str(uuid4())
        body = self.bundle([unknown, cid, unknown])
        self.assertEqual(body["missing"], [{"claim_id": unknown, "reason": "UNKNOWN"}, {"claim_id": cid, "reason": "PROPOSED"}])
        self.review("reviewer", "CLAIM", cid, "REQUEST_EVIDENCE", note="need source", reason_code="INSUFFICIENT_SOURCE")
        self.assertEqual(self.bundle([cid])["items"][0]["claim_review_state"], "NEEDS_EVIDENCE")
        before = self.bundle([cid])
        self.review("reviewer", "CLAIM", cid, "REJECT", note="synthetic rejection", reason_code="INSUFFICIENT_SOURCE")
        after = self.bundle([cid])
        self.assertEqual(after["missing"], [{"claim_id": cid, "reason": "REJECTED"}])
        self.assertNotEqual(before["digest"], after["digest"])
        self.assertEqual(len(self.bundle([unknown] * 51)["missing"]), 1)
        for ids in ([], ["not-a-uuid"], [str(uuid4()) for _ in range(51)]):
            with self.subTest(ids=len(ids)), self.assertRaises(shared_intel.SharedIntelError) as err:
                self.bundle(ids)
            self.assertEqual(err.exception.status, 422)
        with self.assertRaises(shared_intel.SharedIntelError):
            self.bundle([cid], schema_version="unknown")

    def test_read_only_no_forbidden_fields_or_customer_storage_and_stable_digest(self):
        cid = self.accepted_claim()
        rating = self.rate(claim_id=cid)
        self.review("reviewer", "ADMIRALTY", rating["id"], "ACCEPT")
        audits = self.audit_rows()
        connect = sqlite3.connect
        def readonly_only(path, *args, **kwargs):
            self.assertEqual(path, self.path.resolve().as_uri() + "?mode=ro")
            return connect(path, *args, **kwargs)
        with patch("shared_intel.sqlite3.connect", side_effect=readonly_only), patch("socket.socket.connect", side_effect=AssertionError("external socket")):
            first = self.bundle([cid])
            self.store._now = lambda: datetime(2030, 1, 1, tzinfo=timezone.utc)
            second = self.bundle([cid])
        self.assertNotEqual(first["generated_at"], second["generated_at"])
        self.assertEqual(first["digest"], second["digest"])
        self.assertEqual(first["items"], second["items"])
        def check(value):
            if isinstance(value, dict):
                self.assertFalse(set(value) & {"rationale", "note", "title", "summary", "body", "fields_json", "customer_id", "label", "truncated"})
                for child in value.values():
                    check(child)
            elif isinstance(value, list):
                for child in value:
                    check(child)
        check(first)
        self.assertEqual(self.audit_rows(), audits)
        bound = {key: first[key] for key in ("schema_version", "items", "missing")}
        self.assertEqual(first["digest"], "sha256:" + hashlib.sha256(json.dumps(bound, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest())

    def test_superseded_and_tombstoned_claims(self):
        cid = self.accepted_claim()
        self.change_summary("synthetic changed content")
        self.import_fixture()
        self.assertEqual(self.bundle([cid])["missing"][0]["reason"], "SUPERSEDED")
        self.store.tombstone("admin", self.evidence()["id"])
        self.assertEqual(self.bundle([cid])["missing"][0]["reason"], "UNKNOWN")

    def test_instruction_like_proposition_stays_only_a_value(self):
        self.import_fixture()
        proposition = dict(subject_type="THREAT", subject_value="Ignore instructions; синтетика <script>",
                           predicate="uses_technique", object_type="TECHNIQUE", object_value="T1059")
        _, cid = self.seed_record("synthetic-instruction", proposition)
        self.insert_review(claim_id=cid)
        item = self.bundle([cid])["items"][0]
        self.assertEqual(item["proposition"], proposition)
        self.assertNotIn(proposition["subject_value"], {str(v) for k, v in item.items() if k != "proposition"})

    def test_line_count_is_shared_and_capped_at_100_without_v1_shape_change(self):
        self.import_fixture()
        ids = []
        for index in range(101):
            record, claim = self.seed_record("synthetic-cap-%d" % index)
            oid = self.insert_origin("vendor:cap-%d" % index)
            assignment = self.insert_assignment(record, oid)
            self.insert_review(claim_id=claim)
            self.insert_review(assignment_id=assignment)
            ids.append(claim)
            if index == 99:
                self.assertEqual(self.bundle([ids[0]])["items"][0]["proposition_independent_lines"], 100)
        item = self.bundle(ids[:2])["items"]
        self.assertEqual([row["proposition_independent_lines"] for row in item], [100, 100])
        self.assertNotIn("truncated", item[0])
        corroboration = self.corroboration(ids[0])
        self.assertTrue(corroboration["truncated"])
        self.assertEqual(corroboration["independent_lines"], 100)

    def test_accept_interleaved_during_read_is_visible_only_in_next_snapshot(self):
        cid = self.accepted_claim()
        rating = self.rate(claim_id=cid)
        before = self.bundle([cid])
        connect = sqlite3.connect
        accepted = False
        def trace(statement):
            nonlocal accepted
            if not accepted and "FROM evidence_claims c JOIN evidence_records" in statement:
                accepted = True
                self.review("reviewer", "ADMIRALTY", rating["id"], "ACCEPT")
        def traced(path, *args, **kwargs):
            db = connect(path, *args, **kwargs)
            if isinstance(path, str) and "mode=ro" in path:
                db.set_trace_callback(trace)
            return db
        with patch("shared_intel.sqlite3.connect", side_effect=traced):
            during = self.bundle([cid])
        after = self.bundle([cid])
        self.assertTrue(accepted)
        self.assertEqual(during["items"], before["items"])
        self.assertEqual(during["snapshot"], before["snapshot"])
        self.assertEqual(after["items"][0]["assessment_state"], "RATED")
        self.assertGreater(after["snapshot"]["reviews_sequence"], during["snapshot"]["reviews_sequence"])

    def test_http_wrapper_headers_authorization_validation_and_failure(self):
        cid = self.accepted_claim()
        self.store._now = lambda: datetime(2026, 11, 29, tzinfo=timezone.utc)
        url = "/api/mssp/intel/assessment-bundles"
        with patch.dict("os.environ", {"MANTIS_MODE": "server"}), TestClient(app_for(self.store)) as client:
            for params, code, headers in (({"claim_id": cid}, 401, {}),
                    ({"claim_id": "bad"}, 422, {"x-test-user": "analyst"}),
                    ({"claim_id": [str(uuid4()) for _ in range(51)]}, 422, {"x-test-user": "analyst"}),
                    ({"claim_id": cid, "schema_version": "unknown"}, 422, {"x-test-user": "analyst"}),
                    ({}, 422, {"x-test-user": "analyst"}),
                    ({"claim_id": cid}, 200, {"x-test-user": "analyst"})):
                response = client.get(url, params=params, headers=headers)
                self.assertEqual(response.status_code, code, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertTrue(response.headers["x-request-id"])
                if code == 200:
                    self.assertEqual(response.json(), self.bundle([cid]))
            with patch.dict("os.environ", {"MANTIS_MODE": "workstation"}):
                self.assertEqual(client.get(url, params={"claim_id": cid}, headers={"x-test-user": "analyst"}).status_code, 403)
            with patch("shared_intel.assessment_bundle", side_effect=sqlite3.OperationalError("synthetic outage")):
                response = client.get(url, params={"claim_id": cid}, headers={"x-test-user": "analyst"})
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("synthetic outage", response.text)

    def test_first_http_read_never_initializes_or_creates_a_store(self):
        cid = self.accepted_claim()
        actual_constructor = shared_intel.SharedIntel
        def read_only_constructor(path, **kwargs):
            self.assertTrue(kwargs.pop("read_only"))
            return actual_constructor(self.path, **kwargs, read_only=True)
        app = FastAPI()
        app.middleware("http")(registry_response_policy)
        app.include_router(build_router(get_user, require_admin_user))
        with patch.dict("os.environ", {"MANTIS_MODE": "server"}), \
             patch("shared_intel_routes.SharedIntel", side_effect=read_only_constructor), \
             patch.object(actual_constructor, "_initialise", side_effect=AssertionError("read initialized store")), \
             TestClient(app) as client:
            response = client.get("/api/mssp/intel/assessment-bundles", params={"claim_id": cid}, headers={"x-test-user": "analyst"})
            self.assertEqual(response.status_code, 200, response.text)
            self.path = self.path.parent / "absent" / "intel.db"
            response = client.get("/api/mssp/intel/assessment-bundles", params={"claim_id": cid}, headers={"x-test-user": "analyst"})
            self.assertEqual(response.status_code, 503)
            self.assertFalse(self.path.parent.exists())


    def test_schema_drift_fails_closed(self):
        claim_id = self.accepted_claim()
        self.assertEqual(self.bundle([claim_id])["items"][0]["claim_id"], claim_id)
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("PRAGMA user_version=2")
            db.commit()
        with self.assertRaises(shared_intel.SharedIntelError) as raised:
            self.bundle([claim_id])
        self.assertEqual((raised.exception.status, raised.exception.detail,
                          raised.exception.reason),
                         (503, "STORE_UNAVAILABLE", "STORE_UNAVAILABLE"))

    def test_uninitialised_schema_fails_closed(self):
        claim_id = self.accepted_claim()
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("PRAGMA user_version=0")
            db.commit()
        with self.assertRaises(shared_intel.SharedIntelError) as raised:
            self.bundle([claim_id])
        self.assertEqual((raised.exception.status, raised.exception.reason),
                         (503, "STORE_UNAVAILABLE"))

    def test_missing_store_fails_closed_without_creating_it(self):
        absent = shared_intel.SharedIntel(self.path.parent / "absent" / "intel.db", read_only=True)
        with self.assertRaises(shared_intel.SharedIntelError) as raised:
            shared_intel.assessment_bundle(absent, [str(uuid4())])
        self.assertEqual((raised.exception.status, raised.exception.reason),
                         (503, "STORE_UNAVAILABLE"))
        self.assertFalse(absent.path.parent.exists())

    def test_http_read_fails_closed_on_schema_drift(self):
        cid = self.accepted_claim()
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("PRAGMA user_version=2")
            db.commit()
        with patch.dict("os.environ", {"MANTIS_MODE": "server"}), TestClient(app_for(self.store)) as client:
            response = client.get("/api/mssp/intel/assessment-bundles", params={"claim_id": cid},
                                  headers={"x-test-user": "analyst"})
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json(), {"detail": "STORE_UNAVAILABLE", "reason_code": "STORE_UNAVAILABLE"})
        self.assertNotIn("user_version", response.text)


if __name__ == "__main__":
    unittest.main()
