"""Approved export artifacts: head-only, human-approved, digest-idempotent."""

from __future__ import annotations

import json
import re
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
from app.modules.relevance.models import MatchRevision

EXPORT_FORMATS = ("md", "json")
SOURCE_ENTITIES = ("report", "profile", "match", "hypothesis")
EXPORT_SCHEMA = "product-export/v1"

_FEED_COLUMNS = (
    "id, customer_id, product_id, revision_id, content_digest, format, "
    "actor_id, created_at, payload"
)
_DIGEST = re.compile(r"[0-9a-f]{64}")
_INTEL_REF_KEYS = {"entity", "revision_id", "digest"}
_HUNT_REF_KEYS = {"artifactId", "digest"}
_H3_ACCEPT_SQL = """
SELECT 1
FROM harness.authorized_gate_results(
  :run_id, ARRAY[:customer_id]::uuid[]
) g
JOIN harness.authorized_artifacts(
  :run_id, ARRAY[:customer_id]::uuid[]
) a
  ON a.id = g.artifact_id
 AND a.run_id = g.run_id
 AND a.customer_id = g.customer_id
WHERE g.run_id = :run_id
  AND g.customer_id = :customer_id
  AND g.gate = 'H3'
  AND g.outcome = 'ACCEPT'
  AND a.artifact_type = 'HUNT_REPORT_DRAFT'
  AND a.status = 'ACCEPTED'
  AND g.details ->> 'expectedArtifactDigest' = a.digest
  AND g.details ->> 'productId' = :product_id
  AND g.details ->> 'productRevisionId' = :revision_id
LIMIT 1
"""


def _provenance_mismatch(detail: str) -> ConflictError:
    return ConflictError(detail, message="PROVENANCE_MISMATCH")


def _parse_uuid(value: object) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _require_intel_shape(product: Product) -> None:
    if (
        product.hypothesis_id is not None
        or product.harness_run_id is not None
        or product.match_revision_id is None
    ):
        raise _provenance_mismatch("Intel notification provenance shape is invalid")


def _require_hunt_shape(product: Product) -> None:
    if (
        product.hypothesis_id is not None
        or product.harness_run_id is None
        or product.match_revision_id is not None
    ):
        raise _provenance_mismatch("Hunt report provenance shape is invalid")


def _intel_source_refs(raw: object) -> tuple[dict[str, str], dict[str, str]]:
    """Exactly one report ref and one match ref, with strict keys and values."""
    if not isinstance(raw, list) or len(raw) != 2:
        raise _provenance_mismatch("Intel notification provenance is incomplete")
    by_entity: dict[str, dict[str, str]] = {}
    for ref in raw:
        if not isinstance(ref, dict) or set(ref) != _INTEL_REF_KEYS:
            raise _provenance_mismatch("Intel notification provenance is incomplete")
        entity = ref["entity"]
        revision_id = ref["revision_id"]
        digest = ref["digest"]
        if (
            not isinstance(entity, str)
            or entity not in ("report", "match")
            or entity in by_entity
            or not isinstance(revision_id, str)
            or _parse_uuid(revision_id) is None
            or not isinstance(digest, str)
            or _DIGEST.fullmatch(digest) is None
        ):
            raise _provenance_mismatch("Intel notification provenance is invalid")
        by_entity[entity] = {
            "entity": entity,
            "revision_id": revision_id,
            "digest": digest,
        }
    if set(by_entity) != {"report", "match"}:
        raise _provenance_mismatch("Intel notification provenance is incomplete")
    return by_entity["report"], by_entity["match"]


