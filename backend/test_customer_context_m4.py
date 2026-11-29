"""Synthetic M4.3 business impact and customer assessment list contracts.

No providers, sockets, model calls or live QRadar are attempted. The HTTP
boundary is exercised with a deterministic workforce dependency over the real
M2 router; authentication itself is covered by the existing M1/M2 HTTP suite.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import deployment_config
from customer_context import CustomerContext, ContextError, SCHEMA
from customer_context_routes import build_router as build_context_router
from customer_registry import CustomerRegistry
from customer_registry_routes import registry_response_policy


FIXED_NOW = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
FORBIDDEN_KEY = re.compile(r"score|average|percent|probability|combined|rating_value",
                           re.IGNORECASE)
USERS = {
    "admin": {"id": "admin", "username": "admin", "role": "admin", "is_active": 1},
    "analyst_a": {"id": "analyst_a", "username": "analyst_a", "role": "analyst", "is_active": 1},
    "analyst_b": {"id": "analyst_b", "username": "analyst_b", "role": "analyst", "is_active": 1},
    "verifier": {"id": "verifier", "username": "verifier", "role": "analyst", "is_active": 1},
}
BUSINESS_VALUES = ("MATCHED", "PARTIALLY_MATCHED", "NOT_MATCHED", "UNKNOWN")
BUSINESS_ELEMENTS = ("ASSET_CLASS", "PROCESS", "REVENUE", "OBLIGATION", "SAFETY", "NONE")


def current_user(request: Request):
    token = request.headers.get("Authorization", "")
    if not token.startswith("Bearer "):
        raise HTTPException(401, "Verified workforce session required")
    user = USERS.get(token[7:])
    if user is None:
        raise HTTPException(401, "Verified workforce session required")
    return dict(user, mode="server")


def auth(name):
    return {"Authorization": "Bearer " + name}


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


class M4Fixture(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name) / "private"
        self.now = FIXED_NOW
        self.registry = CustomerRegistry(self.root / "registry.db", USERS.get)
        self.evidence_id = str(uuid4())
        self.evidence = {
            "id": self.evidence_id, "provider_id": "threadlinqs", "tool_name": "get_threat",
            "object_type": "THREAT", "external_id": "TL-2026-0001", "version": 1,
            "title": "Synthetic shared threat", "state": "ACTIVE",
            "content_hash": "a" * 64, "as_of": "2026-11-26T12:00:00Z",
            "retrieved_at": FIXED_NOW.isoformat(), "freshness": {"freshness": []},
            "source_url": "https://intel.threadlinqs.com/threat/TL-2026-0001",
            "license_class": "QUOTE_CITE_ATTRIBUTION",
            "attribution": "Threadlinqs Intelligence",
            "truncated": False, "supersedes_id": None,
            "body": "private body", "summary": "private summary",
            "fields_json": "{}", "claims": [{"id": str(uuid4())}],
        }
        self.context = CustomerContext(self.root / "context.db", USERS.get, self.registry.open,
                                       max_age_days=90, now=lambda: self.now,
                                       evidence_lookup=self.lookup_evidence)
        self.registry.set_create_permission("admin", "analyst_a", True)
        self.registry.set_create_permission("admin", "analyst_b", True)
        self.a = self.registry.create("analyst_a", "Synthetic A", "fixture A")["id"]
        self.b = self.registry.create("analyst_b", "Synthetic B", "fixture B")["id"]
        self.registry.set_grant("admin", self.a, "verifier", True)
        self.registry.set_grant("admin", self.b, "verifier", True)
        for actor, target, capability in (
                ("admin", "analyst_a", "INVENTORY_MANAGE"),
                ("admin", "analyst_a", "PIR_MANAGE"),
                ("admin", "analyst_b", "PIR_MANAGE"),
                ("admin", "verifier", "INVENTORY_VERIFY"),
                ("admin", "verifier", "PIR_APPROVE")):
            self.context.set_capability(actor, target, capability, True)
        self.values = self.dictionary()
        self.app = self.make_app()

    def tearDown(self):
        self.folder.cleanup()

    def make_app(self):
        app = FastAPI()
        app.middleware("http")(registry_response_policy)
        app.include_router(build_context_router(current_user, self.context))
        return app

    def lookup_evidence(self, evidence_id):
        return self.evidence if evidence_id == self.evidence_id else None

    def dictionary(self):
        one = self.context.create_instance("admin", "Synthetic Console 1", "EU managed console", "7.5")
        domain = self.context.create_domain("admin", one["id"], "Events", "primary", 30)
        log_source = self.context.create_log_source(
            "admin", one["id"], "Windows Security", "Microsoft Windows Security Event Log",
            "7.5", "Microsoft", "Windows")
        category = self.context.create_event_category("admin", one["id"], "auth", "Authentication", None)
        return {"one": one, "domain": domain, "log_source": log_source, "category": category}

    def scope(self, **changes):
        values = {"instance_id": self.values["one"]["id"], "domain_id": self.values["domain"]["id"],
                  "log_source_type_id": self.values["log_source"]["id"],
                  "event_category_id": self.values["category"]["id"]}
        values.update(changes)
        return values

    def inventory_body(self, state="PARTIAL", note="process creation only; no command line"):
        return {
            "source_note": "manual console walkthrough, synthetic fixture",
            "bindings": [{"instance_id": self.values["one"]["id"],
                          "domain_id": self.values["domain"]["id"]}],
            "log_sources": [{"log_source_type_id": self.values["log_source"]["id"]}],
            "event_categories": [{"event_category_id": self.values["category"]["id"]}],
            "field_mappings": [{"instance_id": self.values["one"]["id"], "concept": "process_name",
                                "qradar_field": "ProcessImage", "field_kind": "EVENT_FIELD"}],
            "telemetry": [{"instance_id": self.values["one"]["id"],
                           "domain_id": self.values["domain"]["id"],
                           "log_source_type_id": self.values["log_source"]["id"],
                           "event_category_id": self.values["category"]["id"], "state": state,
                           "retention_days": 30, "observed_from": "2026-09-01",
                           "observed_to": "2026-11-20", "note": note}],
        }

    def verified_inventory(self):
        draft = self.context.create_inventory_revision("analyst_a", self.a,
                                                       self.inventory_body())
        return self.context.verify_inventory_revision(
            "verifier", self.a, draft["id"], "VERIFIED", "checked against console export")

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

    def create_pir(self, customer=None, actor="analyst_a", active=True, **changes):
        customer = customer or self.a
        pir = self.context.create_pir(actor, customer, self.pir_body(**changes))
        if active:
            self.context.activate_pir_revision("verifier", customer, pir["id"],
                                               pir["revision"]["id"])
            pir = self.context.get_pir(actor, customer, pir["id"])
            pir["revision"] = pir["active_revision"]
        return pir

    def empty_customer(self, actor="analyst_a", name="Synthetic Empty"):
        customer = self.registry.create(actor, name, "no inventory")["id"]
        self.registry.set_grant("admin", customer, "verifier", True)
        return customer

    def relevance(self, **changes):
        values = {"claim_id": str(uuid4()), "applicability": "MATCHED",
                  "pir_alignment": "ALIGNED", "telemetry_feasibility": "AVAILABLE",
                  "rationale": "claim matches the PIR", "telemetry_scope": self.scope()}
        values.update(changes)
        return values

    def assess(self, pir, customer=None, actor="analyst_a", **changes):
        return self.context.create_relevance_assessment(
            actor, customer or self.a, pir["id"], self.relevance(**changes))

    def evidence_body(self, pir, **changes):
        values = {"pir_id": pir["id"], "applicability": "MATCHED",
                  "pir_alignment": "ALIGNED", "telemetry_feasibility": "AVAILABLE",
                  "rationale": "evidence matches the PIR", "telemetry_scope": self.scope()}
        values.update(changes)
        return values

    def assess_evidence(self, pir, customer=None, actor="analyst_a", **changes):
        return self.context.create_evidence_relevance_assessment(
            actor, customer or self.a, self.evidence_id, self.evidence_body(pir, **changes))

    def list_assessments(self, customer=None, actor="analyst_a", **kwargs):
        return self.context.list_customer_assessments(actor, customer or self.a, **kwargs)

    def business(self, impact="MATCHED", element="PROCESS", rationale="process supports the PIR"):
        return {"business_impact": impact, "business_element": element,
                "business_impact_rationale": rationale}

    def assert_business(self, view, recorded, effective, reason, element):
        self.assertEqual(view["business_impact"], {
            "recorded": recorded, "effective": effective, "reason_code": reason,
            "business_element": element})

    def assert_audit_has_no_text(self, text):
        with closing(sqlite3.connect(self.context.path)) as db:
            rows = db.execute("SELECT action,entity_type,entity_id,reason_code FROM context_audit").fetchall()
        self.assertNotIn(text, json.dumps(rows))
        self.assertFalse([row for row in rows
                          if any(word in (row[0] or "").lower() for word in ("body", "summary",
                                                                              "title", "rationale"))])

    def database_counts(self):
        with closing(sqlite3.connect(self.context.path)) as db:
            relevance = db.execute("SELECT count(*) FROM relevance_assessments").fetchone()[0]
            impact = db.execute("SELECT count(*) FROM business_impact_assessments").fetchone()[0]
            allowed = db.execute("SELECT count(*) FROM context_audit WHERE decision='allow'").fetchone()[0]
        return relevance, impact, allowed


class SchemaUpgradeTests(M4Fixture):
    @staticmethod
    def pre_m4_statements():
        return [statement for statement in SCHEMA if "business_impact_assessments" not in statement]

    def open_context(self, path):
        return CustomerContext(path, USERS.get, self.registry.open, max_age_days=90,
                               now=lambda: self.now, evidence_lookup=self.lookup_evidence)

    @staticmethod
    def actions(path, action):
        with closing(sqlite3.connect(path)) as db:
            return db.execute("SELECT actor_id,action,customer_id,entity_type,entity_id,decision "
                              "FROM context_audit WHERE action=? ORDER BY sequence", (action,)).fetchall()

    def test_scenario_02_pre_m4_store_upgrades_once_and_keeps_rows(self):
        path = self.root / "legacy" / "context.db"
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as db, db:
            for statement in self.pre_m4_statements():
                db.execute(statement)
            db.execute("INSERT INTO context_permissions VALUES('sentinel','PIR_MANAGE',1)")
            db.execute("INSERT INTO context_audit(id,actor_id,action,customer_id,entity_type,"
                       "entity_id,revision,decision,reason_code,request_id,timestamp) "
                       "VALUES('legacy-audit','system','legacy.marker',NULL,'schema',NULL,NULL,"
                       "'allow',NULL,'legacy','2026-11-01T00:00:00+00:00')")
            db.execute("PRAGMA user_version=1")
            before = db.execute("SELECT actor_id,action,entity_type,entity_id,decision "
                                "FROM context_audit ORDER BY sequence").fetchall()

        context = self.open_context(path)
        with closing(sqlite3.connect(path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            triggers = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
            permission = db.execute("SELECT user_id,capability,enabled FROM context_permissions "
                                    "WHERE user_id='sentinel'").fetchone()
            after = db.execute("SELECT actor_id,action,entity_type,entity_id,decision "
                               "FROM context_audit WHERE action='legacy.marker'").fetchall()
        self.assertIn("business_impact_assessments", tables)
        self.assertLessEqual({"relevance_assessments_business_impact_update",
                              "relevance_assessments_business_impact_delete",
                              "relevance_assessments_business_impact_duplicate"}, triggers)
        self.assertEqual(permission, ("sentinel", "PIR_MANAGE", 1))
        self.assertEqual(before, after)
        self.assertEqual(len(self.actions(path, "schema.ensure")), 1)
        self.assertEqual(self.actions(path, "context.schema.initialize"), [])

        self.context = context
        for target, capability in (("analyst_a", "PIR_MANAGE"), ("verifier", "PIR_APPROVE")):
            context.set_capability("admin", target, capability, True)
        pir = self.create_pir()
        created = self.assess(pir, **self.business())
        self.assertEqual(created["business_impact"]["recorded"], "MATCHED")
        self.assertEqual(created["assessment_overall"], "UNKNOWN")

        reopened = self.open_context(path)
        self.assertEqual(len(self.actions(path, "schema.ensure")), 1)
        history = reopened.list_relevance_assessments("analyst_a", self.a, pir["id"])
        self.assertEqual(history["total"], 1)
        self.assertEqual(history["items"][0]["business_impact"]["recorded"], "MATCHED")

    def test_scenario_02_fresh_store_initializes_without_ensure(self):
        path = self.root / "fresh" / "context.db"
        self.open_context(path)
        self.assertEqual(len(self.actions(path, "context.schema.initialize")), 1)
        self.assertEqual(self.actions(path, "schema.ensure"), [])
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("business_impact_assessments", tables)
        self.open_context(path)
        self.assertEqual(len(self.actions(path, "context.schema.initialize")), 1)
        self.assertEqual(self.actions(path, "schema.ensure"), [])


class BusinessImpactWriteTests(M4Fixture):
    def test_scenario_28_evidence_relevance_without_business_impact_is_unchanged(self):
        self.verified_inventory()
        pir = self.create_pir()
        view = self.assess_evidence(pir)
        self.assertEqual(view["overall"], "MATCHED")
        self.assertEqual(view["reason_codes"], [])
        self.assertIsNone(view["reason_code"])
        self.assertEqual(view["effective"], {"applicability": "MATCHED", "pir_alignment": "ALIGNED",
                                             "telemetry_feasibility": "AVAILABLE"})
        self.assert_business(view, None, "UNKNOWN", "BUSINESS_IMPACT_UNRECORDED", "NONE")
        self.assertEqual(view["assessment_overall"], "UNKNOWN")
        with closing(sqlite3.connect(self.context.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM business_impact_assessments")
                             .fetchone()[0], 0)

    def test_scenario_29_pir_relevance_records_business_impact_and_leaves_m2(self):
        self.verified_inventory()
        pir = self.create_pir()
        recorded = self.assess(pir, claim_id=str(uuid4()), **self.business(
            impact="NOT_MATCHED", element="REVENUE", rationale="no revenue exposure in scope"))
        self.assertEqual(recorded["overall"], "MATCHED")
        self.assertEqual(recorded["reason_codes"], [])
        self.assert_business(recorded, "NOT_MATCHED", "NOT_MATCHED", None, "REVENUE")
        self.assertEqual(recorded["assessment_overall"], "PARTIALLY_MATCHED")
        unrecorded = self.assess(pir, claim_id=str(uuid4()))
        self.assertEqual(unrecorded["reason_codes"], recorded["reason_codes"])
        self.assertEqual(unrecorded["overall"], recorded["overall"])
        self.assert_business(unrecorded, None, "UNKNOWN", "BUSINESS_IMPACT_UNRECORDED", "NONE")

    def test_scenario_30_missing_inventory_keeps_business_impact(self):
        customer = self.empty_customer()
        pir = self.create_pir(customer=customer)
        view = self.assess(pir, customer=customer, **self.business(
            impact="MATCHED", element="PROCESS", rationale="the process is business critical"))
        self.assertEqual(view["effective"]["applicability"], "UNKNOWN")
        self.assertEqual(view["effective"]["telemetry_feasibility"], "UNKNOWN")
        self.assertEqual(view["reason_codes"][0], "INVENTORY_MISSING")
        self.assertEqual(view["overall"], "UNKNOWN")
        self.assert_business(view, "MATCHED", "MATCHED", None, "PROCESS")
        self.assertEqual(view["assessment_overall"], "UNKNOWN")
        self.assertEqual(view["inventory_revision_state"], "MISSING")

    def test_scenario_31_not_matched_asset_class_without_inventory(self):
        customer = self.empty_customer()
        pir = self.create_pir(customer=customer)
        view = self.assess(pir, customer=customer, applicability="NOT_MATCHED",
                           pir_alignment="NOT_ALIGNED", telemetry_feasibility="UNAVAILABLE",
                           **self.business(impact="NOT_MATCHED", element="ASSET_CLASS",
                                           rationale="no asset class in scope"))
        self.assertEqual(view["effective"]["applicability"], "UNKNOWN")
        self.assertEqual(view["overall"], "UNKNOWN")
        self.assert_business(view, "NOT_MATCHED", "NOT_MATCHED", None, "ASSET_CLASS")
        self.assertEqual(view["assessment_overall"], "UNKNOWN")

        with self.assertRaises(ContextError) as wrong_element:
            self.assess(pir, customer=customer, **self.business(
                impact="NOT_MATCHED", element="NONE", rationale="unqualified"))
        self.assertEqual((wrong_element.exception.status, wrong_element.exception.reason),
                         (422, "BUSINESS_ELEMENT_REQUIRED"))
        with self.assertRaises(ContextError) as empty_rationale:
            self.assess(pir, customer=customer, **self.business(rationale="   "))
        self.assertEqual(empty_rationale.exception.status, 422)

    def test_business_impact_requires_element_and_rationale(self):
        pir = self.create_pir()
        cases = (
            (self.business(element=None), "BUSINESS_ELEMENT_REQUIRED"),
            (self.business(impact="UNKNOWN", element="PROCESS"), "BUSINESS_ELEMENT_REQUIRED"),
            (self.business(rationale=None), "VALIDATION"),
            (self.business(rationale=""), "VALIDATION"),
        )
        for changes, reason in cases:
            with self.subTest(changes=changes), self.assertRaises(ContextError) as refused:
                self.assess(pir, **changes)
            self.assertEqual(refused.exception.status, 422)
            self.assertEqual(refused.exception.reason, reason)
        for changes, reason in (
                ({"business_element": "PROCESS"}, "BUSINESS_ELEMENT_REQUIRED"),
                ({"business_impact_rationale": "rationale without impact"}, "VALIDATION")):
            with self.subTest(changes=changes), self.assertRaises(ContextError) as refused:
                self.assess(pir, **changes)
            self.assertEqual((refused.exception.status, refused.exception.reason),
                             (422, reason))
        with closing(sqlite3.connect(self.context.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM business_impact_assessments")
                             .fetchone()[0], 0)

    def test_business_impact_write_is_atomic(self):
        self.verified_inventory()
        pir = self.create_pir()
        before = self.database_counts()
        with closing(sqlite3.connect(self.context.path)) as db, db:
            db.execute("CREATE TRIGGER fixture_business_impact_failure "
                       "BEFORE INSERT ON business_impact_assessments "
                       "BEGIN SELECT RAISE(ABORT,'fixture impact failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.assess(pir, **self.business())
        with closing(sqlite3.connect(self.context.path)) as db, db:
            db.execute("DROP TRIGGER fixture_business_impact_failure")
        self.assertEqual(self.database_counts(), before)

    def test_business_impact_rows_are_append_only(self):
        pir = self.create_pir()
        view = self.assess(pir, **self.business())
        with closing(sqlite3.connect(self.context.path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            for statement in ("UPDATE business_impact_assessments SET rationale='rewritten' "
                              "WHERE assessment_id=?",
                              "DELETE FROM business_impact_assessments WHERE assessment_id=?",
                              "INSERT INTO business_impact_assessments(assessment_id,business_impact,"
                              "business_element,rationale,created_at,created_by) VALUES(?,?,?,?,?,?)"):
                try:
                    if statement.startswith("INSERT"):
                        db.execute(statement, (view["id"], "MATCHED", "PROCESS", "second",
                                               FIXED_NOW.isoformat(), "analyst_a"))
                    else:
                        db.execute(statement, (view["id"],))
                except sqlite3.IntegrityError:
                    pass
                else:
                    raise AssertionError("business impact row was mutated: " + statement)


class AssessmentMatrixTests(M4Fixture):
    def cell(self, overall, impact):
        if overall == "UNKNOWN":
            customer = self.empty_customer()
            pir = self.create_pir(customer=customer)
            changes = {"applicability": "MATCHED", "pir_alignment": "ALIGNED",
                       "telemetry_feasibility": "AVAILABLE"}
            view = self.assess(pir, customer=customer, **changes, **self._impact(impact))
            return view
        self.verified_inventory()
        pir = self.create_pir()
        applicability = "NOT_MATCHED" if overall == "NOT_MATCHED" else "MATCHED"
        feasibility = "PARTIAL" if overall == "PARTIALLY_MATCHED" else "AVAILABLE"
        view = self.assess(pir, applicability=applicability, pir_alignment="ALIGNED",
                           telemetry_feasibility=feasibility, **self._impact(impact))
        self.assertEqual(view["overall"], overall)
        return view

    @staticmethod
    def _impact(impact):
        if impact == "UNKNOWN":
            return {"business_impact": "UNKNOWN", "business_element": "NONE",
                    "business_impact_rationale": "impact cannot be judged yet"}
        return {"business_impact": impact, "business_element": "PROCESS",
                "business_impact_rationale": "synthetic matrix cell"}

    def assert_cell(self, overall, impact, expected):
        view = self.cell(overall, impact)
        self.assertEqual(view["overall"], overall)
        self.assertEqual(view["business_impact"]["recorded"], impact)
        self.assertEqual(view["assessment_overall"], expected)

    def test_matrix_matched_matched(self):
        self.assert_cell("MATCHED", "MATCHED", "MATCHED")

    def test_matrix_matched_partially_matched(self):
        self.assert_cell("MATCHED", "PARTIALLY_MATCHED", "PARTIALLY_MATCHED")

    def test_matrix_matched_not_matched(self):
        self.assert_cell("MATCHED", "NOT_MATCHED", "PARTIALLY_MATCHED")

    def test_matrix_partially_matched_matched(self):
        self.assert_cell("PARTIALLY_MATCHED", "MATCHED", "PARTIALLY_MATCHED")

    def test_matrix_partially_matched_partially_matched(self):
        self.assert_cell("PARTIALLY_MATCHED", "PARTIALLY_MATCHED", "PARTIALLY_MATCHED")

    def test_matrix_partially_matched_not_matched(self):
        self.assert_cell("PARTIALLY_MATCHED", "NOT_MATCHED", "PARTIALLY_MATCHED")

    def test_matrix_not_matched_matched(self):
        self.assert_cell("NOT_MATCHED", "MATCHED", "NOT_MATCHED")

    def test_matrix_not_matched_partially_matched(self):
        self.assert_cell("NOT_MATCHED", "PARTIALLY_MATCHED", "NOT_MATCHED")

    def test_matrix_not_matched_not_matched(self):
        self.assert_cell("NOT_MATCHED", "NOT_MATCHED", "NOT_MATCHED")

    def test_matrix_unknown_cells(self):
        self.verified_inventory()
        pir = self.create_pir()
        with self.subTest(overall="MATCHED", impact="UNKNOWN"):
            view = self.assess(pir, **self._impact("UNKNOWN"))
            self.assertEqual(view["overall"], "MATCHED")
            self.assertEqual(view["assessment_overall"], "UNKNOWN")
        with self.subTest(overall="PARTIALLY_MATCHED", impact="UNKNOWN"):
            view = self.assess(pir, telemetry_feasibility="PARTIAL", **self._impact("UNKNOWN"))
            self.assertEqual(view["overall"], "PARTIALLY_MATCHED")
            self.assertEqual(view["assessment_overall"], "UNKNOWN")
        with self.subTest(overall="NOT_MATCHED", impact="UNKNOWN"):
            view = self.assess(pir, applicability="NOT_MATCHED", **self._impact("UNKNOWN"))
            self.assertEqual(view["overall"], "NOT_MATCHED")
            self.assertEqual(view["assessment_overall"], "UNKNOWN")
        customer = self.empty_customer()
        empty_pir = self.create_pir(customer=customer)
        for impact in BUSINESS_VALUES:
            with self.subTest(overall="UNKNOWN", impact=impact):
                view = self.assess(empty_pir, customer=customer, **self._impact(impact))
                self.assertEqual(view["overall"], "UNKNOWN")
                self.assertEqual(view["assessment_overall"], "UNKNOWN")

    def test_scenario_32_stale_inventory_recomputes_label_only(self):
        revision = self.verified_inventory()
        pir = self.create_pir()
        created = self.assess(pir, **self.business(impact="MATCHED", element="PROCESS"))
        self.assertEqual(created["assessment_overall"], "MATCHED")
        self.now = self.now + timedelta(days=91)
        listing = self.context.list_relevance_assessments("analyst_a", self.a, pir["id"])
        item = listing["items"][0]
        self.assertEqual(item["overall"], "UNKNOWN")
        self.assertEqual(item["inventory_revision_state"], "STALE")
        self.assertEqual(item["inventory_revision_id"], revision["id"])
        self.assert_business(item, "MATCHED", "MATCHED", None, "PROCESS")
        self.assertEqual(item["assessment_overall"], "UNKNOWN")


class AssessmentListTests(M4Fixture):
    def fixtures(self):
        self.now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
        pir = self.create_pir()
        plain = self.assess(pir, claim_id=str(uuid4()))
        self.now = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)
        unknown = self.assess(pir, claim_id=str(uuid4()),
                              **self.business(impact="UNKNOWN", element="NONE",
                                              rationale="impact not judged"))
        self.now = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
        matched = self.assess(pir, claim_id=str(uuid4()), **self.business(impact="MATCHED",
                                                                          element="PROCESS"))
        return pir, plain, unknown, matched

    def test_scenario_33_filters_and_pagination(self):
        pir, plain, unknown, matched = self.fixtures()
        listing = self.list_assessments()
        self.assertEqual(listing["total"], 3)
        self.assertEqual([item["id"] for item in listing["items"]],
                         [matched["id"], unknown["id"], plain["id"]])
        self.assertEqual(listing["limit"], 50)
        self.assertEqual(listing["offset"], 0)
        self.assertFalse(listing["has_more"])
        for item in listing["items"]:
            self.assertEqual(item["customer_id"], self.a)
            self.assertIn("inventory_revision_state", item)
            self.assertIn("assessment_overall", item)
            self.assertEqual(set(item["business_impact"]),
                             {"recorded", "effective", "reason_code", "business_element"})

        recorded = self.list_assessments(business_impact_recorded="UNKNOWN")
        self.assertEqual(recorded["total"], 1)
        self.assertEqual([item["id"] for item in recorded["items"]], [unknown["id"]])
        self.assertEqual(self.list_assessments(business_impact_recorded="MATCHED")["total"], 1)
        self.assertEqual(self.list_assessments(business_impact_recorded="NOT_MATCHED")["total"], 0)

        effective = self.list_assessments(business_impact_effective="UNKNOWN")
        self.assertEqual(effective["total"], 2)
        self.assertEqual({item["id"] for item in effective["items"]}, {plain["id"], unknown["id"]})
        self.assertEqual([item["id"] for item in
                          self.list_assessments(business_impact_effective="MATCHED")["items"]],
                         [matched["id"]])

        since = self.list_assessments(since="2026-11-21")
        self.assertEqual({item["id"] for item in since["items"]}, {unknown["id"], matched["id"]})
        until = self.list_assessments(until="2026-11-21")
        self.assertEqual({item["id"] for item in until["items"]}, {plain["id"], unknown["id"]})
        bounded = self.list_assessments(since="2026-11-21", until="2026-11-21")
        self.assertEqual([item["id"] for item in bounded["items"]], [unknown["id"]])

        first = self.list_assessments(business_impact_effective="UNKNOWN", limit=1, offset=0)
        self.assertEqual((first["total"], len(first["items"]), first["has_more"]), (2, 1, True))
        second = self.list_assessments(business_impact_effective="UNKNOWN", limit=1, offset=1)
        self.assertEqual((second["total"], len(second["items"]), second["has_more"]), (2, 1, False))
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
        filtered_page = self.list_assessments(business_impact_recorded="UNKNOWN", limit=1, offset=1)
        self.assertEqual((filtered_page["total"], filtered_page["items"],
                          filtered_page["has_more"]), (1, [], False))

    def test_scenario_33_audit_is_identifier_only(self):
        self.fixtures()
        self.list_assessments(request_id="cti58-list-audit")
        with closing(sqlite3.connect(self.context.path)) as db:
            db.row_factory = sqlite3.Row
            events = [dict(row) for row in db.execute(
                "SELECT actor_id,action,customer_id,entity_type,entity_id,decision,reason_code,"
                "request_id FROM context_audit WHERE action='assessment.list'")]
        self.assertEqual(events, [{"actor_id": "analyst_a", "action": "assessment.list",
                                   "customer_id": self.a, "entity_type": "RELEVANCE",
                                   "entity_id": None, "decision": "allow", "reason_code": None,
                                   "request_id": "cti58-list-audit"}])
        self.assert_audit_has_no_text("impact not judged")


class AssessmentHTTPTests(M4Fixture):
    def test_scenario_27_customer_isolation(self):
        pir_a = self.create_pir()
        self.assess_evidence(pir_a, **self.business(impact="MATCHED", element="PROCESS"))
        pir_b = self.create_pir(customer=self.b, actor="analyst_b")
        self.assess_evidence(pir_b, customer=self.b, actor="analyst_b",
                             **self.business(impact="NOT_MATCHED", element="REVENUE"))
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(self.app) as client:
            a_list = client.get("/api/mssp/customers/%s/assessments" % self.a, headers=auth("analyst_a"))
            b_list = client.get("/api/mssp/customers/%s/assessments" % self.b, headers=auth("analyst_b"))
            self.assertEqual(a_list.status_code, 200, a_list.text)
            self.assertEqual(b_list.status_code, 200, b_list.text)
            self.assertEqual({item["customer_id"] for item in a_list.json()["items"]}, {self.a})
            self.assertEqual({item["customer_id"] for item in b_list.json()["items"]}, {self.b})

            a_evidence = client.get("/api/mssp/customers/%s/evidence/%s/relevance"
                                    % (self.a, self.evidence_id), headers=auth("analyst_a"))
            b_evidence = client.get("/api/mssp/customers/%s/evidence/%s/relevance"
                                    % (self.b, self.evidence_id), headers=auth("analyst_b"))
            self.assertEqual(a_evidence.status_code, 200, a_evidence.text)
            self.assertEqual(b_evidence.status_code, 200, b_evidence.text)
            self.assertEqual({item["customer_id"] for item in a_evidence.json()["items"]}, {self.a})
            self.assertEqual({item["customer_id"] for item in b_evidence.json()["items"]}, {self.b})

            for url in ("/api/mssp/customers/%s/assessments" % self.a,
                        "/api/mssp/customers/%s/evidence/%s/relevance" % (self.a, self.evidence_id)):
                foreign = client.get(url, headers=auth("analyst_b"))
                self.assertEqual(foreign.status_code, 404, url)
                self.assertEqual(foreign.json(), {"detail": "Customer not found"})
            for url in ("/api/mssp/customers/%s/assessments" % self.b,
                        "/api/mssp/customers/%s/evidence/%s/relevance" % (self.b, self.evidence_id)):
                foreign = client.get(url, headers=auth("analyst_a"))
                self.assertEqual(foreign.status_code, 404, url)
                self.assertEqual(foreign.json(), {"detail": "Customer not found"})

    def test_business_element_refusal_has_reason_code_over_http(self):
        pir = self.create_pir()
        url = "/api/mssp/customers/%s/pirs/%s/relevance" % (self.a, pir["id"])
        body = {**self.relevance(), **self.business(impact="NOT_MATCHED", element="NONE")}
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(self.app) as client:
            response = client.post(url, headers=auth("analyst_a"), json=body)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["reason_code"], "BUSINESS_ELEMENT_REQUIRED")
            self.assertEqual(set(response.json()), {"detail", "reason_code"})

    def test_service_validation_refusals_include_reason_code(self):
        pir = self.create_pir()
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(self.app) as client:
            invalid_range = client.get(
                "/api/mssp/customers/%s/assessments?since=2025-01-01&until=2026-01-03" % self.a,
                headers=auth("analyst_a"))
            self.assertEqual(invalid_range.status_code, 422)
            self.assertEqual(invalid_range.json(),
                             {"detail": "Invalid date range", "reason_code": "VALIDATION"})
            url = "/api/mssp/customers/%s/pirs/%s/relevance" % (self.a, pir["id"])
            cases = [
                ({**self.relevance(), **self.business(), "business_impact_rationale": None},
                 "Invalid business_impact_rationale"),
                ({**self.relevance(), **self.business(rationale="   ")},
                 "Invalid business_impact_rationale"),
                ({**self.relevance(), "business_impact_rationale": "rationale without impact"},
                 "Business impact rationale requires business impact"),
            ]
            for body, detail in cases:
                response = client.post(url, headers=auth("analyst_a"), json=body)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json(),
                                 {"detail": detail, "reason_code": "VALIDATION"})

    def test_customer_404_audit_records_requested_id(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(self.app) as client:
            unknown = str(uuid4())
            cases = [(unknown, unknown), ("not-a-uuid", "not-a-uuid"), (self.b, self.b)]
            for requested, expected_customer in cases:
                response = client.get(
                    "/api/mssp/customers/%s/assessments" % requested,
                    headers=auth("analyst_a"))
                self.assertEqual(response.status_code, 404, requested)
                self.assertEqual(response.json(), {"detail": "Customer not found"})
                with closing(sqlite3.connect(self.context.path)) as db:
                    row = db.execute(
                        "SELECT customer_id,entity_type,entity_id,decision,reason_code "
                        "FROM context_audit WHERE action='assessment.list' AND decision='deny' "
                        "ORDER BY sequence DESC LIMIT 1").fetchone()
                self.assertEqual(row[0], expected_customer, requested)
                self.assertEqual(row[1], "RELEVANCE")
                self.assertEqual(row[2], requested)
                self.assertEqual(row[3:], ("deny", "CUSTOMER_NOT_FOUND"))

    def test_scenario_33_customer_errors_and_query_limits(self):
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(self.app) as client:
            malformed = client.get("/api/mssp/customers/not-a-uuid/assessments",
                                   headers=auth("analyst_a"))
            foreign = client.get("/api/mssp/customers/%s/assessments" % str(uuid4()),
                                 headers=auth("analyst_a"))
            self.assertEqual(malformed.status_code, 404)
            self.assertEqual(foreign.status_code, 404)
            self.assertEqual(malformed.json(), foreign.json())
            self.assertEqual(malformed.json(), {"detail": "Customer not found"})
            base = "/api/mssp/customers/%s/assessments" % self.a
            self.assertEqual(client.get(base + "?offset=5001",
                                        headers=auth("analyst_a")).status_code, 422)
            self.assertEqual(client.get(base + "?limit=101",
                                        headers=auth("analyst_a")).status_code, 422)
            self.assertEqual(client.get(base + "?since=2025-01-01&until=2026-01-03",
                                        headers=auth("analyst_a")).status_code, 422)
            self.assertEqual(client.get(base + "?since=not-a-date",
                                        headers=auth("analyst_a")).status_code, 422)
            self.assertEqual(client.get(base + "?business_impact_recorded=MAYBE",
                                        headers=auth("analyst_a")).status_code, 422)

    def test_scenario_36_new_route_requires_session_and_server_mode(self):
        self.verified_inventory()
        pir = self.create_pir()
        evidence_body = self.evidence_body(pir)
        pir_body = {**self.relevance(), **self.business()}
        paths = (("/api/mssp/customers/%s/assessments" % self.a, None),
                 ("/api/mssp/customers/%s/evidence/%s/relevance"
                  % (self.a, self.evidence_id), evidence_body),
                 ("/api/mssp/customers/%s/pirs/%s/relevance" % (self.a, pir["id"]), pir_body))
        before = self.database_counts()
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(self.app) as client:
            for path, body in paths:
                response = client.post(path, json=body) if body is not None else client.get(path)
                self.assertEqual(response.status_code, 401, path)
            for path, body in paths:
                with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
                    response = client.post(path, headers=auth("analyst_a"), json=body) \
                        if body is not None else client.get(path, headers=auth("analyst_a"))
                self.assertEqual(response.status_code, 403, path)
        self.assertEqual(self.database_counts(), before)

    def test_new_response_headers_and_validation_only_keys(self):
        self.verified_inventory()
        pir = self.create_pir()
        self.assess(pir, **self.business())
        with patch.dict(os.environ, {"MANTIS_MODE": "server"}), TestClient(self.app) as client:
            base = "/api/mssp/customers/%s/assessments" % self.a
            response = client.get(base, headers={**auth("analyst_a"),
                                                 "X-Request-ID": "cti58-http-list"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(response.headers["x-request-id"], "cti58-http-list")
            self.assertFalse([key for key in walk_keys(response.json()) if FORBIDDEN_KEY.search(key)])

    def test_scenario_37_schema_and_audit_carry_no_text(self):
        self.verified_inventory()
        pir = self.create_pir()
        created = self.assess(pir, **self.business(
            rationale="sensitive business rationale for the assessment"))
        with closing(sqlite3.connect(self.context.path)) as db:
            columns = [row[1] for row in db.execute(
                "PRAGMA table_info(business_impact_assessments)")]
            triggers = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            kinds = {row[0] for row in db.execute(
                "SELECT typeof(business_impact) FROM business_impact_assessments")}
        self.assertEqual(columns, ["assessment_id", "business_impact", "business_element",
                                   "rationale", "created_at", "created_by"])
        self.assertFalse([column for column in columns if FORBIDDEN_KEY.search(column)])
        self.assertFalse([column for column in columns
                          if any(word in column.lower() for word in ("token", "password", "secret",
                                                                     "api_key", "title", "summary"))])
        self.assertLessEqual({"relevance_assessments_business_impact_update",
                              "relevance_assessments_business_impact_delete",
                              "relevance_assessments_business_impact_duplicate"}, triggers)
        self.assertEqual(kinds, {"text"})
        self.assertFalse([key for key in walk_keys(created) if FORBIDDEN_KEY.search(key)])
        self.assert_audit_has_no_text("sensitive business rationale")


if __name__ == "__main__":
    unittest.main()
