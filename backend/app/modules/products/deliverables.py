"""Unified tenant read-model for the three deliverable product types.

Only reads products with an intact current revision; never writes, exports,
delivers or calls a model.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.modules.products.models import Product, ProductRevision

DELIVERABLE_TYPES = ("ANALYSIS_BRIEF", "HUNT_REPORT", "INTEL_NOTIFICATION")


def list_deliverables(session: Session, identity: Identity) -> list[dict[str, Any]]:
    """Return current head revisions for every deliverable type in tenant scope."""
    customer_ids = tuple(identity.customer_ids)
    if not customer_ids:
        return []
    rows = session.execute(
        select(
            Product.id.label("id"),
            Product.customer_id.label("customer_id"),
            Product.product_type.label("product_type"),
            Product.hypothesis_id.label("hypothesis_id"),
            Product.match_revision_id.label("match_revision_id"),
            Product.harness_run_id.label("harness_run_id"),
            ProductRevision.id.label("revision_id"),
            ProductRevision.revision_no.label("revision_no"),
            ProductRevision.title.label("title"),
            ProductRevision.body.label("body"),
            ProductRevision.source_refs.label("source_refs"),
            ProductRevision.content_digest.label("content_digest"),
            ProductRevision.created_at.label("created_at"),
        )
        .join(
            ProductRevision,
            (ProductRevision.id == Product.current_revision_id)
            & (ProductRevision.product_id == Product.id)
            & (ProductRevision.customer_id == Product.customer_id),
        )
        .where(
            Product.product_type.in_(DELIVERABLE_TYPES),
            Product.customer_id.in_(customer_ids),
        )
        .order_by(Product.created_at.desc(), Product.id.desc())
    ).mappings()
    return [
        {
            "id": row["id"],
            "customer_id": row["customer_id"],
            "product_type": row["product_type"],
            "hypothesis_id": row["hypothesis_id"],
            "match_revision_id": row["match_revision_id"],
            "harness_run_id": row["harness_run_id"],
            "current_revision": {
                "id": row["revision_id"],
                "revision_no": row["revision_no"],
                "title": row["title"],
                "body": row["body"],
                "source_refs": row["source_refs"],
                "content_digest": row["content_digest"],
                "created_at": row["created_at"],
            },
        }
        for row in rows
    ]
