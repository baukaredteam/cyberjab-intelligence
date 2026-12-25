"""Human-recorded delivery of an approved export; no send, no outbox.

A delivery is a human fact: a second person records that an existing immutable
export artifact reached the customer. The feedback task opens in `DRAFT` in the
same transaction, and nothing leaves the process.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.modules.audit.service import record
from app.modules.products import feedback
from app.modules.products.models import Product, ProductRevision

CHANNEL_HUMAN_RECORDED = "HUMAN_RECORDED"
MAX_NOTE_LENGTH = 2000
HISTORY_LIMIT = 200

_DELIVERY_COLUMNS = (
    "d.id, d.customer_id, d.product_id, d.revision_id, d.export_id, "
    "d.actor_id, d.channel_code, d.occurred_at, d.note"
)
_HISTORY_SELECT = (
    f"SELECT {_DELIVERY_COLUMNS}, f.id AS feedback_id, f.status AS feedback_status, "
    "f.due_at AS feedback_due_at, f.occurred_at AS feedback_occurred_at, "
    "t.verdict AS triage_verdict, t.created_at AS triage_created_at, "
    "t.actor_id AS triage_actor_id "
    "FROM products.authorized_delivery_feed() d "
    "JOIN products.authorized_feedback_feed() f ON f.delivery_id = d.id "
    "LEFT JOIN products.feedback_triage t ON t.feedback_id = f.id "
    "WHERE d.product_id = :product_id "
)
_HISTORY_QUERY = (
    _HISTORY_SELECT
    + "ORDER BY d.occurred_at DESC, d.id DESC "
    + f"LIMIT {HISTORY_LIMIT}"
)

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_SECRET = re.compile(r"(?i)\b(?:bearer|token|api[_-]?key)\s*[:=]?\s*\S+")
_LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_-]{40,}\b")


def sanitize_note(value: str | None) -> str | None:
    """Bound the note to plain prose: no control bytes, links, addresses or tokens."""
    if value is None:
        return None
    cleaned = _CONTROL.sub(" ", value)
    cleaned = _SECRET.sub("[redacted]", cleaned)
    cleaned = _URL.sub("[redacted]", cleaned)
    cleaned = _EMAIL.sub("[redacted]", cleaned)
    cleaned = _LONG_TOKEN.sub("[redacted]", cleaned)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return None
    return cleaned[:MAX_NOTE_LENGTH]


def _load_product(
    session: Session, identity: Identity, product_id: uuid.UUID
) -> Product:
    product = session.get(Product, product_id)
    if product is None or product.customer_id not in identity.customer_ids:
        raise NotFoundError("Product not found")
    return product


def _visible_export(
    session: Session,
    *,
    export_id: uuid.UUID,
    product_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> dict[str, Any]:
    row = session.execute(
        text(
            "SELECT id, customer_id, product_id, revision_id, content_digest, format "
            "FROM products.authorized_export_feed() "
            "WHERE id = :export_id AND product_id = :product_id "
            "AND revision_id = :revision_id"
        ),
        {
            "export_id": export_id,
            "product_id": product_id,
            "revision_id": revision_id,
        },
    ).mappings().one_or_none()
    if row is None:
        raise NotFoundError("Export artifact not found")
    return dict(row)


def _output(row: dict[str, Any]) -> dict[str, Any]:
    triaged = row.get("triage_verdict") is not None
    return {
        "id": row["id"],
        "customer_id": row["customer_id"],
        "product_id": row["product_id"],
        "revision_id": row["revision_id"],
        "export_id": row["export_id"],
        "actor_id": row["actor_id"],
        "channel_code": row["channel_code"],
        "occurred_at": row["occurred_at"],
        "note": row["note"],
        "feedback": {
            "id": row["feedback_id"],
            "delivery_id": row["id"],
            "status": feedback.STATUS_TRIAGED if triaged else row["feedback_status"],
            "due_at": row["feedback_due_at"],
            "occurred_at": row["feedback_occurred_at"],
            "verdict": row.get("triage_verdict") if triaged else None,
            "triaged_at": row.get("triage_created_at") if triaged else None,
            "triaged_by": row.get("triage_actor_id") if triaged else None,
        },
    }


def _existing_delivery(
    session: Session, *, product_id: uuid.UUID, export_id: uuid.UUID
) -> dict[str, Any]:
    row = session.execute(
        text(
            _HISTORY_SELECT
            + "AND d.export_id = :export_id "
            + "ORDER BY d.occurred_at DESC, d.id DESC LIMIT 1"
        ),
        {"product_id": product_id, "export_id": export_id},
    ).mappings().one_or_none()
    if row is None:
        raise ConflictError("Delivery could not be resolved")
    return _output(dict(row))


def record_human_delivery(
    session: Session,
    identity: Identity,
    *,
    product_id: uuid.UUID,
    revision_id: uuid.UUID,
    export_id: uuid.UUID,
    actor_id: uuid.UUID,
    expected_revision_id: uuid.UUID,
    note: str | None = None,
) -> dict[str, Any]:
    """Record one human delivery and open its DRAFT feedback task atomically."""
    product = _load_product(session, identity, product_id)
    revision = session.get(ProductRevision, revision_id)
    if (
        revision is None
        or revision.product_id != product.id
        or revision.customer_id != product.customer_id
    ):
        raise NotFoundError("Product revision not found")
    if product.current_revision_id != revision_id:
        raise ConflictError(
            "The requested revision is not head", message="STALE_REVISION"
        )
    if expected_revision_id != revision_id:
        raise ConflictError(
            "Expected revision does not match head", message="STALE_REVISION"
        )
    if actor_id != identity.user_id:
        raise ForbiddenError("The delivery actor must be the authenticated user")
    # A delivery is confirmed by a second human: the draft author cannot do it.
    if revision.created_by == actor_id:
        raise ForbiddenError("The author cannot record their own delivery")

    _visible_export(
        session,
        export_id=export_id,
        product_id=product.id,
        revision_id=revision.id,
    )

    occurred_at = datetime.now(UTC)
    cleaned_note = sanitize_note(note)
    inserted = session.execute(
        text(
            "INSERT INTO products.deliveries "
            "(id, customer_id, product_id, revision_id, export_id, actor_id, "
            "channel_code, occurred_at, note) VALUES "
            "(:id, :customer_id, :product_id, :revision_id, :export_id, :actor_id, "
            ":channel_code, :occurred_at, :note) "
            "ON CONFLICT (export_id) DO NOTHING RETURNING id"
        ),
        {
            "id": uuid.uuid4(),
            "customer_id": str(product.customer_id),
            "product_id": str(product.id),
            "revision_id": str(revision.id),
            "export_id": str(export_id),
            "actor_id": str(actor_id),
            "channel_code": CHANNEL_HUMAN_RECORDED,
            "occurred_at": occurred_at,
            "note": cleaned_note,
        },
    ).scalar_one_or_none()

    if inserted is None:
        # Forward-recovery: the same artifact already has its human record.
        return _existing_delivery(
            session, product_id=product.id, export_id=export_id
        )

    draft = feedback.open_draft(
        session,
        customer_id=product.customer_id,
        delivery_id=inserted,
        occurred_at=occurred_at,
        created_by=actor_id,
    )
    record(
        session,
        actor_id=actor_id,
        action="product.delivery.recorded",
        object_type="product",
        object_id=product.id,
        customer_id=product.customer_id,
        revision_id=revision.id,
        payload={
            "delivery_id": str(inserted),
            "feedback_id": str(draft["id"]),
            "export_id": str(export_id),
            "channel_code": CHANNEL_HUMAN_RECORDED,
        },
    )
    return _output(
        {
            "id": inserted,
            "customer_id": product.customer_id,
            "product_id": product.id,
            "revision_id": revision.id,
            "export_id": export_id,
            "actor_id": actor_id,
            "channel_code": CHANNEL_HUMAN_RECORDED,
            "occurred_at": occurred_at,
            "note": cleaned_note,
            "feedback_id": draft["id"],
            "feedback_status": draft["status"],
            "feedback_due_at": draft["due_at"],
            "feedback_occurred_at": draft["occurred_at"],
        }
    )


def list_deliveries(
    session: Session, identity: Identity, product_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Newest-first human delivery history with its feedback task."""
    _load_product(session, identity, product_id)
    rows = session.execute(
        text(_HISTORY_QUERY), {"product_id": product_id}
    ).mappings()
    return [_output(dict(row)) for row in rows]
