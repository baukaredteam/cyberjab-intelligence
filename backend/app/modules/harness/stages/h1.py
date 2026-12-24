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


MAX_NOTE_IN_DETAILS = 500


def request_changes_count(
    gate_rows: Sequence[Mapping[str, Any]],
    *,
    artifact_ids: frozenset[uuid.UUID] | None = None,
) -> int:
    return sum(
        1
        for row in gate_rows
        if row.get("gate") == "H1"
        and row.get("outcome") == "REQUEST_CHANGES"
        and (
            artifact_ids is None
            or _row_artifact_id(row) in artifact_ids
        )
    )


def _row_artifact_id(row: Mapping[str, Any]) -> uuid.UUID | None:
    value = row.get("artifact_id")
    if value is None:
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def card_lineage_ids(
    artifacts: Sequence[Mapping[str, Any]], artifact_id: uuid.UUID
) -> frozenset[uuid.UUID]:
    by_id = {str(row["id"]): row for row in artifacts}
    ids: set[uuid.UUID] = set()
    current = str(artifact_id)
    while current in by_id:
        row = by_id[current]
        current_id = uuid.UUID(current)
        if current_id in ids:
            break
        ids.add(current_id)
        if row.get("artifact_type") != "HUNT_HYPOTHESIS_CARD_VIEW":
            break
        parent = row.get("parent_artifact_id")
        if parent is None:
            break
        parent_row = by_id.get(str(parent))
        if (
            parent_row is None
            or parent_row.get("artifact_type") != "HUNT_HYPOTHESIS_CARD_VIEW"
        ):
            break
        current = str(parent)
    return frozenset(ids)


def assert_round_allowed(
    gate_rows: Sequence[Mapping[str, Any]],
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_ids: frozenset[uuid.UUID] | None = None,
) -> int:
    count = request_changes_count(gate_rows, artifact_ids=artifact_ids)
    if count >= MAX_REQUEST_CHANGES_ROUNDS:
        raise HarnessAdvanceBlocked(
            "REVIEW_ROUND_LIMIT", customer_id=customer_id, run_id=run_id
        )
    return count + 1


def h1_reason_code(decision: str) -> str:
    return _REASON_CODES[decision]


def _normalized_note(note: str | None) -> str | None:
    if note is None:
        return None
    normalized = " ".join(note.split())
    return normalized or None


def note_digest(note: str | None) -> str | None:
    normalized = _normalized_note(note)
    if normalized is None:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def bounded_note(note: str | None) -> str | None:
    normalized = _normalized_note(note)
    if normalized is None:
        return None
    return normalized[:MAX_NOTE_IN_DETAILS]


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
    technique_id: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "expectedArtifactDigest": artifact_digest,
        "expectedArtifactId": str(artifact_id),
        "hypothesisId": str(hypothesis_id),
        "hypothesisRevisionId": str(hypothesis_revision_id),
        "previousHypothesisRevisionId": str(previous_hypothesis_revision_id),
        "techniqueId": technique_id,
        "decision": decision,
        "round": round_number,
        "feedbackId": str(feedback_id) if feedback_id is not None else None,
        "reviewAuditId": str(review_audit_id) if review_audit_id is not None else None,
        "note": bounded_note(note),
        "noteDigest": note_digest(note),
    }


def h1_transition(decision: str) -> RunTransition:
    return StageRegistry.next(
        RunState(status="WAITING_HUMAN", current_stage="H1"),
        GateResult(gate="H1", outcome=decision),
    )


__all__ = [
    "MAX_NOTE_IN_DETAILS",
    "MAX_REQUEST_CHANGES_ROUNDS",
    "H1Decision",
    "assert_round_allowed",
    "bounded_note",
    "card_lineage_ids",
    "h1_gate_details",
    "h1_reason_code",
    "h1_transition",
    "note_digest",
    "request_changes_count",
]
