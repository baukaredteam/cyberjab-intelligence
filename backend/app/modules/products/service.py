"""Product service: drafts only, created from an approved hypothesis."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, NotFoundError
from app.modules.analysis.models import Analysis, Hypothesis, HypothesisRevision
from app.modules.audit.service import record
from app.modules.customers.importing import canonical_digest
from app.modules.customers.models import ProfileRevision
from app.modules.products.models import Product, ProductRevision
from app.modules.relevance.models import MatchRevision


def _source_refs(session: Session, analysis: Analysis, hypothesis: Hypothesis,
                 revision: HypothesisRevision) -> list[dict[str, Any]]:
    match = session.get(MatchRevision, analysis.match_revision_id)
    profile = session.get(ProfileRevision, analysis.profile_revision_id)
    report = session.execute(
        text(
            "SELECT id AS report_revision_id, content_digest "
            "FROM intelligence.report_revision_meta(:revision_id)"
        ),
        {"revision_id": str(match.report_revision_id)},
    ).mappings().one_or_none() if match else None
    if match is None or profile is None or report is None:
        raise ConflictError("Analysis provenance is incomplete")
    return [
        {
            "entity": "report",
            "revision_id": str(report["report_revision_id"]),
            "digest": report["content_digest"],
        },
        {"entity": "profile", "revision_id": str(profile.id), "digest": profile.content_digest},
        {"entity": "match", "revision_id": str(match.id), "digest": match.content_digest},
        {
            "entity": "hypothesis",
            "revision_id": str(revision.id),
            "digest": revision.content_digest,
        },
    ]


def create_draft(
    session: Session,
    identity: Identity,
    *,
    analysis_id: uuid.UUID,
    title: str,
    body: str,
) -> ProductRevision:
    """Create (or extend) a notification draft; never approve, send or deliver."""
    analysis = session.get(Analysis, analysis_id)
    if analysis is None or analysis.customer_id not in identity.customer_ids:
        raise NotFoundError("Analysis not found")
    hypothesis = session.execute(
        select(Hypothesis).where(Hypothesis.analysis_id == analysis_id).with_for_update()
    ).scalar_one()
    if hypothesis.status != "APPROVED":
        raise ConflictError("A product draft requires an APPROVED hypothesis")
    if hypothesis.current_revision_id is None:
        raise ConflictError("Hypothesis has no revision")
    revision = session.get(HypothesisRevision, hypothesis.current_revision_id)
    if revision is None:
        raise ConflictError("Hypothesis revision is missing")

    refs = _source_refs(session, analysis, hypothesis, revision)
    digest = canonical_digest(
        {"title": title, "body": body, "source_refs": refs}
    )

    product = session.execute(
        select(Product).where(Product.hypothesis_id == hypothesis.id).with_for_update()
    ).scalar_one_or_none()
    if product is None:
        product = Product(
            id=uuid.uuid4(),
            customer_id=analysis.customer_id,
            hypothesis_id=hypothesis.id,
            created_by=identity.user_id,
        )
        session.add(product)
        session.flush()
    else:
        current = (
            session.get(ProductRevision, product.current_revision_id)
            if product.current_revision_id
            else None
        )
        if current is not None and current.content_digest == digest:
            return current

    next_no = (
        session.execute(
            select(func.coalesce(func.max(ProductRevision.revision_no), 0) + 1).where(
                ProductRevision.product_id == product.id
            )
        ).scalar_one()
    )
    revision_row = ProductRevision(
        id=uuid.uuid4(),
        product_id=product.id,
        customer_id=analysis.customer_id,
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
        action="product.draft.created",
        object_type="product",
        object_id=product.id,
        customer_id=analysis.customer_id,
        revision_id=revision_row.id,
        payload={"analysis_id": str(analysis_id), "revision_no": revision_row.revision_no},
    )
    return revision_row


@dataclass(frozen=True)
class PublishedHuntReportProduct:
    product_id: uuid.UUID
    revision_id: uuid.UUID
    created: bool
    content_digest: str


def publish_hunt_report(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    harness_run_id: uuid.UUID,
    title: str,
    body: str,
    source_refs: list[dict[str, Any]],
    content_digest: str,
) -> PublishedHuntReportProduct:
    """Create the DRAFT HUNT_REPORT product revision; never deliver or notify."""
    if customer_id not in identity.customer_ids:
        raise NotFoundError("Harness run not found")
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"harness.report:{customer_id}:{harness_run_id}"},
    )
    product = session.execute(
        select(Product)
        .where(
            Product.customer_id == customer_id,
            Product.harness_run_id == harness_run_id,
            Product.product_type == "HUNT_REPORT",
        )
        .with_for_update()
    ).scalar_one_or_none()
    if product is None:
        product = Product(
            id=uuid.uuid4(),
            customer_id=customer_id,
            hypothesis_id=None,
            product_type="HUNT_REPORT",
            harness_run_id=harness_run_id,
            created_by=identity.user_id,
        )
        session.add(product)
        session.flush()
    else:
        current = (
            session.get(ProductRevision, product.current_revision_id)
            if product.current_revision_id
            else None
        )
        if current is not None:
            if current.content_digest == content_digest:
                return PublishedHuntReportProduct(
                    product_id=product.id,
                    revision_id=current.id,
                    created=False,
                    content_digest=content_digest,
                )
            raise ConflictError("A HUNT_REPORT draft already exists for this run")

    next_no = (
        session.execute(
            select(func.coalesce(func.max(ProductRevision.revision_no), 0) + 1).where(
                ProductRevision.product_id == product.id
            )
        ).scalar_one()
    )
    revision_row = ProductRevision(
        id=uuid.uuid4(),
        product_id=product.id,
        customer_id=customer_id,
        revision_no=int(next_no),
        title=title[:300],
        body=body,
        source_refs=source_refs,
        content_digest=content_digest,
        created_by=identity.user_id,
    )
    session.add(revision_row)
    session.flush()
    product.current_revision_id = revision_row.id
    session.flush()
    record(
        session,
        actor_id=identity.user_id,
        action="product.hunt_report.draft_created",
        object_type="product",
        object_id=product.id,
        customer_id=customer_id,
        revision_id=revision_row.id,
        payload={
            "harness_run_id": str(harness_run_id),
            "revision_no": revision_row.revision_no,
            "product_type": "HUNT_REPORT",
        },
    )
    return PublishedHuntReportProduct(
        product_id=product.id,
        revision_id=revision_row.id,
        created=True,
        content_digest=content_digest,
    )


def get_product(session: Session, identity: Identity, product_id: uuid.UUID) -> dict[str, Any]:
    product = session.get(Product, product_id)
    if (
        product is None
        or product.customer_id not in identity.customer_ids
        or product.product_type != "ANALYSIS_BRIEF"
    ):
        raise NotFoundError("Product not found")
    revision = (
        session.get(ProductRevision, product.current_revision_id)
        if product.current_revision_id
        else None
    )
    if revision is None:
        raise NotFoundError("Product revision not found")
    return {"product": product, "revision": revision}


def list_products(session: Session, identity: Identity) -> list[dict[str, Any]]:
    products = session.execute(
        select(Product).where(
            Product.customer_id.in_(identity.customer_ids),
            Product.product_type == "ANALYSIS_BRIEF",
        )
    ).scalars()
    return [
        {
            "product": product,
            "revision": session.get(ProductRevision, product.current_revision_id)
            if product.current_revision_id
            else None,
        }
        for product in products
    ]
