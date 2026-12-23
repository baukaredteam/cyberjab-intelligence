"""CTI-56 M4.1 store and service tests: Admiralty ratings and the review journal.

Scenarios 14-20, 22-26 and the schema/audit half of 37 from
docs/cyberjab/spec-m4-assessment.md. Provider traffic never leaves fixtures.
"""
import json
from contextlib import closing
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from shared_intel import (
    PROVIDER_ORIGIN_KEY, SharedIntel, SharedIntelError,
)

FIXTURES = Path(__file__).resolve().parent / "test_data" / "threadlinqs"
FIXED_NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
FORBIDDEN = re.compile(r"score|average|percent|probability|combined|rating_value")


def review_body(subject_type, subject_id, decision, reason_code=None, note=None):
    return {"subject_type": subject_type, "subject_id": subject_id, "decision": decision,
            "reason_code": reason_code, "note": note}


class AdmiraltyStoreTests(unittest.TestCase):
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

    def create(self, actor="author", evidence_id=None, claim_id=None, **kwargs):
        if evidence_id is None and claim_id is None:
            evidence_id = self.evidence()["id"]
        data = {"evidence_record_id": evidence_id, "claim_id": claim_id,
                "source_reliability": kwargs.pop("reliability", "B"),
                "information_credibility": kwargs.pop("credibility", "2"),
                "analyst_confidence": kwargs.pop("confidence", "MODERATE"),
                "rationale": kwargs.pop("rationale", "vendor report repeated by the provider"),
                "supersedes_id": kwargs.pop("supersedes_id", None)}
        assert not kwargs, kwargs
        return self.store.create_assessment(actor, data)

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

    # -- scenario 14 -------------------------------------------------------

    def test_rating_stores_two_scales_with_version_author_and_audit(self):
        self.import_fixture()
        result, created = self.create()
        self.assertTrue(created)
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["review_state"], "PROPOSED")
        self.assertEqual(result["author_kind"], "ANALYST")
        self.assertEqual(result["created_by"], "author")
        self.assertEqual(result["source_reliability"], "B")
        self.assertEqual(result["information_credibility"], "2")
        self.assertEqual(result["analyst_confidence"], "MODERATE")
        self.assertEqual(result["rationale"], "vendor report repeated by the provider")
        self.assertTrue(result["latest_version"])
        self.assertTrue(result["evidence_current"])
        self.assertEqual(result["origin_key"], PROVIDER_ORIGIN_KEY)
        self.assertFalse(result["origin_changed"])

        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM admiralty_assessments WHERE id=?",
                             (result["id"],)).fetchone()
            origin = db.execute("SELECT id FROM evidence_origins WHERE origin_key=?",
                                (PROVIDER_ORIGIN_KEY,)).fetchone()[0]
            stored_type = db.execute(
                "SELECT typeof(information_credibility) FROM admiralty_assessments WHERE id=?",
                (result["id"],)).fetchone()[0]
        self.assertEqual(row["version"], 1)
        self.assertEqual(row["origin_id"], origin)
        self.assertEqual(row["author_kind"], "ANALYST")
        self.assertEqual(row["created_by"], "author")
        self.assertEqual(stored_type, "text")

        allow = self.audit_rows("admiralty.create", "allow")
        self.assertEqual(len(allow), 1)
        self.assertEqual(allow[0]["entity_type"], "ADMIRALTY_ASSESSMENT")
        self.assertEqual(allow[0]["entity_id"], result["id"])
        self.assertIsNone(allow[0]["detail_code"])

        rendered = json.dumps(result)
        self.assertNotIn("Synthetic ransomware intrusion", rendered)
        for key in ("title", "summary", "body", "fields"):
            self.assertNotIn('"' + key + '"', rendered)

    # -- scenario 16 -------------------------------------------------------

    def test_version_two_requires_the_newest_id_and_freezes_version_one(self):
        self.import_fixture()
        first, _ = self.create(rationale="first pass")
        with self.assertRaises(SharedIntelError) as missing:
            self.create(rationale="second pass")
        self.assertEqual((missing.exception.status, missing.exception.reason),
                         (409, "NOT_LATEST_VERSION"))
        denied = self.audit_rows("admiralty.create", "deny")
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0]["detail_code"], "NOT_LATEST_VERSION")

        second, created = self.create(rationale="second pass",
                                      supersedes_id=first["id"])
        self.assertTrue(created)
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["review_state"], "PROPOSED")

        history = self.store.list_assessments("analyst", {
            "evidence_record_id": self.evidence()["id"], "claim_id": None, "state": None,
            "limit": 50, "offset": 0})
        self.assertEqual([item["version"] for item in history["items"]], [2, 1])
        self.assertEqual([item["latest_version"] for item in history["items"]], [True, False])

        with self.assertRaises(SharedIntelError) as stale:
            self.review("reviewer", "ADMIRALTY", first["id"], "ACCEPT")
        self.assertEqual((stale.exception.status, stale.exception.reason),
                         (409, "NOT_LATEST_VERSION"))

    # -- scenario 17 -------------------------------------------------------

    def test_identical_create_is_idempotent_without_version_or_audit(self):
        self.import_fixture()
        first, _ = self.create()
        audits = len(self.audit_rows("admiralty.create"))
        repeat, created = self.create()
        self.assertFalse(created)
        self.assertEqual(repeat["id"], first["id"])
        self.assertEqual(repeat["version"], 1)
        self.assertEqual(len(self.audit_rows("admiralty.create")), audits)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM admiralty_assessments").fetchone()[0], 1)

    # -- scenario 18 -------------------------------------------------------

    def test_self_review_is_refused_for_every_decision_with_deny_audit(self):
        self.import_fixture()
        rating, _ = self.create(actor="author")
        decisions = (("ACCEPT", None), ("REJECT", "note for rejection"),
                     ("REQUEST_EVIDENCE", "note for evidence"))
        for decision, note in decisions:
            with self.assertRaises(SharedIntelError) as refused:
                self.review("author", "ADMIRALTY", rating["id"], decision, note)
            self.assertEqual((refused.exception.status, refused.exception.reason),
                             (403, "SEPARATION_OF_DUTIES"))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0], 0)
        denied = self.audit_rows("admiralty.review", "deny")
        self.assertEqual(len(denied), 3)
        self.assertTrue(all(row["entity_type"] == "REVIEW" for row in denied))
        self.assertTrue(all(row["detail_code"] == "SEPARATION_OF_DUTIES" for row in denied))
        self.assertTrue(all(row["entity_id"] == rating["id"] for row in denied))

        accepted = self.review("second", "ADMIRALTY", rating["id"], "ACCEPT")
        self.assertEqual(accepted["from_state"], "PROPOSED")
        self.assertEqual(accepted["to_state"], "ACCEPTED")
        self.assertEqual(accepted["review_state"], "ACCEPTED")
        allow = self.audit_rows("admiralty.review", "allow")
        self.assertEqual(len(allow), 1)
        self.assertEqual(allow[0]["entity_type"], "REVIEW")
        self.assertEqual(allow[0]["entity_id"], accepted["id"])

    # -- scenario 19 -------------------------------------------------------

    def test_repeat_request_is_an_illegal_transition(self):
        self.import_fixture()
        rating, _ = self.create()
        self.review("second", "ADMIRALTY", rating["id"], "REQUEST_EVIDENCE",
                    "need the primary sample")
        with self.assertRaises(SharedIntelError) as repeated:
            self.review("third", "ADMIRALTY", rating["id"], "REQUEST_EVIDENCE",
                        "still need it")
        self.assertEqual((repeated.exception.status, repeated.exception.reason),
                         (409, "ILLEGAL_TRANSITION"))
        self.assertEqual(len(self.audit_rows("admiralty.review", "deny")), 1)

    # -- scenario 20 -------------------------------------------------------

    def test_accepted_is_terminal_and_a_new_version_reopens_review(self):
        self.import_fixture()
        first, _ = self.create(rationale="first pass")
        self.review("second", "ADMIRALTY", first["id"], "ACCEPT")
        for decision, note in (("ACCEPT", None), ("REJECT", "changed my mind"),
                               ("REQUEST_EVIDENCE", "more")):
            with self.assertRaises(SharedIntelError) as terminal:
                self.review("third", "ADMIRALTY", first["id"], decision, note)
            self.assertEqual((terminal.exception.status, terminal.exception.reason),
                             (409, "NEW_VERSION_REQUIRED"))
        second, created = self.create(rationale="corrected", supersedes_id=first["id"])
        self.assertTrue(created)
        self.assertEqual(second["review_state"], "PROPOSED")
        accepted = self.review("third", "ADMIRALTY", second["id"], "ACCEPT")
        self.assertEqual(accepted["to_state"], "ACCEPTED")

    # -- scenario 22 -------------------------------------------------------

    def test_locked_and_superseded_targets_refuse_new_ratings_but_keep_old_reads(self):
        self.import_fixture("threat-locked")
        locked = self.evidence()["id"]
        with self.assertRaises(SharedIntelError) as refused:
            self.create()
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (409, "SUBJECT_NOT_CURRENT"))
        denied_locked = self.audit_rows("admiralty.create", "deny")[0]
        self.assertEqual(denied_locked["detail_code"], "SUBJECT_NOT_CURRENT")
        self.assertEqual(denied_locked["entity_id"], locked)

        self.path = Path(self.temp.name) / "second.db"
        self.store = SharedIntel(self.path, fixture_dir=self.fixtures)
        self.import_fixture()
        old = self.evidence()["id"]
        old_rating, _ = self.create(rationale="rating the first version")
        self.change_summary("Changed synthetic summary for a new version.")
        self.import_fixture()
        new = self.evidence()["id"]
        self.assertNotEqual(old, new)
        with self.assertRaises(SharedIntelError) as superseded:
            self.create(evidence_id=old)
        self.assertEqual((superseded.exception.status, superseded.exception.reason),
                         (409, "SUBJECT_NOT_CURRENT"))
        kept = self.store.get_assessment("analyst", old_rating["id"])
        self.assertEqual(kept["id"], old_rating["id"])
        self.assertFalse(kept["evidence_current"])
        self.assertTrue(kept["latest_version"])

        self.store.tombstone("admin", new)
        with self.assertRaises(SharedIntelError) as tombstoned:
            self.store.get_assessment("analyst", old_rating["id"])
        self.assertEqual((tombstoned.exception.status, tombstoned.exception.reason),
                         (404, "NOT_FOUND"))
        with self.assertRaises(SharedIntelError) as gone:
            self.create(evidence_id=old)
        self.assertEqual((gone.exception.status, gone.exception.reason),
                         (404, "NOT_FOUND"))
        denied = self.audit_rows("admiralty.create", "deny")
        self.assertEqual(denied[-1]["entity_id"], old)
        self.assertEqual(denied[-1]["detail_code"], "NOT_FOUND")

    # -- scenario 23 -------------------------------------------------------

    def test_claim_review_writes_only_the_journal_and_keeps_recorded_state(self):
        self.import_fixture()
        evidence = self.store.get_evidence("analyst", self.evidence()["id"])
        claim = evidence["claims"][0]
        accepted = self.review("admin", "CLAIM", claim["id"], "ACCEPT")
        self.assertEqual(accepted["to_state"], "ACCEPTED")
        self.assertEqual(accepted["review_state"], "ACCEPTED")
        self.assertEqual(accepted["recorded_review_state"], "PROPOSED")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT review_state FROM evidence_claims WHERE id=?",
                                        (claim["id"],)).fetchone()[0], "PROPOSED")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviews WHERE claim_id=?",
                                        (claim["id"],)).fetchone()[0], 1)
        allow = self.audit_rows("claim.review", "allow")
        self.assertEqual(len(allow), 1)
        queue = self.store.list_reviews("analyst", {
            "state": "ACCEPTED", "subject_type": "CLAIM", "since": None, "until": None,
            "evidence_record_id": None, "origin": None, "limit": 50, "offset": 0})
        item = queue["items"][0]
        self.assertEqual(item["subject_type"], "CLAIM")
        self.assertIsNone(item["author_id"])
        self.assertIsNone(item["author_kind"])

    # -- scenario 24 -------------------------------------------------------

    def test_automation_authored_rating_cannot_be_reviewed_by_anyone(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        with sqlite3.connect(self.path) as db:
            origin = db.execute("SELECT id FROM evidence_origins WHERE origin_key=?",
                                (PROVIDER_ORIGIN_KEY,)).fetchone()[0]
            assessment_id = str(uuid4())
            db.execute(
                "INSERT INTO admiralty_assessments(id,evidence_record_id,claim_id,origin_id,"
                "version,source_reliability,information_credibility,analyst_confidence,"
                "rationale,author_kind,supersedes_id,created_at,created_by) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (assessment_id, evidence_id, None, origin, 1, "B", "2", "MODERATE",
                 "machine proposal", "AUTOMATION", None, FIXED_NOW.isoformat(), "robot"))
        with self.assertRaises(SharedIntelError) as refused:
            self.review("anyone", "ADMIRALTY", assessment_id, "ACCEPT")
        self.assertEqual((refused.exception.status, refused.exception.reason),
                         (403, "SEPARATION_OF_DUTIES"))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0], 0)
        denied = self.audit_rows("admiralty.review", "deny")
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0]["detail_code"], "SEPARATION_OF_DUTIES")

    # -- scenario 25 -------------------------------------------------------

    def test_f_and_6_do_not_block_acceptance(self):
        self.import_fixture()
        rating, _ = self.create(reliability="F", credibility="6",
                                rationale="no basis for an evaluation")
        accepted = self.review("second", "ADMIRALTY", rating["id"], "ACCEPT")
        self.assertEqual(accepted["to_state"], "ACCEPTED")
        stored = self.store.get_assessment("analyst", rating["id"])
        self.assertEqual(stored["source_reliability"], "F")
        self.assertEqual(stored["information_credibility"], "6")
        self.assertEqual(stored["review_state"], "ACCEPTED")

    # -- scenario 26 -------------------------------------------------------

    def test_equal_timestamps_derive_state_from_the_later_sequence(self):
        self.import_fixture()
        self.store._now = lambda: FIXED_NOW
        rating, _ = self.create(rationale="sequence ordering")
        first = self.review("second", "ADMIRALTY", rating["id"], "REQUEST_EVIDENCE",
                            "need primary sample")
        second = self.review("third", "ADMIRALTY", rating["id"], "ACCEPT")
        self.assertEqual(first["created_at"], second["created_at"])
        self.assertLess(first["sequence"], second["sequence"])
        self.assertEqual(self.store.get_assessment("analyst", rating["id"])["review_state"],
                         "ACCEPTED")
        with sqlite3.connect(self.path) as db:
            db.execute("VACUUM")
        self.assertEqual(self.store.get_assessment("analyst", rating["id"])["review_state"],
                         "ACCEPTED")

    # -- limits ------------------------------------------------------------

    def test_version_limit(self):
        self.import_fixture()
        evidence_id = self.evidence()["id"]
        with sqlite3.connect(self.path) as db:
            origin = db.execute("SELECT id FROM evidence_origins WHERE origin_key=?",
                                (PROVIDER_ORIGIN_KEY,)).fetchone()[0]
            top_id = str(uuid4())
            db.execute(
                "INSERT INTO admiralty_assessments(id,evidence_record_id,claim_id,origin_id,"
                "version,source_reliability,information_credibility,analyst_confidence,"
                "rationale,author_kind,supersedes_id,created_at,created_by) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (top_id, evidence_id, None, origin, 100, "B", "2", "MODERATE",
                 "last permitted version", "ANALYST", None, FIXED_NOW.isoformat(), "author"))
        with self.assertRaises(SharedIntelError) as limit:
            self.create(rationale="one too many", supersedes_id=top_id)
        self.assertEqual((limit.exception.status, limit.exception.reason),
                         (409, "VERSION_LIMIT"))
        self.assertEqual(self.audit_rows("admiralty.create", "deny")[-1]["detail_code"],
                         "VERSION_LIMIT")

    def test_missing_origin_seed(self):
        self.import_fixture()
        self.path = Path(self.temp.name) / "seedless.db"
        self.store = SharedIntel(self.path, fixture_dir=self.fixtures)
        self.import_fixture()
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER evidence_origins_delete")
            db.execute("DELETE FROM evidence_origins")
        with self.assertRaises(SharedIntelError) as missing:
            self.create()
        self.assertEqual((missing.exception.status, missing.exception.reason),
                         (503, "ORIGIN_SEED_MISSING"))
        denied = self.audit_rows("admiralty.create", "deny")
        self.assertEqual(denied[-1]["detail_code"], "ORIGIN_SEED_MISSING")

    # -- scenario 1 / A9: additive upgrade of a pre-M4 store ---------------

    def test_pre_m4_database_gains_m4_objects_without_touching_rows(self):
        self.import_fixture()
        self.create(rationale="upgrade marker")

        def snapshot():
            with sqlite3.connect(self.path) as db:
                return {table: db.execute(
                    "SELECT * FROM " + table + " ORDER BY rowid").fetchall()
                    for table in ("evidence_records", "evidence_claims", "shared_audit",
                                  "admiralty_assessments")}

        before = snapshot()
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE reviews")
            db.execute("DROP TABLE evidence_origin_assignments")
            db.execute("DROP TABLE admiralty_assessments")
            db.execute("DROP TABLE evidence_origins")
        reopened = SharedIntel(self.path, fixture_dir=self.fixtures)
        after = snapshot()
        self.assertEqual(after["evidence_records"], before["evidence_records"])
        self.assertEqual(after["evidence_claims"], before["evidence_claims"])
        self.assertEqual(after["shared_audit"], before["shared_audit"])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            objects = {(row[0], row[1]) for row in db.execute(
                "SELECT type, name FROM sqlite_master")}
            self.assertTrue({("table", "admiralty_assessments"), ("table", "reviews"),
                             ("table", "evidence_origins"),
                             ("table", "evidence_origin_assignments"),
                             ("index", "admiralty_assessments_evidence_version"),
                             ("index", "admiralty_assessments_claim_version"),
                             ("index", "evidence_origin_assignments_identity"),
                             ("trigger", "admiralty_assessments_update"),
                             ("trigger", "reviews_update"),
                             ("trigger", "evidence_origins_update"),
                             ("trigger", "evidence_origins_delete"),
                             ("trigger", "evidence_origin_assignments_update"),
                             ("trigger", "evidence_origin_assignments_delete"),
                             ("trigger", "evidence_origin_assignments_supersedes")} <= objects)
            self.assertNotIn(("trigger", "reviews_same_state"), objects)
            self.assertEqual(db.execute(
                "SELECT origin_key FROM evidence_origins").fetchone()[0], PROVIDER_ORIGIN_KEY)
        self.assertIsNotNone(reopened.evidence_provenance(before["evidence_records"][0][0]))

    # -- scenario 37: schema and audit ------------------------------------

    def test_reviews_uses_a_declared_sequence_not_an_implicit_rowid(self):
        with sqlite3.connect(self.path) as db:
            sql = db.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='reviews'"
            ).fetchone()[0]
        self.assertIn("sequence INTEGER PRIMARY KEY AUTOINCREMENT", sql)
        self.assertIn("id TEXT NOT NULL UNIQUE", sql)
        self.assertNotIn("id TEXT PRIMARY KEY", sql)

    def test_schema_has_no_score_columns_and_credibility_is_text(self):
        self.import_fixture()
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            for table in ("evidence_origins", "evidence_origin_assignments",
                          "admiralty_assessments", "reviews"):
                columns = [dict(row) for row in db.execute("PRAGMA table_info(" + table + ")")]
                names = {column["name"] for column in columns}
                self.assertFalse([name for name in names if FORBIDDEN.search(name)], table)
                self.assertFalse({"title", "summary", "body", "fields_json"} & names, table)
            credibility = [column for column in db.execute(
                "PRAGMA table_info(admiralty_assessments)")
                if column["name"] == "information_credibility"][0]
            self.assertEqual(credibility["type"], "TEXT")

    def test_evidence_origins_are_immutable_and_origin_key_is_validated(self):
        self.import_fixture()
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            before = dict(db.execute("SELECT * FROM evidence_origins").fetchone())
        for statement in ("UPDATE evidence_origins SET label='renamed'",
                          "UPDATE evidence_origins SET id='00000000-0000-4000-8000-000000000000'",
                          "DELETE FROM evidence_origins"):
            with closing(sqlite3.connect(self.path)) as db:
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            after = dict(db.execute("SELECT * FROM evidence_origins").fetchone())
            for bad_key in ("Provider:threadlinqs", "ab", "bad key", "-leading", "a" * 201):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(
                        "INSERT INTO evidence_origins(id,origin_key,origin_kind,label,"
                        "created_at,created_by) VALUES(?,?,?,?,?,?)",
                        (str(uuid4()), bad_key, "VENDOR_REPORT", "label",
                         FIXED_NOW.isoformat(), "analyst"))
        self.assertEqual(after, before)

    def test_origin_assignments_are_append_only_and_identity_scoped(self):
        self.import_fixture()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            origin = db.execute("SELECT id FROM evidence_origins WHERE origin_key=?",
                                (PROVIDER_ORIGIN_KEY,)).fetchone()[0]
            first = str(uuid4())
            insert = ("INSERT INTO evidence_origin_assignments(id,provider_id,object_type,"
                      "external_id,origin_id,note,supersedes_id,created_at,created_by) "
                      "VALUES(?,?,?,?,?,?,?,?,?)")
            db.execute(insert, (first, "threadlinqs", "THREAT", "TL-2026-0001", origin,
                                "first note", None, FIXED_NOW.isoformat(), "author"))
            db.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(insert, (str(uuid4()), "threadlinqs", "THREAT", "TL-2026-0002",
                                    origin, "other identity", first,
                                    FIXED_NOW.isoformat(), "author"))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE evidence_origin_assignments SET note='edited'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM evidence_origin_assignments")
            second = str(uuid4())
            db.execute(insert, (second, "threadlinqs", "THREAT", "TL-2026-0001", origin,
                                "second note", first, FIXED_NOW.isoformat(), "author"))
            db.execute("INSERT INTO reviews(id,assignment_id,from_state,to_state,actor_id,"
                       "request_id,created_at) VALUES(?,?,?,?,?,?,?)",
                       (str(uuid4()), second, "PROPOSED", "ACCEPTED", "reviewer", "req-1",
                        FIXED_NOW.isoformat()))
            db.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO reviews(id,assignment_id,from_state,to_state,"
                           "actor_id,request_id,created_at) VALUES(?,?,?,?,?,?,?)",
                           (str(uuid4()), str(uuid4()), "PROPOSED", "ACCEPTED", "reviewer",
                            "req-2", FIXED_NOW.isoformat()))

    def test_audit_never_contains_rationale_or_note_text(self):
        self.import_fixture()
        marker = "shared rationale marker do not audit"
        note = "shared review note marker do not audit"
        rating, _ = self.create(rationale=marker)
        self.review("second", "ADMIRALTY", rating["id"], "REJECT", note=note,
                    reason_code="SINGLE_ORIGIN")
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            rows = [dict(row) for row in db.execute("SELECT * FROM shared_audit")]
        rendered = json.dumps(rows)
        self.assertNotIn(marker, rendered)
        self.assertNotIn(note, rendered)
        admiralty = [row for row in rows if row["action"] in
                     ("admiralty.create", "admiralty.review")]
        self.assertEqual(len(admiralty), 2)


if __name__ == "__main__":
    unittest.main()
