"""Customer-scoped QRadar context store and immutable inventory revisions.

The store is independent of registry.db: customer and user identifiers are
opaque UUIDs validated by the caller (M1 CustomerRegistry.open for customers and
the workforce lookup for users). It holds no QRadar credentials.
"""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from customer_registry import RegistryError
from m5_schema import M5_SCHEMA

CAPABILITIES = ("INVENTORY_MANAGE", "INVENTORY_VERIFY", "PIR_MANAGE", "PIR_APPROVE")
CONCEPTS = ("source_ip", "destination_ip", "destination_port", "url", "file_name",
            "file_hash_sha256", "process_name", "command_line", "parent_process",
            "user_name", "event_id", "qid", "event_category", "log_source_type")
FIELD_KINDS = ("EVENT_FIELD", "CUSTOM_PROPERTY")
MAPPING_STATUSES = ("UNVERIFIED", "VERIFIED", "REJECTED")
TELEMETRY_STATES = ("AVAILABLE", "PARTIAL", "UNAVAILABLE", "UNKNOWN")
PIR_STATUSES = ("DRAFT", "SCHEDULED", "ACTIVE", "EXPIRED", "RETIRED")
PIR_PRIORITIES = ("P1", "P2", "P3")
APPLICABILITY_VALUES = ("MATCHED", "PARTIALLY_MATCHED", "NOT_MATCHED", "UNKNOWN")
ALIGNMENT_VALUES = ("ALIGNED", "PARTIAL", "NOT_ALIGNED", "UNKNOWN")
BUSINESS_IMPACT_VALUES = ("MATCHED", "PARTIALLY_MATCHED", "NOT_MATCHED", "UNKNOWN")
BUSINESS_ELEMENT_VALUES = ("ASSET_CLASS", "PROCESS", "REVENUE", "OBLIGATION", "SAFETY", "NONE")
SCOPE_COLUMNS = ("telemetry_instance_id", "telemetry_domain_id",
                 "telemetry_log_source_type_id", "telemetry_event_category_id")
EVIDENCE_FIELDS = ("id", "provider_id", "tool_name", "object_type", "external_id", "version",
                   "title", "state", "content_hash", "as_of", "retrieved_at", "freshness",
                   "source_url", "license_class", "attribution", "truncated", "supersedes_id")


class ContextError(Exception):
    def __init__(self, status, detail, reason=None, field=None):
        self.status, self.detail, self.reason, self.field = status, detail, reason, field
        super().__init__(detail)


def _canonical_uuid(value):
    if not isinstance(value, str):
        return None
    try:
        return str(UUID(value))
    except (AttributeError, TypeError, ValueError):
        return None


def _audit_customer_id(value):
    if not isinstance(value, str) or not value:
        return None
    return _canonical_uuid(value) or value[:64]


def _required_uuid(value, detail):
    canonical = _canonical_uuid(value)
    if canonical is None:
        raise ContextError(404, detail, "NOT_FOUND")
    return canonical


def _text(value, label, maximum, minimum=1):
    if not isinstance(value, str):
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    trimmed = value.strip()
    if not minimum <= len(trimmed) <= maximum:
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    return trimmed


def _optional_text(value, label, maximum):
    if value is None:
        return None
    return _text(value, label, maximum)


def _mapping(value, label, allowed):
    if not isinstance(value, dict):
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    unknown = set(value) - set(allowed)
    if unknown:
        raise ContextError(422, "Unknown keys in " + label, "VALIDATION")
    return value


def _items(value, label):
    if not isinstance(value, list):
        raise ContextError(422, "Invalid " + label, "VALIDATION")
    return value


def _status(value):
    if value not in ("ACTIVE", "RETIRED"):
        raise ContextError(422, "Invalid status", "VALIDATION")
    return value


