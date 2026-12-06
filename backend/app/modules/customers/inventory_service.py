"""Inventory revision writes: bounded content, field catalog, CAS and audit.

A commit appends one immutable revision and the normalized field catalog rows
in the same transaction, under the shared revision advisory lock. The catalog
key is (inventory_revision_id, name, scope), so one field name can be declared
in several scopes and every scope keeps its own provenance.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ValidationError
from app.core.parsing import BoundedParseError, check_depth
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record
from app.modules.customers import approval_service
from app.modules.customers.approval_service import RevisionState, lock_revision_writes
from app.modules.customers.importing import assert_safe_content, canonical_digest
from app.modules.customers.inventory_models import FieldCatalogEntry, InventoryRevision

INVENTORY_SCHEMA_MARKER = "inventory/v1"
INVENTORY_COMMIT_ACTION = "INVENTORY_COMMIT"

MAX_SIEM = 100
MAX_LOG_SOURCES = 500
MAX_FIELDS = 2000
MAX_NAME_LENGTH = 300
MAX_SCOPE_LENGTH = 200
MAX_SOURCE_LENGTH = 100
MAX_GAP_LENGTH = 500
ALLOWED_STATUSES = frozenset({"declared", "source_sampled", "verified"})
ASSET_KEYS = frozenset({"name", "scope", "source", "status_code"})
FIELD_KEYS = ASSET_KEYS | {"gap_reason", "last_validated_at"}
SECTIONS = ("siem", "log_sources", "fields")


@dataclass(frozen=True)
class InventoryState:
    current: RevisionState | None
    approved: RevisionState | None


def _text(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"Inventory {label} must be a non-empty string")
    if len(value) > limit:
        raise ValidationError(f"Inventory {label} exceeds {limit} characters")
    return value


def _validated_at(value: Any, label: str) -> str | None:
    """Accept an ISO timestamp with an explicit zone; store it in UTC."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"Inventory {label} must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(f"Inventory {label} must be an ISO timestamp") from exc
    if parsed.tzinfo is None:
        raise ValidationError(f"Inventory {label} must include a timezone")
    return parsed.astimezone(UTC).isoformat()


def _asset(
    item: Any, *, section: str, index: int, allowed: frozenset[str] = ASSET_KEYS
) -> dict[str, str]:
    if not isinstance(item, dict) or set(item) != allowed:
        raise ValidationError(f"Inventory {section}[{index}] has unexpected fields")
    name = _text(item["name"], f"{section}[{index}].name", MAX_NAME_LENGTH)
    scope = _text(item["scope"], f"{section}[{index}].scope", MAX_SCOPE_LENGTH)
    source = _text(item["source"], f"{section}[{index}].source", MAX_SOURCE_LENGTH)
    status_code = item["status_code"]
    if not isinstance(status_code, str) or status_code not in ALLOWED_STATUSES:
        raise ValidationError(f"Inventory {section}[{index}] has an invalid status_code")
    return {
        "name": name,
        "scope": scope,
        "source": source,
        "status_code": status_code,
    }


def _field(item: Any, index: int) -> dict[str, Any]:
    asset = _asset(item, section="fields", index=index, allowed=FIELD_KEYS)
    gap_reason = item["gap_reason"]
    if gap_reason is not None:
        gap_reason = _text(gap_reason, f"fields[{index}].gap_reason", MAX_GAP_LENGTH)
    last_validated_at = _validated_at(
        item["last_validated_at"], f"fields[{index}].last_validated_at"
    )

    # Provenance is honest: a declaration alone is not a validation, and a
    # confirmed field has no remaining gap. Callers cannot relabel evidence
    # they did not record.
    if asset["status_code"] == "verified":
        if last_validated_at is None:
            raise ValidationError(
                f"Inventory fields[{index}] cannot be verified without last_validated_at"
            )
        if gap_reason is not None:
            raise ValidationError(
                f"Inventory fields[{index}] cannot be verified with a gap_reason"
            )
    if asset["status_code"] == "declared" and last_validated_at is not None:
        raise ValidationError(
            f"Inventory fields[{index}] is declared but carries last_validated_at"
        )

    return {**asset, "gap_reason": gap_reason, "last_validated_at": last_validated_at}


def normalize_content(content: dict[str, Any]) -> dict[str, Any]:
    """Allowlist and bound the inventory document; unknown keys are a 422."""
    if not isinstance(content, dict) or set(content) != set(SECTIONS):
        raise ValidationError(
            "Inventory content must contain exactly 'siem', 'log_sources', 'fields'"
        )
    for section, limit in (
        ("siem", MAX_SIEM),
        ("log_sources", MAX_LOG_SOURCES),
        ("fields", MAX_FIELDS),
    ):
        if not isinstance(content[section], list):
            raise ValidationError(f"Inventory {section} must be a list")
        if len(content[section]) > limit:
            raise ValidationError(f"Inventory supports at most {limit} {section}")

    normalized: dict[str, Any] = {}
    for section in ("siem", "log_sources"):
        normalized[section] = [
            _asset(item, section=section, index=index)
            for index, item in enumerate(content[section])
        ]
        _reject_duplicates(normalized[section], section)

    normalized["fields"] = [
        _field(item, index) for index, item in enumerate(content["fields"])
    ]
    _reject_duplicates(normalized["fields"], "fields")

    try:
        check_depth(normalized)
        assert_safe_content(normalized)
    except BoundedParseError as exc:
        raise ValidationError(str(exc)) from exc
    return normalized


