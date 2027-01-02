"""M8-A egress service: policy reads, query preview, audit and the gated run.

The runtime role never SELECTs an ``intel`` table. Status, preview and audit go
through the SECURITY DEFINER projections created by ``0040``. A gated run writes
one append-only audit row per fetch cycle: ``attempts`` records how many
attempts ran and ``failure_reason`` records the terminal failure. The
per-attempt ``ATTEMPTED``/``SENT`` transitions belong to M8-B's live adapter;
this control plane records only the cycle outcome (``OK``/``FAILED``/``DENIED``).
No transport is created, and no secret is read, until both flags are true and
the kill-switch is off.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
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
    build_wire,
    canonical_query_digest,
    canonical_request_digest,
    canonical_request_terms,
    canonical_terms,
    destination_host,
    select_tool,
    validate_destination_allowlist,
)
from app.modules.intel.feed_ingestion import scope_key

MAX_PAGE = 200
TLP_DECISION = "UNKNOWN"
MAX_RESPONSE_BYTES = 64 * 1024
RETRY_BASE_SECONDS = 0.02
RETRY_MAX_SECONDS = 0.5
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
    """One live attempt; M8-B implements it. ``close`` always runs."""

    def connect(self, timeout_ms: int) -> None: ...

    def call_tool(
        self, wire: EgressQueryWire, timeout_ms: int
    ) -> Mapping[str, object]: ...

    def close(self) -> None: ...


# The factory receives the already-validated, already-pinned policy so the live
# adapter does not re-validate the URL from a second source of truth.
TransportFactory = Callable[[EgressPolicy], EgressTransport]


@dataclass
class _TokenBucket:
    """Metered token bucket: capacity = rate_per_minute, refill per minute."""

    rate_per_minute: int
    clock: Callable[[], float]
    tokens: float = field(init=False)
    capacity: float = field(init=False)
    updated: float = field(init=False)

    def __post_init__(self) -> None:
        self.capacity = float(max(1, self.rate_per_minute))
        self.tokens = self.capacity
        self.updated = self.clock()

    def acquire(self) -> bool:
        now = self.clock()
        elapsed = max(0.0, now - self.updated)
        self.tokens = min(
            self.capacity,
            self.tokens + elapsed * self.rate_per_minute / 60.0,
        )
        self.updated = now
        if self.tokens < 1.0:
            return False
        self.tokens -= 1.0
        return True


@dataclass
class RuntimeLimits:
    """Injectable clock/sleeper and per-source gates; tests pass a fake clock."""

    clock: Callable[[], float] = time.monotonic
    sleeper: Callable[[float], None] = time.sleep
    buckets: dict[str, _TokenBucket] = field(default_factory=dict)
    gates: dict[str, threading.Semaphore] = field(default_factory=dict)

    def bucket(self, source_id: uuid.UUID, rate_per_minute: int) -> _TokenBucket:
        key = str(source_id)
        bucket = self.buckets.get(key)
        if bucket is None or bucket.rate_per_minute != rate_per_minute:
            bucket = _TokenBucket(rate_per_minute, self.clock)
            self.buckets[key] = bucket
        return bucket

    def gate(
        self, source_id: uuid.UUID, max_concurrency: int
    ) -> threading.Semaphore:
        key = str(source_id)
        gate = self.gates.get(key)
        if gate is None:
            # MVP: one in-flight attempt per source even if the column allows more.
            gate = threading.Semaphore(min(max_concurrency, 1))
            self.gates[key] = gate
        return gate


_DEFAULT_RUNTIME = RuntimeLimits()


def retry_delay(attempt: int) -> float:
    """Capped exponential backoff for attempt 1..max_attempts-1."""
    return min(RETRY_BASE_SECONDS * (2.0 ** (attempt - 1)), RETRY_MAX_SECONDS)


def bounded_response_size(
    value: object, limit: int = MAX_RESPONSE_BYTES
) -> int:
    """Measure a response without serializing it; raise when it exceeds ``limit``."""
    total = 0
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            total += len(item.encode("utf-8")) + 2
        elif isinstance(item, Mapping):
            total += 2
            for key, child in item.items():
                total += len(str(key).encode("utf-8")) + 3
                stack.append(child)
        elif isinstance(item, (list, tuple)):
            total += 2 + len(item)
            stack.extend(item)
        elif item is None:
            total += 4
        elif isinstance(item, bool):
            total += 5
        else:
            total += 8
        if total > limit:
            raise EgressPolicyError("egress response exceeds the size limit")
    return total


class EgressPolicyIn(BaseModel):
    """Client-visible egress policy; the two flags are admin-only."""

    model_config = ConfigDict(extra="forbid")

    sourceId: uuid.UUID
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


class EgressPolicyAdminIn(EgressPolicyIn):
    """Admin-only update model: only this DTO may flip the two flags."""

    enabled: bool = False
    egressEnabled: bool = False


class EgressPolicyOut(EgressPolicyIn):
    id: uuid.UUID
    customerId: uuid.UUID
    enabled: bool
    egressEnabled: bool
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
    failureReason: str | None = None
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


def _policy_from_row(row: Mapping[str, Any]) -> EgressPolicy:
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
    policy = _policy_from_row(row)
    try:
        terms = canonical_terms(body.terms)
        wire = build_wire(policy.tool, terms)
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
        failureReason=cast(str | None, row["failure_reason"]),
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
            "tlp_decision, failure_reason, created_at "
            "FROM intel.authorized_egress_audit("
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
    failure_reason: str | None,
) -> EgressAuditOut:
    audit_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO intel.mcp_egress_audit ("
            "id, customer_id, scope_key, source_id, tool, query_digest, "
            "destination_host, status, bytes_out, bytes_in, attempts, "
            "tlp_decision, failure_reason) VALUES ("
            ":id, :customer_id, :scope_key, :source_id, :tool, :query_digest, "
            ":destination_host, :status, :bytes_out, :bytes_in, :attempts, "
            ":tlp_decision, :failure_reason)"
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
            "failure_reason": failure_reason,
        },
    )
    row = session.execute(
        text(
            "SELECT id, customer_id, source_id, tool, query_digest, "
            "destination_host, status, bytes_out, bytes_in, attempts, "
            "tlp_decision, failure_reason, created_at "
            "FROM intel.authorized_egress_audit("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": [customer_id],
            "id": audit_id,
        },
    ).mappings().one()
    return _audit_out(_row(row))


def _attempt_once(
    transport: EgressTransport,
    wire: EgressQueryWire,
    policy: EgressPolicy,
    limits: RuntimeLimits,
) -> tuple[int, str | None]:
    """Return ``(bytes_in, failure_reason)``; size is measured before serializing."""
    started = limits.clock()
    try:
        transport.connect(policy.timeout_ms)
        response = transport.call_tool(wire, policy.timeout_ms)
    except TimeoutError:
        return 0, "timeout"
    except Exception:
        return 0, "transport_error"
    if (limits.clock() - started) * 1000.0 > policy.timeout_ms:
        return 0, "timeout"
    try:
        return bounded_response_size(response), None
    except EgressPolicyError:
        return 0, "response_too_large"


def run_egress(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    terms: Sequence[str],
    transport_factory: TransportFactory | None = None,
    kill_switch: bool = False,
    runtime: RuntimeLimits | None = None,
) -> EgressAuditOut | None:
    """One gated fetch cycle.

    Returns ``None`` and writes nothing when either flag is off or the allowlist
    is empty. Raises ``EGRESS_DISABLED`` for the kill-switch (before any secret
    reference is read or a transport is created), and ``VALIDATION`` for a
    refused term/destination. A rate-limited cycle writes a ``DENIED`` row; a
    transport failure/timeout/oversized response writes one ``FAILED`` row with
    the reason and the attempt count.
    """
    limits = runtime or _DEFAULT_RUNTIME
    if kill_switch_active(kill_switch):
        raise EgressDisabledError("egress kill switch is set")
    row = _source_row(session, identity, customer_id, source_id)
    if row is None:
        raise NotFoundError("Egress source not found")
    policy = _policy_from_row(row)
    if (
        not policy.enabled
        or not policy.egress_enabled
        or not policy.destination_allowlist
    ):
        return None
    if transport_factory is None:
        raise EgressDisabledError("no live transport is configured")
    try:
        terms = canonical_request_terms(policy.tool, terms)
        wire = policy.authorize(terms)
        host = destination_host(policy.destination_url)
    except EgressPolicyError as exc:
        raise ValidationError(str(exc)) from exc

    digest = canonical_request_digest(policy.tool, terms)
    bytes_out = len(wire.model_dump_json().encode("utf-8"))

    if not limits.bucket(source_id, policy.rate_per_minute).acquire():
        return _record_audit(
            session,
            customer_id=customer_id,
            source_id=source_id,
            tool=wire.name,
            query_digest=digest,
            destination_host=host,
            status="DENIED",
            bytes_out=bytes_out,
            bytes_in=0,
            attempts=0,
            failure_reason="rate_limited",
        )

    attempts = 0
    bytes_in = 0
    failure_reason: str | None = None
    transport = transport_factory(policy)
    try:
        with limits.gate(source_id, policy.max_concurrency):
            for attempt in range(1, policy.max_attempts + 1):
                attempts = attempt
                bytes_in, failure_reason = _attempt_once(
                    transport, wire, policy, limits
                )
                if failure_reason is None:
                    break
                if failure_reason == "response_too_large":
                    break
                if attempt < policy.max_attempts:
                    limits.sleeper(retry_delay(attempt))
    finally:
        transport.close()
    return _record_audit(
        session,
        customer_id=customer_id,
        source_id=source_id,
        tool=wire.name,
        query_digest=digest,
        destination_host=host,
        status="OK" if failure_reason is None else "FAILED",
        bytes_out=bytes_out,
        bytes_in=bytes_in,
        attempts=attempts,
        failure_reason=failure_reason,
    )


__all__ = [
    "MAX_RESPONSE_BYTES",
    "EgressAuditOut",
    "EgressPolicyAdminIn",
    "EgressPolicyIn",
    "EgressPolicyOut",
    "EgressTransport",
    "QueryPreviewIn",
    "QueryPreviewOut",
    "RuntimeLimits",
    "TransportFactory",
    "bounded_response_size",
    "egress_status",
    "kill_switch_active",
    "list_audit",
    "preview_query",
    "retry_delay",
    "run_egress",
]
