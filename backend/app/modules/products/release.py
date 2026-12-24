"""Approved export artifacts: head-only, human-approved, digest-idempotent."""

from __future__ import annotations

import json
import uuid
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.modules.analysis.models import Hypothesis
from app.modules.audit.service import record
from app.modules.customers.importing import canonical_digest
from app.modules.products.models import Product, ProductRevision

EXPORT_FORMATS = ("md", "json")
SOURCE_ENTITIES = ("report", "profile", "match", "hypothesis")
EXPORT_SCHEMA = "product-export/v1"

_FEED_COLUMNS = (
    "id, customer_id, product_id, revision_id, content_digest, format, "
    "actor_id, created_at, payload"
)


def _load_product(
    session: Session, identity: Identity, product_id: uuid.UUID
) -> Product:
    product = session.get(Product, product_id)
    if product is None or product.customer_id not in identity.customer_ids:
        raise NotFoundError("Product not found")
    return product


def _exact_source_refs(revision: ProductRevision) -> list[dict[str, str]]:
    """The revision must cite exactly report/profile/match/hypothesis once each."""
    raw = revision.source_refs
    if not isinstance(raw, list) or len(raw) != len(SOURCE_ENTITIES):
        raise ConflictError("Product revision provenance is incomplete")
    by_entity: dict[str, dict[str, str]] = {}
    for ref in raw:
        if not isinstance(ref, dict):
            raise ConflictError("Product revision provenance is incomplete")
        entity = ref.get("entity")
        revision_id = ref.get("revision_id")
        digest = ref.get("digest")
        if (
            entity not in SOURCE_ENTITIES
            or not isinstance(revision_id, str)
            or not isinstance(digest, str)
            or len(digest) != 64
        ):
            raise ConflictError("Product revision provenance is incomplete")
        try:
            uuid.UUID(revision_id)
        except ValueError as exc:
            raise ConflictError("Product revision provenance is incomplete") from exc
        if entity in by_entity:
            raise ConflictError("Product revision provenance is duplicated")
        by_entity[entity] = {
            "entity": cast(str, entity),
            "revision_id": revision_id,
            "digest": digest,
        }
    if set(by_entity) != set(SOURCE_ENTITIES):
        raise ConflictError("Product revision provenance is incomplete")
    return [by_entity[entity] for entity in SOURCE_ENTITIES]


def _approval_revision_id(refs: list[dict[str, str]]) -> uuid.UUID:
    return uuid.UUID(next(ref["revision_id"] for ref in refs if ref["entity"] == "hypothesis"))


