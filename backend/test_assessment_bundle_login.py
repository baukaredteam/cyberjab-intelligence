"""Ordinary upstream login and real workforce resolver in a disposable harness.

Auth handlers are compiled unchanged from main.py by the existing auth harness;
this is not a full main.py startup test.
"""
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest


def scenario():
    import ipaddress
    import socket
    from unittest.mock import patch
    from fastapi import Depends
    from fastapi.testclient import TestClient
    import auth_service
    from customer_registry import CustomerRegistry
    from shared_intel import SharedIntel
    from shared_intel_routes import build_router
    from test_customer_registry_http import app_for
    from workforce_auth import get_current_user

    registry = CustomerRegistry(Path("customer_private/registry.db"), auth_service.get_user_by_id)
    store = SharedIntel(Path("shared/intel.db"), fixture_dir=Path("fixtures"))
    store.import_run("admin", "FIXTURE", {"fixture": "threat-minimal"})
    eid = store.list_evidence("admin")["items"][0]["id"]
    cid = store.get_evidence("admin", eid)["claims"][0]["id"]
    def review(kind, target):
        store.review_subject("synthetic-reviewer", {"subject_type": kind, "subject_id": target,
                             "decision": "ACCEPT", "reason_code": None, "note": None})
    review("CLAIM", cid)
    app = app_for(registry)
    def admin(user=Depends(get_current_user)):
        return user
    app.include_router(build_router(get_current_user, admin, store=store))
    url = "/api/mssp/intel/assessment-bundles"
    original_connect = socket.socket.connect
    def loopback_only(sock, address):
        if isinstance(address, tuple) and ipaddress.ip_address(address[0]).is_loopback:
            return original_connect(sock, address)
        raise AssertionError("external socket forbidden")
    with patch("socket.socket.connect", new=loopback_only), \
         patch("socket.getaddrinfo", side_effect=AssertionError("external DNS forbidden")), \
         TestClient(app) as client:
        assert client.get(url, params={"claim_id": cid}).status_code == 401
        response = client.post("/api/auth/login", json={"username": "admin", "password": os.environ["MANTIS_ADMIN_PASSWORD"]})
        assert response.status_code == 200
        assert client.get("/api/auth/me").status_code == 200
        first = client.get(url, params={"claim_id": cid})
        assert first.status_code == 200 and first.json()["items"][0]["assessment_state"] == "UNRATED"
        rating, _ = store.create_assessment("synthetic-author", {
            "claim_id": cid, "evidence_record_id": None, "source_reliability": "B",
            "information_credibility": "3", "analyst_confidence": "MODERATE",
            "rationale": "synthetic analytical basis", "supersedes_id": None})
        assert client.get(url, params={"claim_id": cid}).json()["items"][0]["assessment"] is None
        review("ADMIRALTY", rating["id"])
        rated = client.get(url, params={"claim_id": cid})
        assert rated.json()["items"][0]["assessment_state"] == "RATED"
        repeat = client.get(url, params={"claim_id": cid})
        assert rated.json()["digest"] == repeat.json()["digest"]
        assert rated.headers["cache-control"] == "no-store" and rated.headers["x-request-id"]
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get(url, params={"claim_id": cid}).status_code == 401
    print("Ordinary login -> UNRATED -> proposed/null -> RATED -> stable digest -> logout/401: PASS")


class BundleLoginTests(unittest.TestCase):
    def test_real_login_session_and_logout(self):
        source = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            backend = Path(folder) / "backend"
            backend.mkdir()
            for name in ("auth_service.py", "deployment_config.py", "login_throttle.py", "workforce_auth.py",
                         "main.py", "customer_registry.py", "customer_registry_routes.py",
                         "test_customer_registry_http.py", "shared_intel.py", "shared_intel_routes.py",
                         "threadlinqs_client.py", Path(__file__).name):
                shutil.copyfile(source / name, backend / name)
            shutil.copytree(source / "test_data/threadlinqs", backend / "fixtures")
            env = dict(os.environ, MANTIS_MODE="server", MANTIS_SECRET_KEY=secrets.token_hex(32),
                       MANTIS_ADMIN_PASSWORD=secrets.token_urlsafe(24))
            (Path(folder) / ".env").write_text("MANTIS_MODE=server\n")
            result = subprocess.run([sys.executable, "-W", "ignore::ResourceWarning",
                                     str(backend / Path(__file__).name), "--scenario"],
                                    cwd=backend, env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            print(result.stdout.strip())


if __name__ == "__main__":
    if "--scenario" in sys.argv:
        scenario()
    else:
        unittest.main()
