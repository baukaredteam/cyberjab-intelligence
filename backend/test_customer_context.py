"""Synthetic M2 context-store contracts. No providers, sockets or live QRadar."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from customer_registry import CustomerRegistry, RegistryError
from customer_context import CustomerContext, ContextError


USERS = {
    "admin": {"id": "admin", "username": "admin", "role": "admin", "is_active": 1},
    "admin2": {"id": "admin2", "username": "admin2", "role": "admin", "is_active": 1},
    "analyst_a": {"id": "analyst_a", "username": "analyst_a", "role": "analyst", "is_active": 1},
    "analyst_b": {"id": "analyst_b", "username": "analyst_b", "role": "analyst", "is_active": 1},
    "verifier": {"id": "verifier", "username": "verifier", "role": "analyst", "is_active": 1},
    "unassigned": {"id": "unassigned", "username": "unassigned", "role": "analyst", "is_active": 1},
}


class ContextStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name) / "private"
        self.now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        self.registry = CustomerRegistry(self.root / "registry.db", USERS.get)
        self.context_path = self.root / "context.db"
        self.context = CustomerContext(self.context_path, USERS.get, self.registry.open,
                                       max_age_days=90, now=lambda: self.now)
        self.registry.set_create_permission("admin", "analyst_a", True)
        self.registry.set_create_permission("admin", "analyst_b", True)
        self.a = self.registry.create("analyst_a", "Synthetic A", "private fixture A")["id"]
        self.b = self.registry.create("analyst_b", "Synthetic B", "private fixture B")["id"]
        self.registry.set_grant("admin", self.a, "verifier", True)
        self.context.set_capability("admin", "analyst_a", "INVENTORY_MANAGE", True)
        self.context.set_capability("admin", "analyst_a", "INVENTORY_VERIFY", True)
        self.context.set_capability("admin", "verifier", "INVENTORY_VERIFY", True)

    def tearDown(self):
        self.folder.cleanup()

    def dictionary(self):
        one = self.context.create_instance("admin", "Synthetic Console 1", "EU managed console", "7.5")
        two = self.context.create_instance("admin", "Synthetic Console 2", "retired lab")
        domain = self.context.create_domain("admin", one["id"], "Events", "primary", 30)
        spare = self.context.create_domain("admin", one["id"], "Flows", "", None)
        other_domain = self.context.create_domain("admin", two["id"], "Events", "", 7)
        log_source = self.context.create_log_source("admin", one["id"], "Windows Security", "Microsoft Windows Security Event Log", "7.5", "Microsoft", "Windows")
        other_log_source = self.context.create_log_source("admin", two["id"], "Linux Audit", "Linux Audit", None, "Linux", "Audit")
        category = self.context.create_event_category("admin", one["id"], "auth", "Authentication", None)
        prop = self.context.create_custom_property("admin", one["id"], "ProcessImage", "analyst note")
        return {"one": one, "two": two, "domain": domain, "spare": spare,
                "other_domain": other_domain, "log_source": log_source,
                "other_log_source": other_log_source, "category": category, "prop": prop}

    def payload(self, values, source_note="manual console walkthrough, synthetic fixture"):
        return {
            "source_note": source_note,
            "bindings": [{"instance_id": values["one"]["id"], "domain_id": values["domain"]["id"]}],
            "log_sources": [{"log_source_type_id": values["log_source"]["id"]}],
            "event_categories": [{"event_category_id": values["category"]["id"]}],
            "field_mappings": [
                {"instance_id": values["one"]["id"], "concept": "process_name",
                 "qradar_field": "ProcessImage", "field_kind": "CUSTOM_PROPERTY"},
                {"instance_id": values["one"]["id"], "concept": "user_name",
                 "qradar_field": "UserName", "field_kind": "EVENT_FIELD"},
            ],
            "telemetry": [
                {"instance_id": values["one"]["id"], "domain_id": values["domain"]["id"],
                 "log_source_type_id": values["log_source"]["id"], "event_category_id": values["category"]["id"],
                 "state": "PARTIAL", "retention_days": 30,
                 "observed_from": "2026-09-01", "observed_to": "2026-11-20",
                 "note": "process creation only; no command line on this DSM"},
            ],
        }

    def draft(self, values=None):
        values = values or self.dictionary()
        revision = self.context.create_inventory_revision("analyst_a", self.a, self.payload(values))
        return values, revision

    def verify(self, values, revision, actor="verifier", decision="VERIFIED", note="checked against console export"):
        return self.context.verify_inventory_revision(
            actor, self.a, revision["id"], decision, note,
            verified_mappings=[{"instance_id": values["one"]["id"], "concept": "process_name", "qradar_field": "ProcessImage"}],
            rejected_mappings=[{"instance_id": values["one"]["id"], "concept": "user_name", "qradar_field": "UserName",
                                "note": "field absent on this DSM"}],
        )

    def test_fresh_store_is_version_one_wal_and_reopens(self):
        with closing(sqlite3.connect(self.context_path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        instance = self.context.create_instance("admin", "Synthetic Console 1", "EU managed console")
        restarted = CustomerContext(self.context_path, USERS.get, self.registry.open,
                                    max_age_days=90, now=lambda: self.now)
        self.assertEqual([item["id"] for item in restarted.list_instances("analyst_a")["items"]], [instance["id"]])
        with restarted.connect() as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)

    def test_unknown_schema_version_fails_closed_without_schema_write(self):
        path = Path(self.folder.name) / "unknown" / "context.db"
        path.parent.mkdir()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE sentinel(value TEXT)")
            db.execute("INSERT INTO sentinel VALUES('keep')")
            db.execute("PRAGMA user_version=999")
        with closing(sqlite3.connect(path)) as db:
            before = db.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name").fetchall()
        with self.assertRaises(RuntimeError):
            CustomerContext(path, USERS.get, self.registry.open)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 999)
            self.assertEqual(db.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name").fetchall(), before)
            self.assertEqual(db.execute("SELECT * FROM sentinel").fetchall(), [("keep",)])

    def test_dictionary_is_admin_only_content_free_and_audited(self):
        with self.assertRaises(ContextError) as denied:
            self.context.create_instance("analyst_a", "Synthetic Console 1", "EU managed console")
        self.assertEqual((denied.exception.status, denied.exception.detail), (403, "Administrator role required"))
        values = self.dictionary()
        self.assertEqual(values["domain"]["retention_days"], 30)
        self.assertEqual({item["id"] for item in self.context.list_instances("analyst_a")["items"]},
                         {values["one"]["id"], values["two"]["id"]})
        with self.assertRaises(ContextError) as duplicate:
            self.context.create_instance("admin", "Synthetic Console 1", "duplicate label")
        self.assertEqual(duplicate.exception.status, 409)
        with self.assertRaises(ContextError) as duplicate_domain:
            self.context.create_domain("admin", values["one"]["id"], "Events")
        self.assertEqual(duplicate_domain.exception.status, 409)
        with self.assertRaises(ContextError) as analyst_update:
            self.context.update_log_source("analyst_a", values["one"]["id"], values["log_source"]["id"],
                                           {"status": "RETIRED"})
        self.assertEqual(analyst_update.exception.status, 403)
        for method, args in (
                ("update_log_source", (values["one"]["id"], values["log_source"]["id"])),
                ("update_event_category", (values["one"]["id"], values["category"]["id"])),
                ("update_custom_property", (values["one"]["id"], values["prop"]["id"]))):
            self.assertEqual(getattr(self.context, method)("admin", *args, {"status": "RETIRED"})["status"], "RETIRED")
        retired = self.context.update_instance("admin", values["one"]["id"], {"status": "RETIRED"})
        self.assertEqual(retired["status"], "RETIRED")
        events = self.context.audit_events("admin")
        self.assertTrue(any(e["action"] == "qradar.instance.create" and e["decision"] == "allow" for e in events["items"]))
        self.assertTrue(any(e["action"] == "qradar.instance.create" and e["decision"] == "deny" for e in events["items"]))
        with closing(sqlite3.connect(self.context_path)) as db:
            columns = {row[1] for table in ("instances", "domains", "log_source_types", "event_categories", "custom_properties")
                       for row in db.execute("PRAGMA table_info(" + table + ")")}
        self.assertFalse({c for c in columns if any(word in c.lower() for word in ("token", "password", "secret", "api_key"))})

    def test_inventory_draft_is_atomic_and_derives_draft_only(self):
        values = self.dictionary()
        before = len(self.context.list_inventory_revisions("analyst_a", self.a)["items"])
        bad = self.payload(values)
        bad["bindings"][0]["domain_id"] = values["other_domain"]["id"]
        with self.assertRaises(ContextError) as invalid:
            self.context.create_inventory_revision("analyst_a", self.a, bad)
        self.assertEqual(invalid.exception.status, 422)
        self.assertEqual(len(self.context.list_inventory_revisions("analyst_a", self.a)["items"]), before)
        with closing(sqlite3.connect(self.context_path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM inventory_revisions").fetchone()[0], before)
            for table in ("revision_bindings", "revision_log_sources", "revision_categories",
                          "revision_field_mappings", "revision_telemetry"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
        _, revision = self.draft(values)
        self.assertEqual(revision["status"], "DRAFT")
        inventory = self.context.get_inventory("analyst_a", self.a)
        self.assertEqual(inventory["state"], "DRAFT_ONLY")
        self.assertIsNone(inventory["verified_revision_id"])
        self.assertEqual(inventory["counts"], {"bindings": 1, "log_sources": 1, "field_mappings": 2,
                                               "verified_field_mappings": 0})

    def test_grant_and_capability_are_both_required(self):
        values = self.dictionary()
        with self.assertRaises(ContextError) as no_capability:
            self.context.create_inventory_revision("analyst_b", self.b, self.payload(values))
        self.assertEqual(no_capability.exception.status, 403)
        self.assertFalse([r for r in self.context.audit_events("admin")["items"]
                          if r["action"] == "inventory.revision.create" and r["decision"] == "allow"])
        with self.assertRaises(RegistryError) as foreign:
            self.context.get_inventory("analyst_a", self.b)
        with self.assertRaises(RegistryError) as missing:
            self.context.get_inventory("analyst_a", str(uuid4()))
        with self.assertRaises(RegistryError) as invalid:
            self.context.get_inventory("analyst_a", "not-a-uuid")
        self.assertEqual([(e.exception.status, e.exception.detail) for e in (foreign, missing, invalid)],
                         [(404, "Customer not found")] * 3)

    def test_self_verification_is_forbidden_and_a_second_verifier_verifies(self):
        values, revision = self.draft()
        with self.assertRaises(ContextError) as self_verify:
            self.verify(values, revision, actor="analyst_a")
        self.assertEqual(self_verify.exception.status, 403)
        verified = self.verify(values, revision)
        self.assertEqual(verified["status"], "VERIFIED")
        self.assertEqual(verified["verified_by"], "verifier")
        self.assertEqual(verified["mapping_counts"], {"verified": 1, "rejected": 1, "unverified": 0})
        inventory = self.context.get_inventory("analyst_a", self.a)
        self.assertEqual((inventory["state"], inventory["verified_revision_id"]), ("VERIFIED", revision["id"]))
        self.assertEqual(inventory["verified_age_days"], 0)
        self.assertEqual(inventory["counts"]["verified_field_mappings"], 1)
        with self.assertRaises(ContextError) as again:
            self.verify(values, revision)
        self.assertEqual(again.exception.status, 409)

    def test_verified_snapshot_rejects_direct_sql_mutation(self):
        values, revision = self.draft()
        self.verify(values, revision)
        children = {
            "revision_bindings": ("instance_name", "Synthetic Console 1", "revision_id=? AND domain_id=?",
                                  (revision["id"], values["domain"]["id"])),
            "revision_log_sources": ("dsm_name", "changed", "revision_id=? AND log_source_type_id=?",
                                     (revision["id"], values["log_source"]["id"])),
            "revision_categories": ("name", "changed", "revision_id=? AND event_category_id=?",
                                    (revision["id"], values["category"]["id"])),
            "revision_field_mappings": ("qradar_field", "changed", "revision_id=? AND concept=?",
                                        (revision["id"], "process_name")),
            "revision_telemetry": ("note", "changed", "revision_id=? AND log_source_type_id=?",
                                   (revision["id"], values["log_source"]["id"])),
        }
        with closing(sqlite3.connect(self.context_path)) as db, db:
            for table, (column, value, predicate, params) in children.items():
                with self.subTest(table=table), self.assertRaises(sqlite3.IntegrityError):
                    db.execute("UPDATE " + table + " SET " + column + "=? WHERE " + predicate, (value, *params))
                with self.subTest(table=table, action="delete"), self.assertRaises(sqlite3.IntegrityError):
                    db.execute("DELETE FROM " + table + " WHERE " + predicate, params)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE inventory_revisions SET source_note='rewritten' WHERE id=?", (revision["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO revision_bindings VALUES(?,?,?,?,?)",
                           (revision["id"], values["one"]["id"], "Name", values["spare"]["id"], "Flows"))
        snapshot = self.context.get_inventory_revision("analyst_a", self.a, revision["id"])
        self.assertEqual(snapshot["bindings"][0]["instance_name"], "Synthetic Console 1")

    def test_rejection_keeps_snapshot_readable_and_mappings_unverified(self):
        values, revision = self.draft()
        with self.assertRaises(ContextError) as self_reject:
            self.verify(values, revision, actor="analyst_a", decision="REJECTED", note="self reject")
        self.assertEqual(self_reject.exception.status, 403)
        rejected = self.verify(values, revision, decision="REJECTED", note="console export disagrees")
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(rejected["mapping_counts"], {"verified": 0, "rejected": 0, "unverified": 2})
        inventory = self.context.get_inventory("analyst_a", self.a)
        self.assertEqual((inventory["state"], inventory["verified_revision_id"]), ("NONE", None))
        self.assertEqual(self.context.get_inventory_revision("analyst_a", self.a, revision["id"])["status"], "REJECTED")
        with self.assertRaises(ContextError) as again:
            self.verify(values, revision)
        self.assertEqual(again.exception.status, 409)

    def test_child_rows_cannot_be_reparented(self):
        values = self.dictionary()
        empty_verified = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "empty verified"})
        self.context.verify_inventory_revision("verifier", self.a, empty_verified["id"], "VERIFIED", "empty verified")
        empty_draft = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "empty draft"})
        verified_with_binding = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "verified with binding",
                                  "bindings": [{"instance_id": values["one"]["id"], "domain_id": values["domain"]["id"]}],
                                  "log_sources": [{"log_source_type_id": values["log_source"]["id"]}]})
        self.context.verify_inventory_revision("verifier", self.a, verified_with_binding["id"],
                                               "VERIFIED", "verified with binding")
        telemetry_target = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "telemetry target",
                                  "bindings": [{"instance_id": values["one"]["id"], "domain_id": values["domain"]["id"]}],
                                  "log_sources": [{"log_source_type_id": values["log_source"]["id"]}]})
        binding_source = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "binding source",
                                  "bindings": [{"instance_id": values["one"]["id"], "domain_id": values["domain"]["id"]}]})
        content_source = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "content source",
                                  "log_sources": [{"log_source_type_id": values["log_source"]["id"]}],
                                  "event_categories": [{"event_category_id": values["category"]["id"]}],
                                  "field_mappings": [{"instance_id": values["one"]["id"], "concept": "process_name",
                                                      "qradar_field": "ProcessImage", "field_kind": "CUSTOM_PROPERTY"}]})
        telemetry_source = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "telemetry source",
                                  "bindings": [{"instance_id": values["one"]["id"], "domain_id": values["domain"]["id"]}],
                                  "log_sources": [{"log_source_type_id": values["log_source"]["id"]}],
                                  "telemetry": [{"instance_id": values["one"]["id"], "domain_id": values["domain"]["id"],
                                                 "log_source_type_id": values["log_source"]["id"], "state": "AVAILABLE"}]})

        moves = [
            ("revision_bindings", binding_source["id"]),
            ("revision_log_sources", content_source["id"]),
            ("revision_categories", content_source["id"]),
            ("revision_field_mappings", content_source["id"]),
        ]
        with closing(sqlite3.connect(self.context_path)) as db, db:
            for table, source in moves:
                for target, mode in ((empty_verified["id"], "verified"), (empty_draft["id"], "draft")):
                    with self.subTest(table=table, target=mode), self.assertRaises(sqlite3.IntegrityError):
                        db.execute("UPDATE " + table + " SET revision_id=? WHERE revision_id=?", (target, source))
            for target, mode in ((verified_with_binding["id"], "verified"), (telemetry_target["id"], "draft")):
                with self.subTest(table="revision_telemetry", target=mode), self.assertRaises(sqlite3.IntegrityError):
                    db.execute("UPDATE revision_telemetry SET revision_id=? WHERE revision_id=?",
                               (target, telemetry_source["id"]))
        for source in (binding_source, content_source, telemetry_source):
            snapshot = self.context.get_inventory_revision("analyst_a", self.a, source["id"])
            self.assertTrue(snapshot["bindings"] or snapshot["log_sources"] or snapshot["telemetry"])

    def test_verified_empty_revision_cannot_be_deleted(self):
        empty_verified = self.context.create_inventory_revision(
            "analyst_a", self.a, {"source_note": "empty verified"})
        self.context.verify_inventory_revision("verifier", self.a, empty_verified["id"], "VERIFIED", "empty verified")
        draft = self.context.create_inventory_revision("analyst_a", self.a, {"source_note": "deletable draft"})
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM inventory_revisions WHERE id=?", (empty_verified["id"],))
            db.execute("DELETE FROM inventory_revisions WHERE id=?", (draft["id"],))
        with closing(sqlite3.connect(self.context_path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM inventory_revisions WHERE id=?",
                                        (empty_verified["id"],)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM inventory_revisions WHERE id=?",
                                        (draft["id"],)).fetchone()[0], 0)

    def test_draft_customer_id_is_immutable(self):
        _, revision = self.draft()
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE inventory_revisions SET customer_id=? WHERE id=?", (self.b, revision["id"]))
        self.assertEqual(self.context.get_inventory_revision("analyst_a", self.a, revision["id"])["customer_id"], self.a)

    def test_hash_mismatch_blocks_verification(self):
        values, revision = self.draft()
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("UPDATE revision_bindings SET domain_name='tampered' WHERE revision_id=?", (revision["id"],))
        with self.assertRaises(ContextError) as mismatch:
            self.verify(values, revision)
        self.assertEqual(mismatch.exception.status, 409)
        self.assertEqual(self.context.get_inventory_revision("analyst_a", self.a, revision["id"])["status"], "DRAFT")

    def test_field_mapping_custom_property_must_exist_and_starts_unverified(self):
        values = self.dictionary()
        bad = self.payload(values)
        bad["field_mappings"][0]["qradar_field"] = "AbsentProperty"
        with self.assertRaises(ContextError) as invalid:
            self.context.create_inventory_revision("analyst_a", self.a, bad)
        self.assertEqual(invalid.exception.status, 422)
        _, revision = self.draft(values)
        mappings = self.context.get_inventory_revision("analyst_a", self.a, revision["id"])["field_mappings"]
        self.assertEqual({m["verification_status"] for m in mappings}, {"UNVERIFIED"})
        with self.assertRaises(ContextError) as unknown_concept:
            self.context.verify_inventory_revision(
                "verifier", self.a, revision["id"], "VERIFIED", "note",
                verified_mappings=[{"instance_id": values["one"]["id"], "concept": "not_a_concept",
                                    "qradar_field": "ProcessImage"}])
        self.assertEqual(unknown_concept.exception.status, 422)

    def test_telemetry_requires_a_bound_domain_and_matching_instance(self):
        values = self.dictionary()
        for mutate in (
            lambda body: body["telemetry"][0].update(domain_id=values["spare"]["id"]),
            lambda body: body["telemetry"][0].update(instance_id=values["two"]["id"],
                                                     log_source_type_id=values["other_log_source"]["id"]),
            lambda body: body["telemetry"][0].update(domain_id=values["other_domain"]["id"],
                                                     instance_id=values["two"]["id"],
                                                     log_source_type_id=values["other_log_source"]["id"]),
            lambda body: body["telemetry"][0].update(note=""),
            lambda body: body["telemetry"][0].update(event_category_id="not-a-uuid"),
        ):
            body = self.payload(values)
            mutate(body)
            with self.subTest(body=body["telemetry"]), self.assertRaises(ContextError) as invalid:
                self.context.create_inventory_revision("analyst_a", self.a, body)
            self.assertEqual(invalid.exception.status, 422)
        self.assertEqual(self.context.list_inventory_revisions("analyst_a", self.a)["total"], 0)

    def test_retired_dictionary_entry_cannot_be_referenced_by_a_new_revision(self):
        values, _ = self.draft()
        self.context.update_domain("admin", values["one"]["id"], values["domain"]["id"], {"status": "RETIRED"})
        with self.assertRaises(ContextError) as invalid:
            self.context.create_inventory_revision("analyst_a", self.a, self.payload(values))
        self.assertEqual(invalid.exception.status, 422)
        self.assertEqual(self.context.list_inventory_revisions("analyst_a", self.a)["total"], 1)

    def test_inventory_becomes_stale_after_max_age(self):
        values, revision = self.draft()
        self.verify(values, revision)
        self.now = self.now + timedelta(days=91)
        inventory = self.context.get_inventory("analyst_a", self.a)
        self.assertEqual((inventory["state"], inventory["verified_age_days"]), ("STALE", 91))

    def test_audit_is_append_only_identifier_only_and_carries_request_id(self):
        values = self.dictionary()
        body = self.payload(values, source_note="sensitive source note")
        body["telemetry"][0]["note"] = "sensitive telemetry note"
        revision = self.context.create_inventory_revision("analyst_a", self.a, body, request_id="cti24-revision-create")
        self.context.verify_inventory_revision("verifier", self.a, revision["id"], "VERIFIED", "sensitive verification note",
                                               request_id="cti24-revision-verify")
        events = self.context.audit_events("admin", request_id="cti24-audit-read")
        serialized = json.dumps(events)
        for secret in ("Synthetic Console 1", "sensitive source note", "sensitive telemetry note",
                       "sensitive verification note", "Synthetic A"):
            self.assertNotIn(secret, serialized)
        self.assertTrue(any(e["request_id"] == "cti24-revision-create" and e["decision"] == "allow"
                            for e in events["items"]))
        self.assertTrue(any(e["request_id"] == "cti24-revision-verify" and e["decision"] == "allow"
                            for e in events["items"]))
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM context_audit")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE context_audit SET decision='deny' WHERE sequence=1")

    def test_audit_failure_prevents_returning_private_content(self):
        values, _ = self.draft()
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("CREATE TRIGGER fixture_context_audit_failure BEFORE INSERT ON context_audit "
                       "WHEN NEW.action='inventory.read' AND NEW.decision='allow' "
                       "BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        with self.assertRaises(sqlite3.Error):
            self.context.get_inventory("analyst_a", self.a)
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("DROP TRIGGER fixture_context_audit_failure")

    def test_capability_self_disable_is_allowed_but_self_enable_is_not(self):
        self.context.set_capability("admin2", "admin", "INVENTORY_MANAGE", True)
        with self.assertRaises(ContextError) as self_enable:
            self.context.set_capability("admin", "admin", "INVENTORY_MANAGE", True)
        self.assertEqual(self_enable.exception.status, 403)
        self.assertEqual(self.context.set_capability("admin", "admin", "INVENTORY_MANAGE", False),
                         {"user_id": "admin", "capability": "INVENTORY_MANAGE", "enabled": False})
        self.assertIn({"user_id": "admin", "capability": "INVENTORY_MANAGE", "enabled": False},
                      self.context.list_capabilities("admin")["items"])

    def test_capability_provisioning_is_admin_only_two_party_and_audited(self):
        with self.assertRaises(ContextError) as self_provision:
            self.context.set_capability("admin", "admin", "INVENTORY_MANAGE", True)
        self.assertEqual(self_provision.exception.status, 403)
        with self.assertRaises(ContextError) as missing_target:
            self.context.set_capability("admin", str(uuid4()), "INVENTORY_MANAGE", True)
        self.assertEqual(missing_target.exception.status, 422)
        with self.assertRaises(ContextError) as unknown:
            self.context.set_capability("admin", "analyst_b", "NOT_A_CAPABILITY", True)
        self.assertEqual(unknown.exception.status, 422)
        self.assertEqual(self.context.set_capability("admin", "analyst_b", "INVENTORY_MANAGE", True),
                         {"user_id": "analyst_b", "capability": "INVENTORY_MANAGE", "enabled": True})
        self.assertEqual(self.context.set_capability("admin", "analyst_b", "INVENTORY_MANAGE", False),
                         {"user_id": "analyst_b", "capability": "INVENTORY_MANAGE", "enabled": False})
        matrix = self.context.list_capabilities("admin")
        self.assertIn({"user_id": "analyst_b", "capability": "INVENTORY_MANAGE", "enabled": False}, matrix["items"])
        with self.assertRaises(ContextError) as forbidden:
            self.context.list_capabilities("analyst_a")
        self.assertEqual(forbidden.exception.status, 403)


if __name__ == "__main__":
    unittest.main()
