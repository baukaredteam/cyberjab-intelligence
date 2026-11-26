"""ASGI smoke against the real backend/main.py in a disposable source copy.

The scenario imports the application module itself instead of re-composing
routes. It enters no lifespan, starts no background updates, and rejects
non-loopback sockets and DNS.
"""
import contextlib
import io
import ipaddress
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

EXPECTED_ROUTES = {
    "/api/mssp/registry/context",
    "/api/mssp/customers",
    "/api/mssp/customers/{customer_id}",
    "/api/mssp/admin/create-permissions/{user_id}",
    "/api/mssp/admin/customers",
    "/api/mssp/admin/customers/{customer_id}/grants/{user_id}",
    "/api/mssp/admin/audit",
}


def all_paths(routes):
    paths = set()
    for route in routes:
        path = getattr(route, "path", None)
        if path:
            paths.add(path)
        nested = getattr(route, "original_router", None)
        if nested is not None:
            paths |= all_paths(nested.routes)
    return paths


def scenario():
    from unittest.mock import patch
    original_connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and ipaddress.ip_address(address[0]).is_loopback:
            return original_connect(sock, address)
        raise AssertionError("External sockets forbidden")

    socket.socket.connect = local_only
    socket.getaddrinfo = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("External DNS forbidden"))

    with contextlib.redirect_stdout(io.StringIO()):
        import main
        import auth_service
        from fastapi.testclient import TestClient

    assert main._background_updates_started is False
    assert threading.active_count() == 1, threading.enumerate()
    missing = EXPECTED_ROUTES - all_paths(main.app.routes)
    assert not missing, missing

    password = os.environ["CTI14_MAIN_PASSWORD"]
    for name in ("alpha", "bravo"):
        if not auth_service.get_user_by_username(name):
            auth_service.create_user(name, password)
    ids = {name: auth_service.get_user_by_username(name)["id"] for name in ("admin", "alpha", "bravo")}
    client = TestClient(main.app)

    def login(name):
        response = client.post("/api/auth/login", json={"username": name, "password": password})
        assert response.status_code == 200, response.text
        return {"Authorization": "Bearer " + response.json()["token"]}

    anonymous = client.get("/api/mssp/customers")
    assert anonymous.status_code == 401
    assert anonymous.headers["cache-control"] == "no-store"
    assert anonymous.headers["x-request-id"]

    alpha = login("alpha")
    contexts = client.get("/api/mssp/registry/context", headers=alpha)
    assert contexts.status_code == 200
    assert contexts.json() == {"user_id": ids["alpha"], "can_create": False, "can_administer": False}

    admin = login("admin")
    assert client.put("/api/mssp/admin/create-permissions/" + ids["alpha"], headers=admin,
                      json={"enabled": True}).status_code == 200
    created = client.post("/api/mssp/customers", headers=alpha,
                          json={"display_name": "Synthetic main.py smoke"})
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "no-store"
    customer = created.json()["id"]
    assert created.headers["location"].endswith(customer)

    opened = client.get("/api/mssp/customers/" + customer,
                        headers={**alpha, "X-Request-ID": "cti14-main-open"})
    assert opened.status_code == 200
    assert opened.headers["x-request-id"] == "cti14-main-open"
    denied = client.get("/api/mssp/customers/" + customer, headers=admin)
    invalid = client.get("/api/mssp/customers/not-a-uuid", headers=alpha)
    oversized = client.get("/api/mssp/customers/" + "x" * 4000,
                           headers={**alpha, "X-Request-ID": "cti14-main-oversized"})
    assert denied.status_code == invalid.status_code == oversized.status_code == 404
    assert denied.json() == invalid.json() == oversized.json() == {"detail": "Customer not found"}
    assert invalid.headers["cache-control"] == "no-store"

    broken_grant = "/api/mssp/admin/customers/not-a-uuid/grants/" + ids["bravo"]
    broken_put = client.put(broken_grant, headers={**admin, "X-Request-ID": "cti14-main-broken-grant"})
    broken_delete = client.delete(broken_grant, headers={**admin, "X-Request-ID": "cti14-main-broken-revoke"})
    assert broken_put.status_code == broken_delete.status_code == 404
    assert broken_put.json() == broken_delete.json() == {"detail": "Customer not found"}

    missing_revoke = client.delete(
        "/api/mssp/admin/customers/%s/grants/%s" % (customer, ids["bravo"]),
        headers={**admin, "X-Request-ID": "cti14-main-revoke"})
    assert missing_revoke.status_code == 404
    assert missing_revoke.json() == {"detail": "Active grant not found"}

    events = client.get("/api/mssp/admin/audit", headers=admin).json()
    assert all(event["request_id"] for event in events)
    assert any(event["action"] == "customer.open" and event["decision"] == "allow"
               and event["request_id"] == "cti14-main-open" for event in events)
    assert any(event["action"] == "customer.open" and event["decision"] == "deny"
               and event["customer_id"] is None for event in events)
    assert any(event["action"] == "customer.open" and event["decision"] == "deny"
               and event["request_id"] == "cti14-main-oversized"
               and event["customer_id"] is None for event in events)
    for request_id, action in [("cti14-main-broken-grant", "customer.grant"),
                               ("cti14-main-broken-revoke", "customer.revoke")]:
        assert any(event["action"] == action and event["decision"] == "deny"
                   and event["request_id"] == request_id
                   and event["customer_id"] is None for event in events)
    assert all(event["customer_id"] is None or len(event["customer_id"]) <= 64
               for event in events)
    assert any(event["action"] == "customer.revoke" and event["decision"] == "deny"
               and event["request_id"] == "cti14-main-revoke" for event in events)

    with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
        blocked = client.get("/api/mssp/registry/context", headers=admin)
        assert blocked.status_code == 403
        assert blocked.json() == {"detail": "Customer Registry requires Team Server mode"}
        assert blocked.headers["cache-control"] == "no-store"
        assert client.get("/api/mssp/customers").status_code == 403

    client.close()
    print("Real main.py ASGI wiring, no-store, request_id audit and workstation block: PASS")


class RealMainASGITests(unittest.TestCase):
    def test_real_main_asgi_smoke(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            backend = Path(folder) / "backend"
            backend.mkdir()
            source = Path(__file__).resolve().parent
            for path in source.rglob("*.py"):
                if "__pycache__" in path.parts:
                    continue
                target = backend / path.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
            password = secrets.token_urlsafe(24)
            env = dict(os.environ, MANTIS_MODE="server", MANTIS_OPENDIR_WATCH="0",
                       MANTIS_SECRET_KEY=secrets.token_hex(32),
                       MANTIS_ADMIN_PASSWORD=password, CTI14_MAIN_PASSWORD=password,
                       PYTHONDONTWRITEBYTECODE="1")
            result = subprocess.run(
                [sys.executable, str(backend / Path(__file__).name), "--scenario"],
                cwd=backend, env=env, capture_output=True, text=True, timeout=240)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            print(result.stdout.strip())


if __name__ == "__main__":
    if "--scenario" in sys.argv:
        scenario()
    else:
        unittest.main()
