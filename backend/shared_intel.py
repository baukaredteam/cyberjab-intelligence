"""Shared (non-customer) Threadlinqs evidence store and fixture importer.

The database lives in backend/cyberjab_shared/intel.db, outside customer_private.
No key column exists. Provider text is stored as UNTRUSTED_EXTERNAL and is never
used for control flow, URLs, claims or logs.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Dict
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

from threadlinqs_client import (
    DEFAULT_ENDPOINT,
    PINNED_HOST,
    ThreadlinqsClient,
    ThreadlinqsError,
)

logger = logging.getLogger("cyberjab.intel")

PROVIDER_ID = "threadlinqs"
PROVIDER_NAME = "Threadlinqs Intelligence"
PROVIDER_ORIGIN_KEY = "provider:threadlinqs"
CONTRACT_VERSION = "9.0.0"
LICENSE_CLASS = "QUOTE_CITE_ATTRIBUTION"
TRUST_LEVEL = "UNTRUSTED_EXTERNAL"
SCHEMA_VERSION = 1
TITLE_LIMIT = 500
SUMMARY_LIMIT = 4000
BODY_LIMIT = 20000
OBJECT_TYPES = ("THREAT", "IOC", "DETECTION", "ACTOR", "CVE", "ENTITY")
STATES = ("ACTIVE", "LOCKED", "TOMBSTONED")
OUTCOMES = ("CREATED", "UPDATED", "UNCHANGED", "REJECTED", "LOCKED", "TOMBSTONED")
RUN_STATUSES = ("RUNNING", "SUCCEEDED", "PARTIAL", "REFUSED", "FAILED")
CLAIM_PREDICATES = (
    "uses_technique", "associated_with_indicator", "associated_with_actor_label",
    "associated_with_threat", "detects_technique", "associated_with_actor", "affects_product",
)
CLAIM_OBJECT_TYPES = ("TECHNIQUE", "IOC", "THREAT", "ACTOR_LABEL", "ACTOR", "PRODUCT")
THREAT_ID = re.compile(r"^TL-\d{4}-\d{4}$", re.IGNORECASE)
CVE_ID = re.compile(r"^CVE-\d{4}-\d{4,7}$", re.IGNORECASE)
TECHNIQUE_ID = re.compile(r"^T\d{4}(\.\d{3})?$")
FIXTURE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
UUID_TEXT = re.compile(r"^[0-9a-fA-F-]{36}$")
HASH_EXCLUDED = frozenset({"retrieved_at", "as_of", "freshness", "freshness_json",
                           "import_run_id", "request_id", "bytes_received"})
QUERY_FILTERS = frozenset({
    "q", "severity", "category", "actor", "nation", "malware", "tool", "campaign",
    "cve", "technique", "sector", "region", "product", "tag", "status", "motivation",
    "os", "since", "until", "mode", "limit", "cursor",
})
IOC_TYPES = ("domain", "ip", "ipv4", "ipv6", "url", "md5", "sha1", "sha256")
FIELDS_JSON_LIMIT = 20000
METADATA_JSON_LIMIT = 4096
RUN_STALE_MINUTES = 15
REVIEW_DECISIONS = {"ACCEPT": "ACCEPTED", "REJECT": "REJECTED",
                    "REQUEST_EVIDENCE": "NEEDS_EVIDENCE"}
ORIGIN_KINDS = ("PROVIDER", "PRIMARY_SOURCE", "VENDOR_REPORT", "COMMUNITY", "UNKNOWN")
ORIGIN_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]{2,199}$")
ASSIGNMENT_LIMIT = 50
CORROBORATION_EVIDENCE_LIMIT = 10
CORROBORATION_ORIGIN_LIMIT = 100
ASSESSMENT_BUNDLE_VERSION = "m4.assessment-bundle.v1"
ASSESSMENT_BUNDLE_LIMIT = 50
REFUSAL_CODES = frozenset({
    "DEPLOYMENT_MODE", "SEPARATION_OF_DUTIES", "NOT_FOUND", "SUBJECT_NOT_CURRENT",
    "NOT_LATEST_VERSION",
    "NEW_VERSION_REQUIRED", "ILLEGAL_TRANSITION", "CONFLICT", "VERSION_LIMIT",
    "ASSIGNMENT_LIMIT", "ORIGIN_KEY_CONFLICT", "ORIGIN_SEED_MISSING",
    "BUSINESS_ELEMENT_REQUIRED", "VALIDATION", "STORE_UNAVAILABLE",
})


class SharedIntelError(Exception):
    def __init__(self, status, detail, reason=None):
        self.status, self.detail, self.reason = status, detail, reason
        super().__init__(detail)


class MappingError(Exception):
    def __init__(self, reason, detail="Invalid provider record"):
        self.reason, self.detail = reason, detail
        super().__init__(detail)


def _clean(value):
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items() if key not in HASH_EXCLUDED}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def content_hash(payload):
    canonical = json.dumps(_clean(payload), sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _bundle_digest(payload):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def assessment_bundle(store, claim_ids, schema_version=ASSESSMENT_BUNDLE_VERSION):
    """Project shared assessments under one read-only SQLite snapshot."""
    if schema_version != ASSESSMENT_BUNDLE_VERSION:
        raise SharedIntelError(422, "Unsupported bundle schema version", "VALIDATION")
    if not isinstance(claim_ids, (list, tuple)) or not claim_ids:
        raise SharedIntelError(422, "Expected 1 to 50 claim ids", "VALIDATION")
    ids = []
    seen = set()
    for value in claim_ids:
        if not isinstance(value, str) or len(value) > 36:
            raise SharedIntelError(422, "Invalid claim id", "VALIDATION")
        canonical = store._uuid(value)
        if canonical is None:
            raise SharedIntelError(422, "Invalid claim id", "VALIDATION")
        if canonical not in seen:
            seen.add(canonical)
            ids.append(canonical)
        if len(ids) > ASSESSMENT_BUNDLE_LIMIT:
            raise SharedIntelError(422, "Expected 1 to 50 claim ids", "VALIDATION")
    try:
        db = sqlite3.connect(store.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error as error:
        raise SharedIntelError(503, "STORE_UNAVAILABLE", "STORE_UNAVAILABLE") from error
    db.row_factory = sqlite3.Row
    try:
        try:
            db.execute("BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
        except sqlite3.Error as error:
            raise SharedIntelError(503, "STORE_UNAVAILABLE", "STORE_UNAVAILABLE") from error
        if version != SCHEMA_VERSION:
            raise SharedIntelError(503, "STORE_UNAVAILABLE", "STORE_UNAVAILABLE")
        sequence = db.execute("SELECT COALESCE(MAX(sequence),0) FROM reviews").fetchone()[0]
        items, missing = [], []
        for claim_id in ids:
            try:
                target = store._assessment_target(db, None, claim_id, False)
            except SharedIntelError as error:
                if error.reason != "NOT_FOUND":
                    raise
                missing.append({"claim_id": claim_id, "reason": "UNKNOWN"})
                continue
            record = target["record"]
            state = store._review_state(db, "claim_id", claim_id)
            if record["state"] != "ACTIVE" or not record["is_current"]:
                missing.append({"claim_id": claim_id, "reason": "SUPERSEDED"})
                continue
            if state not in ("ACCEPTED", "NEEDS_EVIDENCE"):
                missing.append({"claim_id": claim_id, "reason": state})
                continue
            current = store._counting_origin(db, target["identity"])
            origin = {key: current[key] for key in ("origin_id", "origin_key", "origin_kind")}
            newest = store._newest_assessment(db, target)
            assessment = None
            assessment_state = "UNRATED" if newest is None else "NEEDS_EVIDENCE"
            if newest is not None and store._review_state(db, "assessment_id", newest["id"]) == "ACCEPTED":
                assessment = {key: newest[key] for key in (
                    "id", "version", "source_reliability", "information_credibility", "analyst_confidence")}
                assessment.update(review_state="ACCEPTED",
                                  origin_changed=newest["origin_id"] != current["origin_id"])
                assessment_state = "RATED"
            corroboration = store._claim_corroboration(db, claim_id)
            item = {
                "claim_id": claim_id, "evidence_record_id": record["id"],
                "evidence_state": record["state"], "proposition": store._proposition(target),
                "claim_review_state": state, "assessment": assessment,
                "assessment_state": assessment_state, "origin": origin,
                "proposition_independent_lines": corroboration["independent_lines"],
                "basis": corroboration["basis"], "excluded": corroboration["excluded"],
            }
            preimage = {key: value for key, value in item.items() if key not in ("assessment", "origin")}
            preimage.update(schema_version=schema_version, **origin)
            for source, dest in (("id", "assessment_id"), ("version", "assessment_version"),
                                 ("review_state", "assessment_review_state"),
                                 ("source_reliability", "source_reliability"),
                                 ("information_credibility", "information_credibility"),
                                 ("analyst_confidence", "analyst_confidence"),
                                 ("origin_changed", "origin_changed")):
                preimage[dest] = assessment[source] if assessment is not None else None
            item["digest"] = _bundle_digest(preimage)
            items.append(item)
        result = {"schema_version": schema_version, "items": items, "missing": missing}
        result["digest"] = _bundle_digest(result)
        result.update(generated_at=store.now(), snapshot={"reviews_sequence": sequence})
        db.commit()
        return result
    finally:
        db.close()


def _json_size(value):
    return len(json.dumps(value, sort_keys=True).encode("utf-8"))


def _bounded_fields(fields):
    bounded = dict(fields)
    dropped = False
    while bounded and _json_size(bounded) > FIELDS_JSON_LIMIT:
        heaviest = max(bounded, key=lambda name: _json_size(bounded[name]))
        bounded.pop(heaviest)
        dropped = True
    return bounded, dropped or _json_size(bounded) > FIELDS_JSON_LIMIT


def _bounded_json(value, limit):
    text = json.dumps(value, sort_keys=True)
    if len(text.encode("utf-8")) <= limit:
        return text, False
    if isinstance(value, dict):
        trimmed = {name: ([] if isinstance(item, list) else item)
                   for name, item in value.items()}
        trimmed["bounded"] = True
        text = json.dumps(trimmed, sort_keys=True)
        if len(text.encode("utf-8")) <= limit:
            return text, True
    return json.dumps({"bounded": True}), True


def _iso_or_none(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not 1 <= len(text) <= 40:
        return None
    candidate = text[:-1] + "+00:00" if text[-1:] in ("Z", "z") else text
    try:
        datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return text


def normalize_ioc(ioc_type, value):
    if not isinstance(ioc_type, str) or not isinstance(value, str):
        raise ValueError("Invalid IOC")
    kind = ioc_type.strip().lower()
    text = value.strip()
    if kind not in IOC_TYPES:
        raise ValueError("Unsupported IOC type")
    if kind == "domain":
        normalized = text.lower().rstrip(".")
        if (not normalized or len(normalized) > 253 or
                not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+",
                                 normalized)):
            raise ValueError("Invalid domain")
        return "domain:" + normalized
    if kind in ("ip", "ipv4", "ipv6"):
        try:
            return "ip:" + str(ipaddress.ip_address(text))
        except ValueError as error:
            raise ValueError("Invalid IP") from error
    if kind == "url":
        parts = urlsplit(text)
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            raise ValueError("Invalid URL")
        netloc = parts.netloc.lower()
        return "url:" + urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, ""))
    expected = {"md5": 32, "sha1": 40, "sha256": 64}[kind]
    normalized = text.lower()
    if len(normalized) != expected or not re.fullmatch(r"[0-9a-f]+", normalized):
        raise ValueError("Invalid hash")
    return kind + ":" + normalized


def identity_for(object_type, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Invalid identity")
    text = value.strip()
    if object_type == "THREAT":
        if not THREAT_ID.fullmatch(text):
            raise ValueError("Invalid threat id")
        return text.upper()
    if object_type == "CVE":
        if not CVE_ID.fullmatch(text):
            raise ValueError("Invalid CVE id")
        return text.upper()
    if object_type == "IOC":
        if ":" not in text:
            raise ValueError("Invalid IOC identity")
        kind, raw = text.split(":", 1)
        return normalize_ioc(kind, raw)
    if object_type in ("DETECTION", "ACTOR", "ENTITY"):
        if len(text) > 300:
            raise ValueError("Invalid identity")
        return text
    raise ValueError("Unsupported object type")


SCHEMA = [
    "CREATE TABLE IF NOT EXISTS providers (id TEXT PRIMARY KEY, name TEXT NOT NULL, endpoint TEXT NOT NULL, contract_version TEXT NOT NULL, protocol_version TEXT, live_enabled INTEGER NOT NULL DEFAULT 0 CHECK(live_enabled IN (0,1)), updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS import_runs (id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES providers(id), mode TEXT NOT NULL CHECK(mode IN ('FIXTURE','LIVE')), requested_by TEXT NOT NULL, requested_at TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL CHECK(status IN ('RUNNING','SUCCEEDED','PARTIAL','REFUSED','FAILED')), selection_json TEXT NOT NULL, max_calls INTEGER NOT NULL CHECK(max_calls BETWEEN 1 AND 20), max_records INTEGER NOT NULL CHECK(max_records BETWEEN 1 AND 200), calls_made INTEGER NOT NULL DEFAULT 0, records_seen INTEGER NOT NULL DEFAULT 0, records_accepted INTEGER NOT NULL DEFAULT 0, records_rejected INTEGER NOT NULL DEFAULT 0, records_unchanged INTEGER NOT NULL DEFAULT 0, records_locked INTEGER NOT NULL DEFAULT 0, bytes_received INTEGER NOT NULL DEFAULT 0, spend_json TEXT NOT NULL DEFAULT '{}', freshness_json TEXT NOT NULL DEFAULT '{}', error_code TEXT, error_message TEXT CHECK(error_message IS NULL OR length(error_message) <= 500), retry_after_at TEXT, request_id TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS import_runs_started ON import_runs(started_at DESC, id)",
    "CREATE TABLE IF NOT EXISTS import_items (id TEXT PRIMARY KEY, import_run_id TEXT NOT NULL REFERENCES import_runs(id), external_id TEXT NOT NULL, object_type TEXT NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN ('CREATED','UPDATED','UNCHANGED','REJECTED','LOCKED','TOMBSTONED')), reason_code TEXT, detail TEXT CHECK(detail IS NULL OR length(detail) <= 500), UNIQUE(import_run_id, object_type, external_id))",
    "CREATE TABLE IF NOT EXISTS evidence_records (id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES providers(id), tool_name TEXT NOT NULL, object_type TEXT NOT NULL CHECK(object_type IN ('THREAT','IOC','DETECTION','ACTOR','CVE','ENTITY')), external_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version >= 1), is_current INTEGER NOT NULL CHECK(is_current IN (0,1)), content_hash TEXT NOT NULL, title TEXT NOT NULL CHECK(length(title) <= 500), summary TEXT NOT NULL CHECK(length(summary) <= 4000), body TEXT CHECK(body IS NULL OR length(body) <= 20000), fields_json TEXT NOT NULL DEFAULT '{}', source_url TEXT, attribution TEXT NOT NULL, published_at TEXT, provider_updated_at TEXT, retrieved_at TEXT NOT NULL, as_of TEXT, freshness_json TEXT NOT NULL DEFAULT '{}', license_class TEXT NOT NULL, retention_until TEXT, truncated INTEGER NOT NULL DEFAULT 0 CHECK(truncated IN (0,1)), trust_level TEXT NOT NULL CHECK(trust_level = 'UNTRUSTED_EXTERNAL'), state TEXT NOT NULL CHECK(state IN ('ACTIVE','LOCKED','TOMBSTONED')), import_run_id TEXT NOT NULL REFERENCES import_runs(id), supersedes_id TEXT REFERENCES evidence_records(id), created_at TEXT NOT NULL, deleted_at TEXT, deleted_by TEXT, UNIQUE(provider_id, object_type, external_id, version))",
    "CREATE UNIQUE INDEX IF NOT EXISTS evidence_records_current ON evidence_records(provider_id, object_type, external_id) WHERE is_current=1",
    "CREATE INDEX IF NOT EXISTS evidence_records_object ON evidence_records(provider_id, object_type, is_current, retrieved_at DESC)",
    "CREATE TABLE IF NOT EXISTS evidence_claims (id TEXT PRIMARY KEY, evidence_id TEXT NOT NULL REFERENCES evidence_records(id), subject_type TEXT NOT NULL, subject_value TEXT NOT NULL, predicate TEXT NOT NULL, object_type TEXT NOT NULL, object_value TEXT NOT NULL, provider_basis TEXT, extraction_method TEXT NOT NULL CHECK(extraction_method IN ('ADAPTER_DIRECT','ANALYST')), review_state TEXT NOT NULL CHECK(review_state IN ('PROPOSED','ACCEPTED','REJECTED')), created_at TEXT NOT NULL, UNIQUE(evidence_id, subject_type, subject_value, predicate, object_type, object_value))",
    "CREATE INDEX IF NOT EXISTS evidence_claims_evidence ON evidence_claims(evidence_id)",
    "CREATE TABLE IF NOT EXISTS provider_usage (provider_id TEXT NOT NULL REFERENCES providers(id), window_start TEXT NOT NULL, window_end TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0, credits_spent INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY(provider_id, window_start))",
    "CREATE TABLE IF NOT EXISTS shared_audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, actor_id TEXT NOT NULL, action TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('allow','deny')), entity_type TEXT NOT NULL, entity_id TEXT, import_run_id TEXT, request_id TEXT NOT NULL, timestamp TEXT NOT NULL, detail_code TEXT)",
    "CREATE INDEX IF NOT EXISTS shared_audit_sequence ON shared_audit(sequence DESC)",
    "CREATE TRIGGER IF NOT EXISTS shared_audit_update BEFORE UPDATE ON shared_audit BEGIN SELECT RAISE(ABORT,'Shared audit is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS shared_audit_delete BEFORE DELETE ON shared_audit BEGIN SELECT RAISE(ABORT,'Shared audit is append-only'); END",
    "CREATE TABLE IF NOT EXISTS evidence_origins (id TEXT PRIMARY KEY, origin_key TEXT NOT NULL UNIQUE CHECK(length(origin_key) BETWEEN 3 AND 200), origin_kind TEXT NOT NULL CHECK(origin_kind IN ('PROVIDER','PRIMARY_SOURCE','VENDOR_REPORT','COMMUNITY','UNKNOWN')), label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 300), created_at TEXT NOT NULL, created_by TEXT NOT NULL)",
    "CREATE TRIGGER IF NOT EXISTS evidence_origins_update BEFORE UPDATE ON evidence_origins BEGIN SELECT RAISE(ABORT,'Origins are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS evidence_origins_delete BEFORE DELETE ON evidence_origins BEGIN SELECT RAISE(ABORT,'Origins are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS evidence_origins_key_format BEFORE INSERT ON evidence_origins WHEN length(NEW.origin_key) NOT BETWEEN 3 AND 200 OR NEW.origin_key NOT GLOB '[a-z0-9]*' OR NEW.origin_key GLOB '*[^a-z0-9._:-]*' BEGIN SELECT RAISE(ABORT,'Invalid origin key'); END",
    "CREATE TABLE IF NOT EXISTS evidence_origin_assignments (sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, provider_id TEXT NOT NULL, object_type TEXT NOT NULL, external_id TEXT NOT NULL, origin_id TEXT NOT NULL REFERENCES evidence_origins(id), note TEXT NOT NULL CHECK(length(note) BETWEEN 1 AND 1000), supersedes_id TEXT REFERENCES evidence_origin_assignments(id), created_at TEXT NOT NULL, created_by TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS evidence_origin_assignments_identity ON evidence_origin_assignments(provider_id, object_type, external_id, created_at DESC, id)",
    "CREATE TRIGGER IF NOT EXISTS evidence_origin_assignments_update BEFORE UPDATE ON evidence_origin_assignments BEGIN SELECT RAISE(ABORT,'Origin assignments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS evidence_origin_assignments_delete BEFORE DELETE ON evidence_origin_assignments BEGIN SELECT RAISE(ABORT,'Origin assignments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS evidence_origin_assignments_supersedes BEFORE INSERT ON evidence_origin_assignments WHEN NEW.supersedes_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM evidence_origin_assignments s WHERE s.id=NEW.supersedes_id AND s.provider_id=NEW.provider_id AND s.object_type=NEW.object_type AND s.external_id=NEW.external_id) BEGIN SELECT RAISE(ABORT,'Assignment supersedes another identity'); END",
    "CREATE TABLE IF NOT EXISTS admiralty_assessments (id TEXT PRIMARY KEY, evidence_record_id TEXT REFERENCES evidence_records(id), claim_id TEXT, origin_id TEXT NOT NULL REFERENCES evidence_origins(id), version INTEGER NOT NULL CHECK(version >= 1), source_reliability TEXT NOT NULL CHECK(source_reliability IN ('A','B','C','D','E','F')), information_credibility TEXT NOT NULL CHECK(information_credibility IN ('1','2','3','4','5','6')), analyst_confidence TEXT NOT NULL CHECK(analyst_confidence IN ('LOW','MODERATE','HIGH')), rationale TEXT NOT NULL CHECK(length(rationale) BETWEEN 1 AND 2000), author_kind TEXT NOT NULL DEFAULT 'ANALYST' CHECK(author_kind IN ('ANALYST','AUTOMATION')), supersedes_id TEXT REFERENCES admiralty_assessments(id), created_at TEXT NOT NULL, created_by TEXT NOT NULL, CHECK((evidence_record_id IS NULL) != (claim_id IS NULL)))",
    "CREATE UNIQUE INDEX IF NOT EXISTS admiralty_assessments_evidence_version ON admiralty_assessments(evidence_record_id, version) WHERE evidence_record_id IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS admiralty_assessments_claim_version ON admiralty_assessments(claim_id, version) WHERE claim_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS admiralty_assessments_evidence_newest ON admiralty_assessments(evidence_record_id, version DESC)",
    "CREATE INDEX IF NOT EXISTS admiralty_assessments_claim_newest ON admiralty_assessments(claim_id, version DESC)",
    "CREATE TRIGGER IF NOT EXISTS admiralty_assessments_update BEFORE UPDATE ON admiralty_assessments BEGIN SELECT RAISE(ABORT,'Admiralty assessments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS admiralty_assessments_delete BEFORE DELETE ON admiralty_assessments BEGIN SELECT RAISE(ABORT,'Admiralty assessments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS admiralty_assessments_duplicate BEFORE INSERT ON admiralty_assessments WHEN EXISTS(SELECT 1 FROM admiralty_assessments WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'Duplicate assessment id'); END",
    "CREATE TRIGGER IF NOT EXISTS admiralty_assessments_supersedes BEFORE INSERT ON admiralty_assessments WHEN NEW.supersedes_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM admiralty_assessments s WHERE s.id=NEW.supersedes_id AND ((NEW.evidence_record_id IS NOT NULL AND s.evidence_record_id=NEW.evidence_record_id) OR (NEW.claim_id IS NOT NULL AND s.claim_id=NEW.claim_id))) BEGIN SELECT RAISE(ABORT,'Assessment supersedes another target'); END",
    "CREATE TABLE IF NOT EXISTS reviews (sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, assessment_id TEXT REFERENCES admiralty_assessments(id), claim_id TEXT, assignment_id TEXT, from_state TEXT NOT NULL CHECK(from_state IN ('PROPOSED','ACCEPTED','REJECTED','NEEDS_EVIDENCE')), to_state TEXT NOT NULL CHECK(to_state IN ('PROPOSED','ACCEPTED','REJECTED','NEEDS_EVIDENCE')), reason_code TEXT CHECK(reason_code IS NULL OR reason_code IN ('INSUFFICIENT_SOURCE','SINGLE_ORIGIN','CONTRADICTED','OUTDATED','NOT_RELEVANT')), note TEXT CHECK(note IS NULL OR length(note) BETWEEN 1 AND 2000), actor_id TEXT NOT NULL, request_id TEXT NOT NULL, created_at TEXT NOT NULL, CHECK((assessment_id IS NOT NULL) + (claim_id IS NOT NULL) + (assignment_id IS NOT NULL) = 1), CHECK(from_state != to_state))",
    "CREATE INDEX IF NOT EXISTS reviews_assessment ON reviews(assessment_id)",
    "CREATE INDEX IF NOT EXISTS reviews_claim ON reviews(claim_id)",
    "CREATE INDEX IF NOT EXISTS reviews_assignment ON reviews(assignment_id)",
    "CREATE TRIGGER IF NOT EXISTS reviews_update BEFORE UPDATE ON reviews BEGIN SELECT RAISE(ABORT,'Reviews are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS reviews_delete BEFORE DELETE ON reviews BEGIN SELECT RAISE(ABORT,'Reviews are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS reviews_same_state BEFORE INSERT ON reviews WHEN NEW.from_state = NEW.to_state BEGIN SELECT RAISE(ABORT,'Review state must change'); END",
    "CREATE TRIGGER IF NOT EXISTS reviews_assignment_exists BEFORE INSERT ON reviews WHEN NEW.assignment_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM evidence_origin_assignments WHERE id=NEW.assignment_id) BEGIN SELECT RAISE(ABORT,'Review assignment does not exist'); END",
]


class FixtureTransport:
    """Scripted transport for fixture mode. It never opens a socket."""

    def __init__(self, fixture):
        self.fixture = fixture
        self.responses = {name: (list(values) if isinstance(values, list) else [values])
                          for name, values in fixture.get("responses", {}).items()}
        self.calls = []

    def __call__(self, url, body, headers, timeout):
        request = json.loads(body)
        method = request.get("method")
        if method == "initialize":
            result = self.responses.get("initialize", [None])[0]
            if result is None:
                raise AssertionError("Fixture has no initialize response")
        elif method == "tools/list":
            result = {"tools": []}
        elif method == "tools/call":
            name = request.get("params", {}).get("name")
            arguments = request.get("params", {}).get("arguments")
            self.calls.append({"name": name, "arguments": arguments})
            queue = self.responses.get(name)
            if not queue:
                raise AssertionError("Unexpected provider call: " + str(name))
            result = queue.pop(0)
        else:
            raise AssertionError("Unexpected MCP method: " + str(method))
        payload = json.dumps({"jsonrpc": "2.0", "id": request.get("id"), "result": result})
        return 200, {"Content-Type": "application/json"}, payload.encode("utf-8")


def load_fixture(fixture_dir, name):
    if not FIXTURE_NAME.fullmatch(str(name)):
        raise SharedIntelError(422, "Invalid fixture name", "VALIDATION")
    folder = Path(fixture_dir).resolve()
    path = (folder / (name + ".json")).resolve()
    if path.parent != folder or not path.is_file():
        raise SharedIntelError(422, "Unknown fixture", "FIXTURE_NOT_FOUND")
    try:
        fixture = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SharedIntelError(422, "Invalid fixture", "FIXTURE_INVALID") from error
    if not isinstance(fixture, dict) or fixture.get("fixture") != name:
        raise SharedIntelError(422, "Invalid fixture", "FIXTURE_INVALID")
    if not isinstance(fixture.get("selection"), dict) or not isinstance(fixture.get("responses"), dict):
        raise SharedIntelError(422, "Invalid fixture", "FIXTURE_INVALID")
    return fixture


def _truncate(value, maximum):
    if not isinstance(value, str):
        return value, False
    if len(value) <= maximum:
        return value, False
    return value[:maximum], True


def _required_text(value, reason, maximum, allow_empty=False):
    if not isinstance(value, str):
        raise MappingError(reason)
    text = value.strip()
    if not text and not allow_empty:
        raise MappingError(reason)
    return text


def _claim(subject_type, subject_value, predicate, object_type, object_value, provider_basis=None):
    return {
        "subject_type": subject_type,
        "subject_value": subject_value,
        "predicate": predicate,
        "object_type": object_type,
        "object_value": object_value,
        "provider_basis": provider_basis,
    }


def _technique_claims(subject_value, techniques, predicate="uses_technique"):
    claims = []
    if techniques is None:
        return claims
    if not isinstance(techniques, list):
        raise MappingError("SCHEMA_MISMATCH")
    for technique in techniques:
        value = technique.get("id") if isinstance(technique, dict) else technique
        if not isinstance(value, str) or not TECHNIQUE_ID.fullmatch(value.strip().upper()):
            raise MappingError("TECHNIQUE_INVALID")
        claims.append(_claim("THREAT", subject_value, predicate, "TECHNIQUE",
                             value.strip().upper()))
    return claims


def _ioc_claims(subject_value, indicators):
    claims = []
    if indicators is None:
        return claims
    if not isinstance(indicators, list):
        raise MappingError("SCHEMA_MISMATCH")
    for indicator in indicators:
        if not isinstance(indicator, dict):
            raise MappingError("SCHEMA_MISMATCH")
        try:
            normalized = normalize_ioc(indicator.get("type"), indicator.get("value"))
        except ValueError as error:
            raise MappingError("NORMALIZATION_FAILED") from error
        claims.append(_claim("THREAT", subject_value, "associated_with_indicator",
                             "IOC", normalized))
    return claims


def _meta(structured):
    meta = structured.get("meta") if isinstance(structured.get("meta"), dict) else {}
    for name in ("truncated", "partial"):
        if meta.get(name) is not None and not isinstance(meta.get(name), list):
            raise MappingError("SCHEMA_MISMATCH")
    return {
        "as_of": meta.get("as_of") if isinstance(meta.get("as_of"), str) else None,
        "freshness": meta.get("freshness") if isinstance(meta.get("freshness"), list) else [],
        "truncated": meta.get("truncated") or [],
        "partial": meta.get("partial") or [],
        "notes": meta.get("notes") if isinstance(meta.get("notes"), list) else [],
        "spend": meta.get("spend") if isinstance(meta.get("spend"), list) else [],
    }


def _source_url(container):
    value = container.get("source_url")
    if value is not None and not isinstance(value, str):
        raise MappingError("SCHEMA_MISMATCH")
    return value


def map_threat(structured, external_id):
    threats = structured.get("threats")
    missing = structured.get("missing") if isinstance(structured.get("missing"), list) else []
    if not isinstance(threats, list):
        raise MappingError("SCHEMA_MISMATCH")
    target = external_id.upper()
    if target in {str(item).upper() for item in missing}:
        raise MappingError("NOT_FOUND")
    threat = None
    for item in threats:
        if isinstance(item, dict) and str(item.get("id", "")).upper() == target:
            threat = item
            break
    if threat is None:
        raise MappingError("NOT_FOUND")
    if "locked" in threat:
        if not isinstance(threat["locked"], bool):
            raise MappingError("SCHEMA_MISMATCH")
        locked = threat["locked"]
    else:
        locked = False
    meta = _meta(structured)
    title, cut = _truncate(_required_text(threat.get("title"), "SCHEMA_MISMATCH", TITLE_LIMIT),
                           TITLE_LIMIT)
    summary, summary_cut = _truncate(
        _required_text(threat.get("summary", ""), "SCHEMA_MISMATCH", SUMMARY_LIMIT,
                       allow_empty=True), SUMMARY_LIMIT)
    cut = cut or summary_cut or bool(meta["truncated"]) or bool(meta["partial"])
    fields = {}
    for key in ("severity", "category", "confidence", "rarity", "trend", "first_seen"):
        if threat.get(key) is not None:
            fields[key] = threat[key]
    claims = []
    if not locked:
        claims.extend(_technique_claims(target, threat.get("techniques")))
        claims.extend(_ioc_claims(target, threat.get("iocs")))
        attribution = threat.get("attribution")
        if attribution is not None:
            actor = attribution.get("actor") if isinstance(attribution, dict) else None
            if not isinstance(actor, dict):
                raise MappingError("SCHEMA_MISMATCH")
            name = _required_text(actor.get("name"), "SCHEMA_MISMATCH", 300)
            basis = actor.get("basis") if isinstance(actor.get("basis"), str) else "source_label"
            claims.append(_claim("THREAT", target, "associated_with_actor_label",
                                 "ACTOR_LABEL", name, basis))
            fields["actor_basis"] = basis
            assessment = actor.get("assessment")
            if isinstance(assessment, dict) and isinstance(assessment.get("state"), str):
                fields["assessment_state"] = assessment["state"]
    source_url = _source_url(threat)
    license_class = threat.get("license_class", LICENSE_CLASS)
    if not isinstance(license_class, str):
        raise MappingError("LICENSE_UNKNOWN")
    return {
        "object_type": "THREAT",
        "external_id": target,
        "title": title,
        "summary": summary,
        "body": None,
        "fields": fields,
        "source_url": source_url,
        "published_at": threat.get("published_at") if isinstance(threat.get("published_at"), str) else None,
        "provider_updated_at": threat.get("updated_at") if isinstance(threat.get("updated_at"), str) else None,
        "license_class": license_class,
        "state": "LOCKED" if locked else "ACTIVE",
        "truncated": 1 if cut else 0,
        "claims": claims,
    }, meta


def map_ioc(structured):
    indicator = structured.get("indicator")
    if not isinstance(indicator, dict):
        raise MappingError("SCHEMA_MISMATCH")
    try:
        external_id = normalize_ioc(indicator.get("type"), indicator.get("value"))
    except ValueError as error:
        raise MappingError("NORMALIZATION_FAILED") from error
    title = indicator.get("title") if isinstance(indicator.get("title"), str) else external_id.split(":", 1)[1]
    title, title_cut = _truncate(_required_text(title, "SCHEMA_MISMATCH", TITLE_LIMIT), TITLE_LIMIT)
    summary = indicator.get("description") if isinstance(indicator.get("description"), str) else ""
    summary, summary_cut = _truncate(
        _required_text(summary, "SCHEMA_MISMATCH", SUMMARY_LIMIT, allow_empty=True),
        SUMMARY_LIMIT)
    fields = {}
    for key in ("first_seen", "confidence", "rarity", "trend", "verdict"):
        if indicator.get(key) is not None:
            fields[key] = indicator[key]
    claims = []
    threats = structured.get("threats")
    if threats is not None:
        if not isinstance(threats, list):
            raise MappingError("SCHEMA_MISMATCH")
        for threat in threats:
            threat_id = threat.get("id") if isinstance(threat, dict) else threat
            try:
                canonical = identity_for("THREAT", threat_id)
            except ValueError as error:
                raise MappingError("NORMALIZATION_FAILED") from error
            claims.append(_claim("IOC", external_id, "associated_with_threat", "THREAT", canonical))
    return {
        "object_type": "IOC", "external_id": external_id,
        "title": title,
        "summary": summary,
        "body": None, "fields": fields,
        "source_url": _source_url(indicator),
        "published_at": None, "provider_updated_at": None,
        "license_class": indicator.get("license_class", LICENSE_CLASS),
        "state": "ACTIVE", "truncated": 1 if (title_cut or summary_cut) else 0, "claims": claims,
    }


def map_detection(structured):
    detection = structured.get("detection")
    if not isinstance(detection, dict):
        raise MappingError("SCHEMA_MISMATCH")
    external_id = _required_text(detection.get("id"), "SCHEMA_MISMATCH", 300)
    title, title_cut = _truncate(_required_text(detection.get("title", external_id),
                                                "SCHEMA_MISMATCH", TITLE_LIMIT), TITLE_LIMIT)
    rule = structured.get("rule") if isinstance(structured.get("rule"), dict) else {}
    text = rule.get("text") if isinstance(rule.get("text"), str) else detection.get("rule")
    body, cut = _truncate(text if isinstance(text, str) else None, BODY_LIMIT)
    claims = _technique_claims(external_id, detection.get("techniques"), "detects_technique")
    for claim in claims:
        claim["subject_type"] = "DETECTION"
    fields = {}
    for key in ("language", "severity", "false_positives", "tuning", "data_sources"):
        if detection.get(key) is not None:
            fields[key] = detection[key]
    summary, summary_cut = _truncate(
        _required_text(detection.get("description", ""), "SCHEMA_MISMATCH", SUMMARY_LIMIT,
                       allow_empty=True), SUMMARY_LIMIT)
    return {
        "object_type": "DETECTION", "external_id": external_id, "title": title,
        "summary": summary,
        "body": body, "fields": fields,
        "source_url": _source_url(detection),
        "published_at": None, "provider_updated_at": None,
        "license_class": detection.get("license_class", LICENSE_CLASS),
        "state": "ACTIVE", "truncated": 1 if (cut or title_cut or summary_cut) else 0, "claims": claims,
    }


def map_actor(structured):
    actor = structured.get("actor")
    if not isinstance(actor, dict):
        raise MappingError("SCHEMA_MISMATCH")
    name = _required_text(actor.get("name"), "SCHEMA_MISMATCH", 300)
    fields = {}
    for key in ("aliases", "targets", "basis", "assessment"):
        if actor.get(key) is not None:
            fields[key] = actor[key]
    summary, summary_cut = _truncate(
        _required_text(actor.get("description", ""), "SCHEMA_MISMATCH", SUMMARY_LIMIT,
                       allow_empty=True), SUMMARY_LIMIT)
    return {
        "object_type": "ACTOR", "external_id": name, "title": name,
        "summary": summary,
        "body": None, "fields": fields,
        "source_url": _source_url(actor),
        "published_at": None, "provider_updated_at": None,
        "license_class": actor.get("license_class", LICENSE_CLASS),
        "state": "ACTIVE", "truncated": 1 if summary_cut else 0, "claims": [],
    }


def map_entity(structured):
    entity = structured.get("entity")
    if not isinstance(entity, dict):
        raise MappingError("SCHEMA_MISMATCH")
    name = _required_text(entity.get("name"), "SCHEMA_MISMATCH", 300)
    claims = []
    actor_name = entity.get("actor")
    if actor_name is not None:
        claims.append(_claim("ENTITY", name, "associated_with_actor", "ACTOR",
                             _required_text(actor_name, "SCHEMA_MISMATCH", 300)))
    fields = {}
    for key in ("kind", "aliases"):
        value = structured.get(key) if key == "kind" else entity.get(key)
        if value is not None:
            fields[key] = value
    summary, summary_cut = _truncate(
        _required_text(entity.get("description", ""), "SCHEMA_MISMATCH", SUMMARY_LIMIT,
                       allow_empty=True), SUMMARY_LIMIT)
    return {
        "object_type": "ENTITY", "external_id": name, "title": name,
        "summary": summary,
        "body": None,
        "fields": fields,
        "source_url": _source_url(entity),
        "published_at": None, "provider_updated_at": None,
        "license_class": entity.get("license_class", LICENSE_CLASS),
        "state": "ACTIVE", "truncated": 1 if summary_cut else 0, "claims": claims,
    }


def map_cve(structured):
    cves = structured.get("cves")
    if not isinstance(cves, list) or not cves:
        raise MappingError("SCHEMA_MISMATCH")
    cve = cves[0]
    if not isinstance(cve, dict):
        raise MappingError("SCHEMA_MISMATCH")
    try:
        external_id = identity_for("CVE", cve.get("id"))
    except ValueError as error:
        raise MappingError("NORMALIZATION_FAILED") from error
    fields = {}
    for key in ("cvss", "epss", "kev", "patch_state", "severity"):
        if cve.get(key) is not None:
            fields[key] = cve[key]
    claims = []
    products = cve.get("affected_products")
    if products is not None:
        if not isinstance(products, list):
            raise MappingError("SCHEMA_MISMATCH")
        for product in products:
            value = product.get("name") if isinstance(product, dict) else product
            claims.append(_claim("CVE", external_id, "affects_product", "PRODUCT",
                                 _required_text(value, "SCHEMA_MISMATCH", 300)))
    summary, summary_cut = _truncate(
        _required_text(cve.get("description", ""), "SCHEMA_MISMATCH", SUMMARY_LIMIT,
                       allow_empty=True), SUMMARY_LIMIT)
    return {
        "object_type": "CVE", "external_id": external_id, "title": external_id,
        "summary": summary,
        "body": None, "fields": fields,
        "source_url": _source_url(cve),
        "published_at": None, "provider_updated_at": None,
        "license_class": cve.get("license_class", LICENSE_CLASS),
        "state": "ACTIVE", "truncated": 1 if summary_cut else 0, "claims": claims,
    }


class SharedIntel:
    def assessment_bundle(self, claim_ids, schema_version=ASSESSMENT_BUNDLE_VERSION,
                          request_id=None):
        return assessment_bundle(self, claim_ids, schema_version)

    def __init__(self, path, fixture_dir=None, now=None, sleeper=None, read_only=False):
        self.path = Path(path)
        self.fixture_dir = Path(fixture_dir) if fixture_dir else Path(__file__).resolve().parent / "test_data" / "threadlinqs"
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._sleeper = sleeper or time.sleep
        if not read_only:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._restrict(self.path.parent, 0o700)
            self._initialise()

    @staticmethod
    def _restrict(path, mode):
        if os.name == "posix":
            os.chmod(path, mode)

    def _restrict_storage(self):
        self._restrict(self.path.parent, 0o700)
        for suffix in ("", "-wal", "-shm"):
            file = Path(str(self.path) + suffix)
            if file.exists():
                self._restrict(file, 0o600)

    def _initialise(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise RuntimeError("Unsupported shared intel schema version")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            self._restrict_storage()
            if version == 0:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    self._apply_schema(db)
                    db.execute("INSERT OR IGNORE INTO providers(id,name,endpoint,contract_version,protocol_version,live_enabled,updated_at) VALUES(?,?,?,?,?,?,?)",
                               (PROVIDER_ID, PROVIDER_NAME, DEFAULT_ENDPOINT, CONTRACT_VERSION,
                                None, 0, self.now()))
                    self._seed_origin(db, self.now())
                    db.execute("PRAGMA user_version=1")
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
            else:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    self._apply_schema(db)
                    db.execute("INSERT OR IGNORE INTO providers(id,name,endpoint,contract_version,protocol_version,live_enabled,updated_at) VALUES(?,?,?,?,?,?,?)",
                               (PROVIDER_ID, PROVIDER_NAME, DEFAULT_ENDPOINT, CONTRACT_VERSION,
                                None, 0, self.now()))
                    self._seed_origin(db, self.now())
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
        finally:
            db.close()

    @staticmethod
    def _apply_schema(db):
        for statement in SCHEMA:
            db.execute(statement)

    @staticmethod
    def _seed_origin(db, now):
        db.execute("INSERT OR IGNORE INTO evidence_origins(id,origin_key,origin_kind,label,"
                   "created_at,created_by) VALUES(?,?,?,?,?,?)",
                   (str(uuid4()), PROVIDER_ORIGIN_KEY, "PROVIDER", PROVIDER_NAME, now, "system"))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            self._restrict_storage()
            with db:
                yield db
        finally:
            db.close()

    def now(self):
        return self._now().isoformat()

    def _audit(self, db, actor, action, decision, entity_type, entity_id=None,
               import_run_id=None, request_id=None, detail_code=None):
        db.execute("INSERT INTO shared_audit(id,actor_id,action,decision,entity_type,entity_id,import_run_id,request_id,timestamp,detail_code) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (str(uuid4()), actor, action, decision, entity_type, entity_id,
                    import_run_id, request_id or str(uuid4()), self.now(), detail_code))

    # -- provider configuration --------------------------------------------

    def live_enabled(self):
        with self.connect() as db:
            row = db.execute("SELECT live_enabled FROM providers WHERE id=?", (PROVIDER_ID,)).fetchone()
            return bool(row and row[0])

    def set_live_enabled(self, enabled):
        with self.connect() as db:
            db.execute("UPDATE providers SET live_enabled=?, updated_at=? WHERE id=?",
                       (1 if enabled else 0, self.now(), PROVIDER_ID))

    def provider(self):
        with self.connect() as db:
            row = db.execute("SELECT * FROM providers WHERE id=?", (PROVIDER_ID,)).fetchone()
            return dict(row) if row else None

    # -- validation --------------------------------------------------------

    @staticmethod
    def validate_selection(mode, selection):
        if mode not in ("FIXTURE", "LIVE"):
            raise SharedIntelError(422, "Invalid import mode", "VALIDATION")
        if not isinstance(selection, dict):
            raise SharedIntelError(422, "Invalid selection", "VALIDATION")
        unknown = set(selection) - {"fixture", "threat_ids", "query"}
        if unknown:
            raise SharedIntelError(422, "Unknown selection keys", "VALIDATION")
        selected = [key for key in ("fixture", "threat_ids", "query") if selection.get(key) is not None]
        if len(selected) != 1:
            raise SharedIntelError(422, "Select exactly one import source", "VALIDATION")
        key = selected[0]
        if key == "fixture":
            if mode != "FIXTURE":
                raise SharedIntelError(422, "Fixture selection requires fixture mode", "VALIDATION")
            value = selection[key]
            if not isinstance(value, str) or not FIXTURE_NAME.fullmatch(value):
                raise SharedIntelError(422, "Invalid fixture name", "VALIDATION")
            return {"fixture": value}
        if key == "threat_ids":
            value = selection[key]
            if not isinstance(value, list) or not 1 <= len(value) <= 16:
                raise SharedIntelError(422, "Select 1 to 16 threat ids", "VALIDATION")
            ids = []
            for item in value:
                if not isinstance(item, str) or not THREAT_ID.fullmatch(item.strip()):
                    raise SharedIntelError(422, "Invalid threat id", "VALIDATION")
                ids.append(item.strip().upper())
            if len(ids) != len(set(ids)):
                raise SharedIntelError(422, "Duplicate threat ids", "VALIDATION")
            return {"threat_ids": ids}
        value = selection[key]
        if not isinstance(value, dict):
            raise SharedIntelError(422, "Invalid query", "VALIDATION")
        unknown = set(value) - QUERY_FILTERS
        if unknown:
            raise SharedIntelError(422, "Unknown query filters", "VALIDATION")
        filters = dict(value)
        limit = filters.pop("limit", 10)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10:
            raise SharedIntelError(422, "Query limit must be 1 to 10", "VALIDATION")
        if not filters:
            raise SharedIntelError(422, "Query filters are required", "VALIDATION")
        if filters.get("mode", "keyword") != "keyword":
            raise SharedIntelError(422, "Only keyword search is allowed", "VALIDATION")
        filters["limit"] = limit
        for name in ("q", "category", "actor", "nation", "malware", "tool", "campaign",
                     "cve", "technique", "sector", "region", "product", "tag", "status",
                     "motivation", "os", "cursor"):
            item = filters.get(name)
            if item is not None and (not isinstance(item, str) or
                                     not 1 <= len(item.strip()) <= 500):
                raise SharedIntelError(422, "Invalid query filter", "VALIDATION")
        severity = filters.get("severity")
        if severity is not None and severity not in ("critical", "high", "medium", "low"):
            raise SharedIntelError(422, "Invalid severity filter", "VALIDATION")
        for name in ("since", "until"):
            item = filters.get(name)
            if item is not None and (not isinstance(item, str) or
                                     not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item)):
                raise SharedIntelError(422, "Invalid date filter", "VALIDATION")
        return {"query": filters}

    @staticmethod
    def validate_limits(max_calls, max_records):
        for value, label, maximum in ((max_calls, "max_calls", 20), (max_records, "max_records", 200)):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
                raise SharedIntelError(422, "Invalid " + label, "VALIDATION")
        return max_calls, max_records

    # -- import ------------------------------------------------------------

    def import_run(self, actor, mode, selection, max_calls=20, max_records=200,
                   request_id=None, client=None, api_key=None):
        max_calls, max_records = self.validate_limits(max_calls, max_records)
        selection = self.validate_selection(mode, selection)
        request_id = request_id or str(uuid4())
        fixture = None
        if mode == "FIXTURE":
            if "fixture" not in selection:
                raise SharedIntelError(422, "Fixture selection required", "VALIDATION")
            fixture = load_fixture(self.fixture_dir, selection["fixture"])
            run_selection = {"fixture": selection["fixture"], "effective": fixture["selection"]}
            self.validate_selection("FIXTURE", fixture["selection"])
        else:
            run_selection = selection
            if not self.live_enabled():
                raise SharedIntelError(409, "LIVE_IMPORT_DISABLED", "LIVE_IMPORT_DISABLED")
            if api_key is None:
                api_key = os.environ.get("THREADLINQS_API_KEY")
            if not api_key:
                raise SharedIntelError(503, "PROVIDER_CREDENTIAL_MISSING",
                                       "PROVIDER_CREDENTIAL_MISSING")
        run_id = str(uuid4())
        started = self.now()
        stale_before = (self._now() - timedelta(minutes=RUN_STALE_MINUTES)).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE import_runs SET finished_at=?, status='FAILED', error_code='RUN_ABANDONED', "
                       "error_message='Import run abandoned' "
                       "WHERE provider_id=? AND status='RUNNING' AND started_at < ?",
                       (started, PROVIDER_ID, stale_before))
            inserted = db.execute(
                "INSERT INTO import_runs(id,provider_id,mode,requested_by,requested_at,started_at,status,selection_json,max_calls,max_records,request_id) "
                "SELECT ?,?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS "
                "(SELECT 1 FROM import_runs WHERE provider_id=? AND status='RUNNING')",
                (run_id, PROVIDER_ID, mode, actor, started, started, "RUNNING",
                 json.dumps(run_selection, sort_keys=True), max_calls, max_records, request_id,
                 PROVIDER_ID))
            if inserted.rowcount != 1:
                raise SharedIntelError(409, "RUN_ALREADY_RUNNING", "RUN_ALREADY_RUNNING")
            self._audit(db, actor, "intel.import", "allow", "import_run", run_id, run_id, request_id)
        counts = {"calls": 0, "seen": 0, "accepted": 0, "rejected": 0, "unchanged": 0, "locked": 0}
        status = "SUCCEEDED"
        error_code = None
        error_message = None
        retry_after_at = None
        freshness = {}
        spend = {}
        partial = False
        run_error = {"code": None, "message": None}
        active_client = client
        try:
            if active_client is None:
                if mode == "FIXTURE":
                    active_client = ThreadlinqsClient(DEFAULT_ENDPOINT, None,
                                                      transport=FixtureTransport(fixture),
                                                      sleeper=self._sleeper, clock=self._now,
                                                      max_calls=max_calls)
                else:
                    active_client = ThreadlinqsClient(DEFAULT_ENDPOINT, api_key,
                                                      sleeper=self._sleeper, clock=self._now,
                                                      max_calls=max_calls)
            contract = active_client.initialize()
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE providers SET protocol_version=?, updated_at=? WHERE id=?",
                           (contract.protocol_version, self.now(), PROVIDER_ID))
            if mode == "LIVE":
                counts["calls"] += 1
                account = active_client.call_tool("account", {})
                self._record_usage(account.structured)
                self._check_account(account.structured, self._planned_calls(selection))
                spend.update(self._spend_snapshot(account.structured))
            effective = fixture["selection"] if mode == "FIXTURE" else selection
            effective = self.validate_selection("FIXTURE" if mode == "FIXTURE" else "LIVE", effective)
            if "threat_ids" in effective:
                partial = self._import_threat_ids(active_client, run_id, counts, max_calls,
                                                  max_records, effective["threat_ids"], actor,
                                                  run_error, freshness, spend)
            else:
                partial = self._import_query(active_client, run_id, counts, max_calls,
                                             max_records, effective["query"], freshness,
                                             actor, run_error, spend)
            if counts["accepted"] + counts["rejected"] == 0:
                status = "SUCCEEDED"
            elif partial:
                status = "PARTIAL"
            else:
                status = "SUCCEEDED"
        except ThreadlinqsError as error:
            run_error["code"] = error.code
            run_error["message"] = (error.message or "")[:500]
            error_code = error.code
            error_message = (error.message or "")[:500]
            retry_after_at = _iso_or_none(error.reset_at)
            if error.code == "NOT_FOUND":
                status = "PARTIAL"
            elif error.code.startswith("REFUSED_"):
                status = "REFUSED" if counts["accepted"] == 0 else "PARTIAL"
            elif error.code in ("RATE_LIMITED", "TRANSIENT_ERROR", "UPSTREAM_OVERLOADED",
                                "TRANSPORT_ERROR"):
                status = "PARTIAL" if counts["accepted"] > 0 else "FAILED"
            else:
                status = "PARTIAL" if counts["accepted"] > 0 else "FAILED"
        except SharedIntelError as error:
            run_error["code"] = error.reason or "FAILED"
            run_error["message"] = error.detail[:500]
            error_code = run_error["code"]
            error_message = run_error["message"]
            status = "PARTIAL" if counts["accepted"] > 0 else "FAILED"
        except Exception as error:  # pragma: no cover - defensive boundary
            logger.error("Import failed type=%s run=%s", type(error).__name__, run_id)
            run_error["code"] = "FAILED"
            run_error["message"] = "Unexpected importer failure"
            error_code = "FAILED"
            error_message = "Unexpected importer failure"
            status = "PARTIAL" if counts["accepted"] > 0 else "FAILED"
        finally:
            if run_error["code"]:
                error_code, error_message = run_error["code"], run_error["message"]
            if error_code == "PARTIAL_METADATA":
                status = "PARTIAL"
            if status == "SUCCEEDED" and partial:
                status = "PARTIAL"
            if status == "SUCCEEDED" and counts["accepted"] == 0 and counts["rejected"] > 0:
                status = "PARTIAL"
            spent = getattr(active_client, "calls_made", None)
            if isinstance(spent, int):
                counts["calls"] = spent
            spend_json, _ = _bounded_json(spend, METADATA_JSON_LIMIT)
            freshness_json, _ = _bounded_json(freshness, METADATA_JSON_LIMIT)
            finished = self.now()
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE import_runs SET finished_at=?, status=?, calls_made=?, records_seen=?, "
                           "records_accepted=?, records_rejected=?, records_unchanged=?, records_locked=?, "
                           "bytes_received=?, spend_json=?, freshness_json=?, error_code=?, error_message=?, "
                           "retry_after_at=? WHERE id=?",
                           (finished, status, counts["calls"], counts["seen"], counts["accepted"],
                            counts["rejected"], counts["unchanged"], counts["locked"],
                            getattr(active_client, "bytes_received", 0), spend_json,
                            freshness_json, error_code, error_message,
                            retry_after_at, run_id))
        return self.get_run(actor, run_id, request_id)

    def _record_usage(self, structured):
        usage = structured.get("usage") if isinstance(structured.get("usage"), dict) else {}
        creds = structured.get("creds") if isinstance(structured.get("creds"), dict) else {}
        start = str(self._now().date()) + "T00:00:00+00:00"
        end = usage.get("reset_at") if isinstance(usage.get("reset_at"), str) else start
        calls = usage.get("calls_today") if isinstance(usage.get("calls_today"), int) else 0
        spent = creds.get("spent") if isinstance(creds.get("spent"), int) else 0
        with self.connect() as db:
            db.execute("INSERT INTO provider_usage(provider_id,window_start,window_end,calls,credits_spent,updated_at) "
                       "VALUES(?,?,?,?,?,?) ON CONFLICT(provider_id,window_start) DO UPDATE SET "
                       "window_end=excluded.window_end, calls=excluded.calls, credits_spent=excluded.credits_spent, "
                       "updated_at=excluded.updated_at",
                       (PROVIDER_ID, start, end, calls, spent, self.now()))

    @staticmethod
    def _planned_calls(selection):
        if "threat_ids" in selection:
            return 1 + len(selection["threat_ids"])
        return 2 + selection.get("query", {}).get("limit", 10)

    @staticmethod
    def _check_account(structured, planned_calls=0):
        plan = structured.get("plan") if isinstance(structured.get("plan"), dict) else {}
        tier = str(plan.get("tier") or plan.get("name") or "").strip().lower()
        if tier not in ("purple", "gold"):
            raise ThreadlinqsError("REFUSED_TIER", "Purple or Gold plan required")
        usage = structured.get("usage") if isinstance(structured.get("usage"), dict) else {}
        remaining = usage.get("remaining")
        reset_at = usage.get("reset_at") if isinstance(usage.get("reset_at"), str) else None
        if (isinstance(remaining, int) and not isinstance(remaining, bool) and
                (remaining <= 0 or remaining < planned_calls)):
            raise ThreadlinqsError("REFUSED_BUDGET", "Daily API cap is below the planned calls",
                                   reset_at=reset_at)
        creds = structured.get("creds") if isinstance(structured.get("creds"), dict) else {}
        balance = creds.get("balance")
        if isinstance(balance, (int, float)) and not isinstance(balance, bool) and balance <= 0:
            raise ThreadlinqsError("REFUSED_BUDGET", "TL Creds balance is empty", reset_at=reset_at)

    @staticmethod
    def _spend_snapshot(structured):
        usage = structured.get("usage") if isinstance(structured.get("usage"), dict) else {}
        creds = structured.get("creds") if isinstance(structured.get("creds"), dict) else {}
        snapshot = {}
        for key in ("calls_today", "remaining", "reset_at"):
            if usage.get(key) is not None:
                snapshot[key] = usage[key]
        if creds.get("balance") is not None:
            snapshot["credits_balance"] = creds["balance"]
        return {"account": snapshot} if snapshot else {}

    def _record_spend(self, spend, meta):
        items = meta.get("spend") if isinstance(meta, dict) else None
        if not isinstance(items, list) or not items:
            return
        spend.setdefault("calls", []).extend(items[:20])
        calls = 0
        credits = 0
        for item in items[:20]:
            if not isinstance(item, dict):
                continue
            count = item.get("calls", 1)
            if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                calls += count
            amount = item.get("credits", item.get("credits_spent", item.get("cost")))
            if isinstance(amount, int) and not isinstance(amount, bool) and amount > 0:
                credits += amount
        if not calls and not credits:
            return
        start = str(self._now().date()) + "T00:00:00+00:00"
        with self.connect() as db:
            db.execute("INSERT INTO provider_usage(provider_id,window_start,window_end,calls,credits_spent,updated_at) "
                       "VALUES(?,?,?,?,?,?) ON CONFLICT(provider_id,window_start) DO UPDATE SET "
                       "calls=provider_usage.calls+excluded.calls, "
                       "credits_spent=provider_usage.credits_spent+excluded.credits_spent, "
                       "updated_at=excluded.updated_at",
                       (PROVIDER_ID, start, start, calls, credits, self.now()))

    def _import_threat_ids(self, client, run_id, counts, max_calls, max_records, threat_ids,
                           actor, run_error, freshness, spend):
        partial = False
        for threat_id in threat_ids:
            if counts["calls"] >= max_calls:
                return self._stop_limit(run_id, run_error, "MAX_CALLS", "Tool call limit reached")
            if counts["accepted"] >= max_records:
                return self._stop_limit(run_id, run_error, "MAX_RECORDS", "Record limit reached")
            counts["calls"] += 1
            try:
                result = client.call_tool("get_threat", {"id": threat_id,
                                                         "sections": ["overview", "description",
                                                                      "attribution", "techniques", "iocs"]})
            except ThreadlinqsError as error:
                if error.code == "NOT_FOUND":
                    counts["seen"] += 1
                    counts["rejected"] += 1
                    self._reject_item(run_id, threat_id, "THREAT", "NOT_FOUND", "Provider did not find the id")
                    partial = True
                    continue
                raise
            counts["seen"] += 1
            try:
                draft, meta = map_threat(result.structured, threat_id)
            except MappingError as error:
                counts["rejected"] += 1
                self._reject_item(run_id, threat_id, "THREAT", error.reason, error.detail)
                partial = True
                if error.reason in ("SCHEMA_MISMATCH", "NORMALIZATION_FAILED", "TECHNIQUE_INVALID"):
                    raise SharedIntelError(422, error.detail, error.reason) from error
                continue
            freshness.update(meta)
            self._record_spend(spend, meta)
            outcome = self.store_draft(actor, run_id, draft, meta, "get_threat")
            self._count_outcome(counts, outcome)
            if draft["truncated"] or meta["partial"] or meta["truncated"]:
                partial = True
                self._set_run_error(run_id, run_error, "PARTIAL_METADATA",
                                    "Provider reported truncated or partial content", meta)
        return partial

    def _import_query(self, client, run_id, counts, max_calls, max_records, query, freshness,
                      actor, run_error, spend):
        if counts["calls"] >= max_calls:
            return self._stop_limit(run_id, run_error, "MAX_CALLS", "Tool call limit reached")
        counts["calls"] += 1
        result = client.call_tool("search_threats", query)
        try:
            meta = _meta(result.structured)
        except MappingError as error:
            raise SharedIntelError(422, error.detail, error.reason) from error
        freshness.update(meta)
        self._record_spend(spend, meta)
        rows = result.structured.get("threats")
        if not isinstance(rows, list):
            raise SharedIntelError(422, "Provider search result is malformed", "SCHEMA_MISMATCH")
        counts["seen"] += len(rows)
        page = result.structured.get("page") if isinstance(result.structured.get("page"), dict) else {}
        threat_ids = []
        for row in rows[:10]:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                raise SharedIntelError(422, "Provider search row is malformed", "SCHEMA_MISMATCH")
            try:
                threat_ids.append(identity_for("THREAT", row["id"]))
            except ValueError as error:
                raise SharedIntelError(422, "Provider search row id is invalid",
                                       "NORMALIZATION_FAILED") from error
        partial = self._import_threat_ids(client, run_id, counts, max_calls, max_records, threat_ids,
                                         actor, run_error, freshness, spend)
        if meta["truncated"] or meta["partial"] or page.get("has_more") is True:
            self._set_run_error(run_id, run_error, "PARTIAL_METADATA",
                                "Provider reported truncated, partial or paged search content", meta)
            return True
        return partial

    @staticmethod
    def _stop_limit(run_id, run_error, code, message):
        run_error["code"] = code
        run_error["message"] = message
        return True

    @staticmethod
    def _set_run_error(run_id, run_error, code, message, meta):
        run_error["code"] = code
        run_error["message"] = message

    @staticmethod
    def _count_outcome(counts, outcome):
        kind = outcome["outcome"]
        if kind in ("CREATED", "UPDATED"):
            counts["accepted"] += 1
        elif kind == "UNCHANGED":
            counts["unchanged"] += 1
            counts["accepted"] += 1
        elif kind == "LOCKED":
            counts["locked"] += 1
            counts["accepted"] += 1
        elif kind == "TOMBSTONED":
            counts["rejected"] += 1

    def _reject_item(self, run_id, external_id, object_type, reason, detail):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO import_items(id,import_run_id,external_id,object_type,outcome,reason_code,detail) "
                       "VALUES(?,?,?,?,?,?,?)",
                       (str(uuid4()), run_id, external_id, object_type, "REJECTED", reason,
                        (detail or "")[:500]))

    # -- draft storage / dedup ---------------------------------------------

    def store_draft(self, actor, run_id, draft, meta, tool_name):
        object_type = draft.get("object_type")
        if object_type not in OBJECT_TYPES:
            raise SharedIntelError(422, "Unsupported object type", "OBJECT_TYPE_UNSUPPORTED")
        license_class = draft.get("license_class") or LICENSE_CLASS
        if license_class != LICENSE_CLASS:
            raise SharedIntelError(422, "Unknown licence class", "LICENSE_UNKNOWN")
        source_url = draft.get("source_url")
        if source_url is not None:
            if not isinstance(source_url, str):
                raise SharedIntelError(422, "Invalid source URL", "SOURCE_URL_INVALID")
            try:
                parts = urlsplit(source_url)
            except ValueError as error:
                raise SharedIntelError(422, "Invalid source URL", "SOURCE_URL_INVALID") from error
            if parts.scheme != "https":
                raise SharedIntelError(422, "Source URL must be https", "SOURCE_URL_NOT_HTTPS")
            if parts.hostname != PINNED_HOST:
                raise SharedIntelError(422, "Source URL is not a provider page", "SOURCE_URL_FOREIGN")
        try:
            external_id = identity_for(object_type, draft.get("external_id"))
        except ValueError as error:
            raise SharedIntelError(422, "Identity cannot be normalized", "NORMALIZATION_FAILED") from error
        title = draft.get("title") if isinstance(draft.get("title"), str) else ""
        summary = draft.get("summary") if isinstance(draft.get("summary"), str) else ""
        body = draft.get("body") if isinstance(draft.get("body"), str) else None
        if len(title) > TITLE_LIMIT or len(summary) > SUMMARY_LIMIT or (body and len(body) > BODY_LIMIT):
            raise SharedIntelError(422, "Bounded text exceeded", "TRUNCATION_INVALID")
        fields = draft.get("fields") if isinstance(draft.get("fields"), dict) else {}
        fields, fields_cut = _bounded_fields(fields)
        claims = self._validate_claims(object_type, external_id, draft.get("claims") or [])
        state = draft.get("state", "ACTIVE")
        if state not in ("ACTIVE", "LOCKED"):
            raise SharedIntelError(422, "Invalid evidence state", "STATE_INVALID")
        if state == "LOCKED":
            claims = []
        meta = meta or {}
        freshness = {key: meta.get(key) for key in ("freshness", "truncated", "partial", "notes")}
        freshness_json, freshness_cut = _bounded_json(freshness, METADATA_JSON_LIMIT)
        truncated = 1 if (draft.get("truncated") or fields_cut or freshness_cut) else 0
        attribution = PROVIDER_NAME + "; " + (source_url or external_id)
        payload = {
            "object_type": object_type, "external_id": external_id, "title": title,
            "summary": summary, "body": body, "fields": fields, "source_url": source_url,
            "published_at": draft.get("published_at"),
            "provider_updated_at": draft.get("provider_updated_at"),
            "license_class": license_class, "state": state,
            "truncated": truncated, "claims": claims,
        }
        digest = content_hash(payload)
        fields_json = json.dumps(fields, sort_keys=True)
        now = self.now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("SELECT id FROM import_runs WHERE id=?", (run_id,)).fetchone()
            if run is None:
                raise SharedIntelError(404, "Import run not found", "NOT_FOUND")
            tombstone = db.execute(
                "SELECT 1 FROM evidence_records WHERE provider_id=? AND object_type=? AND external_id=? "
                "AND state='TOMBSTONED' LIMIT 1",
                (PROVIDER_ID, object_type, external_id)).fetchone()
            if tombstone:
                self._insert_item(db, run_id, external_id, object_type, "TOMBSTONED", "TOMBSTONED",
                                  "Identity was tombstoned")
                db.commit()
                return {"evidence_id": None, "outcome": "TOMBSTONED", "reason_code": "TOMBSTONED"}
            current = db.execute(
                "SELECT * FROM evidence_records WHERE provider_id=? AND object_type=? AND external_id=? "
                "AND is_current=1", (PROVIDER_ID, object_type, external_id)).fetchone()
            if current is not None and current["content_hash"] == digest:
                db.execute("UPDATE evidence_records SET retrieved_at=?, as_of=?, freshness_json=? WHERE id=?",
                           (now, meta.get("as_of"), freshness_json, current["id"]))
                self._insert_item(db, run_id, external_id, object_type, "UNCHANGED", None, None)
                db.commit()
                return {"evidence_id": current["id"], "outcome": "UNCHANGED", "reason_code": None}
            version = 1
            supersedes = None
            if current is not None:
                version = current["version"] + 1
                supersedes = current["id"]
                db.execute("UPDATE evidence_records SET is_current=0 WHERE id=?", (current["id"],))
            evidence_id = str(uuid4())
            db.execute(
                "INSERT INTO evidence_records(id,provider_id,tool_name,object_type,external_id,version,is_current,"
                "content_hash,title,summary,body,fields_json,source_url,attribution,published_at,"
                "provider_updated_at,retrieved_at,as_of,freshness_json,license_class,retention_until,"
                "truncated,trust_level,state,import_run_id,supersedes_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (evidence_id, PROVIDER_ID, tool_name, object_type, external_id, version, 1,
                 digest, title, summary, body, fields_json, source_url,
                 attribution, draft.get("published_at"), draft.get("provider_updated_at"), now,
                 meta.get("as_of"), freshness_json, license_class, None,
                 truncated, TRUST_LEVEL, state, run_id, supersedes, now))
            for claim in claims:
                db.execute("INSERT OR IGNORE INTO evidence_claims(id,evidence_id,subject_type,subject_value,"
                           "predicate,object_type,object_value,provider_basis,extraction_method,"
                           "review_state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid4()), evidence_id, claim["subject_type"], claim["subject_value"],
                            claim["predicate"], claim["object_type"], claim["object_value"],
                            claim.get("provider_basis"), "ADAPTER_DIRECT", "PROPOSED", now))
            outcome = "UPDATED" if current is not None else ("LOCKED" if state == "LOCKED" else "CREATED")
            self._insert_item(db, run_id, external_id, object_type, outcome, None, None)
            return {"evidence_id": evidence_id, "outcome": outcome, "reason_code": None}

    @staticmethod
    def _insert_item(db, run_id, external_id, object_type, outcome, reason_code, detail):
        db.execute("INSERT OR IGNORE INTO import_items(id,import_run_id,external_id,object_type,outcome,reason_code,detail) "
                   "VALUES(?,?,?,?,?,?,?)",
                   (str(uuid4()), run_id, external_id, object_type, outcome, reason_code, detail))

    @staticmethod
    def _validate_claims(object_type, external_id, claims):
        if not isinstance(claims, list):
            raise SharedIntelError(422, "Invalid claims", "CLAIM_INVALID")
        seen = set()
        result = []
        for claim in claims:
            if not isinstance(claim, dict):
                raise SharedIntelError(422, "Invalid claim", "CLAIM_INVALID")
            normalized = {
                "subject_type": claim.get("subject_type"),
                "subject_value": claim.get("subject_value"),
                "predicate": claim.get("predicate"),
                "object_type": claim.get("object_type"),
                "object_value": claim.get("object_value"),
                "provider_basis": claim.get("provider_basis"),
            }
            if (normalized["subject_type"] not in OBJECT_TYPES or
                    normalized["predicate"] not in CLAIM_PREDICATES or
                    normalized["object_type"] not in CLAIM_OBJECT_TYPES or
                    not isinstance(normalized["subject_value"], str) or
                    not isinstance(normalized["object_value"], str) or
                    not normalized["subject_value"] or not normalized["object_value"]):
                raise SharedIntelError(422, "Invalid claim shape", "CLAIM_INVALID")
            if normalized["predicate"] == "attributed_to":
                raise SharedIntelError(422, "Feed labels are not attributions", "CLAIM_INVALID")
            if normalized["object_type"] == "TECHNIQUE" and not TECHNIQUE_ID.fullmatch(
                    normalized["object_value"]):
                raise SharedIntelError(422, "Invalid technique id", "TECHNIQUE_INVALID")
            if normalized["subject_value"] != external_id and normalized["subject_type"] == object_type:
                normalized["subject_value"] = external_id
            if normalized["provider_basis"] is not None and not isinstance(
                    normalized["provider_basis"], str):
                raise SharedIntelError(422, "Invalid provider basis", "CLAIM_INVALID")
            key = tuple(normalized[name] for name in (
                "subject_type", "subject_value", "predicate", "object_type", "object_value"))
            if key in seen:
                continue
            seen.add(key)
            result.append(normalized)
        return result

    # -- reads -------------------------------------------------------------

    @staticmethod
    def _uuid(value):
        if not isinstance(value, str):
            return None
        try:
            return str(UUID(value))
        except (AttributeError, TypeError, ValueError):
            return None

    def _run_dict(self, row, items=None):
        result = dict(row)
        result.pop("error_message", None)
        result["selection"] = json.loads(result.pop("selection_json") or "{}")
        result["spend"] = json.loads(result.pop("spend_json") or "{}")
        result["freshness"] = json.loads(result.pop("freshness_json") or "{}")
        if items is not None:
            result["items"] = items
        return result

    def list_runs(self, actor, limit=50, offset=0, request_id=None):
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        with self.connect() as db:
            total = db.execute("SELECT COUNT(*) FROM import_runs").fetchone()[0]
            rows = db.execute("SELECT * FROM import_runs ORDER BY started_at DESC, id LIMIT ? OFFSET ?",
                              (limit, offset)).fetchall()
            return {"items": [self._run_dict(row) for row in rows], "total": total,
                    "limit": limit, "offset": offset}

    def get_run(self, actor, run_id, request_id=None):
        canonical = self._uuid(run_id)
        if canonical is None:
            raise SharedIntelError(404, "Import run not found", "NOT_FOUND")
        with self.connect() as db:
            row = db.execute("SELECT * FROM import_runs WHERE id=?", (canonical,)).fetchone()
            if row is None:
                raise SharedIntelError(404, "Import run not found", "NOT_FOUND")
            items = [dict(item) for item in db.execute(
                "SELECT id,external_id,object_type,outcome,reason_code FROM import_items "
                "WHERE import_run_id=? ORDER BY rowid", (canonical,))]
            return self._run_dict(row, items)

    @staticmethod
    def _evidence_dict(row, claims=None, include_text=True):
        result = dict(row)
        result["fields"] = json.loads(result.pop("fields_json") or "{}")
        result["freshness"] = json.loads(result.pop("freshness_json") or "{}")
        result["truncated"] = bool(result["truncated"])
        result["is_current"] = bool(result["is_current"])
        if not include_text:
            result.pop("body", None)
            result.pop("summary", None)
        if claims is not None:
            result["claims"] = claims
        return result

    def list_evidence(self, actor, object_type=None, q=None, limit=50, offset=0, request_id=None):
        if object_type is not None and object_type not in OBJECT_TYPES:
            raise SharedIntelError(422, "Invalid evidence type", "VALIDATION")
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        clauses = ["provider_id=?", "is_current=1", "state IN ('ACTIVE','LOCKED')"]
        params = [PROVIDER_ID]
        if object_type:
            clauses.append("object_type=?")
            params.append(object_type)
        if q:
            clauses.append("(title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')")
            escaped = str(q).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.extend(["%" + escaped + "%", "%" + escaped + "%"])
        where = " WHERE " + " AND ".join(clauses)
        with self.connect() as db:
            total = db.execute("SELECT COUNT(*) FROM evidence_records" + where, params).fetchone()[0]
            rows = db.execute("SELECT * FROM evidence_records" + where +
                              " ORDER BY retrieved_at DESC, id LIMIT ? OFFSET ?",
                              params + [limit, offset]).fetchall()
            return {"items": [self._evidence_dict(row, include_text=False) for row in rows],
                    "total": total, "limit": limit, "offset": offset}

    def get_evidence(self, actor, evidence_id, request_id=None):
        canonical = self._uuid(evidence_id)
        if canonical is None:
            raise SharedIntelError(404, "Evidence record not found", "NOT_FOUND")
        with self.connect() as db:
            row = db.execute("SELECT * FROM evidence_records WHERE id=? AND provider_id=?",
                             (canonical, PROVIDER_ID)).fetchone()
            if row is None:
                raise SharedIntelError(404, "Evidence record not found", "NOT_FOUND")
            claims = []
            if row["state"] != "TOMBSTONED":
                claims = [dict(claim) for claim in db.execute(
                    "SELECT id,subject_type,subject_value,predicate,object_type,object_value,"
                    "provider_basis,extraction_method,review_state,created_at FROM evidence_claims "
                    "WHERE evidence_id=? ORDER BY rowid", (canonical,))]
            return self._evidence_dict(row, claims)

    def evidence_provenance(self, evidence_id):
        """Bounded provenance for customer relevance; no audit and no provider text."""
        canonical = self._uuid(evidence_id)
        if canonical is None:
            return None
        try:
            with self.connect() as db:
                row = db.execute(
                    "SELECT id,provider_id,tool_name,object_type,external_id,version,title,state,"
                    "content_hash,as_of,retrieved_at,freshness_json,source_url,license_class,"
                    "attribution,truncated,supersedes_id FROM evidence_records "
                    "WHERE id=? AND provider_id=? AND state!='TOMBSTONED'",
                    (canonical, PROVIDER_ID)).fetchone()
        except (sqlite3.Error, OSError) as error:
            raise RuntimeError("Shared evidence storage unavailable") from error
        if row is None:
            return None
        record = dict(row)
        try:
            record["freshness"] = json.loads(record.pop("freshness_json") or "{}")
        except ValueError as error:
            raise RuntimeError("Shared evidence storage unavailable") from error
        record["truncated"] = bool(record["truncated"])
        return record

    def list_evidence_versions(self, actor, evidence_id, request_id=None):
        canonical = self._uuid(evidence_id)
        if canonical is None:
            raise SharedIntelError(404, "Evidence record not found", "NOT_FOUND")
        with self.connect() as db:
            row = db.execute(
                "SELECT provider_id, object_type, external_id FROM evidence_records "
                "WHERE id=? AND provider_id=?", (canonical, PROVIDER_ID)).fetchone()
            if row is None:
                raise SharedIntelError(404, "Evidence record not found", "NOT_FOUND")
            rows = db.execute(
                "SELECT id, version, is_current, state, content_hash, retrieved_at, as_of, "
                "truncated, supersedes_id, import_run_id, created_at FROM evidence_records "
                "WHERE provider_id=? AND object_type=? AND external_id=? ORDER BY version DESC",
                (row["provider_id"], row["object_type"], row["external_id"])).fetchall()
            items = []
            for item in rows:
                record = dict(item)
                record["is_current"] = bool(record["is_current"])
                record["truncated"] = bool(record["truncated"])
                items.append(record)
            return {"items": items, "total": len(items)}

    def tombstone(self, actor, evidence_id, request_id=None):
        canonical = self._uuid(evidence_id)
        if canonical is None:
            raise SharedIntelError(404, "Evidence record not found", "NOT_FOUND")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM evidence_records WHERE id=? AND provider_id=?",
                             (canonical, PROVIDER_ID)).fetchone()
            if row is None:
                raise SharedIntelError(404, "Evidence record not found", "NOT_FOUND")
            identity = (row["provider_id"], row["object_type"], row["external_id"])
            already = db.execute(
                "SELECT 1 FROM evidence_records WHERE provider_id=? AND object_type=? AND external_id=? "
                "AND state='TOMBSTONED' LIMIT 1", identity).fetchone()
            if not already:
                now = self.now()
                db.execute("UPDATE evidence_records SET title='', summary='', body=NULL, fields_json='{}', "
                           "state='TOMBSTONED', deleted_at=?, deleted_by=? "
                           "WHERE provider_id=? AND object_type=? AND external_id=?",
                           (now, actor, *identity))
                db.execute("DELETE FROM evidence_claims WHERE evidence_id IN "
                           "(SELECT id FROM evidence_records WHERE provider_id=? AND object_type=? "
                           "AND external_id=?)", identity)
                self._audit(db, actor, "intel.evidence.tombstone", "allow", "evidence_record",
                            canonical, None, request_id, "TOMBSTONED")
            current = db.execute(
                "SELECT * FROM evidence_records WHERE provider_id=? AND object_type=? AND external_id=? "
                "AND is_current=1", identity).fetchone()
            return {"id": current["id"] if current else canonical,
                    "external_id": identity[2], "object_type": identity[1],
                    "state": "TOMBSTONED", "deleted_at": current["deleted_at"] if current else None}

    def audit_events(self, actor, limit=100, offset=0, request_id=None):
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        with self.connect() as db:
            total = db.execute("SELECT COUNT(*) FROM shared_audit").fetchone()[0]
            rows = db.execute("SELECT * FROM shared_audit ORDER BY sequence DESC LIMIT ? OFFSET ?",
                              (limit, offset)).fetchall()
            return {"items": [dict(row) for row in rows], "total": total,
                    "limit": limit, "offset": offset}

    # -- M4 Admiralty assessments and review journal ------------------------

    def _origin_seed(self, db):
        row = db.execute("SELECT * FROM evidence_origins WHERE origin_key=?",
                         (PROVIDER_ORIGIN_KEY,)).fetchone()
        if row is None:
            raise SharedIntelError(503, "Seeded origin missing", "ORIGIN_SEED_MISSING")
        return row

    def _origin_row(self, db, origin_id):
        row = db.execute("SELECT * FROM evidence_origins WHERE id=?", (origin_id,)).fetchone()
        if row is None:
            raise SharedIntelError(503, "Seeded origin missing", "ORIGIN_SEED_MISSING")
        return row

    @staticmethod
    def _identity_dict(identity):
        return {"provider_id": identity[0], "object_type": identity[1],
                "external_id": identity[2]}

    @staticmethod
    def _identity_records(db, identity):
        return db.execute(
            "SELECT id,state,is_current,version FROM evidence_records "
            "WHERE provider_id=? AND object_type=? AND external_id=? ORDER BY version DESC",
            identity).fetchall()

    @staticmethod
    def _identity_assignments(db, identity):
        return db.execute(
            "SELECT * FROM evidence_origin_assignments "
            "WHERE provider_id=? AND object_type=? AND external_id=? ORDER BY sequence DESC",
            identity).fetchall()

    @staticmethod
    def _origin_payload(origin, review_state, assignment=None):
        payload = {
            "assignment_id": assignment["id"] if assignment is not None else None,
            "origin_id": origin["id"],
            "origin_key": origin["origin_key"],
            "origin_kind": origin["origin_kind"],
            "label": origin["label"],
            "review_state": review_state,
        }
        if assignment is not None:
            payload["created_at"] = assignment["created_at"]
            payload["created_by"] = assignment["created_by"]
        else:
            payload["created_at"] = origin["created_at"]
            payload["created_by"] = origin["created_by"]
        return payload

    def _counting_origin(self, db, identity):
        seed = self._origin_seed(db)
        for row in self._identity_assignments(db, identity):
            state = self._review_state(db, "assignment_id", row["id"])
            if state == "ACCEPTED":
                return self._origin_payload(self._origin_row(db, row["origin_id"]),
                                            state, row)
        return self._origin_payload(seed, "ACCEPTED")

    def _display_origin(self, db, identity):
        seed = self._origin_seed(db)
        rows = self._identity_assignments(db, identity)
        if not rows:
            return self._origin_payload(seed, "ACCEPTED")
        row = rows[0]
        return self._origin_payload(self._origin_row(db, row["origin_id"]),
                                    self._review_state(db, "assignment_id", row["id"]),
                                    row)

    def _assignment_payload(self, db, row):
        origin = self._origin_row(db, row["origin_id"])
        return {
            "id": row["id"], "sequence": row["sequence"],
            "provider_id": row["provider_id"], "object_type": row["object_type"],
            "external_id": row["external_id"], "origin_id": row["origin_id"],
            "origin_key": origin["origin_key"], "origin_kind": origin["origin_kind"],
            "label": origin["label"], "note": row["note"],
            "supersedes_id": row["supersedes_id"],
            "review_state": self._review_state(db, "assignment_id", row["id"]),
            "created_at": row["created_at"], "created_by": row["created_by"],
        }

    def _resolve_identity(self, db, evidence_id, write):
        canonical = self._uuid(evidence_id)
        if canonical is None:
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        record = db.execute("SELECT * FROM evidence_records WHERE id=? AND provider_id=?",
                            (canonical, PROVIDER_ID)).fetchone()
        if record is None or record["state"] == "TOMBSTONED":
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        identity = (record["provider_id"], record["object_type"], record["external_id"])
        records = self._identity_records(db, identity)
        if not any(item["state"] != "TOMBSTONED" for item in records):
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        if write and not any(item["state"] == "ACTIVE" and item["is_current"] == 1
                             for item in records):
            raise SharedIntelError(409, "Evidence identity is not active",
                                   "SUBJECT_NOT_CURRENT")
        return canonical, identity, record

    @staticmethod
    def _normalise_origin(data):
        key = data.get("origin_key")
        kind = data.get("origin_kind")
        label = data.get("label")
        note = data.get("note")
        supersedes = data.get("supersedes_id")
        if not isinstance(key, str):
            raise SharedIntelError(422, "Invalid origin key", "VALIDATION")
        key = key.strip().lower()
        if not ORIGIN_KEY_PATTERN.fullmatch(key):
            raise SharedIntelError(422, "Invalid origin key", "VALIDATION")
        if kind not in ORIGIN_KINDS:
            raise SharedIntelError(422, "Invalid origin kind", "VALIDATION")
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 300:
            raise SharedIntelError(422, "Invalid origin label", "VALIDATION")
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 1000:
            raise SharedIntelError(422, "Invalid origin note", "VALIDATION")
        if supersedes is not None and not isinstance(supersedes, str):
            raise SharedIntelError(422, "Invalid supersedes id", "VALIDATION")
        return key, kind, label.strip(), note.strip(), supersedes

    def create_origin_assignment(self, actor, evidence_id, data, request_id=None):
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                canonical, identity, _ = self._resolve_identity(db, evidence_id, write=True)
                key, kind, label, note, supersedes = self._normalise_origin(data)
                existing = db.execute("SELECT * FROM evidence_origins WHERE origin_key=?",
                                      (key,)).fetchone()
                created_origin = False
                if existing is not None:
                    if existing["origin_kind"] != kind or existing["label"] != label:
                        raise SharedIntelError(
                            409, "Origin key exists with a different kind or label",
                            "ORIGIN_KEY_CONFLICT")
                    origin = existing
                else:
                    origin_id = str(uuid4())
                    db.execute(
                        "INSERT INTO evidence_origins(id,origin_key,origin_kind,label,"
                        "created_at,created_by) VALUES(?,?,?,?,?,?)",
                        (origin_id, key, kind, label, self.now(), actor))
                    origin = self._origin_row(db, origin_id)
                    created_origin = True
                assignments = self._identity_assignments(db, identity)
                if assignments:
                    if supersedes != assignments[0]["id"]:
                        raise SharedIntelError(409, "Supersedes is not the latest assignment",
                                               "NOT_LATEST_VERSION")
                    if len(assignments) >= ASSIGNMENT_LIMIT:
                        raise SharedIntelError(409, "Assignment limit reached",
                                               "ASSIGNMENT_LIMIT")
                elif supersedes is not None:
                    raise SharedIntelError(409, "Supersedes is not the latest assignment",
                                           "NOT_LATEST_VERSION")
                assignment_id = str(uuid4())
                db.execute(
                    "INSERT INTO evidence_origin_assignments(id,provider_id,object_type,"
                    "external_id,origin_id,note,supersedes_id,created_at,created_by) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (assignment_id, *identity, origin["id"], note, supersedes, self.now(), actor))
                if created_origin:
                    self._audit(db, actor, "origin.create", "allow", "ORIGIN", origin["id"],
                                None, request_id, None)
                self._audit(db, actor, "origin.assign", "allow", "ORIGIN_ASSIGNMENT",
                            assignment_id, None, request_id, None)
                row = db.execute("SELECT * FROM evidence_origin_assignments WHERE id=?",
                                 (assignment_id,)).fetchone()
                result = self._assignment_payload(db, row)
                result["evidence_record_id"] = canonical
                result["identity"] = self._identity_dict(identity)
                result["display_effective"] = self._display_origin(db, identity)
                result["counting_effective"] = self._counting_origin(db, identity)
                return result
        except SharedIntelError as error:
            self._audit_denial(actor, "origin.assign", "ORIGIN_ASSIGNMENT", None,
                               error, request_id, evidence_id)
            raise

    def list_evidence_origins(self, actor, evidence_id, request_id=None):
        try:
            with self.connect() as db:
                canonical, identity, _ = self._resolve_identity(db, evidence_id, write=False)
                assignments = [self._assignment_payload(db, row)
                               for row in self._identity_assignments(db, identity)]
                return {
                    "identity": self._identity_dict(identity),
                    "evidence_record_id": canonical,
                    "counting_effective": self._counting_origin(db, identity),
                    "display_effective": self._display_origin(db, identity),
                    "assignments": assignments,
                }
        except SharedIntelError as error:
            self._audit_denial(actor, "origin.read", "EVIDENCE_RECORD", None,
                               error, request_id, evidence_id)
            raise

    def claim_corroboration(self, actor, claim_id, request_id=None):
        try:
            canonical = self._uuid(claim_id)
            if canonical is None:
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            with self.connect() as db:
                return self._claim_corroboration(db, canonical)
        except SharedIntelError as error:
            self._audit_denial(actor, "claim.read", "CLAIM", None,
                               error, request_id, claim_id)
            raise

    def _claim_corroboration(self, db, canonical):
        self._origin_seed(db)
        claim = db.execute(
            "SELECT c.id AS claim_id_value, c.subject_type AS claim_subject_type, "
            "c.subject_value AS claim_subject_value, c.predicate AS claim_predicate, "
            "c.object_type AS claim_object_type, c.object_value AS claim_object_value, "
            "e.state AS evidence_state FROM evidence_claims c "
            "JOIN evidence_records e ON e.id=c.evidence_id "
            "WHERE c.id=? AND e.provider_id=?", (canonical, PROVIDER_ID)).fetchone()
        if claim is None or claim["evidence_state"] == "TOMBSTONED":
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        proposition = {
            "subject_type": claim["claim_subject_type"],
            "subject_value": claim["claim_subject_value"],
            "predicate": claim["claim_predicate"],
            "object_type": claim["claim_object_type"],
            "object_value": claim["claim_object_value"],
        }
        rows = db.execute(
            "SELECT c.id AS claim_id_value, c.evidence_id AS claim_evidence_id, "
            "e.state AS evidence_state, e.is_current AS evidence_is_current, "
            "e.provider_id AS evidence_provider_id, "
            "e.object_type AS evidence_object_type, e.external_id AS evidence_external_id "
            "FROM evidence_claims c JOIN evidence_records e ON e.id=c.evidence_id "
            "WHERE e.provider_id=? AND c.subject_type=? AND c.subject_value=? "
            "AND c.predicate=? AND c.object_type=? AND c.object_value=? "
            "ORDER BY c.created_at, c.id",
            (PROVIDER_ID, proposition["subject_type"], proposition["subject_value"],
             proposition["predicate"], proposition["object_type"],
             proposition["object_value"])).fetchall()
        excluded_not_accepted = 0
        excluded_superseded = 0
        grouped = {}
        for row in rows:
            if row["evidence_state"] == "TOMBSTONED":
                continue
            if row["evidence_is_current"] != 1 or row["evidence_state"] != "ACTIVE":
                excluded_superseded += 1
                continue
            state = self._review_state(db, "claim_id", row["claim_id_value"])
            if state != "ACCEPTED":
                excluded_not_accepted += 1
                continue
            identity = (row["evidence_provider_id"], row["evidence_object_type"],
                        row["evidence_external_id"])
            origin = self._counting_origin(db, identity)
            entry = grouped.setdefault(origin["origin_id"], {
                "origin_id": origin["origin_id"], "origin_key": origin["origin_key"],
                "origin_kind": origin["origin_kind"], "evidence_ids": set()})
            entry["evidence_ids"].add(row["claim_evidence_id"])
        origins = []
        for entry in sorted(grouped.values(),
                            key=lambda item: (item["origin_key"], item["origin_id"])):
            evidence_ids = sorted(entry["evidence_ids"])
            origins.append({
                "origin_id": entry["origin_id"],
                "origin_key": entry["origin_key"],
                "origin_kind": entry["origin_kind"],
                "evidence_ids": evidence_ids[:CORROBORATION_EVIDENCE_LIMIT],
                "truncated": len(evidence_ids) > CORROBORATION_EVIDENCE_LIMIT,
            })
        truncated = len(origins) > CORROBORATION_ORIGIN_LIMIT
        origins = origins[:CORROBORATION_ORIGIN_LIMIT]
        return {
            "claim_id": canonical,
            "basis": "DISTINCT_ORIGINS",
            "independent_lines": len(origins),
            "proposition": proposition,
            "origins": origins,
            "excluded": {"claims_not_accepted": excluded_not_accepted,
                         "claims_on_superseded_records": excluded_superseded},
            "truncated": truncated,
        }

    def _assessment_target(self, db, evidence_record_id, claim_id, write):
        if evidence_record_id is not None:
            canonical = self._uuid(evidence_record_id)
            if canonical is None:
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            record = db.execute("SELECT * FROM evidence_records WHERE id=? AND provider_id=?",
                                (canonical, PROVIDER_ID)).fetchone()
            if record is None or record["state"] == "TOMBSTONED":
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            if write and (record["state"] != "ACTIVE" or not record["is_current"]):
                raise SharedIntelError(409, "Assessment target is not current",
                                       "SUBJECT_NOT_CURRENT")
            return {"evidence_record_id": canonical, "claim_id": None, "record": record,
                    "claim": None,
                    "identity": (record["provider_id"], record["object_type"],
                                 record["external_id"])}
        canonical = self._uuid(claim_id)
        if canonical is None:
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        claim = db.execute(
            "SELECT c.id AS claim_id_value, c.evidence_id AS claim_evidence_id, "
            "c.subject_type AS claim_subject_type, c.subject_value AS claim_subject_value, "
            "c.predicate AS claim_predicate, c.object_type AS claim_object_type, "
            "c.object_value AS claim_object_value, c.review_state AS recorded_review_state, "
            "c.created_at AS claim_created_at, e.* "
            "FROM evidence_claims c JOIN evidence_records e ON e.id=c.evidence_id "
            "WHERE c.id=? AND e.provider_id=?", (canonical, PROVIDER_ID)).fetchone()
        if claim is None or claim["state"] == "TOMBSTONED":
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        if write and (claim["state"] != "ACTIVE" or not claim["is_current"]):
            raise SharedIntelError(409, "Assessment target is not current",
                                   "SUBJECT_NOT_CURRENT")
        return {"evidence_record_id": None, "claim_id": canonical, "record": claim,
                "claim": claim,
                "identity": (claim["provider_id"], claim["object_type"], claim["external_id"])}

    @staticmethod
    def _newest_assessment(db, target):
        if target["evidence_record_id"] is not None:
            return db.execute("SELECT * FROM admiralty_assessments WHERE evidence_record_id=? "
                              "ORDER BY version DESC LIMIT 1",
                              (target["evidence_record_id"],)).fetchone()
        return db.execute("SELECT * FROM admiralty_assessments WHERE claim_id=? "
                          "ORDER BY version DESC LIMIT 1", (target["claim_id"],)).fetchone()

    @staticmethod
    def _review_state(db, column, subject_id):
        row = db.execute("SELECT to_state FROM reviews WHERE " + column +
                         "=? ORDER BY sequence DESC LIMIT 1", (subject_id,)).fetchone()
        return row["to_state"] if row else "PROPOSED"

    @staticmethod
    def _last_from_state(db, column, subject_id):
        row = db.execute("SELECT from_state FROM reviews WHERE " + column +
                         "=? ORDER BY sequence DESC LIMIT 1", (subject_id,)).fetchone()
        return row["from_state"] if row else "PROPOSED"

    @staticmethod
    def _proposition(target):
        claim = target["claim"]
        if claim is None:
            return None
        return {"subject_type": claim["claim_subject_type"],
                "subject_value": claim["claim_subject_value"],
                "predicate": claim["claim_predicate"],
                "object_type": claim["claim_object_type"],
                "object_value": claim["claim_object_value"]}

    def _assessment_dict(self, db, row, target):
        origin = db.execute("SELECT origin_key FROM evidence_origins WHERE id=?",
                            (row["origin_id"],)).fetchone()
        current = self._counting_origin(db, target["identity"])
        item = {
            "id": row["id"], "version": row["version"],
            "source_reliability": row["source_reliability"],
            "information_credibility": row["information_credibility"],
            "analyst_confidence": row["analyst_confidence"],
            "rationale": row["rationale"], "author_kind": row["author_kind"],
            "review_state": self._review_state(db, "assessment_id", row["id"]),
            "latest_version": row["version"] == self._newest_assessment(db, target)["version"],
            "evidence_current": bool(target["record"]["state"] == "ACTIVE"
                                     and target["record"]["is_current"]),
            "origin_changed": row["origin_id"] != current["origin_id"],
            "origin_key": origin["origin_key"] if origin else None,
            "current_origin_key": current["origin_key"],
            "target_state": target["record"]["state"],
            "created_at": row["created_at"], "created_by": row["created_by"],
        }
        if target["claim_id"] is not None:
            item["claim_id"] = target["claim_id"]
            item["recorded_review_state"] = target["claim"]["recorded_review_state"]
        else:
            item["evidence_record_id"] = target["evidence_record_id"]
        return item

    @staticmethod
    def _same_assessment(row, data):
        return (row["source_reliability"] == data["source_reliability"]
                and row["information_credibility"] == data["information_credibility"]
                and row["analyst_confidence"] == data["analyst_confidence"]
                and row["rationale"] == data["rationale"])

    def _audit_denial(self, actor, action, entity_type, entity_id, error, request_id,
                      not_found_id=None):
        if error.status == 404 and not_found_id is not None:
            entity_id = not_found_id
        code = error.reason if error.reason in REFUSAL_CODES else None
        try:
            with self.connect() as db:
                self._audit(db, actor, action, "deny", entity_type, entity_id, None,
                            request_id, code)
        except (sqlite3.Error, OSError):
            logger.error("Shared intel denial audit unavailable type=%s", type(error).__name__)

    def create_assessment(self, actor, data, request_id=None):
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                target = self._assessment_target(db, data["evidence_record_id"],
                                                 data["claim_id"], write=True)
                newest = self._newest_assessment(db, target)
                if newest is not None and self._same_assessment(newest, data):
                    return self._assessment_dict(db, newest, target), False
                supersedes = data.get("supersedes_id")
                if newest is None:
                    if supersedes is not None:
                        raise SharedIntelError(409, "Supersedes is not the latest version",
                                               "NOT_LATEST_VERSION")
                    version = 1
                else:
                    if supersedes != newest["id"]:
                        raise SharedIntelError(409, "Supersedes is not the latest version",
                                               "NOT_LATEST_VERSION")
                    if newest["version"] >= 100:
                        raise SharedIntelError(409, "Version limit reached", "VERSION_LIMIT")
                    version = newest["version"] + 1
                origin = self._counting_origin(db, target["identity"])
                assessment_id = str(uuid4())
                db.execute(
                    "INSERT INTO admiralty_assessments(id,evidence_record_id,claim_id,origin_id,"
                    "version,source_reliability,information_credibility,analyst_confidence,"
                    "rationale,author_kind,supersedes_id,created_at,created_by) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (assessment_id, target["evidence_record_id"], target["claim_id"],
                     origin["origin_id"], version, data["source_reliability"],
                     data["information_credibility"], data["analyst_confidence"],
                     data["rationale"], "ANALYST", newest["id"] if newest else None,
                     self.now(), actor))
                self._audit(db, actor, "admiralty.create", "allow",
                            "ADMIRALTY_ASSESSMENT", assessment_id, None, request_id, None)
                row = db.execute("SELECT * FROM admiralty_assessments WHERE id=?",
                                 (assessment_id,)).fetchone()
                return self._assessment_dict(db, row, target), True
        except SharedIntelError as error:
            self._audit_denial(actor, "admiralty.create", "ADMIRALTY_ASSESSMENT", None,
                               error, request_id,
                               data.get("evidence_record_id") or data.get("claim_id"))
            raise

    def list_assessments(self, actor, filters, request_id=None):
        with self.connect() as db:
            target = self._assessment_target(db, filters["evidence_record_id"],
                                             filters["claim_id"], write=False)
            if target["evidence_record_id"] is not None:
                rows = db.execute("SELECT * FROM admiralty_assessments WHERE evidence_record_id=? "
                                  "ORDER BY version DESC",
                                  (target["evidence_record_id"],)).fetchall()
            else:
                rows = db.execute("SELECT * FROM admiralty_assessments WHERE claim_id=? "
                                  "ORDER BY version DESC", (target["claim_id"],)).fetchall()
            items = [self._assessment_dict(db, row, target) for row in rows]
            if filters["state"] is not None:
                items = [item for item in items if item["review_state"] == filters["state"]]
            total = len(items)
            offset, limit = filters["offset"], filters["limit"]
            page = items[offset:offset + limit]
            return {"items": page, "total": total, "limit": limit, "offset": offset,
                    "has_more": offset + len(page) < total}

    def get_assessment(self, actor, assessment_id, request_id=None):
        try:
            canonical = self._uuid(assessment_id)
            if canonical is None:
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            with self.connect() as db:
                row = db.execute("SELECT * FROM admiralty_assessments WHERE id=?",
                                 (canonical,)).fetchone()
                if row is None:
                    raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
                target = self._assessment_target(db, row["evidence_record_id"], row["claim_id"],
                                                 write=False)
                return self._assessment_dict(db, row, target)
        except SharedIntelError as error:
            self._audit_denial(actor, "admiralty.read", "ADMIRALTY_ASSESSMENT", None,
                               error, request_id, assessment_id)
            raise

    def _review_snapshot(self, db, subject_type, subject_id):
        canonical = self._uuid(subject_id)
        if canonical is None:
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        if subject_type == "ADMIRALTY":
            row = db.execute("SELECT * FROM admiralty_assessments WHERE id=?",
                             (canonical,)).fetchone()
            if row is None:
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            target = self._assessment_target(db, row["evidence_record_id"], row["claim_id"],
                                             write=False)
            newest = self._newest_assessment(db, target)
            if newest is None or newest["id"] != row["id"]:
                raise SharedIntelError(409, "Assessment is not the latest version",
                                       "NOT_LATEST_VERSION")
            if target["record"]["state"] != "ACTIVE" or not target["record"]["is_current"]:
                raise SharedIntelError(409, "Assessment target is not current",
                                       "SUBJECT_NOT_CURRENT")
            return {"subject_type": "ADMIRALTY", "subject_id": canonical,
                    "state": self._review_state(db, "assessment_id", canonical),
                    "author_id": row["created_by"], "author_kind": row["author_kind"],
                    "action": "admiralty.review", "row": row}
        if subject_type == "ORIGIN":
            row = db.execute("SELECT * FROM evidence_origin_assignments WHERE id=?",
                             (canonical,)).fetchone()
            if row is None:
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            identity = (row["provider_id"], row["object_type"], row["external_id"])
            records = self._identity_records(db, identity)
            if not any(item["state"] != "TOMBSTONED" for item in records):
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            newest = self._identity_assignments(db, identity)
            if not newest or newest[0]["id"] != row["id"]:
                raise SharedIntelError(409, "Assignment is not the latest version",
                                       "NOT_LATEST_VERSION")
            if not any(item["state"] == "ACTIVE" and item["is_current"] == 1
                       for item in records):
                raise SharedIntelError(409, "Evidence identity is not current",
                                       "SUBJECT_NOT_CURRENT")
            return {"subject_type": "ORIGIN", "subject_id": canonical,
                    "state": self._review_state(db, "assignment_id", canonical),
                    "author_id": row["created_by"], "author_kind": None,
                    "action": "origin.review", "row": row}
        row = db.execute(
            "SELECT c.id AS claim_id_value, c.review_state AS recorded_review_state, "
            "c.subject_type AS claim_subject_type, c.subject_value AS claim_subject_value, "
            "c.predicate AS claim_predicate, c.object_type AS claim_object_type, "
            "c.object_value AS claim_object_value, e.* "
            "FROM evidence_claims c JOIN evidence_records e ON e.id=c.evidence_id "
            "WHERE c.id=? AND e.provider_id=?", (canonical, PROVIDER_ID)).fetchone()
        if row is None or row["state"] == "TOMBSTONED":
            raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
        if row["state"] != "ACTIVE" or not row["is_current"]:
            raise SharedIntelError(409, "Claim evidence is not current", "SUBJECT_NOT_CURRENT")
        return {"subject_type": "CLAIM", "subject_id": canonical,
                "state": self._review_state(db, "claim_id", canonical),
                "author_id": None, "author_kind": None, "action": "claim.review", "row": row}

    @staticmethod
    def _check_reviewer(snapshot, actor):
        if snapshot["author_kind"] == "AUTOMATION":
            raise SharedIntelError(403, "Automation authors cannot be reviewed",
                                   "SEPARATION_OF_DUTIES")
        if snapshot["author_id"] is not None and snapshot["author_id"] == actor:
            raise SharedIntelError(403, "Authors cannot review their own proposal",
                                   "SEPARATION_OF_DUTIES")

    @staticmethod
    def _next_state(current, decision):
        if current in ("ACCEPTED", "REJECTED"):
            raise SharedIntelError(409, "A new version is required", "NEW_VERSION_REQUIRED")
        if current == "NEEDS_EVIDENCE" and decision == "REQUEST_EVIDENCE":
            raise SharedIntelError(409, "Illegal review transition", "ILLEGAL_TRANSITION")
        if current == "PROPOSED" or (current == "NEEDS_EVIDENCE" and decision in
                                     ("ACCEPT", "REJECT")):
            return REVIEW_DECISIONS[decision]
        raise SharedIntelError(409, "Illegal review transition", "ILLEGAL_TRANSITION")

    def review_subject(self, actor, data, request_id=None):
        review_id = str(uuid4())
        action = {"ADMIRALTY": "admiralty.review", "CLAIM": "claim.review",
                  "ORIGIN": "origin.review"}[data["subject_type"]]
        try:
            with self.connect() as db:
                observed = self._review_snapshot(db, data["subject_type"], data["subject_id"])
            self._check_reviewer(observed, actor)
            self._next_state(observed["state"], data["decision"])
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                current = self._review_snapshot(db, data["subject_type"], data["subject_id"])
                if current["state"] != observed["state"]:
                    raise SharedIntelError(409, "Review conflict", "CONFLICT")
                self._check_reviewer(current, actor)
                to_state = self._next_state(current["state"], data["decision"])
                db.execute(
                    "INSERT INTO reviews(id,assessment_id,claim_id,assignment_id,from_state,"
                    "to_state,reason_code,note,actor_id,request_id,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (review_id,
                     current["subject_id"] if current["subject_type"] == "ADMIRALTY" else None,
                     current["subject_id"] if current["subject_type"] == "CLAIM" else None,
                     current["subject_id"] if current["subject_type"] == "ORIGIN" else None,
                     current["state"], to_state, data["reason_code"], data["note"],
                     actor, request_id or str(uuid4()), self.now()))
                self._audit(db, actor, current["action"], "allow", "REVIEW", review_id,
                            None, request_id, None)
                row = db.execute("SELECT * FROM reviews WHERE id=?", (review_id,)).fetchone()
                result = dict(row)
                result["review_state"] = to_state
                if current["subject_type"] == "CLAIM":
                    result["recorded_review_state"] = current["row"]["recorded_review_state"]
                return result
        except SharedIntelError as error:
            self._audit_denial(actor, action, "REVIEW", review_id, error, request_id,
                               data["subject_id"])
            raise

    def _assessment_queue(self, db):
        rows = db.execute(
            "SELECT a.* FROM admiralty_assessments a WHERE a.version = "
            "(SELECT MAX(x.version) FROM admiralty_assessments x WHERE "
            "(a.evidence_record_id IS NOT NULL AND x.evidence_record_id = a.evidence_record_id) "
            "OR (a.claim_id IS NOT NULL AND x.claim_id = a.claim_id))").fetchall()
        items = []
        for row in rows:
            try:
                target = self._assessment_target(db, row["evidence_record_id"], row["claim_id"],
                                                 write=False)
            except SharedIntelError:
                continue
            origin = self._counting_origin(db, target["identity"])
            item = {
                "subject_type": "ADMIRALTY", "subject_id": row["id"],
                "evidence_record_id": target["evidence_record_id"]
                or target["claim"]["claim_evidence_id"],
                "claim_id": target["claim_id"], "assignment_id": None,
                "state": self._review_state(db, "assessment_id", row["id"]),
                "from_state": self._last_from_state(db, "assessment_id", row["id"]),
                "source_reliability": row["source_reliability"],
                "information_credibility": row["information_credibility"],
                "analyst_confidence": row["analyst_confidence"],
                "rationale": row["rationale"], "proposition": self._proposition(target),
                "author_id": row["created_by"], "author_kind": row["author_kind"],
                "version": row["version"], "origin_key": origin["origin_key"],
                "created_at": row["created_at"],
            }
            items.append(item)
        return items

    def _claim_queue(self, db):
        rows = db.execute(
            "SELECT c.id AS claim_id_value, c.evidence_id AS claim_evidence_id, "
            "c.subject_type AS claim_subject_type, c.subject_value AS claim_subject_value, "
            "c.predicate AS claim_predicate, c.object_type AS claim_object_type, "
            "c.object_value AS claim_object_value, c.review_state AS recorded_review_state, "
            "c.created_at AS claim_created_at, e.id AS evidence_id_value, "
            "e.provider_id AS evidence_provider_id, e.object_type AS evidence_object_type, "
            "e.external_id AS evidence_external_id "
            "FROM evidence_claims c JOIN evidence_records e ON e.id=c.evidence_id "
            "WHERE e.provider_id=? AND e.state='ACTIVE' AND e.is_current=1",
            (PROVIDER_ID,)).fetchall()
        items = []
        for row in rows:
            rating = db.execute("SELECT * FROM admiralty_assessments WHERE claim_id=? "
                                "ORDER BY version DESC LIMIT 1",
                                (row["claim_id_value"],)).fetchone()
            origin = self._counting_origin(db, (
                row["evidence_provider_id"], row["evidence_object_type"],
                row["evidence_external_id"]))
            item = {
                "subject_type": "CLAIM", "subject_id": row["claim_id_value"],
                "evidence_record_id": row["claim_evidence_id"], "claim_id": row["claim_id_value"],
                "assignment_id": None,
                "state": self._review_state(db, "claim_id", row["claim_id_value"]),
                "from_state": self._last_from_state(db, "claim_id", row["claim_id_value"]),
                "proposition": {
                    "subject_type": row["claim_subject_type"],
                    "subject_value": row["claim_subject_value"],
                    "predicate": row["claim_predicate"],
                    "object_type": row["claim_object_type"],
                    "object_value": row["claim_object_value"],
                },
                "author_id": None, "author_kind": None, "origin_key": origin["origin_key"],
                "created_at": row["claim_created_at"],
            }
            if rating is not None:
                item.update(source_reliability=rating["source_reliability"],
                            information_credibility=rating["information_credibility"],
                            analyst_confidence=rating["analyst_confidence"],
                            rationale=rating["rationale"], version=rating["version"])
            items.append(item)
        return items

    def _origin_queue(self, db):
        self._origin_seed(db)
        rows = db.execute(
            "SELECT a.* FROM evidence_origin_assignments a WHERE a.sequence = "
            "(SELECT MAX(x.sequence) FROM evidence_origin_assignments x "
            " WHERE x.provider_id=a.provider_id AND x.object_type=a.object_type "
            " AND x.external_id=a.external_id)").fetchall()
        items = []
        for row in rows:
            records = self._identity_records(
                db, (row["provider_id"], row["object_type"], row["external_id"]))
            current = [item for item in records
                       if item["state"] == "ACTIVE" and item["is_current"] == 1]
            if not current:
                continue
            origin = self._origin_row(db, row["origin_id"])
            items.append({
                "subject_type": "ORIGIN", "subject_id": row["id"],
                "evidence_record_id": current[0]["id"],
                "claim_id": None, "assignment_id": row["id"],
                "state": self._review_state(db, "assignment_id", row["id"]),
                "from_state": self._last_from_state(db, "assignment_id", row["id"]),
                "origin_key": origin["origin_key"],
                "author_id": row["created_by"], "author_kind": None,
                "created_at": row["created_at"],
            })
        return items

    def list_reviews(self, actor, filters, request_id=None):
        if filters["evidence_record_id"] is not None:
            canonical = self._uuid(filters["evidence_record_id"])
            if canonical is None:
                raise SharedIntelError(404, "NOT_FOUND", "NOT_FOUND")
            filters["evidence_record_id"] = canonical
        with self.connect() as db:
            items = []
            if filters["subject_type"] in (None, "ADMIRALTY"):
                items.extend(self._assessment_queue(db))
            if filters["subject_type"] in (None, "CLAIM"):
                items.extend(self._claim_queue(db))
            if filters["subject_type"] in (None, "ORIGIN"):
                items.extend(self._origin_queue(db))
            selected = []
            for item in items:
                if item["state"] != filters["state"]:
                    continue
                if filters["evidence_record_id"] and item["evidence_record_id"] != \
                        filters["evidence_record_id"]:
                    continue
                if filters["origin"] and item["origin_key"] != filters["origin"]:
                    continue
                if filters["since"] and item["created_at"][:10] < filters["since"]:
                    continue
                if filters["until"] and item["created_at"][:10] > filters["until"]:
                    continue
                selected.append(item)
            selected.sort(key=lambda item: item["subject_id"])
            selected.sort(key=lambda item: item["created_at"], reverse=True)
            total = len(selected)
            offset, limit = filters["offset"], filters["limit"]
            page = selected[offset:offset + limit]
            return {"items": page, "total": total, "limit": limit, "offset": offset,
                    "has_more": offset + len(page) < total}
