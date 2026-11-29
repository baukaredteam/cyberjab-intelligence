"""CTI-57 M4.2 store and HTTP tests: evidence origins and lineage-aware corroboration.

Scenarios 1, 3-13 and 34-37 from docs/cyberjab/spec-m4-assessment.md.
Provider traffic never leaves fixtures.
"""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from customer_registry_routes import registry_response_policy
from shared_intel import (ASSIGNMENT_LIMIT, PROVIDER_ORIGIN_KEY, SharedIntel,
                          SharedIntelError)
from shared_intel_routes import build_router

FIXTURES = Path(__file__).resolve().parent / "test_data" / "threadlinqs"
FIXED_NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
PROPOSITION = {"subject_type": "ACTOR", "subject_value": "Synthetic Bear",
               "predicate": "associated_with_threat", "object_type": "THREAT",
               "object_value": "TL-2026-0001"}
FORBIDDEN = ("score", "average", "percent", "probability", "combined", "rating_value")


def review_body(subject_type, subject_id, decision, reason_code=None, note=None):
    return {"subject_type": subject_type, "subject_id": subject_id, "decision": decision,
            "reason_code": reason_code, "note": note}


def origin_body(origin_key="vendor-report:acme-2026-11",
                origin_kind="VENDOR_REPORT",
                label="Acme vendor report, November 2026",
                note="dossier attributes the sample to this vendor report",
                supersedes_id=None):
    return {"origin_key": origin_key, "origin_kind": origin_kind, "label": label,
            "note": note, "supersedes_id": supersedes_id}


def rating_body(evidence_id, claim_id=None, supersedes_id=None):
    return {"evidence_record_id": evidence_id, "claim_id": claim_id,
            "source_reliability": "B", "information_credibility": "2",
            "analyst_confidence": "MODERATE",
            "rationale": "vendor report repeated by the provider",
            "supersedes_id": supersedes_id}


class StoreHarness(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "intel.db"
        self.fixtures = Path(self.temp.name) / "fixtures"
        shutil.copytree(FIXTURES, self.fixtures)
        self.store = SharedIntel(self.path, fixture_dir=self.fixtures)

    def import_fixture(self, name="threat-minimal"):
        return self.store.import_run("admin", "FIXTURE", {"fixture": name})

    def evidence(self, index=0):
        return self.store.list_evidence("analyst")["items"][index]

    def claim(self, evidence_id=None, index=0):
        evidence_id = evidence_id or self.evidence()["id"]
        return self.store.get_evidence("analyst", evidence_id)["claims"][index]

    def rate(self, actor="author", evidence_id=None, claim_id=None, supersedes_id=None,
             rationale="vendor report repeated by the provider"):
        if evidence_id is None and claim_id is None:
            evidence_id = self.evidence()["id"]
        data = rating_body(evidence_id, claim_id, supersedes_id)
        data["rationale"] = rationale
        return self.store.create_assessment(actor, data)[0]

    def create_origin(self, evidence_id=None, origin_key="vendor-report:acme-2026-11",
                      origin_kind="VENDOR_REPORT",
                      label="Acme vendor report, November 2026",
                      note="dossier attributes the sample to this vendor report",
                      supersedes_id=None, actor="author"):
        evidence_id = evidence_id or self.evidence()["id"]
        return self.store.create_origin_assignment(
            actor, evidence_id,
            origin_body(origin_key, origin_kind, label, note, supersedes_id))

    def origins(self, evidence_id=None):
        return self.store.list_evidence_origins("analyst",
                                                evidence_id or self.evidence()["id"])

    def corroboration(self, claim_id):
        return self.store.claim_corroboration("analyst", claim_id)

    def review(self, actor, subject_type, subject_id, decision, note=None, reason_code=None):
        return self.store.review_subject(actor, review_body(
            subject_type, subject_id, decision, reason_code, note))

    def audit_rows(self, action=None, decision=None):
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            clauses, params = [], []
            if action:
                clauses.append("action=?")
                params.append(action)
            if decision:
                clauses.append("decision=?")
                params.append(decision)
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            return [dict(row) for row in db.execute(
                "SELECT * FROM shared_audit" + where + " ORDER BY sequence", params)]

    def change_summary(self, summary):
        path = self.fixtures / "threat-minimal.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["responses"]["get_threat"][0]["structuredContent"]["threats"][0]["summary"] = summary
        path.write_text(json.dumps(data), encoding="utf-8")

    def run_id(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT id FROM import_runs LIMIT 1").fetchone()[0]

    def seed_record(self, external_id, proposition=None, state="ACTIVE", is_current=1,
                    version=1, record_id=None, claim_id=None):
        proposition = proposition or PROPOSITION
        record_id = record_id or str(uuid4())
        claim_id = claim_id or str(uuid4())
        now = FIXED_NOW.isoformat()
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(
                "INSERT INTO evidence_records(id,provider_id,tool_name,object_type,external_id,"
                "version,is_current,content_hash,title,summary,body,fields_json,source_url,"
                "attribution,published_at,provider_updated_at,retrieved_at,as_of,freshness_json,"
                "license_class,retention_until,truncated,trust_level,state,import_run_id,"
                "supersedes_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (record_id, "threadlinqs", "get_threat", "THREAT", external_id, version,
                 is_current, "0" * 64, "Synthetic seeded record", "Synthetic seeded summary",
                 None, "{}", None, "Threadlinqs Intelligence; fixture", None, None, now,
                 now, "{}", "QUOTE_CITE_ATTRIBUTION", None, 0, "UNTRUSTED_EXTERNAL",
                 state, self.run_id(), None, now))
            db.execute(
                "INSERT INTO evidence_claims(id,evidence_id,subject_type,subject_value,predicate,"
                "object_type,object_value,provider_basis,extraction_method,review_state,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (claim_id, record_id, proposition["subject_type"],
                 proposition["subject_value"], proposition["predicate"],
                 proposition["object_type"], proposition["object_value"], None,
                 "ADAPTER_DIRECT", "PROPOSED", now))
        return record_id, claim_id

    def insert_review(self, claim_id=None, assignment_id=None):
        with sqlite3.connect(self.path) as db:
            db.execute(
                "INSERT INTO reviews(id,assessment_id,claim_id,assignment_id,from_state,"
                "to_state,reason_code,note,actor_id,request_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), None, claim_id, assignment_id, "PROPOSED", "ACCEPTED",
                 None, None, "seed-reviewer", "seed", FIXED_NOW.isoformat()))

    def insert_origin(self, key, kind="VENDOR_REPORT", label=None):
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT id FROM evidence_origins WHERE origin_key=?",
                             (key,)).fetchone()
            if row is not None:
                return row[0]
            origin_id = str(uuid4())
            db.execute("INSERT INTO evidence_origins(id,origin_key,origin_kind,label,"
                       "created_at,created_by) VALUES(?,?,?,?,?,?)",
                       (origin_id, key, kind, label or key, FIXED_NOW.isoformat(), "seed"))
            return origin_id

    def insert_assignment(self, record_id, origin_id):
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA foreign_keys=ON")
            identity = db.execute(
                "SELECT provider_id,object_type,external_id FROM evidence_records WHERE id=?",
                (record_id,)).fetchone()
            assignment_id = str(uuid4())
            db.execute(
                "INSERT INTO evidence_origin_assignments(id,provider_id,object_type,external_id,"
                "origin_id,note,supersedes_id,created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                (assignment_id, *identity, origin_id, "seeded lineage basis", None,
                 FIXED_NOW.isoformat(), "seed"))
            return assignment_id

    def seed_accepted_identity(self, index, origin_key=None):
        record_id, claim_id = self.seed_record("TL-2026-%04d" % (9000 + index))
        self.insert_review(claim_id=claim_id)
        if origin_key is not None:
            origin_id = self.insert_origin(origin_key, label="Seeded origin %d" % index)
            assignment_id = self.insert_assignment(record_id, origin_id)
            self.insert_review(assignment_id=assignment_id)
        return record_id, claim_id

    def accept_claim(self, claim_id, actor="reviewer"):
        return self.review(actor, "CLAIM", claim_id, "ACCEPT")

    def accept_origin(self, assignment_id, actor="reviewer"):
        return self.review(actor, "ORIGIN", assignment_id, "ACCEPT")


