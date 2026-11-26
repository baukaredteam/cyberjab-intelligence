"""Real upstream sessions in a disposable, socket-free HTTP composition harness.

Auth route functions are compiled unchanged from main.py to avoid importing
unrelated provider/startup modules. This is not a full main.py startup test.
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
import subprocess
import sys
import tempfile
import unittest
import sqlite3
import hashlib


def app_for(registry):
    from typing import Any, Dict
    from fastapi import Depends, FastAPI, HTTPException, Request, Response
    from pydantic import BaseModel
    import auth_service
    import deployment_config
    import login_throttle
    from workforce_auth import get_current_user
    from customer_registry_routes import build_router, registry_response_policy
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
    app.include_router(build_router(get_current_user, registry))
    if Path("deployment_routes.py").exists():
        from deployment_routes import build_router as deployment_router
        app.include_router(deployment_router(get_current_user))
    return app


def scenario(reopen=False):
    from unittest.mock import patch
    from uuid import uuid4
    from fastapi.testclient import TestClient
    with contextlib.redirect_stdout(io.StringIO()):
        import auth_service as auth
    from customer_registry import CustomerRegistry
    log_messages = []

    class RegistryLogCapture(logging.Handler):
        def emit(self, record):
            log_messages.append(record.getMessage())

    registry_logger = logging.getLogger("cyberjab.registry")
    registry_logger.setLevel(logging.INFO)
    registry_logger.addHandler(RegistryLogCapture())
    path = Path("customer_private/registry.db")
    provider_path = Path("data/mantis_ai.db")
    if not reopen:
        with contextlib.closing(sqlite3.connect(provider_path)) as configured, configured:
            configured.execute("CREATE TABLE ai_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            configured.executemany("INSERT INTO ai_settings VALUES(?,?)", [
                ("enabled", "true"), ("provider", "openai_compatible"),
                ("api_key", "synthetic-fixture-not-a-live-key"),
                ("base_url", "https://example.invalid/v1"),
            ])
    provider_hash = hashlib.sha256(provider_path.read_bytes()).hexdigest()
    registry = CustomerRegistry(path, auth.get_user_by_id)
    password = os.environ["CTI14_FIXTURE_PASSWORD"]
    import socket
    import ipaddress
    original_connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and ipaddress.ip_address(address[0]).is_loopback:
            return original_connect(sock, address)
        raise AssertionError("External sockets forbidden")

    def login(client, name):
        response = client.post("/api/auth/login", json={"username": name, "password": password})
        assert response.status_code == 200
        assert "httponly" in response.headers["set-cookie"].lower()
        assert client.get("/api/auth/me").status_code == 200
        token = response.json()["token"]
        client.cookies.clear()
        return {"Authorization": "Bearer " + token}

    with patch("socket.socket.connect", new=local_only), \
         patch("socket.getaddrinfo", side_effect=AssertionError("External DNS forbidden")), \
         TestClient(app_for(registry)) as client:
        if reopen:
            state = json.loads(Path("scenario.json").read_text())
            alpha = login(client, "alpha")
            assert client.get("/api/mssp/customers/" + state["a"], headers=alpha).status_code == 200
            assert client.get("/api/mssp/customers/" + state["b"], headers=alpha).status_code == 404
            bravo = login(client, "bravo")
            assert client.get("/api/mssp/customers/" + state["b"], headers=bravo).status_code == 200
            assert client.get("/api/mssp/customers", headers=bravo).json()["total"] == 1
            admin = login(client, "admin")
            assert client.get("/api/mssp/customers/" + state["a"], headers=admin).status_code == 404
            events = client.get("/api/mssp/admin/audit", headers=admin).json()
            assert any(e["action"] == "customer.creator_grant" for e in events)
            print("Fresh-process reopen, grants and audit: PASS")
            return
        for name in ["alpha", "bravo", "unassigned"]:
            auth.create_user(name, password)
        ids = {name: auth.get_user_by_username(name)["id"] for name in ["admin", "alpha", "bravo", "unassigned"]}
        admin = login(client, "admin")
        alpha = login(client, "alpha")
        bravo = login(client, "bravo")
        unassigned = login(client, "unassigned")
        for user in ["alpha", "bravo"]:
            assert client.put("/api/mssp/admin/create-permissions/" + ids[user], headers=admin, json={"enabled": True}).status_code == 200
        assert client.post("/api/mssp/customers", headers=admin, json={"display_name": "Synthetic denied"}).status_code == 403
        assert client.put("/api/mssp/admin/create-permissions/" + ids["admin"], headers=admin, json={"enabled": True}).status_code == 403
        a_response = client.post("/api/mssp/customers", headers=alpha, json={"display_name": "Synthetic A", "description": "private fixture A"})
        b_response = client.post("/api/mssp/customers", headers=bravo, json={"display_name": "Synthetic B", "description": "private fixture B"})
        assert (a_response.status_code, b_response.status_code) == (201, 201)
        a, b = a_response.json()["id"], b_response.json()["id"]
        assert a_response.headers["location"].endswith(a)
        assert a_response.headers["cache-control"] == "no-store"
        invalid = client.post("/api/mssp/customers", headers=alpha, json={"display_name": "Synthetic extra", "customer_id": a})
        assert invalid.status_code == 422
        with contextlib.closing(sqlite3.connect(path)) as fault, fault:
            fault.execute("CREATE TRIGGER fixture_read_audit_failure BEFORE INSERT ON audit WHEN NEW.action='customer.open' AND NEW.decision='allow' BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        failed_read = client.get("/api/mssp/customers/" + a, headers=alpha)
        assert failed_read.status_code == 503
        assert "private fixture" not in failed_read.text
        with contextlib.closing(sqlite3.connect(path)) as fault, fault:
            fault.execute("DROP TRIGGER fixture_read_audit_failure")
        for headers, own, other in [(alpha, a, b), (bravo, b, a)]:
            assert client.get("/api/mssp/customers/" + own, headers=headers).status_code == 200
            denied = client.get("/api/mssp/customers/" + other, headers=headers)
            missing = client.get("/api/mssp/customers/" + str(uuid4()), headers=headers)
            invalid = client.get("/api/mssp/customers/not-a-uuid", headers=headers)
            assert denied.status_code == missing.status_code == invalid.status_code == 404
            assert denied.json() == missing.json() == invalid.json() == {"detail": "Customer not found"}
            assert invalid.headers["cache-control"] == "no-store"
            listing = client.get("/api/mssp/customers?limit=1&offset=1", headers=headers).json()
            assert listing == {"items": [], "total": 1}
        oversized = client.get("/api/mssp/customers/" + "x" * 4000,
                               headers={**alpha, "X-Request-ID": "cti14-oversized-open"})
        assert oversized.status_code == 404
        assert oversized.json() == {"detail": "Customer not found"}
        for headers in [admin, unassigned]:
            assert client.get("/api/mssp/customers", headers=headers).json() == {"items": [], "total": 0}
            assert client.get("/api/mssp/customers/" + a, headers=headers).status_code == 404
        metadata = client.get("/api/mssp/admin/customers", headers=admin).json()
        assert {item["id"] for item in metadata["customers"]} == {a, b}
        assert "display_name" not in json.dumps(metadata)
        assert "private fixture" not in json.dumps(metadata)
        self_grant = f"/api/mssp/admin/customers/{a}/grants/{ids['admin']}"
        assert client.put(self_grant, headers=admin).status_code == 403
        broken_grant = "/api/mssp/admin/customers/not-a-uuid/grants/" + ids["bravo"]
        broken_put = client.put(broken_grant, headers={**admin, "X-Request-ID": "cti14-broken-grant"})
        broken_delete = client.delete(broken_grant, headers={**admin, "X-Request-ID": "cti14-broken-revoke"})
        assert broken_put.status_code == broken_delete.status_code == 404
        assert broken_put.json() == broken_delete.json() == {"detail": "Customer not found"}
        grant = f"/api/mssp/admin/customers/{a}/grants/{ids['bravo']}"
        assert client.put(grant, headers=admin).status_code == 200
        tagged = client.get("/api/mssp/customers/" + a, headers={**bravo, "X-Request-ID": "cti14-open-tagged"})
        assert tagged.status_code == 200
        assert tagged.headers["x-request-id"] == "cti14-open-tagged"
        assert client.delete(grant, headers=admin).status_code == 200
        missing_revoke = client.delete(grant, headers={**admin, "X-Request-ID": "cti14-missing-revoke"})
        assert missing_revoke.status_code == 404
        assert missing_revoke.json() == {"detail": "Active grant not found"}
        assert missing_revoke.headers["cache-control"] == "no-store"
        assert client.get("/api/mssp/customers/" + a, headers=bravo).status_code == 404
        assert client.get("/api/mssp/admin/audit", headers=alpha).status_code == 403
        assert client.get("/api/mssp/customers").status_code == 401
        expired = auth.create_session_token(auth.get_user_by_username("alpha"), -1)
        assert client.get("/api/mssp/customers", headers={"Authorization": "Bearer " + expired}).status_code == 401
        assert client.post("/api/auth/logout", headers=alpha).status_code == 200
        assert client.get("/api/mssp/customers", headers=alpha).status_code == 401
        client.cookies.clear()
        with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
            assert client.get("/api/auth/me").json()["user"]["id"] == "workstation_user"
            assert client.get("/api/mssp/customers", headers=admin).status_code == 403
        if Path("deployment_routes.py").exists():
            assert client.post("/api/config/deployment/mode", headers=bravo, json={"mode": "server"}).status_code == 403
            assert client.post("/api/config/deployment/mode", headers=admin, json={"mode": "workstation"}).status_code == 400
            assert client.get("/api/mssp/customers", headers=bravo).status_code == 200
        events = client.get("/api/mssp/admin/audit", headers=admin).json()
        assert "private fixture" not in json.dumps(events)
        assert "Synthetic A" not in json.dumps(events)
        assert {"customer.create", "customer.creator_grant", "customer.revoke"} <= {e["action"] for e in events}
        assert all(e["request_id"] for e in events)
        assert any(e["request_id"] == "cti14-open-tagged" and e["decision"] == "allow" for e in events)
        assert any(e["request_id"] == "cti14-missing-revoke" and e["decision"] == "deny"
                   and e["action"] == "customer.revoke" for e in events)
        assert any(e["action"] == "customer.open" and e["decision"] == "deny"
                   and e["customer_id"] is None for e in events)
        assert any(e["request_id"] == "cti14-oversized-open" and e["decision"] == "deny"
                   and e["action"] == "customer.open" and e["customer_id"] is None for e in events)
        for request_id, action in [("cti14-broken-grant", "customer.grant"),
                                   ("cti14-broken-revoke", "customer.revoke")]:
            assert any(e["request_id"] == request_id and e["decision"] == "deny"
                       and e["action"] == action and e["customer_id"] is None for e in events)
        assert all(e["customer_id"] is None or len(e["customer_id"]) <= 64 for e in events)
        assert any("request_id=cti14-oversized-open" in message and "status=404" in message
                   for message in log_messages)
        assert "ai_service" not in sys.modules
        assert hashlib.sha256(provider_path.read_bytes()).hexdigest() == provider_hash
        for legacy_file in Path("data").glob("*.db"):
            assert b"private fixture" not in legacy_file.read_bytes()
        Path("scenario.json").write_text(json.dumps({"a": a, "b": b}))
    restarted = subprocess.run([sys.executable, __file__, "--reopen"], cwd=Path.cwd(), capture_output=True, text=True, timeout=30)
    assert restarted.returncode == 0, restarted.stderr
    print(restarted.stdout.strip())
    print("Real upstream login/session/logout, customer isolation, admin boundaries, revocation, no external sockets: PASS")


class RegistryHTTPTests(unittest.TestCase):
    def exercise(self, overlay=None):
        with tempfile.TemporaryDirectory() as folder:
            backend = Path(folder) / "backend"
            backend.mkdir()
            files = ["auth_service.py", "deployment_config.py", "login_throttle.py", "workforce_auth.py", "main.py",
                     "customer_registry.py", "customer_registry_routes.py", Path(__file__).name]
            for name in files:
                shutil.copyfile(Path(__file__).with_name(name), backend / name)
            if overlay:
                for name in ["deployment_config.py", "deployment_routes.py"]:
                    shutil.copyfile(Path(overlay) / name, backend / name)
            env = dict(os.environ, MANTIS_MODE="server", MANTIS_SECRET_KEY=secrets.token_hex(32),
                       MANTIS_ADMIN_PASSWORD=secrets.token_urlsafe(24), CTI14_FIXTURE_PASSWORD=secrets.token_urlsafe(24))
            env["MANTIS_ADMIN_PASSWORD"] = env["CTI14_FIXTURE_PASSWORD"]
            (Path(folder) / ".env").write_text("MANTIS_MODE=server\n")
            result = subprocess.run([sys.executable, str(backend / Path(__file__).name), "--scenario"],
                                    cwd=backend, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            print(result.stdout.strip())
            self.assertEqual({p.name for p in (backend / "data").glob("*.db")}, {"users.db", "mantis_ai.db"})
            self.assertTrue((backend / "customer_private/registry.db").exists())

    def test_real_workforce_sessions_and_profile_roundtrip(self):
        self.exercise()

    @unittest.skipUnless(os.environ.get("CTI14_PR2_FIXTURE_DIR"), "PR 2 overlay not configured")
    def test_composition_with_pr2_deployment_policy(self):
        self.exercise(os.environ["CTI14_PR2_FIXTURE_DIR"])


if __name__ == "__main__":
    if "--scenario" in sys.argv or "--reopen" in sys.argv:
        scenario("--reopen" in sys.argv)
    else:
        unittest.main()
