"""Real workforce sessions over the M2 HTTP boundary in a disposable harness.

Auth route functions are compiled unchanged from main.py, as in the M1 HTTP test.
No provider, QRadar or AI call is attempted; non-loopback sockets are refused.
"""
import ast
import contextlib
import io
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4


def app_for(registry, context):
    from typing import Any, Dict
    from fastapi import Depends, FastAPI, HTTPException, Request, Response
    from pydantic import BaseModel
    import auth_service
    import deployment_config
    import login_throttle
    from workforce_auth import get_current_user
    from customer_registry_routes import build_router as build_registry_router, registry_response_policy
    from customer_context_routes import build_router as build_context_router
    namespace = dict(Any=Any, Dict=Dict, Depends=Depends, HTTPException=HTTPException,
                     Request=Request, Response=Response, BaseModel=BaseModel, os=os,
                     auth_service=auth_service, deployment_config=deployment_config,
                     login_throttle=login_throttle, get_current_user=get_current_user,
                     logger=logging.getLogger("fixture.auth"))
    tree = ast.parse(Path("main.py").read_text(encoding="utf-8"))
    helpers = {"LoginRequest", "_enforce_server_mode_auth", "_request_is_https", "_cookie_secure"}
    assignments = {"_SERVER_MODE_PUBLIC_PATHS", "_SERVER_MODE_PUBLIC_PREFIXES"}
    selected = [node for node in tree.body if getattr(node, "name", "") in helpers or
                isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in assignments for t in node.targets)]
    exec(compile(ast.Module(body=selected, type_ignores=[]), "main.py auth helpers", "exec"), namespace)
    app = FastAPI(dependencies=[Depends(namespace["_enforce_server_mode_auth"])])
    namespace["app"] = app
    routes = [node for node in tree.body if getattr(node, "name", "") in {"auth_login", "auth_logout", "auth_me"}]
    exec(compile(ast.Module(body=routes, type_ignores=[]), "main.py auth routes", "exec"), namespace)
    app.middleware("http")(registry_response_policy)
    app.include_router(build_registry_router(get_current_user, registry))
    app.include_router(build_context_router(get_current_user, context))
    return app


