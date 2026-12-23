"""Policy gate for harness tools: fail-closed, default-deny, kill-switch.

`authorize` derives run status, budget and spend from the tenant-scoped
projections and never trusts caller-supplied state. Every decision is recorded
as a `TOOL_DECISION` run event when the run is active and mirrored into
`governance.audit_events` with `correlation_id = run_id`. Payloads carry only
allowlisted metadata and a validated `argDigest` (64 hex SHA-256), never raw
arguments or secrets.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import ForbiddenError
from app.integrations.model_port.cloud_model_config import kill_switch_enabled
from app.modules.agents.guardrails import require_tool
from app.modules.harness.contracts import (
    BudgetSpec,
    BudgetSpent,
    assert_safe_value,
    sqlstate,
)
from app.modules.harness.run_service import compute_budget_spent, fetch_events

ToolClass = Literal["READ", "GENERATE", "PROPOSE", "HUMAN_ONLY", "EXTERNAL_EXECUTE"]
Verdict = Literal["ALLOW", "DENY", "STOP"]

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_TERMINAL = frozenset({"COMPLETED", "CANCELLED", "FAILED", "NO_GO"})
_ACTIVE = frozenset({"RUNNING", "WAITING_HUMAN"})
_ACTOR_KINDS = frozenset({"USER", "AGENT", "SYSTEM"})
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

ROLE_TOOLS_V1: dict[str, frozenset[str]] = {
    "ORCHESTRATOR": frozenset({"read_artifact"}),
    "INTEL": frozenset(
        {
            "read_authorized_report",
            "read_report_queries",
            "propose_admiralty",
            "propose_intel_brief",
        }
    ),
    "HYPOTHESIS": frozenset(
        {
            "read_profile",
            "read_inventory",
            "read_relevance",
            "read_few_shot",
            "read_artifact",
            "propose_hypothesis",
            "complete_hypothesis",
        }
    ),
    "HUNT_PLANNER": frozenset(
        {"read_inventory", "read_technique_requirements", "propose_hunt_plan"}
    ),
    "QUERY_BUILDER": frozenset(
        {
            "read_inventory_fields",
            "read_sigma_attachments",
            "read_report_queries",
            "propose_field_mapping",
            "static_check_aql",
        }
    ),
    "VALIDATOR": frozenset(
        {"read_artifact", "compute_verdict", "record_outcome_draft"}
    ),
    "REPORTER": frozenset(
        {"read_accepted_artifacts", "propose_report_draft", "propose_memory_record"}
    ),
}

TOOL_CLASSES_V1: dict[str, ToolClass] = {
    "read_profile": "READ",
    "read_inventory": "READ",
    "read_relevance": "READ",
    "read_few_shot": "READ",
    "read_artifact": "READ",
    "read_authorized_report": "READ",
    "read_report_queries": "READ",
    "read_inventory_fields": "READ",
    "read_sigma_attachments": "READ",
    "read_technique_requirements": "READ",
    "read_accepted_artifacts": "READ",
    "complete_hypothesis": "GENERATE",
    "propose_field_mapping": "GENERATE",
    "propose_admiralty": "PROPOSE",
    "propose_intel_brief": "PROPOSE",
    "propose_hypothesis": "PROPOSE",
    "propose_hunt_plan": "PROPOSE",
    "static_check_aql": "PROPOSE",
    "compute_verdict": "PROPOSE",
    "record_outcome_draft": "PROPOSE",
    "propose_report_draft": "PROPOSE",
    "propose_memory_record": "PROPOSE",
    "accept_hypothesis": "HUMAN_ONLY",
    "reject_hypothesis": "HUMAN_ONLY",
    "request_changes": "HUMAN_ONLY",
    "memory.accept": "HUMAN_ONLY",
    "publish_report": "HUMAN_ONLY",
    "deliver_report": "HUMAN_ONLY",
    "approve": "HUMAN_ONLY",
    "reject": "HUMAN_ONLY",
    "siem.execute_query": "EXTERNAL_EXECUTE",
}

HUMAN_ONLY_TOOLS_V1: frozenset[str] = frozenset(
    name for name, kind in TOOL_CLASSES_V1.items() if kind == "HUMAN_ONLY"
)
EXTERNAL_EXECUTE_TOOLS_V1: frozenset[str] = frozenset(
    name for name, kind in TOOL_CLASSES_V1.items() if kind == "EXTERNAL_EXECUTE"
)

ALLOWED_CLIENTS_V1: frozenset[str] = frozenset(
    {
        "harness.orchestrator",
        "harness.intel",
        "harness.hypothesis",
        "harness.hunt_planner",
        "harness.query_builder",
        "harness.validator",
        "harness.reporter",
    }
)


def kill_switch_active(env: Mapping[str, str] | None = None) -> bool:
    """Read the harness and existing model-egress kill-switches fresh on every call."""
    source = os.environ if env is None else env
    if source.get("HARNESS_KILL_SWITCH", "").strip().lower() in _TRUTHY:
        return True
    return kill_switch_enabled(source)


def digest_tool_arguments(arguments: object) -> str:
    """SHA-256 over canonical JSON; the only form accepted in audit payloads."""
    try:
        canonical = json.dumps(
            arguments,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("tool arguments must be canonical JSON values") from exc
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ToolRequest:
    customer_id: uuid.UUID
    run_id: uuid.UUID
    role: str
    client: str
    tool: str
    actor_id: uuid.UUID | None = None
    actor_kind: str = "AGENT"
    arg_digest: str | None = None
    stage: str | None = None


@dataclass(frozen=True)
class PolicyDecision:
    verdict: Verdict
    reason_code: str
    tool: str
    tool_class: str
    run_id: uuid.UUID
    customer_id: uuid.UUID
    event_id: uuid.UUID | None = None
    audit_id: uuid.UUID | None = None


def _safe_payload(
    request: ToolRequest, *, verdict: str, reason: str, class_name: str
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "verdict": verdict,
        "reasonCode": reason,
        "toolClass": class_name,
    }
    if request.tool in TOOL_CLASSES_V1:
        payload["tool"] = request.tool
    if request.role in ROLE_TOOLS_V1:
        payload["role"] = request.role
    if request.client in ALLOWED_CLIENTS_V1:
        payload["client"] = request.client
    if request.actor_kind in _ACTOR_KINDS:
        payload["actorKind"] = request.actor_kind
    if request.arg_digest is not None and _HEX64.fullmatch(request.arg_digest):
        payload["argDigest"] = request.arg_digest
    assert_safe_value(payload)
    return payload


class PolicyGate:
    """Deterministic tool authorization; `authorize` requires a session."""

    def __init__(
        self, session: Session | None = None, *, env: Mapping[str, str] | None = None
    ) -> None:
        self.session = session
        self._env = env

    def _env_source(self) -> Mapping[str, str]:
        return os.environ if self._env is None else self._env

    def _decide(
        self,
        request: ToolRequest,
        *,
        allowed_customer_ids: Sequence[uuid.UUID] | None,
        budget: BudgetSpec | None,
        spent: BudgetSpent | None,
        run_customer_id: uuid.UUID | None,
        run_status: str | None,
    ) -> tuple[Verdict, str, str, bool]:
        """Return (verdict, reason_code, tool_class, tenant_ok)."""
        tool_class: ToolClass | None = TOOL_CLASSES_V1.get(request.tool)
        class_name: str = tool_class if tool_class is not None else "UNKNOWN"
        allowed = frozenset(allowed_customer_ids or ())
        tenant_ok = (
            bool(allowed)
            and request.customer_id in allowed
            and run_customer_id == request.customer_id
        )
        if (
            not allowed
            or budget is None
            or spent is None
            or run_customer_id is None
            or run_status is None
        ):
            return "DENY", "INCOMPLETE_CONTEXT", class_name, tenant_ok
        if kill_switch_active(self._env_source()):
            return "DENY", "KILL_SWITCH", class_name, tenant_ok
        if run_status in _TERMINAL:
            return "DENY", "RUN_TERMINAL", class_name, tenant_ok
        if run_status not in _ACTIVE:
            return "DENY", "RUN_STATE_INVALID", class_name, tenant_ok
        if request.actor_kind not in _ACTOR_KINDS:
            return "DENY", "UNKNOWN_ACTOR_KIND", class_name, tenant_ok
        if tool_class is None:
            return "DENY", "UNKNOWN_TOOL", class_name, tenant_ok
        if tool_class == "HUMAN_ONLY":
            return "DENY", "HUMAN_ONLY_TOOL", class_name, tenant_ok
        if tool_class == "EXTERNAL_EXECUTE":
            return "DENY", "EXTERNAL_EXECUTE_DENIED", class_name, tenant_ok
        if request.role not in ROLE_TOOLS_V1:
            return "DENY", "UNKNOWN_ROLE", class_name, tenant_ok
        if request.client not in ALLOWED_CLIENTS_V1:
            return "DENY", "UNKNOWN_CLIENT", class_name, tenant_ok
        if not tenant_ok:
            return "DENY", "TENANT_SCOPE", class_name, tenant_ok
        try:
            require_tool(tuple(ROLE_TOOLS_V1[request.role]), request.tool)
        except ForbiddenError:
            return "DENY", "TOOL_OUTSIDE_ROLE", class_name, tenant_ok
        if request.arg_digest is not None and not _HEX64.fullmatch(request.arg_digest):
            return "DENY", "INVALID_ARG_DIGEST", class_name, tenant_ok
        if spent.maxToolCalls >= budget.maxToolCalls:
            return "STOP", "budget_stopped", class_name, tenant_ok
        if tool_class == "GENERATE" and (
            spent.maxTokens >= budget.maxTokens
            or spent.maxCost >= budget.maxCost
        ):
            return "STOP", "budget_stopped", class_name, tenant_ok
        return "ALLOW", "ALLOWED", class_name, tenant_ok

    def evaluate(
        self,
        request: ToolRequest,
        *,
        allowed_customer_ids: Sequence[uuid.UUID],
        budget: BudgetSpec | None,
        spent: BudgetSpent | None,
        run_customer_id: uuid.UUID | None,
        run_status: str | None,
    ) -> PolicyDecision:
        verdict, reason, class_name, _ = self._decide(
            request,
            allowed_customer_ids=allowed_customer_ids,
            budget=budget,
            spent=spent,
            run_customer_id=run_customer_id,
            run_status=run_status,
        )
        return PolicyDecision(
            verdict=verdict,
            reason_code=reason,
            tool=request.tool,
            tool_class=class_name,
            run_id=request.run_id,
            customer_id=request.customer_id,
        )

    def _record(
        self,
        request: ToolRequest,
        *,
        verdict: Verdict,
        reason: str,
        class_name: str,
        tenant_ok: bool,
        run_exists: bool,
        run_status: str | None,
    ) -> PolicyDecision:
        session = self.session
        if session is None:
            raise RuntimeError("PolicyGate.authorize requires a database session")
        can_emit_event = (
            run_exists
            and tenant_ok
            and run_status in _ACTIVE
            and request.actor_kind in _ACTOR_KINDS
        )
        event_id: uuid.UUID | None = None
        if can_emit_event:
            payload = _safe_payload(
                request, verdict=verdict, reason=reason, class_name=class_name
            )
            try:
                with session.begin_nested():
                    seq = int(
                        session.execute(
                            text("SELECT harness.next_run_event_seq(:c, :r)"),
                            {"c": request.customer_id, "r": request.run_id},
                        ).scalar_one()
                    )
                    returned = session.execute(
                        text(
                            "SELECT harness.append_run_event("
                            ":id, :c, :r, :seq, 'POLICY', 'TOOL_DECISION', "
                            "NULL, :actor, :actor_kind, CAST(:payload AS jsonb))"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "c": request.customer_id,
                            "r": request.run_id,
                            "seq": seq,
                            "actor": request.actor_id,
                            "actor_kind": request.actor_kind,
                            "payload": _json(payload),
                        },
                    ).scalar_one()
                    event_id = uuid.UUID(str(returned))
            except DBAPIError as exc:
                state = sqlstate(exc)
                if state == "23514":
                    verdict, reason = "DENY", "RUN_TERMINAL"
                elif state == "42501":
                    verdict, reason, tenant_ok = "DENY", "TENANT_SCOPE", False
                else:
                    raise
        payload = _safe_payload(
            request, verdict=verdict, reason=reason, class_name=class_name
        )
        audit_id = uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "attempted_customer_id, correlation_id, payload) VALUES "
                "(:id, :actor, 'HARNESS_TOOL_DECISION', 'harness_run', :object_id, "
                ":customer_id, :attempted, :corr, CAST(:payload AS jsonb))"
            ),
            {
                "id": audit_id,
                "actor": request.actor_id,
                "object_id": request.run_id,
                "customer_id": request.customer_id if tenant_ok else None,
                "attempted": None if tenant_ok else request.customer_id,
                "corr": str(request.run_id),
                "payload": _json(payload),
            },
        )
        return PolicyDecision(
            verdict=verdict,
            reason_code=reason,
            tool=request.tool,
            tool_class=class_name,
            run_id=request.run_id,
            customer_id=request.customer_id,
            event_id=event_id,
            audit_id=audit_id,
        )

    def authorize(
        self,
        request: ToolRequest,
        *,
        allowed_customer_ids: Sequence[uuid.UUID],
    ) -> PolicyDecision:
        if self.session is None:
            raise RuntimeError("PolicyGate.authorize requires a database session")
        tool_class = TOOL_CLASSES_V1.get(request.tool)
        class_name: str = tool_class if tool_class is not None else "UNKNOWN"
        allowed = frozenset(allowed_customer_ids)
        in_scope = False
        if allowed and request.customer_id in allowed:
            in_scope = bool(
                self.session.execute(
                    text("SELECT :cid = ANY(app.current_customer_ids())"),
                    {"cid": request.customer_id},
                ).scalar_one()
            )
        if not in_scope:
            return self._record(
                request,
                verdict="DENY",
                reason="TENANT_SCOPE",
                class_name=class_name,
                tenant_ok=False,
                run_exists=False,
                run_status=None,
            )
        self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"harness.policy:{request.customer_id}:{request.run_id}"},
        )
        row = self.session.execute(
            text(
                "SELECT id, customer_id, status, revision_id, budget, budget_spent "
                "FROM harness.authorized_run(:run_id, :customer_ids)"
            ),
            {"run_id": request.run_id, "customer_ids": [request.customer_id]},
        ).mappings().first()
        if row is None:
            return self._record(
                request,
                verdict="DENY",
                reason="RUN_NOT_FOUND",
                class_name=class_name,
                tenant_ok=True,
                run_exists=False,
                run_status=None,
            )
        run_row = dict(row)
        run_customer_id = run_row["customer_id"]
        run_status = str(run_row["status"])
        events = fetch_events(self.session, request.customer_id, request.run_id)
        budget = BudgetSpec.model_validate(run_row["budget"])
        spent = compute_budget_spent(run_row, events)
        verdict, reason, class_name, tenant_ok = self._decide(
            request,
            allowed_customer_ids=allowed_customer_ids,
            budget=budget,
            spent=spent,
            run_customer_id=run_customer_id,
            run_status=run_status,
        )
        if run_customer_id != request.customer_id:
            tenant_ok = False
        return self._record(
            request,
            verdict=verdict,
            reason=reason,
            class_name=class_name,
            tenant_ok=tenant_ok,
            run_exists=True,
            run_status=run_status,
        )


def _json(payload: Mapping[str, Any]) -> str:
    return json.dumps(dict(payload), sort_keys=True, separators=(",", ":"))


__all__ = [
    "ALLOWED_CLIENTS_V1",
    "EXTERNAL_EXECUTE_TOOLS_V1",
    "HUMAN_ONLY_TOOLS_V1",
    "ROLE_TOOLS_V1",
    "TOOL_CLASSES_V1",
    "PolicyDecision",
    "PolicyGate",
    "ToolClass",
    "ToolRequest",
    "digest_tool_arguments",
    "kill_switch_active",
]
