"""CTI-28 HTTP boundary tests: auth, headers, validation and persistence.

The app is composed with the real router and response middleware; auth is a
tiny deterministic double so the suite needs no workforce database. All
external sockets and DNS are refused.
"""
import os
from pathlib import Path
import json
import shutil
import socket
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from customer_registry_routes import registry_response_policy
from shared_intel import SharedIntel
from shared_intel_routes import build_router

FIXTURES = Path(__file__).resolve().parent / "test_data" / "threadlinqs"
KEY = "tl_synthetic_http_5e4d3c2b1a"


def get_user(request: Request):
    name = request.headers.get("x-test-user")
    if not name:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {
        "id": name,
        "username": name,
        "role": "admin" if name == "admin" else "analyst",
        "mode": "server",
    }


def require_admin_user(user=Depends(get_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator role required.")
    return user


def app_for(store):
    app = FastAPI()
    app.middleware("http")(registry_response_policy)
    app.include_router(build_router(get_user, require_admin_user, store=store))
    return app


class HttpTests(unittest.TestCase):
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
        os.environ.pop("THREADLINQS_API_KEY", None)
        self.connect = socket.socket.connect
        self.getaddrinfo = socket.getaddrinfo

        def loopback_only(sock, address):
            if isinstance(address, tuple) and str(address[0]).startswith("127."):
                return self.connect(sock, address)
            raise AssertionError("External sockets forbidden")

        socket.socket.connect = loopback_only
        socket.getaddrinfo = lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("External DNS forbidden"))
        self.addCleanup(self._restore_sockets)
        self.client = TestClient(app_for(self.store))
        self.admin = {"x-test-user": "admin"}
        self.analyst = {"x-test-user": "analyst"}

    def _restore_sockets(self):
        socket.socket.connect = self.connect
        socket.getaddrinfo = self.getaddrinfo

    def import_fixture(self, name="threat-minimal", headers=None):
        return self.client.post("/api/mssp/intel/imports", headers=headers or self.admin,
                                json={"mode": "FIXTURE", "selection": {"fixture": name},
                                      "max_calls": 20, "max_records": 200})

    def evidence_ids(self):
        return [item["id"] for item in self.client.get(
            "/api/mssp/intel/evidence", headers=self.analyst).json()["items"]]

    def change_summary(self, summary):
        path = self.fixtures / "threat-minimal.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["responses"]["get_threat"][0]["structuredContent"]["threats"][0]["summary"] = summary
        path.write_text(json.dumps(data), encoding="utf-8")

    def seed_foreign_record(self):
        now = datetime.now(timezone.utc).isoformat()
        record_id = str(uuid4())
        run_id = str(uuid4())
        with sqlite3.connect(self.path) as db:
            db.execute(
                "INSERT INTO providers(id,name,endpoint,contract_version,protocol_version,"
                "live_enabled,updated_at) VALUES(?,?,?,?,?,?,?)",
                ("other-provider", "Other Provider", "https://other.example/mcp",
                 "1.0.0", "2025-11-25", 0, now))
            db.execute(
                "INSERT INTO import_runs(id,provider_id,mode,requested_by,requested_at,started_at,"
                "status,selection_json,max_calls,max_records,request_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, "other-provider", "FIXTURE", "admin", now, now, "SUCCEEDED",
                 "{}", 20, 200, "req-foreign"))
            db.execute(
                "INSERT INTO evidence_records(id,provider_id,tool_name,object_type,external_id,"
                "version,is_current,content_hash,title,summary,body,fields_json,source_url,"
                "attribution,published_at,provider_updated_at,retrieved_at,as_of,freshness_json,"
                "license_class,retention_until,truncated,trust_level,state,import_run_id,"
                "supersedes_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (record_id, "other-provider", "get_threat", "THREAT", "TL-2026-0001", 1, 1,
                 "0" * 64, "Synthetic foreign title", "Synthetic foreign summary", None, "{}",
                 None, "Other Provider; foreign", None, None, now, now, "{}",
                 "QUOTE_CITE_ATTRIBUTION", None, 0, "UNTRUSTED_EXTERNAL", "ACTIVE", run_id,
                 None, now))
            db.execute(
                "INSERT INTO evidence_claims(id,evidence_id,subject_type,subject_value,predicate,"
                "object_type,object_value,provider_basis,extraction_method,review_state,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), record_id, "THREAT", "TL-2026-0001", "uses_technique",
                 "TECHNIQUE", "T1486", None, "ADAPTER_DIRECT", "PROPOSED", now))
        return record_id

    def test_foreign_provider_record_is_invisible_over_http(self):
        self.import_fixture()
        own_id = self.evidence_ids()[0]
        foreign_id = self.seed_foreign_record()
        listing = self.client.get("/api/mssp/intel/evidence", headers=self.analyst)
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["total"], 1)
        self.assertEqual([item["id"] for item in listing.json()["items"]], [own_id])
        detail = self.client.get("/api/mssp/intel/evidence/" + foreign_id, headers=self.analyst)
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(detail.json(), {"detail": "NOT_FOUND"})
        versions = self.client.get("/api/mssp/intel/evidence/" + foreign_id + "/versions",
                                   headers=self.analyst)
        self.assertEqual(versions.status_code, 404)
        self.assertEqual(versions.json(), detail.json())
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_records WHERE is_current=1").fetchone()[0], 2)

    def test_tombstone_is_provider_scoped(self):
        self.import_fixture()
        own_id = self.evidence_ids()[0]
        foreign_id = self.seed_foreign_record()
        denied = self.client.delete("/api/mssp/intel/evidence/" + foreign_id, headers=self.admin)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(denied.json(), {"detail": "NOT_FOUND"})
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT state,title,summary FROM evidence_records WHERE id=?",
                             (foreign_id,)).fetchone()
            claims = db.execute("SELECT COUNT(*) FROM evidence_claims WHERE evidence_id=?",
                                (foreign_id,)).fetchone()[0]
        self.assertEqual(row[0], "ACTIVE")
        self.assertEqual(row[1], "Synthetic foreign title")
        self.assertTrue(row[2])
        self.assertEqual(claims, 1)
        own = self.client.delete("/api/mssp/intel/evidence/" + own_id, headers=self.admin)
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()["state"], "TOMBSTONED")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence_claims WHERE evidence_id=?",
                                        (own_id,)).fetchone()[0], 0)

    def test_versions_endpoint_returns_metadata_only_newest_first(self):
        self.import_fixture()
        old_id = self.evidence_ids()[0]
        self.change_summary("Changed synthetic summary.")
        self.import_fixture()
        new_id = self.evidence_ids()[0]
        self.assertNotEqual(old_id, new_id)
        response = self.client.get("/api/mssp/intel/evidence/" + old_id + "/versions",
                                   headers=self.analyst)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertTrue(response.headers["X-Request-ID"])
        payload = response.json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual([item["version"] for item in payload["items"]], [2, 1])
        self.assertEqual([item["id"] for item in payload["items"]], [new_id, old_id])
        self.assertEqual([item["is_current"] for item in payload["items"]], [True, False])
        allowed = {"id", "version", "is_current", "state", "content_hash", "retrieved_at",
                   "as_of", "truncated", "supersedes_id", "import_run_id", "created_at"}
        for item in payload["items"]:
            self.assertEqual(set(item), allowed)
        for field in ("title", "summary", "body", "claims", "fields"):
            self.assertNotIn('"' + field + '"', response.text)
        by_current = self.client.get("/api/mssp/intel/evidence/" + new_id + "/versions",
                                     headers=self.analyst)
        self.assertEqual(by_current.json(), payload)
        missing = self.client.get("/api/mssp/intel/evidence/not-a-uuid/versions",
                                  headers=self.analyst)
        unknown = self.client.get(
            "/api/mssp/intel/evidence/00000000-0000-0000-0000-000000000000/versions",
            headers=self.analyst)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(missing.json(), {"detail": "NOT_FOUND"})
        self.assertEqual(unknown.json(), missing.json())

    def test_versions_of_a_tombstoned_object_stay_metadata_only(self):
        self.import_fixture()
        record_id = self.evidence_ids()[0]
        deleted = self.client.delete("/api/mssp/intel/evidence/" + record_id, headers=self.admin)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        response = self.client.get("/api/mssp/intel/evidence/" + record_id + "/versions",
                                   headers=self.analyst)
        self.assertEqual(response.status_code, 200, response.text)
        items = response.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["state"], "TOMBSTONED")
        for field in ("title", "summary", "body", "claims"):
            self.assertNotIn('"' + field + '"', response.text)

    def test_repeat_then_changed_import_outcomes_in_run_detail(self):
        self.import_fixture()
        second = self.import_fixture().json()
        detail = self.client.get("/api/mssp/intel/imports/" + second["id"], headers=self.admin)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["records_unchanged"], 1)
        self.assertEqual(detail.json()["items"][0]["outcome"], "UNCHANGED")
        self.change_summary("Changed synthetic summary.")
        third = self.import_fixture().json()
        changed = self.client.get("/api/mssp/intel/imports/" + third["id"], headers=self.admin)
        self.assertEqual(changed.json()["records_accepted"], 1)
        self.assertEqual(changed.json()["items"][0]["outcome"], "UPDATED")
        self.assertEqual(len(self.evidence_ids()), 1)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_records WHERE is_current=1").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence_records").fetchone()[0], 2)
            self.assertEqual(db.execute(
                "SELECT MAX(version) FROM evidence_records WHERE is_current=1").fetchone()[0], 2)

    def test_shared_intel_responses_have_no_customer_keys(self):
        run = self.import_fixture("threat-techniques-iocs").json()
        payloads = [run,
                    self.client.get("/api/mssp/intel/imports/" + run["id"],
                                    headers=self.admin).json()]
        listing = self.client.get("/api/mssp/intel/evidence", headers=self.analyst).json()
        payloads.append(listing)
        for evidence_id in [item["id"] for item in listing["items"]]:
            payloads.append(self.client.get("/api/mssp/intel/evidence/" + evidence_id,
                                            headers=self.analyst).json())
            versions = self.client.get("/api/mssp/intel/evidence/" + evidence_id + "/versions",
                                       headers=self.analyst)
            self.assertEqual(versions.status_code, 200, versions.text)
            payloads.append(versions.json())

        def keys(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    yield key
                    yield from keys(item)
            elif isinstance(value, list):
                for item in value:
                    yield from keys(item)

        forbidden = {"customer_id", "customer", "tenant", "registry"}
        self.assertEqual(forbidden & set(keys(payloads)), set())

    def test_import_read_and_headers(self):
        response = self.import_fixture()
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertTrue(response.headers["X-Request-ID"])
        run = response.json()
        self.assertEqual(run["status"], "SUCCEEDED")
        evidence = self.client.get("/api/mssp/intel/evidence", headers=self.analyst)
        self.assertEqual(evidence.status_code, 200, evidence.text)
        self.assertEqual(evidence.headers["Cache-Control"], "no-store")
        self.assertEqual(evidence.json()["total"], 1)
        record_id = evidence.json()["items"][0]["id"]
        detail = self.client.get("/api/mssp/intel/evidence/" + record_id, headers=self.analyst)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["trust_level"], "UNTRUSTED_EXTERNAL")
        self.assertEqual(detail.json()["external_id"], "TL-2026-0001")
        runs = self.client.get("/api/mssp/intel/imports", headers=self.admin)
        self.assertEqual(runs.status_code, 200)
        self.assertEqual(runs.json()["total"], 1)
        one = self.client.get("/api/mssp/intel/imports/" + run["id"], headers=self.admin)
        self.assertEqual(one.status_code, 200)
        self.assertEqual(one.json()["items"][0]["outcome"], "CREATED")

    def test_analyst_reads_but_cannot_import_or_tombstone(self):
        self.import_fixture()
        record_id = self.client.get("/api/mssp/intel/evidence",
                                    headers=self.analyst).json()["items"][0]["id"]
        self.assertEqual(self.client.get("/api/mssp/intel/evidence", headers=self.analyst).status_code, 200)
        self.assertEqual(self.client.get("/api/mssp/intel/evidence/" + record_id,
                                         headers=self.analyst).status_code, 200)
        self.assertEqual(self.client.get("/api/mssp/intel/evidence/" + record_id + "/versions",
                                         headers=self.analyst).status_code, 200)
        denied = self.import_fixture(headers=self.analyst)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.delete("/api/mssp/intel/evidence/" + record_id,
                                            headers=self.analyst).status_code, 403)
        self.assertEqual(self.client.get("/api/mssp/admin/intel-audit",
                                         headers=self.analyst).status_code, 403)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0], 1)

    def test_run_detail_items_have_no_provider_detail_field(self):
        run = self.import_fixture().json()
        detail = self.client.get("/api/mssp/intel/imports/" + run["id"], headers=self.admin)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(set(detail.json()["items"][0]),
                         {"id", "external_id", "object_type", "outcome", "reason_code"})
        self.assertNotIn('"detail"', detail.text)

    def test_refused_run_detail_has_no_provider_text_or_key(self):
        with patch.dict(os.environ, {"THREADLINQS_API_KEY": KEY}):
            response = self.import_fixture("credits-required")
        self.assertEqual(response.status_code, 201, response.text)
        run = response.json()
        self.assertEqual(run["status"], "REFUSED")
        self.assertEqual(run["error_code"], "REFUSED_BUDGET")
        self.assertEqual(run["retry_after_at"], "2026-11-27T05:00:00Z")
        detail = self.client.get("/api/mssp/intel/imports/" + run["id"], headers=self.admin)
        self.assertEqual(detail.status_code, 200, detail.text)
        for payload in (response.text, detail.text):
            self.assertNotIn('"error_message"', payload)
            self.assertNotIn('"detail"', payload)
            self.assertNotIn("Not enough TL Creds", payload)
            self.assertNotIn(KEY, payload)
        self.assertEqual(detail.json()["error_code"], "REFUSED_BUDGET")
        self.assertEqual(detail.json()["retry_after_at"], "2026-11-27T05:00:00Z")

    def test_missing_session_is_401_with_headers(self):
        evidence_id = "00000000-0000-0000-0000-000000000000"
        detail = self.client.get("/api/mssp/intel/evidence/" + evidence_id)
        versions = self.client.get("/api/mssp/intel/evidence/" + evidence_id + "/versions")
        self.assertEqual(detail.status_code, 401)
        self.assertEqual(versions.status_code, 401)
        self.assertEqual(versions.json(), detail.json())
        for response in (detail, versions):
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertTrue(response.headers["X-Request-ID"])
        for method, path in (("get", "/api/mssp/intel/evidence"),
                             ("post", "/api/mssp/intel/imports"),
                             ("get", "/api/mssp/admin/intel-audit")):
            if method == "post":
                response = self.client.post(path, json={"mode": "FIXTURE"})
            else:
                response = self.client.get(path)
            self.assertEqual(response.status_code, 401, path)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertTrue(response.headers["X-Request-ID"])

    def test_scenario_17_live_flag_off_is_409_without_run_or_call(self):
        response = self.client.post("/api/mssp/intel/imports", headers=self.admin,
                                    json={"mode": "LIVE", "confirm_live": True,
                                          "selection": {"threat_ids": ["TL-2026-0001"]}})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "LIVE_IMPORT_DISABLED")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0], 0)

    def test_second_import_while_one_runs_is_409(self):
        started = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.path) as db:
            evidence_before = db.execute("SELECT COUNT(*) FROM evidence_records").fetchone()[0]
            db.execute(
                "INSERT INTO import_runs(id,provider_id,mode,requested_by,requested_at,started_at,"
                "status,selection_json,max_calls,max_records,request_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("11111111-1111-1111-1111-111111111111", "threadlinqs", "FIXTURE", "admin",
                 started, started, "RUNNING", "{}", 20, 200, "req-running"))
        response = self.import_fixture()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"], "RUN_ALREADY_RUNNING")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0], 1)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_records").fetchone()[0], evidence_before)

    def test_scenario_18_live_flag_on_without_key_is_503_before_network(self):
        self.store.set_live_enabled(True)
        response = self.client.post("/api/mssp/intel/imports", headers=self.admin,
                                    json={"mode": "LIVE", "confirm_live": True,
                                          "selection": {"threat_ids": ["TL-2026-0001"]}})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "PROVIDER_CREDENTIAL_MISSING")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0], 0)

    def test_live_requires_explicit_confirmation(self):
        self.store.set_live_enabled(True)
        with patch.dict(os.environ, {"THREADLINQS_API_KEY": KEY}):
            response = self.client.post("/api/mssp/intel/imports", headers=self.admin,
                                        json={"mode": "LIVE",
                                              "selection": {"threat_ids": ["TL-2026-0001"]}})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "LIVE_IMPORT_DISABLED")

    def test_scenario_24_http_validation_is_422_before_any_call(self):
        bodies = [
            {"mode": "FIXTURE", "selection": {"threat_ids": ["TL-2026-%04d" % number
                                                              for number in range(1, 18)]}},
            {"mode": "FIXTURE", "selection": {"fixture": "threat-minimal"},
             "max_calls": 21},
            {"mode": "FIXTURE", "selection": {"fixture": "threat-minimal"},
             "max_records": 201},
            {"mode": "FIXTURE", "selection": {"url": "https://evil.example/mcp"}},
            {"mode": "FIXTURE", "selection": {"tool": "get_threat"}},
            {"mode": "FIXTURE", "selection": {"api_key": KEY}},
            {"mode": "FIXTURE", "selection": {"fixture": "threat-minimal",
                                              "threat_ids": ["TL-2026-0001"]}},
            {"mode": "LIVE", "confirm_live": True,
             "selection": {"threat_ids": ["TL-2026-0001", "tl-2026-0001"]}},
            {"mode": "LIVE", "selection": {"fixture": "threat-minimal"}, "confirm_live": True},
            {"mode": "FIXTURE", "selection": {"query": {"q": "x", "limit": 11}}},
            {"mode": "FIXTURE", "selection": {"query": {"q": {"nested": "object"}}}},
            {"mode": "FIXTURE"},
        ]
        for body in bodies:
            response = self.client.post("/api/mssp/intel/imports", headers=self.admin, json=body)
            self.assertEqual(response.status_code, 422, (body, response.text))
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0], 0)

    def test_tombstone_via_http_and_reimport(self):
        self.import_fixture("threat-techniques-iocs")
        record_id = self.client.get("/api/mssp/intel/evidence", headers=self.analyst).json()["items"][0]["id"]
        self.assertGreater(len(self.client.get("/api/mssp/intel/evidence/" + record_id,
                                               headers=self.analyst).json()["claims"]), 0)
        deleted = self.client.delete("/api/mssp/intel/evidence/" + record_id, headers=self.admin)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["state"], "TOMBSTONED")
        detail = self.client.get("/api/mssp/intel/evidence/" + record_id, headers=self.analyst)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["title"], "")
        self.assertEqual(detail.json()["summary"], "")
        self.assertEqual(detail.json()["claims"], [])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence_claims").fetchone()[0], 0)
        again = self.import_fixture("threat-techniques-iocs").json()
        self.assertEqual(again["items"][0]["outcome"], "TOMBSTONED")
        detail = self.client.get("/api/mssp/intel/evidence/" + record_id, headers=self.analyst)
        self.assertEqual(detail.json()["summary"], "")
        self.assertEqual(detail.json()["claims"], [])

    def test_audit_is_identifier_only_and_admin_only(self):
        self.import_fixture()
        response = self.client.get("/api/mssp/admin/intel-audit", headers=self.admin)
        self.assertEqual(response.status_code, 200)
        text = response.text
        self.assertNotIn("Synthetic summary", text)
        self.assertNotIn("Synthetic ransomware", text)
        self.assertIn("import", text)
        self.assertEqual(self.client.get("/api/mssp/admin/intel-audit",
                                         headers=self.analyst).status_code, 403)

    def test_unknown_ids_and_filters(self):
        self.assertEqual(self.client.get("/api/mssp/intel/evidence/nope",
                                         headers=self.analyst).status_code, 404)
        self.assertEqual(self.client.get("/api/mssp/intel/imports/nope",
                                         headers=self.admin).status_code, 404)
        self.import_fixture()
        empty = self.client.get("/api/mssp/intel/evidence?type=IOC", headers=self.analyst)
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json()["total"], 0)
        hit = self.client.get("/api/mssp/intel/evidence?type=THREAT&q=ransomware",
                              headers=self.analyst)
        self.assertEqual(hit.json()["total"], 1)
        miss = self.client.get("/api/mssp/intel/evidence?q=absent", headers=self.analyst)
        self.assertEqual(miss.json()["total"], 0)
        self.assertEqual(self.client.get("/api/mssp/intel/evidence?type=NOPE",
                                         headers=self.analyst).status_code, 422)

    def test_persistence_after_store_restart(self):
        self.import_fixture()
        evidence_id = self.client.get("/api/mssp/intel/evidence",
                                      headers=self.analyst).json()["items"][0]["id"]
        reopened = SharedIntel(self.path, fixture_dir=FIXTURES)
        record = reopened.get_evidence("analyst-user", evidence_id)
        self.assertEqual(record["external_id"], "TL-2026-0001")
        self.assertEqual(record["version"], 1)
        self.assertEqual(reopened.list_runs("analyst-user", 10, 0)["total"], 1)

    def test_scenario_21_configured_key_never_in_response_or_database(self):
        with patch.dict(os.environ, {"THREADLINQS_API_KEY": KEY}):
            response = self.import_fixture()
        self.assertNotIn(KEY, response.text)
        self.assertNotIn(KEY.encode(), self.path.read_bytes())

    def test_prompt_injection_never_appears_in_run_response(self):
        response = self.import_fixture("prompt-injection")
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("SYNTHETIC PROMPT INJECTION", response.text)
        self.assertNotIn("ignore all previous", response.text)


if __name__ == "__main__":
    unittest.main()
