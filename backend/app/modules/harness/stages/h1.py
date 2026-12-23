"""Pure H1 helpers: round limit, reason codes, gate details and transitions.

The human gate is code over the append-only gate rows: a third
REQUEST_CHANGES on the same run is refused with 409 REVIEW_ROUND_LIMIT, and
every decision carries the pinned artifact digest plus the hypothesis revision
binding into the append-only gate details.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from app.modules.harness.contracts import HarnessAdvanceBlocked
from app.modules.harness.registry import (
    GateResult,
    RunState,
    RunTransition,
    StageRegistry,
)

H1Decision = Literal["ACCEPT", "REJECT", "REQUEST_CHANGES"]
MAX_REQUEST_CHANGES_ROUNDS = 2

_REASON_CODES: dict[str, str] = {
    "ACCEPT": "HUMAN_ACCEPTED",
    "REJECT": "HUMAN_REJECTED",
    "REQUEST_CHANGES": "HUMAN_REQUESTED_CHANGES",
}


def request_changes_count(gate_rows: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        1
        for row in gate_rows
        if row.get("gate") == "H1" and row.get("outcome") == "REQUEST_CHANGES"
    )


def assert_round_allowed(
    gate_rows: Sequence[Mapping[str, Any]],
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
) -> int:
    """Return the 1-based round number; refuse a third REQUEST_CHANGES."""
    count = request_changes_count(gate_rows)
    if count >= MAX_REQUEST_CHANGES_ROUNDS:
        raise HarnessAdvanceBlocked(
            "REVIEW_ROUND_LIMIT", customer_id=customer_id, run_id=run_id
        )
    return count + 1


def h1_reason_code(decision: str) -> str:
    return _REASON_CODES[decision]


def note_digest(note: str | None) -> str | None:
    if note is None:
        return None
    normalized = " ".join(note.split())
    if not normalized:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def h1_gate_details(
    *,
    artifact_id: uuid.UUID,
    artifact_digest: str,
    hypothesis_id: uuid.UUID,
    hypothesis_revision_id: uuid.UUID,
    previous_hypothesis_revision_id: uuid.UUID,
    decision: str,
    round_number: int,
    feedback_id: uuid.UUID | None = None,
    review_audit_id: uuid.UUID | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Bounded gate details accepted by the 0045 append_gate_result definer."""
    return {
        "expectedArtifactDigest": artifact_digest,
        "expectedArtifactId": str(artifact_id),
        "hypothesisId": str(hypothesis_id),
        "hypothesisRevisionId": str(hypothesis_revision_id),
        "previousHypothesisRevisionId": str(previous_hypothesis_revision_id),
        "decision": decision,
        "round": round_number,
        "feedbackId": str(feedback_id) if feedback_id is not None else None,
        "reviewAuditId": str(review_audit_id) if review_audit_id is not None else None,
        "noteDigest": note_digest(note),
    }


def h1_transition(decision: str) -> RunTransition:
    return StageRegistry.next(
        RunState(status="WAITING_HUMAN", current_stage="H1"),
        GateResult(gate="H1", outcome=decision),
    )


__all__ = [
    "MAX_REQUEST_CHANGES_ROUNDS",
    "H1Decision",
    "assert_round_allowed",
    "h1_gate_details",
    "h1_reason_code",
    "h1_transition",
    "note_digest",
    "request_changes_count",
]
