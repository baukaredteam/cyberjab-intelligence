"""Egress and budget audit for the in-contour LLM gateway (M15-03).

The gateway never records a prompt, a completion or a key value: a
``multiagent.model_calls`` row is a digest, four counters, the analyst's
``vault://`` reference and an opaque mask, and nothing else. Refusals that
happen before an endpoint is chosen (a cloud alias with report context, a
missing analyst key) and a budget stop are written as ``governance.audit_events``
instead, because ``model_calls`` requires a pinned endpoint and a valid key
reference (OQ-15: a budget stop makes no call row).

The sink is a port: the domain logic is unit-tested with the in-memory sink,
and ``SqlMultiAgentAuditSink`` is the database adapter used at runtime.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.audit.service import record as record_audit
from app.modules.multiagent.contracts import DIGEST_PATTERN, ProviderAlias

ModelCallStatus = Literal["OK", "DENIED", "FAILED", "KILLED"]
EventStatus = Literal["OK", "DENIED", "FAILED", "KILLED", "BUDGET_STOPPED"]

KEY_MASK: Final[str] = "************"
ZERO_DIGEST: Final[str] = "0" * 64
MAX_REQUEST_BYTES: Final[int] = 262144
MAX_ENDPOINT_REF_LENGTH: Final[int] = 256
MAX_REF_LENGTH: Final[int] = 256
MAX_ACTION_LENGTH: Final[int] = 80

CALL_OBJECT_TYPE: Final[str] = "multiagent_model_call"
SKILL_OBJECT_TYPE: Final[str] = "agent_skill"

ACTION_DENIED: Final[str] = "MULTIAGENT_MODEL_CALL_DENIED"
ACTION_BUDGET_STOPPED: Final[str] = "MULTIAGENT_LLM_BUDGET_STOPPED"
ACTION_SKILL_CONTEXT: Final[str] = "MULTIAGENT_SKILL_CONTEXT_LOADED"

# The bounded reason vocabulary a refusal or a failure records. M15-03a adds the
# live-endpoint codes so an ops reader can tell a live request with no pinned
# endpoint apart from a request made with the live flag off.
REASON_ENDPOINT_NOT_CONFIGURED: Final[str] = "ENDPOINT_NOT_CONFIGURED"
REASON_ENDPOINT_DENIED: Final[str] = "ENDPOINT_DENIED"
REASON_LIVE_ENDPOINT_MISSING: Final[str] = "LIVE_ENDPOINT_MISSING"
REASON_TRANSPORT: Final[str] = "TRANSPORT"
REASON_PROVIDER_STATUS: Final[str] = "PROVIDER_STATUS"


class ModelCallAuditOut(BaseModel):
    """One ``multiagent.model_calls`` row: digest, counters, ref and mask only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    customerId: uuid.UUID
    analystId: uuid.UUID
    candidateRunId: uuid.UUID
    workerTaskId: uuid.UUID | None = None
    providerAlias: ProviderAlias
    endpointRef: str = Field(min_length=1, max_length=MAX_ENDPOINT_REF_LENGTH)
    promptDigest: str = Field(pattern=DIGEST_PATTERN)
    requestBytes: int = Field(ge=0, le=MAX_REQUEST_BYTES)
    responseDigest: str | None = Field(default=None, pattern=DIGEST_PATTERN)
    promptTokens: int = Field(ge=0)
    completionTokens: int = Field(ge=0)
    costEstimate: float = Field(ge=0)
    status: ModelCallStatus
    attempts: int = Field(ge=0)
    apiKeyRef: str = Field(min_length=1, max_length=MAX_REF_LENGTH)
    keyMask: str = Field(default=KEY_MASK, min_length=1, max_length=12)
    createdAt: datetime

    @field_validator("keyMask")
    @classmethod
    def _opaque_mask_only(cls, value: str) -> str:
        if value != KEY_MASK:
            raise ValueError("keyMask must be the opaque mask")
        return value


