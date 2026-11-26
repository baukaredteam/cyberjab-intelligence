"""Synthetic Customer Registry contracts, independent of live integrations."""
import os
from pathlib import Path
import stat
import tempfile
import unittest
import sqlite3
from contextlib import closing
from uuid import uuid4

from customer_registry import CustomerRegistry, RegistryError


class CustomerRegistryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "customers.db"
        self.users = {name: {"id": name, "role": role, "is_active": 1}
                      for name, role in [("admin", "admin"), ("alpha", "analyst"),
                                         ("bravo", "analyst"), ("unassigned", "analyst")]}
        self.registry = CustomerRegistry(self.path, self.users.get)

    def tearDown(self):
        self.folder.cleanup()

    def test_explicit_creation_permission_and_creator_grant_survive_restart(self):
        with self.assertRaises(RegistryError) as denied:
            self.registry.create("admin", "Synthetic A", "fixture")
        self.assertEqual(denied.exception.status, 403)
        self.registry.set_create_permission("admin", "alpha", True)
        profile = self.registry.create("alpha", "Synthetic A", "fixture")
        restarted = CustomerRegistry(self.path, self.users.get)
        self.assertEqual(restarted.open("alpha", profile["id"]), profile)
        self.assertEqual(restarted.list("alpha")["total"], 1)
        self.assertEqual(restarted.list("admin")["total"], 0)

    def profiles(self):
        for user in ["alpha", "bravo"]:
            self.registry.set_create_permission("admin", user, True)
        return (self.registry.create("alpha", "Synthetic A", "private fixture A"),
                self.registry.create("bravo", "Synthetic B", "private fixture B"))

    def test_two_customers_are_filtered_before_counts_and_pages(self):
        a, b = self.profiles()
        self.assertEqual(self.registry.list("alpha", 1, 0)["items"][0]["id"], a["id"])
        self.assertEqual(self.registry.list("alpha", 1, 1), {"items": [], "total": 1})
        self.assertEqual(self.registry.list("bravo")["items"][0]["id"], b["id"])
        self.assertEqual(self.registry.list("unassigned"), {"items": [], "total": 0})
        for user, customer in [("alpha", b["id"]), ("bravo", a["id"]), ("admin", a["id"]), ("alpha", str(uuid4()))]:
            with self.subTest(user=user, customer=customer), self.assertRaises(RegistryError) as error:
                self.registry.open(user, customer)
            self.assertEqual((error.exception.status, error.exception.detail), (404, "Customer not found"))

    def test_admin_can_assign_others_but_not_itself_and_revocation_is_immediate(self):
        a, _ = self.profiles()
        with self.assertRaises(RegistryError) as error:
            self.registry.set_grant("admin", a["id"], "admin", True)
        self.assertEqual(error.exception.status, 403)
        self.registry.set_grant("admin", a["id"], "bravo", True)
        self.registry.set_grant("admin", a["id"], "bravo", True)
        self.assertEqual(self.registry.open("bravo", a["id"])["id"], a["id"])
        self.registry.set_grant("admin", a["id"], "bravo", False)
        with self.assertRaises(RegistryError) as revoked:
            self.registry.open("bravo", a["id"])
        self.assertEqual(revoked.exception.status, 404)
        self.registry.set_grant("admin", a["id"], "bravo", True)
        grants = self.registry.administration("admin")["grants"]
        matching = [g for g in grants if g["customer_id"] == a["id"] and g["user_id"] == "bravo"]
        self.assertEqual(len(matching), 2)
        self.assertEqual(sum(g["revoked_at"] is None for g in matching), 1)

    def test_audit_is_content_free_append_only_and_create_is_atomic(self):
        a, _ = self.profiles()
        events = self.registry.audit_events("admin")
        related = [e for e in events if e["customer_id"] == a["id"]]
        self.assertEqual({e["action"] for e in related}, {"customer.create", "customer.creator_grant"})
        self.assertNotIn("private fixture", str(events))
        self.assertNotIn("Synthetic A", str(events))
        with closing(sqlite3.connect(self.path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM audit")
            db.execute("CREATE TRIGGER fixture_audit_failure BEFORE INSERT ON audit BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.registry.create("alpha", "Synthetic rollback", "fixture")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER fixture_audit_failure")
        self.assertEqual(self.registry.list("alpha")["total"], 1)

    def test_request_id_is_recorded_on_allow_and_deny_and_returned_by_api(self):
        self.registry.set_create_permission("admin", "alpha", True, request_id="req-permission")
        a = self.registry.create("alpha", "Synthetic A", request_id="req-create")
        related = [e for e in self.registry.audit_events("admin", request_id="req-read")
                   if e["customer_id"] == a["id"]]
        self.assertEqual({e["request_id"] for e in related}, {"req-create"})
        with self.assertRaises(RegistryError):
            self.registry.open("alpha", str(uuid4()), request_id="req-deny")
        denied = [e for e in self.registry.audit_events("admin") if e["request_id"] == "req-deny"]
        self.assertEqual([(e["action"], e["decision"]) for e in denied], [("customer.open", "deny")])

    def test_invalid_customer_id_gets_the_same_404_and_a_deny_event(self):
        with self.assertRaises(RegistryError) as error:
            self.registry.open("alpha", "not-a-uuid", request_id="req-invalid")
        self.assertEqual((error.exception.status, error.exception.detail), (404, "Customer not found"))
        denied = [e for e in self.registry.audit_events("admin") if e["request_id"] == "req-invalid"]
        self.assertEqual([(e["action"], e["decision"], e["customer_id"]) for e in denied],
                         [("customer.open", "deny", None)])

    def test_oversized_customer_id_is_denied_and_audited_without_the_raw_value(self):
        oversized = "x" * 4000
        with self.assertRaises(RegistryError) as error:
            self.registry.open("alpha", oversized, request_id="req-oversized-open")
        self.assertEqual((error.exception.status, error.exception.detail), (404, "Customer not found"))
        with self.assertRaises(RegistryError) as error:
            self.registry.set_grant("admin", oversized, "bravo", True, request_id="req-oversized-grant")
        self.assertEqual((error.exception.status, error.exception.detail), (404, "Customer not found"))
        denied = {e["request_id"]: e for e in self.registry.audit_events("admin")
                  if e["request_id"] in {"req-oversized-open", "req-oversized-grant"}}
        self.assertEqual(set(denied), {"req-oversized-open", "req-oversized-grant"})
        for event in denied.values():
            self.assertEqual(event["decision"], "deny")
            self.assertIsNone(event["customer_id"])

    def test_new_audit_schema_rejects_oversized_customer_id(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO audit(id,actor_id,action,customer_id,decision,timestamp) "
                           "VALUES('oversized','admin','customer.open',?,'deny','t')", ("x" * 65,))

    def test_revoking_an_absent_grant_is_denied_without_a_false_allow(self):
        a, _ = self.profiles()
        with self.assertRaises(RegistryError) as error:
            self.registry.set_grant("admin", a["id"], "unassigned", False, request_id="req-revoke")
        self.assertEqual((error.exception.status, error.exception.detail), (404, "Active grant not found"))
        events = [e for e in self.registry.audit_events("admin") if e["request_id"] == "req-revoke"]
        self.assertEqual([(e["action"], e["decision"]) for e in events], [("customer.revoke", "deny")])

    def test_existing_v1_audit_is_upgraded_with_request_id(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "old.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, actor_id TEXT NOT NULL, action TEXT NOT NULL, customer_id TEXT, target_user_id TEXT, decision TEXT NOT NULL, timestamp TEXT NOT NULL)")
            db.execute("CREATE TRIGGER immutable_audit_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'Audit is append-only'); END")
            db.execute("INSERT INTO audit(id,actor_id,action,decision,timestamp) VALUES('old','admin','customer.open','deny','t')")
            db.execute("PRAGMA user_version=1")
        registry = CustomerRegistry(path, self.users.get)
        with registry.connect() as db:
            registry.audit(db, "admin", "customer.open", "x" * 4000, "deny", request_id="req-old")
        with closing(sqlite3.connect(path)) as db:
            self.assertIn("request_id", {row[1] for row in db.execute("PRAGMA table_info(audit)")})
            self.assertIsNone(db.execute("SELECT request_id FROM audit WHERE id='old'").fetchone()[0])
            self.assertIsNone(db.execute("SELECT customer_id FROM audit WHERE request_id='req-old'").fetchone()[0])

    @unittest.skipUnless(os.name == "posix", "POSIX permission bits only")
    def test_private_storage_permissions_are_restricted(self):
        private = Path(self.folder.name) / "private"
        private.mkdir()
        private.chmod(0o755)
        registry = CustomerRegistry(private / "registry.db", self.users.get)
        self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o700)
        with registry.connect() as db:
            db.execute("SELECT 1")
            self.assertTrue(Path(str(registry.path) + "-wal").exists())
            for suffix in ("", "-wal", "-shm"):
                path = Path(str(registry.path) + suffix)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, suffix)

    def test_schema_version_and_inactive_identities_fail_closed(self):
        self.registry.set_create_permission("admin", "alpha", True)
        self.users["alpha"]["is_active"] = 0
        with self.assertRaises(RegistryError) as error:
            self.registry.create("alpha", "Synthetic", "fixture")
        self.assertEqual(error.exception.status, 401)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaises(RuntimeError):
            CustomerRegistry(self.path, self.users.get)


if __name__ == "__main__":
    unittest.main()
