"""Synthetic Customer Registry contracts, independent of live integrations."""
from pathlib import Path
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