def _reject_duplicates(entries: list[dict[str, Any]], section: str) -> None:
    keys = [(entry["name"], entry["scope"]) for entry in entries]
    if len(keys) != len(set(keys)):
        raise ValidationError(
            f"Inventory {section} entries must be unique per (name, scope)"
        )


def canonical_content(content: dict[str, Any]) -> dict[str, Any]:
    """Canonical order for the digest only; stored rows keep the submitted order.

    List order is not semantic for inventory sections, so a reorder is the same
    context and must not mint a new revision.
    """
    return {
        section: sorted(
            content[section], key=lambda item: (item["name"], item["scope"])
        )
        for section in SECTIONS
    }


def _latest(session: Session, customer_id: uuid.UUID) -> InventoryRevision | None:
    return session.execute(
        select(InventoryRevision)
        .where(InventoryRevision.customer_id == customer_id)
        .order_by(InventoryRevision.revision_no.desc())
        .limit(1)
    ).scalar_one_or_none()


def inventory_state(
    session: Session, identity: Identity, customer_id: uuid.UUID
) -> InventoryState:
    states = approval_service.list_revisions(session, identity, customer_id, "inventory")
    current = states[0] if states else None
    approved = next((state for state in states if state.active), None)
    return InventoryState(current=current, approved=approved)


def list_inventory_revisions(
    session: Session, identity: Identity, customer_id: uuid.UUID
) -> list[RevisionState]:
    return approval_service.list_revisions(session, identity, customer_id, "inventory")


def list_field_catalog(
    session: Session, inventory_revision_id: uuid.UUID
) -> list[FieldCatalogEntry]:
    return list(
        session.execute(
            select(FieldCatalogEntry)
            .where(FieldCatalogEntry.inventory_revision_id == inventory_revision_id)
            .order_by(FieldCatalogEntry.scope, FieldCatalogEntry.name)
        )
        .scalars()
        .all()
    )


def commit_inventory(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    content: dict[str, Any],
    expected_revision: int,
) -> RevisionState:
    """Append inventory plus its catalog under CAS; same digest at head is a no-op."""
    require_customer_access(identity, customer_id)
    require_role(identity, "CUSTOMER_STEWARD")
    normalized = normalize_content(content)

    lock_revision_writes(session, customer_id, "inventory")
    current = _latest(session, customer_id)
    current_no = current.revision_no if current is not None else 0
    if expected_revision != current_no:
        raise ConflictError("Stale revision: a newer revision exists")

    digest = canonical_digest(canonical_content(normalized), allow_nan=False)
    existing = session.execute(
        select(InventoryRevision).where(
            InventoryRevision.customer_id == customer_id,
            InventoryRevision.content_digest == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.revision_no != current_no:
            message = f"Content already exists as revision {existing.revision_no}"
            raise ConflictError(message.lower(), message=message)
        return approval_service.revision_state(
            session, identity, customer_id, "inventory", existing.id
        )

    revision = InventoryRevision(
        id=uuid.uuid4(),
        customer_id=customer_id,
        revision_no=current_no + 1,
        content=normalized,
        content_digest=digest,
        schema_marker=INVENTORY_SCHEMA_MARKER,
        created_by=identity.user_id,
    )
    session.add(revision)
    session.flush()

    for field in normalized["fields"]:
        validated = field["last_validated_at"]
        session.add(
            FieldCatalogEntry(
                id=uuid.uuid4(),
                customer_id=customer_id,
                inventory_revision_id=revision.id,
                name=field["name"],
                scope=field["scope"],
                source=field["source"],
                status_code=field["status_code"],
                gap_reason=field["gap_reason"],
                last_validated_at=(
                    datetime.fromisoformat(validated) if validated is not None else None
                ),
            )
        )
    session.flush()

    record(
        session,
        actor_id=identity.user_id,
        action=INVENTORY_COMMIT_ACTION,
        object_type="inventory_revision",
        object_id=revision.id,
        customer_id=customer_id,
        revision_id=revision.id,
        payload={
            "entity_type": "inventory",
            "revision_no": revision.revision_no,
            "content_digest": revision.content_digest,
            "schema_marker": revision.schema_marker,
            "field_count": len(normalized["fields"]),
        },
    )
    return approval_service.revision_state(
        session, identity, customer_id, "inventory", revision.id
    )