def _retention(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContextError(422, "Invalid retention_days", "VALIDATION")
    return value


def _iso_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise ContextError(422, "Invalid date", "VALIDATION")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise ContextError(422, "Invalid date", "VALIDATION") from error


def _content_hash(payload):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


SCHEMA = [
    "CREATE TABLE IF NOT EXISTS instances (id TEXT PRIMARY KEY, display_name TEXT NOT NULL, deployment_label TEXT NOT NULL, console_version TEXT, status TEXT NOT NULL CHECK(status IN ('ACTIVE','RETIRED')), created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE UNIQUE INDEX IF NOT EXISTS instances_display_name ON instances(display_name)",
    "CREATE TABLE IF NOT EXISTS domains (id TEXT PRIMARY KEY, instance_id TEXT NOT NULL REFERENCES instances(id), name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', retention_days INTEGER CHECK(retention_days IS NULL OR retention_days >= 0), status TEXT NOT NULL CHECK(status IN ('ACTIVE','RETIRED')), created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(instance_id, name))",
    "CREATE TABLE IF NOT EXISTS log_source_types (id TEXT PRIMARY KEY, instance_id TEXT NOT NULL REFERENCES instances(id), name TEXT NOT NULL, dsm_name TEXT NOT NULL, dsm_version TEXT, vendor TEXT, product TEXT, status TEXT NOT NULL CHECK(status IN ('ACTIVE','RETIRED')), created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(instance_id, name))",
    "CREATE TABLE IF NOT EXISTS event_categories (id TEXT PRIMARY KEY, instance_id TEXT NOT NULL REFERENCES instances(id), category_key TEXT NOT NULL, name TEXT NOT NULL, parent_key TEXT, status TEXT NOT NULL CHECK(status IN ('ACTIVE','RETIRED')), created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(instance_id, category_key))",
    "CREATE TABLE IF NOT EXISTS custom_properties (id TEXT PRIMARY KEY, instance_id TEXT NOT NULL REFERENCES instances(id), name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL CHECK(status IN ('ACTIVE','RETIRED')), created_at TEXT NOT NULL, created_by TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(instance_id, name))",
    "CREATE TABLE IF NOT EXISTS inventory_revisions (id TEXT PRIMARY KEY, customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), revision INTEGER NOT NULL CHECK(revision >= 1), status TEXT NOT NULL CHECK(status IN ('DRAFT','VERIFIED','REJECTED')), source_note TEXT NOT NULL CHECK(length(source_note) BETWEEN 1 AND 2000), content_hash TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL, verified_at TEXT, verified_by TEXT, verification_note TEXT CHECK(verification_note IS NULL OR length(verification_note) <= 2000), UNIQUE(customer_id, revision), CHECK(status != 'VERIFIED' OR (verified_at IS NOT NULL AND verified_by IS NOT NULL AND length(trim(coalesce(verification_note,''))) > 0 AND verified_by != created_by)), CHECK(status != 'REJECTED' OR length(trim(coalesce(verification_note,''))) > 0))",
    "CREATE TABLE IF NOT EXISTS revision_bindings (revision_id TEXT NOT NULL REFERENCES inventory_revisions(id), instance_id TEXT NOT NULL, instance_name TEXT NOT NULL, domain_id TEXT NOT NULL, domain_name TEXT NOT NULL, PRIMARY KEY(revision_id, domain_id))",
    "CREATE TABLE IF NOT EXISTS revision_log_sources (revision_id TEXT NOT NULL REFERENCES inventory_revisions(id), instance_id TEXT NOT NULL, log_source_type_id TEXT NOT NULL, log_source_name TEXT NOT NULL, dsm_name TEXT NOT NULL, dsm_version TEXT, PRIMARY KEY(revision_id, log_source_type_id))",
    "CREATE TABLE IF NOT EXISTS revision_categories (revision_id TEXT NOT NULL REFERENCES inventory_revisions(id), event_category_id TEXT NOT NULL, category_key TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(revision_id, event_category_id))",
    "CREATE TABLE IF NOT EXISTS revision_field_mappings (revision_id TEXT NOT NULL REFERENCES inventory_revisions(id), instance_id TEXT NOT NULL, concept TEXT NOT NULL CHECK(concept IN (" + ",".join("'%s'" % value for value in CONCEPTS) + ")), qradar_field TEXT NOT NULL, field_kind TEXT NOT NULL CHECK(field_kind IN ('EVENT_FIELD','CUSTOM_PROPERTY')), verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED' CHECK(verification_status IN ('UNVERIFIED','VERIFIED','REJECTED')), verified_by TEXT, verified_at TEXT, verification_note TEXT, PRIMARY KEY(revision_id, instance_id, concept, qradar_field))",
    "CREATE TABLE IF NOT EXISTS revision_telemetry (revision_id TEXT NOT NULL REFERENCES inventory_revisions(id), instance_id TEXT NOT NULL, domain_id TEXT NOT NULL, log_source_type_id TEXT NOT NULL, event_category_id TEXT, state TEXT NOT NULL CHECK(state IN ('AVAILABLE','PARTIAL','UNAVAILABLE','UNKNOWN')), retention_days INTEGER CHECK(retention_days IS NULL OR retention_days >= 0), observed_from TEXT, observed_to TEXT, note TEXT NOT NULL DEFAULT '', CHECK(state NOT IN ('PARTIAL','UNAVAILABLE') OR length(trim(note)) > 0), FOREIGN KEY(revision_id, domain_id) REFERENCES revision_bindings(revision_id, domain_id))",
    "CREATE UNIQUE INDEX IF NOT EXISTS revision_telemetry_observation ON revision_telemetry(revision_id, instance_id, domain_id, log_source_type_id, COALESCE(event_category_id,''))",
    "CREATE TRIGGER IF NOT EXISTS revision_bindings_instance_domain_insert BEFORE INSERT ON revision_bindings WHEN NOT EXISTS (SELECT 1 FROM domains WHERE id=NEW.domain_id AND instance_id=NEW.instance_id) BEGIN SELECT RAISE(ABORT,'Domain does not belong to instance'); END",
    "CREATE TRIGGER IF NOT EXISTS revision_bindings_instance_domain_update BEFORE UPDATE ON revision_bindings WHEN NOT EXISTS (SELECT 1 FROM domains WHERE id=NEW.domain_id AND instance_id=NEW.instance_id) BEGIN SELECT RAISE(ABORT,'Domain does not belong to instance'); END",
    "CREATE TRIGGER IF NOT EXISTS inventory_revisions_immutable BEFORE UPDATE ON inventory_revisions WHEN OLD.status != 'DRAFT' BEGIN SELECT RAISE(ABORT,'Verified inventory revision is immutable'); END",
    "CREATE TRIGGER IF NOT EXISTS inventory_revisions_delete_immutable BEFORE DELETE ON inventory_revisions WHEN OLD.status != 'DRAFT' BEGIN SELECT RAISE(ABORT,'Verified inventory revision is immutable'); END",
    "CREATE TRIGGER IF NOT EXISTS inventory_revisions_customer_immutable BEFORE UPDATE OF customer_id ON inventory_revisions WHEN NEW.customer_id != OLD.customer_id BEGIN SELECT RAISE(ABORT,'Inventory revision customer is immutable'); END",
    "CREATE TABLE IF NOT EXISTS context_permissions (user_id TEXT NOT NULL, capability TEXT NOT NULL CHECK(capability IN (" + ",".join("'%s'" % value for value in CAPABILITIES) + ")), enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), PRIMARY KEY(user_id, capability))",
    "CREATE TABLE IF NOT EXISTS context_audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, actor_id TEXT NOT NULL, action TEXT NOT NULL, customer_id TEXT CHECK(customer_id IS NULL OR length(customer_id) <= 64), entity_type TEXT NOT NULL, entity_id TEXT, revision INTEGER, decision TEXT NOT NULL CHECK(decision IN ('allow','deny')), reason_code TEXT, request_id TEXT NOT NULL, timestamp TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS context_audit_customer ON context_audit(customer_id, sequence)",
    "CREATE TRIGGER IF NOT EXISTS context_audit_update BEFORE UPDATE ON context_audit BEGIN SELECT RAISE(ABORT,'Audit is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS context_audit_delete BEFORE DELETE ON context_audit BEGIN SELECT RAISE(ABORT,'Audit is append-only'); END",
    "CREATE TABLE IF NOT EXISTS pirs (id TEXT PRIMARY KEY, customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), active_revision_id TEXT REFERENCES pir_revisions(id), retired_at TEXT, retired_by TEXT, created_at TEXT NOT NULL, created_by TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS pirs_customer ON pirs(customer_id, created_at DESC, id)",
    "CREATE TABLE IF NOT EXISTS pir_revisions (id TEXT PRIMARY KEY, pir_id TEXT NOT NULL REFERENCES pirs(id), revision INTEGER NOT NULL CHECK(revision >= 1), decision TEXT NOT NULL CHECK(length(decision) BETWEEN 1 AND 500), question TEXT NOT NULL CHECK(length(question) BETWEEN 1 AND 2000), owner_user_id TEXT NOT NULL, priority TEXT NOT NULL CHECK(priority IN ('P1','P2','P3')), valid_from TEXT NOT NULL, valid_until TEXT NOT NULL, review_interval_days INTEGER NOT NULL CHECK(review_interval_days BETWEEN 1 AND 365), rationale TEXT NOT NULL CHECK(length(rationale) BETWEEN 1 AND 2000), approval_state TEXT NOT NULL DEFAULT 'DRAFT' CHECK(approval_state IN ('DRAFT','APPROVED')), created_at TEXT NOT NULL, created_by TEXT NOT NULL, approved_at TEXT, approved_by TEXT, approval_note TEXT CHECK(approval_note IS NULL OR length(approval_note) <= 2000), UNIQUE(pir_id, revision), CHECK(valid_until >= valid_from), CHECK(approval_state != 'APPROVED' OR (approved_at IS NOT NULL AND approved_by IS NOT NULL AND approved_by != created_by)))",
    "CREATE TRIGGER IF NOT EXISTS pirs_identity_immutable BEFORE UPDATE ON pirs WHEN NEW.id != OLD.id OR NEW.customer_id != OLD.customer_id OR NEW.created_at != OLD.created_at OR NEW.created_by != OLD.created_by BEGIN SELECT RAISE(ABORT,'PIR identity is immutable'); END",
    "CREATE TRIGGER IF NOT EXISTS pirs_insert_existing BEFORE INSERT ON pirs WHEN EXISTS (SELECT 1 FROM pirs WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'PIR already exists'); END",
    "CREATE TRIGGER IF NOT EXISTS pirs_retired_final BEFORE UPDATE ON pirs WHEN OLD.retired_at IS NOT NULL BEGIN SELECT RAISE(ABORT,'PIR retirement is final'); END",
    "CREATE TRIGGER IF NOT EXISTS pirs_active_revision_owner BEFORE UPDATE OF active_revision_id ON pirs WHEN (NEW.active_revision_id IS NULL AND OLD.active_revision_id IS NOT NULL) OR (NEW.active_revision_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM pir_revisions WHERE id=NEW.active_revision_id AND pir_id=NEW.id)) BEGIN SELECT RAISE(ABORT,'PIR active revision is invalid'); END",
    "CREATE TRIGGER IF NOT EXISTS pirs_delete_immutable BEFORE DELETE ON pirs BEGIN SELECT RAISE(ABORT,'PIR is retained'); END",
    "CREATE TRIGGER IF NOT EXISTS pir_revisions_content_immutable BEFORE UPDATE ON pir_revisions WHEN NEW.id != OLD.id OR NEW.pir_id != OLD.pir_id OR NEW.revision != OLD.revision OR NEW.decision != OLD.decision OR NEW.question != OLD.question OR NEW.owner_user_id != OLD.owner_user_id OR NEW.priority != OLD.priority OR NEW.valid_from != OLD.valid_from OR NEW.valid_until != OLD.valid_until OR NEW.review_interval_days != OLD.review_interval_days OR NEW.rationale != OLD.rationale OR NEW.created_at != OLD.created_at OR NEW.created_by != OLD.created_by BEGIN SELECT RAISE(ABORT,'PIR revision content is immutable'); END",
    "CREATE TRIGGER IF NOT EXISTS pir_revisions_insert_draft_only BEFORE INSERT ON pir_revisions WHEN NEW.approval_state != 'DRAFT' OR NEW.approved_at IS NOT NULL OR NEW.approved_by IS NOT NULL OR NEW.approval_note IS NOT NULL BEGIN SELECT RAISE(ABORT,'PIR revisions start as drafts'); END",
    "CREATE TRIGGER IF NOT EXISTS pir_revisions_insert_existing BEFORE INSERT ON pir_revisions WHEN EXISTS (SELECT 1 FROM pir_revisions WHERE id=NEW.id OR (pir_id=NEW.pir_id AND revision=NEW.revision)) BEGIN SELECT RAISE(ABORT,'PIR revision already exists'); END",
    "CREATE TRIGGER IF NOT EXISTS pir_revisions_approval_final BEFORE UPDATE ON pir_revisions WHEN OLD.approval_state = 'APPROVED' BEGIN SELECT RAISE(ABORT,'PIR approval is final'); END",
    "CREATE TRIGGER IF NOT EXISTS pir_revisions_approval_once BEFORE UPDATE ON pir_revisions WHEN OLD.approval_state = 'DRAFT' AND NEW.approval_state = 'DRAFT' AND (NEW.approved_at IS NOT OLD.approved_at OR NEW.approved_by IS NOT OLD.approved_by OR NEW.approval_note IS NOT OLD.approval_note) BEGIN SELECT RAISE(ABORT,'PIR approval fields are set only at activation'); END",
    "CREATE TRIGGER IF NOT EXISTS pir_revisions_approval_requires_activation BEFORE UPDATE ON pir_revisions WHEN OLD.approval_state = 'DRAFT' AND NEW.approval_state = 'APPROVED' AND NOT EXISTS (SELECT 1 FROM pirs WHERE id=NEW.pir_id AND active_revision_id=NEW.id) BEGIN SELECT RAISE(ABORT,'PIR approval requires activation'); END",
    "CREATE TRIGGER IF NOT EXISTS pir_revisions_delete_immutable BEFORE DELETE ON pir_revisions BEGIN SELECT RAISE(ABORT,'PIR revision is immutable'); END",
    "CREATE TABLE IF NOT EXISTS relevance_assessments (id TEXT PRIMARY KEY, customer_id TEXT NOT NULL CHECK(length(customer_id) BETWEEN 1 AND 64), pir_revision_id TEXT NOT NULL REFERENCES pir_revisions(id), evidence_record_id TEXT, claim_id TEXT, applicability TEXT NOT NULL CHECK(applicability IN ('MATCHED','PARTIALLY_MATCHED','NOT_MATCHED','UNKNOWN')), pir_alignment TEXT NOT NULL CHECK(pir_alignment IN ('ALIGNED','PARTIAL','NOT_ALIGNED','UNKNOWN')), telemetry_feasibility TEXT NOT NULL CHECK(telemetry_feasibility IN ('AVAILABLE','PARTIAL','UNAVAILABLE','UNKNOWN')), rationale TEXT NOT NULL CHECK(length(rationale) BETWEEN 1 AND 2000), inventory_revision_id TEXT REFERENCES inventory_revisions(id), reason_code TEXT, supersedes_id TEXT REFERENCES relevance_assessments(id), telemetry_instance_id TEXT, telemetry_domain_id TEXT, telemetry_log_source_type_id TEXT, telemetry_event_category_id TEXT, created_at TEXT NOT NULL, created_by TEXT NOT NULL, CHECK((evidence_record_id IS NULL) != (claim_id IS NULL)), CHECK((telemetry_instance_id IS NULL) = (telemetry_domain_id IS NULL) AND (telemetry_instance_id IS NULL) = (telemetry_log_source_type_id IS NULL)))",
    "CREATE INDEX IF NOT EXISTS relevance_assessments_pir ON relevance_assessments(pir_revision_id, id)",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_update_immutable BEFORE UPDATE ON relevance_assessments BEGIN SELECT RAISE(ABORT,'Relevance assessments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_delete_immutable BEFORE DELETE ON relevance_assessments BEGIN SELECT RAISE(ABORT,'Relevance assessments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_insert_existing BEFORE INSERT ON relevance_assessments WHEN EXISTS (SELECT 1 FROM relevance_assessments WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'Relevance assessment already exists'); END",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_scope_insert BEFORE INSERT ON relevance_assessments WHEN NOT EXISTS (SELECT 1 FROM pir_revisions r JOIN pirs p ON p.id=r.pir_id WHERE r.id=NEW.pir_revision_id AND p.customer_id=NEW.customer_id) BEGIN SELECT RAISE(ABORT,'Relevance assessment scope is invalid'); END",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_inventory_scope_insert BEFORE INSERT ON relevance_assessments WHEN NEW.inventory_revision_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM inventory_revisions WHERE id=NEW.inventory_revision_id AND customer_id=NEW.customer_id) BEGIN SELECT RAISE(ABORT,'Inventory revision scope is invalid'); END",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_supersedes_insert BEFORE INSERT ON relevance_assessments WHEN NEW.supersedes_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM relevance_assessments s JOIN pir_revisions sr ON sr.id=s.pir_revision_id WHERE s.id=NEW.supersedes_id AND s.customer_id=NEW.customer_id AND sr.pir_id=(SELECT pir_id FROM pir_revisions WHERE id=NEW.pir_revision_id)) BEGIN SELECT RAISE(ABORT,'Superseded assessment is invalid'); END",
    "CREATE TABLE IF NOT EXISTS business_impact_assessments (assessment_id TEXT PRIMARY KEY REFERENCES relevance_assessments(id), business_impact TEXT NOT NULL CHECK(business_impact IN ('MATCHED','PARTIALLY_MATCHED','NOT_MATCHED','UNKNOWN')), business_element TEXT NOT NULL CHECK(business_element IN ('ASSET_CLASS','PROCESS','REVENUE','OBLIGATION','SAFETY','NONE')), rationale TEXT NOT NULL CHECK(length(rationale) BETWEEN 1 AND 2000), created_at TEXT NOT NULL, created_by TEXT NOT NULL, CHECK((business_impact='UNKNOWN' AND business_element='NONE') OR (business_impact!='UNKNOWN' AND business_element!='NONE')))",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_business_impact_update BEFORE UPDATE ON business_impact_assessments BEGIN SELECT RAISE(ABORT,'Business impact assessments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_business_impact_delete BEFORE DELETE ON business_impact_assessments BEGIN SELECT RAISE(ABORT,'Business impact assessments are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS relevance_assessments_business_impact_duplicate BEFORE INSERT ON business_impact_assessments WHEN EXISTS (SELECT 1 FROM business_impact_assessments WHERE assessment_id=NEW.assessment_id) BEGIN SELECT RAISE(ABORT,'Business impact assessment already exists'); END",
]

# Trusted-writer boundary: a draft insert, an active-pointer swap and a later approval UPDATE cannot
# be told apart from legitimate activation here; add an intent table if external writers appear.

for _table in ("revision_bindings", "revision_log_sources", "revision_categories",
               "revision_field_mappings", "revision_telemetry"):
    SCHEMA.append(
        "CREATE TRIGGER IF NOT EXISTS {table}_draft_insert BEFORE INSERT ON {table} "
        "WHEN (SELECT status FROM inventory_revisions WHERE id=NEW.revision_id) != 'DRAFT' "
        "BEGIN SELECT RAISE(ABORT,'Inventory snapshot is immutable'); END".format(table=_table))
    SCHEMA.append(
        "CREATE TRIGGER IF NOT EXISTS {table}_draft_update BEFORE UPDATE ON {table} "
        "WHEN NEW.revision_id != OLD.revision_id "
        "OR (SELECT status FROM inventory_revisions WHERE id=OLD.revision_id) != 'DRAFT' "
        "OR (SELECT status FROM inventory_revisions WHERE id=NEW.revision_id) != 'DRAFT' "
        "BEGIN SELECT RAISE(ABORT,'Inventory snapshot is immutable'); END".format(table=_table))
    SCHEMA.append(
        "CREATE TRIGGER IF NOT EXISTS {table}_draft_delete BEFORE DELETE ON {table} "
        "WHEN (SELECT status FROM inventory_revisions WHERE id=OLD.revision_id) != 'DRAFT' "
        "BEGIN SELECT RAISE(ABORT,'Inventory snapshot is immutable'); END".format(table=_table))


class CustomerContext:
    def __init__(self, path, user_lookup, registry_open, max_age_days=90, now=None, grant_lookup=None,
                 evidence_lookup=None):
        self.path = Path(path)
        self.user_lookup = user_lookup
        self.registry_open = registry_open
        self.grant_lookup = grant_lookup
        self.evidence_lookup = evidence_lookup
        self.max_age_days = int(max_age_days)
        self._now = now or (lambda: datetime.now(timezone.utc))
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
            if version not in (0, 1):
                raise RuntimeError("Unsupported customer context schema version")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            self._restrict_storage()
            if version == 0:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    self._apply_schema(db)
                    db.execute("INSERT INTO context_audit(id,actor_id,action,customer_id,entity_type,entity_id,revision,decision,reason_code,request_id,timestamp) "
                               "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (str(uuid4()), "system", "context.schema.initialize", None, "schema", None, None,
                                "allow", None, "schema-initialize", self.now()))
                    db.execute("PRAGMA user_version=1")
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
            else:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    if self._ensure_schema(db):
                        self._audit_schema_ensure(db)
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
        finally:
            db.close()

    @staticmethod
    def _schema_objects(db):
        return {row["name"] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index','trigger')")}

    @staticmethod
    def _apply_schema(db):
        for statement in SCHEMA:
            db.execute(statement)
        for statement in M5_SCHEMA:
            db.execute(statement)

    def _ensure_schema(self, db):
        before = self._schema_objects(db)
        self._apply_schema(db)
        columns = {row[1] for row in db.execute("PRAGMA table_info(relevance_assessments)")}
        added = False
        for column in SCOPE_COLUMNS:
            if column not in columns:
                db.execute("ALTER TABLE relevance_assessments ADD COLUMN " + column + " TEXT")
                added = True
        return added or self._schema_objects(db) != before

    def _audit_schema_ensure(self, db):
        db.execute("INSERT INTO context_audit(id,actor_id,action,customer_id,entity_type,entity_id,revision,decision,reason_code,request_id,timestamp) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (str(uuid4()), "system", "schema.ensure", None, "schema", "1", None,
                    "allow", None, str(uuid4()), self.now()))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA recursive_triggers=ON")
            db.execute("PRAGMA busy_timeout=5000")
            self._restrict_storage()
            with db:
                yield db
        finally:
            db.close()

    def now(self):
        return self._now().isoformat()

    def user(self, user_id):
        user = self.user_lookup(user_id)
        if not user or not user.get("is_active") or user_id == "workstation_user":
            raise ContextError(401, "Active workforce identity required", "INVALID_IDENTITY")
        return user

    def admin(self, user_id):
        if self.user(user_id)["role"] != "admin":
            raise ContextError(403, "Administrator role required", "ADMIN_REQUIRED")

    def target_user(self, user_id):
        user = self.user_lookup(user_id)
        if not user or not user.get("is_active") or user_id == "workstation_user":
            raise ContextError(422, "Active workforce target required", "VALIDATION")
        return user

    def _open(self, actor, customer_id, request_id):
        return self.registry_open(actor, customer_id, request_id=request_id)

    def _require_capability(self, db, actor, capability):
        row = db.execute("SELECT enabled FROM context_permissions WHERE user_id=? AND capability=?",
                         (actor, capability)).fetchone()
        if not row or not row[0]:
            raise ContextError(403, "Context capability required", "CAPABILITY_REQUIRED")

    def audit(self, db, actor, action, customer_id, entity_type, entity_id, revision,
              decision, reason_code, request_id):
        db.execute("INSERT INTO context_audit(id,actor_id,action,customer_id,entity_type,entity_id,revision,decision,reason_code,request_id,timestamp) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (str(uuid4()), actor, action, _audit_customer_id(customer_id),
                    entity_type, entity_id, revision, decision, reason_code, request_id, self.now()))

    def run(self, actor, action, operation, customer_id=None, entity_type="none",
            entity_id=None, revision=None, request_id=None, audit_fields=None):
        request_id = request_id or str(uuid4())
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self.user(actor)
                result = operation(db, request_id)
                if audit_fields:
                    entity_id = audit_fields.get("entity_id", entity_id)
                    revision = audit_fields.get("revision", revision)
                self.audit(db, actor, action, customer_id, entity_type, entity_id, revision,
                           "allow", None, request_id)
                return result
        except RegistryError as error:
            self._deny_customer_not_found(actor, action, entity_type, entity_id, revision, request_id,
                                          customer_id=customer_id,
                                          reason="CUSTOMER_NOT_FOUND" if error.status == 404 else "IDENTITY_REFUSED")
            raise
        except ContextError as error:
            if audit_fields:
                entity_id = audit_fields.get("entity_id", entity_id)
                revision = audit_fields.get("revision", revision)
            with self.connect() as db:
                self.audit(db, actor, action, customer_id, entity_type, entity_id, revision,
                           "deny", error.reason or "DENIED", request_id)
            raise

    def _deny_customer_not_found(self, actor, action, entity_type, entity_id, revision, request_id,
                                 customer_id=None, reason="CUSTOMER_NOT_FOUND"):
        with self.connect() as db:
            self.audit(db, actor, action, customer_id, entity_type,
                       entity_id if entity_id is not None else customer_id,
                       revision, "deny", reason, request_id)

    # --- QRadar instance dictionary -------------------------------------

    def _dictionary_item(self, db, instance_id):
        item = dict(db.execute("SELECT * FROM instances WHERE id=?", (instance_id,)).fetchone())
        for key, table, order in (
                ("domains", "domains", "name"),
                ("log_sources", "log_source_types", "name"),
                ("event_categories", "event_categories", "category_key"),
                ("custom_properties", "custom_properties", "name")):
            item[key] = [dict(row) for row in db.execute(
                "SELECT * FROM " + table + " WHERE instance_id=? ORDER BY " + order + ", id", (instance_id,))]
        return item

    def list_instances(self, actor, request_id=None):
        def read(db, rid):
            items = [self._dictionary_item(db, row["id"]) for row in
                     db.execute("SELECT id FROM instances ORDER BY display_name, id")]
            return {"items": items, "total": len(items)}
        return self.run(actor, "qradar.dictionary.read", read, entity_type="instance",
                        request_id=request_id)

    def create_instance(self, actor, display_name, deployment_label, console_version=None, request_id=None):
        display_name = _text(display_name, "display_name", 200)
        deployment_label = _text(deployment_label, "deployment_label", 200)
        console_version = _optional_text(console_version, "console_version", 80)
        instance_id, now = str(uuid4()), self.now()

        def write(db, rid):
            self.admin(actor)
            try:
                db.execute("INSERT INTO instances VALUES(?,?,?,?,?,?,?,?)",
                           (instance_id, display_name, deployment_label, console_version,
                            "ACTIVE", now, actor, now))
            except sqlite3.IntegrityError as error:
                raise ContextError(409, "QRadar instance already exists", "CONFLICT") from error
            return dict(db.execute("SELECT * FROM instances WHERE id=?", (instance_id,)).fetchone())
        return self.run(actor, "qradar.instance.create", write, entity_type="instance",
                        entity_id=instance_id, request_id=request_id)

    def _update_row(self, db, table, row_id, label, values):
        if not values:
            return dict(db.execute("SELECT * FROM " + table + " WHERE id=?", (row_id,)).fetchone())
        values["updated_at"] = self.now()
        try:
            db.execute("UPDATE " + table + " SET " + ",".join(column + "=?" for column in values) + " WHERE id=?",
                       (*values.values(), row_id))
        except sqlite3.IntegrityError as error:
            raise ContextError(409, label + " already exists", "CONFLICT") from error
        return dict(db.execute("SELECT * FROM " + table + " WHERE id=?", (row_id,)).fetchone())

    def _changes(self, changes, allowed):
        if not isinstance(changes, dict):
            raise ContextError(422, "Invalid update fields", "VALIDATION")
        unknown = set(changes) - set(allowed)
        if unknown:
            raise ContextError(422, "Unsupported update field", "VALIDATION")
        return changes

    def _instance_row(self, db, instance_id):
        row = db.execute("SELECT * FROM instances WHERE id=?", (instance_id,)).fetchone()
        if row is None:
            raise ContextError(404, "Instance not found", "NOT_FOUND")
        return row

    def update_instance(self, actor, instance_id, changes, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        changes = self._changes(changes, {"display_name", "deployment_label", "console_version", "status"})

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            values = {}
            if "display_name" in changes:
                values["display_name"] = _text(changes["display_name"], "display_name", 200)
            if "deployment_label" in changes:
                values["deployment_label"] = _text(changes["deployment_label"], "deployment_label", 200)
            if "console_version" in changes:
                values["console_version"] = _optional_text(changes["console_version"], "console_version", 80)
            if "status" in changes:
                values["status"] = _status(changes["status"])
            return self._update_row(db, "instances", instance_id, "QRadar instance", values)
        return self.run(actor, "qradar.instance.update", write, entity_type="instance",
                        entity_id=instance_id, request_id=request_id)

    def create_domain(self, actor, instance_id, name, description="", retention_days=None, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        name = _text(name, "name", 200)
        if not isinstance(description, str) or len(description) > 1000:
            raise ContextError(422, "Invalid description", "VALIDATION")
        retention_days = _retention(retention_days)
        domain_id, now = str(uuid4()), self.now()

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            try:
                db.execute("INSERT INTO domains VALUES(?,?,?,?,?,?,?,?,?)",
                           (domain_id, instance_id, name, description, retention_days, "ACTIVE", now, actor, now))
            except sqlite3.IntegrityError as error:
                raise ContextError(409, "QRadar domain already exists", "CONFLICT") from error
            return dict(db.execute("SELECT * FROM domains WHERE id=?", (domain_id,)).fetchone())
        return self.run(actor, "qradar.domain.create", write, entity_type="domain",
                        entity_id=domain_id, request_id=request_id)

    def update_domain(self, actor, instance_id, domain_id, changes, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        domain_id = _required_uuid(domain_id, "Domain not found")
        changes = self._changes(changes, {"name", "description", "retention_days", "status"})

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            if db.execute("SELECT 1 FROM domains WHERE id=? AND instance_id=?", (domain_id, instance_id)).fetchone() is None:
                raise ContextError(404, "Domain not found", "NOT_FOUND")
            values = {}
            if "name" in changes:
                values["name"] = _text(changes["name"], "name", 200)
            if "description" in changes:
                if not isinstance(changes["description"], str) or len(changes["description"]) > 1000:
                    raise ContextError(422, "Invalid description", "VALIDATION")
                values["description"] = changes["description"]
            if "retention_days" in changes:
                values["retention_days"] = _retention(changes["retention_days"])
            if "status" in changes:
                values["status"] = _status(changes["status"])
            return self._update_row(db, "domains", domain_id, "QRadar domain", values)
        return self.run(actor, "qradar.domain.update", write, entity_type="domain",
                        entity_id=domain_id, request_id=request_id)

    def create_log_source(self, actor, instance_id, name, dsm_name, dsm_version=None,
                          vendor=None, product=None, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        name = _text(name, "name", 200)
        dsm_name = _text(dsm_name, "dsm_name", 200)
        dsm_version = _optional_text(dsm_version, "dsm_version", 80)
        vendor = _optional_text(vendor, "vendor", 120)
        product = _optional_text(product, "product", 120)
        log_source_id, now = str(uuid4()), self.now()

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            try:
                db.execute("INSERT INTO log_source_types VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (log_source_id, instance_id, name, dsm_name, dsm_version, vendor, product,
                            "ACTIVE", now, actor, now))
            except sqlite3.IntegrityError as error:
                raise ContextError(409, "QRadar log source already exists", "CONFLICT") from error
            return dict(db.execute("SELECT * FROM log_source_types WHERE id=?", (log_source_id,)).fetchone())
        return self.run(actor, "qradar.log_source.create", write, entity_type="log_source_type",
                        entity_id=log_source_id, request_id=request_id)

    def update_log_source(self, actor, instance_id, log_source_type_id, changes, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        log_source_type_id = _required_uuid(log_source_type_id, "Log source not found")
        changes = self._changes(changes, {"name", "dsm_name", "dsm_version", "vendor", "product", "status"})

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            if db.execute("SELECT 1 FROM log_source_types WHERE id=? AND instance_id=?",
                          (log_source_type_id, instance_id)).fetchone() is None:
                raise ContextError(404, "Log source not found", "NOT_FOUND")
            values = {}
            for field, maximum in (("name", 200), ("dsm_name", 200), ("dsm_version", 80),
                                   ("vendor", 120), ("product", 120)):
                if field in changes:
                    values[field] = _optional_text(changes[field], field, maximum) if field in (
                        "dsm_version", "vendor", "product") else _text(changes[field], field, maximum)
            if "status" in changes:
                values["status"] = _status(changes["status"])
            return self._update_row(db, "log_source_types", log_source_type_id, "QRadar log source", values)
        return self.run(actor, "qradar.log_source.update", write, entity_type="log_source_type",
                        entity_id=log_source_type_id, request_id=request_id)

    def create_event_category(self, actor, instance_id, category_key, name, parent_key=None, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        category_key = _text(category_key, "category_key", 120)
        name = _text(name, "name", 200)
        parent_key = _optional_text(parent_key, "parent_key", 120)
        category_id, now = str(uuid4()), self.now()

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            try:
                db.execute("INSERT INTO event_categories VALUES(?,?,?,?,?,?,?,?,?)",
                           (category_id, instance_id, category_key, name, parent_key, "ACTIVE", now, actor, now))
            except sqlite3.IntegrityError as error:
                raise ContextError(409, "QRadar event category already exists", "CONFLICT") from error
            return dict(db.execute("SELECT * FROM event_categories WHERE id=?", (category_id,)).fetchone())
        return self.run(actor, "qradar.event_category.create", write, entity_type="event_category",
                        entity_id=category_id, request_id=request_id)

    def update_event_category(self, actor, instance_id, category_id, changes, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        category_id = _required_uuid(category_id, "Event category not found")
        changes = self._changes(changes, {"category_key", "name", "parent_key", "status"})

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            if db.execute("SELECT 1 FROM event_categories WHERE id=? AND instance_id=?",
                          (category_id, instance_id)).fetchone() is None:
                raise ContextError(404, "Event category not found", "NOT_FOUND")
            values = {}
            if "category_key" in changes:
                values["category_key"] = _text(changes["category_key"], "category_key", 120)
            if "name" in changes:
                values["name"] = _text(changes["name"], "name", 200)
            if "parent_key" in changes:
                values["parent_key"] = _optional_text(changes["parent_key"], "parent_key", 120)
            if "status" in changes:
                values["status"] = _status(changes["status"])
            return self._update_row(db, "event_categories", category_id, "QRadar event category", values)
        return self.run(actor, "qradar.event_category.update", write, entity_type="event_category",
                        entity_id=category_id, request_id=request_id)

    def create_custom_property(self, actor, instance_id, name, description="", request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        name = _text(name, "name", 200)
        if not isinstance(description, str) or len(description) > 1000:
            raise ContextError(422, "Invalid description", "VALIDATION")
        property_id, now = str(uuid4()), self.now()

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            try:
                db.execute("INSERT INTO custom_properties VALUES(?,?,?,?,?,?,?,?)",
                           (property_id, instance_id, name, description, "ACTIVE", now, actor, now))
            except sqlite3.IntegrityError as error:
                raise ContextError(409, "QRadar custom property already exists", "CONFLICT") from error
            return dict(db.execute("SELECT * FROM custom_properties WHERE id=?", (property_id,)).fetchone())
        return self.run(actor, "qradar.custom_property.create", write, entity_type="custom_property",
                        entity_id=property_id, request_id=request_id)

    def update_custom_property(self, actor, instance_id, property_id, changes, request_id=None):
        instance_id = _required_uuid(instance_id, "Instance not found")
        property_id = _required_uuid(property_id, "Custom property not found")
        changes = self._changes(changes, {"name", "description", "status"})

        def write(db, rid):
            self.admin(actor)
            self._instance_row(db, instance_id)
            if db.execute("SELECT 1 FROM custom_properties WHERE id=? AND instance_id=?",
                          (property_id, instance_id)).fetchone() is None:
                raise ContextError(404, "Custom property not found", "NOT_FOUND")
            values = {}
            if "name" in changes:
                values["name"] = _text(changes["name"], "name", 200)
            if "description" in changes:
                if not isinstance(changes["description"], str) or len(changes["description"]) > 1000:
                    raise ContextError(422, "Invalid description", "VALIDATION")
                values["description"] = changes["description"]
            if "status" in changes:
                values["status"] = _status(changes["status"])
            return self._update_row(db, "custom_properties", property_id, "QRadar custom property", values)
        return self.run(actor, "qradar.custom_property.update", write, entity_type="custom_property",
                        entity_id=property_id, request_id=request_id)

    # --- Inventory revisions --------------------------------------------

    def _active(self, db, table, row_id, label):
        row = db.execute("SELECT * FROM " + table + " WHERE id=? AND status='ACTIVE'", (row_id,)).fetchone()
        if row is None:
            raise ContextError(422, "Unknown or inactive QRadar " + label + " reference", "VALIDATION")
        return row

    def _payload(self, db, body):
        body = _mapping(body, "inventory revision", {"source_note", "bindings", "log_sources",
                                                     "event_categories", "field_mappings", "telemetry"})
        source_note = _text(body.get("source_note"), "source_note", 2000)
        bindings, seen_domains = [], set()
        for entry in _items(body.get("bindings", []), "bindings"):
            entry = _mapping(entry, "binding", {"instance_id", "domain_id"})
            instance_id = _canonical_uuid(entry.get("instance_id"))
            domain_id = _canonical_uuid(entry.get("domain_id"))
            if instance_id is None or domain_id is None or domain_id in seen_domains:
                raise ContextError(422, "Invalid binding reference", "VALIDATION")
            instance = self._active(db, "instances", instance_id, "instance")
            domain = db.execute("SELECT * FROM domains WHERE id=? AND instance_id=? AND status='ACTIVE'",
                                (domain_id, instance_id)).fetchone()
            if domain is None:
                raise ContextError(422, "Unknown or inactive QRadar domain reference", "VALIDATION")
            seen_domains.add(domain_id)
            bindings.append({"instance_id": instance_id, "instance_name": instance["display_name"],
                             "domain_id": domain_id, "domain_name": domain["name"]})

        log_sources, seen_sources = [], set()
        for entry in _items(body.get("log_sources", []), "log_sources"):
            entry = _mapping(entry, "log source", {"log_source_type_id"})
            log_source_id = _canonical_uuid(entry.get("log_source_type_id"))
            if log_source_id is None or log_source_id in seen_sources:
                raise ContextError(422, "Invalid log source reference", "VALIDATION")
            source = self._active(db, "log_source_types", log_source_id, "log source")
            seen_sources.add(log_source_id)
            log_sources.append({"instance_id": source["instance_id"], "log_source_type_id": log_source_id,
                                "log_source_name": source["name"], "dsm_name": source["dsm_name"],
                                "dsm_version": source["dsm_version"]})

        categories, seen_categories = [], set()
        for entry in _items(body.get("event_categories", []), "event_categories"):
            entry = _mapping(entry, "event category", {"event_category_id"})
            category_id = _canonical_uuid(entry.get("event_category_id"))
            if category_id is None or category_id in seen_categories:
                raise ContextError(422, "Invalid event category reference", "VALIDATION")
            category = self._active(db, "event_categories", category_id, "event category")
            seen_categories.add(category_id)
            categories.append({"event_category_id": category_id, "category_key": category["category_key"],
                               "name": category["name"]})

        mappings, seen_mappings = [], set()
        for entry in _items(body.get("field_mappings", []), "field_mappings"):
            entry = _mapping(entry, "field mapping", {"instance_id", "concept", "qradar_field", "field_kind"})
            instance_id = _canonical_uuid(entry.get("instance_id"))
            concept = entry.get("concept")
            qradar_field = _text(entry.get("qradar_field"), "qradar_field", 200)
            field_kind = entry.get("field_kind")
            if instance_id is None or concept not in CONCEPTS or field_kind not in FIELD_KINDS:
                raise ContextError(422, "Invalid field mapping", "VALIDATION")
            key = (instance_id, concept, qradar_field)
            if key in seen_mappings:
                raise ContextError(422, "Duplicate field mapping", "VALIDATION")
            self._active(db, "instances", instance_id, "instance")
            if field_kind == "CUSTOM_PROPERTY" and db.execute(
                    "SELECT 1 FROM custom_properties WHERE instance_id=? AND name=? AND status='ACTIVE'",
                    (instance_id, qradar_field)).fetchone() is None:
                raise ContextError(422, "Unknown or inactive custom property reference", "VALIDATION")
            seen_mappings.add(key)
            mappings.append({"instance_id": instance_id, "concept": concept, "qradar_field": qradar_field,
                             "field_kind": field_kind})

        telemetry, seen_observations = [], set()
        for entry in _items(body.get("telemetry", []), "telemetry"):
            entry = _mapping(entry, "telemetry", {"instance_id", "domain_id", "log_source_type_id",
                                                  "event_category_id", "state", "retention_days",
                                                  "observed_from", "observed_to", "note"})
            instance_id = _canonical_uuid(entry.get("instance_id"))
            domain_id = _canonical_uuid(entry.get("domain_id"))
            log_source_id = _canonical_uuid(entry.get("log_source_type_id"))
            raw_category = entry.get("event_category_id")
            category_id = _canonical_uuid(raw_category) if raw_category is not None else None
            state = entry.get("state")
            retention_days = _retention(entry.get("retention_days"))
            observed_from = _iso_date(entry.get("observed_from"))
            observed_to = _iso_date(entry.get("observed_to"))
            note = entry.get("note", "")
            if not isinstance(note, str) or len(note.strip()) > 2000:
                raise ContextError(422, "Invalid telemetry note", "VALIDATION")
            note = note.strip()
            if state not in TELEMETRY_STATES or instance_id is None or domain_id is None or log_source_id is None:
                raise ContextError(422, "Invalid telemetry observation", "VALIDATION")
            if raw_category is not None and category_id is None:
                raise ContextError(422, "Invalid event category reference", "VALIDATION")
            if state in ("PARTIAL", "UNAVAILABLE") and not note:
                raise ContextError(422, "Telemetry note required", "VALIDATION")
            if observed_from and observed_to and observed_from > observed_to:
                raise ContextError(422, "Invalid observation window", "VALIDATION")
            binding = next((row for row in bindings
                            if row["instance_id"] == instance_id and row["domain_id"] == domain_id), None)
            source = self._active(db, "log_source_types", log_source_id, "log source")
            if binding is None or source["instance_id"] != instance_id:
                raise ContextError(422, "Telemetry does not match the bound domain and instance", "VALIDATION")
            if category_id is not None:
                self._active(db, "event_categories", category_id, "event category")
            observation = (instance_id, domain_id, log_source_id, category_id or "")
            if observation in seen_observations:
                raise ContextError(422, "Duplicate telemetry observation", "VALIDATION")
            seen_observations.add(observation)
            telemetry.append({"instance_id": instance_id, "domain_id": domain_id,
                              "log_source_type_id": log_source_id, "event_category_id": category_id,
                              "state": state, "retention_days": retention_days,
                              "observed_from": observed_from, "observed_to": observed_to, "note": note})
        return {"source_note": source_note, "bindings": bindings, "log_sources": log_sources,
                "event_categories": categories, "field_mappings": mappings, "telemetry": telemetry}

    @staticmethod
    def _hash_payload(rows):
        return {
            "source_note": rows["source_note"],
            "bindings": sorted(({"instance_id": row["instance_id"], "instance_name": row["instance_name"],
                                 "domain_id": row["domain_id"], "domain_name": row["domain_name"]}
                                for row in rows["bindings"]), key=lambda row: (row["domain_id"], row["instance_id"])),
            "log_sources": sorted(({"instance_id": row["instance_id"],
                                    "log_source_type_id": row["log_source_type_id"],
                                    "log_source_name": row["log_source_name"], "dsm_name": row["dsm_name"],
                                    "dsm_version": row["dsm_version"]} for row in rows["log_sources"]),
                                  key=lambda row: row["log_source_type_id"]),
            "event_categories": sorted(({"event_category_id": row["event_category_id"],
                                         "category_key": row["category_key"], "name": row["name"]}
                                        for row in rows["event_categories"]),
                                       key=lambda row: row["event_category_id"]),
            "field_mappings": sorted(({"instance_id": row["instance_id"], "concept": row["concept"],
                                       "qradar_field": row["qradar_field"], "field_kind": row["field_kind"]}
                                      for row in rows["field_mappings"]),
                                     key=lambda row: (row["instance_id"], row["concept"], row["qradar_field"])),
            "telemetry": sorted(({"instance_id": row["instance_id"], "domain_id": row["domain_id"],
                                  "log_source_type_id": row["log_source_type_id"],
                                  "event_category_id": row["event_category_id"], "state": row["state"],
                                  "retention_days": row["retention_days"],
                                  "observed_from": row["observed_from"], "observed_to": row["observed_to"],
                                  "note": row["note"]} for row in rows["telemetry"]),
                                key=lambda row: (row["instance_id"], row["domain_id"],
                                                 row["log_source_type_id"], row["event_category_id"] or "")),
        }

    def _stored_rows(self, db, revision_id, source_note):
        rows = {
            "source_note": source_note,
            "bindings": [dict(row) for row in db.execute("SELECT * FROM revision_bindings WHERE revision_id=?", (revision_id,))],
            "log_sources": [dict(row) for row in db.execute("SELECT * FROM revision_log_sources WHERE revision_id=?", (revision_id,))],
            "event_categories": [dict(row) for row in db.execute("SELECT * FROM revision_categories WHERE revision_id=?", (revision_id,))],
            "field_mappings": [dict(row) for row in db.execute("SELECT * FROM revision_field_mappings WHERE revision_id=?", (revision_id,))],
            "telemetry": [dict(row) for row in db.execute("SELECT * FROM revision_telemetry WHERE revision_id=?", (revision_id,))],
        }
        return rows

    def _revision(self, db, revision_id):
        revision = dict(db.execute("SELECT * FROM inventory_revisions WHERE id=?", (revision_id,)).fetchone())
        rows = self._stored_rows(db, revision_id, revision["source_note"])
        revision["bindings"] = rows["bindings"]
        revision["log_sources"] = rows["log_sources"]
        revision["event_categories"] = rows["event_categories"]
        revision["field_mappings"] = rows["field_mappings"]
        revision["telemetry"] = rows["telemetry"]
        return revision

    @staticmethod
    def _summary(row):
        return {key: row[key] for key in ("id", "revision", "status", "created_at", "created_by", "verified_at")}

    def _revision_row(self, db, customer_id, revision_id):
        row = db.execute("SELECT * FROM inventory_revisions WHERE id=? AND customer_id=?",
                         (revision_id, customer_id)).fetchone()
        if row is None:
            raise ContextError(404, "Inventory revision not found", "NOT_FOUND")
        return row

    def create_inventory_revision(self, actor, customer_id, body, request_id=None):
        revision_id = str(uuid4())

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "INVENTORY_MANAGE")
            rows = self._payload(db, body)
            customer = _canonical_uuid(customer_id)
            number = db.execute("SELECT coalesce(max(revision),0)+1 FROM inventory_revisions WHERE customer_id=?",
                                (customer,)).fetchone()[0]
            content_hash = _content_hash(self._hash_payload(rows))
            db.execute("INSERT INTO inventory_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (revision_id, customer, number, "DRAFT", rows["source_note"], content_hash,
                        self.now(), actor, None, None, None))
            for row in rows["bindings"]:
                db.execute("INSERT INTO revision_bindings VALUES(?,?,?,?,?)",
                           (revision_id, row["instance_id"], row["instance_name"],
                            row["domain_id"], row["domain_name"]))
            for row in rows["log_sources"]:
                db.execute("INSERT INTO revision_log_sources VALUES(?,?,?,?,?,?)",
                           (revision_id, row["instance_id"], row["log_source_type_id"],
                            row["log_source_name"], row["dsm_name"], row["dsm_version"]))
            for row in rows["event_categories"]:
                db.execute("INSERT INTO revision_categories VALUES(?,?,?,?)",
                           (revision_id, row["event_category_id"], row["category_key"], row["name"]))
            for row in rows["field_mappings"]:
                db.execute("INSERT INTO revision_field_mappings(revision_id,instance_id,concept,qradar_field,field_kind) VALUES(?,?,?,?,?)",
                           (revision_id, row["instance_id"], row["concept"], row["qradar_field"], row["field_kind"]))
            for row in rows["telemetry"]:
                db.execute("INSERT INTO revision_telemetry VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (revision_id, row["instance_id"], row["domain_id"], row["log_source_type_id"],
                            row["event_category_id"], row["state"], row["retention_days"],
                            row["observed_from"], row["observed_to"], row["note"]))
            return self._revision(db, revision_id)
        return self.run(actor, "inventory.revision.create", write, customer_id=customer_id,
                        entity_type="inventory_revision", entity_id=revision_id, request_id=request_id)

    def list_inventory_revisions(self, actor, customer_id, limit=50, offset=0, request_id=None):
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100 or offset < 0:
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            total = db.execute("SELECT count(*) FROM inventory_revisions WHERE customer_id=?", (customer,)).fetchone()[0]
            rows = db.execute("SELECT * FROM inventory_revisions WHERE customer_id=? ORDER BY revision DESC LIMIT ? OFFSET ?",
                              (customer, limit, offset)).fetchall()
            return {"items": [self._summary(row) for row in rows], "total": total}
        return self.run(actor, "inventory.revision.list", read, customer_id=customer_id,
                        entity_type="customer", request_id=request_id)

    def get_inventory_revision(self, actor, customer_id, revision_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            identifier = _required_uuid(revision_id, "Inventory revision not found")
            self._revision_row(db, _canonical_uuid(customer_id), identifier)
            return self._revision(db, identifier)
        return self.run(actor, "inventory.revision.read", read, customer_id=customer_id,
                        entity_type="inventory_revision", entity_id=_canonical_uuid(revision_id),
                        request_id=request_id)

    def get_inventory(self, actor, customer_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            verified = db.execute("SELECT * FROM inventory_revisions WHERE customer_id=? AND status='VERIFIED' "
                                  "ORDER BY revision DESC LIMIT 1", (customer,)).fetchone()
            draft = db.execute("SELECT * FROM inventory_revisions WHERE customer_id=? AND status='DRAFT' "
                               "ORDER BY revision DESC LIMIT 1", (customer,)).fetchone()
            reference = verified or draft
            if reference is None:
                counts = {"bindings": 0, "log_sources": 0, "field_mappings": 0, "verified_field_mappings": 0}
            else:
                revision_id = reference["id"]
                counts = {
                    "bindings": db.execute("SELECT count(*) FROM revision_bindings WHERE revision_id=?", (revision_id,)).fetchone()[0],
                    "log_sources": db.execute("SELECT count(*) FROM revision_log_sources WHERE revision_id=?", (revision_id,)).fetchone()[0],
                    "field_mappings": db.execute("SELECT count(*) FROM revision_field_mappings WHERE revision_id=?", (revision_id,)).fetchone()[0],
                    "verified_field_mappings": db.execute("SELECT count(*) FROM revision_field_mappings WHERE revision_id=? AND verification_status='VERIFIED'", (revision_id,)).fetchone()[0],
                }
            if verified is None:
                state, verified_id, age = ("DRAFT_ONLY" if draft is not None else "NONE"), None, None
            else:
                age = max(0, (self._now().date() - datetime.fromisoformat(verified["verified_at"]).date()).days)
                state, verified_id = ("VERIFIED" if age <= self.max_age_days else "STALE"), verified["id"]
            rows = db.execute("SELECT * FROM inventory_revisions WHERE customer_id=? ORDER BY revision DESC",
                              (customer,)).fetchall()
            return {"customer_id": customer, "state": state, "verified_revision_id": verified_id,
                    "verified_age_days": age, "max_age_days": self.max_age_days, "counts": counts,
                    "revisions": [self._summary(row) for row in rows]}
        return self.run(actor, "inventory.read", read, customer_id=customer_id,
                        entity_type="customer", request_id=request_id)

    def verify_inventory_revision(self, actor, customer_id, revision_id, decision, note,
                                  verified_mappings=(), rejected_mappings=(), request_id=None):
        note = _text(note, "verification note", 2000)
        if decision not in ("VERIFIED", "REJECTED"):
            raise ContextError(422, "Invalid verification decision", "VALIDATION")

        def mapping_ref(entry, with_note):
            allowed = {"instance_id", "concept", "qradar_field"}
            if with_note:
                allowed.add("note")
            entry = _mapping(entry, "mapping decision", allowed)
            instance_id = _canonical_uuid(entry.get("instance_id"))
            concept = entry.get("concept")
            qradar_field = _text(entry.get("qradar_field"), "qradar_field", 200)
            if instance_id is None or concept not in CONCEPTS:
                raise ContextError(422, "Invalid mapping decision", "VALIDATION")
            mapping_note = _text(entry.get("note"), "mapping note", 2000) if with_note else None
            return (instance_id, concept, qradar_field), mapping_note

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "INVENTORY_VERIFY")
            identifier = _required_uuid(revision_id, "Inventory revision not found")
            row = self._revision_row(db, _canonical_uuid(customer_id), identifier)
            if row["status"] != "DRAFT":
                raise ContextError(409, "Inventory revision is not a draft", "CONFLICT")
            if row["created_by"] == actor:
                raise ContextError(403, "Separation of duties required", "SEPARATION_OF_DUTIES")
            verified = [mapping_ref(entry, False) for entry in _items(list(verified_mappings), "verified_mappings")]
            rejected = [mapping_ref(entry, True) for entry in _items(list(rejected_mappings), "rejected_mappings")]
            keys = [key for key, _ in verified] + [key for key, _ in rejected]
            if len(keys) != len(set(keys)):
                raise ContextError(422, "A mapping appears twice in the decision", "VALIDATION")
            existing = {(m["instance_id"], m["concept"], m["qradar_field"]) for m in
                        db.execute("SELECT instance_id, concept, qradar_field FROM revision_field_mappings WHERE revision_id=?",
                                   (identifier,))}
            if any(key not in existing for key in keys):
                raise ContextError(422, "Unknown field mapping in revision", "VALIDATION")
            stored = self._stored_rows(db, identifier, row["source_note"])
            if _content_hash(self._hash_payload(stored)) != row["content_hash"]:
                raise ContextError(409, "Inventory revision content hash mismatch", "CONFLICT")
            if decision == "VERIFIED":
                timestamp = self.now()
                for key, _ in verified:
                    db.execute("UPDATE revision_field_mappings SET verification_status='VERIFIED',verified_by=?,verified_at=?,verification_note=NULL "
                               "WHERE revision_id=? AND instance_id=? AND concept=? AND qradar_field=?",
                               (actor, timestamp, identifier, *key))
                for key, mapping_note in rejected:
                    db.execute("UPDATE revision_field_mappings SET verification_status='REJECTED',verified_by=?,verified_at=?,verification_note=? "
                               "WHERE revision_id=? AND instance_id=? AND concept=? AND qradar_field=?",
                               (actor, timestamp, mapping_note, identifier, *key))
            updated = db.execute("UPDATE inventory_revisions SET status=?,verified_at=?,verified_by=?,verification_note=? "
                                 "WHERE id=? AND status='DRAFT'",
                                 (decision, self.now(), actor, note, identifier))
            if updated.rowcount != 1:
                raise ContextError(409, "Inventory revision is not a draft", "CONFLICT")
            result = self._revision(db, identifier)
            counts = {status.lower(): db.execute(
                "SELECT count(*) FROM revision_field_mappings WHERE revision_id=? AND verification_status=?",
                (identifier, status)).fetchone()[0] for status in MAPPING_STATUSES}
            result["mapping_counts"] = {"verified": counts["verified"], "rejected": counts["rejected"],
                                        "unverified": counts["unverified"]}
            return result
        return self.run(actor, "inventory.revision.verify", write, customer_id=customer_id,
                        entity_type="inventory_revision", entity_id=_canonical_uuid(revision_id),
                        request_id=request_id)

    # --- PIRs ------------------------------------------------------------

    @staticmethod
    def _pir_revision_view(row):
        return {key: row[key] for key in (
            "id", "pir_id", "revision", "decision", "question", "owner_user_id", "priority",
            "valid_from", "valid_until", "review_interval_days", "rationale", "approval_state",
            "created_at", "created_by", "approved_at", "approved_by", "approval_note")}

    def _pir_status(self, row, revision):
        if row["retired_at"] is not None:
            return "RETIRED"
        if revision is None or revision["approved_at"] is None:
            return "DRAFT"
        today = self._now().date()
        if today < date.fromisoformat(revision["valid_from"]):
            return "SCHEDULED"
        if today > date.fromisoformat(revision["valid_until"]):
            return "EXPIRED"
        return "ACTIVE"

    @staticmethod
    def _pir_next_review(revision):
        if revision is None or revision["approved_at"] is None:
            return None
        approved = datetime.fromisoformat(revision["approved_at"]).date()
        return (approved + timedelta(days=revision["review_interval_days"])).isoformat()

    def _pir_views(self, db, rows):
        if not rows:
            return []
        pir_ids = [row["id"] for row in rows]
        holders = ",".join("?" * len(pir_ids))
        active_ids = [row["active_revision_id"] for row in rows if row["active_revision_id"] is not None]
        active_by_id = {}
        if active_ids:
            active_holders = ",".join("?" * len(active_ids))
            active_by_id = {revision["id"]: revision for revision in db.execute(
                "SELECT * FROM pir_revisions WHERE pir_id IN (" + holders + ") AND id IN ("
                + active_holders + ")", (*pir_ids, *active_ids))}
        latest_by_pir = {revision["pir_id"]: revision for revision in db.execute(
            "SELECT * FROM (SELECT pir_revisions.*, ROW_NUMBER() OVER (PARTITION BY pir_id "
            "ORDER BY revision DESC) AS position FROM pir_revisions WHERE pir_id IN (" + holders + ")) "
            "WHERE position=1", pir_ids)}
        totals = {revision["pir_id"]: revision["total"] for revision in db.execute(
            "SELECT pir_id,count(*) AS total FROM pir_revisions WHERE pir_id IN (" + holders + ") "
            "GROUP BY pir_id", pir_ids)}
        today = self._now().date()
        views = []
        for row in rows:
            active = active_by_id.get(row["active_revision_id"])
            latest = latest_by_pir.get(row["id"])
            status = self._pir_status(row, active)
            next_review_at = self._pir_next_review(active)
            overdue = (status in ("ACTIVE", "SCHEDULED") and next_review_at is not None
                       and today > date.fromisoformat(next_review_at))
            view = {key: row[key] for key in ("id", "customer_id", "active_revision_id", "retired_at",
                                              "retired_by", "created_at", "created_by")}
            view.update({
                "status": status, "next_review_at": next_review_at, "review_overdue": overdue,
                "active_revision": self._pir_revision_view(active) if active is not None else None,
                "latest_revision": self._pir_revision_view(latest) if latest is not None else None,
                "revisions_total": totals.get(row["id"], 0),
            })
            views.append(view)
        return views

    def _pir_view(self, db, row):
        return self._pir_views(db, [row])[0]

    def _pir_row(self, db, customer_id, pir_id):
        identifier = _required_uuid(pir_id, "PIR not found")
        row = db.execute("SELECT * FROM pirs WHERE id=? AND customer_id=?", (identifier, customer_id)).fetchone()
        if row is None:
            raise ContextError(404, "PIR not found", "NOT_FOUND")
        return row

    def _pir_payload(self, body):
        body = _mapping(body, "PIR revision", {"decision", "question", "owner_user_id", "priority",
                                               "valid_from", "valid_until", "review_interval_days",
                                               "rationale"})
        decision = _text(body.get("decision"), "decision", 500)
        question = _text(body.get("question"), "question", 2000)
        rationale = _text(body.get("rationale"), "rationale", 2000)
        priority = body.get("priority")
        if priority not in PIR_PRIORITIES:
            raise ContextError(422, "Invalid priority", "VALIDATION")
        valid_from = _iso_date(body.get("valid_from"))
        valid_until = _iso_date(body.get("valid_until"))
        if valid_from is None or valid_until is None or valid_until < valid_from:
            raise ContextError(422, "Invalid validity window", "VALIDATION")
        interval = body.get("review_interval_days")
        if isinstance(interval, bool) or not isinstance(interval, int) or not 1 <= interval <= 365:
            raise ContextError(422, "Invalid review_interval_days", "VALIDATION")
        return {"decision": decision, "question": question, "rationale": rationale,
                "priority": priority, "valid_from": valid_from, "valid_until": valid_until,
                "review_interval_days": interval, "owner_user_id": body.get("owner_user_id")}

    def _pir_owner(self, actor, customer_id, owner_user_id):
        if owner_user_id is None:
            return actor
        if not isinstance(owner_user_id, str) or not owner_user_id:
            raise ContextError(422, "Active workforce target required", "VALIDATION")
        self.target_user(owner_user_id)
        if owner_user_id == actor:
            return actor
        if self.user(actor)["role"] != "admin" or self.grant_lookup is None:
            raise ContextError(403, "Owner grant unverifiable", "OWNER_GRANT_UNVERIFIABLE")
        metadata = self.grant_lookup(actor)
        grants = metadata.get("grants", []) if isinstance(metadata, dict) else []
        if not any(grant.get("customer_id") == customer_id and grant.get("user_id") == owner_user_id
                   and grant.get("revoked_at") is None for grant in grants):
            raise ContextError(403, "Owner grant unverifiable", "OWNER_GRANT_UNVERIFIABLE")
        return owner_user_id

    def _insert_pir_revision(self, db, revision_id, pir_id, number, fields, owner, actor):
        db.execute("INSERT INTO pir_revisions(id,pir_id,revision,decision,question,owner_user_id,priority,"
                   "valid_from,valid_until,review_interval_days,rationale,approval_state,created_at,created_by) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (revision_id, pir_id, number, fields["decision"], fields["question"], owner,
                    fields["priority"], fields["valid_from"], fields["valid_until"],
                    fields["review_interval_days"], fields["rationale"], "DRAFT", self.now(), actor))
        return db.execute("SELECT * FROM pir_revisions WHERE id=?", (revision_id,)).fetchone()

    def create_pir(self, actor, customer_id, body, request_id=None):
        pir_id, revision_id = str(uuid4()), str(uuid4())

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "PIR_MANAGE")
            customer = _canonical_uuid(customer_id)
            fields = self._pir_payload(body)
            owner = self._pir_owner(actor, customer, fields["owner_user_id"])
            db.execute("INSERT INTO pirs(id,customer_id,created_at,created_by) VALUES(?,?,?,?)",
                       (pir_id, customer, self.now(), actor))
            revision = self._insert_pir_revision(db, revision_id, pir_id, 1, fields, owner, actor)
            view = self._pir_view(db, db.execute("SELECT * FROM pirs WHERE id=?", (pir_id,)).fetchone())
            view["revision"] = self._pir_revision_view(revision)
            return view
        return self.run(actor, "pir.create", write, customer_id=customer_id, entity_type="pir",
                        entity_id=pir_id, revision=1, request_id=request_id)

    def create_pir_revision(self, actor, customer_id, pir_id, body, request_id=None):
        revision_id = str(uuid4())
        audit_fields = {}

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "PIR_MANAGE")
            customer = _canonical_uuid(customer_id)
            pir = self._pir_row(db, customer, pir_id)
            if pir["retired_at"] is not None:
                raise ContextError(409, "PIR is retired", "CONFLICT")
            fields = self._pir_payload(body)
            owner = self._pir_owner(actor, customer, fields["owner_user_id"])
            number = db.execute("SELECT coalesce(max(revision),0)+1 FROM pir_revisions WHERE pir_id=?",
                                (pir["id"],)).fetchone()[0]
            revision = self._insert_pir_revision(db, revision_id, pir["id"], number, fields, owner, actor)
            audit_fields.update(entity_id=revision["id"], revision=number)
            view = self._pir_view(db, pir)
            view["revision"] = self._pir_revision_view(revision)
            return view
        return self.run(actor, "pir.revision.create", write, customer_id=customer_id,
                        entity_type="pir_revision", entity_id=_canonical_uuid(pir_id),
                        request_id=request_id, audit_fields=audit_fields)

    def list_pirs(self, actor, customer_id, status=None, limit=50, offset=0, request_id=None):
        if status is not None and status not in PIR_STATUSES:
            raise ContextError(422, "Invalid PIR status filter", "VALIDATION")
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            rows = db.execute("SELECT * FROM pirs WHERE customer_id=? ORDER BY created_at DESC, id",
                              (_canonical_uuid(customer_id),)).fetchall()
            views = self._pir_views(db, rows)
            if status is not None:
                views = [view for view in views if view["status"] == status]
            return {"items": views[offset:offset + limit], "total": len(views)}
        return self.run(actor, "pir.list", read, customer_id=customer_id, entity_type="customer",
                        request_id=request_id)

    def get_pir(self, actor, customer_id, pir_id, request_id=None):
        def read(db, rid):
            self._open(actor, customer_id, rid)
            return self._pir_view(db, self._pir_row(db, _canonical_uuid(customer_id), pir_id))
        return self.run(actor, "pir.read", read, customer_id=customer_id, entity_type="pir",
                        entity_id=_canonical_uuid(pir_id), request_id=request_id)

    def list_pir_revisions(self, actor, customer_id, pir_id, limit=50, offset=0, request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")

        def read(db, rid):
            self._open(actor, customer_id, rid)
            pir = self._pir_row(db, _canonical_uuid(customer_id), pir_id)
            total = db.execute("SELECT count(*) FROM pir_revisions WHERE pir_id=?", (pir["id"],)).fetchone()[0]
            rows = db.execute("SELECT * FROM pir_revisions WHERE pir_id=? ORDER BY revision DESC LIMIT ? OFFSET ?",
                              (pir["id"], limit, offset)).fetchall()
            return {"items": [self._pir_revision_view(row) for row in rows], "total": total}
        return self.run(actor, "pir.revisions.list", read, customer_id=customer_id, entity_type="pir",
                        entity_id=_canonical_uuid(pir_id), request_id=request_id)

    def activate_pir_revision(self, actor, customer_id, pir_id, revision_id, approval_note=None,
                              request_id=None):
        audit_fields = {}

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "PIR_APPROVE")
            note = approval_note
            if note is not None:
                if not isinstance(note, str) or len(note) > 2000:
                    raise ContextError(422, "Invalid approval note", "VALIDATION")
                note = note.strip() or None
            customer = _canonical_uuid(customer_id)
            pir = self._pir_row(db, customer, pir_id)
            if pir["retired_at"] is not None:
                raise ContextError(409, "PIR is retired", "CONFLICT")
            identifier = _canonical_uuid(revision_id)
            revision = (db.execute("SELECT * FROM pir_revisions WHERE id=? AND pir_id=?",
                                   (identifier, pir["id"])).fetchone() if identifier else None)
            if revision is None:
                raise ContextError(409, "PIR revision not found in this PIR", "CONFLICT")
            audit_fields.update(entity_id=revision["id"], revision=revision["revision"])
            if revision["approval_state"] == "APPROVED":
                raise ContextError(409, "PIR revision is already approved", "CONFLICT")
            if revision["created_by"] == actor:
                raise ContextError(403, "Separation of duties required", "SEPARATION_OF_DUTIES")
            if self._now().date() > date.fromisoformat(revision["valid_until"]):
                raise ContextError(409, "PIR revision is expired", "CONFLICT")
            db.execute("UPDATE pirs SET active_revision_id=? WHERE id=?", (revision["id"], pir["id"]))
            updated = db.execute("UPDATE pir_revisions SET approval_state='APPROVED',approved_at=?,"
                                 "approved_by=?,approval_note=? WHERE id=? AND approval_state='DRAFT'",
                                 (self.now(), actor, note, revision["id"]))
            if updated.rowcount != 1:
                raise ContextError(409, "PIR revision is already approved", "CONFLICT")
            view = self._pir_view(db, db.execute("SELECT * FROM pirs WHERE id=?", (pir["id"],)).fetchone())
            return {"pir_id": pir["id"], "customer_id": customer, "status": view["status"],
                    "revision_id": revision["id"], "active_revision_id": view["active_revision_id"],
                    "previous_revision_id": pir["active_revision_id"],
                    "next_review_at": view["next_review_at"], "review_overdue": view["review_overdue"]}
        return self.run(actor, "pir.revision.activate", write, customer_id=customer_id,
                        entity_type="pir_revision", entity_id=_canonical_uuid(pir_id),
                        request_id=request_id, audit_fields=audit_fields)

    def retire_pir(self, actor, customer_id, pir_id, request_id=None):
        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "PIR_APPROVE")
            pir = self._pir_row(db, _canonical_uuid(customer_id), pir_id)
            if pir["retired_at"] is not None:
                raise ContextError(409, "PIR is already retired", "CONFLICT")
            db.execute("UPDATE pirs SET retired_at=?,retired_by=? WHERE id=?",
                       (self.now(), actor, pir["id"]))
            return self._pir_view(db, db.execute("SELECT * FROM pirs WHERE id=?", (pir["id"],)).fetchone())
        return self.run(actor, "pir.retire", write, customer_id=customer_id, entity_type="pir",
                        entity_id=_canonical_uuid(pir_id), request_id=request_id)

    # --- Relevance assessments ------------------------------------------

    @staticmethod
    def _telemetry_scope(row):
        if row["telemetry_instance_id"] is None:
            return None
        return {"instance_id": row["telemetry_instance_id"], "domain_id": row["telemetry_domain_id"],
                "log_source_type_id": row["telemetry_log_source_type_id"],
                "event_category_id": row["telemetry_event_category_id"]}

    @staticmethod
    def _relevance_dimensions(body):
        def identifier(value, label):
            canonical = _canonical_uuid(value)
            if canonical is None:
                raise ContextError(422, "Invalid " + label, "VALIDATION")
            return canonical

        def optional(value, label):
            return None if value is None else identifier(value, label)

        applicability = body.get("applicability")
        alignment = body.get("pir_alignment")
        feasibility = body.get("telemetry_feasibility")
        if applicability not in APPLICABILITY_VALUES or alignment not in ALIGNMENT_VALUES \
                or feasibility not in TELEMETRY_STATES:
            raise ContextError(422, "Invalid relevance dimension", "VALIDATION")
        scope_fields = {"telemetry_instance_id": None, "telemetry_domain_id": None,
                        "telemetry_log_source_type_id": None, "telemetry_event_category_id": None}
        scope = body.get("telemetry_scope")
        if scope is not None:
            scope = _mapping(scope, "telemetry_scope", {"instance_id", "domain_id", "log_source_type_id",
                                                        "event_category_id"})
            for key, column in (("instance_id", "telemetry_instance_id"),
                                ("domain_id", "telemetry_domain_id"),
                                ("log_source_type_id", "telemetry_log_source_type_id")):
                scope_fields[column] = identifier(scope.get(key), "telemetry_scope." + key)
            scope_fields["telemetry_event_category_id"] = optional(
                scope.get("event_category_id"), "telemetry_scope.event_category_id")
        impact = body.get("business_impact")
        element = body.get("business_element")
        impact_rationale = body.get("business_impact_rationale")
        business_impact = None
        if impact is None:
            if element is not None:
                raise ContextError(422, "Business element requires business impact",
                                   "BUSINESS_ELEMENT_REQUIRED")
            if impact_rationale is not None:
                raise ContextError(422, "Business impact rationale requires business impact",
                                   "VALIDATION")
        else:
            if impact not in BUSINESS_IMPACT_VALUES:
                raise ContextError(422, "Invalid business_impact", "VALIDATION")
            if element not in BUSINESS_ELEMENT_VALUES or (impact == "UNKNOWN") != (element == "NONE"):
                raise ContextError(422, "Business element is required for this business impact",
                                   "BUSINESS_ELEMENT_REQUIRED")
            business_impact = {"business_impact": impact, "business_element": element,
                               "business_impact_rationale": _text(
                                   impact_rationale, "business_impact_rationale", 2000)}
        return {"applicability": applicability, "pir_alignment": alignment,
                "telemetry_feasibility": feasibility,
                "rationale": _text(body.get("rationale"), "rationale", 2000),
                "supersedes_id": optional(body.get("supersedes_id"), "supersedes_id"),
                "business_impact": business_impact, **scope_fields}

    @staticmethod
    def _relevance_payload(body):
        body = _mapping(body, "relevance assessment", {
            "claim_id", "evidence_record_id", "pir_revision_id", "applicability", "pir_alignment",
            "telemetry_feasibility", "rationale", "supersedes_id", "telemetry_scope",
            "business_impact", "business_element", "business_impact_rationale"})

        def reference(value, label):
            if value is None:
                return None
            canonical = _canonical_uuid(value)
            if canonical is None:
                raise ContextError(422, "Invalid " + label, "VALIDATION")
            return canonical

        claim = reference(body.get("claim_id"), "claim_id")
        evidence = reference(body.get("evidence_record_id"), "evidence_record_id")
        if (claim is None) == (evidence is None):
            raise ContextError(422, "Exactly one of claim_id and evidence_record_id is required", "VALIDATION")
        return {"claim_id": claim, "evidence_record_id": evidence,
                "pir_revision_id": body.get("pir_revision_id"),
                **CustomerContext._relevance_dimensions(body)}

    @staticmethod
    def _current_verified(db, customer_id):
        return db.execute("SELECT * FROM inventory_revisions WHERE customer_id=? AND status='VERIFIED' "
                          "ORDER BY revision DESC LIMIT 1", (customer_id,)).fetchone()

    @staticmethod
    def _validate_telemetry_scope(db, revision_id, fields):
        if fields["telemetry_instance_id"] is None:
            return
        binding = db.execute("SELECT 1 FROM revision_bindings WHERE revision_id=? AND instance_id=? "
                             "AND domain_id=?",
                             (revision_id, fields["telemetry_instance_id"],
                              fields["telemetry_domain_id"])).fetchone()
        source = db.execute("SELECT 1 FROM revision_log_sources WHERE revision_id=? AND instance_id=? "
                            "AND log_source_type_id=?",
                            (revision_id, fields["telemetry_instance_id"],
                             fields["telemetry_log_source_type_id"])).fetchone()
        category = fields["telemetry_event_category_id"]
        category_row = None if category is None else db.execute(
            "SELECT 1 FROM revision_categories WHERE revision_id=? AND event_category_id=?",
            (revision_id, category)).fetchone()
        if binding is None or source is None or (category is not None and category_row is None):
            raise ContextError(422, "Unknown telemetry scope", "VALIDATION")

    def _relevance_effective(self, db, values, current_verified, pir_active):
        applicability = values["applicability"]
        alignment = values["pir_alignment"]
        feasibility = values["telemetry_feasibility"]
        codes = []
        revision = None
        if values["inventory_revision_id"] is not None:
            revision = db.execute("SELECT * FROM inventory_revisions WHERE id=?",
                                  (values["inventory_revision_id"],)).fetchone()
        if revision is None or revision["status"] != "VERIFIED":
            inventory_state = "MISSING"
            codes.append("INVENTORY_MISSING")
            applicability = feasibility = "UNKNOWN"
        else:
            age = max(0, (self._now().date() - datetime.fromisoformat(revision["verified_at"]).date()).days)
            if current_verified is not None and current_verified["id"] == revision["id"]:
                inventory_state = "STALE" if age > self.max_age_days else "VERIFIED"
            else:
                inventory_state = "SUPERSEDED"
            if age > self.max_age_days:
                codes.append("INVENTORY_STALE")
                applicability = feasibility = "UNKNOWN"
            elif values["telemetry_instance_id"] is None:
                if feasibility != "UNKNOWN":
                    feasibility = "UNKNOWN"
                    codes.append("TELEMETRY_UNOBSERVED")
            else:
                observations = db.execute(
                    "SELECT state,note FROM revision_telemetry WHERE revision_id=? AND instance_id=? "
                    "AND domain_id=? AND log_source_type_id=?",
                    (revision["id"], values["telemetry_instance_id"], values["telemetry_domain_id"],
                     values["telemetry_log_source_type_id"])).fetchall()
                if not observations:
                    feasibility = "UNKNOWN"
                    codes.append("TELEMETRY_UNOBSERVED")
                elif feasibility == "UNAVAILABLE" and not all(
                        row["state"] == "UNAVAILABLE" and row["note"].strip() for row in observations):
                    feasibility = "UNKNOWN"
                    codes.append("TELEMETRY_UNVERIFIED")
        if not pir_active:
            codes.append("PIR_NOT_ACTIVE")
            alignment = "UNKNOWN"
        dimensions = (applicability, alignment, feasibility)
        if "UNKNOWN" in dimensions:
            overall = "UNKNOWN"
        elif applicability == "NOT_MATCHED":
            overall = "NOT_MATCHED"
        elif dimensions == ("MATCHED", "ALIGNED", "AVAILABLE"):
            overall = "MATCHED"
        else:
            overall = "PARTIALLY_MATCHED"
        return {"applicability": applicability, "pir_alignment": alignment,
                "telemetry_feasibility": feasibility}, overall, codes, inventory_state

    @staticmethod
    def _business_impact_view(db, assessment_id):
        row = db.execute("SELECT business_impact,business_element FROM business_impact_assessments "
                         "WHERE assessment_id=?", (assessment_id,)).fetchone()
        if row is None:
            return {"recorded": None, "effective": "UNKNOWN",
                    "reason_code": "BUSINESS_IMPACT_UNRECORDED", "business_element": "NONE"}
        return {"recorded": row["business_impact"], "effective": row["business_impact"],
                "reason_code": None, "business_element": row["business_element"]}

    @staticmethod
    def _assessment_overall(overall, business_impact):
        if overall == "UNKNOWN" or business_impact == "UNKNOWN":
            return "UNKNOWN"
        if overall == "NOT_MATCHED":
            return "NOT_MATCHED"
        if overall == "MATCHED" and business_impact == "MATCHED":
            return "MATCHED"
        return "PARTIALLY_MATCHED"

    def _relevance_views(self, db, rows, pir):
        current = self._current_verified(db, pir["customer_id"])
        revisions = {revision["id"]: revision for revision in db.execute(
            "SELECT * FROM pir_revisions WHERE pir_id=?", (pir["id"],))}
        items = []
        for row in rows:
            revision = revisions.get(row["pir_revision_id"])
            active = (revision is not None and pir["active_revision_id"] == revision["id"]
                      and self._pir_status(pir, revision) == "ACTIVE")
            effective, overall, codes, inventory_state = self._relevance_effective(db, row, current, active)
            business_impact = self._business_impact_view(db, row["id"])
            items.append({
                "id": row["id"], "customer_id": row["customer_id"],
                "pir_revision_id": row["pir_revision_id"],
                "evidence_record_id": row["evidence_record_id"], "claim_id": row["claim_id"],
                "supersedes_id": row["supersedes_id"], "rationale": row["rationale"],
                "inventory_revision_id": row["inventory_revision_id"],
                "inventory_revision_state": inventory_state,
                "telemetry_scope": self._telemetry_scope(row),
                "recorded": {"applicability": row["applicability"], "pir_alignment": row["pir_alignment"],
                             "telemetry_feasibility": row["telemetry_feasibility"]},
                "effective": effective, "overall": overall,
                "reason_code": codes[0] if codes else None, "reason_codes": codes,
                "business_impact": business_impact,
                "assessment_overall": self._assessment_overall(overall, business_impact["effective"]),
                "created_at": row["created_at"], "created_by": row["created_by"]})
        return items

    def _store_relevance(self, db, assessment_id, customer, pir, fields, actor, audit_fields):
        if fields["pir_revision_id"] is None:
            if pir["active_revision_id"] is None:
                raise ContextError(409, "PIR has no active revision", "CONFLICT")
            revision_id = pir["active_revision_id"]
        else:
            revision_id = _canonical_uuid(fields["pir_revision_id"])
            if revision_id is None:
                raise ContextError(422, "Invalid pir_revision_id", "VALIDATION")
        revision = db.execute("SELECT * FROM pir_revisions WHERE id=? AND pir_id=?",
                              (revision_id, pir["id"])).fetchone()
        if revision is None:
            raise ContextError(409, "PIR revision not found in this PIR", "CONFLICT")
        if fields["supersedes_id"] is not None:
            prior = db.execute(
                "SELECT r.pir_id FROM relevance_assessments s JOIN pir_revisions r ON r.id=s.pir_revision_id "
                "WHERE s.id=? AND s.customer_id=?", (fields["supersedes_id"], customer)).fetchone()
            if prior is None or prior["pir_id"] != pir["id"]:
                raise ContextError(422, "Unknown superseded assessment", "VALIDATION")
        current = self._current_verified(db, customer)
        if current is not None:
            self._validate_telemetry_scope(db, current["id"], fields)
        recorded = dict(fields, inventory_revision_id=current["id"] if current is not None else None)
        active = (pir["active_revision_id"] == revision["id"]
                  and self._pir_status(pir, revision) == "ACTIVE")
        codes = self._relevance_effective(db, recorded, current, active)[2]
        created_at = self.now()
        db.execute("INSERT INTO relevance_assessments(id,customer_id,pir_revision_id,evidence_record_id,"
                   "claim_id,applicability,pir_alignment,telemetry_feasibility,rationale,"
                   "inventory_revision_id,reason_code,supersedes_id,telemetry_instance_id,"
                   "telemetry_domain_id,telemetry_log_source_type_id,telemetry_event_category_id,"
                   "created_at,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (assessment_id, customer, revision["id"], fields["evidence_record_id"],
                    fields["claim_id"], fields["applicability"], fields["pir_alignment"],
                    fields["telemetry_feasibility"], fields["rationale"],
                    current["id"] if current is not None else None, codes[0] if codes else None,
                    fields["supersedes_id"], fields["telemetry_instance_id"],
                    fields["telemetry_domain_id"], fields["telemetry_log_source_type_id"],
                    fields["telemetry_event_category_id"], created_at, actor))
        business_impact = fields.get("business_impact")
        if business_impact is not None:
            db.execute("INSERT INTO business_impact_assessments(assessment_id,business_impact,"
                       "business_element,rationale,created_at,created_by) VALUES(?,?,?,?,?,?)",
                       (assessment_id, business_impact["business_impact"],
                        business_impact["business_element"],
                        business_impact["business_impact_rationale"], created_at, actor))
        audit_fields.update(entity_id=assessment_id, revision=revision["revision"])
        row = db.execute("SELECT * FROM relevance_assessments WHERE id=?", (assessment_id,)).fetchone()
        return self._relevance_views(db, [row], pir)[0]

    def create_relevance_assessment(self, actor, customer_id, pir_id, body, request_id=None):
        assessment_id = str(uuid4())
        audit_fields = {}

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "PIR_MANAGE")
            fields = self._relevance_payload(body)
            customer = _canonical_uuid(customer_id)
            pir = self._pir_row(db, customer, pir_id)
            return self._store_relevance(db, assessment_id, customer, pir, fields, actor, audit_fields)
        return self.run(actor, "relevance.create", write, customer_id=customer_id,
                        entity_type="relevance_assessment", request_id=request_id,
                        audit_fields=audit_fields)

    def _evidence(self, evidence_id):
        if self.evidence_lookup is None:
            raise ContextError(503, "Evidence library unavailable", "EVIDENCE_UNAVAILABLE")
        canonical = _canonical_uuid(evidence_id)
        if canonical is None:
            raise ContextError(404, "Evidence record not found", "NOT_FOUND")
        evidence = self.evidence_lookup(canonical)
        if not evidence or evidence.get("state") == "TOMBSTONED":
            raise ContextError(404, "Evidence record not found", "NOT_FOUND")
        return {key: evidence.get(key) for key in EVIDENCE_FIELDS}

    @staticmethod
    def _evidence_relevance_payload(body):
        body = _mapping(body, "evidence relevance assessment", {
            "pir_id", "pir_revision_id", "applicability", "pir_alignment",
            "telemetry_feasibility", "rationale", "supersedes_id", "telemetry_scope",
            "business_impact", "business_element", "business_impact_rationale"})
        pir_id = _canonical_uuid(body.get("pir_id"))
        if pir_id is None:
            raise ContextError(422, "Invalid pir_id", "VALIDATION")
        return {"pir_id": pir_id, "pir_revision_id": body.get("pir_revision_id"),
                **CustomerContext._relevance_dimensions(body)}

    def list_evidence_relevance(self, actor, customer_id, evidence_id, limit=50, offset=0,
                                request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")
        audit_fields = {}

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            evidence = self._evidence(evidence_id)
            scope = ("FROM relevance_assessments s JOIN pir_revisions r ON r.id=s.pir_revision_id "
                     "JOIN pirs p ON p.id=r.pir_id WHERE p.customer_id=? AND s.evidence_record_id=?")
            total = db.execute("SELECT count(*) " + scope,
                               (customer, evidence["id"])).fetchone()[0]
            rows = db.execute("SELECT s.* " + scope + " ORDER BY s.rowid DESC LIMIT ? OFFSET ?",
                              (customer, evidence["id"], limit, offset)).fetchall()
            revision_pirs = {row["id"]: row["pir_id"] for row in db.execute(
                "SELECT r.id,r.pir_id FROM pir_revisions r JOIN pirs p ON p.id=r.pir_id "
                "WHERE p.customer_id=?", (customer,))}
            pirs = {row["id"]: row for row in db.execute(
                "SELECT * FROM pirs WHERE customer_id=?", (customer,))}
            items = []
            for row in rows:
                pir = pirs.get(revision_pirs.get(row["pir_revision_id"]))
                if pir is not None:
                    items.append(self._relevance_views(db, [row], pir)[0])
            audit_fields.update(entity_id=evidence["id"])
            return {"evidence": evidence, "items": items, "total": total}
        return self.run(actor, "relevance.list", read, customer_id=customer_id,
                        entity_type="evidence_record", request_id=request_id,
                        audit_fields=audit_fields)

    def create_evidence_relevance_assessment(self, actor, customer_id, evidence_id, body,
                                             request_id=None):
        assessment_id = str(uuid4())
        audit_fields = {}

        def write(db, rid):
            self._open(actor, customer_id, rid)
            self._require_capability(db, actor, "PIR_MANAGE")
            evidence = self._evidence(evidence_id)
            fields = self._evidence_relevance_payload(body)
            customer = _canonical_uuid(customer_id)
            pir = self._pir_row(db, customer, fields["pir_id"])
            fields.update(claim_id=None, evidence_record_id=evidence["id"])
            return self._store_relevance(db, assessment_id, customer, pir, fields, actor, audit_fields)
        return self.run(actor, "relevance.create", write, customer_id=customer_id,
                        entity_type="relevance_assessment", request_id=request_id,
                        audit_fields=audit_fields)

    def list_relevance_assessments(self, actor, customer_id, pir_id, limit=50, offset=0, request_id=None):
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0):
            raise ContextError(422, "Invalid pagination", "VALIDATION")
        audit_fields = {}

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            pir = self._pir_row(db, customer, pir_id)
            total = db.execute("SELECT count(*) FROM relevance_assessments s JOIN pir_revisions r "
                               "ON r.id=s.pir_revision_id WHERE r.pir_id=?", (pir["id"],)).fetchone()[0]
            rows = db.execute("SELECT s.* FROM relevance_assessments s JOIN pir_revisions r "
                              "ON r.id=s.pir_revision_id WHERE r.pir_id=? ORDER BY s.rowid DESC LIMIT ? OFFSET ?",
                              (pir["id"], limit, offset)).fetchall()
            active = db.execute("SELECT id,revision FROM pir_revisions WHERE id=?",
                                (pir["active_revision_id"],)).fetchone() if pir["active_revision_id"] else None
            audit_fields.update(entity_id=active["id"] if active is not None else None,
                                revision=active["revision"] if active is not None else None)
            return {"items": self._relevance_views(db, rows, pir), "total": total}
        return self.run(actor, "relevance.list", read, customer_id=customer_id,
                        entity_type="pir_revision", request_id=request_id, audit_fields=audit_fields)

    @staticmethod
    def _assessment_list_filters(since, until, recorded, effective, limit, offset):
        since, until = _iso_date(since), _iso_date(until)
        if since is not None and until is not None:
            span = (date.fromisoformat(until) - date.fromisoformat(since)).days
            if span < 0 or span > 366:
                raise ContextError(422, "Invalid date range", "VALIDATION")
        for value, label in ((recorded, "business_impact_recorded"),
                             (effective, "business_impact_effective")):
            if value is not None and value not in BUSINESS_IMPACT_VALUES:
                raise ContextError(422, "Invalid " + label, "VALIDATION")
        if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100
                or not isinstance(offset, int) or isinstance(offset, bool)
                or not 0 <= offset <= 5000):
            raise ContextError(422, "Invalid pagination", "VALIDATION")
        return since, until

    def list_customer_assessments(self, actor, customer_id, since=None, until=None,
                                  business_impact_recorded=None,
                                  business_impact_effective=None, limit=50, offset=0,
                                  request_id=None):
        since, until = self._assessment_list_filters(
            since, until, business_impact_recorded, business_impact_effective, limit, offset)

        def read(db, rid):
            self._open(actor, customer_id, rid)
            customer = _canonical_uuid(customer_id)
            predicate = (" FROM relevance_assessments s "
                         "JOIN pir_revisions r ON r.id=s.pir_revision_id "
                         "JOIN pirs p ON p.id=r.pir_id "
                         "LEFT JOIN business_impact_assessments b ON b.assessment_id=s.id "
                         "WHERE p.customer_id=?")
            params = [customer]
            if since is not None:
                predicate += " AND substr(s.created_at,1,10) >= ?"
                params.append(since)
            if until is not None:
                predicate += " AND substr(s.created_at,1,10) <= ?"
                params.append(until)
            if business_impact_recorded is not None:
                predicate += " AND b.business_impact=?"
                params.append(business_impact_recorded)
            if business_impact_effective is not None:
                if business_impact_effective == "UNKNOWN":
                    predicate += " AND (b.business_impact IS NULL OR b.business_impact='UNKNOWN')"
                else:
                    predicate += " AND b.business_impact=?"
                    params.append(business_impact_effective)
            total = db.execute("SELECT count(*)" + predicate, params).fetchone()[0]
            rows = db.execute("SELECT s.*" + predicate +
                              " ORDER BY s.created_at DESC, s.id LIMIT ? OFFSET ?",
                              (*params, limit, offset)).fetchall()
            revision_pirs = {row["id"]: row["pir_id"] for row in db.execute(
                "SELECT r.id,r.pir_id FROM pir_revisions r JOIN pirs p ON p.id=r.pir_id "
                "WHERE p.customer_id=?", (customer,))}
            pirs = {row["id"]: row for row in db.execute(
                "SELECT * FROM pirs WHERE customer_id=?", (customer,))}
            items = []
            for row in rows:
                pir = pirs.get(revision_pirs.get(row["pir_revision_id"]))
                if pir is not None:
                    items.append(self._relevance_views(db, [row], pir)[0])
            return {"items": items, "total": total, "limit": limit, "offset": offset,
                    "has_more": offset + len(items) < total}
        return self.run(actor, "assessment.list", read, customer_id=customer_id,
                        entity_type="RELEVANCE", request_id=request_id)

    # --- Capabilities and audit -----------------------------------------

    def set_capability(self, actor, target, capability, enabled, request_id=None):
        if capability not in CAPABILITIES:
            raise ContextError(422, "Unknown context capability", "VALIDATION")
        if not isinstance(enabled, bool):
            raise ContextError(422, "Invalid enabled value", "VALIDATION")

        def write(db, rid):
            self.admin(actor)
            self.target_user(target)
            if actor == target and enabled:
                raise ContextError(403, "Direct self-assignment is not permitted", "SELF_ASSIGNMENT")
            db.execute("INSERT INTO context_permissions(user_id,capability,enabled) VALUES(?,?,?) "
                       "ON CONFLICT(user_id,capability) DO UPDATE SET enabled=excluded.enabled",
                       (target, capability, int(enabled)))
            return {"user_id": target, "capability": capability, "enabled": enabled}
        return self.run(actor, "context.permission.set", write, entity_type="context_permission",
                        entity_id=target, request_id=request_id)

    def list_capabilities(self, actor, request_id=None):
        def read(db, rid):
            self.admin(actor)
            rows = [dict(row) for row in db.execute(
                "SELECT user_id,capability,enabled FROM context_permissions ORDER BY user_id,capability")]
            for row in rows:
                row["enabled"] = bool(row["enabled"])
            return {"items": rows, "total": len(rows)}
        return self.run(actor, "context.permissions.read", read, entity_type="context_permission",
                        request_id=request_id)

    def audit_events(self, actor, customer_id=None, limit=100, offset=0, request_id=None):
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100 or offset < 0:
            raise ContextError(422, "Invalid pagination", "VALIDATION")
        if customer_id is not None and _canonical_uuid(customer_id) is None:
            raise ContextError(422, "Invalid customer filter", "VALIDATION")
        canonical = _canonical_uuid(customer_id) if customer_id is not None else None
        columns = ("sequence", "id", "actor_id", "action", "customer_id", "entity_type", "entity_id",
                   "revision", "decision", "reason_code", "request_id", "timestamp")

        def read(db, rid):
            self.admin(actor)
            predicate, params = ("WHERE customer_id=?", (canonical,)) if canonical else ("", ())
            total = db.execute("SELECT count(*) FROM context_audit " + predicate, params).fetchone()[0]
            rows = db.execute("SELECT " + ",".join(columns) + " FROM context_audit " + predicate +
                              " ORDER BY sequence LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
            return {"items": [dict(row) for row in rows], "total": total}
        return self.run(actor, "context.audit.read", read, customer_id=canonical,
                        entity_type="context_audit", request_id=request_id)
