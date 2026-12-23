"""Run service: create/list/get/cancel and timeline over the harness definers.

All reads go through the `harness.authorized_*` projections; all writes go
through the definer functions. There is no direct table access under the
runtime role. Budget counters are derived from the append-only timeline
(`runs.budget_spent` has no definer writer in the schema).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ValidationError
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    ArtifactView,
    BudgetSpec,
    BudgetSpent,
    GateResultView,
    HarnessAdvanceBlocked,
    HarnessRoleDenied,
    HarnessRunNotFound,
    HarnessTenantDenied,
    RunCreateRequest,
    RunEventView,
    RunTimelineView,
    RunView,
    TriggerRef,
    assert_safe_value,
    sqlstate,
    trigger_digest,
)
from app.modules.identity.scope import apply_identity_scope

READ_ROLES: tuple[str, ...] = ("ANALYST", "REVIEWER")
START_ROLES: tuple[str, ...] = ("ANALYST",)

_RUN_COLUMNS = (
    "id, customer_id, trigger_kind, trigger_ref, requested_by, status, "
    "current_stage, revision_id, idempotency_key, budget, budget_spent, "
    "created_at, updated_at"
)
_RUN_SELECT_PREFIXED = ", ".join(
    f"r.{name.strip()}" for name in _RUN_COLUMNS.split(",")
)
_EVENT_COLUMNS = (
    "id, customer_id, run_id, seq, stage, event_type, artifact_id, actor_id, "
    "actor_kind, payload, occurred_at"
)
_ARTIFACT_COLUMNS = (
    "id, revision_id, customer_id, run_id, stage, artifact_type, schema_version, "
    "parent_artifact_id, body, digest, report_id, report_revision_id, report_digest, "
    "profile_revision_id, inventory_revision_id, status, created_by, created_at, "
    "updated_at"
)
_GATE_COLUMNS = (
    "id, customer_id, run_id, artifact_id, gate, outcome, reason_code, details, "
    "decided_by, decided_at"
)


@dataclass(frozen=True)
class CreateRunOut:
    run: RunView
    created: bool


def derive_idempotency_key(
    customer_id: uuid.UUID, trigger_kind: str, trigger_ref_digest: str
) -> str:
    material = f"{trigger_kind}|{trigger_ref_digest}|{customer_id}|{STAGE_SET_VERSION}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def require_tenant(identity: Identity, customer_id: uuid.UUID) -> None:
    if customer_id not in identity.customer_ids:
        raise HarnessTenantDenied(customer_id)


def require_role(
    identity: Identity,
    roles: Sequence[str],
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
) -> None:
    if not set(roles) & set(identity.roles):
        raise HarnessRoleDenied(customer_id=customer_id, run_id=run_id)


def run_lock_key(customer_id: uuid.UUID, run_id: uuid.UUID) -> str:
    """Single lock key shared by Orchestrator.advance and PolicyGate."""
    return f"harness.policy:{customer_id}:{run_id}"


def acquire_run_advisory_lock(
    session: Session, *, customer_id: uuid.UUID, run_id: uuid.UUID
) -> None:
    """First lock in the unified order: advisory(run) before row FOR UPDATE."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": run_lock_key(customer_id, run_id)},
    )


def report_dedup_lock_key(customer_id: uuid.UUID, report_id: uuid.UUID) -> str:
    """Dedup lock shared by all runs of one customer and report."""
    return f"harness.dedup:{customer_id}:{report_id}"