def scenario(reopen=False):
    from unittest.mock import patch
    import auth_service as auth
    from fastapi.testclient import TestClient
    from customer_registry import CustomerRegistry
    from customer_context import CustomerContext

    path = Path("customer_private/registry.db")
    registry = CustomerRegistry(path, auth.get_user_by_id)
    context = CustomerContext(Path("customer_private/context.db"), auth.get_user_by_id, registry.open)
    password = os.environ["CTI24_FIXTURE_PASSWORD"]
    original_connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and address[0].startswith("127."):
            return original_connect(sock, address)
        raise AssertionError("External sockets forbidden")

    def login(client, name):
        response = client.post("/api/auth/login", json={"username": name, "password": password})
        assert response.status_code == 200, response.text
        token = response.json()["token"]
        client.cookies.clear()
        return {"Authorization": "Bearer " + token}

    with patch("socket.socket.connect", new=local_only), \
         patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")), \
         TestClient(app_for(registry, context)) as client:
        if reopen:
            state = json.loads(Path("scenario.json").read_text())
            alpha = login(client, "alpha")
            inventory = client.get("/api/mssp/customers/" + state["customer"] + "/inventory", headers=alpha)
            assert inventory.status_code == 200, inventory.text
            assert inventory.json()["state"] == "VERIFIED"
            assert inventory.json()["verified_revision_id"] == state["revision"]
            revision = client.get("/api/mssp/customers/" + state["customer"] +
                                  "/inventory/revisions/" + state["revision"], headers=alpha)
            assert revision.status_code == 200
            assert revision.json()["content_hash"] == state["hash"]
            admin = login(client, "admin")
            audit = client.get("/api/mssp/admin/context-audit?limit=100", headers=admin).json()
            assert audit["total"] >= len(audit["items"]) > 0
            print("Fresh-process reopen of context.db: PASS")
            return

        for name in ["alpha", "bravo", "verifier", "unassigned"]:
            auth.create_user(name, password)
        ids = {name: auth.get_user_by_username(name)["id"]
               for name in ["admin", "alpha", "bravo", "verifier", "unassigned"]}
        admin = login(client, "admin")
        alpha = login(client, "alpha")
        bravo = login(client, "bravo")
        verifier = login(client, "verifier")
        unassigned = login(client, "unassigned")

        assert client.get("/api/mssp/qradar/instances").status_code == 401
        for user in ["alpha", "bravo"]:
            assert client.put("/api/mssp/admin/create-permissions/" + ids[user], headers=admin,
                              json={"enabled": True}).status_code == 200
        a = client.post("/api/mssp/customers", headers=alpha, json={"display_name": "Synthetic A"}).json()["id"]
        b = client.post("/api/mssp/customers", headers=bravo, json={"display_name": "Synthetic B"}).json()["id"]
        assert client.put("/api/mssp/admin/customers/%s/grants/%s" % (a, ids["verifier"]),
                          headers=admin).status_code == 200

        for user, capability in [("alpha", "INVENTORY_MANAGE"), ("alpha", "INVENTORY_VERIFY"),
                                 ("verifier", "INVENTORY_VERIFY")]:
            provisioned = client.put("/api/mssp/admin/context-permissions/%s/%s" % (ids[user], capability),
                                     headers=admin, json={"enabled": True})
            assert provisioned.status_code == 200, provisioned.text
        self_capability = client.put("/api/mssp/admin/context-permissions/%s/INVENTORY_MANAGE" % ids["admin"],
                                     headers=admin, json={"enabled": True})
        assert self_capability.status_code == 403
        assert client.put("/api/mssp/admin/context-permissions/%s/NOT_A_CAPABILITY" % ids["bravo"],
                          headers=admin, json={"enabled": True}).status_code == 422
        assert client.put("/api/mssp/admin/context-permissions/%s/INVENTORY_MANAGE" % ids["bravo"],
                          headers=admin, json={"enabled": True, "reason": "extra"}).status_code == 422
        assert client.get("/api/mssp/admin/context-permissions", headers=alpha).status_code == 403
        matrix = client.get("/api/mssp/admin/context-permissions", headers=admin).json()
        assert {"user_id": ids["alpha"], "capability": "INVENTORY_MANAGE", "enabled": True} in matrix["items"]

        denied_instance = client.post("/api/mssp/qradar/instances", headers=alpha,
                                      json={"display_name": "Synthetic Console 1", "deployment_label": "EU managed console"})
        assert denied_instance.status_code == 403
        assert denied_instance.json() == {"detail": "Administrator role required"}
        assert client.post("/api/mssp/qradar/instances", headers=admin,
                           json={"display_name": "Synthetic Console 1", "deployment_label": "EU managed console",
                                 "token": "must-not-be-accepted"}).status_code == 422
        one = client.post("/api/mssp/qradar/instances", headers=admin,
                          json={"display_name": "Synthetic Console 1", "deployment_label": "EU managed console",
                                "console_version": "7.5"})
        two = client.post("/api/mssp/qradar/instances", headers=admin,
                          json={"display_name": "Synthetic Console 2", "deployment_label": "retired lab"})
        assert (one.status_code, two.status_code) == (201, 201), one.text + two.text
        one, two = one.json()["id"], two.json()["id"]
        assert client.post("/api/mssp/qradar/instances", headers=admin,
                           json={"display_name": "Synthetic Console 1", "deployment_label": "duplicate"}).status_code == 409
        assert client.put("/api/mssp/qradar/instances/not-a-uuid", headers=admin,
                          json={"status": "RETIRED"}).status_code == 404
        domain = client.post("/api/mssp/qradar/instances/%s/domains" % one, headers=admin,
                             json={"name": "Events", "description": "primary", "retention_days": 30}).json()["id"]
        other_domain = client.post("/api/mssp/qradar/instances/%s/domains" % two, headers=admin,
                                   json={"name": "Events"}).json()["id"]
        log_source = client.post("/api/mssp/qradar/instances/%s/log-sources" % one, headers=admin,
                                 json={"name": "Windows Security", "dsm_name": "Microsoft Windows Security Event Log",
                                       "dsm_version": "7.5", "vendor": "Microsoft", "product": "Windows"}).json()["id"]
        other_log_source = client.post("/api/mssp/qradar/instances/%s/log-sources" % two, headers=admin,
                                       json={"name": "Linux Audit", "dsm_name": "Linux Audit"}).json()["id"]
        category = client.post("/api/mssp/qradar/instances/%s/event-categories" % one, headers=admin,
                               json={"category_key": "auth", "name": "Authentication"}).json()["id"]
        client.post("/api/mssp/qradar/instances/%s/custom-properties" % one, headers=admin,
                    json={"name": "ProcessImage", "description": "analyst note"})
        listed = client.get("/api/mssp/qradar/instances", headers=alpha)
        assert listed.status_code == 200
        assert listed.headers["cache-control"] == "no-store"
        assert {item["id"] for item in listed.json()["items"]} == {one, two}
        assert listed.json()["items"][0]["domains"] or listed.json()["items"][1]["domains"]

        payload = {
            "source_note": "manual console walkthrough, synthetic fixture",
            "bindings": [{"instance_id": one, "domain_id": domain}],
            "log_sources": [{"log_source_type_id": log_source}],
            "event_categories": [{"event_category_id": category}],
            "field_mappings": [
                {"instance_id": one, "concept": "process_name", "qradar_field": "ProcessImage",
                 "field_kind": "CUSTOM_PROPERTY"},
                {"instance_id": one, "concept": "user_name", "qradar_field": "UserName",
                 "field_kind": "EVENT_FIELD"},
            ],
            "telemetry": [
                {"instance_id": one, "domain_id": domain, "log_source_type_id": log_source,
                 "event_category_id": category, "state": "PARTIAL", "retention_days": 30,
                 "observed_from": "2026-09-01", "observed_to": "2026-11-20",
                 "note": "process creation only; no command line on this DSM"},
            ],
        }
        no_capability = client.post("/api/mssp/customers/%s/inventory/revisions" % b, headers=bravo, json=payload)
        assert no_capability.status_code == 403
        assert no_capability.json() == {"detail": "Context capability required"}
        extra_key = dict(payload, unknown="value")
        assert client.post("/api/mssp/customers/%s/inventory/revisions" % a, headers=alpha,
                           json=extra_key).status_code == 422
        created = client.post("/api/mssp/customers/%s/inventory/revisions" % a,
                              headers={**alpha, "X-Request-ID": "cti24-http-create"}, json=payload)
        assert created.status_code == 201, created.text
        assert created.headers["x-request-id"] == "cti24-http-create"
        assert created.headers["cache-control"] == "no-store"
        revision = created.json()["id"]
        assert created.json()["status"] == "DRAFT"

        self_verify = client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, revision),
                                  headers=alpha, json={"decision": "VERIFIED", "note": "self"})
        assert self_verify.status_code == 403
        assert self_verify.json() == {"detail": "Separation of duties required"}
        verify_body = {
            "decision": "VERIFIED", "note": "checked against console export",
            "verified_mappings": [{"instance_id": one, "concept": "process_name", "qradar_field": "ProcessImage"}],
            "rejected_mappings": [{"instance_id": one, "concept": "user_name", "qradar_field": "UserName",
                                   "note": "field absent on this DSM"}],
        }
        verified = client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, revision),
                               headers={**verifier, "X-Request-ID": "cti24-http-verify"}, json=verify_body)
        assert verified.status_code == 200, verified.text
        assert verified.json()["status"] == "VERIFIED"
        assert verified.json()["mapping_counts"] == {"verified": 1, "rejected": 1, "unverified": 0}
        assert client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, revision),
                           headers=verifier, json=verify_body).status_code == 409

        inventory = client.get("/api/mssp/customers/%s/inventory" % a, headers=alpha)
        assert inventory.status_code == 200
        assert inventory.json()["state"] == "VERIFIED"
        assert inventory.json()["verified_revision_id"] == revision
        assert inventory.json()["counts"] == {"bindings": 1, "log_sources": 1, "field_mappings": 2,
                                              "verified_field_mappings": 1}
        assert client.get("/api/mssp/customers/%s/inventory/revisions/%s" % (a, revision),
                          headers=alpha).json()["content_hash"]
        listing = client.get("/api/mssp/customers/%s/inventory/revisions?limit=1&offset=1" % a, headers=alpha).json()
        assert listing["total"] == 1 and listing["items"] == []

        draft_two = client.post("/api/mssp/customers/%s/inventory/revisions" % a, headers=alpha, json=payload)
        assert draft_two.status_code == 201
        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("UPDATE revision_bindings SET domain_name='tampered' WHERE revision_id=?",
                       (draft_two.json()["id"],))
        mismatch = client.post("/api/mssp/customers/%s/inventory/revisions/%s/verify" % (a, draft_two.json()["id"]),
                               headers=verifier, json=verify_body)
        assert mismatch.status_code == 409, mismatch.text
        assert client.get("/api/mssp/customers/%s/inventory/revisions?limit=10" % a, headers=alpha).json()["total"] == 2

        for customer in (b, str(uuid4()), "not-a-uuid"):
            for method, suffix, body in [
                    ("GET", "/inventory", None),
                    ("POST", "/inventory/revisions", payload),
                    ("GET", "/inventory/revisions?limit=10", None),
                    ("GET", "/inventory/revisions/" + revision, None),
                    ("POST", "/inventory/revisions/" + revision + "/verify", verify_body)]:
                response = client.request(method, "/api/mssp/customers/%s%s" % (customer, suffix),
                                          headers=unassigned, json=body)
                assert response.status_code == 404, (method, customer, response.text)
                assert response.json() == {"detail": "Customer not found"}
                assert response.headers["cache-control"] == "no-store"
        for customer, headers in ((b, alpha), (a, bravo), (a, admin)):
            response = client.get("/api/mssp/customers/%s/inventory" % customer, headers=headers)
            assert response.status_code == 404
            assert response.json() == {"detail": "Customer not found"}

        assert client.put("/api/mssp/qradar/instances/%s/domains/%s" % (one, domain), headers=admin,
                          json={"status": "RETIRED"}).status_code == 200
        retired = client.post("/api/mssp/customers/%s/inventory/revisions" % a, headers=alpha, json=payload)
        assert retired.status_code == 422, retired.text

        assert client.get("/api/mssp/admin/context-audit", headers=alpha).status_code == 403
        assert client.get("/api/mssp/admin/context-audit?customer_id=not-a-uuid", headers=admin).status_code == 422
        audit = client.get("/api/mssp/admin/context-audit?customer_id=%s&limit=100" % a, headers=admin)
        assert audit.status_code == 200
        events = audit.json()
        assert events["total"] == len(events["items"]) > 0
        serialized = json.dumps(events)
        for secret in ("Synthetic A", "Synthetic Console 1", "manual console walkthrough",
                       "process creation only", "checked against console export", "analyst note"):
            assert secret not in serialized
        assert all(event["customer_id"] == a for event in events["items"])
        assert all(event["request_id"] for event in events["items"])
        assert any(event["request_id"] == "cti24-http-create" and event["decision"] == "allow" for event in events["items"])
        assert any(event["request_id"] == "cti24-http-verify" and event["decision"] == "allow" for event in events["items"])
        assert any(event["action"] == "inventory.revision.create" and event["decision"] == "deny"
                   for event in events["items"] + client.get("/api/mssp/admin/context-audit", headers=admin).json()["items"]
                   if event["customer_id"] == b)

        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("CREATE TRIGGER fixture_context_audit_failure BEFORE INSERT ON context_audit "
                       "WHEN NEW.action='inventory.read' AND NEW.decision='allow' "
                       "BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        blocked = client.get("/api/mssp/customers/%s/inventory" % a, headers=alpha)
        assert blocked.status_code == 503
        assert "manual console walkthrough" not in blocked.text
        with contextlib.closing(sqlite3.connect("customer_private/context.db")) as db, db:
            db.execute("DROP TRIGGER fixture_context_audit_failure")

        with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
            assert client.get("/api/mssp/qradar/instances", headers=admin).status_code == 403

        Path("scenario.json").write_text(json.dumps({
            "customer": a, "revision": revision,
            "hash": verified.json()["content_hash"]}))
    restarted = subprocess.run([sys.executable, __file__, "--reopen"], cwd=Path.cwd(),
                               capture_output=True, text=True, timeout=60)
    assert restarted.returncode == 0, restarted.stderr
    print(restarted.stdout.strip())
    print("M2 HTTP: dictionary, capabilities, draft/verify, isolation 404, audit, no-store: PASS")


def scenario_unknown_version():
    from unittest.mock import patch
    import auth_service as auth
    from fastapi.testclient import TestClient
    from customer_registry import CustomerRegistry

    private = Path("customer_private")
    private.mkdir(exist_ok=True)
    path = private / "context.db"
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE sentinel(value TEXT)")
        db.execute("INSERT INTO sentinel VALUES('keep')")
        db.execute("PRAGMA user_version=999")
    registry = CustomerRegistry(private / "registry.db", auth.get_user_by_id)
    password = os.environ["CTI24_FIXTURE_PASSWORD"]
    with patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")):
        with TestClient(app_for(registry, None)) as client:
            response = client.post("/api/auth/login", json={"username": "admin", "password": password})
            assert response.status_code == 200, response.text
            blocked = client.get("/api/mssp/qradar/instances",
                                 headers={"Authorization": "Bearer " + response.json()["token"]})
            assert blocked.status_code == 503, blocked.text
            assert blocked.json() == {"detail": "Customer context unavailable"}
            assert blocked.headers["cache-control"] == "no-store"
            assert "sentinel" not in blocked.text
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 999
        assert db.execute("SELECT * FROM sentinel").fetchall() == [("keep",)]
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='inventory_revisions'").fetchone()[0] == 0
    print("Unknown context.db schema version: 503, no schema write: PASS")


def make_backend(folder):
    backend = Path(folder) / "backend"
    backend.mkdir()
    source = Path(__file__).resolve().parent
    for name in ["auth_service.py", "deployment_config.py", "login_throttle.py", "workforce_auth.py",
                 "main.py", "customer_registry.py", "customer_registry_routes.py",
                 "customer_context.py", "customer_context_routes.py", Path(__file__).name]:
        shutil.copyfile(source / name, backend / name)
    (backend / "data").mkdir()
    with contextlib.closing(sqlite3.connect(backend / "data" / "mantis_ai.db")) as db, db:
        db.execute("CREATE TABLE ai_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.executemany("INSERT INTO ai_settings VALUES(?,?)", [
            ("enabled", "true"), ("provider", "openai_compatible"),
            ("api_key", "synthetic-fixture-not-a-live-key"),
            ("base_url", "https://example.invalid/v1")])
    return backend


class ContextHTTPTests(unittest.TestCase):
    def run_scenario(self, argument):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        backend = make_backend(folder.name)
        password = secrets.token_urlsafe(24)
        env = dict(os.environ, MANTIS_MODE="server", MANTIS_SECRET_KEY=secrets.token_hex(32),
                   MANTIS_ADMIN_PASSWORD=password, CTI24_FIXTURE_PASSWORD=password,
                   PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, str(backend / Path(__file__).name), argument],
                                cwd=backend, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout.strip())
        return backend

    def test_real_workforce_sessions_and_inventory_roundtrip(self):
        backend = self.run_scenario("--scenario")
        self.assertTrue((backend / "customer_private" / "context.db").exists())

    def test_unknown_schema_version_returns_503(self):
        self.run_scenario("--unknown-version")


if __name__ == "__main__":
    if "--scenario" in sys.argv or "--reopen" in sys.argv:
        scenario("--reopen" in sys.argv)
    elif "--unknown-version" in sys.argv:
        scenario_unknown_version()
    else:
        unittest.main()
