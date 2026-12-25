"""Intel notification drafts derived from one match revision.

Creation reads provenance only from the database and never approves, exports,
delivers or calls a model.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, NotFoundError
from app.modules.audit.service import record
from app.modules.customers.importing import canonical_digest
from app.modules.products.models import Product, ProductRevision
from app.modules.relevance.models import MatchRevision

PRODUCT_TYPE = "INTEL_NOTIFICATION"
AUDIT_ACTION = "product.intel_notification.draft_created"
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _require_customer(identity: Identity, customer_id: uuid.UUID) -> None:
    if customer_id not in identity.customer_ids:
        raise NotFoundError("Customer not found")


def _report_digest(session: Session, revision: MatchRevision) -> str:
    row = session.execute(
        text(
            "SELECT id AS report_revision_id, content_digest "
            "FROM intelligence.report_revision_meta(:revision_id)"
        ),
        {"revision_id": str(revision.report_revision_id)},
    ).mappings().one_or_none()
    if row is None:
        raise ConflictError(
            "Match revision report provenance is missing",
            message="INVALID_PROVENANCE",
        )
    report_revision_id = row["report_revision_id"]
    digest = row["content_digest"]
    if report_revision_id != revision.report_revision_id or not _is_digest(digest):
        raise ConflictError(
            "Match revision report provenance is invalid",
            message="INVALID_PROVENANCE",
        )
    return str(digest)


def _source_refs(session: Session, revision: MatchRevision) -> list[dict[str, Any]]:
    if not _is_digest(revision.content_digest):
        raise ConflictError(
            "Match revision provenance is invalid",
            message="INVALID_PROVENANCE",
        )
    report_digest = _report_digest(session, revision)
    return [
        {
            "entity": "report",
            "revision_id": str(revision.report_revision_id),
            "digest": report_digest,
        },
        {
            "entity": "match",
            "revision_id": str(revision.id),
            "digest": revision.content_digest,
        },
    ]


def _current_revision(
    session: Session, product: Product, customer_id: uuid.UUID
) -> ProductRevision | None:
    if product.current_revision_id is None:
        return None
    revision = session.get(ProductRevision, product.current_revision_id)
    if (
        revision is None
        or revision.product_id != product.id
        or revision.customer_id != customer_id
    ):
        return None
    return revision


def create_intel_notification(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    match_revision_id: uuid.UUID,
    title: str,
    body: str,
) -> tuple[Product, ProductRevision]:
    """Create or extend the INTEL_NOTIFICATION for a match revision."""
    _require_customer(identity, customer_id)
    revision = session.get(MatchRevision, match_revision_id)
    if revision is None or revision.customer_id != customer_id:
        raise NotFoundError("Match revision not found")
    refs = _source_refs(session, revision)
    digest = canonical_digest({"title": title, "body": body, "source_refs": refs})

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"products.intel_notification:{customer_id}:{match_revision_id}"},
    )
    product = session.execute(
        select(Product)
        .where(Product.match_revision_id == match_revision_id)
        .with_for_update()
    ).scalar_one_or_none()
    if product is not None:
        if product.product_type != PRODUCT_TYPE or product.customer_id != customer_id:
            raise ConflictError("Intel notification product invariant violated")
        current = _current_revision(session, product, customer_id)
        if current is not None and current.content_digest == digest:
            return product, current
    else:
        product = Product(
            id=uuid.uuid4(),
            customer_id=customer_id,
            hypothesis_id=None,
            harness_run_id=None,
            match_revision_id=match_revision_id,
            product_type=PRODUCT_TYPE,
            created_by=identity.user_id,
        )
        session.add(product)
        session.flush()

    next_no = session.execute(
        select(func.coalesce(func.max(ProductRevision.revision_no), 0) + 1).where(
            ProductRevision.product_id == product.id
        )
    ).scalar_one()
    revision_row = ProductRevision(
        id=uuid.uuid4(),
        product_id=product.id,
        customer_id=customer_id,
        revision_no=int(next_no),
        title=title,
        body=body,
        source_refs=refs,
        content_digest=digest,
        created_by=identity.user_id,
    )
    session.add(revision_row)
    session.flush()
    product.current_revision_id = revision_row.id
    session.flush()
    record(
        session,
        actor_id=identity.user_id,
        action=AUDIT_ACTION,
        object_type="product",
        object_id=product.id,
        customer_id=customer_id,
        revision_id=revision_row.id,
        payload={
            "match_revision_id": str(match_revision_id),
            "revision_no": revision_row.revision_no,
            "product_type": PRODUCT_TYPE,
        },
    )
    return product, revision_row


def list_intel_notifications(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[tuple[Product, ProductRevision]]:
    _require_customer(identity, customer_id)
    rows = session.execute(
        select(Product, ProductRevision)
        .join(
            ProductRevision,
            (ProductRevision.id == Product.current_revision_id)
            & (ProductRevision.product_id == Product.id)
            & (ProductRevision.customer_id == Product.customer_id),
        )
        .where(
            Product.product_type == PRODUCT_TYPE,
            Product.customer_id == customer_id,
        )
        .order_by(Product.created_at.desc(), Product.id.desc())
    ).all()
    return [(row[0], row[1]) for row in rows]


def get_intel_notification(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> tuple[Product, ProductRevision]:
    _require_customer(identity, customer_id)
    product = session.get(Product, notification_id)
    if (
        product is None
        or product.customer_id != customer_id
        or product.product_type != PRODUCT_TYPE
    ):
        raise NotFoundError("Intel notification not found")
    revision = _current_revision(session, product, customer_id)
    if revision is None:
        raise NotFoundError("Intel notification not found")
    return product, revision