def acquire_report_dedup_lock(
    session: Session, *, customer_id: uuid.UUID, report_id: uuid.UUID
) -> None:
    """Third lock in the order: run advisory -> run row -> report advisory."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": report_dedup_lock_key(customer_id, report_id)},
    )


def _json(payload: Mapping[str, Any]) -> str:
    return json.dumps(dict(payload), sort_keys=True, separators=(",", ":"))


def fetch_run_row(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> dict[str, Any] | None:
    row = session.execute(
        text(
            f"SELECT {_RUN_COLUMNS} FROM harness.authorized_run("
            ":run_id, :customer_ids)"
        ),
        {"run_id": run_id, "customer_ids": [customer_id]},
    ).mappings().first()
    return dict(row) if row is not None else None


def fetch_run_rows(
    session: Session,
    customer_id: uuid.UUID,
    *,
    limit: int = 20,
    offset: int = 0,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"SELECT {_RUN_SELECT_PREFIXED}, "
            "coalesce(ev.counted_stages, 0) AS counted_stages, "
            "coalesce(ev.counted_tool_calls, 0) AS counted_tool_calls, "
            "coalesce(ev.counted_tokens, 0) AS counted_tokens, "
            "coalesce(ev.counted_cost, 0) AS counted_cost "
            "FROM harness.authorized_runs(:customer_ids) r "
            "LEFT JOIN LATERAL ("
            " SELECT "
            " count(*) FILTER (WHERE e.event_type = 'GATE_RESULT')::int "
            "   AS counted_stages, "
            " count(*) FILTER (WHERE e.event_type = 'TOOL_DECISION' "
            "   AND e.payload->>'verdict' = 'ALLOW')::int AS counted_tool_calls, "
            " coalesce(sum(CASE WHEN e.event_type = 'TOOL_DECISION' "
            "   AND e.payload->>'verdict' = 'USAGE' "
            "   THEN coalesce((e.payload->>'tokens')::bigint, 0) ELSE 0 END), 0) "
            "   AS counted_tokens, "
            " coalesce(sum(CASE WHEN e.event_type = 'TOOL_DECISION' "
            "   AND e.payload->>'verdict' = 'USAGE' "
            "   THEN coalesce((e.payload->>'costEstimate')::double precision, 0) "
            "   ELSE 0 END), 0) AS counted_cost "
            " FROM harness.authorized_run_events(r.id, :customer_ids) e"
            ") ev ON TRUE "
            "WHERE r.customer_id = :customer_id "
            "ORDER BY r.created_at DESC, r.id LIMIT :limit OFFSET :offset"
        ),
        {
            "customer_ids": [customer_id],
            "customer_id": customer_id,
            "limit": limit,
            "offset": offset,
        },
    ).mappings()
    return [dict(row) for row in rows]


def fetch_events(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"SELECT {_EVENT_COLUMNS} FROM harness.authorized_run_events("
            ":run_id, :customer_ids)"
        ),
        {"run_id": run_id, "customer_ids": [customer_id]},
    ).mappings()
    return [dict(row) for row in rows]


def fetch_artifacts(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"SELECT {_ARTIFACT_COLUMNS} FROM harness.authorized_artifacts("
            ":run_id, :customer_ids)"
        ),
        {"run_id": run_id, "customer_ids": [customer_id]},
    ).mappings()
    return [dict(row) for row in rows]


def fetch_gate_results(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"SELECT {_GATE_COLUMNS} FROM harness.authorized_gate_results("
            ":run_id, :customer_ids)"
        ),
        {"run_id": run_id, "customer_ids": [customer_id]},
    ).mappings()
    return [dict(row) for row in rows]


def _budget_spent_with_counts(
    row: Mapping[str, Any],
    counted_stages: int,
    counted_tool_calls: int,
    counted_tokens: int = 0,
    counted_cost: float = 0.0,
) -> BudgetSpent:
    stored = row.get("budget_spent") or {}
    if not isinstance(stored, Mapping):
        stored = {}
    return BudgetSpent(
        maxTokens=max(int(stored.get("maxTokens", 0)), counted_tokens, 0),
        maxCost=max(float(stored.get("maxCost", 0.0)), counted_cost, 0.0),
        maxToolCalls=max(int(stored.get("maxToolCalls", 0)), counted_tool_calls),
        maxStages=max(int(stored.get("maxStages", 0)), counted_stages),
    )


def compute_budget_spent(
    row: Mapping[str, Any], events: Sequence[Mapping[str, Any]]
) -> BudgetSpent:
    counted_tool_calls = 0
    counted_tokens = 0
    counted_cost = 0.0
    for event in events:
        if event.get("event_type") != "TOOL_DECISION":
            continue
        payload = event.get("payload")
        if not isinstance(payload, Mapping):
            continue
        verdict = payload.get("verdict")
        if verdict == "ALLOW":
            counted_tool_calls += 1
        elif verdict == "USAGE":
            raw_tokens = payload.get("tokens", 0)
            raw_cost = payload.get("costEstimate", 0.0)
            if isinstance(raw_tokens, int):
                counted_tokens += max(raw_tokens, 0)
            if isinstance(raw_cost, (int, float)):
                counted_cost += max(float(raw_cost), 0.0)
    counted_stages = sum(
        1 for event in events if event.get("event_type") == "GATE_RESULT"
    )
    return _budget_spent_with_counts(
        row, counted_stages, counted_tool_calls, counted_tokens, counted_cost
    )


def _run_view(
    row: Mapping[str, Any], spent: BudgetSpent
) -> RunView:
    return RunView(
        id=row["id"],
        customerId=row["customer_id"],
        triggerKind=row["trigger_kind"],
        triggerRef=TriggerRef.model_validate(row["trigger_ref"]),
        requestedBy=row["requested_by"],
        status=row["status"],
        currentStage=row["current_stage"],
        revisionId=row["revision_id"],
        idempotencyKey=str(row["idempotency_key"]),
        budgetLimits=BudgetSpec.model_validate(row["budget"]),
        budgetSpent=spent,
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


def run_view_from(row: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> RunView:
    return _run_view(row, compute_budget_spent(row, events))


def run_view_from_list_row(row: Mapping[str, Any]) -> RunView:
    return _run_view(
        row,
        _budget_spent_with_counts(
            row,
            int(row.get("counted_stages", 0)),
            int(row.get("counted_tool_calls", 0)),
            int(row.get("counted_tokens", 0)),
            float(row.get("counted_cost", 0.0)),
        ),
    )


def event_view(row: Mapping[str, Any]) -> RunEventView:
    return RunEventView(
        id=row["id"],
        customerId=row["customer_id"],
        runId=row["run_id"],
        seq=row["seq"],
        stage=row["stage"],
        eventType=row["event_type"],
        artifactId=row["artifact_id"],
        actorId=row["actor_id"],
        actorKind=row["actor_kind"],
        payload=dict(row["payload"] or {}),
        occurredAt=row["occurred_at"],
    )


def artifact_view(row: Mapping[str, Any]) -> ArtifactView:
    return ArtifactView(
        id=row["id"],
        revisionId=row["revision_id"],
        customerId=row["customer_id"],
        runId=row["run_id"],
        stage=row["stage"],
        artifactType=row["artifact_type"],
        schemaVersion=row["schema_version"],
        parentArtifactId=row["parent_artifact_id"],
        body=dict(row["body"] or {}),
        digest=str(row["digest"]),
        reportId=row["report_id"],
        reportRevisionId=row["report_revision_id"],
        reportDigest=row["report_digest"],
        profileRevisionId=row["profile_revision_id"],
        inventoryRevisionId=row["inventory_revision_id"],
        status=row["status"],
        createdBy=row["created_by"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
    )


def gate_result_view(row: Mapping[str, Any]) -> GateResultView:
    return GateResultView(
        id=row["id"],
        customerId=row["customer_id"],
        runId=row["run_id"],
        artifactId=row["artifact_id"],
        gate=row["gate"],
        outcome=row["outcome"],
        reasonCode=row["reason_code"],
        details=dict(row["details"] or {}),
        decidedBy=row["decided_by"],
        decidedAt=row["decided_at"],
    )


def create_run(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    request: RunCreateRequest,
) -> CreateRunOut:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, START_ROLES, customer_id=customer_id)
    trigger_ref = request.triggerRef.present()
    budget = request.budgetLimits.model_dump(mode="json")
    assert_safe_value(trigger_ref)
    assert_safe_value(budget)
    key = derive_idempotency_key(
        customer_id, request.triggerKind, trigger_digest(request.triggerRef)
    )
    candidate_run_id = uuid.uuid4()
    try:
        with session.begin_nested():
            row = session.execute(
                text(
                    "SELECT r.run_id, r.created FROM harness.create_run("
                    ":id, :customer, :kind, CAST(:ref AS jsonb), :requested_by, "
                    ":key, CAST(:budget AS jsonb)) r"
                ),
                {
                    "id": candidate_run_id,
                    "customer": customer_id,
                    "kind": request.triggerKind,
                    "ref": _json(trigger_ref),
                    "requested_by": identity.user_id,
                    "key": key,
                    "budget": _json(budget),
                },
            ).mappings().one()
    except DBAPIError as exc:
        state = sqlstate(exc)
        if state == "42501":
            raise HarnessTenantDenied(customer_id) from exc
        if state == "23514":
            raise ValidationError("run request failed validation") from exc
        raise
    run_id = uuid.UUID(str(row["run_id"]))
    created = bool(row["created"])
    run_row = fetch_run_row(session, customer_id, run_id)
    if run_row is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    events = fetch_events(session, customer_id, run_id)
    return CreateRunOut(run=run_view_from(run_row, events), created=created)


def get_run(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
) -> RunView:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, READ_ROLES, customer_id=customer_id, run_id=run_id)
    row = fetch_run_row(session, customer_id, run_id)
    if row is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    events = fetch_events(session, customer_id, run_id)
    return run_view_from(row, events)


def list_runs(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    limit: int = 20,
    offset: int = 0,
) -> list[RunView]:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, READ_ROLES, customer_id=customer_id)
    rows = fetch_run_rows(session, customer_id, limit=limit, offset=offset)
    return [run_view_from_list_row(row) for row in rows]


def cancel_run(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    reason_code: str | None,
) -> RunView:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, START_ROLES, customer_id=customer_id, run_id=run_id)
    row = fetch_run_row(session, customer_id, run_id)
    if row is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    if row["status"] in ("COMPLETED", "CANCELLED", "FAILED", "NO_GO"):
        raise HarnessAdvanceBlocked(
            "RUN_TERMINAL",
            customer_id=customer_id,
            run_id=run_id,
            audit_action="HARNESS_CANCEL_BLOCKED",
        )
    try:
        with session.begin_nested():
            session.execute(
                text("SELECT harness.cancel_run(:customer, :run, :actor, :reason)"),
                {
                    "customer": customer_id,
                    "run": run_id,
                    "actor": identity.user_id,
                    "reason": reason_code,
                },
            ).scalar_one()
    except DBAPIError as exc:
        state = sqlstate(exc)
        if state == "23514":
            raise HarnessAdvanceBlocked(
                "RUN_TERMINAL",
                customer_id=customer_id,
                run_id=run_id,
                audit_action="HARNESS_CANCEL_BLOCKED",
            ) from exc
        if state == "42501":
            raise HarnessAdvanceBlocked(
                "CANCEL_DENIED",
                customer_id=customer_id,
                run_id=run_id,
                audit_action="HARNESS_CANCEL_BLOCKED",
            ) from exc
        raise
    updated = fetch_run_row(session, customer_id, run_id)
    if updated is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    events = fetch_events(session, customer_id, run_id)
    return run_view_from(updated, events)


def timeline_for_run(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
) -> RunTimelineView:
    apply_identity_scope(session, identity)
    require_tenant(identity, customer_id)
    require_role(identity, READ_ROLES, customer_id=customer_id, run_id=run_id)
    row = fetch_run_row(session, customer_id, run_id)
    if row is None:
        raise HarnessRunNotFound(customer_id=customer_id, run_id=run_id)
    events = fetch_events(session, customer_id, run_id)
    artifacts = fetch_artifacts(session, customer_id, run_id)
    gates = fetch_gate_results(session, customer_id, run_id)
    return RunTimelineView(
        run=run_view_from(row, events),
        events=tuple(event_view(event) for event in events),
        artifacts=tuple(artifact_view(artifact) for artifact in artifacts),
        gateResults=tuple(gate_result_view(gate) for gate in gates),
    )


__all__ = [
    "READ_ROLES",
    "START_ROLES",
    "CreateRunOut",
    "acquire_report_dedup_lock",
    "acquire_run_advisory_lock",
    "artifact_view",
    "cancel_run",
    "compute_budget_spent",
    "create_run",
    "derive_idempotency_key",
    "event_view",
    "fetch_artifacts",
    "fetch_events",
    "fetch_gate_results",
    "fetch_run_row",
    "fetch_run_rows",
    "gate_result_view",
    "get_run",
    "list_runs",
    "report_dedup_lock_key",
    "require_role",
    "require_tenant",
    "run_lock_key",
    "run_view_from",
    "run_view_from_list_row",
    "timeline_for_run",
]
