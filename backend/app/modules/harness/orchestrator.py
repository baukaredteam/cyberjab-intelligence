"""Deterministic orchestrator for the harness core.

`advance` locks/reads the run through the tenant projections, reads the
kill-switch on every step, enforces the stage budget, appends the S0
`RunContext` artifact idempotently, runs G0, records the gate result and the
mirrored audit row, then moves the run with the `cas_run_state` definer.
There is no LLM and no network call in this module.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError, ValidationError
from app.integrations.model_port.cloud_model_adapter import (
    HypothesisModelPort,
    InContourHypothesisModel,
)
from app.modules.agents.hypothesis_bridge import (
    SqlHuntCardStore,
    SqlMetadataRegistry,
)
from app.modules.customers.approval_service import revision_state
from app.modules.harness.artifact_store import (
    ArtifactStore,
    ValidatedArtifact,
    seal_stage_artifact,
    validate_artifact_input,
)
from app.modules.harness.contracts import (
    AdvanceOut,
    AdvanceRequest,
    ArtifactRef,
    BudgetSpec,
    HarnessAdvanceBlocked,
    HarnessArtifactForbidden,
    HarnessRunNotFound,
    HarnessTenantDenied,
    HuntCardView,
    HuntCardViewV2,
    HuntPlan,
    HuntPlanV2,
    HypothesisProposalBatch,
    HypothesisProposalV2,
    QueryDraftBatch,
    RunContext,
    StageArtifactInvalid,
    assert_safe_value,
    sqlstate,
)
from app.modules.harness.gates import (
    GateEvaluation,
    evaluate_g0,
    evaluate_g1,
    evaluate_g2,
    evaluate_g2_v2,
    evaluate_g3,
    evaluate_g4,
    parse_card_view,
    parse_hunt_outcome,
    parse_hunt_plan,
    parse_hunt_plan_v2,
    parse_hypothesis_batch,
    parse_query_draft_batch,
    parse_run_context,
)
from app.modules.harness.human_gates import record_harness_card_published
from app.modules.harness.hypothesis_evaluation import compose_starter_hunt
from app.modules.harness.hypothesis_ledger import LedgerRow, read_novelty_ledger
from app.modules.harness.hypothesis_v2 import (
    build_hypothesis_batch_v2,
    hypothesis_schema_version,
)
from app.modules.harness.policy_gate import (
    PolicyGate,
    ToolRequest,
    digest_tool_arguments,
    kill_switch_active,
)
from app.modules.harness.registry import (
    GateResult,
    InvalidTransition,
    RunState,
    StageRegistry,
)
from app.modules.harness.run_service import (
    START_ROLES,
    acquire_report_dedup_lock,
    acquire_run_advisory_lock,
    artifact_view,
    compute_budget_spent,
    fetch_artifacts,
    fetch_events,
    fetch_gate_results,
    fetch_run_row,
    gate_result_view,
    require_role,
    require_tenant,
    run_view_from,
)
from app.modules.harness.stages.card_composition import compose_hunt_card
from app.modules.harness.stages.common import StageBudgetStopped
from app.modules.harness.stages.hypothesis import (
    ModelUsage,
    build_hypothesis_batch,
    build_promoted_hypothesis_batch,
    multiagent_enabled,
)
from app.modules.harness.stages.intake import (
    latest_artifact,
    load_intel_brief_artifact,
    load_pinned_report,
    load_pinned_report_attachments,
    load_run_context_artifact,
    resolve_sector,
)
from app.modules.harness.stages.intel import (
    admiralty_from_codes,
    build_intel_brief,
)
from app.modules.harness.stages.planner import (
    PinnedFieldSchema,
    build_hunt_plan,
    build_hunt_plan_v2,
    inventory_field_schema,
    source_scoped_inventory_field_schema,
)
from app.modules.harness.stages.query import build_query_draft_batch
from app.modules.harness.stages.report import (
    ReportCard,
    S7Evidence,
    build_s7_documents,
    s7_transition,
    validate_candidate_refs,
    validate_report_refs,
)
from app.modules.hunting.attack_telemetry import ATTACK_TELEMETRY, normalize_source_token
from app.modules.hunting.contracts import HuntAqlDraft
from app.modules.hunting.few_shot import SqlFewShotFeedback
from app.modules.hunting.hunt_card_generator import MetadataSource
from app.modules.hunting.relevance_gate import RelevanceGateOut, gate_relevance
from app.modules.hunting.review_service import (
    SqlHuntReviewStore,
    record_generated_hypothesis_author,
)
from app.modules.identity.scope import apply_identity_scope
from app.modules.intel.admiralty import accepted_report_admiralty
from app.modules.relevance.engine import RULE_VERSION
from app.modules.relevance.service import Applicability, relevance_input_for_profile

_TERMINAL_STATUSES = frozenset({"COMPLETED", "CANCELLED", "FAILED", "NO_GO"})
_EVENT_STAGES = frozenset(
    {"S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "H1", "H2", "H3", "POLICY", "ORCH"}
)


@dataclass(frozen=True)
class G0Authority:
    relevance_outcome: str
    relevance_rule_version: str
    relevance_factors: tuple[str, ...]


def _factor_codes(gate_out: RelevanceGateOut) -> tuple[str, ...]:
    return tuple(
        sorted({f"{factor.factor}:{factor.state}" for factor in gate_out.factors})
    )


def _telemetry_aliases(source: str) -> tuple[str, ...]:
    target = normalize_source_token(source)
    aliases: list[str] = []
    for spec in ATTACK_TELEMETRY.values():
        for requirement in spec.requirements:
            if target == requirement.source or target in requirement.aliases:
                for token in (requirement.source, *requirement.aliases):
                    if token not in aliases:
                        aliases.append(token)
    return tuple(aliases)


def _v2_story_source(proposal: HypothesisProposalV2) -> str:
    coverage = proposal.assessment.coverage
    if coverage.status == "UNKNOWN":
        return proposal.logSourceType
    for requirement in coverage.requirements:
        if requirement.matchedSource is not None and requirement.status in (
            "READY",
            "PARTIAL",
        ):
            return requirement.matchedSource
    if coverage.requirements:
        return coverage.requirements[0].source
    return proposal.logSourceType


def _v2_story_schemas(
    *,
    plan: HuntPlanV2,
    batch: HypothesisProposalBatch,
    inventory: Mapping[str, Any],
    context: RunContext,
) -> dict[str, PinnedFieldSchema | None]:
    proposals = {
        (item.techniqueId, item.contentDigest): item
        for item in batch.proposals
        if isinstance(item, HypothesisProposalV2)
    }
    schemas: dict[str, PinnedFieldSchema | None] = {}
    for story in plan.stories:
        proposal = proposals.get((story.techniqueId, story.proposalContentDigest))
        if proposal is None:
            schemas[story.id] = None
            continue
        source = _v2_story_source(proposal)
        schemas[story.id] = source_scoped_inventory_field_schema(
            inventory,
            source=source,
            aliases=_telemetry_aliases(source),
            customer_id=context.customerId,
            inventory_revision_id=context.inventoryRevisionId,
            inventory_digest=context.inventoryDigest,
        )
    return schemas


def _json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _append_event(
    session: Session,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    stage: str,
    event_type: str,
    payload: Mapping[str, Any],
    artifact_id: uuid.UUID | None = None,
    actor_kind: str = "SYSTEM",
) -> uuid.UUID:
    assert_safe_value(payload)
    event_stage = stage if stage in _EVENT_STAGES else "ORCH"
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
                    "SELECT harness.append_run_event("
                    ":id, :customer, :run, :seq, :stage, :event_type, :artifact, "
                    "NULL, :actor_kind, CAST(:payload AS jsonb))"
                ),
                {
                    "id": candidate,
                    "customer": customer_id,
                    "run": run_id,
                    "seq": seq,
                    "stage": event_stage,
                    "event_type": event_type,
                    "artifact": artifact_id,
                    "actor_kind": actor_kind,
                    "payload": _json(payload),
                },
            ).scalar_one()
    except DBAPIError as exc:
        raise HarnessAdvanceBlocked(
            "EVENT_REJECTED",
            customer_id=customer_id,
            run_id=run_id,
            detail=f"run event rejected ({sqlstate(exc)})",
        ) from exc
    return uuid.UUID(str(returned))


def _insert_audit(
    session: Session,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: Mapping[str, Any],
) -> uuid.UUID:
    assert_safe_value(payload)
    audit_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, customer_id, "
            "correlation_id, payload) VALUES "
            "(:id, :actor, :action, 'harness_run', :object_id, :customer, :corr, "
            "CAST(:payload AS jsonb))"
        ),
        {
            "id": audit_id,
            "actor": actor_id,
            "action": action,
            "object_id": run_id,
            "customer": customer_id,
            "corr": str(run_id),
            "payload": _json(payload),
        },
    )
    return audit_id


def _find_artifact(
    artifacts: list[dict[str, Any]], artifact_id: str | uuid.UUID | None
) -> dict[str, Any] | None:
    if artifact_id is None:
        return None
    target = str(artifact_id)
    for row in artifacts:
        if str(row["id"]) == target:
            return row
    return None


def _find_gate(
    gates: list[dict[str, Any]], gate_id: str | uuid.UUID | None
) -> dict[str, Any] | None:
    if gate_id is None:
        return None
    target = str(gate_id)
    for row in gates:
        if str(row["id"]) == target:
            return row
    return None


def _prior_artifact_digest(event: Mapping[str, Any]) -> str | None:
    payload = event.get("payload") or {}
    if not isinstance(payload, Mapping):
        return None
    for key in ("artifactDigest", "digest", "requestedArtifactDigest"):
        value = payload.get(key)
        if isinstance(value, str):
            return value
    return None


class Orchestrator:
    """Stateless per-call orchestrator bound to one request session."""

    def __init__(
        self,
        session: Session,
        *,
        env: Mapping[str, str] | None = None,
        model: HypothesisModelPort | None = None,
        metadata_registry: MetadataSource | None = None,
    ) -> None:
        self.session = session
        self.env = env
        self._model = model
        self._metadata_registry = metadata_registry

    def advance(
        self,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        request: AdvanceRequest,
        candidate_run_id: uuid.UUID | None = None,
    ) -> AdvanceOut:
        apply_identity_scope(self.session, identity)
        require_tenant(identity, customer_id)
        require_role(identity, START_ROLES, customer_id=customer_id, run_id=run_id)
        validated = (
            validate_artifact_input(request.artifact)
            if request.artifact is not None
            else None
        )
        incoming_digest = validated.digest if validated is not None else None

        run_row = fetch_run_row(self.session, customer_id, run_id)
        if run_row is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        # Unified lock order: advisory(run) first, then the run row FOR UPDATE.
        acquire_run_advisory_lock(
            self.session, customer_id=customer_id, run_id=run_id
        )
        self._lock_run(customer_id=customer_id, run_id=run_id)
        run_row = fetch_run_row(self.session, customer_id, run_id)
        if run_row is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        events = fetch_events(self.session, customer_id, run_id)
        advance_key = self._advance_key(
            run_id=run_id,
            expected_revision=request.expectedRevisionId,
            idempotency_key=request.idempotencyKey,
            incoming_digest=incoming_digest,
        )

        prior = [
            event
            for event in events
            if isinstance(event.get("payload"), Mapping)
            and event["payload"].get("advanceKey") == advance_key
        ]
        if prior:
            if incoming_digest is None:
                for event in prior:
                    payload = event.get("payload")
                    if (
                        isinstance(payload, Mapping)
                        and payload.get("artifactType") == "RUN_CONTEXT"
                        and _prior_artifact_digest(event) is not None
                    ):
                        raise HarnessAdvanceBlocked(
                            "IDEMPOTENCY_KEY_REUSED",
                            customer_id=customer_id,
                            run_id=run_id,
                        )
            else:
                for event in prior:
                    recorded = _prior_artifact_digest(event)
                    if recorded is not None and recorded != incoming_digest:
                        raise HarnessAdvanceBlocked(
                            "IDEMPOTENCY_KEY_REUSED",
                            customer_id=customer_id,
                            run_id=run_id,
                        )
                if not any(
                    _prior_artifact_digest(event) == incoming_digest for event in prior
                ):
                    raise HarnessAdvanceBlocked(
                        "IDEMPOTENCY_KEY_REUSED",
                        customer_id=customer_id,
                        run_id=run_id,
                    )
            return self._replay(
                customer_id=customer_id,
                run_id=run_id,
                prior=prior,
            )

        current_stage = str(run_row["current_stage"])
        status = str(run_row["status"])
        if status in _TERMINAL_STATUSES:
            raise HarnessAdvanceBlocked(
                "RUN_TERMINAL", customer_id=customer_id, run_id=run_id
            )
        if status == "WAITING_HUMAN":
            raise HarnessAdvanceBlocked(
                "RUN_AWAITING_HUMAN", customer_id=customer_id, run_id=run_id
            )
        if status != "RUNNING":
            raise HarnessAdvanceBlocked(
                "RUN_STATE_INVALID", customer_id=customer_id, run_id=run_id
            )

        if kill_switch_active(self.env):
            return self._fail_run(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                run_row=run_row,
                event_type="KILLED",
                reason="KILL_SWITCH",
                audit_action="HARNESS_RUN_KILLED",
                advance_key=advance_key,
                requested_digest=incoming_digest,
            )

        if str(run_row["revision_id"]) != str(request.expectedRevisionId):
            raise HarnessAdvanceBlocked(
                "STALE_RUN_REVISION", customer_id=customer_id, run_id=run_id
            )

        budget = BudgetSpec.model_validate(run_row["budget"])
        spent = compute_budget_spent(run_row, events)
        tool_exhausted = (
            spent.maxToolCalls >= budget.maxToolCalls
            if current_stage in ("S1", "S2")
            else spent.maxToolCalls > budget.maxToolCalls
        )
        generation_exhausted = current_stage == "S2" and (
            spent.maxTokens >= budget.maxTokens
            or spent.maxCost >= budget.maxCost
        )
        if (
            spent.maxStages >= budget.maxStages
            or tool_exhausted
            or generation_exhausted
        ):
            return self._fail_run(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                run_row=run_row,
                event_type="STAGE_FAILED",
                reason="budget_stopped",
                audit_action="HARNESS_RUN_BUDGET_STOPPED",
                advance_key=advance_key,
                requested_digest=incoming_digest,
            )

        if current_stage == "S0":
            return self._advance_s0(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                run_row=run_row,
                validated=validated,
                advance_key=advance_key,
            )
        if validated is not None:
            raise HarnessAdvanceBlocked(
                "UNEXPECTED_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        try:
            if current_stage == "S1":
                return self._advance_s1(
                    identity=identity,
                    customer_id=customer_id,
                    run_id=run_id,
                    run_row=run_row,
                    events=events,
                    advance_key=advance_key,
                )
            if current_stage == "S2":
                return self._advance_s2(
                    identity=identity,
                    customer_id=customer_id,
                    run_id=run_id,
                    run_row=run_row,
                    events=events,
                    advance_key=advance_key,
                    candidate_run_id=candidate_run_id,
                )
            if current_stage == "S3":
                return self._advance_s3(
                    identity=identity,
                    customer_id=customer_id,
                    run_id=run_id,
                    run_row=run_row,
                    advance_key=advance_key,
                )
            if current_stage == "S4":
                return self._advance_s4(
                    identity=identity,
                    customer_id=customer_id,
                    run_id=run_id,
                    run_row=run_row,
                    advance_key=advance_key,
                )
            if current_stage == "S7":
                return self._advance_s7(
                    identity=identity,
                    customer_id=customer_id,
                    run_id=run_id,
                    run_row=run_row,
                    artifacts=fetch_artifacts(self.session, customer_id, run_id),
                    advance_key=advance_key,
                )
        except StageBudgetStopped:
            return self._fail_run(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                run_row=run_row,
                event_type="STAGE_FAILED",
                reason="budget_stopped",
                audit_action="HARNESS_RUN_BUDGET_STOPPED",
                advance_key=advance_key,
                requested_digest=incoming_digest,
            )
        raise HarnessAdvanceBlocked(
            "STAGE_NOT_IMPLEMENTED", customer_id=customer_id, run_id=run_id
        )

    def stop_for_budget(
        self,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        expected_revision_id: uuid.UUID,
        reason: str = "budget_stopped",
    ) -> AdvanceOut:
        """Stop an active run when PolicyGate returns STOP (budget exhausted)."""
        apply_identity_scope(self.session, identity)
        require_tenant(identity, customer_id)
        require_role(identity, START_ROLES, customer_id=customer_id, run_id=run_id)
        run_row = fetch_run_row(self.session, customer_id, run_id)
        if run_row is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        acquire_run_advisory_lock(
            self.session, customer_id=customer_id, run_id=run_id
        )
        status = str(run_row["status"])
        if status in _TERMINAL_STATUSES:
            raise HarnessAdvanceBlocked(
                "RUN_TERMINAL", customer_id=customer_id, run_id=run_id
            )
        if status != "RUNNING":
            raise HarnessAdvanceBlocked(
                "RUN_STATE_INVALID", customer_id=customer_id, run_id=run_id
            )
        if str(run_row["revision_id"]) != str(expected_revision_id):
            raise HarnessAdvanceBlocked(
                "STALE_RUN_REVISION", customer_id=customer_id, run_id=run_id
            )
        advance_key = self._advance_key(
            run_id=run_id,
            expected_revision=expected_revision_id,
            idempotency_key=f"budget:{reason}",
            incoming_digest=None,
        )
        return self._fail_run(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            run_row=run_row,
            event_type="STAGE_FAILED",
            reason=reason,
            audit_action="HARNESS_RUN_BUDGET_STOPPED",
            advance_key=advance_key,
            requested_digest=None,
        )

    def _lock_run(self, *, customer_id: uuid.UUID, run_id: uuid.UUID) -> None:
        """Take the run row FOR UPDATE via the existing definer, held to commit."""
        try:
            with self.session.begin_nested():
                self.session.execute(
                    text("SELECT harness.next_run_event_seq(:customer, :run)"),
                    {"customer": customer_id, "run": run_id},
                ).scalar_one()
        except DBAPIError as exc:
            if sqlstate(exc) == "42501":
                raise HarnessRunNotFound(
                    customer_id=customer_id, run_id=run_id
                ) from exc
            raise

    def _verify_g0_authority(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        context: RunContext,
    ) -> G0Authority:
        report_pins = (
            context.reportId,
            context.reportRevisionId,
            context.reportDigest,
        )
        platforms: tuple[str, ...] = ()
        applicability: Applicability = "partial"
        sectors: tuple[str, ...] = ()
        geography: tuple[str, ...] = ()
        if all(pin is None for pin in report_pins):
            if context.trigger.kind == "REPORT_REVISION":
                raise HarnessAdvanceBlocked(
                    "REPORT_PIN_REQUIRED", customer_id=customer_id, run_id=run_id
                )
        elif any(pin is None for pin in report_pins):
            raise HarnessAdvanceBlocked(
                "REPORT_PIN_REQUIRED", customer_id=customer_id, run_id=run_id
            )
        else:
            assert context.reportId is not None
            assert context.reportRevisionId is not None
            assert context.reportDigest is not None
            report_row = self.session.execute(
                text(
                    "SELECT report_id, report_revision_id, affected_platforms, "
                    "applicability, sectors, geography, content_digest "
                    "FROM intelligence.authorized_latest_report(:report_id, :customer_ids) "
                    "WHERE report_id = :report_id"
                ),
                {"report_id": context.reportId, "customer_ids": [customer_id]},
            ).mappings().first()
            if report_row is None:
                raise HarnessArtifactForbidden(customer_id=customer_id, run_id=run_id)
            if (
                _as_uuid(report_row["report_revision_id"]) != context.reportRevisionId
                or str(report_row["content_digest"]) != context.reportDigest
            ):
                raise HarnessAdvanceBlocked(
                    "REPORT_PIN_MISMATCH", customer_id=customer_id, run_id=run_id
                )
            platforms = tuple(str(v) for v in report_row["affected_platforms"] or ())
            applicability = cast(Applicability, str(report_row["applicability"]))
            sectors = tuple(str(v) for v in report_row["sectors"] or ())
            geography = tuple(str(v) for v in report_row["geography"] or ())
        _, profile_content = self._approved_revision_pin(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            entity_type="profile",
            revision_id=context.profileRevisionId,
            claimed_digest=context.profileDigest,
        )
        self._approved_revision_pin(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            entity_type="inventory",
            revision_id=context.inventoryRevisionId,
            claimed_digest=context.inventoryDigest,
        )
        try:
            relevance_input = relevance_input_for_profile(
                profile_content,
                platforms=platforms,
                applicability=applicability,
                sectors=sectors,
                geography=geography,
                context_complete=True,
                inventory_approved=True,
                rule_version=RULE_VERSION,
            )
            gate_out = gate_relevance(customer_id, relevance_input)
        except Exception as exc:
            raise HarnessAdvanceBlocked(
                "RELEVANCE_UNAVAILABLE", customer_id=customer_id, run_id=run_id
            ) from exc
        factors = _factor_codes(gate_out)
        if (
            context.relevance.outcome != gate_out.outcome
            or context.relevance.ruleVersion != gate_out.ruleVersion
            or context.relevance.factors != factors
        ):
            raise HarnessAdvanceBlocked(
                "RELEVANCE_MISMATCH", customer_id=customer_id, run_id=run_id
            )
        return G0Authority(
            relevance_outcome=gate_out.outcome,
            relevance_rule_version=gate_out.ruleVersion,
            relevance_factors=factors,
        )

    def _approved_revision_pin(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        entity_type: Literal["profile", "inventory"],
        revision_id: uuid.UUID,
        claimed_digest: str,
    ) -> tuple[str, Mapping[str, Any]]:
        try:
            state = revision_state(
                self.session, identity, customer_id, entity_type, revision_id
            )
        except NotFoundError as exc:
            raise HarnessArtifactForbidden(
                customer_id=customer_id, run_id=run_id
            ) from exc
        actual_digest = str(getattr(state.revision, "content_digest", ""))
        prefix = "PROFILE" if entity_type == "profile" else "INVENTORY"
        if actual_digest != claimed_digest:
            raise HarnessAdvanceBlocked(
                f"{prefix}_DIGEST_MISMATCH", customer_id=customer_id, run_id=run_id
            )
        if not state.active:
            raise HarnessAdvanceBlocked(
                f"{prefix}_NOT_APPROVED", customer_id=customer_id, run_id=run_id
            )
        raw_content = getattr(state.revision, "content", {})
        content: Mapping[str, Any] = (
            raw_content if isinstance(raw_content, Mapping) else {}
        )
        return actual_digest, content

    def _advance_key(
        self,
        *,
        run_id: uuid.UUID,
        expected_revision: uuid.UUID,
        idempotency_key: str | None,
        incoming_digest: str | None,
    ) -> str:
        if idempotency_key is not None:
            material = f"explicit|{idempotency_key}"
        else:
            material = (
                f"derived|{run_id}|{expected_revision}|{incoming_digest or 'none'}"
            )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _replay(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        prior: list[dict[str, Any]],
    ) -> AdvanceOut:
        run_row = fetch_run_row(self.session, customer_id, run_id)
        if run_row is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        events = fetch_events(self.session, customer_id, run_id)
        artifacts = fetch_artifacts(self.session, customer_id, run_id)
        gates = fetch_gate_results(self.session, customer_id, run_id)
        gate_event = next(
            (event for event in prior if event.get("event_type") == "GATE_RESULT"), None
        )
        artifact_event = next(
            (event for event in prior if event.get("event_type") == "ARTIFACT_APPENDED"),
            None,
        )
        artifact_id = None
        if artifact_event is not None:
            artifact_id = (artifact_event.get("payload") or {}).get("artifactId")
        if artifact_id is None and gate_event is not None:
            artifact_id = (gate_event.get("payload") or {}).get("artifactId")
        gate_result_id = (
            (gate_event.get("payload") or {}).get("gateResultId")
            if gate_event is not None
            else None
        )
        artifact_row = _find_artifact(artifacts, artifact_id)
        gate_row = _find_gate(gates, gate_result_id)
        return AdvanceOut(
            run=run_view_from(run_row, events),
            replayed=True,
            artifact=artifact_view(artifact_row) if artifact_row is not None else None,
            gateResult=gate_result_view(gate_row) if gate_row is not None else None,
        )

    def _fail_run(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        event_type: str,
        reason: str,
        audit_action: str,
        advance_key: str,
        requested_digest: str | None,
    ) -> AdvanceOut:
        current_stage = str(run_row["current_stage"])
        payload: dict[str, Any] = {
            "reasonCode": reason,
            "advanceKey": advance_key,
        }
        if requested_digest is not None:
            payload["requestedArtifactDigest"] = requested_digest
        _append_event(
            self.session,
            customer_id=customer_id,
            run_id=run_id,
            stage=current_stage,
            event_type=event_type,
            payload=payload,
        )
        _insert_audit(
            self.session,
            actor_id=identity.user_id,
            action=audit_action,
            customer_id=customer_id,
            run_id=run_id,
            payload={"reason": reason, "status": "FAILED"},
        )
        self._cas(
            customer_id=customer_id,
            run_id=run_id,
            expected_revision=uuid.UUID(str(run_row["revision_id"])),
            status="FAILED",
            stage=current_stage,
        )
        updated = fetch_run_row(self.session, customer_id, run_id)
        if updated is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        events = fetch_events(self.session, customer_id, run_id)
        return AdvanceOut(run=run_view_from(updated, events), replayed=False)

    def _cas(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        expected_revision: uuid.UUID,
        status: str,
        stage: str,
    ) -> uuid.UUID:
        try:
            with self.session.begin_nested():
                returned = self.session.execute(
                    text(
                        "SELECT harness.cas_run_state("
                        ":customer, :run, :expected, :status, :stage)"
                    ),
                    {
                        "customer": customer_id,
                        "run": run_id,
                        "expected": expected_revision,
                        "status": status,
                        "stage": stage,
                    },
                ).scalar_one()
        except DBAPIError as exc:
            state = sqlstate(exc)
            if state == "40001":
                raise HarnessAdvanceBlocked(
                    "STALE_RUN_REVISION",
                    customer_id=customer_id,
                    run_id=run_id,
                ) from exc
            if state == "42501":
                raise HarnessTenantDenied(customer_id) from exc
            raise HarnessAdvanceBlocked(
                "INVALID_TRANSITION",
                customer_id=customer_id,
                run_id=run_id,
                detail=f"run state transition rejected ({state})",
            ) from exc
        return uuid.UUID(str(returned))

    def _authorize(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        role: str,
        tool: str,
        client: str,
        stage: str,
        arguments: Mapping[str, Any],
    ) -> None:
        decision = PolicyGate(self.session, env=self.env).authorize(
            ToolRequest(
                customer_id=customer_id,
                run_id=run_id,
                role=role,
                client=client,
                tool=tool,
                actor_id=identity.user_id,
                actor_kind="AGENT",
                arg_digest=digest_tool_arguments(dict(arguments)),
                stage=stage,
            ),
            allowed_customer_ids=[customer_id],
        )
        if decision.verdict == "STOP":
            raise StageBudgetStopped()
        if decision.verdict != "ALLOW":
            raise HarnessAdvanceBlocked(
                "POLICY_DENIED",
                customer_id=customer_id,
                run_id=run_id,
                audit_action="HARNESS_POLICY_DENIED",
                detail=decision.reason_code,
            )

    def _log_artifact_event(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        events: list[dict[str, Any]],
        artifact_id: uuid.UUID,
        validated: ValidatedArtifact,
        stage: str,
        advance_key: str,
        extra_payload: Mapping[str, Any] | None = None,
    ) -> None:
        already_logged = any(
            event.get("event_type") == "ARTIFACT_APPENDED"
            and isinstance(event.get("payload"), Mapping)
            and str(event["payload"].get("artifactId")) == str(artifact_id)
            for event in events
        )
        if already_logged:
            return
        payload: dict[str, Any] = {
            "artifactId": str(artifact_id),
            "digest": validated.digest,
            "artifactType": validated.artifact_type,
            "stage": validated.stage,
            "advanceKey": advance_key,
        }
        if extra_payload is not None:
            payload.update(extra_payload)
        _append_event(
            self.session,
            customer_id=customer_id,
            run_id=run_id,
            stage=stage,
            event_type="ARTIFACT_APPENDED",
            artifact_id=artifact_id,
            payload=payload,
        )

    def _append_usage(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        usage: ModelUsage,
    ) -> None:
        _append_event(
            self.session,
            customer_id=customer_id,
            run_id=run_id,
            stage="S2",
            event_type="TOOL_DECISION",
            payload={
                "verdict": "USAGE",
                "tool": "complete_hypothesis",
                "promptTokens": usage.prompt_tokens,
                "completionTokens": usage.completion_tokens,
                "tokens": usage.tokens,
                "costEstimate": usage.cost_estimate,
            },
        )

    def _record_stage_gate(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        events: list[dict[str, Any]],
        stage: str,
        gate: str,
        gate_eval: GateEvaluation,
        artifact_id: uuid.UUID,
        artifact_digest: str,
        advance_key: str,
        repair_limit: int = 2,
    ) -> AdvanceOut:
        prior_fail = sum(
            1
            for event in events
            if event.get("event_type") == "GATE_RESULT"
            and isinstance(event.get("payload"), Mapping)
            and event["payload"].get("gate") == gate
            and event["payload"].get("outcome") == "FAIL"
        )
        details = dict(gate_eval.details)
        repair_round: int | None = None
        if gate_eval.outcome == "FAIL" and prior_fail < repair_limit:
            repair_round = prior_fail + 1
            details["repairRound"] = repair_round
            details["repairLimit"] = repair_limit
        assert_safe_value(details)
        try:
            with self.session.begin_nested():
                returned_gate = self.session.execute(
                    text(
                        "SELECT harness.append_gate_result("
                        ":id, :customer, :run, :artifact, :gate, :outcome, "
                        ":reason, CAST(:details AS jsonb), NULL)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "customer": customer_id,
                        "run": run_id,
                        "artifact": artifact_id,
                        "gate": gate,
                        "outcome": gate_eval.outcome,
                        "reason": gate_eval.reason_code,
                        "details": _json(details),
                    },
                ).scalar_one()
        except DBAPIError as exc:
            raise HarnessAdvanceBlocked(
                "GATE_RECORD_REJECTED",
                customer_id=customer_id,
                run_id=run_id,
                detail=f"gate result rejected ({sqlstate(exc)})",
            ) from exc
        gate_result_id = uuid.UUID(str(returned_gate))
        _append_event(
            self.session,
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
        if repair_round is not None:
            _append_event(
                self.session,
                customer_id=customer_id,
                run_id=run_id,
                stage=stage,
                event_type="STAGE_FAILED",
                artifact_id=artifact_id,
                payload={
                    "gate": gate,
                    "reasonCode": gate_eval.reason_code,
                    "repairRound": repair_round,
                    "repairLimit": repair_limit,
                    "willRetry": True,
                    "advanceKey": advance_key,
                },
            )
            self._cas(
                customer_id=customer_id,
                run_id=run_id,
                expected_revision=uuid.UUID(str(run_row["revision_id"])),
                status=str(run_row["status"]),
                stage=str(run_row["current_stage"]),
            )
        else:
            current = RunState(
                status=str(run_row["status"]),
                current_stage=str(run_row["current_stage"]),
            )
            try:
                transition = StageRegistry.next(
                    current, GateResult(gate=gate, outcome=gate_eval.outcome)
                )
            except InvalidTransition as exc:
                raise HarnessAdvanceBlocked(
                    "INVALID_TRANSITION",
                    customer_id=customer_id,
                    run_id=run_id,
                    detail=str(exc),
                ) from exc
            if transition.status in _TERMINAL_STATUSES:
                _append_event(
                    self.session,
                    customer_id=customer_id,
                    run_id=run_id,
                    stage=stage,
                    event_type="RUN_FINISHED",
                    payload={
                        "status": transition.status,
                        "stage": transition.current_stage,
                        "reasonCode": gate_eval.reason_code,
                        "advanceKey": advance_key,
                    },
                )
            self._cas(
                customer_id=customer_id,
                run_id=run_id,
                expected_revision=uuid.UUID(str(run_row["revision_id"])),
                status=transition.status,
                stage=transition.current_stage,
            )
        updated = fetch_run_row(self.session, customer_id, run_id)
        if updated is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        fresh_events = fetch_events(self.session, customer_id, run_id)
        fresh_artifacts = fetch_artifacts(self.session, customer_id, run_id)
        fresh_gates = fetch_gate_results(self.session, customer_id, run_id)
        artifact_row = _find_artifact(fresh_artifacts, artifact_id)
        gate_row = _find_gate(fresh_gates, gate_result_id)
        return AdvanceOut(
            run=run_view_from(updated, fresh_events),
            replayed=False,
            artifact=artifact_view(artifact_row) if artifact_row is not None else None,
            gateResult=gate_result_view(gate_row) if gate_row is not None else None,
        )

    def _existing_hypothesis_keys(
        self,
        *,
        customer_id: uuid.UUID,
        report_id: uuid.UUID,
        exclude_run_id: uuid.UUID | None = None,
    ) -> tuple[tuple[str, str, str, str], ...]:
        """Dedup keys of earlier proposals for this customer and report.

        Only runs that already passed S1 can carry an S2 artifact, so earlier
        stages are skipped; the full indexed dedup table belongs to the H-07
        migration, not to frozen 0045.
        """
        rows = (
            self.session.execute(
                text(
                    "SELECT id, current_stage FROM harness.authorized_runs(:ids)"
                ),
                {"ids": [customer_id]},
            )
            .mappings()
            .all()
        )
        keys: set[tuple[str, str, str, str]] = set()
        for row in rows:
            row_id = _as_uuid(row["id"])
            if exclude_run_id is not None and row_id == exclude_run_id:
                continue
            if str(row["current_stage"]) in ("S0", "S1"):
                continue
            for artifact in fetch_artifacts(self.session, customer_id, row_id):
                if artifact.get("artifact_type") != "HYPOTHESIS_PROPOSAL":
                    continue
                try:
                    batch = parse_hypothesis_batch(artifact)
                except StageArtifactInvalid:
                    continue
                for proposal in batch.proposals:
                    if proposal.reportId != report_id:
                        continue
                    keys.add(
                        (
                            str(proposal.customerId),
                            str(proposal.reportId),
                            proposal.techniqueId,
                            proposal.contentDigest,
                        )
                    )
        return tuple(sorted(keys))

    def _advance_s1(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        events: list[dict[str, Any]],
        advance_key: str,
    ) -> AdvanceOut:
        store = ArtifactStore(self.session)
        artifacts = fetch_artifacts(self.session, customer_id, run_id)
        try:
            _context_row, context = load_run_context_artifact(artifacts)
        except StageArtifactInvalid as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            ) from exc
        if context.customerId != customer_id or context.runId != run_id:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        self._authorize(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            role="INTEL",
            tool="read_authorized_report",
            client="harness.intel",
            stage="S1",
            arguments={
                "runId": str(run_id),
                "reportRevisionId": str(context.reportRevisionId),
            },
        )
        report = load_pinned_report(
            self.session, customer_id=customer_id, run_id=run_id, context=context
        )
        try:
            codes = accepted_report_admiralty(
                self.session,
                identity,
                customer_id=customer_id,
                report_id=report.report_id,
            )
        except NotFoundError as exc:
            raise HarnessAdvanceBlocked(
                "REPORT_PIN_MISMATCH", customer_id=customer_id, run_id=run_id
            ) from exc

        def authorize_intel(tool: str, arguments: Mapping[str, Any]) -> None:
            self._authorize(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                role="INTEL",
                tool=tool,
                client="harness.intel",
                stage="S1",
                arguments=arguments,
            )

        brief = build_intel_brief(
            context,
            report,
            admiralty_proposal=admiralty_from_codes(codes),
            authorize=authorize_intel,
        )
        validated = seal_stage_artifact(
            "INTEL_BRIEF",
            "S1",
            brief,
            report_id=context.reportId,
            report_revision_id=context.reportRevisionId,
            report_digest=context.reportDigest,
            profile_revision_id=context.profileRevisionId,
            inventory_revision_id=context.inventoryRevisionId,
        )
        artifact_id, _ = store.append(
            customer_id=customer_id,
            run_id=run_id,
            artifact=validated,
            created_by=identity.user_id,
        )
        self._log_artifact_event(
            customer_id=customer_id,
            run_id=run_id,
            events=events,
            artifact_id=artifact_id,
            validated=validated,
            stage="S1",
            advance_key=advance_key,
        )
        fresh_artifacts = fetch_artifacts(self.session, customer_id, run_id)
        artifact_row = _find_artifact(fresh_artifacts, artifact_id)
        if artifact_row is None:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        gate_eval = evaluate_g1(
            run_row,
            artifact_row,
            report_text=report.body,
            report_revision_id=report.report_revision_id,
            report_digest=report.report_digest,
            accepted_admiralty=admiralty_from_codes(codes),
        )
        return self._record_stage_gate(
            customer_id=customer_id,
            run_id=run_id,
            run_row=run_row,
            events=fetch_events(self.session, customer_id, run_id),
            stage="S1",
            gate="G1",
            gate_eval=gate_eval,
            artifact_id=artifact_id,
            artifact_digest=str(artifact_row["digest"]),
            advance_key=advance_key,
        )

    def _rework_context(
        self,
        gates: list[dict[str, Any]],
        artifacts: list[dict[str, Any]],
    ) -> tuple[int, str | None, str | None]:
        del artifacts
        rows = [
            row
            for row in gates
            if row.get("gate") == "H1" and row.get("outcome") == "REQUEST_CHANGES"
        ]
        if not rows:
            return 0, None, None
        latest = rows[-1]
        raw_details = latest.get("details")
        details: Mapping[str, Any] = (
            raw_details if isinstance(raw_details, Mapping) else {}
        )
        technique = details.get("techniqueId")
        note = details.get("note")
        return (
            len(rows),
            str(technique) if isinstance(technique, str) and technique else None,
            str(note) if isinstance(note, str) and note else None,
        )

    def _advance_s2(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        events: list[dict[str, Any]],
        advance_key: str,
        candidate_run_id: uuid.UUID | None = None,
    ) -> AdvanceOut:
        store = ArtifactStore(self.session)
        artifacts = fetch_artifacts(self.session, customer_id, run_id)
        gates = fetch_gate_results(self.session, customer_id, run_id)
        rework_round, rework_technique, review_note = self._rework_context(
            gates, artifacts
        )
        prior = latest_artifact(
            artifacts, artifact_type="HYPOTHESIS_PROPOSAL", stage="S2"
        )
        prior_body = prior.get("body") if prior is not None else None
        prior_version = (
            prior_body.get("schemaVersion") if isinstance(prior_body, Mapping) else None
        )
        schema_version: Literal[1, 2] = (
            cast(Literal[1, 2], prior_version)
            if prior_version in (1, 2)
            else hypothesis_schema_version(self.env)
        )
        # M15-09: the S2 source is pinned by the earliest multiagent S2 event;
        # otherwise it is the request's opt-in (flag on + candidateRunId).
        pinned_candidate = self._pinned_multiagent_candidate(events)
        if pinned_candidate is not None:
            if candidate_run_id is not None and candidate_run_id != pinned_candidate:
                raise HarnessAdvanceBlocked(
                    "HYPOTHESIS_SOURCE_IMMUTABLE",
                    customer_id=customer_id,
                    run_id=run_id,
                )
            effective_candidate: uuid.UUID | None = pinned_candidate
            multiagent_source = True
        else:
            effective_candidate = candidate_run_id
            multiagent_source = multiagent_enabled(self.env, candidate_run_id)
        try:
            _context_row, context = load_run_context_artifact(artifacts)
            brief_row, brief = load_intel_brief_artifact(artifacts)
        except StageArtifactInvalid as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            ) from exc
        if (
            context.customerId != customer_id
            or context.runId != run_id
            or brief.customerId != customer_id
            or brief.runId != run_id
        ):
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        if context.reportId is None:
            raise HarnessAdvanceBlocked(
                "REPORT_PIN_REQUIRED", customer_id=customer_id, run_id=run_id
            )
        # Lock order: run advisory -> run row -> report dedup advisory.
        acquire_report_dedup_lock(
            self.session, customer_id=customer_id, report_id=context.reportId
        )
        existing_keys = self._existing_hypothesis_keys(
            customer_id=customer_id,
            report_id=context.reportId,
            exclude_run_id=run_id,
        )
        self._authorize(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            role="HYPOTHESIS",
            tool="read_artifact",
            client="harness.hypothesis",
            stage="S2",
            arguments={
                "runId": str(run_id),
                "briefDigest": str(brief_row["digest"]),
                "reportRevisionId": str(context.reportRevisionId),
            },
        )
        report = load_pinned_report(
            self.session, customer_id=customer_id, run_id=run_id, context=context
        )
        codes = accepted_report_admiralty(
            self.session,
            identity,
            customer_id=customer_id,
            report_id=report.report_id,
        )
        budget = BudgetSpec.model_validate(run_row["budget"])
        sector = resolve_sector(
            self.session, customer_id=customer_id, report=report
        )
        model: HypothesisModelPort = self._model or InContourHypothesisModel()
        registry: MetadataSource = (
            self._metadata_registry or SqlMetadataRegistry(self.session)
        )

        def authorize_hypothesis(tool: str, arguments: Mapping[str, Any]) -> None:
            self._authorize(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                role="HYPOTHESIS",
                tool=tool,
                client="harness.hypothesis",
                stage="S2",
                arguments=arguments,
            )

        def on_usage(usage: ModelUsage) -> None:
            self._append_usage(customer_id=customer_id, run_id=run_id, usage=usage)
            spent = compute_budget_spent(
                run_row, fetch_events(self.session, customer_id, run_id)
            )
            if spent.maxTokens > budget.maxTokens or spent.maxCost > budget.maxCost:
                raise StageBudgetStopped()

        now: datetime | None = None
        inventory_content: Mapping[str, Any] | None = None
        ledger_rows: tuple[LedgerRow, ...] = ()
        if multiagent_source:
            chosen = cast(uuid.UUID, effective_candidate)
            candidate_row = self._multiagent_candidate_run(
                customer_id=customer_id,
                run_id=run_id,
                candidate_run_id=chosen,
            )
            if (
                str(candidate_row["report_revision_id"])
                != str(context.reportRevisionId)
                or str(candidate_row["inventory_revision_id"])
                != str(context.inventoryRevisionId)
            ):
                raise HarnessAdvanceBlocked(
                    "CANDIDATE_RUN_PIN_MISMATCH",
                    customer_id=customer_id,
                    run_id=run_id,
                )
            candidates = self._multiagent_candidates(
                customer_id=customer_id,
                run_id=run_id,
                candidate_run_id=chosen,
            )
            now = datetime.now(UTC)
            inventory_content = self._pinned_inventory_content(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                context=context,
            )
            ledger_rows = read_novelty_ledger(self.session, customer_id, now=now)
            batch, _usages = build_promoted_hypothesis_batch(
                context,
                report,
                brief,
                candidate_run_id=chosen,
                candidates=candidates,
                inventory_content=inventory_content,
                ledger_rows=ledger_rows,
                now=now,
            )
            authorize_hypothesis(
                "propose_hypothesis",
                {
                    "runId": str(run_id),
                    "candidateRunId": str(chosen),
                    "proposalCount": len(batch.proposals),
                },
            )
        elif schema_version == 2:
            now = datetime.now(UTC)
            inventory_content = self._pinned_inventory_content(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                context=context,
            )
            ledger_rows = read_novelty_ledger(self.session, customer_id, now=now)
            batch, _usages = build_hypothesis_batch_v2(
                context,
                report,
                brief,
                inventory_content=inventory_content,
                inventory_revision_id=context.inventoryRevisionId,
                inventory_digest=context.inventoryDigest,
                ledger_rows=ledger_rows,
                now=now,
                model=model,
                metadata_registry=registry,
                authorize=authorize_hypothesis,
                on_usage=on_usage,
                admiralty_proposal=admiralty_from_codes(codes),
            )
        else:
            batch, _usages = build_hypothesis_batch(
                context,
                report,
                brief,
                model=model,
                few_shot_source=SqlFewShotFeedback(self.session),
                metadata_registry=registry,
                sector=sector,
                authorize=authorize_hypothesis,
                on_usage=on_usage,
                admiralty_proposal=admiralty_from_codes(codes),
            )
        existing_key_set = set(existing_keys)
        novel_proposals = tuple(
            proposal
            for proposal in batch.proposals
            if (
                str(proposal.customerId),
                str(proposal.reportId),
                proposal.techniqueId,
                proposal.contentDigest,
            )
            not in existing_key_set
        )
        if rework_round > 0 and rework_technique is not None:
            novel_proposals = tuple(
                proposal
                for proposal in novel_proposals
                if proposal.techniqueId == rework_technique
            )
        batch = HypothesisProposalBatch(
            schemaVersion=batch.schemaVersion,
            customerId=batch.customerId,
            runId=batch.runId,
            proposals=novel_proposals,
            reworkRound=rework_round,
            reviewNote=review_note,
        )
        parent_id = (
            uuid.UUID(str(prior["id"]))
            if rework_round > 0 and prior is not None
            else None
        )
        validated = seal_stage_artifact(
            "HYPOTHESIS_PROPOSAL",
            "S2",
            batch,
            report_id=context.reportId,
            report_revision_id=context.reportRevisionId,
            report_digest=context.reportDigest,
            profile_revision_id=context.profileRevisionId,
            inventory_revision_id=context.inventoryRevisionId,
            parent_artifact_id=parent_id,
        )
        artifact_id, _ = store.append(
            customer_id=customer_id,
            run_id=run_id,
            artifact=validated,
            created_by=identity.user_id,
        )
        if prior is not None and str(prior["id"]) != str(artifact_id):
            self._supersede_artifact(
                customer_id=customer_id,
                run_id=run_id,
                artifact=prior,
            )
        self._log_artifact_event(
            customer_id=customer_id,
            run_id=run_id,
            events=fetch_events(self.session, customer_id, run_id),
            artifact_id=artifact_id,
            validated=validated,
            stage="S2",
            advance_key=advance_key,
            extra_payload=(
                {
                    "candidateRunId": str(effective_candidate),
                    "hypothesisSource": "MULTIAGENT",
                }
                if multiagent_source
                else None
            ),
        )
        fresh_artifacts = fetch_artifacts(self.session, customer_id, run_id)
        artifact_row = _find_artifact(fresh_artifacts, artifact_id)
        if artifact_row is None:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        if batch.schemaVersion == 2:
            gate_eval = evaluate_g2_v2(
                run_row,
                artifact_row,
                report_text=report.body,
                report_revision_id=report.report_revision_id,
                report_digest=report.report_digest,
                report_id=context.reportId,
                allowed_techniques=tuple(technique.id for technique in brief.techniques),
                report_platforms=report.affected_platforms,
                existing_keys=existing_keys,
                context=context,
                inventory_content=inventory_content,
                ledger_rows=ledger_rows,
                now=now,
            )
        else:
            gate_eval = evaluate_g2(
                run_row,
                artifact_row,
                report_text=report.body,
                report_revision_id=report.report_revision_id,
                report_digest=report.report_digest,
                report_id=context.reportId,
                allowed_techniques=tuple(technique.id for technique in brief.techniques),
                report_platforms=report.affected_platforms,
                existing_keys=existing_keys,
            )
        return self._record_stage_gate(
            customer_id=customer_id,
            run_id=run_id,
            run_row=run_row,
            events=fetch_events(self.session, customer_id, run_id),
            stage="S2",
            gate="G2",
            gate_eval=gate_eval,
            artifact_id=artifact_id,
            artifact_digest=str(artifact_row["digest"]),
            advance_key=advance_key,
        )

    def _supersede_artifact(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        artifact: Mapping[str, Any],
    ) -> None:
        try:
            with self.session.begin_nested():
                self.session.execute(
                    text(
                        "SELECT harness.cas_artifact_status("
                        ":customer, :artifact, :expected, 'SUPERSEDED')"
                    ),
                    {
                        "customer": customer_id,
                        "artifact": artifact["id"],
                        "expected": artifact["revision_id"],
                    },
                ).scalar_one()
        except DBAPIError as exc:
            raise HarnessAdvanceBlocked(
                "STALE_ARTIFACT_REVISION",
                customer_id=customer_id,
                run_id=run_id,
            ) from exc

    def _pinned_inventory_content(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        context: RunContext,
    ) -> Mapping[str, Any]:
        """Read the inventory revision pinned at S0; it must be approved."""
        try:
            state = revision_state(
                self.session,
                identity,
                customer_id,
                "inventory",
                context.inventoryRevisionId,
            )
        except NotFoundError as exc:
            raise HarnessArtifactForbidden(
                customer_id=customer_id, run_id=run_id
            ) from exc
        actual_digest = str(getattr(state.revision, "content_digest", ""))
        if actual_digest != context.inventoryDigest:
            raise HarnessAdvanceBlocked(
                "INVENTORY_DIGEST_MISMATCH",
                customer_id=customer_id,
                run_id=run_id,
            )
        approval = state.approval
        if approval is None or str(getattr(approval, "decision", "")) != "APPROVED":
            raise HarnessAdvanceBlocked(
                "INVENTORY_NOT_APPROVED",
                customer_id=customer_id,
                run_id=run_id,
            )
        raw_content = getattr(state.revision, "content", {})
        return raw_content if isinstance(raw_content, Mapping) else {}

    def _multiagent_candidate_run(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        candidate_run_id: uuid.UUID,
    ) -> Mapping[str, Any]:
        """Read one candidate run through the tenant definer, or fail closed."""
        row = (
            self.session.execute(
                text(
                    "SELECT id, report_revision_id, inventory_revision_id, "
                    "yaml_snapshot_digest "
                    "FROM multiagent.authorized_candidate_runs(CAST(:ids AS uuid[])) "
                    "WHERE id = CAST(:run AS uuid)"
                ),
                {"ids": [customer_id], "run": candidate_run_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise HarnessAdvanceBlocked(
                "CANDIDATE_RUN_NOT_FOUND", customer_id=customer_id, run_id=run_id
            )
        return cast(Mapping[str, Any], row)

    def _multiagent_candidates(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        candidate_run_id: uuid.UUID,
    ) -> tuple[Mapping[str, Any], ...]:
        """Read a candidate run's drafts through the tenant definer, in order."""
        del run_id
        rows = (
            self.session.execute(
                text(
                    "SELECT candidate_body "
                    "FROM multiagent.authorized_candidates(CAST(:ids AS uuid[])) "
                    "WHERE candidate_run_id = CAST(:run AS uuid) "
                    "ORDER BY created_at, id"
                ),
                {"ids": [customer_id], "run": candidate_run_id},
            )
            .mappings()
            .all()
        )
        return tuple(cast(Mapping[str, Any], row["candidate_body"]) for row in rows)

    def _pinned_multiagent_candidate(
        self, events: list[dict[str, Any]]
    ) -> uuid.UUID | None:
        """The multiagent candidate run pinned by the earliest S2 artifact event."""
        for event in events:
            if event.get("event_type") != "ARTIFACT_APPENDED":
                continue
            payload = event.get("payload")
            if not isinstance(payload, Mapping):
                continue
            if payload.get("artifactType") != "HYPOTHESIS_PROPOSAL":
                continue
            if payload.get("hypothesisSource") != "MULTIAGENT":
                continue
            raw = payload.get("candidateRunId")
            if raw:
                return uuid.UUID(str(raw))
        return None

    def _advance_s3(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        advance_key: str,
    ) -> AdvanceOut:
        store = ArtifactStore(self.session)
        artifacts = fetch_artifacts(self.session, customer_id, run_id)
        gates = fetch_gate_results(self.session, customer_id, run_id)
        rework_round, _rework_technique, review_note = self._rework_context(
            gates, artifacts
        )
        prior = (
            latest_artifact(artifacts, artifact_type="HUNT_PLAN", stage="S3")
            if rework_round > 0
            else None
        )
        try:
            _context_row, context = load_run_context_artifact(artifacts)
            _brief_row, brief = load_intel_brief_artifact(artifacts)
            batch_row = latest_artifact(
                artifacts, artifact_type="HYPOTHESIS_PROPOSAL", stage="S2"
            )
            if batch_row is None:
                raise StageArtifactInvalid("HYPOTHESIS_PROPOSAL artifact is missing")
            batch = parse_hypothesis_batch(batch_row)
        except StageArtifactInvalid as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            ) from exc
        if (
            context.customerId != customer_id
            or context.runId != run_id
            or brief.customerId != customer_id
            or brief.runId != run_id
            or batch.customerId != customer_id
            or batch.runId != run_id
        ):
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        inventory = self._pinned_inventory_content(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            context=context,
        )

        def authorize_planner(tool: str, arguments: Mapping[str, Any]) -> None:
            self._authorize(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                role="HUNT_PLANNER",
                tool=tool,
                client="harness.hunt_planner",
                stage="S3",
                arguments=arguments,
            )

        authorize_planner(
            "read_inventory",
            {
                "runId": str(run_id),
                "inventoryRevisionId": str(context.inventoryRevisionId),
            },
        )
        authorize_planner(
            "read_technique_requirements",
            {
                "runId": str(run_id),
                "techniqueIds": [p.techniqueId for p in batch.proposals],
            },
        )
        plan: HuntPlan | HuntPlanV2
        if batch.schemaVersion == 2:
            plan = build_hunt_plan_v2(
                context,
                batch_row,
                batch,
                inventory,
                intel_question=brief.intelQuestion,
                rework_round=rework_round,
                review_note=review_note,
            )
        else:
            plan = build_hunt_plan(
                context,
                batch_row,
                batch,
                inventory,
                intel_question=brief.intelQuestion,
                rework_round=rework_round,
                review_note=review_note,
            )
        authorize_planner(
            "propose_hunt_plan",
            {
                "runId": str(run_id),
                "feasibility": plan.feasibility,
                "storyCount": len(plan.stories),
            },
        )
        parent_id = (
            uuid.UUID(str(prior["id"]))
            if rework_round > 0 and prior is not None
            else None
        )
        validated = seal_stage_artifact(
            "HUNT_PLAN",
            "S3",
            plan,
            report_id=context.reportId,
            report_revision_id=context.reportRevisionId,
            report_digest=context.reportDigest,
            profile_revision_id=context.profileRevisionId,
            inventory_revision_id=context.inventoryRevisionId,
            parent_artifact_id=parent_id,
        )
        artifact_id, _ = store.append(
            customer_id=customer_id,
            run_id=run_id,
            artifact=validated,
            created_by=identity.user_id,
        )
        if prior is not None and str(prior["id"]) != str(artifact_id):
            self._supersede_artifact(
                customer_id=customer_id, run_id=run_id, artifact=prior
            )
        self._log_artifact_event(
            customer_id=customer_id,
            run_id=run_id,
            events=fetch_events(self.session, customer_id, run_id),
            artifact_id=artifact_id,
            validated=validated,
            stage="S3",
            advance_key=advance_key,
        )
        fresh_artifacts = fetch_artifacts(self.session, customer_id, run_id)
        artifact_row = _find_artifact(fresh_artifacts, artifact_id)
        if artifact_row is None:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        if batch.schemaVersion == 2:
            gate_eval = evaluate_g3(
                run_row,
                artifact_row,
                inventory_content=inventory,
                inventory_revision_id=context.inventoryRevisionId,
                customer_scope=context.scope,
                proposal_batch=batch,
            )
        else:
            gate_eval = evaluate_g3(
                run_row,
                artifact_row,
                inventory_content=inventory,
                inventory_revision_id=context.inventoryRevisionId,
                customer_scope=context.scope,
            )
        return self._record_stage_gate(
            customer_id=customer_id,
            run_id=run_id,
            run_row=run_row,
            events=fetch_events(self.session, customer_id, run_id),
            stage="S3",
            gate="G3",
            gate_eval=gate_eval,
            artifact_id=artifact_id,
            artifact_digest=str(artifact_row["digest"]),
            advance_key=advance_key,
        )

    def _advance_s4(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        advance_key: str,
    ) -> AdvanceOut:
        store = ArtifactStore(self.session)
        artifacts = fetch_artifacts(self.session, customer_id, run_id)
        gates = fetch_gate_results(self.session, customer_id, run_id)
        rework_round, _rework_technique, review_note = self._rework_context(
            gates, artifacts
        )
        prior = (
            latest_artifact(artifacts, artifact_type="QUERY_DRAFT", stage="S4")
            if rework_round > 0
            else None
        )
        prior_cards = (
            [
                row
                for row in artifacts
                if row.get("artifact_type") == "HUNT_HYPOTHESIS_CARD_VIEW"
                and row.get("stage") == "S4_VIEW"
            ]
            if rework_round > 0
            else []
        )
        try:
            _context_row, context = load_run_context_artifact(artifacts)
            plan_row = latest_artifact(artifacts, artifact_type="HUNT_PLAN", stage="S3")
            batch_row = latest_artifact(
                artifacts, artifact_type="HYPOTHESIS_PROPOSAL", stage="S2"
            )
            if plan_row is None or batch_row is None:
                raise StageArtifactInvalid("HUNT_PLAN or HYPOTHESIS_PROPOSAL is missing")
            batch = parse_hypothesis_batch(batch_row)
            plan: HuntPlan | HuntPlanV2
            if batch.schemaVersion == 2:
                plan = parse_hunt_plan_v2(plan_row)
            else:
                plan = parse_hunt_plan(plan_row)
        except StageArtifactInvalid as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            ) from exc
        if (
            context.customerId != customer_id
            or context.runId != run_id
            or plan.customerId != customer_id
            or plan.runId != run_id
            or batch.customerId != customer_id
            or batch.runId != run_id
        ):
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        if (
            str(plan.hypothesisRef.artifactId) != str(batch_row["id"])
            or plan.hypothesisRef.digest != str(batch_row["digest"])
        ):
            raise HarnessAdvanceBlocked(
                "PLAN_PROPOSAL_MISMATCH", customer_id=customer_id, run_id=run_id
            )
        if context.reportId is None:
            raise HarnessAdvanceBlocked(
                "REPORT_PIN_REQUIRED", customer_id=customer_id, run_id=run_id
            )
        inventory = self._pinned_inventory_content(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            context=context,
        )
        field_schema: PinnedFieldSchema | None
        schemas_by_story: dict[str, PinnedFieldSchema | None] | None = None
        if batch.schemaVersion == 2 and isinstance(plan, HuntPlanV2):
            field_schema = None
            schemas_by_story = _v2_story_schemas(
                plan=plan, batch=batch, inventory=inventory, context=context
            )
        else:
            field_schema = inventory_field_schema(
                inventory,
                customer_id=customer_id,
                inventory_revision_id=context.inventoryRevisionId,
                inventory_digest=context.inventoryDigest,
            )

        def authorize_query_builder(tool: str, arguments: Mapping[str, Any]) -> None:
            self._authorize(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                role="QUERY_BUILDER",
                tool=tool,
                client="harness.query_builder",
                stage="S4",
                arguments=arguments,
            )

        authorize_query_builder(
            "read_inventory_fields",
            {
                "runId": str(run_id),
                "inventoryRevisionId": str(context.inventoryRevisionId),
                "fieldCount": (
                    len(field_schema.closed.names)
                    if field_schema
                    else sum(
                        len(schema.closed.names)
                        for schema in (schemas_by_story or {}).values()
                        if schema is not None
                    )
                ),
            },
        )
        authorize_query_builder(
            "read_sigma_attachments",
            {
                "runId": str(run_id),
                "reportRevisionId": str(context.reportRevisionId),
                "reportDigest": context.reportDigest,
            },
        )
        attachments = load_pinned_report_attachments(
            self.session,
            customer_id=customer_id,
            run_id=run_id,
            context=context,
        )
        authorize_query_builder(
            "propose_field_mapping",
            {"runId": str(run_id), "storyCount": len(plan.stories)},
        )
        query_batch = build_query_draft_batch(
            context,
            plan,
            plan_artifact=dict(plan_row),
            attachments=attachments,
            field_schema=field_schema,
            field_schemas=schemas_by_story,
            rework_round=rework_round,
            review_note=review_note,
        )
        authorize_query_builder(
            "static_check_aql",
            {
                "runId": str(run_id),
                "draftCount": len(query_batch.drafts),
                "statuses": sorted({draft.staticCheck for draft in query_batch.drafts}),
            },
        )
        parent_id = (
            uuid.UUID(str(prior["id"]))
            if rework_round > 0 and prior is not None
            else None
        )
        validated = seal_stage_artifact(
            "QUERY_DRAFT",
            "S4",
            query_batch,
            report_id=context.reportId,
            report_revision_id=context.reportRevisionId,
            report_digest=context.reportDigest,
            profile_revision_id=context.profileRevisionId,
            inventory_revision_id=context.inventoryRevisionId,
            parent_artifact_id=parent_id,
        )
        artifact_id, _ = store.append(
            customer_id=customer_id,
            run_id=run_id,
            artifact=validated,
            created_by=identity.user_id,
        )
        if prior is not None and str(prior["id"]) != str(artifact_id):
            self._supersede_artifact(
                customer_id=customer_id, run_id=run_id, artifact=prior
            )
        self._log_artifact_event(
            customer_id=customer_id,
            run_id=run_id,
            events=fetch_events(self.session, customer_id, run_id),
            artifact_id=artifact_id,
            validated=validated,
            stage="S4",
            advance_key=advance_key,
        )
        fresh_artifacts = fetch_artifacts(self.session, customer_id, run_id)
        artifact_row = _find_artifact(fresh_artifacts, artifact_id)
        if artifact_row is None:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        gate_eval = evaluate_g4(
            run_row,
            artifact_row,
            field_schema=field_schema.closed if field_schema is not None else None,
            inventory_revision_id=context.inventoryRevisionId,
            expected_story_ids=tuple(story.id for story in plan.stories),
            field_schemas_by_story=(
                None
                if schemas_by_story is None
                else {
                    story_id: schema.closed if schema is not None else None
                    for story_id, schema in schemas_by_story.items()
                }
            ),
        )
        if gate_eval.outcome == "PASS":
            self._persist_card_views(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                context=context,
                plan=plan,
                plan_row=plan_row,
                batch=batch,
                query_batch=query_batch,
                query_row=artifact_row,
                advance_key=advance_key,
                prior_cards=prior_cards,
                review_note=review_note,
            )
        return self._record_stage_gate(
            customer_id=customer_id,
            run_id=run_id,
            run_row=run_row,
            events=fetch_events(self.session, customer_id, run_id),
            stage="S4",
            gate="G4",
            gate_eval=gate_eval,
            artifact_id=artifact_id,
            artifact_digest=str(artifact_row["digest"]),
            advance_key=advance_key,
            repair_limit=1,
        )

    def _advance_s7(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        artifacts: list[dict[str, Any]],
        advance_key: str,
    ) -> AdvanceOut:
        if str(run_row["status"]) != "RUNNING":
            raise HarnessAdvanceBlocked(
                "RUN_STATE_INVALID", customer_id=customer_id, run_id=run_id
            )
        self._authorize(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            role="REPORTER",
            tool="read_accepted_artifacts",
            client="harness.reporter",
            stage="S7",
            arguments={"runId": str(run_id)},
        )
        context_row = latest_artifact(
            artifacts, artifact_type="RUN_CONTEXT", stage="S0", status=None
        )
        if context_row is None:
            raise HarnessAdvanceBlocked(
                "RUN_CONTEXT_MISSING", customer_id=customer_id, run_id=run_id
            )
        try:
            context = parse_run_context(context_row)
        except StageArtifactInvalid as exc:
            raise HarnessAdvanceBlocked(
                "RUN_CONTEXT_INVALID", customer_id=customer_id, run_id=run_id
            ) from exc
        gates = fetch_gate_results(self.session, customer_id, run_id)
        evidence_cards: list[ReportCard] = []
        for row in artifacts:
            if (
                row.get("artifact_type") != "HUNT_HYPOTHESIS_CARD_VIEW"
                or row.get("stage") != "S4_VIEW"
                or row.get("status") not in ("ACCEPTED", "REJECTED")
            ):
                continue
            try:
                view = parse_card_view(row)
            except StageArtifactInvalid as exc:
                raise HarnessAdvanceBlocked(
                    "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
                ) from exc
            gate = next(
                (
                    item
                    for item in gates
                    if str(item.get("artifact_id")) == str(row.get("id"))
                    and item.get("gate") == "H1"
                    and item.get("outcome") in ("ACCEPT", "REJECT")
                ),
                None,
            )
            evidence_cards.append(
                ReportCard(
                    ref=ArtifactRef(
                        artifactId=uuid.UUID(str(row["id"])),
                        digest=str(row["digest"]),
                    ),
                    techniqueId=view.card.techniqueId,
                    statement=view.card.statement,
                    status=(
                        "ACCEPTED" if row.get("status") == "ACCEPTED" else "REJECTED"
                    ),
                    reason=str(gate.get("reason_code"))
                    if gate is not None and gate.get("reason_code")
                    else str(row.get("status")),
                )
            )
        context_ref = ArtifactRef(
            artifactId=uuid.UUID(str(context_row["id"])),
            digest=str(context_row["digest"]),
        )
        plan_row = latest_artifact(
            artifacts, artifact_type="HUNT_PLAN", stage="S3", status=None
        )
        plan = None
        plan_ref = None
        if plan_row is not None:
            try:
                plan = parse_hunt_plan(plan_row)
            except StageArtifactInvalid as exc:
                raise HarnessAdvanceBlocked(
                    "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
                ) from exc
            plan_ref = ArtifactRef(
                artifactId=uuid.UUID(str(plan_row["id"])),
                digest=str(plan_row["digest"]),
            )
        query_row = latest_artifact(
            artifacts, artifact_type="QUERY_DRAFT", stage="S4", status=None
        )
        query_batch = None
        query_ref = None
        if query_row is not None:
            try:
                query_batch = parse_query_draft_batch(query_row)
            except StageArtifactInvalid as exc:
                raise HarnessAdvanceBlocked(
                    "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
                ) from exc
            query_ref = ArtifactRef(
                artifactId=uuid.UUID(str(query_row["id"])),
                digest=str(query_row["digest"]),
            )
        proposal_row = latest_artifact(
            artifacts, artifact_type="HYPOTHESIS_PROPOSAL", stage="S2", status=None
        )
        proposal_ref = (
            ArtifactRef(
                artifactId=uuid.UUID(str(proposal_row["id"])),
                digest=str(proposal_row["digest"]),
            )
            if proposal_row is not None
            else None
        )

        outcome_row = latest_artifact(
            artifacts, artifact_type="HUNT_OUTCOME", stage="S6", status="ACCEPTED"
        )
        if outcome_row is not None:
            if not any(
                str(item.get("artifact_id")) == str(outcome_row["id"])
                and item.get("gate") == "H2"
                and item.get("outcome") == "ACCEPT"
                for item in gates
            ):
                raise HarnessAdvanceBlocked(
                    "S7_INPUT_MISSING", customer_id=customer_id, run_id=run_id
                )
            try:
                outcome = parse_hunt_outcome(outcome_row)
            except StageArtifactInvalid as exc:
                raise HarnessAdvanceBlocked(
                    "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
                ) from exc
            evidence = S7Evidence(
                context_ref=context_ref,
                outcome=outcome,
                outcome_ref=ArtifactRef(
                    artifactId=uuid.UUID(str(outcome_row["id"])),
                    digest=str(outcome_row["digest"]),
                ),
                plan=plan,
                plan_ref=plan_ref,
                proposal_ref=proposal_ref,
                query_batch=query_batch,
                query_ref=query_ref,
                cards=tuple(evidence_cards),
                visibility_gap=False,
            )
        elif (
            plan is not None
            and plan.feasibility == "NO-GO"
            and any(
                item.get("gate") == "G3" and item.get("outcome") == "NO_GO"
                for item in gates
            )
        ):
            evidence = S7Evidence(
                context_ref=context_ref,
                outcome=None,
                outcome_ref=None,
                plan=plan,
                plan_ref=plan_ref,
                proposal_ref=proposal_ref,
                query_batch=query_batch,
                query_ref=query_ref,
                cards=tuple(evidence_cards),
                visibility_gap=True,
            )
        else:
            raise HarnessAdvanceBlocked(
                "S7_INPUT_MISSING", customer_id=customer_id, run_id=run_id
            )
        try:
            documents = build_s7_documents(
                customer_id=customer_id, run_id=run_id, evidence=evidence
            )
            digest_by_id = {
                uuid.UUID(str(row["id"])): str(row["digest"]) for row in artifacts
            }
            validate_report_refs(documents.report, digest_by_id)
            validate_candidate_refs(documents.memory_candidates, digest_by_id)
        except ValidationError as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            ) from exc

        store = ArtifactStore(self.session)
        self._authorize(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            role="REPORTER",
            tool="propose_report_draft",
            client="harness.reporter",
            stage="S7",
            arguments={"runId": str(run_id)},
        )
        sealed_report = seal_stage_artifact(
            "HUNT_REPORT_DRAFT",
            "S7",
            documents.report,
            report_id=context.reportId,
            report_revision_id=context.reportRevisionId,
            report_digest=context.reportDigest,
            profile_revision_id=context.profileRevisionId,
            inventory_revision_id=context.inventoryRevisionId,
        )
        report_id, _report_created = store.append(
            customer_id=customer_id,
            run_id=run_id,
            artifact=sealed_report,
            created_by=identity.user_id,
        )
        self._log_artifact_event(
            customer_id=customer_id,
            run_id=run_id,
            events=fetch_events(self.session, customer_id, run_id),
            artifact_id=report_id,
            validated=sealed_report,
            stage="S7",
            advance_key=advance_key,
        )
        self._authorize(
            identity=identity,
            customer_id=customer_id,
            run_id=run_id,
            role="REPORTER",
            tool="propose_memory_record",
            client="harness.reporter",
            stage="S7",
            arguments={"runId": str(run_id)},
        )
        sealed_candidates = seal_stage_artifact(
            "MEMORY_CANDIDATE",
            "S7",
            documents.memory_candidates,
            report_id=context.reportId,
            report_revision_id=context.reportRevisionId,
            report_digest=context.reportDigest,
            profile_revision_id=context.profileRevisionId,
            inventory_revision_id=context.inventoryRevisionId,
        )
        candidate_id, _candidate_created = store.append(
            customer_id=customer_id,
            run_id=run_id,
            artifact=sealed_candidates,
            created_by=identity.user_id,
        )
        self._log_artifact_event(
            customer_id=customer_id,
            run_id=run_id,
            events=fetch_events(self.session, customer_id, run_id),
            artifact_id=candidate_id,
            validated=sealed_candidates,
            stage="S7",
            advance_key=advance_key,
        )
        try:
            transition = s7_transition()
        except InvalidTransition as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_TRANSITION", customer_id=customer_id, run_id=run_id
            ) from exc
        self._cas(
            customer_id=customer_id,
            run_id=run_id,
            expected_revision=uuid.UUID(str(run_row["revision_id"])),
            status=transition.status,
            stage=transition.current_stage,
        )
        updated = fetch_run_row(self.session, customer_id, run_id)
        if updated is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        fresh_events = fetch_events(self.session, customer_id, run_id)
        fresh_artifacts = fetch_artifacts(self.session, customer_id, run_id)
        report_row = _find_artifact(fresh_artifacts, report_id)
        return AdvanceOut(
            run=run_view_from(updated, fresh_events),
            replayed=False,
            artifact=artifact_view(report_row) if report_row is not None else None,
            gateResult=None,
        )

    def _persist_card_views(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        context: RunContext,
        plan: HuntPlan | HuntPlanV2,
        plan_row: Mapping[str, Any],
        batch: HypothesisProposalBatch,
        query_batch: QueryDraftBatch,
        query_row: Mapping[str, Any],
        advance_key: str,
        prior_cards: list[dict[str, Any]],
        review_note: str | None = None,
    ) -> None:
        store = ArtifactStore(self.session)
        stories_by_id = {story.id: story for story in plan.stories}
        proposals = list(batch.proposals)
        review_store = SqlHuntReviewStore(self.session)
        card_store = SqlHuntCardStore(self.session)
        prior_by_technique: dict[str, dict[str, Any]] = {}
        for row in prior_cards:
            try:
                prior_by_technique[parse_card_view(row).card.techniqueId] = row
            except StageArtifactInvalid:
                continue
        replaced_prior: list[dict[str, Any]] = []
        plan_ref = ArtifactRef(
            artifactId=uuid.UUID(str(plan_row["id"])),
            digest=str(plan_row["digest"]),
        )
        query_ref = ArtifactRef(
            artifactId=uuid.UUID(str(query_row["id"])),
            digest=str(query_row["digest"]),
        )
        for draft in query_batch.drafts:
            if draft.staticCheck != "PASS":
                continue
            story = stories_by_id.get(draft.storyId)
            if story is None:
                raise HarnessAdvanceBlocked(
                    "UNKNOWN_STORY", customer_id=customer_id, run_id=run_id
                )
            proposal = next(
                (
                    item
                    for item in proposals
                    if item.techniqueId == story.techniqueId
                    and item.contentDigest == story.proposalContentDigest
                ),
                None,
            )
            if proposal is None:
                raise HarnessAdvanceBlocked(
                    "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
                )
            note = (
                "Static check: PASS against pinned approved inventory "
                f"{draft.inventoryRevisionId}; queryDigest {draft.queryDigest}. "
                "No query was executed; this is a draft for analyst review only."
            )[:4000]
            aql = HuntAqlDraft(
                query=draft.query,
                mapping=list(draft.mapping),
                staticCheck="PASS",
                note=note,
            )
            card = compose_hunt_card(proposal, context=context, aql_draft=aql)
            saved = card_store.save(card)
            record_generated_hypothesis_author(
                self.session,
                customer_id=customer_id,
                hypothesis_id=saved.id,
                author_id=identity.user_id,
                store=review_store,
            )
            previous = prior_by_technique.get(saved.techniqueId)
            if previous is not None:
                replaced_prior.append(previous)
            parent_id = (
                uuid.UUID(str(previous["id"]))
                if previous is not None
                else uuid.UUID(str(query_row["id"]))
            )
            view: HuntCardView | HuntCardViewV2
            if batch.schemaVersion == 2:
                if not isinstance(proposal, HypothesisProposalV2):
                    raise HarnessAdvanceBlocked(
                        "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
                    )
                starter_hunt = compose_starter_hunt(
                    story.techniqueId,
                    story.methodology,
                    proposal.assessment.evidenceAtoms,
                )
                view = HuntCardViewV2(
                    schemaVersion=2,
                    customerId=context.customerId,
                    runId=context.runId,
                    card=saved,
                    assessment=proposal.assessment,
                    starterHunt=starter_hunt,
                    planRef=plan_ref,
                    queryRef=query_ref,
                    reworkRound=query_batch.reworkRound,
                    reviewNote=review_note,
                )
            else:
                view = HuntCardView(
                    schemaVersion=1,
                    customerId=context.customerId,
                    runId=context.runId,
                    card=saved,
                    planRef=plan_ref,
                    queryRef=query_ref,
                    reworkRound=query_batch.reworkRound,
                    reviewNote=review_note,
                )
            validated = seal_stage_artifact(
                "HUNT_HYPOTHESIS_CARD_VIEW",
                "S4_VIEW",
                view,
                report_id=context.reportId,
                report_revision_id=context.reportRevisionId,
                report_digest=context.reportDigest,
                profile_revision_id=context.profileRevisionId,
                inventory_revision_id=context.inventoryRevisionId,
                parent_artifact_id=parent_id,
            )
            card_artifact_id, _ = store.append(
                customer_id=customer_id,
                run_id=run_id,
                artifact=validated,
                created_by=identity.user_id,
            )
            record_harness_card_published(
                self.session,
                actor_id=identity.user_id,
                customer_id=customer_id,
                run_id=run_id,
                hypothesis_id=saved.id,
                artifact_id=card_artifact_id,
                digest=validated.digest,
            )
            self._log_artifact_event(
                customer_id=customer_id,
                run_id=run_id,
                events=fetch_events(self.session, customer_id, run_id),
                artifact_id=card_artifact_id,
                validated=validated,
                stage="S4",
                advance_key=advance_key,
            )
        for row in replaced_prior:
            if row.get("status") == "PROPOSED":
                self._supersede_artifact(
                    customer_id=customer_id, run_id=run_id, artifact=row
                )

    def _advance_s0(
        self,
        *,
        identity: Identity,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        run_row: Mapping[str, Any],
        validated: ValidatedArtifact | None,
        advance_key: str,
    ) -> AdvanceOut:
        store = ArtifactStore(self.session)
        events = fetch_events(self.session, customer_id, run_id)
        artifacts = fetch_artifacts(self.session, customer_id, run_id)
        context: RunContext | None = None
        authority: G0Authority | None = None
        if validated is not None:
            context = RunContext.model_validate(validated.body)
            authority = self._verify_g0_authority(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                context=context,
            )
            artifact_id, _ = store.append(
                customer_id=customer_id,
                run_id=run_id,
                artifact=validated,
                created_by=identity.user_id,
            )
            already_logged = any(
                event.get("event_type") == "ARTIFACT_APPENDED"
                and isinstance(event.get("payload"), Mapping)
                and str((event["payload"] or {}).get("artifactId")) == str(artifact_id)
                for event in events
            )
            if not already_logged:
                _append_event(
                    self.session,
                    customer_id=customer_id,
                    run_id=run_id,
                    stage="S0",
                    event_type="ARTIFACT_APPENDED",
                    artifact_id=artifact_id,
                    payload={
                        "artifactId": str(artifact_id),
                        "digest": validated.digest,
                        "artifactType": validated.artifact_type,
                        "stage": validated.stage,
                        "advanceKey": advance_key,
                    },
                )
            artifacts = fetch_artifacts(self.session, customer_id, run_id)
            artifact_row = _find_artifact(artifacts, artifact_id)
        else:
            candidates = [
                row
                for row in artifacts
                if row.get("artifact_type") == "RUN_CONTEXT"
                and row.get("stage") == "S0"
                and row.get("status") == "PROPOSED"
            ]
            if not candidates:
                raise HarnessAdvanceBlocked(
                    "STAGE_ARTIFACT_MISSING", customer_id=customer_id, run_id=run_id
                )
            artifact_row = candidates[-1]
            artifact_id = _as_uuid(artifact_row["id"])

        if artifact_row is None:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT", customer_id=customer_id, run_id=run_id
            )
        try:
            if context is None:
                context = parse_run_context(artifact_row)
        except StageArtifactInvalid as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT",
                customer_id=customer_id,
                run_id=run_id,
                detail=str(exc.detail) if exc.detail else None,
            ) from exc
        if authority is None:
            authority = self._verify_g0_authority(
                identity=identity,
                customer_id=customer_id,
                run_id=run_id,
                context=context,
            )
        try:
            gate_eval = evaluate_g0(
                run_row,
                artifact_row,
                authoritative_outcome=authority.relevance_outcome,
                authoritative_rule_version=authority.relevance_rule_version,
                authoritative_factors=authority.relevance_factors,
            )
        except StageArtifactInvalid as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_STAGE_ARTIFACT",
                customer_id=customer_id,
                run_id=run_id,
                detail=str(exc.detail) if exc.detail else None,
            ) from exc

        assert_safe_value(gate_eval.details)
        try:
            with self.session.begin_nested():
                returned_gate = self.session.execute(
                    text(
                        "SELECT harness.append_gate_result("
                        ":id, :customer, :run, :artifact, 'G0', :outcome, "
                        ":reason, CAST(:details AS jsonb), NULL)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "customer": customer_id,
                        "run": run_id,
                        "artifact": artifact_id,
                        "outcome": gate_eval.outcome,
                        "reason": gate_eval.reason_code,
                        "details": _json(gate_eval.details),
                    },
                ).scalar_one()
        except DBAPIError as exc:
            raise HarnessAdvanceBlocked(
                "GATE_RECORD_REJECTED",
                customer_id=customer_id,
                run_id=run_id,
                detail=f"gate result rejected ({sqlstate(exc)})",
            ) from exc
        gate_result_id = uuid.UUID(str(returned_gate))

        _append_event(
            self.session,
            customer_id=customer_id,
            run_id=run_id,
            stage="S0",
            event_type="GATE_RESULT",
            artifact_id=artifact_id,
            payload={
                "gate": gate_eval.gate,
                "outcome": gate_eval.outcome,
                "reasonCode": gate_eval.reason_code,
                "artifactId": str(artifact_id),
                "artifactDigest": str(artifact_row["digest"]),
                "gateResultId": str(gate_result_id),
                "advanceKey": advance_key,
            },
        )

        current = RunState(
            status=str(run_row["status"]), current_stage=str(run_row["current_stage"])
        )
        try:
            transition = StageRegistry.next(
                current, GateResult(gate=gate_eval.gate, outcome=gate_eval.outcome)
            )
        except InvalidTransition as exc:
            raise HarnessAdvanceBlocked(
                "INVALID_TRANSITION",
                customer_id=customer_id,
                run_id=run_id,
                detail=str(exc),
            ) from exc

        if transition.status in _TERMINAL_STATUSES:
            _append_event(
                self.session,
                customer_id=customer_id,
                run_id=run_id,
                stage="S0",
                event_type="RUN_FINISHED",
                payload={
                    "status": transition.status,
                    "stage": transition.current_stage,
                    "reasonCode": gate_eval.reason_code,
                    "advanceKey": advance_key,
                },
            )
        self._cas(
            customer_id=customer_id,
            run_id=run_id,
            expected_revision=uuid.UUID(str(run_row["revision_id"])),
            status=transition.status,
            stage=transition.current_stage,
        )

        updated = fetch_run_row(self.session, customer_id, run_id)
        if updated is None:
            raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
        fresh_events = fetch_events(self.session, customer_id, run_id)
        fresh_artifacts = fetch_artifacts(self.session, customer_id, run_id)
        fresh_gates = fetch_gate_results(self.session, customer_id, run_id)
        artifact_row = _find_artifact(fresh_artifacts, artifact_id)
        gate_row = _find_gate(fresh_gates, gate_result_id)
        return AdvanceOut(
            run=run_view_from(updated, fresh_events),
            replayed=False,
            artifact=artifact_view(artifact_row) if artifact_row is not None else None,
            gateResult=gate_result_view(gate_row) if gate_row is not None else None,
        )


def _as_uuid(value: object) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


__all__ = ["Orchestrator"]
