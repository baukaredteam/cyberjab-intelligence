"""Customer-private registry. No provider, legacy-store or browser dependencies."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4


class RegistryError(Exception):
    def __init__(self, status, detail):
        self.status, self.detail = status, detail
        super().__init__(detail)


def _canonical_customer_id(customer_id):
    if customer_id is None:
        return None
    try:
        return str(UUID(str(customer_id)))
    except (AttributeError, TypeError, ValueError):
        return None


class CustomerRegistry:
    def __init__(self, path, user_lookup):
        self.path = Path(path)
        self.user_lookup = user_lookup
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._restrict(self.path.parent, 0o700)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise RuntimeError("Unsupported customer registry schema version")
            if version == 0:
                statements = [
                    "CREATE TABLE customers (id TEXT PRIMARY KEY, display_name TEXT NOT NULL, description TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision=1), created_at TEXT NOT NULL, created_by TEXT NOT NULL)",
                    "CREATE TRIGGER immutable_customer BEFORE UPDATE ON customers BEGIN SELECT RAISE(ABORT, 'Customer revision is immutable'); END",
                    "CREATE TABLE create_permissions (user_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)))",
                    "CREATE TABLE grants (id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), user_id TEXT NOT NULL, created_at TEXT NOT NULL, created_by TEXT NOT NULL, revoked_at TEXT, revoked_by TEXT)",
                    "CREATE UNIQUE INDEX active_customer_grant ON grants(customer_id,user_id) WHERE revoked_at IS NULL",
                    "CREATE TABLE audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, actor_id TEXT NOT NULL, action TEXT NOT NULL, customer_id TEXT CHECK(customer_id IS NULL OR length(customer_id) <= 64), target_user_id TEXT, decision TEXT NOT NULL, timestamp TEXT NOT NULL, request_id TEXT)",
                    "CREATE TRIGGER immutable_audit_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'Audit is append-only'); END",
                    "CREATE TRIGGER immutable_audit_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'Audit is append-only'); END",
                ]
                for statement in statements:
                    db.execute(statement)
                db.execute("PRAGMA user_version=1")
            elif "request_id" not in {row[1] for row in db.execute("PRAGMA table_info(audit)")}:
                db.execute("ALTER TABLE audit ADD COLUMN request_id TEXT")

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

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def user(self, user_id):
        user = self.user_lookup(user_id)
        if not user or not user.get("is_active") or user_id == "workstation_user":
            raise RegistryError(401, "Active workforce identity required")
        return user

    def admin(self, user_id):
        if self.user(user_id)["role"] != "admin":
            raise RegistryError(403, "Administrator role required")

    def target_user(self, user_id):
        user = self.user_lookup(user_id)
        if not user or not user.get("is_active") or user_id == "workstation_user":
            raise RegistryError(422, "Active workforce target required")

    def audit(self, db, actor, action, customer_id, decision, target=None, request_id=None):
        db.execute("INSERT INTO audit(id,actor_id,action,customer_id,target_user_id,decision,timestamp,request_id) VALUES(?,?,?,?,?,?,?,?)",
                   (str(uuid4()), actor, action, _canonical_customer_id(customer_id), target, decision, self.now(), request_id))

    def run(self, actor, action, customer_id, operation, target=None, request_id=None):
        request_id = request_id or str(uuid4())
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self.user(actor)
                result = operation(db, request_id)
                self.audit(db, actor, action, customer_id, "allow", target, request_id)
                return result
        except RegistryError:
            with self.connect() as db:
                self.audit(db, actor, action, customer_id, "deny", target, request_id)
            raise

    def context(self, actor, request_id=None):
        def read(db, rid):
            permission = db.execute("SELECT enabled FROM create_permissions WHERE user_id=?", (actor,)).fetchone()
            return {"user_id": actor, "can_create": bool(permission and permission[0]),
                    "can_administer": self.user(actor)["role"] == "admin"}
        return self.run(actor, "registry.context", None, read, request_id=request_id)

    def set_create_permission(self, actor, target, enabled, request_id=None):
        def write(db, rid):
            self.admin(actor)
            self.target_user(target)
            if enabled and actor == target:
                raise RegistryError(403, "Direct self-assignment is not permitted")
            db.execute("INSERT INTO create_permissions(user_id,enabled) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled", (target, int(enabled)))
            return {"user_id": target, "enabled": enabled}
        return self.run(actor, "customer.create_permission", None, write, target, request_id)

    def create(self, actor, display_name, description="", request_id=None):
        if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 200 or not isinstance(description, str) or len(description) > 2000:
            raise RegistryError(422, "Invalid customer profile fields")
        customer_id = str(uuid4())
        def write(db, rid):
            permission = db.execute("SELECT enabled FROM create_permissions WHERE user_id=?", (actor,)).fetchone()
            if not permission or not permission[0]:
                raise RegistryError(403, "Customer creation permission required")
            now = self.now()
            db.execute("INSERT INTO customers VALUES(?,?,?,?,?,?)", (customer_id, display_name.strip(), description, 1, now, actor))
            db.execute("INSERT INTO grants(id,customer_id,user_id,created_at,created_by) VALUES(?,?,?,?,?)", (str(uuid4()), customer_id, actor, now, actor))
            self.audit(db, actor, "customer.creator_grant", customer_id, "allow", actor, rid)
            return dict(db.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone())
        return self.run(actor, "customer.create", customer_id, write, request_id=request_id)

    def list(self, actor, limit=50, offset=0, request_id=None):
        if not 1 <= limit <= 100 or offset < 0:
            raise RegistryError(422, "Invalid pagination")
        def read(db, rid):
            predicate = "EXISTS(SELECT 1 FROM grants g WHERE g.customer_id=c.id AND g.user_id=? AND g.revoked_at IS NULL)"
            total = db.execute("SELECT count(*) FROM customers c WHERE " + predicate, (actor,)).fetchone()[0]
            rows = db.execute("SELECT c.id,c.display_name,c.revision FROM customers c WHERE " + predicate + " ORDER BY c.created_at,c.id LIMIT ? OFFSET ?", (actor, limit, offset)).fetchall()
            return {"items": [dict(row) for row in rows], "total": total}
        return self.run(actor, "customer.list", None, read, request_id=request_id)

    def open(self, actor, customer_id, request_id=None):
        normalized = _canonical_customer_id(customer_id)
        def read(db, rid):
            if normalized is None:
                raise RegistryError(404, "Customer not found")
            row = db.execute("SELECT c.* FROM customers c JOIN grants g ON g.customer_id=c.id WHERE c.id=? AND g.user_id=? AND g.revoked_at IS NULL", (normalized, actor)).fetchone()
            if row is None:
                raise RegistryError(404, "Customer not found")
            return dict(row)
        return self.run(actor, "customer.open", normalized, read, request_id=request_id)

    def set_grant(self, actor, customer_id, target, active, request_id=None):
        normalized = _canonical_customer_id(customer_id)
        def write(db, rid):
            self.admin(actor)
            self.target_user(target)
            if normalized is None:
                raise RegistryError(404, "Customer not found")
            if active and actor == target:
                raise RegistryError(403, "Direct self-assignment is not permitted")
            if not db.execute("SELECT 1 FROM customers WHERE id=?", (normalized,)).fetchone():
                raise RegistryError(404, "Customer not found")
            if active:
                db.execute("INSERT OR IGNORE INTO grants(id,customer_id,user_id,created_at,created_by) VALUES(?,?,?,?,?)", (str(uuid4()), normalized, target, self.now(), actor))
            else:
                revoked = db.execute("UPDATE grants SET revoked_at=?,revoked_by=? WHERE customer_id=? AND user_id=? AND revoked_at IS NULL", (self.now(), actor, normalized, target))
                if revoked.rowcount == 0:
                    raise RegistryError(404, "Active grant not found")
            return {"customer_id": normalized, "user_id": target, "active": active}
        return self.run(actor, "customer.grant" if active else "customer.revoke", normalized, write, target, request_id)

    def administration(self, actor, request_id=None):
        def read(db, rid):
            self.admin(actor)
            return {"customers": [dict(row) for row in db.execute("SELECT id,created_at FROM customers ORDER BY created_at,id")],
                    "grants": [dict(row) for row in db.execute("SELECT * FROM grants ORDER BY created_at,id")]}
        return self.run(actor, "customer.grants_metadata", None, read, request_id=request_id)

    def audit_events(self, actor, limit=100, offset=0, request_id=None):
        def read(db, rid):
            self.admin(actor)
            return [dict(row) for row in db.execute("SELECT * FROM audit ORDER BY sequence LIMIT ? OFFSET ?", (limit, offset))]
        return self.run(actor, "customer.audit_read", None, read, request_id=request_id)