class OriginStoreTests(StoreHarness):
    # -- scenario 1 / A9: additive upgrade of a pre-M4.2 store ---------------

    def test_pre_m42_database_gains_assignment_objects_without_touching_rows(self):
        self.import_fixture()
        created = self.create_origin()
        self.accept_origin(created["id"])

        def snapshot():
            with sqlite3.connect(self.path) as db:
                return {table: db.execute(
                    "SELECT * FROM " + table + " ORDER BY rowid").fetchall()
                    for table in ("evidence_records", "evidence_claims", "shared_audit",
                                  "evidence_origins", "reviews")}

        before = snapshot()
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE evidence_origin_assignments")
            for trigger in ("evidence_origins_update", "evidence_origins_delete",
                            "evidence_origins_key_format", "reviews_assignment_exists"):
                db.execute("DROP TRIGGER IF EXISTS " + trigger)
        SharedIntel(self.path, fixture_dir=self.fixtures)
        after = snapshot()
        for table in ("evidence_records", "evidence_claims", "shared_audit",
                      "evidence_origins", "reviews"):
            self.assertEqual(after[table], before[table], table)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            objects = {(row[0], row[1]) for row in db.execute(
                "SELECT type, name FROM sqlite_master")}
            self.assertTrue({
                ("table", "evidence_origin_assignments"),
                ("index", "evidence_origin_assignments_identity"),
                ("trigger", "evidence_origin_assignments_update"),
                ("trigger", "evidence_origin_assignments_delete"),
                ("trigger", "evidence_origin_assignments_supersedes"),
                ("trigger", "evidence_origins_update"),
                ("trigger", "evidence_origins_delete"),
                ("trigger", "reviews_assignment_exists"),
            } <= objects)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_origins WHERE origin_key=?",
                (PROVIDER_ORIGIN_KEY,)).fetchone()[0], 1)

    def test_origins_and_assignments_are_append_only(self):
        self.import_fixture()
        created = self.create_origin()
        other_record, _ = self.seed_record("TL-2026-9101")
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA foreign_keys=ON")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE evidence_origins SET label='edited' WHERE origin_key=?",
                           (PROVIDER_ORIGIN_KEY,))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM evidence_origins WHERE origin_key=?",
                           (PROVIDER_ORIGIN_KEY,))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE evidence_origin_assignments SET note='edited' WHERE id=?",
                           (created["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM evidence_origin_assignments WHERE id=?",
                           (created["id"],))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO evidence_origin_assignments(id,provider_id,object_type,"
                    "external_id,origin_id,note,supersedes_id,created_at,created_by) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (str(uuid4()), "threadlinqs", "THREAT", "TL-2026-9101",
                     created["origin_id"], "cross identity", created["id"],
                     FIXED_NOW.isoformat(), "author"))

    # -- scenario 3 -------------------------------------------------------

    def test_imported_evidence_without_assignment_reports_provider_origin(self):
        self.import_fixture()
        result = self.origins()
        self.assertEqual(result["identity"],
                         {"provider_id": "threadlinqs", "object_type": "THREAT",
                          "external_id": "TL-2026-0001"})
        for key in ("counting_effective", "display_effective"):
            effective = result[key]
            self.assertEqual(effective["origin_key"], PROVIDER_ORIGIN_KEY)
            self.assertEqual(effective["origin_kind"], "PROVIDER")
            self.assertEqual(effective["review_state"], "ACCEPTED")
            self.assertIsNone(effective["assignment_id"])
        self.assertEqual(result["assignments"], [])

    # -- origin creation, normalization and conflict -----------------------

    def test_origin_key_is_normalised_and_identical_values_reuse_the_row(self):
        self.import_fixture()
        first = self.create_origin(origin_key="  Vendor-Report:Acme-2026-11  ")
        self.assertEqual(first["origin_key"], "vendor-report:acme-2026-11")
        self.assertEqual(first["review_state"], "PROPOSED")
        self.assertEqual(first["display_effective"]["origin_key"],
                         "vendor-report:acme-2026-11")
        self.assertEqual(first["display_effective"]["review_state"], "PROPOSED")
        self.assertEqual(first["counting_effective"]["origin_key"], PROVIDER_ORIGIN_KEY)

        other, _ = self.seed_record("TL-2026-9201")
        reused = self.create_origin(
            evidence_id=other, origin_key="VENDOR-REPORT:ACME-2026-11",
            label="Acme vendor report, November 2026")
        self.assertEqual(reused["origin_id"], first["origin_id"])
        self.assertEqual(len(self.audit_rows("origin.create", "allow")), 1)
        self.assertEqual(len(self.audit_rows("origin.assign", "allow")), 2)

        third, _ = self.seed_record("TL-2026-9202")
        with self.assertRaises(SharedIntelError) as conflict:
            self.create_origin(evidence_id=third,
                               origin_key="vendor-report:acme-2026-11",
                               label="A different label")
        self.assertEqual((conflict.exception.status, conflict.exception.reason),
                         (409, "ORIGIN_KEY_CONFLICT"))
        denied = self.audit_rows("origin.assign", "deny")
        self.assertEqual(denied[-1]["detail_code"], "ORIGIN_KEY_CONFLICT")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_origin_assignments").fetchone()[0], 2)

    def test_invalid_origin_values_are_refused_without_rows(self):
        self.import_fixture()
        cases = (
            ({"origin_key": "ab"}, "VALIDATION"),
            ({"origin_key": "bad key"}, "VALIDATION"),
            ({"origin_kind": "FEED"}, "VALIDATION"),
            ({"label": ""}, "VALIDATION"),
            ({"note": ""}, "VALIDATION"),
            ({"note": "n" * 1001}, "VALIDATION"),
        )
        base = origin_body()
        for change, reason in cases:
            data = dict(base)
            data.update(change)
            with self.assertRaises(SharedIntelError) as refused:
                self.store.create_origin_assignment("author", self.evidence()["id"], data)
            self.assertEqual((refused.exception.status, refused.exception.reason),
                             (422, reason))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_origin_assignments").fetchone()[0], 0)

    # -- assignment resolution and linearity ------------------------------

    def test_unknown_malformed_and_tombstoned_targets_are_uniform_404(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        claim_id = self.claim()["id"]
        for target in ("not-a-uuid", str(uuid4())):
            with self.assertRaises(SharedIntelError) as missing:
                self.create_origin(evidence_id=target)
            self.assertEqual((missing.exception.status, missing.exception.reason),
                             (404, "NOT_FOUND"))
        denied = self.audit_rows("origin.assign", "deny")
        self.assertEqual(denied[0]["entity_id"], "not-a-uuid")
        self.assertEqual(denied[1]["entity_id"], denied[1]["entity_id"])

        created = self.create_origin()
        self.accept_origin(created["id"])
        self.store.tombstone("admin", evidence_id)
        for call in (lambda: self.create_origin(evidence_id=evidence_id),
                     lambda: self.origins(evidence_id),
                     lambda: self.corroboration(claim_id)):
            with self.assertRaises(SharedIntelError) as gone:
                call()
            self.assertEqual((gone.exception.status, gone.exception.reason),
                             (404, "NOT_FOUND"))

    def test_locked_and_superseded_identities_refuse_new_assignments(self):
        self.path = Path(self.temp.name) / "locked.db"
        self.store = SharedIntel(self.path, fixture_dir=self.fixtures)
        self.import_fixture("threat-locked")
        with self.assertRaises(SharedIntelError) as locked:
            self.create_origin()
        self.assertEqual((locked.exception.status, locked.exception.reason),
                         (409, "SUBJECT_NOT_CURRENT"))

        self.path = Path(self.temp.name) / "superseded.db"
        self.store = SharedIntel(self.path, fixture_dir=self.fixtures)
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE evidence_records SET is_current=0 WHERE id=?", (evidence_id,))
        with self.assertRaises(SharedIntelError) as superseded:
            self.create_origin(evidence_id=evidence_id)
        self.assertEqual((superseded.exception.status, superseded.exception.reason),
                         (409, "SUBJECT_NOT_CURRENT"))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE evidence_records SET state='LOCKED' WHERE id=?", (evidence_id,))
        with self.assertRaises(SharedIntelError) as locked_only:
            self.create_origin(evidence_id=evidence_id)
        self.assertEqual((locked_only.exception.status, locked_only.exception.reason),
                         (409, "SUBJECT_NOT_CURRENT"))

    def test_assignment_linearity_requires_the_newest_id(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        with self.assertRaises(SharedIntelError) as premature:
            self.create_origin(supersedes_id=str(uuid4()))
        self.assertEqual((premature.exception.status, premature.exception.reason),
                         (409, "NOT_LATEST_VERSION"))
        first = self.create_origin()
        with self.assertRaises(SharedIntelError) as missing_supersedes:
            self.create_origin(origin_key="vendor-report:other")
        self.assertEqual((missing_supersedes.exception.status,
                          missing_supersedes.exception.reason),
                         (409, "NOT_LATEST_VERSION"))
        with self.assertRaises(SharedIntelError) as wrong:
            self.create_origin(origin_key="vendor-report:other",
                               supersedes_id=str(uuid4()))
        self.assertEqual((wrong.exception.status, wrong.exception.reason),
                         (409, "NOT_LATEST_VERSION"))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_origin_assignments").fetchone()[0], 1)

        second = self.create_origin(origin_key="vendor-report:other",
                                    label="Another vendor report",
                                    supersedes_id=first["id"])
        self.assertEqual(second["supersedes_id"], first["id"])
        history = self.origins(evidence_id)["assignments"]
        self.assertEqual([item["id"] for item in history], [second["id"], first["id"]])
        self.assertTrue(all(item["created_by"] == "author" for item in history))

    def test_assignment_limit(self):
        self.import_fixture()
        current = self.create_origin()
        for _ in range(ASSIGNMENT_LIMIT - 1):
            current = self.create_origin(supersedes_id=current["id"])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_origin_assignments").fetchone()[0],
                ASSIGNMENT_LIMIT)
        with self.assertRaises(SharedIntelError) as limit:
            self.create_origin(supersedes_id=current["id"])
        self.assertEqual((limit.exception.status, limit.exception.reason),
                         (409, "ASSIGNMENT_LIMIT"))
        self.assertEqual(self.audit_rows("origin.assign", "deny")[-1]["detail_code"],
                         "ASSIGNMENT_LIMIT")

    # -- scenario 4 -------------------------------------------------------

    def test_two_identities_one_origin_then_a_second_origin(self):
        self.import_fixture()
        record_a, claim_a = self.seed_record("TL-2026-9301")
        record_b, claim_b = self.seed_record("TL-2026-9302")
        self.accept_claim(claim_a)
        self.accept_claim(claim_b)
        self.assertEqual(self.corroboration(claim_a)["independent_lines"], 1)

        assignment_a = self.create_origin(record_a, origin_key="vendor-report:acme",
                                          label="Acme vendor report")
        self.accept_origin(assignment_a["id"])
        assignment_b = self.create_origin(record_b, origin_key="vendor-report:acme",
                                          label="Acme vendor report")
        self.accept_origin(assignment_b["id"])
        one = self.corroboration(claim_a)
        self.assertEqual(one["independent_lines"], 1)
        self.assertEqual([item["origin_key"] for item in one["origins"]],
                         ["vendor-report:acme"])
        self.assertEqual(set(one["origins"][0]["evidence_ids"]), {record_a, record_b})

        second = self.create_origin(
            record_b, origin_key="primary-source:acme-sample",
            origin_kind="PRIMARY_SOURCE", label="Acme primary sample",
            supersedes_id=assignment_b["id"])
        self.accept_origin(second["id"])
        two = self.corroboration(claim_a)
        self.assertEqual(two["independent_lines"], 2)
        self.assertEqual({item["origin_key"] for item in two["origins"]},
                         {"vendor-report:acme", "primary-source:acme-sample"})

    # -- scenario 5 -------------------------------------------------------

    def test_ten_dossiers_with_default_origin_count_once(self):
        self.import_fixture()
        claim_ids = [self.seed_accepted_identity(index)[1] for index in range(10)]
        result = self.corroboration(claim_ids[0])
        self.assertEqual(result["independent_lines"], 1)
        self.assertEqual(len(result["origins"]), 1)
        self.assertEqual(result["origins"][0]["origin_key"], PROVIDER_ORIGIN_KEY)
        self.assertEqual(len(result["origins"][0]["evidence_ids"]), 10)
        self.assertFalse(result["truncated"])

    # -- scenario 6 -------------------------------------------------------

    def test_one_analyst_cannot_raise_the_count(self):
        self.import_fixture()
        _, claim_a = self.seed_record("TL-2026-9401")
        record_b, claim_b = self.seed_record("TL-2026-9402")
        self.accept_claim(claim_a)
        self.accept_claim(claim_b)
        proposed = self.create_origin(record_b, origin_key="vendor-report:acme",
                                      label="Acme vendor report")
        self.assertEqual(self.corroboration(claim_a)["independent_lines"], 1)

        with self.assertRaises(SharedIntelError) as self_review:
            self.accept_origin(proposed["id"], actor="author")
        self.assertEqual((self_review.exception.status, self_review.exception.reason),
                         (403, "SEPARATION_OF_DUTIES"))
        for decision, note in (("REJECT", "own rejection"),
                               ("REQUEST_EVIDENCE", "own request")):
            with self.assertRaises(SharedIntelError) as refused:
                self.review("author", "ORIGIN", proposed["id"], decision, note)
            self.assertEqual((refused.exception.status, refused.exception.reason),
                             (403, "SEPARATION_OF_DUTIES"))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM reviews WHERE assignment_id=?",
                (proposed["id"],)).fetchone()[0], 0)
        self.assertEqual(len(self.audit_rows("origin.review", "deny")), 3)
        self.assertEqual(self.corroboration(claim_a)["independent_lines"], 1)

        self.accept_origin(proposed["id"])
        self.assertEqual(self.corroboration(claim_a)["independent_lines"], 2)
        rejected = self.create_origin(record_b, origin_key="community:mirror",
                                      origin_kind="COMMUNITY", label="Community mirror",
                                      supersedes_id=proposed["id"])
        self.review("reviewer", "ORIGIN", rejected["id"], "REJECT",
                    note="the mirror is not a distinct root")
        self.assertEqual(self.corroboration(claim_a)["independent_lines"], 2)

    # -- scenario 7 -------------------------------------------------------

    def test_second_assignment_is_display_effective_but_not_counted_until_accepted(self):
        self.import_fixture()
        claim_id = self.claim()["id"]
        self.accept_claim(claim_id)
        first = self.create_origin(origin_key="vendor-report:acme",
                                   label="Acme vendor report")
        self.accept_origin(first["id"])
        before = self.origins()
        self.assertEqual(before["counting_effective"]["origin_key"], "vendor-report:acme")
        self.assertEqual(before["display_effective"]["origin_key"], "vendor-report:acme")

        with self.assertRaises(SharedIntelError) as missing:
            self.create_origin(origin_key="primary-source:acme-sample",
                               origin_kind="PRIMARY_SOURCE", label="Acme primary")
        self.assertEqual((missing.exception.status, missing.exception.reason),
                         (409, "NOT_LATEST_VERSION"))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_origin_assignments").fetchone()[0], 1)

        second = self.create_origin(origin_key="primary-source:acme-sample",
                                    origin_kind="PRIMARY_SOURCE", label="Acme primary",
                                    supersedes_id=first["id"])
        after = self.origins()
        self.assertEqual(after["display_effective"]["origin_key"],
                         "primary-source:acme-sample")
        self.assertEqual(after["display_effective"]["review_state"], "PROPOSED")
        self.assertEqual(after["counting_effective"]["origin_key"], "vendor-report:acme")
        self.assertEqual([item["id"] for item in after["assignments"]],
                         [second["id"], first["id"]])
        counted = self.corroboration(claim_id)
        self.assertEqual(counted["independent_lines"], 1)
        self.assertEqual(counted["origins"][0]["origin_key"], "vendor-report:acme")

        self.accept_origin(second["id"])
        self.assertEqual(self.origins()["counting_effective"]["origin_key"],
                         "primary-source:acme-sample")

    # -- scenario 8 -------------------------------------------------------

    def test_assignment_survives_a_content_version_update(self):
        self.import_fixture()
        old_record = self.evidence()["id"]
        old_claim = self.claim(old_record)["id"]
        self.accept_claim(old_claim)
        assignment = self.create_origin(old_record, origin_key="vendor-report:acme",
                                        label="Acme vendor report")
        self.accept_origin(assignment["id"])
        before = self.corroboration(old_claim)
        self.assertEqual(before["independent_lines"], 1)
        history_before = self.origins(old_record)["assignments"]
        rating = self.rate(evidence_id=old_record)
        self.assertEqual(rating["origin_key"], "vendor-report:acme")

        self.change_summary("Changed synthetic summary for a second content version.")
        self.import_fixture()
        new_record = self.evidence()["id"]
        self.assertNotEqual(new_record, old_record)
        new_claim = self.claim(new_record)["id"]

        self.assertEqual(self.origins(old_record)["assignments"], history_before)
        self.assertEqual(self.origins(new_record)["assignments"], history_before)
        after_bump = self.corroboration(old_claim)
        self.assertEqual(after_bump["independent_lines"], 0)
        self.assertEqual(after_bump["excluded"],
                         {"claims_not_accepted": 1, "claims_on_superseded_records": 1})
        self.accept_claim(new_claim)
        restored = self.corroboration(old_claim)
        self.assertEqual(restored["independent_lines"], 1)
        self.assertEqual(restored["origins"][0]["origin_key"], "vendor-report:acme")
        stored = self.store.get_assessment("analyst", rating["id"])
        self.assertFalse(stored["evidence_current"])
        self.assertEqual(stored["origin_key"], "vendor-report:acme")

    # -- scenario 9 -------------------------------------------------------

    def test_rating_reports_origin_changed_after_an_accepted_assignment(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        first = self.create_origin(origin_key="vendor-report:acme",
                                   label="Acme vendor report")
        self.accept_origin(first["id"])
        rating = self.rate(evidence_id=evidence_id)
        self.assertEqual(rating["origin_key"], "vendor-report:acme")
        self.assertFalse(rating["origin_changed"])
        self.assertEqual(rating["current_origin_key"], "vendor-report:acme")

        second = self.create_origin(origin_key="primary-source:acme-sample",
                                    origin_kind="PRIMARY_SOURCE", label="Acme primary",
                                    supersedes_id=first["id"])
        self.accept_origin(second["id"])
        stored = self.store.get_assessment("analyst", rating["id"])
        self.assertTrue(stored["origin_changed"])
        self.assertEqual(stored["origin_key"], "vendor-report:acme")
        self.assertEqual(stored["current_origin_key"], "primary-source:acme-sample")

    # -- scenario 10 ------------------------------------------------------

    def test_only_accepted_claims_on_current_active_evidence_count(self):
        self.import_fixture()
        _, claim_a = self.seed_record("TL-2026-9501")
        record_b, claim_b = self.seed_record("TL-2026-9502")
        record_c, claim_c = self.seed_record("TL-2026-9503")
        self.accept_claim(claim_a)
        assignment_b = self.create_origin(record_b, origin_key="vendor-report:acme",
                                          label="Acme vendor report")
        self.accept_origin(assignment_b["id"])
        assignment_c = self.create_origin(record_c, origin_key="community:mirror",
                                          origin_kind="COMMUNITY", label="Community mirror")
        self.accept_origin(assignment_c["id"])
        self.review("reviewer", "CLAIM", claim_c, "REJECT",
                    note="contradicted by the primary sample")

        pending = self.corroboration(claim_a)
        self.assertEqual(pending["independent_lines"], 1)
        self.assertEqual(pending["excluded"]["claims_not_accepted"], 2)
        self.assertEqual(pending["excluded"]["claims_on_superseded_records"], 0)

        self.accept_claim(claim_b)
        accepted = self.corroboration(claim_a)
        self.assertEqual(accepted["independent_lines"], 2)
        self.assertEqual(accepted["excluded"]["claims_not_accepted"], 1)
        self.assertEqual({item["origin_key"] for item in accepted["origins"]},
                         {PROVIDER_ORIGIN_KEY, "vendor-report:acme"})

    # -- scenario 11 ------------------------------------------------------

    def test_claim_on_a_superseded_version_is_excluded_but_stays_readable(self):
        self.import_fixture()
        old_record = self.evidence()["id"]
        old_claim = self.claim(old_record)["id"]
        self.accept_claim(old_claim)
        self.change_summary("Changed synthetic summary for a newer version.")
        self.import_fixture()
        new_record = self.evidence()["id"]
        new_claim = self.claim(new_record)["id"]
        self.accept_claim(new_claim)

        result = self.corroboration(old_claim)
        self.assertEqual(result["independent_lines"], 1)
        self.assertEqual(result["excluded"],
                         {"claims_not_accepted": 0, "claims_on_superseded_records": 1})
        old_view = self.store.get_evidence("analyst", old_record)
        self.assertIn(old_claim, [item["id"] for item in old_view["claims"]])
        with sqlite3.connect(self.path) as db:
            state = db.execute(
                "SELECT to_state FROM reviews WHERE claim_id=? ORDER BY sequence DESC LIMIT 1",
                (old_claim,)).fetchone()[0]
        self.assertEqual(state, "ACCEPTED")

    # -- scenario 12 ------------------------------------------------------

    def test_tombstone_removes_lines_and_returns_404_but_keeps_rows(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        claim_id = self.claim(evidence_id)["id"]
        self.accept_claim(claim_id)
        assignment = self.create_origin(origin_key="vendor-report:acme",
                                        label="Acme vendor report")
        self.accept_origin(assignment["id"])
        rating = self.rate(evidence_id=evidence_id)
        self.review("reviewer", "ADMIRALTY", rating["id"], "ACCEPT")
        visible = [self.corroboration(claim_id), self.origins(evidence_id), rating,
                   self.store.list_reviews("analyst", {
                       "state": "PROPOSED", "subject_type": None, "since": None,
                       "until": None, "evidence_record_id": None, "origin": None,
                       "limit": 50, "offset": 0})]
        rendered = json.dumps(visible)
        self.assertNotIn("Synthetic ransomware intrusion", rendered)
        self.assertNotIn("Synthetic summary used to verify", rendered)

        self.store.tombstone("admin", evidence_id)
        for call in (lambda: self.corroboration(claim_id),
                     lambda: self.origins(evidence_id),
                     lambda: self.create_origin(evidence_id=evidence_id),
                     lambda: self.store.get_assessment("analyst", rating["id"])):
            with self.assertRaises(SharedIntelError) as gone:
                call()
            self.assertEqual((gone.exception.status, gone.exception.reason),
                             (404, "NOT_FOUND"))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM admiralty_assessments WHERE id=?",
                (rating["id"],)).fetchone()[0], 1)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM evidence_origin_assignments WHERE id=?",
                (assignment["id"],)).fetchone()[0], 1)
            self.assertGreaterEqual(db.execute(
                "SELECT COUNT(*) FROM reviews WHERE assessment_id=? OR assignment_id=?",
                (rating["id"], assignment["id"])).fetchone()[0], 2)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM shared_audit WHERE action='origin.assign' "
                "AND decision='allow'").fetchone()[0], 1)
        queue = self.store.list_reviews("analyst", {
            "state": "ACCEPTED", "subject_type": "ORIGIN", "since": None, "until": None,
            "evidence_record_id": None, "origin": None, "limit": 50, "offset": 0})
        self.assertEqual(queue["total"], 0)

    # -- scenario 13 ------------------------------------------------------

    def test_corroboration_contains_counts_only_and_queue_keeps_rationale(self):
        self.import_fixture()
        claim_id = self.claim()["id"]
        self.accept_claim(claim_id)
        assignment = self.create_origin()
        self.accept_origin(assignment["id"])
        rating = self.rate(rationale="analyst rationale marker")
        corroboration = self.corroboration(claim_id)
        self.assertEqual(corroboration["basis"], "DISTINCT_ORIGINS")
        self.assertEqual(set(corroboration), {"claim_id", "basis", "independent_lines",
                                              "proposition", "origins", "excluded",
                                              "truncated"})
        rendered = json.dumps(corroboration)
        for key in ("title", "summary", "body", "fields", "rationale"):
            self.assertNotIn('"' + key + '"', rendered)
        self.assertEqual([item["origin_key"] for item in corroboration["origins"]],
                         ["vendor-report:acme-2026-11"])

        queue = self.store.list_reviews("analyst", {
            "state": "PROPOSED", "subject_type": "ADMIRALTY", "since": None,
            "until": None, "evidence_record_id": None, "origin": None,
            "limit": 50, "offset": 0})
        self.assertEqual(queue["total"], 1)
        item = queue["items"][0]
        self.assertEqual(item["subject_id"], rating["id"])
        self.assertEqual(item["rationale"], "analyst rationale marker")
        rendered_queue = json.dumps(queue)
        for key in ("title", "summary", "body", "fields"):
            self.assertNotIn('"' + key + '"', rendered_queue)

    # -- scenario 34: review queue filters ---------------------------------

    def test_review_queue_filters_origin_subjects_and_orders_by_created_at_id(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        self.accept_claim(self.claim(evidence_id)["id"])
        first_time = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
        second_time = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        third_time = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)

        self.store._now = lambda: first_time
        rating_one = self.rate(rationale="first pass")
        assignment_one = self.create_origin(origin_key="vendor-report:alpha",
                                            label="Alpha vendor report")
        self.store._now = lambda: second_time
        rating_two = self.rate(rationale="second pass", supersedes_id=rating_one["id"])
        assignment_two = self.create_origin(origin_key="vendor-report:beta",
                                            label="Beta vendor report",
                                            supersedes_id=assignment_one["id"])
        tombstoned_record, _ = self.seed_record("TL-2026-9601")
        self.store._now = lambda: third_time
        tombstoned_assignment = self.create_origin(tombstoned_record,
                                                   origin_key="community:gone",
                                                   origin_kind="COMMUNITY",
                                                   label="Gone community mirror")
        self.store.tombstone("admin", tombstoned_record)

        base = {"state": "PROPOSED", "subject_type": None, "since": None, "until": None,
                "evidence_record_id": None, "origin": None, "limit": 50, "offset": 0}
        all_items = self.store.list_reviews("analyst", dict(base))
        self.assertEqual(all_items["total"], 2)
        self.assertEqual({item["subject_id"] for item in all_items["items"]},
                         {rating_two["id"], assignment_two["id"]})
        same_time = [item["subject_id"] for item in all_items["items"]]
        self.assertEqual(same_time, sorted(same_time))

        ratings = self.store.list_reviews("analyst", {**base, "subject_type": "ADMIRALTY"})
        self.assertEqual([item["subject_id"] for item in ratings["items"]],
                         [rating_two["id"]])
        origins = self.store.list_reviews("analyst", {**base, "subject_type": "ORIGIN"})
        self.assertEqual([item["subject_id"] for item in origins["items"]],
                         [assignment_two["id"]])
        self.assertEqual(origins["items"][0]["origin_key"], "vendor-report:beta")
        self.assertNotIn(tombstoned_assignment["id"],
                         [item["subject_id"] for item in origins["items"]])

        own_origin = self.store.list_reviews(
            "analyst", {**base, "origin": "vendor-report:beta"})
        self.assertEqual([item["subject_id"] for item in own_origin["items"]],
                         [assignment_two["id"]])
        seed_origin = self.store.list_reviews(
            "analyst", {**base, "origin": PROVIDER_ORIGIN_KEY})
        self.assertEqual([item["subject_id"] for item in seed_origin["items"]],
                         [rating_two["id"]])

        by_evidence = self.store.list_reviews(
            "analyst", {**base, "evidence_record_id": evidence_id})
        self.assertEqual(by_evidence["total"], 2)
        future = self.store.list_reviews("analyst", {**base, "since": "2026-11-29"})
        self.assertEqual(future["total"], 0)
        on_day = self.store.list_reviews(
            "analyst", {**base, "since": "2026-11-28", "until": "2026-11-28"})
        self.assertEqual({item["subject_id"] for item in on_day["items"]},
                         {rating_two["id"], assignment_two["id"]})

        page = self.store.list_reviews("analyst", {**base, "limit": 1})
        self.assertEqual((page["total"], len(page["items"]), page["has_more"]),
                         (2, 1, True))
        last = self.store.list_reviews("analyst", {**base, "limit": 1, "offset": 1})
        self.assertEqual((last["total"], len(last["items"]), last["has_more"]),
                         (2, 1, False))

    # -- scenario 35: truncation ------------------------------------------

    def test_corroboration_truncates_eleven_evidence_ids_on_one_origin(self):
        self.import_fixture()
        claim_ids = [self.seed_accepted_identity(index)[1] for index in range(11)]
        result = self.corroboration(claim_ids[0])
        self.assertEqual(result["independent_lines"], 1)
        self.assertEqual(len(result["origins"]), 1)
        self.assertTrue(result["origins"][0]["truncated"])
        self.assertEqual(len(result["origins"][0]["evidence_ids"]), 10)
        self.assertFalse(result["truncated"])

    def test_corroboration_truncates_more_than_one_hundred_origins(self):
        self.import_fixture()
        claim_ids = [self.seed_accepted_identity(index, "vendor-report:origin-%03d" % index)[1]
                     for index in range(101)]
        result = self.corroboration(claim_ids[0])
        self.assertTrue(result["truncated"])
        self.assertEqual(result["independent_lines"], 100)
        self.assertEqual(len(result["origins"]), 100)

    # -- scenario 36: six write actions and one denial ---------------------

    def test_audit_walks_all_six_write_actions_and_one_denial(self):
        self.import_fixture()
        claim_id = self.claim()["id"]
        claim_review = self.review("reviewer", "CLAIM", claim_id, "ACCEPT")
        rating = self.rate(rationale="audit rating marker")
        with self.assertRaises(SharedIntelError):
            self.review("author", "ADMIRALTY", rating["id"], "ACCEPT")
        rating_review = self.review("reviewer", "ADMIRALTY", rating["id"], "ACCEPT")
        assignment = self.create_origin(origin_key="vendor-report:audit",
                                        label="Audit vendor report",
                                        note="audit assignment note marker")
        origin_review = self.review("reviewer", "ORIGIN", assignment["id"], "ACCEPT")

        expected = {
            "admiralty.create": ("ADMIRALTY_ASSESSMENT", rating["id"]),
            "admiralty.review": ("REVIEW", rating_review["id"]),
            "origin.create": ("ORIGIN", assignment["origin_id"]),
            "origin.assign": ("ORIGIN_ASSIGNMENT", assignment["id"]),
            "origin.review": ("REVIEW", origin_review["id"]),
            "claim.review": ("REVIEW", claim_review["id"]),
        }
        for action, (entity_type, entity_id) in expected.items():
            rows = self.audit_rows(action, "allow")
            self.assertEqual(len(rows), 1, action)
            self.assertEqual(rows[0]["entity_type"], entity_type, action)
            self.assertEqual(rows[0]["entity_id"], entity_id, action)
            self.assertIsNone(rows[0]["detail_code"], action)
        denied = self.audit_rows("admiralty.review", "deny")
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0]["entity_type"], "REVIEW")
        self.assertEqual(denied[0]["detail_code"], "SEPARATION_OF_DUTIES")

        rendered = json.dumps(self.audit_rows())
        for marker in ("audit rating marker", "audit assignment note marker"):
            self.assertNotIn(marker, rendered)

    # -- scenario 37: schema and response keys -----------------------------

    def test_m42_schema_has_no_provider_text_or_score_columns(self):
        self.import_fixture()
        assignment = self.create_origin(label="Analyst label marker",
                                        note="Analyst note marker")
        self.accept_origin(assignment["id"])
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            for table in ("evidence_origins", "evidence_origin_assignments",
                          "admiralty_assessments", "reviews"):
                names = {row["name"] for row in db.execute("PRAGMA table_info(" + table + ")")}
                for forbidden in FORBIDDEN:
                    self.assertFalse([name for name in names if forbidden in name], table)
                self.assertFalse({"title", "summary", "body", "fields_json"} & names, table)
            credibility = [row for row in db.execute(
                "PRAGMA table_info(admiralty_assessments)")
                if row["name"] == "information_credibility"][0]
            self.assertEqual(credibility["type"], "TEXT")
        response = self.origins()
        rendered = json.dumps(response)
        for forbidden in FORBIDDEN:
            self.assertNotIn('"' + forbidden + '"', rendered)
        self.assertNotIn("Synthetic ransomware intrusion", rendered)


