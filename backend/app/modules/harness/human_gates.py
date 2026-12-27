"""Harness gates: S6 outcome intake, human gates H1/H2.

H1 delegates ACCEPT/REJECT to the existing ``decide_hunt_hypothesis`` service
and its append-only CAS, feedback, audit and few-shot definers; the harness
then mirrors the decision as an append-only H1 gate result, run events and the
run-state CAS. H1 REQUEST_CHANGES never touches ``hunting.*``.

S6 outcome intake validates manual ANALYST input against the pinned accepted
card, HuntPlan and QueryDraft batch, derives the coverage-bounded HuntOutcome,
appends it as an immutable artifact, evaluates G5 and parks the run at H2.
H2 is a REVIEWER-only per-artifact decision bound to ``(artifact.id, digest)``:
ACCEPT moves to S7, REJECT/REQUEST_CHANGES return to S6 for a new revision.
Self-review is refused before any write (HTTP 403 + denial audit); a repeat
final decision is refused with 409. Neither path mutates
``hunting.hunt_hypotheses`` status and neither performs a network call.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ForbiddenError, ValidationError
from app.modules.harness.artifact_store import ArtifactStore, seal_stage_artifact
from app.modules.harness.contracts import (
    H1DecisionOut,
    H1DecisionRequest,
    H2DecisionOut,
    H2DecisionRequest,
    H3DecisionOut,
    H3DecisionRequest,
    HarnessAdvanceBlocked,
    HarnessMemoryRevisionDenied,
    HarnessRunNotFound,
    HarnessSelfReviewDenied,
    HuntOutcome,
    HuntOutcomeIntake,
    OutcomeRecordOut,
    RunContext,
    StageArtifactInvalid,
    assert_safe_value,
    rework_note_missing,
    sqlstate,
)
from app.modules.harness.gates import (
    evaluate_g5,
    parse_card_view,
    parse_hunt_outcome,
    parse_hunt_plan,
    parse_hunt_report_draft,
    parse_memory_candidate_batch,
    parse_query_draft_batch,
    parse_run_context,
)
from app.modules.harness.registry import (
    GateResult,
    InvalidTransition,
    RunState,
    StageRegistry,
)
from app.modules.harness.run_service import (
    acquire_run_advisory_lock,
    artifact_view,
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
from app.modules.harness.stages.outcome import (
    build_hunt_outcome,
    h2_gate_details,
    h2_reason_code,
    h2_transition,
)
from app.modules.harness.stages.report import (
    h3_gate_details,
    h3_reason_code,
    h3_transition,
    memory_proposal,
    publish_hunt_report,
    validate_candidate_refs,
    validate_report_refs,
)
from app.modules.hunting.review_service import (
    HuntDecisionRequest,
    HuntFeedbackRecord,
    SqlHuntReviewStore,
    decide_hunt_hypothesis,
)
from app.modules.identity.scope import apply_identity_scope
from app.modules.memory.service import accept as accept_memory

_TERMINAL_STATUSES = frozenset({"COMPLETED", "CANCELLED", "FAILED", "NO_GO"})
_FINAL_DECISIONS = frozenset({"ACCEPT", "REJECT"})
_REVIEW_ROLES: tuple[str, ...] = ("REVIEWER",)
_INTAKE_ROLES: tuple[str, ...] = ("ANALYST",)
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
    stage: str = "H1",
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
                    ":id, :customer, :run, :seq, :stage, :event_type, :artifact, "
                    ":actor, 'USER', CAST(:payload AS jsonb))"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": customer_id,
                    "run": run_id,
                    "seq": seq,
                    "stage": stage,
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


def _append_gate_result(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    outcome: str,
    reason_code: str,
    details: Mapping[str, Any],
    decided_by: uuid.UUID | None,
    gate: str = "H1",
) -> uuid.UUID:
    assert_safe_value(details)
    try:
        with session.begin_nested():
            returned = session.execute(
                text(
                    "SELECT harness.append_gate_result("
                    ":id, :customer, :run, :artifact, :gate, :outcome, "
                    ":reason, CAST(:details AS jsonb), :decided_by)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": customer_id,
                    "run": run_id,
                    "artifact": artifact_id,
                    "gate": gate,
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
                    f"{gate}_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
                ) from exc
            if "stale artifact" in message:
                raise HarnessAdvanceBlocked(
                    "STALE_ARTIFACT_DIGEST", customer_id=customer_id, run_id=run_id
                ) from exc
            raise HarnessAdvanceBlocked(
                f"{gate}_DECISION_CONFLICT", customer_id=customer_id, run_id=run_id
            ) from exc
        if state == "42501":
            raise HarnessAdvanceBlocked(
                f"{gate}_DECISION_DENIED", customer_id=customer_id, run_id=run_id
            ) from exc
        raise HarnessAdvanceBlocked(
            f"{gate}_DECISION_REJECTED", customer_id=customer_id, run_id=run_id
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
) -> uuid.UUID:
    try:
        with session.begin_nested():
            returned = session.execute(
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
    return uuid.UUID(str(returned))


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
    if rework_note_missing(request.decision, request.note):
        raise ValidationError("note is required when decision is REQUEST_CHANGES")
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
    gate_result_id = _append_gate_result(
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


def _lock_run_for_decision(
    session: Session, *, customer_id: uuid.UUID, run_id: uuid.UUID
) -> dict[str, Any]:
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
    locked = fetch_run_row(session, customer_id, run_id)
    if locked is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    return locked


def _pinned_artifact(
    artifacts: Sequence[Mapping[str, Any]],
    *,
    artifact_id: uuid.UUID,
    digest: str,
    artifact_type: str,
    stage: str,
) -> Mapping[str, Any] | None:
    for row in artifacts:
        if (
            str(row.get("id")) == str(artifact_id)
            and str(row.get("digest")) == digest
            and row.get("artifact_type") == artifact_type
            and row.get("stage") == stage
        ):
            return row
    return None


def record_outcome(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    intake: HuntOutcomeIntake,
) -> OutcomeRecordOut:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, _INTAKE_ROLES, customer_id=customer_id, run_id=run_id)
    run_row = _lock_run_for_decision(session, customer_id=customer_id, run_id=run_id)
    if (
        str(run_row["status"]) != "RUNNING"
        or str(run_row["current_stage"]) != "S6"
    ):
        raise HarnessAdvanceBlocked(
            "RUN_NOT_AT_S6", customer_id=customer_id, run_id=run_id
        )
    artifacts = fetch_artifacts(session, customer_id, run_id)
    accepted_cards = [
        row
        for row in artifacts
        if row.get("artifact_type") == "HUNT_HYPOTHESIS_CARD_VIEW"
        and row.get("stage") == "S4_VIEW"
        and row.get("status") == "ACCEPTED"
    ]
    card_row = next(
        (row for row in accepted_cards if str(row.get("digest")) == intake.cardDigest),
        None,
    )
    if card_row is None:
        raise HarnessAdvanceBlocked(
            "CARD_NOT_ACCEPTED", customer_id=customer_id, run_id=run_id
        )
    try:
        view = parse_card_view(card_row)
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "CARD_BINDING_MISMATCH", customer_id=customer_id, run_id=run_id
        ) from exc
    if view.customerId != customer_id or view.runId != run_id:
        raise HarnessAdvanceBlocked(
            "CARD_BINDING_MISMATCH", customer_id=customer_id, run_id=run_id
        )
    plan_row = _pinned_artifact(
        artifacts,
        artifact_id=view.planRef.artifactId,
        digest=view.planRef.digest,
        artifact_type="HUNT_PLAN",
        stage="S3",
    )
    query_row = _pinned_artifact(
        artifacts,
        artifact_id=view.queryRef.artifactId,
        digest=view.queryRef.digest,
        artifact_type="QUERY_DRAFT",
        stage="S4",
    )
    if plan_row is None or query_row is None:
        raise HarnessAdvanceBlocked(
            "PINNED_ARTIFACT_MISSING", customer_id=customer_id, run_id=run_id
        )
    try:
        plan = parse_hunt_plan(plan_row)
        query_batch = parse_query_draft_batch(query_row)
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "PINNED_ARTIFACT_INVALID", customer_id=customer_id, run_id=run_id
        ) from exc
    if plan.customerId != customer_id or plan.runId != run_id:
        raise HarnessAdvanceBlocked(
            "PLAN_BINDING_MISMATCH", customer_id=customer_id, run_id=run_id
        )
    if query_batch.planRef.artifactId != uuid.UUID(str(plan_row["id"])) or (
        query_batch.planRef.digest != str(plan_row["digest"])
    ):
        raise HarnessAdvanceBlocked(
            "QUERY_PLAN_PIN_MISMATCH", customer_id=customer_id, run_id=run_id
        )
    if intake.hypothesisRef != plan.hypothesisRef:
        raise HarnessAdvanceBlocked(
            "HYPOTHESIS_PIN_MISMATCH", customer_id=customer_id, run_id=run_id
        )
    outcome = build_hunt_outcome(
        intake,
        customer_id=customer_id,
        run_id=run_id,
        plan=plan,
        query_batch=query_batch,
    )

    context_rows = [
        row
        for row in artifacts
        if row.get("artifact_type") == "RUN_CONTEXT" and row.get("stage") == "S0"
    ]
    if not context_rows:
        raise HarnessAdvanceBlocked(
            "RUN_CONTEXT_MISSING", customer_id=customer_id, run_id=run_id
        )
    try:
        context: RunContext = parse_run_context(context_rows[-1])
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "RUN_CONTEXT_INVALID", customer_id=customer_id, run_id=run_id
        ) from exc
    prior_outcomes = [
        row
        for row in artifacts
        if row.get("artifact_type") == "HUNT_OUTCOME" and row.get("stage") == "S6"
    ]
    parent_id = (
        uuid.UUID(str(prior_outcomes[-1]["id"])) if prior_outcomes else None
    )
    sealed = seal_stage_artifact(
        "HUNT_OUTCOME",
        "S6",
        outcome,
        report_id=context.reportId,
        report_revision_id=context.reportRevisionId,
        report_digest=context.reportDigest,
        profile_revision_id=context.profileRevisionId,
        inventory_revision_id=context.inventoryRevisionId,
        parent_artifact_id=parent_id,
    )
    artifact_id, created = ArtifactStore(session).append(
        customer_id=customer_id,
        run_id=run_id,
        artifact=sealed,
        created_by=identity.user_id,
    )
    if not created:
        raise HarnessAdvanceBlocked(
            "OUTCOME_UNCHANGED", customer_id=customer_id, run_id=run_id
        )
    artifacts = fetch_artifacts(session, customer_id, run_id)
    artifact_row = next(
        (row for row in artifacts if str(row.get("id")) == str(artifact_id)), None
    )
    if artifact_row is None:
        raise HarnessAdvanceBlocked(
            "ARTIFACT_NOT_FOUND", customer_id=customer_id, run_id=run_id
        )
    try:
        gate_eval = evaluate_g5(
            run_row,
            artifact_row,
            plan=plan,
            query_batch=query_batch,
            accepted_card_digests=(intake.cardDigest,),
        )
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "OUTCOME_INTEGRITY_FAILED", customer_id=customer_id, run_id=run_id
        ) from exc
    gate_result_id = _append_gate_result(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        gate="G5",
        outcome=gate_eval.outcome,
        reason_code=gate_eval.reason_code,
        details=gate_eval.details,
        decided_by=None,
    )
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage="S6",
        event_type="ARTIFACT_APPENDED",
        payload={
            "artifactId": str(artifact_id),
            "digest": sealed.digest,
            "artifactType": "HUNT_OUTCOME",
            "stage": "S6",
            "verdict": outcome.verdict,
            "escalate": outcome.escalate,
            "gateResultId": str(gate_result_id),
        },
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage="S6",
        event_type="GATE_RESULT",
        payload={
            "gate": "G5",
            "outcome": gate_eval.outcome,
            "reasonCode": gate_eval.reason_code,
            "artifactId": str(artifact_id),
            "artifactDigest": sealed.digest,
            "gateResultId": str(gate_result_id),
            "verdict": outcome.verdict,
            "escalate": outcome.escalate,
        },
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    try:
        transition = StageRegistry.next(
            RunState(
                status=str(run_row["status"]),
                current_stage=str(run_row["current_stage"]),
            ),
            GateResult(gate="G5", outcome=gate_eval.outcome),
        )
    except InvalidTransition as exc:
        raise HarnessAdvanceBlocked(
            "INVALID_TRANSITION", customer_id=customer_id, run_id=run_id
        ) from exc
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
    return OutcomeRecordOut(
        run=run_view_from(updated, events),
        artifact=artifact_view(artifact_row),
        gateResult=gate_result_view(gate_row),
        outcome=outcome,
    )


def decide_h2(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    request: H2DecisionRequest,
) -> H2DecisionOut:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, _REVIEW_ROLES, customer_id=customer_id, run_id=run_id)
    run_row = _lock_run_for_decision(session, customer_id=customer_id, run_id=run_id)
    if (
        str(run_row["status"]) != "WAITING_HUMAN"
        or str(run_row["current_stage"]) != "H2"
    ):
        raise HarnessAdvanceBlocked(
            "RUN_NOT_AT_H2", customer_id=customer_id, run_id=run_id
        )
    artifacts = fetch_artifacts(session, customer_id, run_id)
    artifact = next(
        (
            row
            for row in artifacts
            if str(row.get("id")) == str(request.artifactId)
            and row.get("artifact_type") == "HUNT_OUTCOME"
            and row.get("stage") == "S6"
        ),
        None,
    )
    if artifact is None:
        raise HarnessAdvanceBlocked(
            "OUTCOME_ARTIFACT_NOT_FOUND", customer_id=customer_id, run_id=run_id
        )
    if str(artifact["digest"]) != request.expectedArtifactDigest:
        raise HarnessAdvanceBlocked(
            "STALE_ARTIFACT_DIGEST", customer_id=customer_id, run_id=run_id
        )
    if artifact["status"] != "PROPOSED":
        raise HarnessAdvanceBlocked(
            "H2_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
        )
    try:
        outcome: HuntOutcome = parse_hunt_outcome(artifact)
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
        ) from exc

    author_id = cast(uuid.UUID | None, artifact.get("created_by"))
    if author_id is None:
        raise ForbiddenError("The outcome author is unknown; review is denied")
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
    if any(
        str(row.get("artifact_id")) == str(artifact_id)
        and row.get("gate") == "H2"
        and row.get("outcome") in _FINAL_DECISIONS
        for row in gate_rows
    ):
        raise HarnessAdvanceBlocked(
            "H2_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
        )
    round_number = (
        sum(
            1
            for row in gate_rows
            if row.get("gate") == "H2" and str(row.get("artifact_id")) == str(artifact_id)
        )
        + 1
    )
    details = h2_gate_details(
        artifact_id=artifact_id,
        artifact_digest=artifact_digest,
        expected_revision_id=artifact_revision,
        decision=request.decision,
        round_number=round_number,
        verdict=outcome.verdict,
        escalate=outcome.escalate,
        note=request.note,
    )
    gate_result_id = _append_gate_result(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        gate="H2",
        outcome=request.decision,
        reason_code=h2_reason_code(request.decision),
        details=details,
        decided_by=identity.user_id,
    )
    new_revision_id = _cas_artifact_status(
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
        "verdict": outcome.verdict,
        "escalate": outcome.escalate,
        "gateResultId": str(gate_result_id),
        "round": round_number,
        "newRevisionId": str(new_revision_id),
    }
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage="H2",
        event_type="HUMAN_DECISION",
        payload=event_payload,
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage="H2",
        event_type="GATE_RESULT",
        payload={
            "gate": "H2",
            "outcome": request.decision,
            "reasonCode": h2_reason_code(request.decision),
            "artifactId": str(artifact_id),
            "artifactDigest": artifact_digest,
            "gateResultId": str(gate_result_id),
        },
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    try:
        transition = h2_transition(request.decision)
    except InvalidTransition as exc:
        raise HarnessAdvanceBlocked(
            "INVALID_TRANSITION", customer_id=customer_id, run_id=run_id
        ) from exc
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
    return H2DecisionOut(
        run=run_view_from(updated, events),
        gateResult=gate_result_view(gate_row),
        decision=request.decision,
        artifactId=artifact_id,
        artifactDigest=artifact_digest,
        verdict=outcome.verdict,
        escalate=outcome.escalate,
        round=round_number,
    )


def _latest_stage_artifact(
    artifacts: Sequence[Mapping[str, Any]],
    *,
    artifact_type: str,
    stage: str,
) -> Mapping[str, Any] | None:
    rows = [
        row
        for row in artifacts
        if row.get("artifact_type") == artifact_type and row.get("stage") == stage
    ]
    return rows[-1] if rows else None


def _resolve_promoted_revision(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Mapping[str, Any]:
    row = (
        session.execute(
            text(
                "SELECT entity_id, customer_id, revision_id, author_id, "
                "content_digest, is_head FROM memory.revision_fact("
                "'HYPOTHESIS', :revision_id)"
            ),
            {"revision_id": revision_id},
        )
        .mappings()
        .first()
    )
    if row is None or row.get("customer_id") != customer_id:
        raise HarnessMemoryRevisionDenied(customer_id=customer_id, run_id=run_id)
    if row.get("author_id") is not None and str(row["author_id"]) == str(reviewer_id):
        raise HarnessSelfReviewDenied(customer_id=customer_id, run_id=run_id)
    if not bool(row.get("is_head")):
        raise HarnessAdvanceBlocked(
            "STALE_MEMORY_REVISION", customer_id=customer_id, run_id=run_id
        )
    return dict(row)


def decide_h3(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    request: H3DecisionRequest,
) -> H3DecisionOut:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, _REVIEW_ROLES, customer_id=customer_id, run_id=run_id)
    run_row = _lock_run_for_decision(session, customer_id=customer_id, run_id=run_id)
    if (
        str(run_row["status"]) != "WAITING_HUMAN"
        or str(run_row["current_stage"]) != "H3"
    ):
        raise HarnessAdvanceBlocked(
            "RUN_NOT_AT_H3", customer_id=customer_id, run_id=run_id
        )
    artifacts = fetch_artifacts(session, customer_id, run_id)
    artifact = next(
        (
            row
            for row in artifacts
            if str(row.get("id")) == str(request.artifactId)
            and row.get("artifact_type") == "HUNT_REPORT_DRAFT"
            and row.get("stage") == "S7"
        ),
        None,
    )
    if artifact is None:
        raise HarnessAdvanceBlocked(
            "REPORT_ARTIFACT_NOT_FOUND", customer_id=customer_id, run_id=run_id
        )
    if str(artifact.get("digest")) != request.expectedArtifactDigest:
        raise HarnessAdvanceBlocked(
            "STALE_ARTIFACT_DIGEST", customer_id=customer_id, run_id=run_id
        )
    if artifact.get("status") != "PROPOSED":
        raise HarnessAdvanceBlocked(
            "H3_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
        )
    try:
        report = parse_hunt_report_draft(artifact)
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
        ) from exc
    if report.customerId != customer_id or report.runId != run_id:
        raise HarnessAdvanceBlocked(
            "REPORT_BINDING_MISMATCH", customer_id=customer_id, run_id=run_id
        )
    digest_by_id = {uuid.UUID(str(row["id"])): str(row["digest"]) for row in artifacts}
    try:
        validate_report_refs(report, digest_by_id)
    except Exception as exc:
        raise HarnessAdvanceBlocked(
            "REPORT_REF_MISMATCH", customer_id=customer_id, run_id=run_id
        ) from exc

    candidate_row = _latest_stage_artifact(
        artifacts, artifact_type="MEMORY_CANDIDATE", stage="S7"
    )
    if candidate_row is None:
        raise HarnessAdvanceBlocked(
            "MEMORY_CANDIDATE_MISSING", customer_id=customer_id, run_id=run_id
        )
    try:
        candidate_batch = parse_memory_candidate_batch(candidate_row)
        validate_candidate_refs(candidate_batch, digest_by_id)
    except StageArtifactInvalid as exc:
        raise HarnessAdvanceBlocked(
            "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
        ) from exc
    except Exception as exc:
        raise HarnessAdvanceBlocked(
            "MEMORY_CANDIDATE_MISMATCH", customer_id=customer_id, run_id=run_id
        ) from exc
    if (
        candidate_batch.customerId != customer_id
        or candidate_batch.runId != run_id
    ):
        raise HarnessAdvanceBlocked(
            "MEMORY_CANDIDATE_MISMATCH", customer_id=customer_id, run_id=run_id
        )

    author_id = cast(uuid.UUID | None, artifact.get("created_by"))
    if author_id is None:
        raise ForbiddenError("The report author is unknown; review is denied")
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
    if any(
        str(row.get("artifact_id")) == str(artifact_id)
        and row.get("gate") == "H3"
        and row.get("outcome") in _FINAL_DECISIONS
        for row in gate_rows
    ):
        raise HarnessAdvanceBlocked(
            "H3_ALREADY_DECIDED", customer_id=customer_id, run_id=run_id
        )
    round_number = (
        sum(
            1
            for row in gate_rows
            if row.get("gate") == "H3" and str(row.get("artifact_id")) == str(artifact_id)
        )
        + 1
    )

    memory_record_ids: list[uuid.UUID] = []
    memory_deferred = False
    product_id: uuid.UUID | None = None
    product_revision_id: uuid.UUID | None = None
    feedback_ids: list[uuid.UUID] = []
    if request.decision == "ACCEPT":
        if request.memoryRevisionId is not None:
            promoted = _resolve_promoted_revision(
                session,
                customer_id=customer_id,
                run_id=run_id,
                reviewer_id=identity.user_id,
                revision_id=request.memoryRevisionId,
            )
            for candidate in candidate_batch.candidates:
                accepted_record = accept_memory(
                    session,
                    identity,
                    memory_proposal(
                        candidate,
                        entity_id=cast(uuid.UUID, promoted["entity_id"]),
                        revision_id=cast(uuid.UUID, promoted["revision_id"]),
                        revision_digest=str(promoted["content_digest"]),
                        run_id=run_id,
                    ),
                )
                memory_record_ids.append(accepted_record.id)
        else:
            memory_deferred = bool(candidate_batch.candidates)

        try:
            published = publish_hunt_report(
                session,
                identity,
                customer_id=customer_id,
                run_id=run_id,
                report=report,
            )
        except DBAPIError as exc:
            raise HarnessAdvanceBlocked(
                "REPORT_PUBLISH_REJECTED", customer_id=customer_id, run_id=run_id
            ) from exc
        product_id = published.product_id
        product_revision_id = published.revision_id

        store = SqlHuntReviewStore(session)
        sector = " ".join(store.customer_sector(customer_id).split())[:100]
        now = datetime.now(UTC)
        feedback_text = request.editedStatement
        for row in artifacts:
            if (
                row.get("artifact_type") != "HUNT_HYPOTHESIS_CARD_VIEW"
                or row.get("stage") != "S4_VIEW"
                or row.get("status") != "ACCEPTED"
            ):
                continue
            view = parse_card_view(row)
            statement = feedback_text or view.card.statement
            feedback_ids.append(
                store.append_feedback(
                    HuntFeedbackRecord(
                        id=uuid.uuid4(),
                        customer_id=customer_id,
                        hypothesis_id=view.card.id,
                        kind="EDIT" if feedback_text else "ACCEPT",
                        sector=sector or None,
                        technique_id=view.card.techniqueId,
                        accepted_statement=statement[:2000],
                        reviewer_id=identity.user_id,
                        created_at=now,
                    )
                )
            )

    details = h3_gate_details(
        artifact_id=artifact_id,
        artifact_digest=artifact_digest,
        expected_revision_id=artifact_revision,
        decision=request.decision,
        round_number=round_number,
        memory_total=len(candidate_batch.candidates),
        memory_record_ids=memory_record_ids,
        memory_deferred=memory_deferred,
        product_id=product_id,
        product_revision_id=product_revision_id,
        feedback_ids=feedback_ids,
        note=request.note,
        edited_statement=request.editedStatement,
    )
    reason_code = h3_reason_code(request.decision, deferred=memory_deferred)
    gate_result_id = _append_gate_result(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        gate="H3",
        outcome=request.decision,
        reason_code=reason_code,
        details=details,
        decided_by=identity.user_id,
    )
    _cas_artifact_status(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        expected_revision_id=artifact_revision,
        status="ACCEPTED" if request.decision == "ACCEPT" else "REJECTED",
    )
    event_payload = {
        "decision": request.decision,
        "artifactId": str(artifact_id),
        "artifactDigest": artifact_digest,
        "verdict": report.verdict,
        "escalation": report.escalation,
        "memoryDeferred": memory_deferred,
        "memoryAccepted": len(memory_record_ids),
        "productRevisionId": (
            str(product_revision_id) if product_revision_id is not None else None
        ),
        "gateResultId": str(gate_result_id),
        "round": round_number,
    }
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage="H3",
        event_type="HUMAN_DECISION",
        payload=event_payload,
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    _append_human_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage="H3",
        event_type="GATE_RESULT",
        payload={
            "gate": "H3",
            "outcome": request.decision,
            "reasonCode": reason_code,
            "artifactId": str(artifact_id),
            "artifactDigest": artifact_digest,
            "gateResultId": str(gate_result_id),
        },
        actor_id=identity.user_id,
        artifact_id=artifact_id,
    )
    try:
        transition = h3_transition(request.decision)
    except InvalidTransition as exc:
        raise HarnessAdvanceBlocked(
            "INVALID_TRANSITION", customer_id=customer_id, run_id=run_id
        ) from exc
    if transition.status in _TERMINAL_STATUSES:
        _append_human_event(
            session,
            customer_id=customer_id,
            run_id=run_id,
            stage="H3",
            event_type="RUN_FINISHED",
            payload={
                "status": transition.status,
                "stage": transition.current_stage,
                "reasonCode": reason_code,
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
    return H3DecisionOut(
        run=run_view_from(updated, events),
        gateResult=gate_result_view(gate_row),
        decision=request.decision,
        artifactId=artifact_id,
        artifactDigest=artifact_digest,
        verdict=report.verdict,
        escalation=report.escalation,
        memoryRecordIds=tuple(memory_record_ids),
        memoryDeferred=memory_deferred,
        productId=product_id,
        productRevisionId=product_revision_id,
        feedbackIds=tuple(feedback_ids),
        round=round_number,
    )


__all__ = [
    "ACTION_CARD_VIEW_PUBLISHED",
    "ACTION_M10_ROUTE_DENIED",
    "assert_not_self_review",
    "decide_h1",
    "decide_h2",
    "decide_h3",
    "is_harness_origin_hypothesis",
    "record_harness_card_published",
    "record_outcome",
]
