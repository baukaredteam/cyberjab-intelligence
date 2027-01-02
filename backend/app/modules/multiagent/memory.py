"""Per-agent, per-tenant memory as a closed digest/fact record (M15-05, AC4).

Memory is append-only and scoped to ``(customer_id, agent_profile_id,
profile_version)``. An entry is one of five closed entry types and its payload
is a closed set of digest and fact fields: a raw report, a PII value or a key is
refused by :func:`validate_payload` before a row can be built. The content
digest is a stable canonical-JSON SHA-256, so the same facts always seal the
same digest.

This module never touches the M5 relational store, the analysis hypothesis
ledger or the products schema (M5 accept invariant and M14 OQ-08): it only ever
describes an entry for ``multiagent.agent_memory``. Reads go through the definer
projection in the store adapter, so a cross-tenant read is impossible; the
domain logic is unit-tested with the in-memory store.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.errors import ValidationError
from app.modules.agents.guardrails import FORBIDDEN_KEYS
from app.modules.multiagent.contracts import DIGEST_PATTERN

MemoryEntryType = Literal[
    "REPORT_PROCESSED",
    "HYPOTHESIS_GENERATED",
    "HYPOTHESIS_REJECTED",
    "TOOL_RESULT_DIGEST",
    "ROUTING_DECISION",
]

MEMORY_RETENTION_DAYS = 180
MEMORY_MAX_PAYLOAD_BYTES = 8192
MEMORY_MAX_VALUE_LENGTH = 200
MEMORY_MAX_LIST_LENGTH = 64

# Keys whose name says "raw text" or "PII": a fact payload never carries them,
# even if a future entry type were to widen its allowed set.
MEMORY_RAW_TEXT_KEYS = frozenset(
    {
        "text",
        "raw",
        "rawReport",
        "raw_report",
        "rawLog",
        "raw_log",
        "reportBody",
        "report_body",
        "body",
        "content",
        "prompt",
        "completion",
        "message",
    }
)

_ALLOWED_KEYS: Mapping[MemoryEntryType, frozenset[str]] = {
    "REPORT_PROCESSED": frozenset({"reportRevisionId", "reportDigest"}),
    "HYPOTHESIS_GENERATED": frozenset(
        {"candidateId", "contentDigest", "techniqueId", "validationStatus"}
    ),
    "HYPOTHESIS_REJECTED": frozenset({"contentDigest", "reasonCodes"}),
    "TOOL_RESULT_DIGEST": frozenset({"tool", "argsDigest", "resultDigest"}),
    "ROUTING_DECISION": frozenset({"profileId", "reasonCode", "inputDigest"}),
}
_FORBIDDEN_KEYS_LOWER = frozenset(key.lower() for key in FORBIDDEN_KEYS)
_DIGEST_RE = re.compile(DIGEST_PATTERN)


class MemoryPolicyError(ValidationError):
    """The entry is outside the closed memory policy; no row is written."""

    code = "MEMORY_POLICY_REFUSED"
    reason_code = "MEMORY_POLICY_REFUSED"
    message = "The agent memory entry is outside the closed policy"


class MemoryWrite(BaseModel):
    """A request to append one memory fact; the digest is computed by code."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    agentProfileId: uuid.UUID
    profileVersion: int = Field(ge=1)
    candidateRunId: uuid.UUID | None = None
    reportRevisionId: uuid.UUID | None = None
    entryType: MemoryEntryType
    payload: Mapping[str, Any]
    createdBy: uuid.UUID

    @model_validator(mode="after")
    def _report_revision_only_for_a_processed_report(self) -> MemoryWrite:
        if self.reportRevisionId is not None and self.entryType != "REPORT_PROCESSED":
            raise ValueError("reportRevisionId belongs to a processed report entry")
        return self


class MemoryEntry(BaseModel):
    """One stored memory row: a digest and a closed fact payload, never raw text."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    customerId: uuid.UUID
    agentProfileId: uuid.UUID
    profileVersion: int = Field(ge=1)
    candidateRunId: uuid.UUID | None = None
    reportRevisionId: uuid.UUID | None = None
    entryType: MemoryEntryType
    contentDigest: str = Field(pattern=DIGEST_PATTERN)
    payload: Mapping[str, Any]
    createdBy: uuid.UUID
    createdAt: datetime


@runtime_checkable
class AgentMemoryStore(Protocol):
    """The memory port: append one fact, read one profile's window."""

    def append(self, entry: MemoryEntry) -> MemoryEntry: ...

    def list_for_profile(
        self,
        *,
        customer_id: uuid.UUID,
        agent_profile_id: uuid.UUID,
        profile_version: int,
        since: datetime,
    ) -> tuple[MemoryEntry, ...]: ...

    def list_for_run(
        self, *, customer_id: uuid.UUID, candidate_run_id: uuid.UUID
    ) -> tuple[MemoryEntry, ...]: ...