class OriginHttpTests(StoreHarness):
    def setUp(self):
        super().setUp()
        self.env = patch.dict(os.environ, {"MANTIS_MODE": "server"}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client = TestClient(app_for(self.store))
        self.author = {"x-test-user": "author"}
        self.reviewer = {"x-test-user": "reviewer"}

    def post_origin(self, evidence_id=None, headers=None, **kwargs):
        evidence_id = evidence_id or self.evidence()["id"]
        return self.client.post("/api/mssp/intel/evidence/" + evidence_id + "/origins",
                                headers=headers or self.author,
                                json=origin_body(**kwargs))

    def post_review(self, subject_type, subject_id, decision, headers=None, **kwargs):
        body = {"subject_type": subject_type, "subject_id": subject_id, "decision": decision}
        body.update(kwargs)
        return self.client.post("/api/mssp/intel/reviews", headers=headers or self.reviewer,
                                json=body)

    def assignment_count(self):
        with sqlite3.connect(self.path) as db:
            return db.execute(
                "SELECT COUNT(*) FROM evidence_origin_assignments").fetchone()[0]

    def audit_count(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT COUNT(*) FROM shared_audit").fetchone()[0]

    def test_every_new_route_requires_a_session_and_writes_nothing(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        claim_id = self.claim(evidence_id)["id"]
        requests = [
            ("post", "/api/mssp/intel/evidence/" + evidence_id + "/origins",
             origin_body()),
            ("get", "/api/mssp/intel/evidence/" + evidence_id + "/origins", None),
            ("get", "/api/mssp/intel/claims/" + claim_id + "/corroboration", None),
        ]
        before = self.audit_count()
        for method, path, body in requests:
            response = (self.client.get(path) if method == "get"
                        else self.client.post(path, json=body))
            self.assertEqual(response.status_code, 401, path)
        self.assertEqual(self.audit_count(), before)
        self.assertEqual(self.assignment_count(), 0)

        with patch.dict(os.environ, {"MANTIS_MODE": "workstation"}):
            for method, path, body in requests:
                response = (self.client.get(path, headers=self.author) if method == "get"
                            else self.client.post(path, headers=self.author, json=body))
                self.assertEqual(response.status_code, 403, path)
                self.assertEqual(response.json()["reason_code"], "DEPLOYMENT_MODE")
        self.assertEqual(self.audit_count(), before)
        self.assertEqual(self.assignment_count(), 0)

    def test_create_read_review_and_corroboration_over_http(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        claim_id = self.claim(evidence_id)["id"]
        created = self.post_origin(evidence_id, origin_key="  Vendor-Report:HTTP  ")
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.headers["Cache-Control"], "no-store")
        self.assertTrue(created.headers["X-Request-ID"])
        payload = created.json()
        self.assertEqual(payload["origin_key"], "vendor-report:http")
        self.assertEqual(payload["review_state"], "PROPOSED")
        self.assertEqual(payload["display_effective"]["origin_key"], "vendor-report:http")
        self.assertEqual(payload["counting_effective"]["origin_key"], PROVIDER_ORIGIN_KEY)

        read = self.client.get(
            "/api/mssp/intel/evidence/" + evidence_id + "/origins", headers=self.author)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.headers["Cache-Control"], "no-store")
        self.assertTrue(read.headers["X-Request-ID"])
        self.assertEqual(read.json()["identity"]["external_id"], "TL-2026-0001")
        self.assertEqual([item["id"] for item in read.json()["assignments"]],
                         [payload["id"]])

        reviewed = self.post_review("ORIGIN", payload["id"], "ACCEPT")
        self.assertEqual(reviewed.status_code, 201, reviewed.text)
        self.assertEqual(reviewed.json()["review_state"], "ACCEPTED")
        self.assertEqual(reviewed.json()["assignment_id"], payload["id"])
        self.assertEqual(self.client.get(
            "/api/mssp/intel/evidence/" + evidence_id + "/origins",
            headers=self.author).json()["counting_effective"]["origin_key"],
            "vendor-report:http")

        self.assertEqual(self.post_review("CLAIM", claim_id, "ACCEPT").status_code, 201)
        corroboration = self.client.get(
            "/api/mssp/intel/claims/" + claim_id + "/corroboration", headers=self.author)
        self.assertEqual(corroboration.status_code, 200, corroboration.text)
        self.assertEqual(corroboration.json()["basis"], "DISTINCT_ORIGINS")
        self.assertEqual(corroboration.json()["independent_lines"], 1)
        self.assertEqual(corroboration.json()["origins"][0]["origin_key"],
                         "vendor-report:http")

    def test_origin_body_validation_is_framework_422_without_audit(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        before = self.audit_count()
        bodies = [
            origin_body(origin_key="ab"),
            origin_body(origin_key="Bad Key!"),
            origin_body(origin_kind="FEED"),
            origin_body(label=""),
            origin_body(note=""),
            {**origin_body(), "unknown_key": "x"},
            {**origin_body(), "supersedes_id": "not-a-uuid"},
        ]
        for body in bodies:
            response = self.client.post(
                "/api/mssp/intel/evidence/" + evidence_id + "/origins",
                headers=self.author, json=body)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertNotIn("reason_code", response.json())
            self.assertIsInstance(response.json()["detail"], list)
        self.assertEqual(self.audit_count(), before)
        self.assertEqual(self.assignment_count(), 0)

    def test_origin_review_self_ban_and_queue(self):
        self.import_fixture()
        created = self.post_origin()
        self.assertEqual(created.status_code, 201, created.text)
        assignment = created.json()
        denied = self.post_review("ORIGIN", assignment["id"], "ACCEPT",
                                  headers=self.author)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["reason_code"], "SEPARATION_OF_DUTIES")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM reviews WHERE assignment_id=?",
                (assignment["id"],)).fetchone()[0], 0)

        queue = self.client.get(
            "/api/mssp/intel/reviews?subject_type=ORIGIN&state=PROPOSED",
            headers=self.author)
        self.assertEqual(queue.status_code, 200, queue.text)
        self.assertEqual(queue.json()["total"], 1)
        item = queue.json()["items"][0]
        self.assertEqual(item["subject_id"], assignment["id"])
        self.assertEqual(item["assignment_id"], assignment["id"])
        self.assertEqual(item["origin_key"], "vendor-report:acme-2026-11")
        self.assertEqual(item["evidence_record_id"], self.evidence()["id"])
        filtered = self.client.get(
            "/api/mssp/intel/reviews?subject_type=ORIGIN&state=PROPOSED"
            "&origin=vendor-report:acme-2026-11", headers=self.author)
        self.assertEqual(filtered.json()["total"], 1)

        accepted = self.post_review("ORIGIN", assignment["id"], "ACCEPT")
        self.assertEqual(accepted.status_code, 201, accepted.text)
        self.assertEqual(self.client.get(
            "/api/mssp/intel/reviews?subject_type=ORIGIN&state=PROPOSED",
            headers=self.author).json()["total"], 0)
        accepted_queue = self.client.get(
            "/api/mssp/intel/reviews?subject_type=ORIGIN&state=ACCEPTED",
            headers=self.author)
        self.assertEqual(accepted_queue.json()["total"], 1)

    def test_read_404_writes_one_deny_audit_with_requested_id(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        claim_id = self.claim(evidence_id)["id"]
        before = self.audit_count()
        self.assertEqual(self.client.get(
            "/api/mssp/intel/evidence/" + evidence_id + "/origins",
            headers=self.author).status_code, 200)
        self.assertEqual(self.client.get(
            "/api/mssp/intel/claims/" + claim_id + "/corroboration",
            headers=self.author).status_code, 200)
        self.assertEqual(self.audit_count(), before)

        unknown = str(uuid4())
        cases = [
            ("/api/mssp/intel/evidence/" + unknown + "/origins",
             unknown, "origin.read", "EVIDENCE_RECORD", "cti62-origin-unknown"),
            ("/api/mssp/intel/evidence/not-a-uuid/origins",
             "not-a-uuid", "origin.read", "EVIDENCE_RECORD", "cti62-origin-malformed"),
            ("/api/mssp/intel/claims/" + unknown + "/corroboration",
             unknown, "claim.read", "CLAIM", "cti62-claim-unknown"),
            ("/api/mssp/intel/claims/not-a-uuid/corroboration",
             "not-a-uuid", "claim.read", "CLAIM", "cti62-claim-malformed"),
        ]
        self.store.tombstone("admin", evidence_id)
        cases.extend([
            ("/api/mssp/intel/evidence/" + evidence_id + "/origins",
             evidence_id, "origin.read", "EVIDENCE_RECORD", "cti62-origin-tombstoned"),
            ("/api/mssp/intel/claims/" + claim_id + "/corroboration",
             claim_id, "claim.read", "CLAIM", "cti62-claim-tombstoned"),
        ])
        for path, requested, action, entity_type, request_id in cases:
            before = self.audit_count()
            response = self.client.get(path, headers={**self.author, "X-Request-ID": request_id})
            self.assertEqual(response.status_code, 404, path)
            self.assertEqual(response.json(),
                             {"detail": "NOT_FOUND", "reason_code": "NOT_FOUND"})
            with sqlite3.connect(self.path) as db:
                rows = db.execute(
                    "SELECT action, decision, entity_type, entity_id, detail_code, request_id "
                    "FROM shared_audit ORDER BY sequence LIMIT -1 OFFSET ?",
                    (before,)).fetchall()
            self.assertEqual(rows, [(action, "deny", entity_type, requested,
                                     "NOT_FOUND", request_id)], path)

    def test_unknown_malformed_and_tombstoned_are_uniform_404(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        claim_id = self.claim(evidence_id)["id"]
        expected = {"detail": "NOT_FOUND", "reason_code": "NOT_FOUND"}
        for target in ("not-a-uuid", str(uuid4())):
            origin_read = self.client.get(
                "/api/mssp/intel/evidence/" + target + "/origins", headers=self.author)
            origin_write = self.post_origin(target)
            corroboration = self.client.get(
                "/api/mssp/intel/claims/" + target + "/corroboration", headers=self.author)
            for response in (origin_read, origin_write, corroboration):
                self.assertEqual(response.status_code, 404, response.text)
                self.assertEqual(response.json(), expected)

        self.store.tombstone("admin", evidence_id)
        for response in (
                self.client.get("/api/mssp/intel/evidence/" + evidence_id + "/origins",
                                headers=self.author),
                self.post_origin(evidence_id),
                self.client.get("/api/mssp/intel/claims/" + claim_id + "/corroboration",
                                headers=self.author)):
            self.assertEqual(response.status_code, 404, response.text)
            self.assertEqual(response.json(), expected)


def get_user(request: Request):
    name = request.headers.get("x-test-user")
    if not name:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"id": name, "username": name,
            "role": "admin" if name == "admin" else "analyst", "mode": "server"}


def require_admin_user(user=Depends(get_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator role required.")
    return user


def app_for(store):
    app = FastAPI()
    app.middleware("http")(registry_response_policy)
    app.include_router(build_router(get_user, require_admin_user, store=store))
    return app


if __name__ == "__main__":
    unittest.main()