class ModelCallEvent(BaseModel):
    """A governance event for a refusal or a budget stop; no call row exists."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    customerId: uuid.UUID
    action: str = Field(min_length=1, max_length=MAX_ACTION_LENGTH)
    status: EventStatus
    reasonCode: str = Field(min_length=1, max_length=128)
    providerAlias: ProviderAlias
    promptDigest: str = Field(pattern=DIGEST_PATTERN)
    requestBytes: int = Field(ge=0, le=MAX_REQUEST_BYTES)
    createdAt: datetime

    def audit_payload(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reasonCode": self.reasonCode,
            "providerAlias": self.providerAlias,
            "promptDigest": self.promptDigest,
            "requestBytes": self.requestBytes,
        }


class MultiAgentAuditSink(Protocol):
    """The audit port: one call row, one governance event, one skill digest."""

    def append_call(self, entry: ModelCallAuditOut) -> None: ...

    def append_event(self, event: ModelCallEvent) -> None: ...

    def record_skill(
        self,
        *,
        customer_id: uuid.UUID,
        skill_id: uuid.UUID,
        version: int,
        digest: str,
    ) -> None: ...


class InMemoryMultiAgentAuditSink:
    """Test sink; production wiring appends through the SQL adapter."""

    def __init__(self) -> None:
        self.calls: list[ModelCallAuditOut] = []
        self.events: list[ModelCallEvent] = []
        self.skills: list[dict[str, Any]] = []

    def append_call(self, entry: ModelCallAuditOut) -> None:
        self.calls.append(entry)

    def append_event(self, event: ModelCallEvent) -> None:
        self.events.append(event)

    def record_skill(
        self,
        *,
        customer_id: uuid.UUID,
        skill_id: uuid.UUID,
        version: int,
        digest: str,
    ) -> None:
        self.skills.append(
            {
                "customerId": str(customer_id),
                "skillId": str(skill_id),
                "version": version,
                "digest": digest,
            }
        )


class SqlMultiAgentAuditSink:
    """Append the call row and the governance event inside the caller's transaction."""

    def __init__(self, session: Session, *, actor_id: uuid.UUID) -> None:
        self.session = session
        self.actor_id = actor_id

    def append_call(self, entry: ModelCallAuditOut) -> None:
        self.session.execute(
            text(
                "INSERT INTO multiagent.model_calls ("
                "id, customer_id, analyst_id, candidate_run_id, worker_task_id, "
                "provider_alias, endpoint_ref, prompt_digest, request_bytes, "
                "response_digest, prompt_tokens, completion_tokens, cost_estimate, "
                "status, attempts, api_key_ref, key_mask, created_at) VALUES ("
                "CAST(:id AS uuid), CAST(:customer_id AS uuid), "
                "CAST(:analyst_id AS uuid), CAST(:candidate_run_id AS uuid), "
                "CAST(:worker_task_id AS uuid), :provider_alias, :endpoint_ref, "
                ":prompt_digest, :request_bytes, :response_digest, :prompt_tokens, "
                ":completion_tokens, :cost_estimate, :status, :attempts, "
                ":api_key_ref, :key_mask, :created_at)"
            ),
            {
                "id": entry.id,
                "customer_id": entry.customerId,
                "analyst_id": entry.analystId,
                "candidate_run_id": entry.candidateRunId,
                "worker_task_id": entry.workerTaskId,
                "provider_alias": entry.providerAlias,
                "endpoint_ref": entry.endpointRef,
                "prompt_digest": entry.promptDigest,
                "request_bytes": entry.requestBytes,
                "response_digest": entry.responseDigest,
                "prompt_tokens": entry.promptTokens,
                "completion_tokens": entry.completionTokens,
                "cost_estimate": entry.costEstimate,
                "status": entry.status,
                "attempts": entry.attempts,
                "api_key_ref": entry.apiKeyRef,
                "key_mask": entry.keyMask,
                "created_at": entry.createdAt,
            },
        )

    def append_event(self, event: ModelCallEvent) -> None:
        record_audit(
            self.session,
            actor_id=self.actor_id,
            action=event.action,
            object_type=CALL_OBJECT_TYPE,
            object_id=event.id,
            customer_id=event.customerId,
            payload=event.audit_payload(),
        )

    def record_skill(
        self,
        *,
        customer_id: uuid.UUID,
        skill_id: uuid.UUID,
        version: int,
        digest: str,
    ) -> None:
        record_audit(
            self.session,
            actor_id=self.actor_id,
            action=ACTION_SKILL_CONTEXT,
            object_type=SKILL_OBJECT_TYPE,
            object_id=skill_id,
            customer_id=customer_id,
            payload={
                "skillId": str(skill_id),
                "version": version,
                "digest": digest,
            },
        )


__all__ = [
    "ACTION_BUDGET_STOPPED",
    "ACTION_DENIED",
    "ACTION_SKILL_CONTEXT",
    "CALL_OBJECT_TYPE",
    "KEY_MASK",
    "MAX_ENDPOINT_REF_LENGTH",
    "MAX_REF_LENGTH",
    "MAX_REQUEST_BYTES",
    "REASON_ENDPOINT_DENIED",
    "REASON_ENDPOINT_NOT_CONFIGURED",
    "REASON_LIVE_ENDPOINT_MISSING",
    "REASON_PROVIDER_STATUS",
    "REASON_TRANSPORT",
    "SKILL_OBJECT_TYPE",
    "ZERO_DIGEST",
    "EventStatus",
    "InMemoryMultiAgentAuditSink",
    "ModelCallAuditOut",
    "ModelCallEvent",
    "ModelCallStatus",
    "MultiAgentAuditSink",
    "SqlMultiAgentAuditSink",
]
