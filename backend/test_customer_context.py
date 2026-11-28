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
from customer_context import CustomerContext, ContextError, SCHEMA


USERS = {
    "admin": {"id": "admin", "username": "admin", "role": "admin", "is_active": 1},
    "admin2": {"id": "admin2", "username": "admin2", "role": "admin", "is_active": 1},
    "analyst_a": {"id": "analyst_a", "username": "analyst_a", "role": "analyst", "is_active": 1},
    "analyst_b": {"id": "analyst_b", "username": "analyst_b", "role": "analyst", "is_active": 1},
    "verifier": {"id": "verifier", "username": "verifier", "role": "analyst", "is_active": 1},
    "unassigned": {"id": "unassigned", "username": "unassigned", "role": "analyst", "is_active": 1},
    "inactive": {"id": "inactive", "username": "inactive", "role": "analyst", "is_active": 0},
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


class PIRLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name) / "private"
        self.now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        self.registry = CustomerRegistry(self.root / "registry.db", USERS.get)
        self.context_path = self.root / "context.db"
        self.context = CustomerContext(self.context_path, USERS.get, self.registry.open,
                                       now=lambda: self.now,
                                       grant_lookup=self.registry.administration)
        self.registry.set_create_permission("admin", "analyst_a", True)
        self.registry.set_create_permission("admin", "analyst_b", True)
        self.a = self.registry.create("analyst_a", "Synthetic A", "private fixture A")["id"]
        self.b = self.registry.create("analyst_b", "Synthetic B", "private fixture B")["id"]
        self.registry.set_grant("admin", self.a, "verifier", True)
        self.registry.set_grant("admin2", self.a, "admin", True)
        for actor, target, capability in (
                ("admin", "analyst_a", "PIR_MANAGE"), ("admin", "analyst_a", "PIR_APPROVE"),
                ("admin", "verifier", "PIR_MANAGE"), ("admin", "verifier", "PIR_APPROVE"),
                ("admin2", "admin", "PIR_MANAGE"), ("admin2", "admin", "PIR_APPROVE")):
            self.context.set_capability(actor, target, capability, True)

    def tearDown(self):
        self.folder.cleanup()

    def body(self, **changes):
        values = {
            "decision": "Decide whether to fund EDR coverage for the finance segment",
            "question": "Which finance-segment hosts lack process-lineage telemetry?",
            "priority": "P1",
            "valid_from": "2026-11-01",
            "valid_until": "2027-03-01",
            "review_interval_days": 30,
            "rationale": "Budget decision due in Q1",
        }
        values.update(changes)
        return values

    def create(self, actor="analyst_a", customer=None, **changes):
        return self.context.create_pir(actor, customer or self.a, self.body(**changes))

    def activate(self, pir, revision, actor="verifier", note="approved for Q1 planning"):
        return self.context.activate_pir_revision(actor, self.a, pir["id"], revision["id"], note)

    def review(self, pir_id, actor="analyst_a"):
        return self.context.get_pir(actor, self.a, pir_id)

    def test_create_pir_starts_draft_and_second_user_activates(self):
        created = self.create()
        self.assertEqual((created["status"], created["active_revision_id"]), ("DRAFT", None))
        self.assertIsNone(created["active_revision"])
        self.assertIsNone(created["next_review_at"])
        self.assertFalse(created["review_overdue"])
        self.assertEqual(created["revision"]["revision"], 1)
        self.assertEqual(created["revision"]["approval_state"], "DRAFT")
        self.assertEqual(created["revision"]["owner_user_id"], "analyst_a")
        self.assertEqual(created["latest_revision"]["id"], created["revision"]["id"])
        self.assertEqual(created["revisions_total"], 1)

        with self.assertRaises(ContextError) as self_approval:
            self.activate(created, created["revision"], actor="analyst_a")
        self.assertEqual(self_approval.exception.status, 403)

        activated = self.activate(created, created["revision"])
        self.assertEqual(activated["status"], "ACTIVE")
        self.assertEqual(activated["active_revision_id"], created["revision"]["id"])
        self.assertEqual(activated["revision_id"], created["revision"]["id"])
        self.assertIsNone(activated["previous_revision_id"])

        pir = self.review(created["id"])
        self.assertEqual(pir["status"], "ACTIVE")
        self.assertEqual(pir["next_review_at"], "2026-12-26")
        self.assertFalse(pir["review_overdue"])
        self.assertEqual(pir["active_revision"]["approved_by"], "verifier")
        self.assertEqual(pir["active_revision"]["approval_note"], "approved for Q1 planning")
        history = self.context.list_pir_revisions("analyst_a", self.a, created["id"])
        self.assertEqual(history["total"], 1)
        self.assertEqual(history["items"][0]["approval_state"], "APPROVED")
        with self.assertRaises(ContextError) as already_active:
            self.activate(created, created["revision"])
        self.assertEqual(already_active.exception.status, 409)

    def test_editing_an_active_pir_adds_a_draft_without_swapping(self):
        created = self.create()
        self.activate(created, created["revision"])
        edited = self.context.create_pir_revision(
            "analyst_a", self.a, created["id"],
            self.body(decision="Decide whether to extend EDR coverage",
                      question="Which hosts remain uncovered?"))
        self.assertEqual(edited["revision"]["revision"], 2)
        self.assertEqual(edited["revision"]["approval_state"], "DRAFT")
        self.assertEqual(edited["status"], "ACTIVE")
        self.assertEqual(edited["active_revision_id"], created["revision"]["id"])
        self.assertEqual(edited["latest_revision"]["id"], edited["revision"]["id"])
        self.assertEqual(edited["revisions_total"], 2)

        swapped = self.activate(created, edited["revision"])
        self.assertEqual(swapped["previous_revision_id"], created["revision"]["id"])
        self.assertEqual(swapped["active_revision_id"], edited["revision"]["id"])
        history = self.context.list_pir_revisions("analyst_a", self.a, created["id"])
        self.assertEqual([item["approval_state"] for item in history["items"]],
                         ["APPROVED", "APPROVED"])
        with self.assertRaises(ContextError) as stale:
            self.activate(created, created["revision"])
        self.assertEqual((stale.exception.status, stale.exception.detail),
                         (409, "PIR revision is already approved"))
        other = self.create(decision="Other PIR")
        with self.assertRaises(ContextError) as foreign_revision:
            self.activate(created, other["revision"])
        self.assertEqual(foreign_revision.exception.status, 409)

    def test_scheduled_pir_is_derived_and_reports_overdue_without_status_change(self):
        created = self.create(valid_from="2027-01-01", valid_until="2027-06-01")
        self.activate(created, created["revision"])
        self.assertEqual(self.review(created["id"])["status"], "SCHEDULED")
        self.now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
        scheduled = self.review(created["id"])
        self.assertEqual(scheduled["status"], "SCHEDULED")
        self.assertTrue(scheduled["review_overdue"])
        self.assertEqual(scheduled["next_review_at"], "2026-12-26")
        self.assertEqual(self.review(created["id"])["status"], "SCHEDULED")

    def test_expired_pir_is_readable_and_cannot_be_activated(self):
        created = self.create()
        self.activate(created, created["revision"])
        self.now = datetime(2027, 4, 1, 12, 0, tzinfo=timezone.utc)
        expired = self.review(created["id"])
        self.assertEqual(expired["status"], "EXPIRED")
        self.assertFalse(expired["review_overdue"])
        draft = self.context.create_pir_revision("analyst_a", self.a, created["id"],
                                                 self.body(decision="Expired replacement"))
        with self.assertRaises(ContextError) as cannot_activate:
            self.activate(created, draft["revision"])
        self.assertEqual(cannot_activate.exception.status, 409)
        self.assertEqual(self.review(created["id"])["status"], "EXPIRED")
        self.assertEqual(self.context.list_pir_revisions("analyst_a", self.a, created["id"])["total"], 2)

    def test_active_pir_review_overdue_is_a_read_time_flag(self):
        created = self.create()
        self.activate(created, created["revision"])
        self.now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
        pir = self.review(created["id"])
        self.assertEqual(pir["status"], "ACTIVE")
        self.assertTrue(pir["review_overdue"])
        self.assertEqual(pir["next_review_at"], "2026-12-26")
        self.assertEqual(self.review(created["id"])["status"], "ACTIVE")

    def test_retired_pir_is_readable_and_closed_to_editing(self):
        created = self.create()
        self.activate(created, created["revision"])
        retired = self.context.retire_pir("verifier", self.a, created["id"])
        self.assertEqual(retired["status"], "RETIRED")
        self.assertEqual(retired["retired_by"], "verifier")
        self.assertEqual(retired["active_revision_id"], created["revision"]["id"])
        self.assertEqual(self.review(created["id"])["status"], "RETIRED")
        self.assertEqual(self.context.list_pir_revisions("analyst_a", self.a, created["id"])["total"], 1)
        with self.assertRaises(ContextError) as revision_after_retire:
            self.context.create_pir_revision("analyst_a", self.a, created["id"],
                                             self.body(decision="Late revision"))
        self.assertEqual(revision_after_retire.exception.status, 409)
        with self.assertRaises(ContextError) as activate_after_retire:
            self.activate(created, created["revision"])
        self.assertEqual(activate_after_retire.exception.status, 409)
        with self.assertRaises(ContextError) as retire_twice:
            self.context.retire_pir("verifier", self.a, created["id"])
        self.assertEqual(retire_twice.exception.status, 409)

    def test_owner_defaults_to_actor_and_owner_rules_are_enforced(self):
        with self.assertRaises(ContextError) as non_admin:
            self.create(owner_user_id="verifier")
        self.assertEqual((non_admin.exception.status, non_admin.exception.reason),
                         (403, "OWNER_GRANT_UNVERIFIABLE"))
        with self.assertRaises(ContextError) as unknown_owner:
            self.create(owner_user_id=str(uuid4()))
        self.assertEqual((unknown_owner.exception.status, unknown_owner.exception.detail),
                         (422, "Active workforce target required"))
        with self.assertRaises(ContextError) as inactive_owner:
            self.create(owner_user_id="inactive")
        self.assertEqual(inactive_owner.exception.status, 422)

        by_admin = self.create(actor="admin", owner_user_id="verifier")
        self.assertEqual(by_admin["revision"]["owner_user_id"], "verifier")
        with self.assertRaises(ContextError) as ungranted_owner:
            self.create(actor="admin", owner_user_id="unassigned")
        self.assertEqual(ungranted_owner.exception.status, 403)
        with self.assertRaises(ContextError) as changed_to_ungranted:
            self.context.create_pir_revision("admin", self.a, by_admin["id"],
                                             self.body(owner_user_id="unassigned"))
        self.assertEqual(changed_to_ungranted.exception.status, 403)
        changed = self.context.create_pir_revision("admin", self.a, by_admin["id"],
                                                   self.body(owner_user_id="verifier"))
        self.assertEqual(changed["revision"]["owner_user_id"], "verifier")
        self.assertIsNone(changed["active_revision_id"])

        self.registry.set_grant("admin", self.a, "verifier", False)
        with self.assertRaises(ContextError) as revoked_owner:
            self.create(actor="admin", owner_user_id="verifier")
        self.assertEqual(revoked_owner.exception.status, 403)
        self.registry.set_grant("admin", self.a, "analyst_a", False)
        with self.assertRaises(RegistryError) as revoked_actor:
            self.context.list_pirs("analyst_a", self.a)
        self.assertEqual(revoked_actor.exception.status, 404)

    def test_pir_capabilities_gate_writes_and_deny_audit(self):
        self.registry.set_grant("admin", self.a, "analyst_b", True)
        with self.assertRaises(ContextError) as no_manage:
            self.context.create_pir("analyst_b", self.a, self.body())
        self.assertEqual(no_manage.exception.status, 403)
        self.assertEqual(self.context.list_pirs("analyst_b", self.a)["total"], 0)
        created = self.create()
        self.activate(created, created["revision"])
        with self.assertRaises(ContextError) as no_approve:
            self.activate(created, created["revision"], actor="analyst_b")
        self.assertEqual(no_approve.exception.status, 403)
        with self.assertRaises(ContextError) as no_retire:
            self.context.retire_pir("analyst_b", self.a, created["id"])
        self.assertEqual(no_retire.exception.status, 403)
        denied = [event for event in self.context.audit_events("admin")["items"]
                  if event["decision"] == "deny" and event["actor_id"] == "analyst_b"]
        self.assertEqual({event["action"] for event in denied},
                         {"pir.create", "pir.revision.activate", "pir.retire"})
        self.assertTrue(all(event["reason_code"] == "CAPABILITY_REQUIRED" for event in denied))

    def test_customer_isolation_is_uniform_across_all_pir_endpoints(self):
        created = self.create()
        self.activate(created, created["revision"])
        pir_id, revision_id = created["id"], created["revision"]["id"]
        calls = (
            ("list_pirs", (self.a,)),
            ("create_pir", (self.a, self.body())),
            ("get_pir", (self.a, pir_id)),
            ("create_pir_revision", (self.a, pir_id, self.body())),
            ("activate_pir_revision", (self.a, pir_id, revision_id, "note")),
            ("retire_pir", (self.a, pir_id)),
            ("list_pir_revisions", (self.a, pir_id)),
        )
        for customer in (self.b, str(uuid4()), "not-a-uuid"):
            for method, args in calls:
                with self.subTest(customer=customer, method=method), self.assertRaises(RegistryError) as denied:
                    getattr(self.context, method)("analyst_a", customer, *args[1:])
                self.assertEqual((denied.exception.status, denied.exception.detail),
                                 (404, "Customer not found"))
        with self.assertRaises(RegistryError) as admin_without_grant:
            self.context.get_pir("admin2", self.a, pir_id)
        self.assertEqual(admin_without_grant.exception.status, 404)

        self.context.set_capability("admin", "analyst_b", "PIR_MANAGE", True)
        foreign = self.context.create_pir("analyst_b", self.b, self.body(decision="B PIR"))
        with self.assertRaises(ContextError) as foreign_pir:
            self.context.get_pir("analyst_a", self.a, foreign["id"])
        self.assertEqual(foreign_pir.exception.status, 404)

    def test_pir_list_filters_by_customer_then_status_and_pages(self):
        self.context.set_capability("admin", "analyst_b", "PIR_MANAGE", True)
        self.create()
        active = self.create(decision="Active decision")
        self.activate(active, active["revision"])
        scheduled = self.create(decision="Future decision", valid_from="2027-01-01", valid_until="2027-06-01")
        self.activate(scheduled, scheduled["revision"])
        retired = self.create(decision="Retired decision")
        self.activate(retired, retired["revision"])
        self.context.retire_pir("verifier", self.a, retired["id"])
        self.create(decision="Draft two")
        self.create(decision="Draft three")
        self.context.create_pir("analyst_b", self.b, self.body(decision="B decision"))

        listing = self.context.list_pirs("analyst_a", self.a)
        self.assertEqual(listing["total"], 6)
        self.assertEqual({item["status"] for item in listing["items"]},
                         {"DRAFT", "ACTIVE", "SCHEDULED", "RETIRED"})
        expected = {"DRAFT": 3, "ACTIVE": 1, "SCHEDULED": 1, "RETIRED": 1}
        for status, count in expected.items():
            filtered = self.context.list_pirs("analyst_a", self.a, status=status)
            self.assertEqual((filtered["total"], [item["status"] for item in filtered["items"]]),
                             (count, [status] * count))
        draft_page = self.context.list_pirs("analyst_a", self.a, status="DRAFT", limit=1, offset=1)
        self.assertEqual((draft_page["total"], [item["status"] for item in draft_page["items"]]),
                         (3, ["DRAFT"]))
        page = self.context.list_pirs("analyst_a", self.a, limit=2, offset=1)
        self.assertEqual((page["total"], len(page["items"])), (6, 2))
        with self.assertRaises(ContextError) as invalid_status:
            self.context.list_pirs("analyst_a", self.a, status="BOGUS")
        self.assertEqual(invalid_status.exception.status, 422)
        with self.assertRaises(ContextError) as invalid_page:
            self.context.list_pirs("analyst_a", self.a, limit=0)
        self.assertEqual(invalid_page.exception.status, 422)

    def test_pir_revisions_are_immutable_and_activation_is_final(self):
        created = self.create()
        self.activate(created, created["revision"])
        draft = self.context.create_pir_revision("analyst_a", self.a, created["id"],
                                                 self.body(decision="Second revision"))
        with closing(sqlite3.connect(self.context_path)) as db, db:
            for sql, params in (
                    ("UPDATE pir_revisions SET question='rewritten' WHERE id=?", (created["revision"]["id"],)),
                    ("UPDATE pir_revisions SET approved_by='analyst_a' WHERE id=?", (created["revision"]["id"],)),
                    ("UPDATE pir_revisions SET approval_note='rewritten' WHERE id=?", (created["revision"]["id"],)),
                    ("DELETE FROM pir_revisions WHERE id=?", (created["revision"]["id"],)),
                    ("UPDATE pir_revisions SET id=? WHERE id=?", (str(uuid4()), created["revision"]["id"])),
                    ("UPDATE pir_revisions SET question='rewritten' WHERE id=?", (draft["revision"]["id"],)),
                    ("UPDATE pir_revisions SET id=? WHERE id=?", (str(uuid4()), draft["revision"]["id"])),
                    ("UPDATE pir_revisions SET approved_at='2026-12-01T00:00:00+00:00' WHERE id=?",
                     (draft["revision"]["id"],)),
                    ("UPDATE pirs SET id=? WHERE id=?", (str(uuid4()), created["id"]))):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql, params)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE pir_revisions SET approval_state='APPROVED',approved_at=?,approved_by=? WHERE id=?",
                           (self.context.now(), "verifier", draft["revision"]["id"]))

    def test_insert_or_replace_cannot_rewrite_pir_or_revision(self):
        created = self.create()
        self.activate(created, created["revision"])
        revision_id = created["revision"]["id"]
        with closing(sqlite3.connect(self.context_path)) as db, db:
            for sql, params in (
                    ("INSERT OR REPLACE INTO pir_revisions(id,pir_id,revision,decision,question,"
                     "owner_user_id,priority,valid_from,valid_until,review_interval_days,rationale,"
                     "approval_state,created_at,created_by,approved_at,approved_by,approval_note) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (revision_id, created["id"], 1, "rewritten decision", "rewritten question",
                      "analyst_a", "P1", "2026-11-01", "2027-03-01", 30, "rewritten", "DRAFT",
                      created["revision"]["created_at"], "analyst_a", None, None, None)),
                    ("INSERT OR REPLACE INTO pir_revisions(id,pir_id,revision,decision,question,"
                     "owner_user_id,priority,valid_from,valid_until,review_interval_days,rationale,"
                     "approval_state,created_at,created_by,approved_at,approved_by,approval_note) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (str(uuid4()), created["id"], 1, "rewritten under a new id", "rewritten question",
                      "analyst_a", "P1", "2026-11-01", "2027-03-01", 30, "rewritten", "DRAFT",
                      created["revision"]["created_at"], "analyst_a", None, None, None)),
                    ("INSERT OR REPLACE INTO pirs(id,customer_id,active_revision_id,retired_at,"
                     "retired_by,created_at,created_by) VALUES(?,?,?,?,?,?,?)",
                     (created["id"], self.a, revision_id, self.context.now(), "intruder",
                      created["created_at"], "intruder"))):
                with self.subTest(sql=sql):
                    with self.assertRaises(sqlite3.IntegrityError) as blocked:
                        db.execute(sql, params)
                    self.assertIn("already exists", str(blocked.exception))
        pir = self.review(created["id"])
        self.assertEqual((pir["status"], pir["created_by"], pir["retired_at"]),
                         ("ACTIVE", "analyst_a", None))
        self.assertEqual(pir["active_revision"]["decision"], self.body()["decision"])
        self.assertEqual(pir["active_revision"]["approved_by"], "verifier")
        self.assertEqual(pir["active_revision"]["approval_state"], "APPROVED")

    def test_direct_sql_cannot_fake_activation(self):
        created = self.create()
        approved_id = str(uuid4())
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO pir_revisions(id,pir_id,revision,decision,question,owner_user_id,"
                           "priority,valid_from,valid_until,review_interval_days,rationale,approval_state,"
                           "created_at,created_by,approved_at,approved_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (approved_id, created["id"], 99, "d", "q", "analyst_a", "P1",
                            "2026-11-01", "2027-03-01", 30, "r", "APPROVED",
                            self.context.now(), "analyst_a", self.context.now(), "verifier"))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE pirs SET active_revision_id=? WHERE id=?", (approved_id, created["id"]))
        self.assertEqual((self.review(created["id"])["status"],
                          self.context.list_pir_revisions("analyst_a", self.a, created["id"])["total"]),
                         ("DRAFT", 1))

        pointer = self.create(decision="Pointer repair")
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("UPDATE pirs SET active_revision_id=? WHERE id=?",
                       (pointer["revision"]["id"], pointer["id"]))
        self.assertEqual(self.review(pointer["id"])["status"], "DRAFT")
        repaired = self.activate(pointer, pointer["revision"])
        self.assertEqual(repaired["status"], "ACTIVE")
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE pirs SET active_revision_id=NULL WHERE id=?", (pointer["id"],))

    def test_validity_boundaries_are_inclusive(self):
        starts = self.create(valid_from="2026-11-26", valid_until="2026-12-31")
        self.activate(starts, starts["revision"])
        self.assertEqual(self.review(starts["id"])["status"], "ACTIVE")
        ends = self.create(valid_from="2026-11-01", valid_until="2026-11-26")
        self.activate(ends, ends["revision"])
        self.assertEqual(self.review(ends["id"])["status"], "ACTIVE")
        self.now = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(self.review(ends["id"])["status"], "EXPIRED")

    def test_pir_audit_points_at_revisions_and_numbers(self):
        created = self.context.create_pir("analyst_a", self.a, self.body())
        self.context.activate_pir_revision("verifier", self.a, created["id"], created["revision"]["id"])
        edited = self.context.create_pir_revision("analyst_a", self.a, created["id"],
                                                 self.body(decision="Second revision"))
        events = self.context.audit_events("admin", customer_id=self.a)["items"]
        activated = [event for event in events
                     if event["action"] == "pir.revision.activate" and event["decision"] == "allow"]
        self.assertEqual({(event["entity_type"], event["entity_id"], event["revision"])
                          for event in activated},
                         {("pir_revision", created["revision"]["id"], 1)})
        revision_created = [event for event in events
                            if event["action"] == "pir.revision.create" and event["decision"] == "allow"]
        self.assertEqual({(event["entity_type"], event["entity_id"], event["revision"])
                          for event in revision_created},
                         {("pir_revision", edited["revision"]["id"], 2)})
        pir_created = [event for event in events
                       if event["action"] == "pir.create" and event["decision"] == "allow"]
        self.assertEqual({(event["entity_type"], event["entity_id"], event["revision"])
                          for event in pir_created},
                         {("pir", created["id"], 1)})

    def test_pir_deny_audit_points_at_the_revision(self):
        created = self.create()
        expired = self.create(valid_from="2026-11-01", valid_until="2026-11-20")
        with self.assertRaises(ContextError) as self_approval:
            self.activate(created, created["revision"], actor="analyst_a")
        self.assertEqual(self_approval.exception.status, 403)
        with self.assertRaises(ContextError) as expiration:
            self.activate(expired, expired["revision"])
        self.assertEqual(expiration.exception.status, 409)
        denied = [event for event in self.context.audit_events("admin", customer_id=self.a)["items"]
                  if event["action"] == "pir.revision.activate" and event["decision"] == "deny"]
        self.assertEqual({(event["entity_type"], event["entity_id"], event["revision"])
                          for event in denied},
                         {("pir_revision", created["revision"]["id"], 1),
                          ("pir_revision", expired["revision"]["id"], 1)})

    def test_pir_list_filters_expired_after_clock_advance(self):
        expired = self.create(valid_from="2026-11-01", valid_until="2026-11-30")
        self.activate(expired, expired["revision"])
        self.now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        listing = self.context.list_pirs("analyst_a", self.a, status="EXPIRED")
        self.assertEqual((listing["total"], [item["id"] for item in listing["items"]]),
                         (1, [expired["id"]]))
        self.assertEqual(self.context.list_pirs("analyst_a", self.a, status="ACTIVE")["total"], 0)

    def test_pir_retirement_and_active_pointer_are_guarded(self):
        created = self.create()
        self.activate(created, created["revision"])
        other = self.create(decision="Other PIR")
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE pirs SET active_revision_id=? WHERE id=?",
                           (other["revision"]["id"], created["id"]))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE pirs SET customer_id=? WHERE id=?", (self.b, created["id"]))
        self.context.retire_pir("verifier", self.a, created["id"])
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE pirs SET retired_at=NULL WHERE id=?", (created["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM pirs WHERE id=?", (created["id"],))

    def test_pir_validation_rejects_unknown_keys_and_bad_fields(self):
        for invalid in (
                {"unknown": "value"},
                {"decision": ""},
                {"decision": "x" * 501},
                {"question": ""},
                {"priority": "P4"},
                {"valid_from": "2027-03-02"},
                {"valid_from": "not-a-date"},
                {"review_interval_days": 0},
                {"review_interval_days": 366},
                {"review_interval_days": True},
                {"rationale": ""}):
            with self.subTest(invalid=invalid), self.assertRaises(ContextError) as invalid_body:
                self.context.create_pir("analyst_a", self.a, {"decision": self.body()["decision"],
                                                              "question": self.body()["question"],
                                                              "priority": "P1",
                                                              "valid_from": "2026-11-01",
                                                              "valid_until": "2027-03-01",
                                                              "review_interval_days": 30,
                                                              "rationale": "r", **invalid})
            self.assertEqual(invalid_body.exception.status, 422)
        created = self.create()
        with self.assertRaises(ContextError) as long_note:
            self.context.activate_pir_revision("verifier", self.a, created["id"],
                                               created["revision"]["id"], "x" * 2001)
        self.assertEqual(long_note.exception.status, 422)
        denied = [event for event in self.context.audit_events("admin", customer_id=self.a)["items"]
                  if event["action"] == "pir.revision.activate" and event["decision"] == "deny"]
        self.assertTrue(denied)
        self.assertEqual(denied[-1]["reason_code"], "VALIDATION")
        self.assertEqual(self.review(created["id"])["status"], "DRAFT")
        self.assertEqual(self.context.list_pirs("analyst_a", self.a)["total"], 1)

    def test_pir_audit_is_identifier_only_and_carries_request_id(self):
        created = self.context.create_pir(
            "analyst_a", self.a,
            self.body(decision="sensitive decision", question="sensitive question",
                      rationale="sensitive rationale"), request_id="cti25-pir-create")
        self.context.activate_pir_revision("verifier", self.a, created["id"], created["revision"]["id"],
                                           "sensitive approval note", request_id="cti25-pir-activate")
        self.context.retire_pir("verifier", self.a, created["id"], request_id="cti25-pir-retire")
        events = self.context.audit_events("admin", customer_id=self.a)
        serialized = json.dumps(events)
        for secret in ("sensitive decision", "sensitive question", "sensitive rationale",
                       "sensitive approval note", "Synthetic A"):
            self.assertNotIn(secret, serialized)
        self.assertTrue(any(event["request_id"] == "cti25-pir-create" and event["decision"] == "allow"
                            for event in events["items"]))
        self.assertTrue(any(event["request_id"] == "cti25-pir-activate" and event["decision"] == "allow"
                            for event in events["items"]))
        self.assertTrue(any(event["request_id"] == "cti25-pir-retire" and event["decision"] == "allow"
                            for event in events["items"]))

    def test_pir_audit_failure_prevents_returning_private_content(self):
        created = self.create()
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("CREATE TRIGGER fixture_pir_audit_failure BEFORE INSERT ON context_audit "
                       "WHEN NEW.action='pir.read' AND NEW.decision='allow' "
                       "BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        with self.assertRaises(sqlite3.Error):
            self.review(created["id"])
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("DROP TRIGGER fixture_pir_audit_failure")

    def test_pir_state_and_audit_survive_store_reopen(self):
        created = self.create()
        self.activate(created, created["revision"])
        before = self.context.audit_events("admin")
        restarted = CustomerContext(self.context_path, USERS.get, self.registry.open,
                                    now=lambda: self.now, grant_lookup=self.registry.administration)
        pir = restarted.get_pir("analyst_a", self.a, created["id"])
        self.assertEqual((pir["status"], pir["active_revision_id"]),
                         ("ACTIVE", created["revision"]["id"]))
        self.assertEqual(restarted.list_pir_revisions("analyst_a", self.a, created["id"])["total"], 1)
        events = restarted.audit_events("admin")
        self.assertGreater(events["total"], before["total"])
        self.assertEqual(events["items"][0]["id"], before["items"][0]["id"])
        self.assertTrue(any(event["action"] == "pir.revision.activate" and event["decision"] == "allow"
                            for event in events["items"]))

    def test_pir_schema_is_version_one_and_credential_free(self):
        with closing(sqlite3.connect(self.context_path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"pirs", "pir_revisions"} <= tables)
            columns = {row[1] for table in ("pirs", "pir_revisions")
                       for row in db.execute("PRAGMA table_info(" + table + ")")}
        self.assertFalse({column for column in columns
                          if any(word in column.lower() for word in ("token", "password", "secret", "api_key"))})


class RelevanceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name) / "private"
        self.now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        self.registry = CustomerRegistry(self.root / "registry.db", USERS.get)
        self.context_path = self.root / "context.db"
        self.evidence_id = str(uuid4())
        self.tombstoned_evidence_id = str(uuid4())
        self.evidence_records = {
            self.evidence_id: {
                "id": self.evidence_id, "provider_id": "threadlinqs", "tool_name": "get_threat",
                "object_type": "THREAT", "external_id": "TL-2026-0001", "version": 1,
                "title": "Synthetic shared threat", "state": "ACTIVE",
                "content_hash": "a" * 64, "as_of": "2026-11-26T12:00:00Z",
                "retrieved_at": self.now.isoformat(), "freshness": {"freshness": []},
                "source_url": "https://intel.threadlinqs.com/threat/TL-2026-0001",
                "license_class": "QUOTE_CITE_ATTRIBUTION",
                "attribution": "Threadlinqs Intelligence; https://intel.threadlinqs.com/threat/TL-2026-0001",
                "truncated": False, "supersedes_id": None,
                "body": "private body", "summary": "private summary",
                "fields_json": "{}", "claims": [{"id": str(uuid4())}],
            },
            self.tombstoned_evidence_id: {
                "id": self.tombstoned_evidence_id, "provider_id": "threadlinqs",
                "tool_name": "get_threat", "object_type": "THREAT",
                "external_id": "TL-2026-0003", "version": 1, "title": "",
                "state": "TOMBSTONED", "content_hash": "b" * 64, "as_of": None,
                "retrieved_at": self.now.isoformat(), "freshness": {},
                "source_url": None, "license_class": "QUOTE_CITE_ATTRIBUTION",
                "attribution": "Threadlinqs Intelligence", "truncated": False,
                "supersedes_id": None,
            },
        }
        self.context = CustomerContext(self.context_path, USERS.get, self.registry.open,
                                       now=lambda: self.now,
                                       grant_lookup=self.registry.administration,
                                       evidence_lookup=self.lookup_evidence)
        self.registry.set_create_permission("admin", "analyst_a", True)
        self.registry.set_create_permission("admin", "analyst_b", True)
        self.a = self.registry.create("analyst_a", "Synthetic A", "private fixture A")["id"]
        self.b = self.registry.create("analyst_b", "Synthetic B", "private fixture B")["id"]
        self.registry.set_grant("admin", self.a, "verifier", True)
        for actor, target, capability in (
                ("admin", "analyst_a", "INVENTORY_MANAGE"), ("admin", "analyst_a", "PIR_MANAGE"),
                ("admin", "verifier", "INVENTORY_VERIFY"), ("admin", "verifier", "PIR_APPROVE")):
            self.context.set_capability(actor, target, capability, True)
        self.values = self.dictionary()

    def tearDown(self):
        self.folder.cleanup()

    def dictionary(self):
        one = self.context.create_instance("admin", "Synthetic Console 1", "EU managed console", "7.5")
        domain = self.context.create_domain("admin", one["id"], "Events", "primary", 30)
        spare = self.context.create_domain("admin", one["id"], "Flows", "", None)
        log_source = self.context.create_log_source("admin", one["id"], "Windows Security",
                                                    "Microsoft Windows Security Event Log", "7.5",
                                                    "Microsoft", "Windows")
        spare_log_source = self.context.create_log_source("admin", one["id"], "Flow Source",
                                                          "Flow Source", None, None, None)
        category = self.context.create_event_category("admin", one["id"], "auth", "Authentication", None)
        return {"one": one, "domain": domain, "spare": spare, "log_source": log_source,
                "spare_log_source": spare_log_source, "category": category}

    def scope(self, **changes):
        values = {"instance_id": self.values["one"]["id"], "domain_id": self.values["domain"]["id"],
                  "log_source_type_id": self.values["log_source"]["id"],
                  "event_category_id": self.values["category"]["id"]}
        values.update(changes)
        return values

    def inventory_body(self, telemetry=True, state="PARTIAL", note="process creation only; no command line",
                       second_binding=False):
        body = {
            "source_note": "manual console walkthrough, synthetic fixture",
            "bindings": [{"instance_id": self.values["one"]["id"], "domain_id": self.values["domain"]["id"]}],
            "log_sources": [{"log_source_type_id": self.values["log_source"]["id"]}],
            "event_categories": [{"event_category_id": self.values["category"]["id"]}],
            "field_mappings": [{"instance_id": self.values["one"]["id"], "concept": "process_name",
                                "qradar_field": "ProcessImage", "field_kind": "EVENT_FIELD"}],
        }
        if second_binding:
            body["bindings"].append({"instance_id": self.values["one"]["id"],
                                     "domain_id": self.values["spare"]["id"]})
            body["log_sources"].append({"log_source_type_id": self.values["spare_log_source"]["id"]})
        if telemetry:
            body["telemetry"] = [{
                "instance_id": self.values["one"]["id"], "domain_id": self.values["domain"]["id"],
                "log_source_type_id": self.values["log_source"]["id"],
                "event_category_id": self.values["category"]["id"], "state": state,
                "retention_days": 30, "observed_from": "2026-09-01", "observed_to": "2026-11-20",
                "note": note}]
        return body

    def verified_inventory(self, telemetry=True, state="PARTIAL", note="process creation only; no command line",
                           second_binding=False):
        draft = self.context.create_inventory_revision(
            "analyst_a", self.a, self.inventory_body(telemetry, state, note, second_binding))
        return self.context.verify_inventory_revision("verifier", self.a, draft["id"], "VERIFIED",
                                                      "checked against console export")

    def pir_body(self, **changes):
        values = {
            "decision": "Decide whether to fund EDR coverage for the finance segment",
            "question": "Which finance-segment hosts lack process-lineage telemetry?",
            "priority": "P1",
            "valid_from": "2026-11-01",
            "valid_until": "2027-03-01",
            "review_interval_days": 30,
            "rationale": "Budget decision due in Q1",
        }
        values.update(changes)
        return values

    def create_pir(self, active=True, **changes):
        pir = self.context.create_pir("analyst_a", self.a, self.pir_body(**changes))
        if active:
            self.context.activate_pir_revision("verifier", self.a, pir["id"], pir["revision"]["id"])
            pir = self.context.get_pir("analyst_a", self.a, pir["id"])
            pir["revision"] = pir["active_revision"]
        return pir

    def empty_customer_pir(self):
        customer = self.registry.create("analyst_a", "Synthetic Empty", "no inventory")["id"]
        self.registry.set_grant("admin", customer, "verifier", True)
        pir = self.context.create_pir("analyst_a", customer, self.pir_body())
        self.context.activate_pir_revision("verifier", customer, pir["id"], pir["revision"]["id"])
        return customer, self.context.get_pir("analyst_a", customer, pir["id"])

    def relevance(self, **changes):
        values = {"claim_id": str(uuid4()), "applicability": "MATCHED", "pir_alignment": "ALIGNED",
                  "telemetry_feasibility": "AVAILABLE", "rationale": "claim matches P1 scope"}
        values.update(changes)
        return values

    def assess(self, pir, customer=None, actor="analyst_a", **changes):
        return self.context.create_relevance_assessment(
            actor, customer or self.a, pir["id"], self.relevance(**changes))

    def history(self, pir, customer=None, **kwargs):
        return self.context.list_relevance_assessments("analyst_a", customer or self.a, pir["id"], **kwargs)

    def lookup_evidence(self, evidence_id):
        record = self.evidence_records.get(evidence_id)
        return None if record is None or record["state"] == "TOMBSTONED" else record

    def evidence_body(self, pir, **changes):
        values = {"pir_id": pir["id"], "applicability": "MATCHED", "pir_alignment": "ALIGNED",
                  "telemetry_feasibility": "AVAILABLE", "rationale": "evidence matches the PIR",
                  "telemetry_scope": self.scope()}
        values.update(changes)
        return values

    def assess_evidence(self, pir, evidence=None, customer=None, actor="analyst_a", **changes):
        return self.context.create_evidence_relevance_assessment(
            actor, customer or self.a, evidence or self.evidence_id,
            self.evidence_body(pir, **changes))

    def evidence_history(self, evidence=None, customer=None, **kwargs):
        return self.context.list_evidence_relevance(
            "analyst_a", customer or self.a, evidence or self.evidence_id, **kwargs)

    def test_evidence_relevance_covers_every_overall_state(self):
        self.verified_inventory()
        pir = self.create_pir()
        matched = self.assess_evidence(pir)
        self.assertEqual(matched["overall"], "MATCHED")
        self.assertEqual(matched["evidence_record_id"], self.evidence_id)
        self.assertEqual(matched["inventory_revision_state"], "VERIFIED")
        partial = self.assess_evidence(pir, pir_alignment="PARTIAL", telemetry_feasibility="PARTIAL")
        self.assertEqual(partial["overall"], "PARTIALLY_MATCHED")
        not_matched = self.assess_evidence(pir, applicability="NOT_MATCHED",
                                           pir_alignment="NOT_ALIGNED")
        self.assertEqual(not_matched["overall"], "NOT_MATCHED")

        customer, empty_pir = self.empty_customer_pir()
        unknown = self.assess_evidence(empty_pir, customer=customer, applicability="NOT_MATCHED",
                                       pir_alignment="NOT_ALIGNED",
                                       telemetry_feasibility="UNAVAILABLE", telemetry_scope=None)
        self.assertEqual(unknown["overall"], "UNKNOWN")
        self.assertEqual(unknown["reason_code"], "INVENTORY_MISSING")
        self.assertNotEqual(unknown["overall"], "NOT_MATCHED")

        listing = self.evidence_history()
        self.assertEqual(listing["total"], 3)
        self.assertEqual(set(listing["evidence"]), {
            "id", "provider_id", "tool_name", "object_type", "external_id", "version",
            "title", "state", "content_hash", "as_of", "retrieved_at", "freshness",
            "source_url", "license_class", "attribution", "truncated", "supersedes_id"})
        self.assertEqual(listing["evidence"]["id"], self.evidence_id)
        self.assertNotIn("body", listing["evidence"])
        self.assertNotIn("summary", listing["evidence"])
        self.assertNotIn("fields_json", listing["evidence"])
        self.assertNotIn("claims", listing["evidence"])

    def test_evidence_relevance_rejects_missing_tombstoned_and_invalid_requests(self):
        self.verified_inventory()
        pir = self.create_pir()
        for evidence in (str(uuid4()), self.tombstoned_evidence_id, "not-a-uuid"):
            with self.assertRaises(ContextError) as missing:
                self.evidence_history(evidence=evidence)
            self.assertEqual((missing.exception.status, missing.exception.detail),
                             (404, "Evidence record not found"))
        for field in ("evidence_record_id", "claim_id", "unknown"):
            with self.assertRaises(ContextError) as invalid:
                self.assess_evidence(pir, **{field: str(uuid4())})
            self.assertEqual(invalid.exception.status, 422)
        with self.assertRaises(ContextError) as no_pir:
            self.assess_evidence(pir, pir_id=None)
        self.assertEqual(no_pir.exception.status, 422)

        self.context.set_capability("admin", "analyst_b", "PIR_MANAGE", True)
        foreign_pir = self.context.create_pir("analyst_b", self.b, self.pir_body(decision="B PIR"))
        with self.assertRaises(ContextError) as foreign:
            self.assess_evidence(foreign_pir)
        self.assertEqual((foreign.exception.status, foreign.exception.detail), (404, "PIR not found"))
        other = self.create_pir(decision="Other PIR")
        with self.assertRaises(ContextError) as wrong_revision:
            self.assess_evidence(pir, pir_revision_id=other["revision"]["id"])
        self.assertEqual(wrong_revision.exception.status, 409)

    def test_evidence_relevance_isolates_customers_and_supersedes(self):
        self.verified_inventory()
        second_evidence = str(uuid4())
        self.evidence_records[second_evidence] = dict(
            self.evidence_records[self.evidence_id], id=second_evidence,
            external_id="TL-2026-0002")
        a_pir = self.create_pir()
        a_view = self.assess_evidence(a_pir)

        self.context.set_capability("admin", "analyst_b", "PIR_MANAGE", True)
        self.registry.set_grant("admin", self.b, "verifier", True)
        b_pir = self.context.create_pir("analyst_b", self.b, self.pir_body(decision="B PIR"))
        self.context.activate_pir_revision("verifier", self.b, b_pir["id"], b_pir["revision"]["id"])
        b_pir = self.context.get_pir("analyst_b", self.b, b_pir["id"])
        b_view = self.context.create_evidence_relevance_assessment(
            "analyst_b", self.b, self.evidence_id,
            self.evidence_body(b_pir, rationale="B assessment", telemetry_scope=None))

        self.assertEqual([item["id"] for item in self.evidence_history()["items"]], [a_view["id"]])
        b_listing = self.context.list_evidence_relevance("analyst_b", self.b, self.evidence_id)
        self.assertEqual([item["id"] for item in b_listing["items"]], [b_view["id"]])
        self.assertEqual(self.evidence_history(evidence=second_evidence)["items"], [])
        with self.assertRaises(ContextError) as cross_customer:
            self.context.create_evidence_relevance_assessment(
                "analyst_b", self.b, self.evidence_id,
                self.evidence_body(b_pir, supersedes_id=a_view["id"], telemetry_scope=None))
        self.assertEqual(cross_customer.exception.status, 422)

    def test_evidence_relevance_requires_pir_manage_and_audits_identifiers_only(self):
        self.verified_inventory()
        pir = self.create_pir()
        self.registry.set_grant("admin", self.a, "analyst_b", True)
        with self.assertRaises(ContextError) as denied:
            self.context.create_evidence_relevance_assessment(
                "analyst_b", self.a, self.evidence_id,
                self.evidence_body(pir, rationale="sensitive evidence rationale"))
        self.assertEqual(denied.exception.status, 403)
        created = self.context.create_evidence_relevance_assessment(
            "analyst_a", self.a, self.evidence_id,
            self.evidence_body(pir, rationale="sensitive evidence rationale"),
            request_id="cti31-evidence-create")
        self.context.list_evidence_relevance(
            "analyst_a", self.a, self.evidence_id, request_id="cti31-evidence-list")
        events = self.context.audit_events("admin", customer_id=self.a)["items"]
        serialized = json.dumps(events)
        self.assertNotIn("sensitive evidence rationale", serialized)
        allowed = [event for event in events if event["action"] == "relevance.create"
                   and event["decision"] == "allow"
                   and event["request_id"] == "cti31-evidence-create"]
        self.assertEqual({(event["entity_type"], event["entity_id"]) for event in allowed},
                         {("relevance_assessment", created["id"])})
        reads = [event for event in events if event["action"] == "relevance.list"
                 and event["decision"] == "allow"
                 and event["request_id"] == "cti31-evidence-list"]
        self.assertEqual({(event["entity_type"], event["entity_id"]) for event in reads},
                         {("evidence_record", self.evidence_id)})
        self.assertTrue(all(event["customer_id"] == self.a for event in allowed + reads))

    def test_evidence_relevance_without_shared_library_returns_503(self):
        self.verified_inventory()
        pir = self.create_pir()
        isolated = CustomerContext(self.root / "isolated.db", USERS.get, self.registry.open,
                                   now=lambda: self.now,
                                   grant_lookup=self.registry.administration)
        with self.assertRaises(ContextError) as unavailable:
            isolated.list_evidence_relevance("analyst_a", self.a, self.evidence_id)
        self.assertEqual((unavailable.exception.status, unavailable.exception.detail),
                         (503, "Evidence library unavailable"))
        isolated.set_capability("admin", "analyst_a", "PIR_MANAGE", True)
        with self.assertRaises(ContextError) as write_unavailable:
            isolated.create_evidence_relevance_assessment(
                "analyst_a", self.a, self.evidence_id, self.evidence_body(pir))
        self.assertEqual(write_unavailable.exception.status, 503)

    def test_no_inventory_downgrades_not_matched_and_orders_reason_codes(self):
        draft = self.create_pir(active=False)
        assessment = self.assess(draft, pir_revision_id=draft["revision"]["id"],
                                 applicability="NOT_MATCHED", pir_alignment="NOT_ALIGNED",
                                 telemetry_feasibility="UNAVAILABLE", rationale="quiet window, no events")
        self.assertEqual(assessment["recorded"], {"applicability": "NOT_MATCHED", "pir_alignment": "NOT_ALIGNED",
                                                  "telemetry_feasibility": "UNAVAILABLE"})
        self.assertEqual(assessment["effective"], {"applicability": "UNKNOWN", "pir_alignment": "UNKNOWN",
                                                   "telemetry_feasibility": "UNKNOWN"})
        self.assertEqual((assessment["overall"], assessment["reason_code"]), ("UNKNOWN", "INVENTORY_MISSING"))
        self.assertEqual(assessment["reason_codes"], ["INVENTORY_MISSING", "PIR_NOT_ACTIVE"])
        self.assertIsNone(assessment["inventory_revision_id"])
        self.assertEqual(assessment["inventory_revision_state"], "MISSING")

        active = self.create_pir()
        only_missing = self.assess(active)
        self.assertEqual(only_missing["reason_codes"], ["INVENTORY_MISSING"])
        self.assertEqual(only_missing["effective"]["pir_alignment"], "ALIGNED")
        self.assertEqual(only_missing["overall"], "UNKNOWN")

        self.context.create_inventory_revision("analyst_a", self.a, self.inventory_body())
        draft_only = self.assess(active)
        self.assertEqual(draft_only["inventory_revision_state"], "MISSING")
        self.assertEqual(draft_only["reason_codes"], ["INVENTORY_MISSING"])

    def test_stale_inventory_forces_unknown_with_inventory_stale(self):
        revision = self.verified_inventory()
        pir = self.create_pir()
        self.now = self.now + timedelta(days=91)
        assessment = self.assess(pir)
        self.assertEqual(assessment["reason_codes"], ["INVENTORY_STALE"])
        self.assertEqual(assessment["reason_code"], "INVENTORY_STALE")
        self.assertEqual(assessment["effective"], {"applicability": "UNKNOWN", "pir_alignment": "ALIGNED",
                                                   "telemetry_feasibility": "UNKNOWN"})
        self.assertEqual(assessment["overall"], "UNKNOWN")
        self.assertEqual(assessment["inventory_revision_id"], revision["id"])
        self.assertEqual(assessment["inventory_revision_state"], "STALE")

    def test_telemetry_scope_is_required_for_a_trusted_value(self):
        pir = self.create_pir()
        self.verified_inventory()
        no_scope = self.assess(pir, telemetry_feasibility="AVAILABLE")
        self.assertEqual(no_scope["recorded"]["telemetry_feasibility"], "AVAILABLE")
        self.assertEqual(no_scope["effective"]["telemetry_feasibility"], "UNKNOWN")
        self.assertEqual(no_scope["reason_codes"], ["TELEMETRY_UNOBSERVED"])
        self.assertEqual(no_scope["overall"], "UNKNOWN")
        self.assertIsNone(no_scope["telemetry_scope"])

        pending = self.create_pir(active=False)
        inactive = self.assess(pending, pir_revision_id=pending["revision"]["id"])
        self.assertEqual(inactive["reason_codes"], ["TELEMETRY_UNOBSERVED", "PIR_NOT_ACTIVE"])

        scoped = self.assess(pir, telemetry_feasibility="PARTIAL", telemetry_scope=self.scope())
        self.assertEqual(scoped["effective"]["telemetry_feasibility"], "PARTIAL")
        self.assertEqual(scoped["reason_codes"], [])
        self.assertEqual(scoped["telemetry_scope"], self.scope())

    def test_telemetry_scope_must_match_a_recorded_observation(self):
        pir = self.create_pir()
        self.verified_inventory(second_binding=True)
        second = self.scope(domain_id=self.values["spare"]["id"],
                            log_source_type_id=self.values["spare_log_source"]["id"])
        unobserved = self.assess(pir, telemetry_feasibility="AVAILABLE", telemetry_scope=second)
        self.assertEqual(unobserved["inventory_revision_state"], "VERIFIED")
        self.assertEqual(unobserved["effective"]["telemetry_feasibility"], "UNKNOWN")
        self.assertEqual(unobserved["reason_codes"], ["TELEMETRY_UNOBSERVED"])
        self.assertEqual(unobserved["telemetry_scope"], second)

        self.verified_inventory(state="AVAILABLE", note="")
        unverified = self.assess(pir, telemetry_feasibility="UNAVAILABLE", telemetry_scope=self.scope())
        self.assertEqual(unverified["recorded"]["telemetry_feasibility"], "UNAVAILABLE")
        self.assertEqual(unverified["effective"]["telemetry_feasibility"], "UNKNOWN")
        self.assertEqual(unverified["reason_codes"], ["TELEMETRY_UNVERIFIED"])

        self.verified_inventory(state="UNAVAILABLE", note="collector observed no events for this DSM")
        explicit = self.assess(pir, telemetry_feasibility="UNAVAILABLE", telemetry_scope=self.scope())
        self.assertEqual(explicit["effective"]["telemetry_feasibility"], "UNAVAILABLE")
        self.assertEqual(explicit["effective"]["applicability"], "MATCHED")
        self.assertEqual(explicit["reason_codes"], [])

    def test_telemetry_unavailable_requires_all_matching_observations_unavailable(self):
        second = self.context.create_event_category("admin", self.values["one"]["id"], "net", "Network", None)
        body = self.inventory_body(state="UNAVAILABLE", note="collector observed no events")
        body["event_categories"].append({"event_category_id": second["id"]})
        body["telemetry"].append({
            "instance_id": self.values["one"]["id"], "domain_id": self.values["domain"]["id"],
            "log_source_type_id": self.values["log_source"]["id"],
            "event_category_id": second["id"], "state": "AVAILABLE", "note": ""})
        draft = self.context.create_inventory_revision("analyst_a", self.a, body)
        self.context.verify_inventory_revision("verifier", self.a, draft["id"], "VERIFIED", "checked")
        pir = self.create_pir()
        assessment = self.assess(pir, telemetry_feasibility="UNAVAILABLE", telemetry_scope=self.scope())
        self.assertEqual(assessment["effective"]["telemetry_feasibility"], "UNKNOWN")
        self.assertEqual(assessment["reason_codes"], ["TELEMETRY_UNVERIFIED"])

    def test_event_category_does_not_narrow_telemetry_scope(self):
        second = self.context.create_event_category("admin", self.values["one"]["id"], "net", "Network", None)
        body = self.inventory_body(state="UNAVAILABLE", note="collector observed no events")
        body["event_categories"].append({"event_category_id": second["id"]})
        draft = self.context.create_inventory_revision("analyst_a", self.a, body)
        self.context.verify_inventory_revision("verifier", self.a, draft["id"], "VERIFIED", "checked")
        pir = self.create_pir()
        scope = self.scope(event_category_id=second["id"])
        assessment = self.assess(pir, telemetry_feasibility="UNAVAILABLE", telemetry_scope=scope)
        self.assertEqual(assessment["effective"]["telemetry_feasibility"], "UNAVAILABLE")
        self.assertEqual(assessment["reason_codes"], [])

    def test_telemetry_scope_is_validated_against_the_recorded_revision(self):
        pir = self.create_pir()
        self.verified_inventory()
        invalid_scopes = (
            {"instance_id": str(uuid4())},
            {"domain_id": str(uuid4())},
            {"log_source_type_id": str(uuid4())},
            {"event_category_id": str(uuid4())},
            {"instance_id": "not-a-uuid"},
            {"domain_id": "not-a-uuid"},
            {"log_source_type_id": "not-a-uuid"},
            {"event_category_id": "not-a-uuid"},
            {"instance_id": self.values["one"]["id"]},
            {"instance_id": self.values["one"]["id"], "domain_id": self.values["domain"]["id"]},
            {"unknown": "value"},
        )
        for invalid in invalid_scopes:
            with self.subTest(invalid=invalid), self.assertRaises(ContextError) as rejected:
                self.context.create_relevance_assessment(
                    "analyst_a", self.a, pir["id"],
                    self.relevance(telemetry_scope=invalid))
            self.assertEqual(rejected.exception.status, 422)
        with self.assertRaises(ContextError) as mismatched:
            self.context.create_relevance_assessment(
                "analyst_a", self.a, pir["id"],
                self.relevance(telemetry_scope=self.scope(
                    instance_id=str(uuid4()),
                    domain_id=self.values["spare"]["id"],
                    log_source_type_id=self.values["spare_log_source"]["id"])))
        self.assertEqual(mismatched.exception.status, 422)

    def test_telemetry_scope_without_inventory_stays_missing(self):
        pir = self.create_pir()
        assessment = self.assess(pir, telemetry_feasibility="AVAILABLE", telemetry_scope=self.scope())
        self.assertEqual(assessment["inventory_revision_state"], "MISSING")
        self.assertEqual(assessment["effective"]["telemetry_feasibility"], "UNKNOWN")
        self.assertEqual(assessment["reason_codes"], ["INVENTORY_MISSING"])
        self.assertEqual(assessment["telemetry_scope"], self.scope())

    def test_not_matched_requires_rationale_and_is_downgraded_without_inventory(self):
        self.verified_inventory()
        pir = self.create_pir()
        for rationale in ("", "   ", None):
            body = self.relevance(applicability="NOT_MATCHED")
            if rationale is None:
                body.pop("rationale")
            else:
                body["rationale"] = rationale
            with self.subTest(rationale=rationale), self.assertRaises(ContextError) as rejected:
                self.context.create_relevance_assessment("analyst_a", self.a, pir["id"], body)
            self.assertEqual(rejected.exception.status, 422)
        with self.assertRaises(ContextError) as partial:
            self.context.create_relevance_assessment(
                "analyst_a", self.a, pir["id"],
                {"claim_id": str(uuid4()), "applicability": "PARTIALLY_MATCHED", "pir_alignment": "PARTIAL",
                 "telemetry_feasibility": "PARTIAL", "rationale": ""})
        self.assertEqual(partial.exception.status, 422)

        customer, empty_pir = self.empty_customer_pir()
        downgraded = self.assess(empty_pir, customer=customer, applicability="NOT_MATCHED",
                                 pir_alignment="NOT_ALIGNED", telemetry_feasibility="UNAVAILABLE",
                                 rationale="no matching events were observed")
        self.assertEqual(downgraded["effective"]["applicability"], "UNKNOWN")
        self.assertEqual(downgraded["overall"], "UNKNOWN")
        self.assertEqual(downgraded["reason_codes"], ["INVENTORY_MISSING"])

    def test_inactive_or_non_active_pir_forces_alignment_unknown(self):
        self.verified_inventory()
        active = self.create_pir()
        second = self.context.create_pir_revision("analyst_a", self.a, active["id"],
                                                  self.pir_body(decision="Revised decision"))
        self.context.activate_pir_revision("verifier", self.a, active["id"], second["revision"]["id"])
        stale_revision = self.assess(active, pir_revision_id=active["revision"]["id"],
                                     telemetry_scope=self.scope())
        self.assertEqual(stale_revision["effective"]["pir_alignment"], "UNKNOWN")
        self.assertEqual(stale_revision["reason_codes"], ["PIR_NOT_ACTIVE"])

        draft = self.create_pir(active=False)
        scheduled = self.create_pir(valid_from="2027-05-01", valid_until="2027-09-01")
        expired = self.create_pir()
        retired = self.create_pir(decision="Retired decision")
        self.context.retire_pir("verifier", self.a, retired["id"])
        self.now = datetime(2027, 4, 1, 12, 0, tzinfo=timezone.utc)
        self.verified_inventory()
        for label, pir, revision in (
                ("draft", draft, draft["revision"]["id"]),
                ("scheduled", scheduled, scheduled["active_revision_id"]),
                ("expired", expired, expired["active_revision_id"]),
                ("retired", retired, retired["active_revision_id"])):
            with self.subTest(pir=label):
                assessment = self.assess(pir, pir_revision_id=revision, applicability="MATCHED",
                                         pir_alignment="ALIGNED", telemetry_feasibility="PARTIAL",
                                         telemetry_scope=self.scope())
                self.assertEqual(assessment["effective"], {"applicability": "MATCHED",
                                                           "pir_alignment": "UNKNOWN",
                                                           "telemetry_feasibility": "PARTIAL"})
                self.assertEqual((assessment["overall"], assessment["reason_codes"]),
                                 ("UNKNOWN", ["PIR_NOT_ACTIVE"]))

    def test_inventory_revision_is_recorded_and_superseded_after_new_verification(self):
        first = self.verified_inventory()
        pir = self.create_pir()
        assessment = self.assess(pir)
        self.assertEqual((assessment["inventory_revision_id"], assessment["inventory_revision_state"]),
                         (first["id"], "VERIFIED"))
        second = self.verified_inventory()
        self.assertEqual(second["revision"], 2)
        superseded = [item for item in self.history(pir)["items"] if item["id"] == assessment["id"]][0]
        self.assertEqual((superseded["inventory_revision_id"], superseded["inventory_revision_state"]),
                         (first["id"], "SUPERSEDED"))
        newer = self.assess(pir)
        self.assertEqual((newer["inventory_revision_id"], newer["inventory_revision_state"]),
                         (second["id"], "VERIFIED"))
        correction = self.assess(pir, supersedes_id=assessment["id"])
        self.assertEqual(correction["supersedes_id"], assessment["id"])

    def test_effective_uses_the_recorded_inventory_revision(self):
        pir = self.create_pir()
        without = self.assess(pir, telemetry_feasibility="AVAILABLE")
        self.assertEqual(without["inventory_revision_state"], "MISSING")
        self.verified_inventory()
        old = [item for item in self.history(pir)["items"] if item["id"] == without["id"]][0]
        self.assertIsNone(old["inventory_revision_id"])
        self.assertEqual(old["inventory_revision_state"], "MISSING")
        self.assertEqual(old["effective"], {"applicability": "UNKNOWN", "pir_alignment": "ALIGNED",
                                            "telemetry_feasibility": "UNKNOWN"})
        self.assertEqual(old["reason_codes"], ["INVENTORY_MISSING"])
        self.assertEqual(old["overall"], "UNKNOWN")

    def test_superseded_rows_keep_their_own_revision_evidence(self):
        first = self.verified_inventory(state="UNAVAILABLE", note="collector observed no events for this DSM")
        pir = self.create_pir()
        assessed = self.assess(pir, telemetry_feasibility="UNAVAILABLE", telemetry_scope=self.scope())
        self.assertEqual((assessed["inventory_revision_id"], assessed["inventory_revision_state"]),
                         (first["id"], "VERIFIED"))
        self.assertEqual(assessed["effective"]["telemetry_feasibility"], "UNAVAILABLE")
        second = self.verified_inventory(state="PARTIAL", note="process creation only")
        self.assertEqual(second["revision"], 2)
        old = [item for item in self.history(pir)["items"] if item["id"] == assessed["id"]][0]
        self.assertEqual(old["inventory_revision_state"], "SUPERSEDED")
        self.assertEqual(old["effective"]["telemetry_feasibility"], "UNAVAILABLE")
        self.assertEqual(old["reason_codes"], [])
        self.assertEqual(old["overall"], "PARTIALLY_MATCHED")

        self.now = self.now + timedelta(days=91)
        stale = [item for item in self.history(pir)["items"] if item["id"] == assessed["id"]][0]
        self.assertEqual(stale["inventory_revision_state"], "SUPERSEDED")
        self.assertEqual(stale["reason_codes"], ["INVENTORY_STALE"])
        self.assertEqual(stale["effective"]["telemetry_feasibility"], "UNKNOWN")

    def test_payload_validation_and_unknown_keys_are_rejected(self):
        self.verified_inventory()
        pir = self.create_pir()
        for invalid in (
                {"claim_id": None, "evidence_record_id": None},
                {"claim_id": str(uuid4()), "evidence_record_id": str(uuid4())},
                {"claim_id": "not-a-uuid"},
                {"evidence_record_id": "not-a-uuid"},
                {"applicability": "BOGUS"},
                {"pir_alignment": "BOGUS"},
                {"telemetry_feasibility": "BOGUS"},
                {"supersedes_id": "not-a-uuid"},
                {"supersedes_id": str(uuid4())},
                {"pir_revision_id": "not-a-uuid"},
                {"unknown": "value"},
                {"rationale": "x" * 2001}):
            with self.subTest(invalid=invalid), self.assertRaises(ContextError) as rejected:
                self.context.create_relevance_assessment("analyst_a", self.a, pir["id"],
                                                         {**self.relevance(), **invalid})
            self.assertEqual(rejected.exception.status, 422)
        with self.assertRaises(ContextError) as foreign_revision:
            self.context.create_relevance_assessment("analyst_a", self.a, pir["id"],
                                                     self.relevance(pir_revision_id=str(uuid4())))
        self.assertEqual(foreign_revision.exception.status, 409)
        evidence = self.assess(pir, claim_id=None, evidence_record_id=str(uuid4()))
        self.assertIsNone(evidence["claim_id"])
        self.assertIsNotNone(evidence["evidence_record_id"])

    def test_relevance_rows_are_append_only_and_scope_bound(self):
        self.verified_inventory()
        pir = self.create_pir()
        assessment = self.assess(pir)
        customer, foreign_pir = self.empty_customer_pir()
        foreign = self.assess(foreign_pir, customer=customer)
        foreign_draft = self.context.create_inventory_revision("analyst_a", customer, self.inventory_body())
        foreign_revision = self.context.verify_inventory_revision(
            "verifier", customer, foreign_draft["id"], "VERIFIED", "checked against console export")
        with closing(sqlite3.connect(self.context_path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE relevance_assessments SET rationale='rewritten' WHERE id=?",
                           (assessment["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM relevance_assessments WHERE id=?", (assessment["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT OR REPLACE INTO relevance_assessments(id,customer_id,pir_revision_id,"
                           "evidence_record_id,claim_id,applicability,pir_alignment,telemetry_feasibility,"
                           "rationale,inventory_revision_id,reason_code,supersedes_id,created_at,created_by) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (assessment["id"], self.a, pir["revision"]["id"], None, str(uuid4()), "MATCHED",
                            "ALIGNED", "AVAILABLE", "rewritten", None, None, None,
                            assessment["created_at"], "intruder"))
            for evidence, claim in ((None, None), (str(uuid4()), str(uuid4()))):
                with self.subTest(evidence=evidence, claim=claim), self.assertRaises(sqlite3.IntegrityError):
                    db.execute("INSERT INTO relevance_assessments(id,customer_id,pir_revision_id,"
                               "evidence_record_id,claim_id,applicability,pir_alignment,telemetry_feasibility,"
                               "rationale,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (str(uuid4()), self.a, pir["revision"]["id"], evidence, claim, "MATCHED",
                                "ALIGNED", "AVAILABLE", "note", self.context.now(), "analyst_a"))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO relevance_assessments(id,customer_id,pir_revision_id,claim_id,"
                           "applicability,pir_alignment,telemetry_feasibility,rationale,created_at,created_by) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid4()), self.a, foreign_pir["active_revision"]["id"], str(uuid4()), "MATCHED",
                            "ALIGNED", "AVAILABLE", "note", self.context.now(), "analyst_a"))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO relevance_assessments(id,customer_id,pir_revision_id,claim_id,"
                           "applicability,pir_alignment,telemetry_feasibility,rationale,supersedes_id,"
                           "created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid4()), customer, foreign_pir["active_revision"]["id"], str(uuid4()), "MATCHED",
                            "ALIGNED", "AVAILABLE", "note", assessment["id"], self.context.now(), "analyst_a"))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO relevance_assessments(id,customer_id,pir_revision_id,claim_id,"
                           "applicability,pir_alignment,telemetry_feasibility,rationale,inventory_revision_id,"
                           "created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid4()), self.a, pir["revision"]["id"], str(uuid4()), "MATCHED",
                            "ALIGNED", "AVAILABLE", "note", foreign_revision["id"],
                            self.context.now(), "analyst_a"))
        self.assertEqual(self.context.get_pir("analyst_a", self.a, pir["id"])["status"], "ACTIVE")
        self.assertEqual(self.history(pir)["items"][0]["rationale"], "claim matches P1 scope")

    def test_relevance_history_paginates_and_isolates_customers(self):
        self.verified_inventory()
        first = self.create_pir(decision="First PIR")
        second = self.create_pir(decision="Second PIR")
        older = self.assess(first)
        newer = self.assess(first)
        self.assess(second)
        listing = self.history(first)
        self.assertEqual(listing["total"], 2)
        self.assertEqual([item["id"] for item in listing["items"]], [newer["id"], older["id"]])
        page = self.history(first, limit=1, offset=1)
        self.assertEqual((page["total"], [item["id"] for item in page["items"]]), (2, [older["id"]]))
        for limit, offset in ((0, 0), (101, 0), (True, 0), (50, -1)):
            with self.subTest(limit=limit, offset=offset), self.assertRaises(ContextError) as invalid:
                self.history(first, limit=limit, offset=offset)
            self.assertEqual(invalid.exception.status, 422)

        for customer in (self.b, str(uuid4()), "not-a-uuid"):
            with self.assertRaises(RegistryError) as denied:
                self.history(first, customer=customer)
            self.assertEqual((denied.exception.status, denied.exception.detail), (404, "Customer not found"))
            with self.assertRaises(RegistryError) as denied_write:
                self.context.create_relevance_assessment("analyst_a", customer, first["id"], self.relevance())
            self.assertEqual(denied_write.exception.status, 404)

        with self.assertRaises(ContextError) as missing_pir:
            self.history({"id": str(uuid4())})
        self.assertEqual(missing_pir.exception.status, 404)
        self.context.set_capability("admin", "analyst_b", "PIR_MANAGE", True)
        foreign_pir = self.context.create_pir("analyst_b", self.b, self.pir_body(decision="B PIR"))
        with self.assertRaises(ContextError) as foreign:
            self.history(foreign_pir)
        self.assertEqual(foreign.exception.status, 404)
        with self.assertRaises(ContextError) as wrong_revision:
            self.assess(first, pir_revision_id=second["revision"]["id"])
        self.assertEqual(wrong_revision.exception.status, 409)

        pending = self.create_pir(active=False)
        with self.assertRaises(ContextError) as no_active:
            self.assess(pending)
        self.assertEqual(no_active.exception.status, 409)

    def test_relevance_requires_pir_manage_and_audits_identifiers_only(self):
        self.verified_inventory()
        pir = self.create_pir()
        self.registry.set_grant("admin", self.a, "analyst_b", True)
        with self.assertRaises(ContextError) as denied:
            self.context.create_relevance_assessment("analyst_b", self.a, pir["id"],
                                                     self.relevance(rationale="sensitive rationale"))
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(self.context.list_relevance_assessments("analyst_b", self.a, pir["id"])["total"], 0)

        created = self.context.create_relevance_assessment(
            "analyst_a", self.a, pir["id"],
            self.relevance(rationale="sensitive rationale", claim_id=str(uuid4())),
            request_id="cti26-relevance-create")
        self.context.list_relevance_assessments("analyst_a", self.a, pir["id"],
                                                request_id="cti26-relevance-read")
        events = self.context.audit_events("admin", customer_id=self.a)["items"]
        serialized = json.dumps(events)
        self.assertNotIn("sensitive rationale", serialized)
        allowed = [event for event in events
                   if event["action"] == "relevance.create" and event["decision"] == "allow"]
        self.assertEqual({(event["entity_type"], event["entity_id"], event["revision"]) for event in allowed},
                         {("relevance_assessment", created["id"], 1)})
        self.assertTrue(any(event["request_id"] == "cti26-relevance-create" for event in allowed))
        refused = [event for event in events
                   if event["action"] == "relevance.create" and event["decision"] == "deny"]
        self.assertEqual({(event["actor_id"], event["reason_code"]) for event in refused},
                         {("analyst_b", "CAPABILITY_REQUIRED")})
        reads = [event for event in events if event["action"] == "relevance.list" and event["decision"] == "allow"]
        self.assertTrue(reads)
        self.assertTrue(all(event["entity_type"] == "pir_revision" for event in reads))
        self.assertTrue(any(event["request_id"] == "cti26-relevance-read" for event in reads))

    def test_relevance_audit_failure_prevents_returning_private_content(self):
        self.verified_inventory()
        pir = self.create_pir()
        self.assess(pir, rationale="private reasoning")
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("CREATE TRIGGER fixture_relevance_audit_failure BEFORE INSERT ON context_audit "
                       "WHEN NEW.action='relevance.list' AND NEW.decision='allow' "
                       "BEGIN SELECT RAISE(ABORT,'fixture audit unavailable'); END")
        with self.assertRaises(sqlite3.Error):
            self.history(pir)
        with closing(sqlite3.connect(self.context_path)) as db, db:
            db.execute("DROP TRIGGER fixture_relevance_audit_failure")

    def test_relevance_schema_is_version_one_append_only_and_credential_free(self):
        with closing(sqlite3.connect(self.context_path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            columns = {row[1] for row in db.execute("PRAGMA table_info(relevance_assessments)")}
            triggers = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
            indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertTrue({"id", "customer_id", "pir_revision_id", "evidence_record_id", "claim_id",
                         "applicability", "pir_alignment", "telemetry_feasibility", "rationale",
                         "inventory_revision_id", "reason_code", "supersedes_id", "created_at",
                         "created_by", "telemetry_instance_id", "telemetry_domain_id",
                         "telemetry_log_source_type_id", "telemetry_event_category_id"} <= columns)
        self.assertLessEqual({"relevance_assessments_update_immutable",
                              "relevance_assessments_delete_immutable"}, triggers)
        self.assertIn("relevance_assessments_pir", indexes)
        self.assertFalse({column for column in columns
                          if any(word in column.lower() for word in ("token", "password", "secret", "api_key"))})


class SchemaEnsureTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name) / "private"
        self.now = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
        self.registry = CustomerRegistry(self.root / "registry.db", USERS.get)
        self.registry.set_create_permission("admin", "analyst_a", True)
        self.a = self.registry.create("analyst_a", "Synthetic A", "private fixture A")["id"]
        self.registry.set_grant("admin", self.a, "verifier", True)

    def tearDown(self):
        self.folder.cleanup()

    @staticmethod
    def legacy_statements(include_relevance=True, scope_columns=True):
        statements = []
        for statement in SCHEMA:
            relevance = statement.startswith("CREATE ") and "relevance_assessments" in statement
            if relevance and not include_relevance:
                continue
            if relevance and not scope_columns:
                if "relevance_assessments_inventory_scope_insert" in statement:
                    continue
                statement = statement.replace(
                    ", telemetry_instance_id TEXT, telemetry_domain_id TEXT, "
                    "telemetry_log_source_type_id TEXT, telemetry_event_category_id TEXT", "")
                statement = statement.replace(
                    ", CHECK((telemetry_instance_id IS NULL) = (telemetry_domain_id IS NULL) "
                    "AND (telemetry_instance_id IS NULL) = (telemetry_log_source_type_id IS NULL))", "")
            statements.append(statement)
        return statements

    def make_legacy(self, path, **options):
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            for statement in self.legacy_statements(**options):
                db.execute(statement)
            db.execute("PRAGMA user_version=1")
        return path

    def open_context(self, path):
        return CustomerContext(path, USERS.get, self.registry.open, now=lambda: self.now,
                               grant_lookup=self.registry.administration)

    @staticmethod
    def schema_audit(path):
        with closing(sqlite3.connect(path)) as db:
            return db.execute("SELECT actor_id,action,customer_id,entity_type,entity_id,decision,request_id "
                              "FROM context_audit WHERE action='schema.ensure' ORDER BY sequence").fetchall()

    @staticmethod
    def pir_body(**changes):
        values = {
            "decision": "Decide whether to fund EDR coverage for the finance segment",
            "question": "Which finance-segment hosts lack process-lineage telemetry?",
            "priority": "P1",
            "valid_from": "2026-11-01",
            "valid_until": "2027-03-01",
            "review_interval_days": 30,
            "rationale": "Budget decision due in Q1",
        }
        values.update(changes)
        return values

    def enable(self, context):
        for capability, target in (("INVENTORY_MANAGE", "analyst_a"), ("INVENTORY_VERIFY", "verifier"),
                                   ("PIR_MANAGE", "analyst_a"), ("PIR_APPROVE", "analyst_a"),
                                   ("PIR_APPROVE", "verifier")):
            context.set_capability("admin", target, capability, True)

    def test_version_one_store_without_relevance_is_upgraded_once(self):
        path = self.make_legacy(self.root / "main" / "context.db", include_relevance=False)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO context_permissions VALUES('sentinel','PIR_MANAGE',1)")
        context = self.open_context(path)
        with closing(sqlite3.connect(path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            triggers = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertIn("relevance_assessments", tables)
            self.assertIn("relevance_assessments_inventory_scope_insert", triggers)
            self.assertEqual(db.execute("SELECT enabled FROM context_permissions WHERE user_id='sentinel'").fetchone()[0], 1)
        audit = self.schema_audit(path)
        self.assertEqual(len(audit), 1)
        self.assertEqual(tuple(audit[0])[:6], ("system", "schema.ensure", None, "schema", "1", "allow"))
        self.assertTrue(audit[0][6])

        self.enable(context)
        pir = context.create_pir("analyst_a", self.a, self.pir_body())
        context.activate_pir_revision("verifier", self.a, pir["id"], pir["revision"]["id"])
        created = context.create_relevance_assessment("analyst_a", self.a, pir["id"], {
            "claim_id": str(uuid4()), "applicability": "MATCHED", "pir_alignment": "ALIGNED",
            "telemetry_feasibility": "AVAILABLE", "rationale": "upgrade check"})
        self.assertEqual(created["inventory_revision_state"], "MISSING")
        self.assertEqual(context.list_relevance_assessments("analyst_a", self.a, pir["id"])["total"], 1)

        restarted = self.open_context(path)
        self.assertEqual(len(self.schema_audit(path)), 1)
        self.assertEqual(restarted.list_relevance_assessments("analyst_a", self.a, pir["id"])["total"], 1)

    def test_version_one_store_without_scope_columns_is_upgraded_once(self):
        path = self.make_legacy(self.root / "scope" / "context.db", include_relevance=True, scope_columns=False)
        context = self.open_context(path)
        with closing(sqlite3.connect(path)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(relevance_assessments)")}
            triggers = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        self.assertTrue({"telemetry_instance_id", "telemetry_domain_id", "telemetry_log_source_type_id",
                         "telemetry_event_category_id"} <= columns)
        self.assertIn("relevance_assessments_inventory_scope_insert", triggers)
        self.assertEqual(len(self.schema_audit(path)), 1)

        self.enable(context)
        one = context.create_instance("admin", "Synthetic Console 1", "EU managed console")
        domain = context.create_domain("admin", one["id"], "Events")
        log_source = context.create_log_source("admin", one["id"], "Windows Security", "Windows Security")
        category = context.create_event_category("admin", one["id"], "auth", "Authentication")
        draft = context.create_inventory_revision("analyst_a", self.a, {
            "source_note": "legacy upgrade check",
            "bindings": [{"instance_id": one["id"], "domain_id": domain["id"]}],
            "log_sources": [{"log_source_type_id": log_source["id"]}],
            "event_categories": [{"event_category_id": category["id"]}],
            "telemetry": [{"instance_id": one["id"], "domain_id": domain["id"],
                           "log_source_type_id": log_source["id"],
                           "event_category_id": category["id"], "state": "PARTIAL",
                           "note": "process creation only"}]})
        context.verify_inventory_revision("verifier", self.a, draft["id"], "VERIFIED", "checked")
        pir = context.create_pir("analyst_a", self.a, self.pir_body())
        context.activate_pir_revision("verifier", self.a, pir["id"], pir["revision"]["id"])
        scope = {"instance_id": one["id"], "domain_id": domain["id"],
                 "log_source_type_id": log_source["id"], "event_category_id": category["id"]}
        created = context.create_relevance_assessment("analyst_a", self.a, pir["id"], {
            "claim_id": str(uuid4()), "applicability": "MATCHED", "pir_alignment": "ALIGNED",
            "telemetry_feasibility": "PARTIAL", "rationale": "upgrade check", "telemetry_scope": scope})
        self.assertEqual(created["telemetry_scope"], scope)
        self.assertEqual(created["effective"]["telemetry_feasibility"], "PARTIAL")
        self.assertEqual(created["reason_codes"], [])
        self.assertEqual(context.list_relevance_assessments("analyst_a", self.a, pir["id"])["total"], 1)

        self.open_context(path)
        self.assertEqual(len(self.schema_audit(path)), 1)

    def test_current_store_open_does_not_write_a_schema_audit(self):
        path = self.root / "fresh" / "context.db"
        self.open_context(path)
        self.assertEqual(self.schema_audit(path), [])
        self.open_context(path)
        self.assertEqual(self.schema_audit(path), [])


if __name__ == "__main__":
    unittest.main()