def _hunt_source_refs(raw: object) -> list[dict[str, str]]:
    """Non-empty artifact refs with exact keys, unique ids and valid digests."""
    if not isinstance(raw, list) or not raw:
        raise _provenance_mismatch("Hunt report provenance is incomplete")
    seen: set[uuid.UUID] = set()
    refs: list[dict[str, str]] = []
    for ref in raw:
        if not isinstance(ref, dict) or set(ref) != _HUNT_REF_KEYS:
            raise _provenance_mismatch("Hunt report provenance is incomplete")
        artifact_id = ref["artifactId"]
        digest = ref["digest"]
        parsed = _parse_uuid(artifact_id)
        if (
            parsed is None
            or not isinstance(artifact_id, str)
            or parsed in seen
            or not isinstance(digest, str)
            or _DIGEST.fullmatch(digest) is None
        ):
            raise _provenance_mismatch("Hunt report provenance is invalid")
        seen.add(parsed)
        refs.append({"artifactId": artifact_id, "digest": digest})
    return refs


def _verify_intel_provenance(
    session: Session,
    product: Product,
    report_ref: dict[str, str],
    match_ref: dict[str, str],
) -> None:
    report_revision_id = _parse_uuid(report_ref["revision_id"])
    match_revision_id = _parse_uuid(match_ref["revision_id"])
    if (
        report_revision_id is None
        or match_revision_id is None
        or product.match_revision_id != match_revision_id
    ):
        raise _provenance_mismatch("Intel notification match revision does not match")

    match_revision = session.get(MatchRevision, product.match_revision_id)
    if (
        match_revision is None
        or match_revision.customer_id != product.customer_id
        or match_revision.report_revision_id != report_revision_id
    ):
        raise _provenance_mismatch("Intel notification match revision is invalid")

    meta = session.execute(
        text(
            "SELECT id AS report_revision_id, content_digest "
            "FROM intelligence.report_revision_meta(:revision_id)"
        ),
        {"revision_id": str(report_revision_id)},
    ).mappings().one_or_none()
    if (
        meta is None
        or meta["report_revision_id"] != report_revision_id
        or meta["content_digest"] != report_ref["digest"]
        or match_revision.content_digest != match_ref["digest"]
    ):
        raise _provenance_mismatch("Intel notification provenance does not match")


def _require_h3_accept(
    session: Session, product: Product, revision: ProductRevision
) -> None:
    if product.harness_run_id is None:
        raise _provenance_mismatch("Hunt report has no harness run")
    accepted = session.execute(
        text(_H3_ACCEPT_SQL),
        {
            "run_id": product.harness_run_id,
            "customer_id": product.customer_id,
            "product_id": str(product.id),
            "revision_id": str(revision.id),
        },
    ).first()
    if accepted is None:
        raise _provenance_mismatch("Hunt report has no accepted H3 gate")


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
    if product.product_type == "INTEL_NOTIFICATION":
        _require_intel_shape(product)
        report_ref, match_ref = _intel_source_refs(revision.source_refs)
        _verify_intel_provenance(session, product, report_ref, match_ref)
        refs = [report_ref, match_ref]
    elif product.product_type == "HUNT_REPORT":
        _require_hunt_shape(product)
        refs = _hunt_source_refs(revision.source_refs)
        _require_h3_accept(session, product, revision)
    else:
        if product.product_type != "ANALYSIS_BRIEF" or product.hypothesis_id is None:
            raise ConflictError(
                "The head revision is not human-approved", message="NOT_APPROVED"
            )
        hypothesis = session.get(Hypothesis, product.hypothesis_id)
        refs = _exact_source_refs(revision)
        approved_revision_id = _approval_revision_id(refs)
        if (
            hypothesis is None
            or hypothesis.status != "APPROVED"
            or hypothesis.current_revision_id != approved_revision_id
        ):
            raise ConflictError(
                "The head revision is not human-approved", message="NOT_APPROVED"
            )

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
        if "entity" in ref:
            lines.append(f"- {ref['entity']}: {ref['revision_id']} ({ref['digest']})")
        else:
            lines.append(f"- artifact: {ref['artifactId']} ({ref['digest']})")
    lines.append("")
    return "\n".join(lines)


def document_media_type(payload: dict[str, Any]) -> str:
    return "application/json" if payload.get("format") == "json" else "text/markdown"


def document_filename(export: dict[str, Any]) -> str:
    payload = export["payload"]
    suffix = "json" if payload.get("format") == "json" else "md"
    return f"product-{payload['product_id']}-rev-{payload['revision_no']}.{suffix}"
