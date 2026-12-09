"""M8-A egress service: policy reads, query preview, audit and the gated run.

The runtime role never SELECTs an ``intel`` table. Status, preview and audit go
through the SECURITY DEFINER projections created by ``0040``; the gated run
writes one append-only audit row per attempt. No transport is created, and no
secret is read, until both flags are true and the kill-switch is off.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError, ValidationError
from app.core.policy import require_customer_access
from app.integrations.mcp_source.config import (
    McpConfigError,
    validate_auth_mode,
    validate_auth_secret_ref,
    validate_tool_allowlist,
)
from app.integrations.mcp_source.egress_policy import (
    EgressDisabledError,
    EgressPolicy,
    EgressPolicyError,
    EgressQueryWire,
    canonical_query_digest,
    canonical_terms,
    destination_host,
    select_tool,
    validate_destination_allowlist,
)
from app.modules.intel.feed_ingestion import scope_key

MAX_PAGE = 200
TLP_DECISION = "UNKNOWN"
_KILL_SWITCH_VALUES = frozenset({"1", "true", "yes", "on"})


def kill_switch_active(explicit: bool = False) -> bool:
    """The owner kill-switch: an explicit flag or EGRESS_KILL_SWITCH=true."""
    if explicit:
        return True
    return (
        os.environ.get("EGRESS_KILL_SWITCH", "").strip().lower()
        in _KILL_SWITCH_VALUES
    )


class EgressTransport(Protocol):
    """The only contact point for one live attempt; M8-B implements it."""

    def connect(self) -> None: ...

    def call_tool(self, wire: EgressQueryWire) -> Mapping[str, object]: ...


TransportFactory = Callable[[], EgressTransport]


class EgressPolicyIn(BaseModel):
    """Server-side egress policy; the client cannot supply a secret or address."""

    model_config = ConfigDict(extra="forbid")

    sourceId: uuid.UUID
    enabled: bool = False
    egressEnabled: bool = False
    destinationAllowlist: list[str] = Field(default_factory=list)
    queryProfileRef: str = Field(default="", max_length=200)
    tool: str = Field(min_length=1, max_length=64)
    maxAttempts: int = Field(default=1, ge=1, le=5)
    timeoutMs: int = Field(default=5000, ge=100, le=30000)
    ratePerMinute: int = Field(default=6, ge=1, le=600)
    maxConcurrency: int = Field(default=1, ge=1, le=8)
    authMode: Literal["cimd_oauth", "token_header"]
    authSecretRef: str = Field(min_length=1, max_length=300)

    @field_validator("destinationAllowlist")
    @classmethod
    def _allowlist(cls, value: list[str]) -> list[str]:
        try:
            return list(validate_destination_allowlist(value))
        except EgressPolicyError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("authMode")
    @classmethod
    def _auth_mode(cls, value: str) -> str:
        try:
            return validate_auth_mode(value)
        except McpConfigError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("authSecretRef")
    @classmethod
    def _secret_ref(cls, value: str) -> str:
        try:
            return validate_auth_secret_ref(value)
        except McpConfigError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("tool")
    @classmethod
    def _tool(cls, value: str) -> str:
        try:
            return validate_tool_allowlist([value])[0]
        except McpConfigError as exc:
            raise ValueError(str(exc)) from exc


class EgressPolicyOut(EgressPolicyIn):
    id: uuid.UUID
    customerId: uuid.UUID
    status: Literal["ACTIVE", "PAUSED"]


class QueryPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    terms: list[str] = Field(min_length=1, max_length=64)


class QueryPreviewOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queryDigest: str
    wire: EgressQueryWire
    redactedTerms: list[str]


class EgressAuditOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    sourceId: uuid.UUID
    tool: str
    queryDigest: str
    destinationHost: str
    status: Literal["ATTEMPTED", "SENT", "OK", "DENIED", "FAILED", "KILLED"]
    bytesOut: int
    bytesIn: int
    attempts: int
    tlpDecision: Literal["STORED", "REJECTED", "UNKNOWN"]
    createdAt: datetime


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _row(mapping: Mapping[Any, Any]) -> dict[str, Any]:
    return {str(key): value for key, value in mapping.items()}


def _source_row(
    session: Session, identity: Identity, customer_id: uuid.UUID, source_id: uuid.UUID
) -> dict[str, Any] | None:
    row = session.execute(
        text(
            "SELECT id, customer_id, url, auth_mode, auth_secret_ref, "
            "tool_allowlist, sync_schedule, enabled, egress_enabled, "
            "destination_allowlist, query_profile_ref, max_attempts, timeout_ms, "
            "rate_per_minute, max_concurrency, source_reliability, status, "
            "created_at FROM intel.authorized_egress_policy("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :source_id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "source_id": source_id,
        },
    ).mappings().one_or_none()
    return _row(row) if row else None


def _policy_from_row(row: Mapping[str, Any], *, kill_switch: bool) -> EgressPolicy:
    allowlist = tuple(cast(Sequence[str], row["tool_allowlist"]))
    return EgressPolicy(
        enabled=bool(row["enabled"]),
        egress_enabled=bool(row["egress_enabled"]),
        destination_allowlist=tuple(
            cast(Sequence[str], row["destination_allowlist"])
        ),
        query_profile_ref=str(row["query_profile_ref"]),
        tool=select_tool(allowlist),
        max_attempts=int(row["max_attempts"]),
        timeout_ms=int(row["timeout_ms"]),
        rate_per_minute=int(row["rate_per_minute"]),
        max_concurrency=int(row["max_concurrency"]),
        destination_url=str(row["url"]),
        kill_switch=kill_switch,
    )


def egress_status(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
) -> EgressPolicyOut:
    row = _source_row(session, identity, customer_id, source_id)
    if row is None:
        raise NotFoundError("Egress source not found")
    return EgressPolicyOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        sourceId=cast(uuid.UUID, row["id"]),
        enabled=bool(row["enabled"]),
        egressEnabled=bool(row["egress_enabled"]),
        destinationAllowlist=list(cast(Sequence[str], row["destination_allowlist"])),
        queryProfileRef=str(row["query_profile_ref"]),
        tool=select_tool(tuple(cast(Sequence[str], row["tool_allowlist"]))),
        maxAttempts=int(row["max_attempts"]),
        timeoutMs=int(row["timeout_ms"]),
        ratePerMinute=int(row["rate_per_minute"]),
        maxConcurrency=int(row["max_concurrency"]),
        authMode=cast(Any, row["auth_mode"]),
        authSecretRef=str(row["auth_secret_ref"]),
        status=cast(Any, row["status"]),
    )


def preview_query(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: QueryPreviewIn,
) -> QueryPreviewOut:
    row = _source_row(session, identity, customer_id, source_id)
    if row is None:
        raise NotFoundError("Egress source not found")
    policy = _policy_from_row(row, kill_switch=False)
    try:
        terms = canonical_terms(body.terms)
        wire = policy.preview(terms)
    except EgressPolicyError as exc:
        raise ValidationError(str(exc)) from exc
    return QueryPreviewOut(
        queryDigest=canonical_query_digest(terms),
        wire=wire,
        redactedTerms=list(terms),
    )


def _audit_out(row: Mapping[str, Any]) -> EgressAuditOut:
    return EgressAuditOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        sourceId=cast(uuid.UUID, row["source_id"]),
        tool=str(row["tool"]),
        queryDigest=str(row["query_digest"]),
        destinationHost=str(row["destination_host"]),
        status=cast(Any, row["status"]),
        bytesOut=int(row["bytes_out"]),
        bytesIn=int(row["bytes_in"]),
        attempts=int(row["attempts"]),
        tlpDecision=cast(Any, row["tlp_decision"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def list_audit(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    limit: int = 100,
) -> list[EgressAuditOut]:
    bounded = max(1, min(limit, MAX_PAGE))
    rows = session.execute(
        text(
            "SELECT id, customer_id, source_id, tool, query_digest, "
            "destination_host, status, bytes_out, bytes_in, attempts, "
            "tlp_decision, created_at FROM intel.authorized_egress_audit("
            ":scope_key, CAST(:ids AS uuid[])) "
            "ORDER BY created_at DESC, id LIMIT :limit"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "limit": bounded,
        },
    ).mappings()
    return [_audit_out(_row(row)) for row in rows]


def _record_audit(
    session: Session,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    tool: str,
    query_digest: str,
    destination_host: str,
    status: str,
    bytes_out: int,
    bytes_in: int,
    attempts: int,
) -> EgressAuditOut:
    audit_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO intel.mcp_egress_audit ("
            "id, customer_id, scope_key, source_id, tool, query_digest, "
            "destination_host, status, bytes_out, bytes_in, attempts, tlp_decision) "
            "VALUES (:id, :customer_id, :scope_key, :source_id, :tool, "
            ":query_digest, :destination_host, :status, :bytes_out, :bytes_in, "
            ":attempts, :tlp_decision)"
        ),
        {
            "id": audit_id,
            "customer_id": customer_id,
            "scope_key": scope_key(customer_id),
            "source_id": source_id,
            "tool": tool,
            "query_digest": query_digest,
            "destination_host": destination_host,
            "status": status,
            "bytes_out": bytes_out,
            "bytes_in": bytes_in,
            "attempts": attempts,
            "tlp_decision": TLP_DECISION,
        },
    )
    row = session.execute(
        text(
            "SELECT id, customer_id, source_id, tool, query_digest, "
            "destination_host, status, bytes_out, bytes_in, attempts, "
            "tlp_decision, created_at FROM intel.authorized_egress_audit("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": [customer_id],
            "id": audit_id,
        },
    ).mappings().one()
    return _audit_out(_row(row))


def run_egress(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    terms: Sequence[str],
    transport_factory: TransportFactory | None = None,
    kill_switch: bool = False,
) -> EgressAuditOut | None:
    """One gated fetch cycle.

    Returns ``None`` and writes nothing when either flag is off or the allowlist
    is empty. Raises ``EGRESS_DISABLED`` for the kill-switch (before any secret
    reference is read or a transport is created), and ``VALIDATION`` for a
    refused term/destination.
    """
    kill = kill_switch_active(kill_switch)
    if kill:
        raise EgressDisabledError("egress kill switch is set")
    row = _source_row(session, identity, customer_id, source_id)
    if row is None:
        raise NotFoundError("Egress source not found")
    policy = _policy_from_row(row, kill_switch=False)
    if (
        not policy.enabled
        or not policy.egress_enabled
        or not policy.destination_allowlist
    ):
        return None
    if transport_factory is None:
        raise EgressDisabledError("no live transport is configured")
    try:
        terms = canonical_terms(terms)
        wire = policy.authorize(terms)
        host = destination_host(policy.destination_url)
    except EgressPolicyError as exc:
        raise ValidationError(str(exc)) from exc

    transport = transport_factory()
    attempts = 0
    status = "FAILED"
    bytes_in = 0
    for _ in range(policy.max_attempts):
        attempts += 1
        try:
            transport.connect()
            response = transport.call_tool(wire)
        except Exception:
            continue
        status = "OK"
        bytes_in = len(
            json.dumps(
                dict(response), sort_keys=True, separators=(",", ":"), default=str
            ).encode("utf-8")
        )
        break
    bytes_out = len(wire.model_dump_json().encode("utf-8"))
    return _record_audit(
        session,
        customer_id=customer_id,
        source_id=source_id,
        tool=wire.name,
        query_digest=canonical_query_digest(terms),
        destination_host=host,
        status=status,
        bytes_out=bytes_out,
        bytes_in=bytes_in,
        attempts=attempts,
    )


__all__ = [
    "EgressAuditOut",
    "EgressPolicyIn",
    "EgressPolicyOut",
    "EgressTransport",
    "QueryPreviewIn",
    "QueryPreviewOut",
    "TransportFactory",
    "egress_status",
    "kill_switch_active",
    "list_audit",
    "preview_query",
    "run_egress",
]