def create_export(
    session: Session,
    identity: Identity,
    *,
    product_id: uuid.UUID,
    revision_id: uuid.UUID,
    expected_revision_id: uuid.UUID,
    export_format: str,
) -> dict[str, Any]:
    """Create (or return) one immutable export of the exact approved head."""
    if export_format not in EXPORT_FORMATS:
        raise ConflictError("Unknown export format")
    product = _load_product(session, identity, product_id)
    revision = session.get(ProductRevision, revision_id)
    if (
        revision is None
        or revision.product_id != product.id
        or revision.customer_id != product.customer_id
    ):
        raise NotFoundError("Product revision not found")
    if product.current_revision_id != revision_id:
        raise ConflictError("The requested revision is not head", message="STALE_REVISION")
    if expected_revision_id != revision_id:
        raise ConflictError("Expected revision does not match head", message="STALE_REVISION")
    if product.product_type != "ANALYSIS_BRIEF" or product.hypothesis_id is None:
        raise ConflictError("The head revision is not human-approved", message="NOT_APPROVED")

    hypothesis = session.get(Hypothesis, product.hypothesis_id)
    refs = _exact_source_refs(revision)
    approved_revision_id = _approval_revision_id(refs)
    if (
        hypothesis is None
        or hypothesis.status != "APPROVED"
        or hypothesis.current_revision_id != approved_revision_id
    ):
        raise ConflictError("The head revision is not human-approved", message="NOT_APPROVED")

    # The exporter is a second human: the draft author cannot release it.
    if revision.created_by == identity.user_id:
        raise ForbiddenError("The author cannot export their own draft")

    payload: dict[str, Any] = {
        "schema": EXPORT_SCHEMA,
        "customer_id": str(product.customer_id),
        "product_id": str(product.id),
        "revision_id": str(revision.id),
        "revision_no": revision.revision_no,
        "title": revision.title,
        "body": revision.body,
        "format": export_format,
        "source_refs": refs,
    }
    digest = canonical_digest(payload)

    inserted = session.execute(
        text(
            "INSERT INTO products.export_artifacts "
            "(id, customer_id, product_id, revision_id, content_digest, "
            "format, actor_id, payload) VALUES "
            "(:id, :customer_id, :product_id, :revision_id, :digest, "
            ":format, :actor_id, CAST(:payload AS jsonb)) "
            "ON CONFLICT (product_id, revision_id, content_digest, format) "
            "DO NOTHING RETURNING id, created_at"
        ),
        {
            "id": uuid.uuid4(),
            "customer_id": str(product.customer_id),
            "product_id": str(product.id),
            "revision_id": str(revision.id),
            "digest": digest,
            "format": export_format,
            "actor_id": str(identity.user_id),
            "payload": json.dumps(payload, sort_keys=True, ensure_ascii=False),
        },
    ).mappings().one_or_none()

    if inserted is None:
        existing = session.execute(
            text(
                f"SELECT {_FEED_COLUMNS} FROM products.authorized_export_feed() "
                "WHERE product_id = :product_id AND revision_id = :revision_id "
                "AND content_digest = :digest AND format = :format"
            ),
            {
                "product_id": product.id,
                "revision_id": revision.id,
                "digest": digest,
                "format": export_format,
            },
        ).mappings().one_or_none()
        if existing is None:
            raise ConflictError("Export artifact could not be resolved")
        return dict(existing)

    record(
        session,
        actor_id=identity.user_id,
        action="product.export.created",
        object_type="product",
        object_id=product.id,
        customer_id=product.customer_id,
        revision_id=revision.id,
        payload={
            "export_id": str(inserted["id"]),
            "format": export_format,
            "content_digest": digest,
        },
    )
    return {
        "id": inserted["id"],
        "customer_id": product.customer_id,
        "product_id": product.id,
        "revision_id": revision.id,
        "content_digest": digest,
        "format": export_format,
        "actor_id": identity.user_id,
        "created_at": inserted["created_at"],
        "payload": payload,
    }


def list_exports(
    session: Session, identity: Identity, product_id: uuid.UUID
) -> list[dict[str, Any]]:
    _load_product(session, identity, product_id)
    rows = session.execute(
        text(
            f"SELECT {_FEED_COLUMNS} FROM products.authorized_export_feed() "
            "WHERE product_id = :product_id "
            "ORDER BY created_at DESC, id DESC"
        ),
        {"product_id": product_id},
    ).mappings()
    return [dict(row) for row in rows]


def get_export(
    session: Session,
    identity: Identity,
    product_id: uuid.UUID,
    export_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    _load_product(session, identity, product_id)
    rows = session.execute(
        text(
            f"SELECT {_FEED_COLUMNS} FROM products.authorized_export_feed() "
            "WHERE product_id = :product_id "
            + ("AND id = :export_id " if export_id is not None else "")
            + "ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        {"product_id": product_id, "export_id": export_id},
    ).mappings().one_or_none()
    if rows is None:
        raise NotFoundError("Export artifact not found")
    return dict(rows)


def render_document(payload: dict[str, Any]) -> str:
    """Deterministic export body; the artifact digest covers `payload` itself."""
    if payload.get("format") == "json":
        return json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False)
    lines = [
        f"# {payload['title']}",
        "",
        str(payload["body"]),
        "",
        "## Source refs",
        "",
    ]
    for ref in payload["source_refs"]:
        lines.append(f"- {ref['entity']}: {ref['revision_id']} ({ref['digest']})")
    lines.append("")
    return "\n".join(lines)


def document_media_type(payload: dict[str, Any]) -> str:
    return "application/json" if payload.get("format") == "json" else "text/markdown"


def document_filename(export: dict[str, Any]) -> str:
    payload = export["payload"]
    suffix = "json" if payload.get("format") == "json" else "md"
    return f"product-{payload['product_id']}-rev-{payload['revision_no']}.{suffix}"