def content_digest(payload: Mapping[str, Any]) -> str:
    """The stable canonical-JSON SHA-256 of a memory payload."""
    canonical = json.dumps(
        dict(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def retention_cutoff(now: datetime) -> datetime:
    """The oldest ``created_at`` a read still sees (a 180-day window)."""
    return now - timedelta(days=MEMORY_RETENTION_DAYS)


def validate_payload(entry_type: MemoryEntryType, payload: Mapping[str, Any]) -> None:
    """Refuse a secret, raw text, unknown field, oversize or unbound value."""
    if not payload:
        raise MemoryPolicyError("an empty memory payload is refused")
    keys = set(payload)
    if {key.lower() for key in keys} & _FORBIDDEN_KEYS_LOWER:
        raise MemoryPolicyError("a memory payload carries a secret or provider field")
    if keys & MEMORY_RAW_TEXT_KEYS:
        raise MemoryPolicyError("a memory payload carries raw report text")
    unknown = keys - _ALLOWED_KEYS[entry_type]
    if unknown:
        raise MemoryPolicyError("a memory payload carries an unknown field")
    canonical = json.dumps(
        dict(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    if len(canonical.encode("utf-8")) > MEMORY_MAX_PAYLOAD_BYTES:
        raise MemoryPolicyError("the memory payload exceeds its size bound")
    _check_values(payload)


def _check_values(payload: Mapping[str, Any]) -> None:
    for key, value in payload.items():
        if isinstance(value, (bool, int, float)):
            continue
        if isinstance(value, str):
            if not 1 <= len(value) <= MEMORY_MAX_VALUE_LENGTH:
                raise MemoryPolicyError("a memory value is out of bounds")
            if key.endswith("Digest") and not _DIGEST_RE.fullmatch(value):
                raise MemoryPolicyError("a memory digest is not a 64-hex digest")
            continue
        if isinstance(value, (list, tuple)):
            if len(value) > MEMORY_MAX_LIST_LENGTH:
                raise MemoryPolicyError("a memory list is out of bounds")
            if any(
                not isinstance(item, str) or not 1 <= len(item) <= MEMORY_MAX_VALUE_LENGTH
                for item in value
            ):
                raise MemoryPolicyError("a memory list value is not a bounded string")
            continue
        raise MemoryPolicyError("a memory value is not a bounded scalar")


def build_memory_entry(
    write: MemoryWrite, *, entry_id: uuid.UUID, created_at: datetime
) -> MemoryEntry:
    """Validate the write and seal it into an immutable entry."""
    validate_payload(write.entryType, write.payload)
    return MemoryEntry(
        id=entry_id,
        customerId=write.customerId,
        agentProfileId=write.agentProfileId,
        profileVersion=write.profileVersion,
        candidateRunId=write.candidateRunId,
        reportRevisionId=write.reportRevisionId,
        entryType=write.entryType,
        contentDigest=content_digest(write.payload),
        payload=dict(write.payload),
        createdBy=write.createdBy,
        createdAt=created_at,
    )


class InMemoryAgentMemoryStore:
    """A process-local store for pure tests; never persists anything."""

    def __init__(self, entries: Sequence[MemoryEntry] = ()) -> None:
        self._entries: list[MemoryEntry] = list(entries)

    def append(self, entry: MemoryEntry) -> MemoryEntry:
        self._entries.append(entry)
        return entry

    def list_for_profile(
        self,
        *,
        customer_id: uuid.UUID,
        agent_profile_id: uuid.UUID,
        profile_version: int,
        since: datetime,
    ) -> tuple[MemoryEntry, ...]:
        return tuple(
            entry
            for entry in self._entries
            if entry.customerId == customer_id
            and entry.agentProfileId == agent_profile_id
            and entry.profileVersion == profile_version
            and entry.createdAt >= since
        )

    def list_for_run(
        self, *, customer_id: uuid.UUID, candidate_run_id: uuid.UUID
    ) -> tuple[MemoryEntry, ...]:
        return tuple(
            entry
            for entry in self._entries
            if entry.customerId == customer_id
            and entry.candidateRunId == candidate_run_id
        )


__all__ = [
    "MEMORY_MAX_LIST_LENGTH",
    "MEMORY_MAX_PAYLOAD_BYTES",
    "MEMORY_MAX_VALUE_LENGTH",
    "MEMORY_RAW_TEXT_KEYS",
    "MEMORY_RETENTION_DAYS",
    "AgentMemoryStore",
    "InMemoryAgentMemoryStore",
    "MemoryEntry",
    "MemoryEntryType",
    "MemoryPolicyError",
    "MemoryWrite",
    "build_memory_entry",
    "content_digest",
    "retention_cutoff",
    "validate_payload",
]
