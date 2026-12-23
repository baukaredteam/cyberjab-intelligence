"""Human gate H1: REVIEWER-only decision bound to artifact digest and hypothesis card.

ACCEPT/REJECT delegate to the existing ``decide_hunt_hypothesis`` service
and its append-only CAS, feedback, audit and few-shot definers; the harness
then mirrors the decision as an append-only H1 gate result, run events and the
run-state CAS. REQUEST_CHANGES never touches ``hunting.*``: the hunting
hypothesis stays PROPOSED with its revision unchanged, the reviewed card
artifact is superseded and the run returns to S2 for a bounded new round.
Self-review is refused before any write (HTTP 403 + denial audit).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ForbiddenError
from app.modules.harness.contracts import (
    H1DecisionOut,
    H1DecisionRequest,
    HarnessAdvanceBlocked,
    HarnessRunNotFound,
    HarnessSelfReviewDenied,
    StageArtifactInvalid,
    assert_safe_value,
    sqlstate,
)
from app.modules.harness.gates import parse_card_view
from app.modules.harness.registry import InvalidTransition
from app.modules.harness.run_service import (
    acquire_run_advisory_lock,
    fetch_artifacts,
    fetch_events,
    fetch_gate_results,
    fetch_run_row,
    gate_result_view,
    require_role,
    require_tenant,
    run_view_from,
)
from app.modules.harness.stages.card_composition import assert_not_self_review
from app.modules.harness.stages.h1 import (
    assert_round_allowed,
    card_lineage_ids,
    h1_gate_details,
    h1_reason_code,
    h1_transition,
    request_changes_count,
)
from app.modules.hunting.review_service import (
    HuntDecisionRequest,
    SqlHuntReviewStore,
    decide_hunt_hypothesis,
)
from app.modules.identity.scope import apply_identity_scope

_TERMINAL_STATUSES = frozenset({"COMPLETED", "CANCELLED", "FAILED", "NO_GO"})
_FINAL_DECISIONS = frozenset({"ACCEPT", "REJECT"})
_REVIEW_ROLES: tuple[str, ...] = ("REVIEWER",)
ACTION_CARD_VIEW_PUBLISHED = "HARNESS_CARD_VIEW_PUBLISHED"
ACTION_M10_ROUTE_DENIED = "HUNT_HYPOTHESIS_HARNESS_ROUTE_DENIED"


def record_harness_card_published(
    session: Session,
    *,
    actor_id: uuid.UUID,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    artifact_id: uuid.UUID,
    digest: str,
) -> None:
    existing = session.execute(
        text(
            "SELECT 1 FROM governance.audit_events "
            "WHERE customer_id = :customer AND object_id = :hypothesis "
            "AND action = :action LIMIT 1"
        ),
        {
            "customer": customer_id,
            "hypothesis": hypothesis_id,
            "action": ACTION_CARD_VIEW_PUBLISHED,
        },
    ).scalar_one_or_none()
    if existing is not None:
        return
    payload = {
        "runId": str(run_id),
        "artifactId": str(artifact_id),
        "artifactDigest": digest,
    }
    assert_safe_value(payload)
    session.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, customer_id, "
            "correlation_id, payload) VALUES "
            "(:id, :actor, :action, 'hunt_hypothesis', :object_id, :customer, "
            ":corr, CAST(:payload AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "actor": actor_id,
            "action": ACTION_CARD_VIEW_PUBLISHED,
            "object_id": hypothesis_id,
            "customer": customer_id,
            "corr": str(run_id),
            "payload": json.dumps(payload, sort_keys=True, separators=(",", ":")),
        },
    )


def is_harness_origin_hypothesis(
    session: Session, *, customer_id: uuid.UUID, hypothesis_id: uuid.UUID
) -> bool:
    marker = session.execute(
        text(
            "SELECT 1 FROM governance.audit_events "
            "WHERE customer_id = :customer AND object_id = :hypothesis "
            "AND action = :action LIMIT 1"
        ),
        {
            "customer": customer_id,
            "hypothesis": hypothesis_id,
            "action": ACTION_CARD_VIEW_PUBLISHED,
        },
    ).scalar_one_or_none()
    return marker is not None


def _orig_text(exc: BaseException) -> str:
    return str(getattr(exc, "orig", exc)).lower()


def _append_human_event(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    event_type: str,
    payload: Mapping[str, Any],
    actor_id: uuid.UUID,
    artifact_id: uuid.UUID | None = None,
) -> uuid.UUID:
    assert_safe_value(payload)
    try:
        with session.begin_nested():
            seq = int(
                session.execute(
                    text("SELECT harness.next_run_event_seq(:customer, :run)"),
                    {"customer": customer_id, "run": run_id},
                ).scalar_one()
            )
            returned = session.execute(
                text(
                    "SELECT harness.append_run_event("
                    ":id, :customer, :run, :seq, 'H1', :event_type, :artifact, "
                    ":actor, 'USER', CAST(:payload AS jsonb))"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": customer_id,
                    "run": run_id,
                    "seq": seq,
                    "event_type": event_type,
                    "artifact": artifact_id,
                    "actor": actor_id,
                    "payload": json.dumps(
                        dict(payload), sort_keys=True, separators=(",", ":")
                    ),
                },
            ).scalar_one()
    except DBAPIError as exc:
        raise HarnessAdvanceBlocked(
            "EVENT_REJECTED", customer_id=customer_id, run_id=run_id
        ) from exc
    return uuid.UUID(str(returned))


def _append_h1_gate_result(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    outcome: str,
    reason_code: str,
    details: Mapping[str, Any],
    decided_by: uuid.UUID,
) -> uuid.UUID:
    assert_safe_value(details)
    try:
        with session.begin_nested():
            returned = session.execute(
                text(
                    "SELECT harness.append_gate_result("
                    ":id, :customer, :run, :artifact, 'H1', :outcome, "
                    ":reason, CAST(:details AS jsonb), :decided_by)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": customer_id,
                    "run": run_id,
                    "artifact": artifact_id,
                    "outcome": outcome,
                    "reason": reason_code,
                    "details": json.dumps(
                        dict(details), sort_keys=True, separators=(",", ":")
                    ),
                    "decided_by": decided_by,
                },
            ).scalar_one()
    except DBAPIError as exc:
        state = sqlstate(exc)
        message = _orig_text(exc)
        if "self-review" in message:
            raise HarnessSelfReviewDenied(
                customer_id=customer_id, run_id=run_id
            ) from exc
        if state == "40001":
            if "final human decision" in message:
                raise HarnessAdvanceBlocked(
                    "H1_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
                ) from exc
            if "stale artifact" in message:
                raise HarnessAdvanceBlocked(
                    "STALE_ARTIFACT_DIGEST", customer_id=customer_id, run_id=run_id
                ) from exc
            raise HarnessAdvanceBlocked(
                "H1_DECISION_CONFLICT", customer_id=customer_id, run_id=run_id
            ) from exc
        if state == "42501":
            raise HarnessAdvanceBlocked(
                "H1_DECISION_DENIED", customer_id=customer_id, run_id=run_id
            ) from exc
        raise HarnessAdvanceBlocked(
            "H1_DECISION_REJECTED", customer_id=customer_id, run_id=run_id
        ) from exc
    return uuid.UUID(str(returned))


def _cas_artifact_status(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    expected_revision_id: uuid.UUID,
    status: str,
) -> None:
    try:
        with session.begin_nested():
            session.execute(
                text(
                    "SELECT harness.cas_artifact_status(:customer, :artifact, "
                    ":expected, :status)"
                ),
                {
                    "customer": customer_id,
                    "artifact": artifact_id,
                    "expected": expected_revision_id,
                    "status": status,
                },
            ).scalar_one()
    except DBAPIError as exc:
        if sqlstate(exc) == "40001":
            raise HarnessAdvanceBlocked(
                "STALE_ARTIFACT_REVISION", customer_id=customer_id, run_id=run_id
            ) from exc
        raise HarnessAdvanceBlocked(
            "INVALID_ARTIFACT_TRANSITION", customer_id=customer_id, run_id=run_id
        ) from exc


def _cas_run_state(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    expected_revision_id: uuid.UUID,
    status: str,
    stage: str,
) -> uuid.UUID:
    try:
        with session.begin_nested():
            returned = session.execute(
                text(
                    "SELECT harness.cas_run_state(:customer, :run, :expected, "
                    ":status, :stage)"
                ),
                {
                    "customer": customer_id,
                    "run": run_id,
                    "expected": expected_revision_id,
                    "status": status,
                    "stage": stage,
                },
            ).scalar_one()
    except DBAPIError as exc:
        if sqlstate(exc) == "40001":
            raise HarnessAdvanceBlocked(
                "STALE_RUN_REVISION", customer_id=customer_id, run_id=run_id
            ) from exc
        raise HarnessAdvanceBlocked(
            "INVALID_TRANSITION", customer_id=customer_id, run_id=run_id
        ) from exc
    return uuid.UUID(str(returned))


def decide_h1(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    request: H1DecisionRequest,
) -> H1DecisionOut:
    """Record one REVIEWER H1 decision bound to artifact digest and revision."""
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, _REVIEW_ROLES, customer_id=customer_id, run_id=run_id)
    run_row = fetch_run_row(session, customer_id, run_id)
    if run_row is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    acquire_run_advisory_lock(session, customer_id=customer_id, run_id=run_id)
    try:
        with session.begin_nested():
            session.execute(
                text("SELECT harness.next_run_event_seq(:customer, :run)"),
                {"customer": customer_id, "run": run_id},
            ).scalar_one()
    except DBAPIError as exc:
        if sqlstate(exc) == "42501":
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id) from exc
        raise
    run_row = fetch_run_row(session, customer_id, run_id)
    if run_row is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    if (
        str(run_row["status"]) != "WAITING_HUMAN"
        or str(run_row["current_stage"]) != "H1"
    ):
        raise HarnessAdvanceBlocked(
            "RUN_NOT_AT_H1", customer_id=customer_id, run_id=run_id
        )

    artifacts = fetch_artifacts(session, customer_id, run_id)
    artifact = next(
        (
            row
            for row in artifacts
            if str(row["id"]) == str(request.artifactId)
            and row["artifact_type"] == "HUNT_HYPOTHESIS_CARD_VIEW"
            and row["stage"] == "S4_VIEW"
        ),
        None,
    )
    if artifact is None:
        raise HarnessAdvanceBlocked(
            "CARD_ARTIFACT_NOT_FOUND", customer_id=customer_id, run_id=run_id
        )
    if str(artifact["digest"]) != request.expectedArtifactDigest:
        raise HarnessAdvanceBlocked(
            "STALE_ARTIFACT_DIGEST", customer_id=customer_id, run_id=run_id
        )
    if artifact["status"] != "PROPOSED":
        raise HarnessAdvanceBlocked(
            "H1_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
        )
    try:
        view = parse_card_view(artifact)
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
        ) from exc
    if (
        view.card.customerId != customer_id
        or str(view.card.reportId) != str(artifact.get("report_id"))
        or view.card.reportDigest != artifact.get("report_digest")
    ):
        raise HarnessAdvanceBlocked(
            "CARD_BINDING_MISMATCH", customer_id=customer_id, run_id=run_id
        )
    if view.card.id != request.hypothesisId:
        raise HarnessAdvanceBlocked(
            "HYPOTHESIS_MISMATCH", customer_id=customer_id, run_id=run_id
        )

    # Self-review helper runs before any write on the HTTP path.
    author_id = cast(uuid.UUID | None, artifact.get("created_by"))
    if author_id is None:
        raise ForbiddenError("The card author is unknown; review is denied")
    assert_not_self_review(
        reviewer_id=identity.user_id,
        author_id=author_id,
        customer_id=customer_id,
        run_id=run_id,
    )
    requester_id = cast(uuid.UUID | None, run_row.get("requested_by"))
    if requester_id is not None and identity.user_id == requester_id:
        raise HarnessSelfReviewDenied(customer_id=customer_id, run_id=run_id)

    gate_rows = fetch_gate_results(session, customer_id, run_id)
    artifact_id = cast(uuid.UUID, artifact["id"])
    artifact_digest = str(artifact["digest"])
    artifact_revision = cast(uuid.UUID, artifact["revision_id"])
    lineage_ids = card_lineage_ids(artifacts, artifact_id)
    if any(
        str(row.get("artifact_id")) == str(artifact_id)
        and row.get("gate") == "H1"
        and row.get("outcome") in _FINAL_DECISIONS
        for row in gate_rows
    ):
        raise HarnessAdvanceBlocked(
            "H1_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
        )
    store = SqlHuntReviewStore(session)
    feedback_id: uuid.UUID | None = None
    review_audit_id: uuid.UUID | None = None
    hypothesis_status: Literal["ACCEPTED", "REJECTED", "PROPOSED"]
    hypothesis_revision: uuid.UUID
    if request.decision == "REQUEST_CHANGES":
        round_number = assert_round_allowed(
            gate_rows,
            customer_id=customer_id,
            run_id=run_id,
            artifact_ids=lineage_ids,
        )
        stored = store.get(
            customer_id=customer_id, hypothesis_id=request.hypothesisId
        )
        if stored is None or stored.card.status not in ("PROPOSED", "IN_REVIEW"):
            raise HarnessAdvanceBlocked(
                "H1_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
            )
        if stored.revision_id != request.expectedRevisionId:
            raise HarnessAdvanceBlocked(
                "STALE_HYPOTHESIS_REVISION", customer_id=customer_id, run_id=run_id
            )
        hypothesis_status = "PROPOSED"
        hypothesis_revision = request.expectedRevisionId
    else:
        round_number = request_changes_count(gate_rows, artifact_ids=lineage_ids) + 1
        review = decide_hunt_hypothesis(
            identity,
            customer_id=customer_id,
            hypothesis_id=request.hypothesisId,
            request=HuntDecisionRequest(
                expectedRevisionId=request.expectedRevisionId,
                decision=request.decision,
                note=request.note,
                linkedCustomerId=request.linkedCustomerId,
                linkedAsset=request.linkedAsset,
            ),
            store=store,
            sector=store.customer_sector(customer_id),
        )
        feedback_id = review.feedbackId
        review_audit_id = review.auditId
        hypothesis_status = review.status
        hypothesis_revision = review.revisionId

    details = h1_gate_details(
        artifact_id=artifact_id,
        artifact_digest=artifact_digest,
        hypothesis_id=request.hypothesisId,
        hypothesis_revision_id=hypothesis_revision,
        previous_hypothesis_revision_id=request.expectedRevisionId,
        decision=request.decision,
        round_number=round_number,
        feedback_id=feedback_id,
        review_audit_id=review_audit_id,
        technique_id=view.card.techniqueId,
        note=request.note,
    )
    gate_result_id = _append_h1_gate_result(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        outcome=request.decision,
        reason_code=h1_reason_code(request.decision),
        details=details,
        decided_by=identity.user_id,
    )
    _cas_artifact_status(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        expected_revision_id=artifact_revision,
        status=(
            "ACCEPTED"
            if request.decision == "ACCEPT"
            else "REJECTED"
            if request.decision == "REJECT"
            else "SUPERSEDED"
        ),
    )
    event_payload = {
        "decision": request.decision,
        "artifactId": str(artifact_id),
        "artifactDigest": artifact_digest,
        "hypothesisId": str(request.hypothesisId),
        "hypothesisRevisionId": str(hypothesis_revision),
        "gateResultId": str(gate_result_id),
        "round": round_number,
    }
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        event_type="HUMAN_DECISION",
        payload=event_payload,
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        event_type="GATE_RESULT",
        payload={
            "gate": "H1",
            "outcome": request.decision,
            "reasonCode": h1_reason_code(request.decision),
            "artifactId": str(artifact_id),
            "artifactDigest": artifact_digest,
            "gateResultId": str(gate_result_id),
        },
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    transition = None
    if request.decision == "REQUEST_CHANGES":
        try:
            transition = h1_transition("REQUEST_CHANGES")
        except InvalidTransition as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_TRANSITION", customer_id=customer_id, run_id=run_id
            ) from exc
    else:
        remaining_proposed = [
            row
            for row in artifacts
            if row.get("artifact_type") == "HUNT_HYPOTHESIS_CARD_VIEW"
            and row.get("stage") == "S4_VIEW"
            and row.get("status") == "PROPOSED"
            and str(row.get("id")) != str(artifact_id)
        ]
        if not remaining_proposed:
            any_accepted = request.decision == "ACCEPT" or any(
                row.get("artifact_type") == "HUNT_HYPOTHESIS_CARD_VIEW"
                and row.get("stage") == "S4_VIEW"
                and row.get("status") == "ACCEPTED"
                for row in artifacts
            )
            try:
                transition = h1_transition("ACCEPT" if any_accepted else "REJECT")
            except InvalidTransition as exc:
                raise HarnessAdvanceBlocked(
                    "INVALID_TRANSITION", customer_id=customer_id, run_id=run_id
                ) from exc
    if transition is not None:
        if transition.status in _TERMINAL_STATUSES:
            _append_human_event(
                session,
                customer_id=customer_id,
                run_id=run_id,
                event_type="RUN_FINISHED",
                payload={
                    "status": transition.status,
                    "stage": transition.current_stage,
                    "reasonCode": h1_reason_code("REJECT"),
                },
                actor_id=identity.user_id,
                artifact_id=artifact_id,
            )
        _cas_run_state(
            session,
            customer_id=customer_id,
            run_id=run_id,
            expected_revision_id=cast(uuid.UUID, run_row["revision_id"]),
            status=transition.status,
            stage=transition.current_stage,
        )

    updated = fetch_run_row(session, customer_id, run_id)
    if updated is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    events = fetch_events(session, customer_id, run_id)
    gates = fetch_gate_results(session, customer_id, run_id)
    gate_row = next(
        (row for row in gates if str(row.get("id")) == str(gate_result_id)), None
    )
    if gate_row is None:
        raise HarnessAdvanceBlocked(
            "GATE_RESULT_MISSING", customer_id=customer_id, run_id=run_id
        )
    return H1DecisionOut(
        run=run_view_from(updated, events),
        gateResult=gate_result_view(gate_row),
        decision=request.decision,
        artifactId=artifact_id,
        artifactDigest=artifact_digest,
        hypothesisId=request.hypothesisId,
        hypothesisStatus=hypothesis_status,
        hypothesisRevisionId=hypothesis_revision,
        feedbackId=feedback_id,
        auditId=review_audit_id,
        round=round_number,
    )


__all__ = [
    "ACTION_CARD_VIEW_PUBLISHED",
    "ACTION_M10_ROUTE_DENIED",
    "assert_not_self_review",
    "decide_h1",
    "is_harness_origin_hypothesis",
    "record_harness_card_published",
]
