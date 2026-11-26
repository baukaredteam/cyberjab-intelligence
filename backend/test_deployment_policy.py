"""Deployment policy contracts, using disposable configuration only."""
import os
import unittest
import tempfile
import shutil
import subprocess
import sys
import json
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from unittest.mock import patch

import deployment_config as config


class DeploymentAPITests(unittest.TestCase):
    def test_existing_openapi_operation_identity_is_preserved(self):
        with self.client({"id": "fixture", "role": "admin"}) as client:
            schema = client.get("/openapi.json").json()
        operation = schema["paths"]["/api/config/deployment/mode"]["post"]
        self.assertEqual(operation["operationId"], "set_deployment_mode_endpoint_api_config_deployment_mode_post")

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / ".env"
        self.path.write_text("MANTIS_MODE=server\nOTHER=fixture\n")
        self.path_patch = patch.object(config, "ENV_PATH", str(self.path))
        self.path_patch.start()

    def tearDown(self):
        self.path_patch.stop()
        self.folder.cleanup()

    def client(self, user):
        from deployment_routes import build_router, audit_deployment_policy
        def identity():
            if user is None:
                raise HTTPException(status_code=401, detail="Authentication required")
            return user
        app = FastAPI()
        app.middleware("http")(audit_deployment_policy)
        app.include_router(build_router(identity))
        return TestClient(app)

    def test_decisions_are_audited_without_request_contents(self):
        for user, mode, status in [(None, "server", 401), ({"id": "fixture", "role": "analyst"}, "server", 403),
                                   ({"id": "fixture", "role": "admin"}, "", 422),
                                   ({"id": "fixture", "role": "admin"}, "workstation", 400),
                                   ({"id": "fixture", "role": "admin"}, "server", 200)]:
            with self.subTest(status=status), patch.dict(os.environ, {"MANTIS_MODE": "server"}), self.client(user) as client:
                with self.assertLogs("mantis.deployment", level="INFO") as captured:
                    response = client.post("/api/config/deployment/mode", json={"mode": mode})
                self.assertEqual(response.status_code, status)
                record = captured.records[-1]
                self.assertEqual(record.decision_status, status)
                self.assertEqual(record.effective_mode, "server")
                self.assertEqual(record.configured_mode, "server")
                emitted = json.loads(record.getMessage().split("Deployment policy decision ", 1)[1])
                self.assertEqual(emitted, {"actor": None if user is None else "fixture", "effective_mode": "server", "configured_mode": "server", "decision_status": status})
                self.assertIn('"decision_status": ' + str(status), captured.output[-1])

    def test_missing_session_is_rejected(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), self.client(None) as client:
            before = self.path.read_bytes()
            self.assertEqual(client.post("/api/config/deployment/mode", json={"mode": "server"}).status_code, 401)
            self.assertEqual(self.path.read_bytes(), before)

    def test_admin_can_confirm_server_without_writing(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), self.client({"role": "admin"}) as client:
            before = self.path.read_bytes()
            response = client.post("/api/config/deployment/mode", json={"mode": "team"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["mode"], "server")
            self.assertTrue(response.json()["is_server"])
            self.assertEqual(self.path.read_bytes(), before)

    def test_server_policy_cannot_be_changed_through_web(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), self.client({"role": "admin"}) as client:
            before = self.path.read_bytes()
            self.assertEqual(client.post("/api/config/deployment/mode", json={"mode": "workstation"}).status_code, 400)
            self.assertEqual(config.get_deployment_mode(), "server")
            self.assertEqual(self.path.read_bytes(), before)

    def test_invalid_schema_never_writes(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), self.client({"role": "admin"}) as client:
            before = self.path.read_bytes()
            for value in ["unsupported-mode", "", None, 12]:
                with self.subTest(value=value):
                    self.assertEqual(client.post("/api/config/deployment/mode", json={"mode": value}).status_code, 422)
                    self.assertEqual(self.path.read_bytes(), before)

    def test_workstation_stays_usable_and_transition_requires_restart(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}), self.client({"role": "admin"}) as client:
            self.assertEqual(client.post("/api/config/deployment/mode", json={"mode": "workstation"}).status_code, 200)
            self.assertEqual(client.post("/api/config/deployment/mode", json={"mode": "server"}).status_code, 409)
            self.assertEqual(config.get_deployment_mode(), "workstation")

    def test_server_configuration_requires_an_administrator(self):
        from deployment_routes import build_router
        app = FastAPI()
        app.include_router(build_router(lambda: {"id": "fixture", "role": "analyst"}))
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(app) as client:
            response = client.post("/api/config/deployment/mode", json={"mode": "server"})
        self.assertEqual(response.status_code, 403)


class ModeValidationTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix" and shutil.which("setfacl"), "POSIX default ACL fixture requires setfacl")
    def test_parent_default_acl_does_not_expand_saved_file_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["setfacl", "-m", "d:u:65534:r--", folder], check=True, capture_output=True)
            path = Path(folder) / ".env"
            path.write_text("MANTIS_MODE=workstation\n")
            subprocess.run(["setfacl", "-b", str(path)], check=True, capture_output=True)
            path.chmod(0o640)
            with patch.object(config, "ENV_PATH", str(path)), patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
                config.set_deployment_mode("server")
            self.assertNotIn("system.posix_acl_access", os.listxattr(path))
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_competing_writer_cannot_change_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("MANTIS_MODE=workstation\nOTHER=fixture\n")
            with open(str(path) + ".lock", "w+b") as lock:
                lock.write(b"0")
                lock.flush()
                lock.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    with patch.object(config, "ENV_PATH", str(path)), patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
                        with self.assertRaises(OSError):
                            config.set_deployment_mode("server")
                        self.assertEqual(config.get_deployment_mode(), "workstation")
                        self.assertEqual(path.read_text(), "MANTIS_MODE=workstation\nOTHER=fixture\n")
                finally:
                    if os.name == "nt":
                        lock.seek(0)
                        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    @unittest.skipUnless(os.name == "nt", "Windows DACL contract")
    def test_existing_protected_dacl_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("MANTIS_MODE=workstation\nOTHER=fixture\n")
            env = dict(os.environ, CTI13_ACL_FIXTURE=str(path))
            inspect_acl = "$a=Get-Acl -LiteralPath $env:CTI13_ACL_FIXTURE; $a.Owner; $a.Group; $a.AreAccessRulesProtected; $a.AccessToString"
            protect = "$p=$env:CTI13_ACL_FIXTURE; $a=Get-Acl -LiteralPath $p; $a.SetAccessRuleProtection($true,$true); Set-Acl -LiteralPath $p -AclObject $a; " + inspect_acl
            before = subprocess.run(["powershell", "-NoProfile", "-Command", protect], env=env, capture_output=True)
            self.assertEqual(before.returncode, 0, before.stderr)
            with patch.object(config, "ENV_PATH", str(path)), patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
                config.set_deployment_mode("server")
            after = subprocess.run(["powershell", "-NoProfile", "-Command", inspect_acl], env=env, capture_output=True)
            self.assertEqual(after.returncode, 0, after.stderr)
            self.assertEqual(after.stdout.strip(), before.stdout.strip())

    def test_explicit_invalid_startup_mode_has_no_workstation_fallback(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "unsupported-mode"}):
            with self.assertRaises(ValueError):
                config.get_deployment_mode()

    def test_local_configuration_survives_new_process_in_both_modes(self):
        with tempfile.TemporaryDirectory() as folder:
            backend = Path(folder) / "backend"
            backend.mkdir()
            shutil.copyfile(config.__file__, backend / "deployment_config.py")
            path = Path(folder) / ".env"
            path.write_text("OTHER=fixture\n MANTIS_MODE = workstation\nMANTIS_MODE=workstation\n")
            env = dict(os.environ)
            env.pop("MANTIS_MODE", None)
            for mode in ["server", "workstation"]:
                command = "import deployment_config as c; c.set_deployment_mode(__import__('sys').argv[1]); print(c.get_deployment_mode())"
                saved = subprocess.run([sys.executable, "-c", command, mode], cwd=backend, env=env, capture_output=True, text=True)
                self.assertEqual(saved.returncode, 0, saved.stderr)
                restarted = subprocess.run([sys.executable, "-c", "import deployment_config as c; print(c.get_deployment_mode())"], cwd=backend, env=env, capture_output=True, text=True)
                self.assertEqual(restarted.returncode, 0, restarted.stderr)
                self.assertEqual(restarted.stdout.strip(), mode)
                self.assertEqual(path.read_text(), f"OTHER=fixture\nMANTIS_MODE={mode}\n")

    def test_read_failure_does_not_replace_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.mkdir()
            with patch.object(config, "ENV_PATH", str(path)), patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
                with self.assertRaises(OSError):
                    config.set_deployment_mode("server")
                self.assertEqual(config.get_deployment_mode(), "workstation")
                self.assertTrue(path.is_dir())

    def test_failed_persistence_does_not_change_active_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("MANTIS_MODE=workstation\nOTHER=fixture\n")
            with patch.object(config, "ENV_PATH", str(path)), patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
                with patch("os.replace", side_effect=OSError("fixture disk failure")):
                    with self.assertRaises(OSError):
                        config.set_deployment_mode("server")
                self.assertEqual(config.get_deployment_mode(), "workstation")
                self.assertEqual(path.read_text(), "MANTIS_MODE=workstation\nOTHER=fixture\n")

    def test_invalid_setting_leaves_configuration_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("MANTIS_MODE=server\nOTHER=fixture\n")
            before = path.read_bytes()
            with patch.object(config, "ENV_PATH", str(path)), patch.dict(os.environ, {"MANTIS_MODE": "server"}):
                with self.assertRaises(ValueError):
                    config.set_deployment_mode("unsupported-mode")
                self.assertEqual(config.get_deployment_mode(), "server")
                self.assertEqual(path.read_bytes(), before)

    def test_supported_modes_share_one_canonical_contract(self):
        for value, expected in [("workstation", "workstation"), ("server", "server"),
                                ("team", "server"), ("team_server", "server"),
                                ("headless", "server"), (" SERVER ", "server")]:
            with self.subTest(value=value):
                self.assertEqual(config.normalize_deployment_mode(value), expected)


if __name__ == "__main__":
    unittest.main()
