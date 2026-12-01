"""Synthetic M5.1 Hypothesis Studio contracts. No providers, sockets or live QRadar.

Scenarios 1-9, 15, 16 and 18 of docs/cyberjab/spec-m5-hypothesis-studio.md, in
the part owned by the M5.1 slice: additive schema, append-only triggers, manual
creation, immutable revisions, the review journal, concurrency guards, separation
of duties, supersede, archive and the nullable actor.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from customer_context import CustomerContext, ContextError, SCHEMA
from customer_registry import CustomerRegistry
from hypothesis_studio import HypothesisStudio

USERS = {
    "admin": {"id": "admin", "username": "admin", "role": "admin", "is_active": 1},
    "admin2": {"id": "admin2", "username": "admin2", "role": "admin", "is_active": 1},
    "analyst_a": {"id": "analyst_a", "username": "analyst_a", "role": "analyst", "is_active": 1},
    "analyst_b": {"id": "analyst_b", "username": "analyst_b", "role": "analyst", "is_active": 1},
}
FIXED_NOW = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(prefix, payload):
    return prefix + hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


class StudioFixture(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name) / "private"
        self.registry = CustomerRegistry(self.root / "registry.db", USERS.get)
        self.claim_a = str(uuid4())
        self.claim_b = str(uuid4())
        self.propositions = {
            self.claim_a: {"subject_type": "THREAT", "subject_value": "TL-2026-0001",
                           "predicate": "uses_technique", "object_type": "TECHNIQUE",
                           "object_value": "T1059"},
            self.claim_b: {"subject_type": "THREAT", "subject_value": "TL-2026-0002",
                           "predicate": "targets", "object_type": "SECTOR",
                           "object_value": "FINANCE"},
        }
        self.context = CustomerContext(self.root / "context.db", USERS.get, self.registry.open,
                                       max_age_days=90, now=lambda: FIXED_NOW,
                                       grant_lookup=self.registry.administration)
        self.studio = HypothesisStudio(self.context, bundle_lookup=self.bundle)
        self.registry.set_create_permission("admin", "analyst_a", True)
        self.registry.set_create_permission("admin", "analyst_b", True)
        self.a = self.registry.create("analyst_a", "Synthetic A", "fixture A")["id"]
        self.b = self.registry.create("analyst_b", "Synthetic B", "fixture B")["id"]
        for customer in (self.a, self.b):
            self.registry.set_grant("admin", customer, "admin2", True)
            self.registry.set_grant("admin", customer, "analyst_a", True)
            self.registry.set_grant("admin", customer, "analyst_b", True)
        self._seeded_environment = set()
        self._qualified = set()
        self._inventory = {}
        self.assessments = True

    def ensure_environment(self, customer):
        if customer in self._seeded_environment:
            return
        self._seeded_environment.add(customer)
        environment = self.studio.create_environment("admin2", customer, {
            "environment_type": "HYBRID", "retention_days": 365,
            "roe_reference": "ROE-2026-01", "escalation_owner": "soc-lead",
            "data_class": "SYNTHETIC",
            "data_handling": {"egress_allowed": False, "allowed_fields": [],
                              "residency": "KZ"}})
        self.studio.create_authorization("admin2", customer, {
            "status": "AUTHORIZED", "allowed_actions": ["query"],
            "valid_from": "2026-11-01", "valid_until": "2027-11-01",
            "environment_revision_id": environment["id"]})
        # The inventory revision exists before the first snapshot: a late one would
        # legitimately change the local-context digest (STALE_LOCAL_CONTEXT).
        self.ensure_inventory(customer)

    def ensure_inventory(self, customer, status="VERIFIED"):
        """One synthetic inventory revision per customer, so telemetry can cite it."""
        if customer in self._inventory:
            return self._inventory[customer]
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            row = db.execute("SELECT id FROM inventory_revisions WHERE customer_id=? "
                             "ORDER BY revision DESC LIMIT 1", (customer,)).fetchone()
            if row is not None:
                revision_id = row[0]
            else:
                revision_id = str(uuid4())
                db.execute(
                    "INSERT INTO inventory_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (revision_id, customer, 1, status, "Synthetic inventory fixture",
                     "sha256:synthetic-inventory", FIXED_NOW.isoformat(), "analyst_a",
                     FIXED_NOW.isoformat() if status == "VERIFIED" else None,
                     "admin2" if status == "VERIFIED" else None,
                     "Synthetic verification" if status == "VERIFIED" else None))
        self._inventory[customer] = revision_id
        return revision_id

    def add_inventory(self, customer, status="DRAFT"):
        """An extra synthetic inventory revision (a foreign one, or a draft)."""
        revision_id = str(uuid4())
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            number = db.execute("SELECT coalesce(max(revision),0)+1 FROM inventory_revisions "
                                "WHERE customer_id=?", (customer,)).fetchone()[0]
            db.execute(
                "INSERT INTO inventory_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (revision_id, customer, number, status, "Synthetic inventory fixture",
                 "sha256:" + revision_id, FIXED_NOW.isoformat(), "analyst_a",
                 FIXED_NOW.isoformat() if status == "VERIFIED" else None,
                 "admin2" if status == "VERIFIED" else None,
                 "Synthetic verification" if status == "VERIFIED" else None))
        return revision_id

    def tearDown(self):
        self.folder.cleanup()

    def bundle(self, claim_ids):
        items, missing = [], []
        for claim_id in claim_ids:
            if claim_id not in self.propositions:
                missing.append({"claim_id": claim_id, "reason": "UNKNOWN"})
                continue
            stable = lambda tag: str(uuid5(NAMESPACE_URL, "m5:" + claim_id + ":" + tag))
            item = {
                "claim_id": claim_id,
                "evidence_record_id": stable("evidence"),
                "proposition": self.propositions[claim_id],
                "assessment": {"id": stable("assessment"), "version": 2, "source_reliability": "B",
                               "information_credibility": "3", "analyst_confidence": "MODERATE",
                               "review_state": "ACCEPTED", "origin_changed": False},
                "assessment_state": "RATED", "origin": {"origin_id": stable("origin"),
                                                       "origin_key": "threadlinqs:THREAT:TL-2026-0001",
                                                       "origin_kind": "THREAT"},
                "proposition_independent_lines": 1, "claim_review_state": "ACCEPTED",
            }
            if not self.assessments:
                item["assessment"] = None
            item["digest"] = digest("sha256:", {"claim_id": claim_id,
                                                "proposition": item["proposition"]})
            items.append(item)
        return {"schema_version": "m4.assessment-bundle.v1", "items": items,
                "missing": missing,
                "digest": digest("sha256:", {"items": items, "missing": missing})}

    def revision(self, **changes):
        values = {
            "title": "OAuth consent abuse", "statement": "An adversary abuses consent grants.",
            "able": {"actor": None, "behavior": "Illicit consent grant",
                     "location": "Entra ID tenant", "evidence": "Consent audit events"},
            "smart": {"specific": "Non-admin consent with Mail.Read",
                      "measurable": "Matching consent events per day",
                      "achievable": "Requires Entra ID audit", "relevant": "Aligned with PIR-2",
                      "time_bound": {"start": "2026-11-01", "end": "2026-11-30"}},
            "attack_techniques": ["T1550.001"], "pyramid_level": "TTP",
            "data_components": ["Application Log: Application Log Content"],
            "expected_observation": "Consent for an unapproved app id",
            "benign_explanation": "Approved productivity app consent",
            "weakening_conditions": ["App id is approved"],
            "contradiction_conditions": ["No consent events in the window"],
            "confidence": {"level": "MODERATE", "rationale": "One accepted claim"},
            "scope": {"environment": "M365 tenant", "exclusions": ["Break-glass accounts"]},
            "claim_ids": [self.claim_a], "pir_revision_id": None,
            "research_references": [], "coverage_gap_reason": None, "risk_reference": "RISK-2026-01",
        }
        values.update(changes)
        return values

    def create(self, actor="analyst_a", customer=None, **changes):
        self.ensure_environment(customer or self.a)
        payload = {"origin_kind": "TTP_DRIVEN", "trigger_type": "CTI",
                   "trigger_ref": "TL-2026-0001", "campaign_label": "oauth-abuse"}
        for key in ("origin_kind", "trigger_type", "trigger_ref", "campaign_label"):
            if key in changes:
                payload[key] = changes.pop(key)
        payload["revision"] = self.revision(**changes)
        return self.studio.create_hypothesis(actor, customer or self.a, payload)

    def transition_body(self, hypothesis, digest=None):
        return {"expected_state_version": hypothesis["state_version"],
                "expected_revision_digest": digest or hypothesis["revision"]["revision_digest"]}

    def qualify(self, hypothesis, actor="analyst_a"):
        """Seed the minimum valid telemetry and rubric the SUBMIT gates require.

        M5.2 evaluates TELEMETRY_MISSING and RUBRIC_BELOW_THRESHOLD, so a
        lifecycle fixture that expects SUBMIT/APPROVE to succeed must carry one
        assessed row per required data component and an ANALYST rubric above
        the threshold.  Never relaxed by the gates themselves.
        """
        revision = hypothesis["revision"]
        if revision["id"] in self._qualified:
            return
        inventory_id = self.ensure_inventory(self.a)
        for component in revision["data_components"]:
            self.studio.create_telemetry(actor, self.a, hypothesis["id"], revision["id"], {
                "data_component": component, "log_source_ref": "synthetic:log-source",
                "visibility": "4", "device_completeness": "4", "field_completeness": "4",
                "timeliness": "4", "parsing_consistency": "4", "retention": "4",
                "retention_days": 365, "inventory_revision_id": inventory_id,
                "evidence_ref": "synthetic:telemetry-evidence"})
        self.studio.create_rubric(actor, self.a, hypothesis["id"], revision["id"], {
            "specificity": 3, "testability": 3, "falsifiability": 3, "relevance": 3,
            "pyramid_level_score": 3,
            "explanation": {field: "Synthetic analyst rationale"
                            for field in ("specificity", "testability", "falsifiability",
                                          "relevance", "pyramid_level_score")}})
        self._qualified.add(revision["id"])

    def submit(self, hypothesis, actor="analyst_a"):
        self.qualify(hypothesis, actor)
        body = self.transition_body(hypothesis)
        return self.studio.submit(actor, self.a, hypothesis["id"],
                                  hypothesis["current_revision_id"], body)

    def reviews(self, hypothesis_id):
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            return db.execute("SELECT decision,from_state,to_state,actor_id,reason_code FROM "
                              "hypothesis_reviews WHERE hypothesis_id=? ORDER BY rowid",
                              (hypothesis_id,)).fetchall()

    def audits(self, action):
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            return db.execute("SELECT actor_id,decision,reason_code FROM context_audit "
                              "WHERE action=? ORDER BY sequence", (action,)).fetchall()

    def set_state(self, hypothesis_id, state):
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            db.execute("UPDATE hypotheses SET state=? WHERE id=?", (state, hypothesis_id))

    def recomputed_state(self, hypothesis_id):
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            row = db.execute("SELECT to_state FROM hypothesis_reviews WHERE hypothesis_id=? "
                             "ORDER BY rowid DESC LIMIT 1", (hypothesis_id,)).fetchone()
        return row[0] if row else None

    def grant_pir_manage(self):
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            for user in ("analyst_a", "analyst_b"):
                db.execute("INSERT OR REPLACE INTO context_permissions "
                           "VALUES(?, 'PIR_MANAGE', 1)", (user,))

    def pir(self, customer, actor="analyst_a"):
        self.grant_pir_manage()
        body = {"decision": "Track consent abuse in the customer tenant",
                "question": "Which tenants show illicit consent grants?",
                "owner_user_id": None, "priority": "P2",
                "valid_from": "2026-11-01", "valid_until": "2026-12-31",
                "review_interval_days": 30, "rationale": "Quarterly intelligence review"}
        return self.context.create_pir(actor, customer, body)["revision"]["id"]



class SchemaTests(StudioFixture):
    def test_scenario_1_m5_objects_are_added_once_without_a_version_bump(self):
        path = self.root / "legacy" / "context.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            for statement in SCHEMA:
                db.execute(statement)
            db.execute("INSERT INTO context_permissions VALUES('sentinel','PIR_MANAGE',1)")
            db.execute("PRAGMA user_version=1")
        CustomerContext(path, USERS.get, self.registry.open, now=lambda: FIXED_NOW)
        with closing(sqlite3.connect(path)) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            triggers = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            version = db.execute("PRAGMA user_version").fetchone()[0]
            permission = db.execute("SELECT user_id,capability,enabled FROM context_permissions "
                                    "WHERE user_id='sentinel'").fetchone()
            ensured = db.execute("SELECT count(*) FROM context_audit "
                                 "WHERE action='schema.ensure'").fetchone()[0]
        self.assertEqual(version, 1)
        self.assertLessEqual({
            "hypothesis_campaign_groups", "hypotheses", "hypothesis_revisions",
            "hypothesis_evidence_refs", "hypothesis_context_refs", "rubric_assessments",
            "quality_gate_runs", "quality_gate_results", "telemetry_assessments",
            "feasibility_assessments", "customer_environment", "authorization_records",
            "challenge_notes", "hypothesis_waivers", "generation_runs", "input_snapshots",
            "hypothesis_reviews", "hypothesis_handoffs"}, tables)
        self.assertIn("hypotheses_identity_immutable", triggers)
        self.assertIn("hypothesis_reviews_append_only_update", triggers)
        self.assertEqual(permission, ("sentinel", "PIR_MANAGE", 1))
        self.assertEqual(ensured, 1)

        CustomerContext(path, USERS.get, self.registry.open, now=lambda: FIXED_NOW)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM context_audit "
                                        "WHERE action='schema.ensure'").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)

    def test_scenario_2_unknown_user_version_still_fails_closed(self):
        path = self.root / "unknown" / "context.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE marker (id TEXT)")
            db.execute("PRAGMA user_version=2")
        with self.assertRaises(RuntimeError):
            CustomerContext(path, USERS.get, self.registry.open)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0], 1)

    def test_scenario_3_append_only_tables_and_hypothesis_identity(self):
        hypothesis = self.create()
        revision_id = hypothesis["current_revision_id"]
        statements = [
            ("UPDATE hypothesis_reviews SET note='x'", ()),
            ("DELETE FROM hypothesis_reviews", ()),
            ("UPDATE hypothesis_revisions SET title='x'", ()),
            ("DELETE FROM hypothesis_revisions", ()),
            ("UPDATE hypothesis_evidence_refs SET claim_id='x'", ()),
            ("DELETE FROM hypothesis_context_refs", ()),
            ("UPDATE input_snapshots SET claim_count=0", ()),
        ]
        for statement, params in statements:
            with closing(sqlite3.connect(self.root / "context.db")) as db, db:
                with self.assertRaises(sqlite3.IntegrityError, msg=statement):
                    db.execute(statement, params)
        for column, value in (("id", str(uuid4())), ("customer_id", self.b),
                              ("origin_kind", "RISK_DRIVEN"), ("trigger_type", "RISK"),
                              ("trigger_ref", "other"), ("proposition_key", "0" * 64),
                              ("created_at", "2020-01-01T00:00:00+00:00")):
            with closing(sqlite3.connect(self.root / "context.db")) as db, db:
                with self.assertRaises(sqlite3.IntegrityError, msg=column):
                    db.execute("UPDATE hypotheses SET %s=? WHERE id=?" % column,
                               (value, hypothesis["id"]))
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            db.execute("UPDATE hypotheses SET state='DRAFT' WHERE id=?", (hypothesis["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM hypothesis_campaign_groups WHERE id=?",
                           (hypothesis["campaign_group_id"],))
            db.execute("UPDATE hypothesis_campaign_groups SET label='renamed' WHERE id=?",
                       (hypothesis["campaign_group_id"],))
            self.assertEqual(db.execute("SELECT label FROM hypothesis_campaign_groups WHERE id=?",
                                        (hypothesis["campaign_group_id"],)).fetchone()[0],
                             "renamed")
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            self.assertEqual(db.execute("SELECT title FROM hypothesis_revisions WHERE id=?",
                                        (revision_id,)).fetchone()[0], "OAuth consent abuse")


class LifecycleTests(StudioFixture):
    def refresh(self, hypothesis_id, customer=None):
        return self.studio.get_hypothesis("analyst_a", customer or self.a, hypothesis_id)

    def approve(self, hypothesis, actor="analyst_b", **changes):
        body = {"decision": "APPROVE",
                "caveat_acknowledgements": ["RELEVANCE_UNKNOWN",
                                            "PIR_INACTIVE_RISK_BASIS"]}
        body.update(self.transition_body(hypothesis))
        body.update(changes)
        return self.studio.review(actor, self.a, hypothesis["id"],
                                  hypothesis["current_revision_id"], body)

    def reject(self, hypothesis, actor="analyst_b", **changes):
        body = {"decision": "REJECT", "reason_code": "REVIEW_REJECTED",
                "note": "Scope is not supported by the cited claim"}
        body.update(self.transition_body(hypothesis))
        body.update(changes)
        return self.studio.review(actor, self.a, hypothesis["id"],
                                  hypothesis["current_revision_id"], body)

    def test_scenario_4_manual_create_is_one_transaction(self):
        hypothesis = self.create()
        self.assertEqual(hypothesis["state"], "DRAFT")
        self.assertEqual(hypothesis["state_version"], 1)
        self.assertEqual(hypothesis["revisions_total"], 1)
        self.assertEqual(hypothesis["revision"]["revision"], 1)
        self.assertIsNone(hypothesis["revision"]["supersedes_id"])
        self.assertEqual(hypothesis["campaign_label"], "oauth-abuse")
        self.assertTrue(hypothesis["revision"]["revision_digest"].startswith("sha256:"))
        self.assertTrue(hypothesis["revision"]["basis_bundle_digest"].startswith("sha256:"))
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM hypotheses").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM hypothesis_revisions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM hypothesis_evidence_refs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM hypothesis_context_refs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM input_snapshots").fetchone()[0], 1)
            review = db.execute("SELECT decision,from_state,to_state,actor_id FROM hypothesis_reviews"
                                ).fetchone()
        self.assertEqual(review, ("CREATE", None, "DRAFT", "analyst_a"))
        self.assertEqual(self.audits("hypothesis.create"), [("analyst_a", "allow", None)])
        self.assertEqual(self.audits("hypothesis.revision.create"), [])

    def test_scenario_5_new_revision_and_closed_state_refusals(self):
        hypothesis = self.create()
        second = self.studio.create_revision(
            "analyst_a", self.a, hypothesis["id"],
            dict(self.revision(title="OAuth consent abuse, refined"),
                 expected_state_version=hypothesis["state_version"]))
        self.assertEqual(second["state"], "DRAFT")
        self.assertEqual(second["state_version"], 2)
        self.assertEqual(second["revisions_total"], 2)
        self.assertEqual(second["revision"]["revision"], 2)
        self.assertEqual(second["revision"]["supersedes_id"], hypothesis["current_revision_id"])
        history = self.studio.list_revisions("analyst_a", self.a, hypothesis["id"])
        self.assertEqual(history["total"], 2)
        self.assertEqual(history["items"][0]["revision"], 2)
        self.assertIn("OAuth consent abuse", history["items"][1]["title"])

        for state in ("APPROVED", "REJECTED", "ARCHIVED", "SUPERSEDED"):
            self.set_state(hypothesis["id"], state)
            before = self.studio.list_revisions("analyst_a", self.a, hypothesis["id"])["total"]
            with self.assertRaises(ContextError) as refused:
                self.studio.create_revision(
                    "analyst_a", self.a, hypothesis["id"],
                    dict(self.revision(), expected_state_version=second["state_version"]))
            self.assertEqual((refused.exception.status, refused.exception.reason),
                             (409, "ILLEGAL_TRANSITION"))
            self.assertEqual(self.studio.list_revisions("analyst_a", self.a,
                                                        hypothesis["id"])["total"], before)

        self.set_state(hypothesis["id"], "DRAFT")
        current = self.refresh(hypothesis["id"])
        submitted = self.submit(current)
        with self.assertRaises(ContextError) as refused:
            self.studio.create_revision("analyst_a", self.a, hypothesis["id"],
                                        dict(self.revision(),
                                             expected_state_version=submitted["state_version"]))
        self.assertEqual(refused.exception.reason, "ILLEGAL_TRANSITION")

    def test_new_revision_keeps_the_claimed_evidence_set(self):
        hypothesis = self.create()
        with self.assertRaises(ContextError) as refused:
            self.studio.create_revision(
                "analyst_a", self.a, hypothesis["id"],
                dict(self.revision(claim_ids=[self.claim_b]),
                     expected_state_version=hypothesis["state_version"]))
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "VALIDATION"))

    def test_scenario_6_state_recomputed_from_the_journal_matches(self):
        path_a = self.create()
        self.assertEqual(self.recomputed_state(path_a["id"]), path_a["state"])
        current = self.submit(path_a)
        self.assertEqual(self.recomputed_state(path_a["id"]), current["state"])
        approved = self.approve(current)
        self.assertEqual(approved["state"], "APPROVED")
        self.assertEqual(self.recomputed_state(path_a["id"]), "APPROVED")
        archived = self.studio.archive(
            "analyst_a", self.a, path_a["id"],
            {"reason_code": "NO_LONGER_RELEVANT", "note": "Retired from the plan",
             **self.transition_body(approved)})
        self.assertEqual(archived["state"], "ARCHIVED")
        self.assertEqual(self.recomputed_state(path_a["id"]), "ARCHIVED")

        path_b = self.create(claim_ids=[self.claim_b], trigger_ref="TL-2026-0002")
        body = {"decision": "REQUEST_EVIDENCE", "reason_code": "EVIDENCE_GAP",
                "note": "Add the consent log source"}
        body.update(self.transition_body(path_b))
        held = self.studio.review("analyst_b", self.a, path_b["id"],
                                  path_b["current_revision_id"], body)
        self.assertEqual(held["state"], "NEEDS_EVIDENCE")
        self.assertEqual(self.recomputed_state(path_b["id"]), "NEEDS_EVIDENCE")
        body = {"decision": "MARK_DATA_GAP", "reason_code": "TELEMETRY_MISSING",
                "note": "No consent telemetry in the environment"}
        body.update(self.transition_body(held))
        gap = self.studio.review("analyst_b", self.a, path_b["id"],
                                 held["current_revision_id"], body)
        self.assertEqual(gap["state"], "DATA_GAP")
        self.assertEqual(self.recomputed_state(path_b["id"]), "DATA_GAP")
        archived = self.studio.archive(
            "analyst_a", self.a, path_b["id"],
            {"reason_code": "DATA_GAP_CLOSED", "note": "Deferred to the next quarter",
             **self.transition_body(gap)})
        self.assertEqual(self.recomputed_state(path_b["id"]), archived["state"])

    def test_scenario_7_stale_state_version_writes_no_review(self):
        hypothesis = self.create()
        before = len(self.reviews(hypothesis["id"]))
        body = {"expected_state_version": 99,
                "expected_revision_digest": hypothesis["revision"]["revision_digest"]}
        with self.assertRaises(ContextError) as refused:
            self.studio.submit("analyst_a", self.a, hypothesis["id"],
                               hypothesis["current_revision_id"], body)
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (409, "STALE_STATE"))
        self.assertEqual(len(self.reviews(hypothesis["id"])), before)
        self.assertEqual(self.refresh(hypothesis["id"])["state"], "DRAFT")
        self.assertEqual(self.audits("hypothesis.submit"),
                         [("analyst_a", "deny", "STALE_STATE")])

    def test_scenario_7_stale_revision_digest_is_stale_input(self):
        hypothesis = self.create()
        before = len(self.reviews(hypothesis["id"]))
        body = {"expected_state_version": 1, "expected_revision_digest": "sha256:" + "0" * 64}
        with self.assertRaises(ContextError) as refused:
            self.studio.submit("analyst_a", self.a, hypothesis["id"],
                               hypothesis["current_revision_id"], body)
        self.assertEqual(refused.exception.reason, "STALE_INPUT")
        self.assertEqual(len(self.reviews(hypothesis["id"])), before)

    def test_scenario_8_illegal_transition_pairs_write_no_review(self):
        hypothesis = self.create()
        before = len(self.reviews(hypothesis["id"]))
        body = {"decision": "APPROVE"}
        body.update(self.transition_body(hypothesis))
        with self.assertRaises(ContextError) as refused:
            self.studio.review("analyst_b", self.a, hypothesis["id"],
                               hypothesis["current_revision_id"], body)
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (409, "ILLEGAL_TRANSITION"))
        self.assertEqual(len(self.reviews(hypothesis["id"])), before)
        self.assertEqual(self.refresh(hypothesis["id"])["state"], "DRAFT")

        current = self.submit(hypothesis)
        with self.assertRaises(ContextError) as refused:
            self.studio.submit("analyst_a", self.a, hypothesis["id"],
                               current["current_revision_id"],
                               self.transition_body(current))
        self.assertEqual(refused.exception.reason, "ILLEGAL_TRANSITION")
        with self.assertRaises(ContextError) as refused:
            self.studio.review("analyst_b", self.a, hypothesis["id"],
                               current["current_revision_id"],
                               {"decision": "MARK_DATA_GAP", "reason_code": "X", "note": "Y",
                                **self.transition_body(current)})
        self.assertEqual(refused.exception.reason, "ILLEGAL_TRANSITION")

    def test_scenario_9_separation_of_duties_denies_without_a_review(self):
        hypothesis = self.create()
        current = self.submit(hypothesis)
        before = len(self.reviews(hypothesis["id"]))
        with self.assertRaises(ContextError) as refused:
            self.approve(current, actor="analyst_a")
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (403, "SEPARATION_OF_DUTIES"))
        self.assertEqual(len(self.reviews(hypothesis["id"])), before)
        self.assertEqual(self.audits("hypothesis.review"),
                         [("analyst_a", "deny", "SEPARATION_OF_DUTIES")])
        approved = self.approve(current)
        self.assertEqual(approved["state"], "APPROVED")
        self.assertEqual(self.audits("hypothesis.review")[-1], ("analyst_b", "allow", None))

    def test_scenario_15_successor_supersedes_and_writes_one_handoff(self):
        first = self.create()
        first = self.approve(self.submit(first))
        self.assertEqual(first["state"], "APPROVED")
        second = self.create(claim_ids=[self.claim_b], trigger_ref="TL-2026-0002",
                             title="Finance-sector targeting")
        second = self.submit(second)
        approved = self.approve(second, actor="analyst_b",
                                supersedes_hypothesis_id=first["id"])
        self.assertEqual(approved["state"], "APPROVED")
        target = self.refresh(first["id"])
        self.assertEqual(target["state"], "SUPERSEDED")
        self.assertEqual(target["superseded_by_hypothesis_id"], second["id"])
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            handoffs = db.execute("SELECT hypothesis_id FROM hypothesis_handoffs "
                                  "ORDER BY rowid").fetchall()
            decisions = [row[0] for row in db.execute(
                "SELECT decision FROM hypothesis_reviews WHERE hypothesis_id=? ORDER BY rowid",
                (first["id"],))]
        self.assertEqual(handoffs, [(first["id"],), (second["id"],)])
        self.assertEqual(decisions, ["CREATE", "SUBMIT", "APPROVE", "SUPERSEDE"])
        self.assertEqual(self.recomputed_state(first["id"]), "SUPERSEDED")

    def test_supersede_target_must_be_approved(self):
        first = self.create()
        second = self.create(claim_ids=[self.claim_b], trigger_ref="TL-2026-0002",
                             title="Finance-sector targeting")
        second = self.submit(second)
        with self.assertRaises(ContextError) as refused:
            self.approve(second, actor="analyst_b", supersedes_hypothesis_id=first["id"])
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (409, "ILLEGAL_TRANSITION"))

    def test_scenario_16_archive_from_each_permitted_state(self):
        draft = self.create()
        archived = self.studio.archive(
            "analyst_a", self.a, draft["id"],
            {"reason_code": "WITHDRAWN", "note": "Retired",
             **self.transition_body(draft)})
        self.assertEqual(archived["state"], "ARCHIVED")
        with self.assertRaises(ContextError) as refused:
            self.studio.archive("analyst_a", self.a, draft["id"],
                                {"reason_code": "WITHDRAWN", "note": "Again",
                                 **self.transition_body(archived)})
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (409, "ILLEGAL_TRANSITION"))

        reviewed = self.submit(self.create(claim_ids=[self.claim_b],
                                           trigger_ref="TL-2026-0002"))
        with self.assertRaises(ContextError) as refused:
            self.studio.archive("analyst_a", self.a, reviewed["id"],
                                {"reason_code": "STOP", "note": "Author cannot archive a review",
                                 **self.transition_body(reviewed)})
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (403, "FORBIDDEN_ROLE"))
        by_admin = self.studio.archive("admin2", self.a, reviewed["id"],
                                       {"reason_code": "STOP", "note": "Administrator decision",
                                        **self.transition_body(reviewed)})
        self.assertEqual(by_admin["state"], "ARCHIVED")

    def test_scenario_18_actor_null_is_stored_and_never_inferred(self):
        hypothesis = self.create()
        self.assertIsNone(hypothesis["revision"]["able"]["actor"])
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            self.assertIsNone(db.execute("SELECT actor FROM hypothesis_revisions WHERE id=?",
                                        (hypothesis["current_revision_id"],)).fetchone()[0])
        second = self.studio.create_revision(
            "analyst_a", self.a, hypothesis["id"],
            dict(self.revision(), expected_state_version=hypothesis["state_version"]))
        self.assertIsNone(second["revision"]["able"]["actor"])


class IsolationAndRecordTests(StudioFixture):
    def test_duplicate_proposition_is_refused_without_a_row(self):
        self.create()
        with self.assertRaises(ContextError) as refused:
            self.create()
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (409, "DUPLICATE_HYPOTHESIS"))
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM hypotheses").fetchone()[0], 1)
        other = self.create(customer=self.b)
        self.assertEqual(other["customer_id"], self.b)

    def test_cross_customer_reads_use_the_uniform_404(self):
        hypothesis = self.create()
        with self.assertRaises(ContextError) as refused:
            self.studio.get_hypothesis("analyst_b", self.b, hypothesis["id"])
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (404, "NOT_FOUND"))
        listed = self.studio.list_hypotheses("analyst_b", self.b)
        self.assertEqual(listed["total"], 0)
        self.assertEqual(self.studio.list_hypotheses("analyst_a", self.a)["total"], 1)

    def test_environment_and_authorization_are_admin_only_and_scoped(self):
        body = {"environment_type": "ON_PREM", "siem_product": "QRadar", "siem_version": "7.5",
                "edr_product": None, "edr_version": None, "retention_days": 90,
                "telemetry_retention_note": "90 days hot storage",
                "roe_reference": "ROE-2026-01",
                "data_handling": {"egress_allowed": False, "allowed_fields": [],
                                  "residency": "KZ"},
                "escalation_owner": "soc-lead", "data_class": "SYNTHETIC",
                "supersedes_id": None}
        with self.assertRaises(ContextError) as refused:
            self.studio.create_environment("analyst_a", self.a, dict(body))
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (403, "FORBIDDEN_ROLE"))
        first = self.studio.create_environment("admin2", self.a, dict(body))
        self.assertEqual(first["revision"], 1)
        second = self.studio.create_environment("admin2", self.a, dict(body))
        self.assertEqual(second["revision"], 2)
        self.assertEqual(self.studio.list_environments("analyst_a", self.a)["total"], 2)

        authorization = {"status": "AUTHORIZED", "allowed_actions": ["query"],
                         "valid_from": "2026-11-01", "valid_until": "2027-11-01",
                         "environment_revision_id": first["id"], "supersedes_id": None}
        with self.assertRaises(ContextError) as refused:
            self.studio.create_authorization("analyst_a", self.a, dict(authorization))
        self.assertEqual(refused.exception.reason, "FORBIDDEN_ROLE")
        created = self.studio.create_authorization("admin2", self.a, dict(authorization))
        self.assertEqual(created["revision"], 1)

        foreign = self.studio.create_environment("admin2", self.b, dict(body))
        with self.assertRaises(ContextError) as refused:
            self.studio.create_authorization(
                "admin2", self.a, dict(authorization, environment_revision_id=foreign["id"]))
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "VALIDATION"))

    def test_environment_rejects_unknown_data_handling_keys(self):
        body = {"environment_type": "ON_PREM", "roe_reference": "ROE-2026-01",
                "data_handling": {"egress_allowed": False, "allowed_fields": [],
                                  "residency": None, "unknown_key": "x"},
                "escalation_owner": "soc-lead", "data_class": "SYNTHETIC"}
        with self.assertRaises(ContextError) as refused:
            self.studio.create_environment("admin2", self.a, body)
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "VALIDATION"))

    def test_evidence_reference_must_resolve_in_the_bundle(self):
        with self.assertRaises(ContextError) as refused:
            self.create(claim_ids=[str(uuid4())])
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "GATES_BLOCKED"))
        self.assertEqual(refused.exception.gate_codes, ["REF_CLAIM_UNKNOWN"])
        self.assertEqual(refused.exception.field, "/revision/claim_ids")
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM hypotheses").fetchone()[0], 0)

    def test_review_requires_reason_and_note(self):
        hypothesis = self.submit(self.create())
        body = {"decision": "REJECT"}
        body.update(self.transition_body(hypothesis))
        with self.assertRaises(ContextError) as refused:
            self.studio.review("analyst_b", self.a, hypothesis["id"],
                               hypothesis["current_revision_id"], body)
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "VALIDATION"))
        rejected = LifecycleTests.reject(self, hypothesis)
        self.assertEqual(rejected["state"], "REJECTED")


class SecurityReworkTests(StudioFixture):
    """Regression contracts for the CTI-65 security rework (P2-1, P2-2, P3-1, P3-2, P3-4)."""

    def get(self, hypothesis_id, customer=None, actor="analyst_a"):
        return self.studio.get_hypothesis(actor, customer or self.a, hypothesis_id)

    def stable_bundle(self, claim_ids):
        bundle = self.bundle(claim_ids)
        for item in bundle["items"]:
            item["evidence_record_id"] = "evidence:" + item["claim_id"]
            item["assessment"]["id"] = "assessment:" + item["claim_id"]
            item["origin"]["origin_id"] = "origin:" + item["claim_id"]
        bundle["digest"] = digest("sha256:", {"items": bundle["items"],
                                             "missing": bundle["missing"]})
        return bundle

    def counts(self):
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            return {table: db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                    for table in ("hypotheses", "hypothesis_revisions",
                                  "hypothesis_reviews", "hypothesis_context_refs")}

    def hold(self, hypothesis, decision="REQUEST_EVIDENCE", actor="analyst_b"):
        body = {"decision": decision, "reason_code": "EVIDENCE_GAP",
                "note": "Add the consent log source"}
        body.update(self.transition_body(hypothesis))
        return self.studio.review(actor, self.a, hypothesis["id"],
                                  hypothesis["current_revision_id"], body)

    # --- P2-1 ------------------------------------------------------------
    def test_p2_1_author_cannot_request_evidence_on_own_review(self):
        hypothesis = self.create()
        current = self.submit(hypothesis)
        before = self.counts()
        body = {"decision": "REQUEST_EVIDENCE", "reason_code": "EVIDENCE_GAP",
                "note": "Add the consent log source"}
        body.update(self.transition_body(current))
        with self.assertRaises(ContextError) as refused:
            self.studio.review("analyst_a", self.a, hypothesis["id"],
                               current["current_revision_id"], body)
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (403, "SEPARATION_OF_DUTIES"))
        self.assertEqual(self.get(hypothesis["id"])["state"], "UNDER_REVIEW")
        after = self.counts()
        self.assertEqual(after["hypothesis_revisions"], before["hypothesis_revisions"])
        self.assertEqual(after["hypothesis_reviews"], before["hypothesis_reviews"])
        self.assertEqual(self.audits("hypothesis.review"),
                         [("analyst_a", "deny", "SEPARATION_OF_DUTIES")])

    def test_p2_1_author_cannot_mark_data_gap_from_draft(self):
        hypothesis = self.create()
        before = self.counts()
        body = {"decision": "MARK_DATA_GAP", "reason_code": "TELEMETRY_MISSING",
                "note": "No consent telemetry in the environment"}
        body.update(self.transition_body(hypothesis))
        with self.assertRaises(ContextError) as refused:
            self.studio.review("analyst_a", self.a, hypothesis["id"],
                               hypothesis["current_revision_id"], body)
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (403, "SEPARATION_OF_DUTIES"))
        self.assertEqual(self.get(hypothesis["id"])["state"], "DRAFT")
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.audits("hypothesis.review"),
                         [("analyst_a", "deny", "SEPARATION_OF_DUTIES")])

    def test_p2_1_second_analyst_can_request_evidence_under_review(self):
        hypothesis = self.submit(self.create())
        held = self.hold(hypothesis)
        self.assertEqual(held["state"], "NEEDS_EVIDENCE")
        self.assertEqual(self.audits("hypothesis.review")[-1], ("analyst_b", "allow", None))

    # --- P2-2 ------------------------------------------------------------
    def test_p2_2_create_refuses_a_foreign_pir_revision(self):
        foreign = self.pir(self.b, "analyst_b")
        before = self.counts()
        with self.assertRaises(ContextError) as refused:
            self.create(pir_revision_id=foreign)
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "VALIDATION"))
        self.assertEqual(refused.exception.detail, "Unknown PIR revision for this customer")
        self.assertEqual(refused.exception.field, "/revision/pir_revision_id")
        self.assertEqual(self.counts(), before)

    def test_p2_2_revision_refuses_a_foreign_pir_revision(self):
        hypothesis = self.create()
        foreign = self.pir(self.b, "analyst_b")
        before = self.counts()
        with self.assertRaises(ContextError) as refused:
            self.studio.create_revision(
                "analyst_a", self.a, hypothesis["id"],
                dict(self.revision(title="Refined"), pir_revision_id=foreign,
                     expected_state_version=hypothesis["state_version"]))
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "VALIDATION"))
        self.assertEqual(refused.exception.field, "/revision/pir_revision_id")
        current = self.get(hypothesis["id"])
        self.assertEqual(current["state"], "DRAFT")
        self.assertEqual(current["revisions_total"], 1)
        self.assertEqual(self.counts(), before)

    def test_p2_2_own_pir_revision_is_accepted(self):
        own = self.pir(self.a, "analyst_a")
        created = self.create(pir_revision_id=own)
        self.assertEqual(created["state"], "DRAFT")
        with closing(sqlite3.connect(self.root / "context.db")) as db:
            stored = db.execute("SELECT pir_revision_id FROM hypothesis_context_refs "
                                "WHERE revision_id=?",
                                (created["current_revision_id"],)).fetchone()[0]
        self.assertEqual(stored, own)

    def test_p2_2_context_ref_trigger_blocks_a_foreign_pair(self):
        own = self.pir(self.a, "analyst_a")
        hypothesis = self.create(pir_revision_id=own)
        second = self.create(claim_ids=[self.claim_b], trigger_ref="TL-2026-0002",
                             title="Finance-sector targeting")
        foreign = self.pir(self.b, "analyst_b")
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM hypothesis_context_refs WHERE revision_id=?",
                             (hypothesis["current_revision_id"],)).fetchone()
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO hypothesis_context_refs(id,hypothesis_id,revision_id,"
                    "customer_id,pir_id,pir_revision_id,pir_priority,pir_alignment,"
                    "applicability,assessment_overall,telemetry_feasibility,"
                    "inventory_revision_id,relevance_assessment_id,business_impact,"
                    "exposure_state,risk_reference,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (str(uuid4()), second["id"], second["current_revision_id"], self.a,
                     row["pir_id"], foreign, row["pir_priority"], row["pir_alignment"],
                     row["applicability"], row["assessment_overall"],
                     row["telemetry_feasibility"], row["inventory_revision_id"],
                     row["relevance_assessment_id"], row["business_impact"],
                     row["exposure_state"], row["risk_reference"], FIXED_NOW.isoformat()))
            self.assertEqual(db.execute("SELECT count(*) FROM hypothesis_context_refs"
                                        ).fetchone()[0], 2)

    # --- P3-1 ------------------------------------------------------------
    def test_p3_1_admin_cannot_create_a_revision_on_another_authors_hypothesis(self):
        hypothesis = self.create()
        before = self.counts()
        with self.assertRaises(ContextError) as refused:
            self.studio.create_revision(
                "admin2", self.a, hypothesis["id"],
                dict(self.revision(title="Administrator edit"),
                     expected_state_version=hypothesis["state_version"]))
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (403, "FORBIDDEN_ROLE"))
        current = self.get(hypothesis["id"])
        self.assertEqual(current["state"], "DRAFT")
        self.assertEqual(current["revisions_total"], 1)
        self.assertEqual(self.counts(), before)

    # --- P3-2 ------------------------------------------------------------
    def test_p3_2_rework_with_the_same_content_is_refused(self):
        self.studio.bundle_lookup = self.stable_bundle
        held = self.hold(self.create())
        self.assertEqual(held["state"], "NEEDS_EVIDENCE")
        before = held["revisions_total"]
        with self.assertRaises(ContextError) as refused:
            self.studio.create_revision(
                "analyst_a", self.a, held["id"],
                dict(self.revision(), expected_state_version=held["state_version"]))
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (422, "VALIDATION"))
        self.assertEqual(refused.exception.detail,
                         "A rework revision must change the evidence basis or the telemetry")
        current = self.get(held["id"])
        self.assertEqual(current["state"], "NEEDS_EVIDENCE")
        self.assertEqual(current["revisions_total"], before)

    def test_p3_2_rework_accepts_changed_data_components(self):
        self.studio.bundle_lookup = self.stable_bundle
        held = self.hold(self.create())
        changed = self.studio.create_revision(
            "analyst_a", self.a, held["id"],
            dict(self.revision(data_components=["Application Log: Application Log Content",
                                                "Network Traffic: Network Traffic Content"]),
                 expected_state_version=held["state_version"]))
        self.assertEqual(changed["state"], "DRAFT")
        self.assertEqual(changed["revisions_total"], 2)

    def test_p3_2_rework_accepts_a_changed_technique_basis(self):
        self.studio.bundle_lookup = self.stable_bundle
        held = self.hold(self.create())
        changed = self.studio.create_revision(
            "analyst_a", self.a, held["id"],
            dict(self.revision(attack_techniques=["T1550.001", "T1078"]),
                 expected_state_version=held["state_version"]))
        self.assertEqual(changed["state"], "DRAFT")
        self.assertEqual(changed["revision"]["attack_techniques"], ["T1550.001", "T1078"])

    # --- P3-4 ------------------------------------------------------------
    def test_p3_4_created_by_is_immutable_and_state_updates_pass(self):
        hypothesis = self.create()
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE hypotheses SET created_by='analyst_b' WHERE id=?",
                           (hypothesis["id"],))
        self.assertEqual(self.get(hypothesis["id"])["created_by"], "analyst_a")
        with closing(sqlite3.connect(self.root / "context.db")) as db, db:
            db.execute("UPDATE hypotheses SET state='NEEDS_EVIDENCE', "
                       "state_version=state_version+1, updated_at=?, updated_by='analyst_b' "
                       "WHERE id=?", ("2026-11-26T12:30:00+00:00", hypothesis["id"]))
            row = db.execute("SELECT state,state_version,updated_by,created_by FROM hypotheses "
                             "WHERE id=?", (hypothesis["id"],)).fetchone()
        self.assertEqual(tuple(row), ("NEEDS_EVIDENCE", 2, "analyst_b", "analyst_a"))
