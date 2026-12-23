"""S0 intake helpers: pinned context/report reads and tenant sector lookup.

All report reads go through the existing tenant-scoped definer projection; the
report revision id and digest pinned in RunContext are verified again before a
stage may read the body.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.agents.hypothesis_bridge import SqlAuthorizedReportRevisionReader
from app.modules.harness.contracts import (
    HarnessAdvanceBlocked,
    HarnessArtifactForbidden,
    HypothesisProposalBatch,
    IntelBrief,
    RunContext,
    StageArtifactInvalid,
)
from app.modules.harness.gates import (
    parse_hypothesis_batch,
    parse_intel_brief,
    parse_run_context,
)
from app.modules.hunting.hunt_card_generator import HuntReportRevision


def latest_artifact(
    artifacts: Sequence[Mapping[str, Any]],
    *,
    artifact_type: str,
    stage: str,
    status: str = "PROPOSED",
) -> dict[str, Any] | None:
    candidates = [
        dict(row)
        for row in artifacts
        if row.get("artifact_type") == artifact_type
        and row.get("stage") == stage
        and (status is None or row.get("status") == status)
    ]
    return candidates[-1] if candidates else None


def load_run_context_artifact(
    artifacts: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], RunContext]:
    row = latest_artifact(artifacts, artifact_type="RUN_CONTEXT", stage="S0")
    if row is None:
        raise StageArtifactInvalid("RUN_CONTEXT artifact is missing")
    return row, parse_run_context(row)


def load_intel_brief_artifact(
    artifacts: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], IntelBrief]:
    row = latest_artifact(artifacts, artifact_type="INTEL_BRIEF", stage="S1")
    if row is None:
        raise StageArtifactInvalid("INTEL_BRIEF artifact is missing")
    return row, parse_intel_brief(row)


def parse_batch_artifact(
    artifacts: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], HypothesisProposalBatch]:
    row = latest_artifact(artifacts, artifact_type="HYPOTHESIS_PROPOSAL", stage="S2")
    if row is None:
        raise StageArtifactInvalid("HYPOTHESIS_PROPOSAL artifact is missing")
    return row, parse_hypothesis_batch(row)


def load_pinned_report(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    context: RunContext,
) -> HuntReportRevision:
    """Read the report revision pinned by RunContext, tenant-scoped."""
    if (
        context.reportId is None
        or context.reportRevisionId is None
        or context.reportDigest is None
    ):
        raise HarnessAdvanceBlocked(
            "REPORT_PIN_REQUIRED", customer_id=customer_id, run_id=run_id
        )
    try:
        report = SqlAuthorizedReportRevisionReader(session).read_authorized_report(
            customer_id=customer_id,
            report_id=context.reportId,
            expected_digest=context.reportDigest,
        )
    except NotFoundError as exc:
        raise HarnessArtifactForbidden(customer_id=customer_id, run_id=run_id) from exc
    except ConflictError as exc:
        raise HarnessAdvanceBlocked(
            "REPORT_PIN_MISMATCH", customer_id=customer_id, run_id=run_id
        ) from exc
    if report.report_revision_id != context.reportRevisionId:
        raise HarnessAdvanceBlocked(
            "REPORT_PIN_MISMATCH", customer_id=customer_id, run_id=run_id
        )
    return report


def resolve_sector(
    session: Session, *, customer_id: uuid.UUID, report: HuntReportRevision
) -> str:
    """Customer sector for in-contour few-shot, falling back to report sectors."""
    sector = session.execute(
        text("SELECT sector FROM customers.organizations WHERE id = :customer_id"),
        {"customer_id": customer_id},
    ).scalar_one_or_none()
    if isinstance(sector, str) and sector.strip():
        return " ".join(sector.split())
    for candidate in report.sectors:
        if candidate.strip():
            return " ".join(candidate.split())
    return "unknown"


__all__ = [
    "latest_artifact",
    "load_intel_brief_artifact",
    "load_pinned_report",
    "load_run_context_artifact",
    "parse_batch_artifact",
    "resolve_sector",
]
