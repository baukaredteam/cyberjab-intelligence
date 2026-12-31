"""Code-only composition of the unchanged `HuntHypothesisCard`.

The card is composed from a verified `HypothesisProposal`; `HuntPlan` and the
real `QueryDraft` AQL draft are outside this stage. The card is a review view
(PROPOSED), never a new hypothesis lifecycle, and the author may never review
it (HTTP 403).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from app.modules.harness.contracts import (
    HarnessSelfReviewDenied,
    HypothesisProposal,
    HypothesisProposalV2,
    RunContext,
)
from app.modules.hunting.contracts import (
    HuntAdmiralty,
    HuntAqlDraft,
    HuntEvidenceQuote,
    HuntHypothesisCard,
)
from app.modules.hunting.hunt_card_generator import build_minimal_aql_draft


def assert_not_self_review(
    *,
    reviewer_id: uuid.UUID,
    author_id: uuid.UUID | None,
    customer_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
) -> None:
    """Reject self-review with a 403-mapped error."""
    if author_id is not None and reviewer_id == author_id:
        raise HarnessSelfReviewDenied(customer_id=customer_id, run_id=run_id)


def _card_content_digest(
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_digest: str,
    technique_id: str,
    log_source_type: str,
    statement: str,
    evidence: Sequence[HuntEvidenceQuote],
    admiralty: HuntAdmiralty,
    aql: HuntAqlDraft,
) -> str:
    payload = {
        "customerId": str(customer_id),
        "reportId": str(report_id),
        "reportDigest": report_digest,
        "techniqueId": technique_id,
        "logSourceType": log_source_type,
        "statement": statement,
        "evidence": [
            {
                "quote": quote.quote,
                "reportRevisionId": str(quote.reportRevisionId),
                "reportDigest": quote.reportDigest,
                "verified": quote.verified,
            }
            for quote in sorted(
                evidence,
                key=lambda item: (
                    item.reportDigest,
                    str(item.reportRevisionId),
                    item.quote,
                ),
            )
        ],
        "admiralty": admiralty.model_dump(mode="json"),
        "aqlDraft": aql.model_dump(mode="json"),
    }
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compose_hunt_card(
    proposal: HypothesisProposal | HypothesisProposalV2,
    *,
    context: RunContext,
    aql_draft: HuntAqlDraft | None = None,
    card_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
) -> HuntHypothesisCard:
    """Compose the card contract from one verified S2 proposal."""
    if (
        proposal.customerId != context.customerId
        or proposal.reportId != context.reportId
        or proposal.reportDigest != context.reportDigest
    ):
        raise ValueError("proposal does not belong to the pinned RunContext")
    aql = aql_draft or build_minimal_aql_draft(
        technique_id=proposal.techniqueId,
        log_source_type=proposal.logSourceType,
    )
    digest = _card_content_digest(
        customer_id=proposal.customerId,
        report_id=proposal.reportId,
        report_digest=proposal.reportDigest,
        technique_id=proposal.techniqueId,
        log_source_type=proposal.logSourceType,
        statement=proposal.statement,
        evidence=proposal.evidence,
        admiralty=proposal.admiraltyProposal,
        aql=aql,
    )
    return HuntHypothesisCard(
        id=card_id or uuid.uuid5(uuid.NAMESPACE_URL, f"harness-card:{digest}"),
        customerId=proposal.customerId,
        reportId=proposal.reportId,
        reportDigest=proposal.reportDigest,
        techniqueId=proposal.techniqueId,
        logSourceType=proposal.logSourceType,
        statement=proposal.statement,
        evidence=list(proposal.evidence),
        admiralty=proposal.admiraltyProposal,
        aqlDraft=aql,
        status="PROPOSED",
        note=None,
        linkedCustomerId=None,
        linkedAsset=None,
        contentDigest=digest,
        createdAt=created_at or datetime.now(UTC),
    )


__all__ = ["assert_not_self_review", "compose_hunt_card"]
