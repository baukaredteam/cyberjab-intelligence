"""Target adapters for Copilot suggestion Apply (M12 H-05).

Every adapter only calls existing public services and gates; nothing writes
directly to ``hunting.*``, ``memory.*`` or ``products.*``. ``HUNT_PLAN`` and
``QUERY_DRAFT`` append a new PROPOSED revision with the referenced artifact as
its parent through the existing harness ``ArtifactStore`` and evaluate the
existing G3/G4 gates; the old artifact and the run state stay untouched.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    AppError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
)
from app.modules.audit.service import record as record_audit
from app.modules.copilot import contracts as c
from app.modules.copilot.errors import (
    CopilotApplyTargetConflict,
    CopilotApplyTargetNotReady,
    CopilotContextNotFound,
)
from app.modules.customers import approval_service
from app.modules.customers.importing import canonical_digest
from app.modules.harness import run_service
from app.modules.harness.artifact_store import (
    ArtifactStore,
    ValidatedArtifact,
    seal_stage_artifact,
)
from app.modules.harness.contracts import (
    HuntPlan,
    MemoryCandidateBatch,
    PlanRequirement,
    PlanWindow,
    QueryDraft,
    QueryDraftBatch,
    assert_safe_value,
)
from app.modules.harness.gates import (
    GateEvaluation,
    evaluate_g3,
    evaluate_g4,
    parse_hunt_plan,
    parse_query_draft_batch,
)
from app.modules.harness.stages.planner import inventory_field_schema
from app.modules.harness.stages.query import query_digest
from app.modules.hunting import aql_static_check, review_service
from app.modules.hunting import log_onboarding as hunt_log_onboarding
from app.modules.hunting.contracts import HuntFieldMapping
from app.modules.hunting.log_onboarding import RedactionNotConfirmed


class FieldSuggestionPortLike(Protocol):
    """Structural port supplied by the interface layer (no integration import here)."""

    def propose(self, redacted_excerpt: str, detected_format: str) -> Any: ...


class _RefModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class H1QueueResultRef(_RefModel):
    kind: Literal["H1_QUEUE"]
    runId: uuid.UUID
    hypothesisId: uuid.UUID
    hypothesisRevisionId: uuid.UUID
    queue: Literal["H1"]


class HarnessArtifactResultRef(_RefModel):
    kind: Literal["HARNESS_ARTIFACT"]
    runId: uuid.UUID
    artifactId: uuid.UUID
    artifactDigest: c.Digest64
    stage: Literal["S3", "S4"]
    gateOutcome: Literal["GO", "CONDITIONAL", "PASS"]


class H3QueueResultRef(_RefModel):
    kind: Literal["H3_QUEUE"]
    runId: uuid.UUID
    artifactId: uuid.UUID
    artifactDigest: c.Digest64
    queue: Literal["H3"]
    candidateIndex: int | None = Field(default=None, ge=0, le=100)


class OnboardingFieldSuggestionResultRef(_RefModel):
    kind: Literal["ONBOARDING_FIELD_SUGGESTION"]
    onboardingSuggestionId: uuid.UUID
    uploadId: uuid.UUID
    inventoryRevisionId: uuid.UUID


class AuditNoteResultRef(_RefModel):
    kind: Literal["AUDIT_NOTE"]
    auditEventId: uuid.UUID


def _not_ready(reason: str) -> CopilotApplyTargetNotReady:
    exc = CopilotApplyTargetNotReady(reason)
    exc.message = f"Suggestion target is not ready ({reason})"
    return exc


def _conflict(reason: str) -> CopilotApplyTargetConflict:
    exc = CopilotApplyTargetConflict(reason)
    exc.message = f"Suggestion target rejected the apply ({reason})"
    return exc


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        if isinstance(parsed, Mapping):
            return {str(key): item for key, item in parsed.items()}
    return {}


def _payload(kind: str, row: Mapping[str, Any]) -> tuple[Any, Any]:
    try:
        target_ref = c.validate_target_ref(kind, _json_object(row.get("target_ref")))
        body = c.validate_body(kind, _json_object(row.get("body")))
    except (PydanticValidationError, ValueError) as exc:
        raise _conflict("invalid_suggestion_payload") from exc
    return target_ref, body


def _same(left: object, right: object) -> bool:
    return str(left) == str(right)


def _active_run(session: Session, customer_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, Any]:
    run_row = run_service.fetch_run_row(session, customer_id, run_id)
    if run_row is None or str(run_row["status"]) not in ("RUNNING", "WAITING_HUMAN"):
        raise _conflict("run_not_active")
    return run_row


def _inventory_revision(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> tuple[str, Mapping[str, Any]]:
    try:
        state = approval_service.revision_state(
            session, identity, customer_id, "inventory", revision_id
        )
    except NotFoundError as exc:
        raise _conflict("inventory_not_found") from exc
    if not state.active:
        raise _conflict("inventory_not_approved")
    raw = state.revision.content
    content: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return str(state.revision.content_digest), content


def _append_harness_event(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    stage: str,
    event_type: str,
    artifact_id: uuid.UUID,
    payload: Mapping[str, Any],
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
            candidate = uuid.uuid4()
            returned = session.execute(
                text(
                    "SELECT harness.append_run_event(:id, :customer, :run, :seq, "
                    ":stage, :event_type, :artifact, NULL, 'SYSTEM', "
                    "CAST(:payload AS jsonb))"
                ),
                {
                    "id": candidate,
                    "customer": customer_id,
                    "run": run_id,
                    "seq": seq,
                    "stage": stage,
                    "event_type": event_type,
                    "artifact": artifact_id,
                    "payload": json.dumps(dict(payload), sort_keys=True, separators=(",", ":")),
                },
            ).scalar_one()
    except DBAPIError as exc:
        raise _conflict("event_rejected") from exc
    return uuid.UUID(str(returned))


def _record_gate_and_events(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    artifact_digest: str,
    suggestion_id: uuid.UUID,
    stage: str,
    gate: str,
    gate_eval: GateEvaluation,
    advance_key: str,
) -> None:
    details = dict(gate_eval.details)
    assert_safe_value(details)
    try:
        with session.begin_nested():
            gate_result_id = uuid.UUID(
                str(
                    session.execute(
                        text(
                            "SELECT harness.append_gate_result(:id, :customer, :run, "
                            ":artifact, :gate, :outcome, :reason, "
                            "CAST(:details AS jsonb), NULL)"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "customer": customer_id,
                            "run": run_id,
                            "artifact": artifact_id,
                            "gate": gate,
                            "outcome": gate_eval.outcome,
                            "reason": gate_eval.reason_code,
                            "details": json.dumps(details, sort_keys=True, separators=(",", ":")),
                        },
                    ).scalar_one()
                )
            )
    except DBAPIError as exc:
        raise _conflict("gate_record_rejected") from exc
    _append_harness_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage=stage,
        event_type="ARTIFACT_APPENDED",
        artifact_id=artifact_id,
        payload={
            "artifactId": str(artifact_id),
            "digest": artifact_digest,
            "artifactType": "HUNT_PLAN" if gate == "G3" else "QUERY_DRAFT",
            "stage": stage,
            "advanceKey": advance_key,
        },
    )
    _append_harness_event(
        session,
        customer_id=customer_id,
        run_id=run_id,
        stage=stage,
        event_type="GATE_RESULT",
        artifact_id=artifact_id,
        payload={
            "gate": gate,
            "outcome": gate_eval.outcome,
            "reasonCode": gate_eval.reason_code,
            "artifactId": str(artifact_id),
            "artifactDigest": artifact_digest,
            "gateResultId": str(gate_result_id),
            "advanceKey": advance_key,
        },
    )


def _advance_key(suggestion_id: uuid.UUID) -> str:
    return hashlib.sha256(f"explicit|copilot:{suggestion_id}".encode()).hexdigest()


_MAX_REVISION_ROUNDS = 32


def _append_artifact_revision(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact: Any,
) -> tuple[uuid.UUID, bool]:
    store = ArtifactStore(session)
    try:
        return store.append(
            customer_id=customer_id,
            run_id=run_id,
            artifact=artifact,
            created_by=identity.user_id,
        )
    except AppError as exc:
        raise _conflict("artifact_append_rejected") from exc


def apply_hunt_hypothesis(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
) -> dict[str, Any]:
    target_ref, body = _payload("HUNT_HYPOTHESIS", row)
    target_ref = cast(c.CopilotHuntHypothesisTargetRef, target_ref)
    body = cast(c.CopilotHuntHypothesisBody, body)
    run_id = target_ref.runId
    if body.runId != run_id or not _same(row.get("target_run_id"), run_id):
        raise _conflict("body_target_mismatch")
    run_row = run_service.fetch_run_row(session, customer_id, run_id)
    if (
        run_row is None
        or str(run_row["status"]) != "WAITING_HUMAN"
        or str(run_row["current_stage"]) != "H1"
    ):
        raise _not_ready("run_not_waiting_h1")
    column_hypothesis = cast(uuid.UUID | None, row.get("target_hypothesis_id"))
    hypothesis_id = target_ref.hypothesisId or column_hypothesis
    if hypothesis_id is None:
        raise _not_ready("card_missing")
    if column_hypothesis is not None and column_hypothesis != hypothesis_id:
        raise _conflict("body_target_mismatch")
    store = review_service.SqlHuntReviewStore(session)
    try:
        view = review_service.get_hunt_hypothesis(
            identity,
            customer_id=customer_id,
            hypothesis_id=hypothesis_id,
            store=store,
        )
    except NotFoundError as exc:
        raise _not_ready("card_missing") from exc
    if view.status != "PROPOSED":
        raise _not_ready("card_missing")
    if view.reportId != target_ref.reportId or view.reportDigest != target_ref.reportDigest:
        raise _not_ready("card_missing")
    if (
        target_ref.hypothesisRevisionId is not None
        and target_ref.hypothesisRevisionId != view.revisionId
    ):
        raise _conflict("hypothesis_revision_stale")
    ref = H1QueueResultRef(
        kind="H1_QUEUE",
        runId=run_id,
        hypothesisId=view.id,
        hypothesisRevisionId=view.revisionId,
        queue="H1",
    )
    return ref.model_dump(mode="json", exclude_none=True)


def _requirement_source(code: str, statement: str) -> str:
    prefix = f"{code}: "
    source = statement[len(prefix) :] if statement.startswith(prefix) else statement
    return source.strip()[:200] or code[:200]


def _build_plan(
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    parent: HuntPlan,
    body: c.CopilotHuntPlanBody,
    rework_round: int | None = None,
) -> HuntPlan:
    plan = body.plan
    requirements = tuple(
        PlanRequirement(
            dataComponent=item.code[:200],
            available=item.status == "available",
            source=_requirement_source(item.code, item.statement),
        )
        for item in plan.requirements
    )
    gaps = tuple(gap[:200] for gap in plan.telemetryGaps)
    conditions = (
        tuple(f"PROVIDE_TELEMETRY:{gap}"[:200] for gap in gaps)
        if plan.feasibility == "CONDITIONAL"
        else ()
    )
    try:
        return HuntPlan(
            schemaVersion=1,
            customerId=customer_id,
            runId=run_id,
            hypothesisRef=parent.hypothesisRef,
            inventoryRevisionId=parent.inventoryRevisionId,
            scope=parent.scope,
            window=PlanWindow(
                start=plan.window.start,
                end=plan.window.end,
                retentionBound=plan.window.retentionBound,
            ),
            requirements=requirements,
            telemetryGaps=gaps,
            feasibility=plan.feasibility,
            conditions=conditions,
            stories=parent.stories,
            validationPlan=parent.validationPlan,
            intelQuestion=parent.intelQuestion,
            reworkRound=parent.reworkRound if rework_round is None else rework_round,
            reviewNote=None,
        )
    except PydanticValidationError as exc:
        raise _conflict("plan_invalid") from exc


def apply_hunt_plan(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
) -> dict[str, Any]:
    target_ref, body = _payload("HUNT_PLAN", row)
    target_ref = cast(c.CopilotHuntPlanTargetRef, target_ref)
    body = cast(c.CopilotHuntPlanBody, body)
    run_id = target_ref.runId
    parent_id = target_ref.artifactId
    canonical_parent = (
        body.parentArtifactId == parent_id
        and body.parentArtifactDigest == target_ref.artifactDigest
    )
    legacy_parent = (
        body.parentArtifactId == target_ref.hypothesisRef.artifactId
        and body.parentArtifactDigest == target_ref.hypothesisRef.digest
    )
    if (
        body.runId != run_id
        or not (canonical_parent or legacy_parent)
        or not _same(row.get("target_run_id"), run_id)
        or not _same(row.get("target_artifact_id"), parent_id)
    ):
        raise _conflict("body_target_mismatch")
    run_row = _active_run(session, customer_id, run_id)
    artifacts = run_service.fetch_artifacts(session, customer_id, run_id)
    parent_row = next(
        (
            item
            for item in artifacts
            if _same(item.get("id"), parent_id)
            and str(item.get("artifact_type")) == "HUNT_PLAN"
            and str(item.get("stage")) == "S3"
            and str(item.get("digest")) == target_ref.artifactDigest
        ),
        None,
    )
    if parent_row is None or str(parent_row.get("status")) != "PROPOSED":
        raise _conflict("parent_artifact_mismatch")
    try:
        parent_plan = parse_hunt_plan(parent_row)
    except (AppError, ValueError) as exc:
        raise _conflict("parent_artifact_invalid") from exc
    if legacy_parent and (
        parent_plan.hypothesisRef.artifactId != target_ref.hypothesisRef.artifactId
        or parent_plan.hypothesisRef.digest != target_ref.hypothesisRef.digest
    ):
        raise _conflict("body_target_mismatch")
    _digest, inventory_content = _inventory_revision(
        session, identity, customer_id, parent_plan.inventoryRevisionId
    )

    def seal_plan(rework_round: int | None) -> ValidatedArtifact:
        new_plan = _build_plan(
            customer_id=customer_id,
            run_id=run_id,
            parent=parent_plan,
            body=body,
            rework_round=rework_round,
        )
        return seal_stage_artifact(
            "HUNT_PLAN",
            "S3",
            new_plan,
            report_id=cast(uuid.UUID | None, parent_row.get("report_id")),
            report_revision_id=cast(uuid.UUID | None, parent_row.get("report_revision_id")),
            report_digest=cast(str | None, parent_row.get("report_digest")),
            profile_revision_id=cast(uuid.UUID | None, parent_row.get("profile_revision_id")),
            inventory_revision_id=parent_plan.inventoryRevisionId,
            parent_artifact_id=parent_id,
        )

    existing_plan_digests = {
        str(item.get("digest"))
        for item in artifacts
        if str(item.get("artifact_type")) == "HUNT_PLAN"
    }
    validated = seal_plan(None)
    if validated.digest in existing_plan_digests:
        for bump in range(1, _MAX_REVISION_ROUNDS + 1):
            validated = seal_plan(parent_plan.reworkRound + bump)
            if validated.digest not in existing_plan_digests:
                break
        else:
            raise _conflict("revision_conflict")
    candidate: dict[str, Any] = {
        "id": uuid.uuid4(),
        "customer_id": customer_id,
        "run_id": run_id,
        "artifact_type": "HUNT_PLAN",
        "stage": "S3",
        "status": "PROPOSED",
        "body": validated.body,
        "digest": validated.digest,
    }
    try:
        gate_eval = evaluate_g3(
            run_row,
            candidate,
            inventory_content=inventory_content,
            inventory_revision_id=parent_plan.inventoryRevisionId,
            customer_scope=parent_plan.scope,
        )
    except (AppError, ValueError) as exc:
        raise _conflict("gate_g3_rejected") from exc
    if gate_eval.outcome not in ("GO", "CONDITIONAL"):
        raise _conflict(f"gate_g3_{gate_eval.outcome.lower()}")
    artifact_id, created = _append_artifact_revision(
        session, identity, customer_id=customer_id, run_id=run_id, artifact=validated
    )
    if not created:
        raise _conflict("revision_conflict")
    suggestion_id = cast(uuid.UUID, row["id"])
    _record_gate_and_events(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        artifact_digest=validated.digest,
        suggestion_id=suggestion_id,
        stage="S3",
        gate="G3",
        gate_eval=gate_eval,
        advance_key=_advance_key(suggestion_id),
    )
    outcome = cast(Literal["GO", "CONDITIONAL"], gate_eval.outcome)
    ref = HarnessArtifactResultRef(
        kind="HARNESS_ARTIFACT",
        runId=run_id,
        artifactId=artifact_id,
        artifactDigest=validated.digest,
        stage="S3",
        gateOutcome=outcome,
    )
    return ref.model_dump(mode="json", exclude_none=True)


def apply_query_draft(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
) -> dict[str, Any]:
    target_ref, body = _payload("QUERY_DRAFT", row)
    target_ref = cast(c.CopilotQueryDraftTargetRef, target_ref)
    body = cast(c.CopilotQueryDraftBody, body)
    run_id = target_ref.runId
    parent_id = target_ref.sourceArtifactId
    if (
        body.runId != run_id
        or body.parentArtifactId != parent_id
        or not _same(row.get("target_run_id"), run_id)
        or not _same(row.get("target_artifact_id"), parent_id)
    ):
        raise _conflict("body_target_mismatch")
    run_row = _active_run(session, customer_id, run_id)
    artifacts = run_service.fetch_artifacts(session, customer_id, run_id)
    parent_row = next(
        (
            item
            for item in artifacts
            if _same(item.get("id"), parent_id)
            and str(item.get("artifact_type")) == "QUERY_DRAFT"
            and str(item.get("stage")) == "S4"
            and str(item.get("digest")) == target_ref.sourceArtifactDigest
        ),
        None,
    )
    if parent_row is None or str(parent_row.get("status")) != "PROPOSED":
        raise _conflict("parent_artifact_mismatch")
    try:
        parent_batch = parse_query_draft_batch(parent_row)
    except (AppError, ValueError) as exc:
        raise _conflict("parent_artifact_invalid") from exc
    if (
        body.planRef.artifactId != parent_batch.planRef.artifactId
        or body.planRef.digest != parent_batch.planRef.digest
    ):
        raise _conflict("plan_ref_mismatch")
    inventory_digest, inventory_content = _inventory_revision(
        session, identity, customer_id, target_ref.inventoryRevisionId
    )
    if inventory_digest != target_ref.inventoryDigest:
        raise _conflict("inventory_digest_mismatch")
    field_schema = inventory_field_schema(
        inventory_content,
        customer_id=customer_id,
        inventory_revision_id=target_ref.inventoryRevisionId,
        inventory_digest=target_ref.inventoryDigest,
    )
    if field_schema is None:
        raise _conflict("inventory_schema_empty")
    payload = body.draft
    if payload.staticCheck != "PASS":
        raise _conflict("aql_static_check_failed")
    check = aql_static_check.static_check_aql(payload.query, field_schema.closed)
    if check.status != "PASS" or check.unknownFields:
        raise _conflict("aql_static_check_failed")
    if payload.queryHash != query_digest(payload.query):
        raise _conflict("query_hash_mismatch")
    expected_check_digest = canonical_digest(
        {
            "query": payload.query,
            "status": "PASS",
            "inventoryRevisionId": str(target_ref.inventoryRevisionId),
        }
    )
    if payload.staticCheckDigest != expected_check_digest:
        raise _conflict("static_check_digest_mismatch")
    schema_names = frozenset(field_schema.closed.names)
    mapped = [item.field for item in payload.mapping]
    if any(field not in schema_names for field in mapped):
        raise _conflict("mapping_provenance_missing")
    if any(field not in mapped for field in check.fields):
        raise _conflict("mapping_provenance_missing")
    parent_sigma = {
        item.qradarField: item.sigmaField for draft in parent_batch.drafts for item in draft.mapping
    }
    mapping = tuple(
        HuntFieldMapping(
            sigmaField=parent_sigma.get(field, field),
            qradarField=field,
            source="DETERMINISTIC",
        )
        for field in dict.fromkeys(mapped)
    )
    story_id = payload.draftId
    index = next(
        (i for i, item in enumerate(parent_batch.drafts) if item.storyId == story_id),
        None,
    )
    if index is None and len(parent_batch.drafts) == 1:
        index = 0
    existing = parent_batch.drafts[index] if index is not None else None
    resolved_story = existing.storyId if existing is not None else story_id
    new_draft = QueryDraft(
        schemaVersion=1,
        customerId=customer_id,
        runId=run_id,
        storyId=resolved_story,
        dialect="AQL",
        query=payload.query,
        mapping=mapping,
        staticCheck="PASS",
        checkDetails=(),
        inventoryRevisionId=target_ref.inventoryRevisionId,
        queryDigest=query_digest(payload.query),
    )

    def seal_batch(rework_round: int) -> ValidatedArtifact:
        try:
            if index is None:
                new_batch = QueryDraftBatch(
                    schemaVersion=1,
                    customerId=customer_id,
                    runId=run_id,
                    planRef=parent_batch.planRef,
                    drafts=(*parent_batch.drafts, new_draft),
                    reworkRound=rework_round,
                    reviewNote=None,
                )
            else:
                drafts = list(parent_batch.drafts)
                drafts[index] = new_draft
                new_batch = QueryDraftBatch(
                    schemaVersion=1,
                    customerId=customer_id,
                    runId=run_id,
                    planRef=parent_batch.planRef,
                    drafts=tuple(drafts),
                    reworkRound=rework_round,
                    reviewNote=None,
                )
        except PydanticValidationError as exc:
            raise _conflict("query_draft_invalid") from exc
        return seal_stage_artifact(
            "QUERY_DRAFT",
            "S4",
            new_batch,
            report_id=cast(uuid.UUID | None, parent_row.get("report_id")),
            report_revision_id=cast(uuid.UUID | None, parent_row.get("report_revision_id")),
            report_digest=cast(str | None, parent_row.get("report_digest")),
            profile_revision_id=cast(uuid.UUID | None, parent_row.get("profile_revision_id")),
            inventory_revision_id=target_ref.inventoryRevisionId,
            parent_artifact_id=parent_id,
        )

    existing_query_digests = {
        str(item.get("digest"))
        for item in artifacts
        if str(item.get("artifact_type")) == "QUERY_DRAFT"
    }
    validated = seal_batch(body.reworkRound)
    if validated.digest in existing_query_digests:
        base_round = max(body.reworkRound, parent_batch.reworkRound)
        for bump in range(1, _MAX_REVISION_ROUNDS + 1):
            validated = seal_batch(base_round + bump)
            if validated.digest not in existing_query_digests:
                break
        else:
            raise _conflict("revision_conflict")
    candidate: dict[str, Any] = {
        "id": uuid.uuid4(),
        "customer_id": customer_id,
        "run_id": run_id,
        "artifact_type": "QUERY_DRAFT",
        "stage": "S4",
        "status": "PROPOSED",
        "body": validated.body,
        "digest": validated.digest,
    }
    try:
        gate_eval = evaluate_g4(
            run_row,
            candidate,
            field_schema=field_schema.closed,
            inventory_revision_id=target_ref.inventoryRevisionId,
            expected_story_ids=None,
        )
    except (AppError, ValueError) as exc:
        raise _conflict("gate_g4_rejected") from exc
    if gate_eval.outcome != "PASS":
        raise _conflict(f"gate_g4_{gate_eval.outcome.lower()}")
    artifact_id, created = _append_artifact_revision(
        session, identity, customer_id=customer_id, run_id=run_id, artifact=validated
    )
    if not created:
        raise _conflict("revision_conflict")
    suggestion_id = cast(uuid.UUID, row["id"])
    _record_gate_and_events(
        session,
        customer_id=customer_id,
        run_id=run_id,
        artifact_id=artifact_id,
        artifact_digest=validated.digest,
        suggestion_id=suggestion_id,
        stage="S4",
        gate="G4",
        gate_eval=gate_eval,
        advance_key=_advance_key(suggestion_id),
    )
    ref = HarnessArtifactResultRef(
        kind="HARNESS_ARTIFACT",
        runId=run_id,
        artifactId=artifact_id,
        artifactDigest=validated.digest,
        stage="S4",
        gateOutcome="PASS",
    )
    return ref.model_dump(mode="json", exclude_none=True)


def apply_field_mapping(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
    port: FieldSuggestionPortLike | None = None,
) -> dict[str, Any]:
    target_ref, body = _payload("FIELD_MAPPING", row)
    target_ref = cast(c.CopilotFieldMappingTargetRef, target_ref)
    body = cast(c.CopilotFieldMappingBody, body)
    if (
        body.uploadId != target_ref.uploadId
        or body.inventoryRevisionId != target_ref.inventoryRevisionId
        or not _same(row.get("target_inventory_revision_id"), target_ref.inventoryRevisionId)
    ):
        raise _conflict("body_target_mismatch")
    try:
        state = approval_service.revision_state(
            session,
            identity,
            customer_id,
            "inventory",
            target_ref.inventoryRevisionId,
        )
    except NotFoundError as exc:
        raise _conflict("inventory_not_found") from exc
    if not state.active or str(state.revision.content_digest) != target_ref.inventoryDigest:
        raise _conflict("inventory_stale")
    if port is None:
        raise ServiceUnavailableError("field suggestion port is not configured")
    try:
        out = hunt_log_onboarding.propose_hunt_fields(
            session,
            identity,
            customer_id=customer_id,
            upload_id=target_ref.uploadId,
            port=port,
        )
    except NotFoundError as exc:
        raise CopilotContextNotFound() from exc
    except ServiceUnavailableError:
        raise
    except RedactionNotConfirmed:
        raise
    except ForbiddenError:
        raise
    except (AppError, ValueError) as exc:
        raise _conflict("onboarding_rejected") from exc
    ref = OnboardingFieldSuggestionResultRef(
        kind="ONBOARDING_FIELD_SUGGESTION",
        onboardingSuggestionId=out.id,
        uploadId=target_ref.uploadId,
        inventoryRevisionId=target_ref.inventoryRevisionId,
    )
    return ref.model_dump(mode="json", exclude_none=True)


def apply_h3_queue(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
    kind: Literal["REPORT_DRAFT", "MEMORY_CANDIDATE"],
) -> dict[str, Any]:
    target_ref, body = _payload(kind, row)
    run_id = cast(uuid.UUID, target_ref.runId)
    if (
        cast(uuid.UUID, body.runId) != run_id
        or not _same(row.get("target_run_id"), run_id)
        or not _same(row.get("target_artifact_id"), target_ref.artifactId)
    ):
        raise _conflict("body_target_mismatch")
    run_row = run_service.fetch_run_row(session, customer_id, run_id)
    if (
        run_row is None
        or str(run_row["status"]) != "WAITING_HUMAN"
        or str(run_row["current_stage"]) != "H3"
    ):
        raise _not_ready("run_not_waiting_h3")
    artifact_id = cast(uuid.UUID, target_ref.artifactId)
    artifact_digest = str(target_ref.artifactDigest)
    expected_type = "HUNT_REPORT_DRAFT" if kind == "REPORT_DRAFT" else "MEMORY_CANDIDATE"
    artifacts = run_service.fetch_artifacts(session, customer_id, run_id)
    artifact = next(
        (
            item
            for item in artifacts
            if _same(item.get("id"), artifact_id)
            and str(item.get("artifact_type")) == expected_type
            and str(item.get("stage")) == "S7"
        ),
        None,
    )
    if artifact is None:
        raise _conflict("artifact_missing")
    if str(artifact.get("digest")) != artifact_digest:
        raise _conflict("artifact_digest_mismatch")
    if str(artifact.get("status")) != "PROPOSED":
        raise _conflict("artifact_not_proposed")
    candidate_index: int | None = None
    if kind == "MEMORY_CANDIDATE":
        memory_ref = cast(c.CopilotMemoryCandidateTargetRef, target_ref)
        memory_body = cast(c.CopilotMemoryCandidateBody, body)
        try:
            batch = MemoryCandidateBatch.model_validate(_json_object(artifact.get("body")))
        except (PydanticValidationError, ValueError) as exc:
            raise _conflict("artifact_invalid") from exc
        if (
            memory_ref.candidateIndex >= len(batch.candidates)
            or memory_body.candidateIndex != memory_ref.candidateIndex
        ):
            raise _conflict("candidate_index_mismatch")
        candidate_index = memory_ref.candidateIndex
    ref = H3QueueResultRef(
        kind="H3_QUEUE",
        runId=run_id,
        artifactId=artifact_id,
        artifactDigest=artifact_digest,
        queue="H3",
        candidateIndex=candidate_index,
    )
    return ref.model_dump(mode="json", exclude_none=True)


def _ensure_note_target(
    session: Session,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
    target_ref: c.CopilotNoteTargetRef,
) -> None:
    kind = target_ref.targetKind
    target_id = target_ref.targetId
    if kind == "CLIENT":
        if not _same(target_id, row.get("session_id")):
            raise CopilotContextNotFound()
        return
    if kind == "REPORT":
        found = session.execute(
            text(
                "SELECT 1 FROM relevance.matches WHERE customer_id = :customer_id "
                "AND report_id = :report_id"
            ),
            {"customer_id": customer_id, "report_id": target_id},
        ).scalar_one_or_none()
        if found is None:
            raise CopilotContextNotFound()
        return
    if kind == "HUNT_HYPOTHESIS":
        found = session.execute(
            text(
                "SELECT 1 FROM hunting.authorized_hunt_hypothesis("
                "CAST(:hypothesis_id AS uuid), CAST(:customer_ids AS uuid[]))"
            ),
            {"hypothesis_id": target_id, "customer_ids": [customer_id]},
        ).scalar_one_or_none()
        if found is None:
            raise CopilotContextNotFound()
        return
    if kind == "HARNESS_RUN":
        if run_service.fetch_run_row(session, customer_id, target_id) is None:
            raise CopilotContextNotFound()
        return
    found = session.execute(
        text(
            "SELECT 1 FROM onboarding.authorized_threads(CAST(:customer_ids AS uuid[])) "
            "WHERE id = CAST(:thread_id AS uuid) AND customer_id = :customer_id"
        ),
        {
            "customer_ids": [customer_id],
            "thread_id": target_id,
            "customer_id": customer_id,
        },
    ).scalar_one_or_none()
    if found is None:
        raise CopilotContextNotFound()


def apply_note(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
) -> dict[str, Any]:
    target_ref, body = _payload("NOTE", row)
    target_ref = cast(c.CopilotNoteTargetRef, target_ref)
    body = cast(c.CopilotNoteBody, body)
    if body.targetKind != target_ref.targetKind or body.targetId != target_ref.targetId:
        raise _conflict("body_target_mismatch")
    _ensure_note_target(session, customer_id, row, target_ref)
    suggestion_id = cast(uuid.UUID, row["id"])
    event = record_audit(
        session,
        actor_id=identity.user_id,
        action="COPILOT_NOTE_APPLIED",
        object_type="copilot_note",
        object_id=suggestion_id,
        customer_id=customer_id,
        payload={
            "suggestionId": str(suggestion_id),
            "targetKind": target_ref.targetKind,
            "targetId": str(target_ref.targetId),
            "text": body.text,
            "author": "human",
            "viaAgent": str(row["agent_key"]),
        },
    )
    ref = AuditNoteResultRef(kind="AUDIT_NOTE", auditEventId=event.id)
    return ref.model_dump(mode="json", exclude_none=True)


def apply_for_kind(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
    port: FieldSuggestionPortLike | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    del env
    kind = str(row["target_kind"])
    if kind == "HUNT_HYPOTHESIS":
        return apply_hunt_hypothesis(session, identity, customer_id=customer_id, row=row)
    if kind == "HUNT_PLAN":
        return apply_hunt_plan(session, identity, customer_id=customer_id, row=row)
    if kind == "QUERY_DRAFT":
        return apply_query_draft(session, identity, customer_id=customer_id, row=row)
    if kind == "FIELD_MAPPING":
        return apply_field_mapping(session, identity, customer_id=customer_id, row=row, port=port)
    if kind == "REPORT_DRAFT":
        return apply_h3_queue(
            session,
            identity,
            customer_id=customer_id,
            row=row,
            kind="REPORT_DRAFT",
        )
    if kind == "MEMORY_CANDIDATE":
        return apply_h3_queue(
            session,
            identity,
            customer_id=customer_id,
            row=row,
            kind="MEMORY_CANDIDATE",
        )
    if kind == "NOTE":
        return apply_note(session, identity, customer_id=customer_id, row=row)
    raise _conflict("unknown_target_kind")


__all__ = [
    "AuditNoteResultRef",
    "FieldSuggestionPortLike",
    "H1QueueResultRef",
    "H3QueueResultRef",
    "HarnessArtifactResultRef",
    "OnboardingFieldSuggestionResultRef",
    "apply_field_mapping",
    "apply_for_kind",
    "apply_h3_queue",
    "apply_hunt_hypothesis",
    "apply_hunt_plan",
    "apply_note",
    "apply_query_draft",
]
