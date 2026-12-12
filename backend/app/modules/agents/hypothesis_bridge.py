"""Agent hypothesis bridge: a linked report becomes one PROPOSED hypothesis (M8-D).

The agent never receives a session, a file handle or a socket: the bridge is the
server-side consumer of the already declared ``read_feed_item`` /
``propose_hypothesis`` tools. It reads a feed item through the tenant-scoped
``intel.authorized_feed_items`` projection, reads the linked report through a
**tenant-safe** adapter (a report from another customer is ``404`` / zero rows
and the tenant-agnostic report function is never reached), extracts only an
ATT&CK id, builds the four-field ``CloudHypothesisRequest`` and makes exactly one
model call.

The model answer is non-privileged data. Only ``PROPOSED`` is written; a human
``ACCEPT``/``REJECT`` is an append-only audit row guarded by ``author≠reviewer``,
an expected-revision CAS and ``app.core.locking.lock_decision()``. There are no
auto-actions, notifications or outbox writes.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.locking import lock_decision
from app.integrations.model_port.cloud_model_adapter import (
    CloudHypothesisRequest,
    CloudModelAuditOut,
    CloudModelResponseRef,
    HypothesisModelPort,
    assert_outbound_safe,
)
from app.integrations.model_port.cloud_model_config import validate_api_key_ref
from app.modules.agents.workers import BudgetLimits
from app.modules.audit.service import record as record_audit
from app.modules.customers.approval_service import approved_revision_id

PROPOSED_STATUS: Literal["PROPOSED"] = "PROPOSED"
PROPOSED_ACTION = "AGENT_HYPOTHESIS_PROPOSED"
ACCEPTED_ACTION = "AGENT_HYPOTHESIS_ACCEPTED"
REJECTED_ACTION = "AGENT_HYPOTHESIS_REJECTED"
DENIED_ACTION = "AGENT_HYPOTHESIS_REVIEW_DENIED"
OBJECT_TYPE = "agent_hypothesis"
DEFAULT_MODEL_REF = "in-contour-metadata-only"
MAX_HYPOTHESIS = 2000
MAX_REASON = 2000

_TECHNIQUE = re.compile(r"^T\d{4}(?:\.\d{3})?$")
_ALIAS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")
_FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_TECHNIQUE_KEYS = frozenset(
    {"ttps", "techniques", "technique_ids", "attack_techniques", "techniqueId"}
)

# The registry may report a source name the enum does not accept; such a source
# is omitted rather than forwarded as free text.
LOG_SOURCE_TYPES: frozenset[str] = frozenset(
    {
        "apache",
        "azure_activity",
        "cloudtrail",
        "dns",
        "dns_debug",
        "edr",
        "exchange",
        "firewall",
        "fortigate",
        "huawei_ar",
        "iis",
        "keriocontrol",
        "linux_audit",
        "linux_os",
        "netflow",
        "nginx",
        "okta",
        "pa_series",
        "postgresql_audit",
        "proxy",
        "scada",
        "squid",
        "syslog",
        "windows_security",
        "windows_sysmon",
        "zeek_conn",
        "zeek_dns",
    }
)

DEFAULT_BUDGET = BudgetLimits(
    maxTokens=2000, maxCost=1.0, maxToolCalls=2, maxDurationSeconds=60
)


# ---------------------------------------------------------------------------
# Read ports and tenant-safe adapters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthorizedFeedItem:
    """One feed row the caller may see; ``raw_logs`` never leaves the contour."""

    id: uuid.UUID
    customer_id: uuid.UUID
    report_id: uuid.UUID | None
    content_digest: str
    technique_ids: tuple[str, ...] = ()
    raw_logs: str = ""


@dataclass(frozen=True)
class ReportContext:
    """The linked report, reduced to identifiers and ATT&CK ids.

    ``report_body`` is in-contour material only. It is not part of any outbound
    DTO and the bridge never serializes it.
    """

    report_id: uuid.UUID
    report_revision_id: uuid.UUID
    customer_id: uuid.UUID
    content_digest: str = ""
    technique_ids: tuple[str, ...] = ()
    report_body: str = ""


class AuthorizedFeedReader(Protocol):
    def items_for_customer(
        self, *, scope_key: str, customer_id: uuid.UUID
    ) -> Sequence[AuthorizedFeedItem]: ...

    def item_for_customer(
        self,
        *,
        scope_key: str,
        customer_id: uuid.UUID,
        feed_item_id: uuid.UUID,
    ) -> AuthorizedFeedItem | None: ...


class TenantReportReader(Protocol):
    def latest_for_customer(
        self, *, report_id: uuid.UUID, customer_id: uuid.UUID, scope_key: str
    ) -> ReportContext: ...


# M9-05: build one model for one analyst run from the per-call vault reference.
HypothesisModelFactory = Callable[[str], HypothesisModelPort]


class MetadataRegistry(Protocol):
    def organization_alias(self, customer_id: uuid.UUID) -> str: ...

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]: ...

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]: ...


def extract_technique_ids(value: object, *, depth: int = 0) -> tuple[str, ...]:
    """Server-side extraction of ATT&CK ids from structured metadata only."""
    if depth > 4:
        return ()
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return ()
    found: set[str] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in _TECHNIQUE_KEYS:
                found.update(_technique_values(item))
            elif isinstance(item, (Mapping, list, tuple)):
                found.update(extract_technique_ids(item, depth=depth + 1))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.update(extract_technique_ids(item, depth=depth + 1))
    return tuple(sorted(found))


def _technique_values(value: object) -> set[str]:
    if isinstance(value, str):
        return {value} if _TECHNIQUE.fullmatch(value) else set()
    if isinstance(value, (list, tuple)):
        return {
            item
            for item in value
            if isinstance(item, str) and _TECHNIQUE.fullmatch(item)
        }
    return set()


_FEED_SQL = (
    "SELECT id, customer_id, report_id, content_digest, raw "
    "FROM intel.authorized_feed_items("
    "CAST(:scope_key AS text), CAST(:customer_ids AS uuid[])) "
    "ORDER BY fetched_at DESC, id"
)

_FEED_ITEM_SQL = (
    "SELECT id, customer_id, report_id, content_digest, raw "
    "FROM intel.authorized_feed_items("
    "CAST(:scope_key AS text), CAST(:customer_ids AS uuid[])) "
    "WHERE id = CAST(:feed_item_id AS uuid) "
    "AND customer_id = CAST(:customer_id AS uuid) "
    "LIMIT 1"
)


def _feed_item(row: Mapping[str, Any]) -> AuthorizedFeedItem:
    raw = row.get("raw")
    return AuthorizedFeedItem(
        id=cast(uuid.UUID, row["id"]),
        customer_id=cast(uuid.UUID, row["customer_id"]),
        report_id=cast(uuid.UUID | None, row["report_id"]),
        content_digest=str(row["content_digest"]),
        technique_ids=extract_technique_ids(raw),
    )


class SqlAuthorizedFeedReader:
    """Reads only what ``intel.authorized_feed_items`` exposes to this tenant."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def items_for_customer(
        self, *, scope_key: str, customer_id: uuid.UUID
    ) -> Sequence[AuthorizedFeedItem]:
        rows = (
            self.session.execute(
                text(_FEED_SQL),
                {"scope_key": scope_key, "customer_ids": [str(customer_id)]},
            )
            .mappings()
            .all()
        )
        return [_feed_item(cast(Mapping[str, Any], row)) for row in rows]

    def item_for_customer(
        self,
        *,
        scope_key: str,
        customer_id: uuid.UUID,
        feed_item_id: uuid.UUID,
    ) -> AuthorizedFeedItem | None:
        """One tenant-scoped row; ``raw`` is parsed for that row only."""
        row = (
            self.session.execute(
                text(_FEED_ITEM_SQL),
                {
                    "scope_key": scope_key,
                    "customer_ids": [str(customer_id)],
                    "feed_item_id": feed_item_id,
                    "customer_id": customer_id,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        return _feed_item(cast(Mapping[str, Any], row))


class SqlTenantReportReader:
    """Tenant gate before the frozen M8-F 2-argument report function.

    A report is readable only when ``intel.authorized_feed_items`` links that
    exact ``report_id`` to the calling customer. A report linked only to another
    tenant is a ``404`` and ``intelligence.authorized_latest_report`` is never
    called with that tenant; the M8-F function then applies the caller's own
    ``p_customer_ids`` filter and returns the newest revision linked to them.

    One tenant may hold several revisions (feed items) of one ``report_id``, so
    the link rows are an unordered set. The revision returned by the function is
    accepted only when its digest is one of that set; the link row that produced
    it supplies the ATT&CK ids. A single row is therefore never picked by
    position, and the result does not depend on the scan order.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def latest_for_customer(
        self, *, report_id: uuid.UUID, customer_id: uuid.UUID, scope_key: str
    ) -> ReportContext:
        rows = (
            self.session.execute(
                text(
                    "SELECT id, customer_id, report_id, content_digest, raw "
                    "FROM intel.authorized_feed_items("
                    "CAST(:scope_key AS text), CAST(:customer_ids AS uuid[])) "
                    "WHERE report_id = CAST(:report_id AS uuid)"
                ),
                {
                    "scope_key": scope_key,
                    "customer_ids": [str(customer_id)],
                    "report_id": report_id,
                },
            )
            .mappings()
            .all()
        )
        if not rows:
            raise NotFoundError("Report not found")
        links = [
            cast(Mapping[str, Any], row)
            for row in rows
            if cast(uuid.UUID, row["customer_id"]) == customer_id
        ]
        if not links:
            raise NotFoundError("Report not found")

        report = (
            self.session.execute(
                text(
                    "SELECT report_id, report_revision_id, revision_no, title, "
                    "content_digest FROM intelligence.authorized_latest_report("
                    "CAST(:report_id AS uuid), CAST(:ids AS uuid[]))"
                ),
                {"report_id": report_id, "ids": [str(customer_id)]},
            )
            .mappings()
            .first()
        )
        if report is None:
            raise NotFoundError("Report not found")
        revision = cast(Mapping[str, Any], report)
        revision_digest = str(revision["content_digest"])
        # The frozen contract: the returned revision must be one the caller
        # actually linked, whatever order the link rows came back in. A digest
        # outside that set is a 404 before any model call, so nothing leaks.
        linked = next(
            (
                link
                for link in links
                if str(link["content_digest"]) == revision_digest
            ),
            None,
        )
        if linked is None:
            raise NotFoundError("Report not found")
        return ReportContext(
            report_id=cast(uuid.UUID, revision["report_id"]),
            report_revision_id=cast(uuid.UUID, revision["report_revision_id"]),
            customer_id=customer_id,
            content_digest=revision_digest,
            technique_ids=extract_technique_ids(linked.get("raw")),
        )


def _normalize_source(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    return normalized


def _sanitize_alias(value: str) -> str:
    alias = re.sub(r"[^A-Za-z0-9 _-]+", " ", value).strip()
    alias = " ".join(alias.split())
    if not alias:
        return ""
    if alias[0] in "_-":
        alias = alias.lstrip("_-")
    return alias[:64].strip()


class SqlMetadataRegistry:
    """Server-side alias, approved ADR-007 fields and connected source enum."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def organization_alias(self, customer_id: uuid.UUID) -> str:
        name = self.session.execute(
            text("SELECT name FROM customers.organizations WHERE id = :customer_id"),
            {"customer_id": customer_id},
        ).scalar_one_or_none()
        if not name:
            raise NotFoundError("Organization not found")
        alias = _sanitize_alias(str(name))
        if not _ALIAS.fullmatch(alias):
            raise ValidationError("Organization alias is not metadata-safe")
        return alias

    def _revision_id(self, customer_id: uuid.UUID) -> uuid.UUID:
        revision = approved_revision_id(self.session, customer_id, "inventory")
        if revision is None:
            raise ValidationError("an approved inventory revision is required")
        return revision

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]:
        revision_id = self._revision_id(customer_id)
        rows = (
            self.session.execute(
                text(
                    "SELECT DISTINCT name FROM customers.field_catalog_entries "
                    "WHERE customer_id = :customer_id "
                    "AND inventory_revision_id = :revision_id "
                    "ORDER BY name"
                ),
                {"customer_id": customer_id, "revision_id": revision_id},
            )
            .scalars()
            .all()
        )
        names = [str(name) for name in rows]
        if not names:
            raise ValidationError("the approved inventory has no field names")
        if any(not _FIELD.fullmatch(name) for name in names):
            raise ValidationError("an approved field name is not metadata-safe")
        return names

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]:
        revision_id = self._revision_id(customer_id)
        rows = (
            self.session.execute(
                text(
                    "SELECT DISTINCT source FROM customers.field_catalog_entries "
                    "WHERE customer_id = :customer_id "
                    "AND inventory_revision_id = :revision_id "
                    "ORDER BY source"
                ),
                {"customer_id": customer_id, "revision_id": revision_id},
            )
            .scalars()
            .all()
        )
        accepted = sorted(
            {
                normalized
                for source in rows
                if (normalized := _normalize_source(str(source))) in LOG_SOURCE_TYPES
            }
        )
        if not accepted:
            raise ValidationError("the inventory has no accepted log source type")
        return accepted


# ---------------------------------------------------------------------------
# Frozen DTOs
# ---------------------------------------------------------------------------


class HypothesisProposalRequest(BaseModel):
    """A client request; ``customerId``/``status``/review keys are refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workerId: uuid.UUID
    feedItemId: uuid.UUID
    expectedDefinitionVersion: int = Field(ge=1)
    inputDigest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class HypothesisProposalOut(BaseModel):
    """A proposal is only ever ``PROPOSED`` until a human decides."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    customerId: uuid.UUID
    feedItemId: uuid.UUID
    reportId: uuid.UUID
    promptVersion: int = Field(ge=1)
    model: str = Field(min_length=1, max_length=120)
    status: Literal["PROPOSED"] = PROPOSED_STATUS
    createdAt: datetime


class ReportContextRef(BaseModel):
    """Pointers to the in-contour report; no title, body or digest text."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    feedItemId: uuid.UUID
    reportId: uuid.UUID
    contentDigest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    linkDigest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class HypothesisDecisionRequest(BaseModel):
    """A human decision; the reviewer id must match the authenticated caller."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expectedRevisionId: uuid.UUID
    decision: Literal["ACCEPT", "REJECT"]
    reviewerId: uuid.UUID | None = None


class HypothesisDecisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    proposalId: uuid.UUID
    status: Literal["ACCEPTED", "REJECTED"]
    decision: Literal["ACCEPT", "REJECT"]
    reviewerId: uuid.UUID
    auditId: uuid.UUID
    decidedAt: datetime


# ---------------------------------------------------------------------------
# Append-only store
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredProposal:
    """One immutable proposal. ``revision_id`` is the CAS token."""

    id: uuid.UUID
    customer_id: uuid.UUID
    worker_id: uuid.UUID
    feed_item_id: uuid.UUID
    report_id: uuid.UUID
    input_digest: str
    report_digest: str
    prompt_version: int
    model: str
    hypothesis_digest: str
    hypothesis: str
    author_id: uuid.UUID
    created_at: datetime
    revision_id: uuid.UUID
    content_digest: str = ""
    link_digest: str = ""
    tokens: int = 0
    cost: float = 0.0


@dataclass(frozen=True)
class DecisionRecord:
    id: uuid.UUID
    customer_id: uuid.UUID
    proposal_id: uuid.UUID
    reviewer_id: uuid.UUID
    decision: Literal["ACCEPT", "REJECT"]
    expected_revision_id: uuid.UUID
    decided_at: datetime


class HypothesisStore(Protocol):
    def find(
        self,
        *,
        customer_id: uuid.UUID,
        worker_id: uuid.UUID,
        input_digest: str,
        prompt_version: int,
    ) -> StoredProposal | None: ...

    def insert(self, proposal: StoredProposal) -> None: ...

    def get(self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID) -> StoredProposal | None: ...

    def decision(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID
    ) -> DecisionRecord | None: ...

    def append_decision(self, record: DecisionRecord) -> DecisionRecord: ...

    def append_review_denied(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID, reviewer_id: uuid.UUID
    ) -> uuid.UUID: ...

    def lock(self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID) -> None: ...


def _audit_payload(proposal: StoredProposal) -> dict[str, Any]:
    return {
        "feedItemId": str(proposal.feed_item_id),
        "reportId": str(proposal.report_id),
        "reportDigest": proposal.report_digest,
        "contentDigest": proposal.content_digest,
        "linkDigest": proposal.link_digest,
        "promptVersion": proposal.prompt_version,
        "model": proposal.model,
        "hypothesisDigest": proposal.hypothesis_digest,
        "authorId": str(proposal.author_id),
    }


def proposal_context_ref(proposal: StoredProposal) -> ReportContextRef:
    """Production pointer set: report digest and LINKED digest stay separate."""
    return ReportContextRef(
        feedItemId=proposal.feed_item_id,
        reportId=proposal.report_id,
        contentDigest=proposal.content_digest,
        linkDigest=proposal.link_digest,
    )


class InMemoryHypothesisStore:
    """Test store with the same CAS/idempotency shape as the SQL store."""

    def __init__(self) -> None:
        self.proposals: dict[uuid.UUID, StoredProposal] = {}
        self.decisions: list[DecisionRecord] = []
        self.audit: list[dict[str, Any]] = []
        self.denials: list[dict[str, Any]] = []
        self._lock = threading.RLock()

    def find(
        self,
        *,
        customer_id: uuid.UUID,
        worker_id: uuid.UUID,
        input_digest: str,
        prompt_version: int,
    ) -> StoredProposal | None:
        with self._lock:
            for proposal in self.proposals.values():
                if (
                    proposal.customer_id == customer_id
                    and proposal.worker_id == worker_id
                    and proposal.input_digest == input_digest
                    and proposal.prompt_version == prompt_version
                ):
                    return proposal
        return None

    def insert(self, proposal: StoredProposal) -> None:
        with self._lock:
            key = (
                proposal.customer_id,
                proposal.worker_id,
                proposal.input_digest,
                proposal.prompt_version,
            )
            for existing in self.proposals.values():
                if (
                    existing.customer_id,
                    existing.worker_id,
                    existing.input_digest,
                    existing.prompt_version,
                ) == key:
                    raise ConflictError("Duplicate agent run")
            self.proposals[proposal.id] = proposal
            self.audit.append(
                {
                    "action": PROPOSED_ACTION,
                    "object_id": proposal.id,
                    "customer_id": proposal.customer_id,
                    "actor_id": proposal.author_id,
                    **_audit_payload(proposal),
                }
            )

    def get(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID
    ) -> StoredProposal | None:
        proposal = self.proposals.get(proposal_id)
        if proposal is None or proposal.customer_id != customer_id:
            return None
        return proposal

    def decision(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID
    ) -> DecisionRecord | None:
        for record in self.decisions:
            if record.customer_id == customer_id and record.proposal_id == proposal_id:
                return record
        return None

    def append_decision(self, record: DecisionRecord) -> DecisionRecord:
        self.decisions.append(record)
        self.audit.append(
            {
                "action": (
                    ACCEPTED_ACTION if record.decision == "ACCEPT" else REJECTED_ACTION
                ),
                "object_id": record.proposal_id,
                "customer_id": record.customer_id,
                "actor_id": record.reviewer_id,
                "decision": record.decision,
                "expectedRevisionId": str(record.expected_revision_id),
            }
        )
        return record

    def append_review_denied(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID, reviewer_id: uuid.UUID
    ) -> uuid.UUID:
        event_id = uuid.uuid4()
        self.denials.append(
            {
                "id": event_id,
                "customer_id": customer_id,
                "proposal_id": proposal_id,
                "reviewer_id": reviewer_id,
            }
        )
        self.audit.append(
            {
                "action": DENIED_ACTION,
                "object_id": proposal_id,
                "customer_id": customer_id,
                "actor_id": reviewer_id,
            }
        )
        return event_id

    def lock(self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID) -> None:
        return None


_RUN_COLUMNS = (
    "id, customer_id, worker_id, definition_id, definition_version, "
    "input_digest, prompt_version, model, tool_calls, tokens, cost, status, "
    "reason, result_digest, created_at"
)


class SqlHypothesisStore:
    """Uses ``agents.agent_runs`` (0037) + ``governance.audit_events``; no DDL."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _row(
        self,
        *,
        customer_id: uuid.UUID,
        proposal_id: uuid.UUID | None = None,
        worker_id: uuid.UUID | None = None,
        input_digest: str | None = None,
        prompt_version: int | None = None,
    ) -> Mapping[str, Any] | None:
        row = (
            self.session.execute(
                text(
                    f"SELECT {_RUN_COLUMNS} FROM agents.authorized_runs("
                    "CAST(:customer_ids AS uuid[])) "
                    "WHERE (CAST(:proposal_id AS uuid) IS NULL "
                    "       OR id = CAST(:proposal_id AS uuid)) "
                    "AND (CAST(:worker_id AS uuid) IS NULL "
                    "     OR worker_id = CAST(:worker_id AS uuid)) "
                    "AND (CAST(:input_digest AS text) IS NULL "
                    "     OR input_digest = CAST(:input_digest AS text)) "
                    "AND (CAST(:prompt_version AS integer) IS NULL "
                    "     OR definition_version = CAST(:prompt_version AS integer)) "
                    "AND status = 'completed' "
                    "ORDER BY created_at DESC, id LIMIT 1"
                ),
                {
                    "customer_ids": [str(customer_id)],
                    "proposal_id": proposal_id,
                    "worker_id": worker_id,
                    "input_digest": input_digest,
                    "prompt_version": prompt_version,
                },
            )
            .mappings()
            .first()
        )
        return cast(Mapping[str, Any], row) if row is not None else None

    def _proposed_payload(
        self, customer_id: uuid.UUID, proposal_id: uuid.UUID
    ) -> Mapping[str, Any]:
        payload = self.session.execute(
            text(
                "SELECT payload FROM governance.audit_events "
                "WHERE customer_id = :customer_id AND object_type = :object_type "
                "AND object_id = :object_id AND action = :action "
                "ORDER BY occurred_at, id LIMIT 1"
            ),
            {
                "customer_id": customer_id,
                "object_type": OBJECT_TYPE,
                "object_id": proposal_id,
                "action": PROPOSED_ACTION,
            },
        ).scalar_one_or_none()
        if payload is None:
            raise NotFoundError("Proposal context not found")
        return cast(Mapping[str, Any], payload)

    def _proposal(
        self, row: Mapping[str, Any], *, customer_id: uuid.UUID
    ) -> StoredProposal:
        proposal_id = cast(uuid.UUID, row["id"])
        context = self._proposed_payload(customer_id, proposal_id)
        return StoredProposal(
            id=proposal_id,
            customer_id=customer_id,
            worker_id=cast(uuid.UUID, row["worker_id"]),
            feed_item_id=uuid.UUID(str(context["feedItemId"])),
            report_id=uuid.UUID(str(context["reportId"])),
            input_digest=str(row["input_digest"]),
            report_digest=str(context["reportDigest"]),
            content_digest=str(context.get("contentDigest", "")),
            link_digest=str(context.get("linkDigest", "")),
            prompt_version=int(row["prompt_version"]),
            model=str(row["model"]),
            hypothesis_digest=str(row["result_digest"]),
            hypothesis=str(row["reason"]),
            author_id=uuid.UUID(str(context["authorId"])),
            created_at=cast(datetime, row["created_at"]),
            revision_id=proposal_id,
            tokens=int(row["tokens"]),
            cost=float(row["cost"]),
        )

    def find(
        self,
        *,
        customer_id: uuid.UUID,
        worker_id: uuid.UUID,
        input_digest: str,
        prompt_version: int,
    ) -> StoredProposal | None:
        row = self._row(
            customer_id=customer_id,
            worker_id=worker_id,
            input_digest=input_digest,
            prompt_version=prompt_version,
        )
        if row is None:
            return None
        try:
            return self._proposal(row, customer_id=customer_id)
        except NotFoundError:
            return None

    def insert(self, proposal: StoredProposal) -> None:
        worker = self.session.execute(
            text(
                "SELECT definition_id FROM agents.authorized_workers("
                "CAST(:customer_ids AS uuid[])) WHERE id = CAST(:worker_id AS uuid)"
            ),
            {"customer_ids": [str(proposal.customer_id)], "worker_id": proposal.worker_id},
        ).mappings().first()
        if worker is None:
            raise NotFoundError("Worker not found")
        definition_id = cast(uuid.UUID, cast(Mapping[str, Any], worker)["definition_id"])
        try:
            with self.session.begin_nested():
                self.session.execute(
                    text(
                        "INSERT INTO agents.agent_runs ("
                        "id, customer_id, worker_id, definition_id, "
                        "definition_version, input_digest, prompt_version, model, "
                        "tool_calls, tokens, cost, status, reason, result_digest) "
                        "VALUES (:id, :customer_id, :worker_id, :definition_id, "
                        ":prompt_version, :input_digest, :prompt_version, :model, "
                        "CAST(:tool_calls AS jsonb), :tokens, :cost, 'completed', "
                        ":reason, :result_digest)"
                    ),
                    {
                        "id": proposal.id,
                        "customer_id": proposal.customer_id,
                        "worker_id": proposal.worker_id,
                        "definition_id": definition_id,
                        "input_digest": proposal.input_digest,
                        "prompt_version": proposal.prompt_version,
                        "model": proposal.model,
                        "tokens": proposal.tokens,
                        "cost": proposal.cost,
                        "tool_calls": json.dumps(
                            [
                                {
                                    "tool": "read_feed_item",
                                    "argsDigest": proposal.report_digest,
                                    "resultDigest": proposal.hypothesis_digest,
                                    "at": proposal.created_at.isoformat(),
                                },
                                {
                                    "tool": "propose_hypothesis",
                                    "argsDigest": proposal.input_digest,
                                    "resultDigest": proposal.hypothesis_digest,
                                    "at": proposal.created_at.isoformat(),
                                },
                            ],
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        "reason": proposal.hypothesis[:MAX_REASON],
                        "result_digest": proposal.hypothesis_digest,
                    },
                )
        except IntegrityError as exc:
            raise ConflictError("Duplicate agent run") from exc
        record_audit(
            self.session,
            actor_id=proposal.author_id,
            action=PROPOSED_ACTION,
            object_type=OBJECT_TYPE,
            object_id=proposal.id,
            customer_id=proposal.customer_id,
            payload=_audit_payload(proposal),
        )

    def get(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID
    ) -> StoredProposal | None:
        row = self._row(customer_id=customer_id, proposal_id=proposal_id)
        return self._proposal(row, customer_id=customer_id) if row else None

    def decision(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID
    ) -> DecisionRecord | None:
        row = (
            self.session.execute(
                text(
                    "SELECT id, customer_id, object_id, actor_id, action, payload, "
                    "occurred_at FROM governance.audit_events "
                    "WHERE customer_id = :customer_id AND object_type = :object_type "
                    "AND object_id = :object_id "
                    "AND action IN (:accepted, :rejected) "
                    "ORDER BY occurred_at, id LIMIT 1"
                ),
                {
                    "customer_id": customer_id,
                    "object_type": OBJECT_TYPE,
                    "object_id": proposal_id,
                    "accepted": ACCEPTED_ACTION,
                    "rejected": REJECTED_ACTION,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        record = cast(Mapping[str, Any], row)
        payload = cast(Mapping[str, Any], record["payload"] or {})
        return DecisionRecord(
            id=cast(uuid.UUID, record["id"]),
            customer_id=customer_id,
            proposal_id=proposal_id,
            reviewer_id=cast(uuid.UUID, record["actor_id"]),
            decision="ACCEPT" if str(record["action"]) == ACCEPTED_ACTION else "REJECT",
            expected_revision_id=uuid.UUID(str(payload["expectedRevisionId"])),
            decided_at=cast(datetime, record["occurred_at"]),
        )

    def append_decision(self, record: DecisionRecord) -> DecisionRecord:
        lock_decision(
            self.session,
            customer_id=record.customer_id,
            kind=OBJECT_TYPE,
            object_id=record.proposal_id,
        )
        if self.decision(
            customer_id=record.customer_id, proposal_id=record.proposal_id
        ) is not None:
            raise ConflictError("This proposal already has a decision")
        action = ACCEPTED_ACTION if record.decision == "ACCEPT" else REJECTED_ACTION
        event = record_audit(
            self.session,
            actor_id=record.reviewer_id,
            action=action,
            object_type=OBJECT_TYPE,
            object_id=record.proposal_id,
            customer_id=record.customer_id,
            payload={
                "decision": record.decision,
                "expectedRevisionId": str(record.expected_revision_id),
            },
        )
        decided_at = self.session.execute(
            text("SELECT occurred_at FROM governance.audit_events WHERE id = :id"),
            {"id": event.id},
        ).scalar_one()
        return DecisionRecord(
            id=event.id,
            customer_id=record.customer_id,
            proposal_id=record.proposal_id,
            reviewer_id=record.reviewer_id,
            decision=record.decision,
            expected_revision_id=record.expected_revision_id,
            decided_at=cast(datetime, decided_at),
        )

    def append_review_denied(
        self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID, reviewer_id: uuid.UUID
    ) -> uuid.UUID:
        """Commit the denial on its own connection; the 403 keeps the row.

        The request session is rolled back when ``ForbiddenError`` leaves the
        use case, so a row written on it would disappear. The event is therefore
        committed in a separate transaction (like ``ensure_customer_access``) and
        only then is the refusal raised by the caller.
        """
        bind = self.session.get_bind()
        if isinstance(bind, Engine):
            with Session(bind) as denial, denial.begin():
                denial.execute(
                    text("SELECT set_config('app.customer_ids', :ids, true)"),
                    {"ids": str(customer_id)},
                )
                event = record_audit(
                    denial,
                    actor_id=reviewer_id,
                    action=DENIED_ACTION,
                    object_type=OBJECT_TYPE,
                    object_id=proposal_id,
                    customer_id=customer_id,
                    payload={"reason": "author cannot review their own proposal"},
                )
                event_id = event.id
            return event_id
        event = record_audit(
            self.session,
            actor_id=reviewer_id,
            action=DENIED_ACTION,
            object_type=OBJECT_TYPE,
            object_id=proposal_id,
            customer_id=customer_id,
            payload={"reason": "author cannot review their own proposal"},
        )
        return event.id

    def lock(self, *, customer_id: uuid.UUID, proposal_id: uuid.UUID) -> None:
        lock_decision(
            self.session,
            customer_id=customer_id,
            kind=OBJECT_TYPE,
            object_id=proposal_id,
        )


class SqlCloudAuditSink:
    """Persist cloud-attempt audit as an append-only governance event.

    The payload is the frozen ``CloudModelAuditOut`` projection: alias, neutral
    model, status, counters, digest and attempts. Prompt text, the report body,
    the organization literal and the key are not fields of that DTO.
    """

    def __init__(self, session: Session, *, actor_id: uuid.UUID) -> None:
        self.session = session
        self.actor_id = actor_id

    def append(self, entry: CloudModelAuditOut) -> None:
        """Commit the attempt on its own connection.

        A route that raises or rolls back must not erase a KILLED/FAILED/OK
        audit row, so the event is written and committed separately when the
        store session is engine-bound (the production path).
        """
        bind = self.session.get_bind()
        if isinstance(bind, Engine):
            with Session(bind) as audit, audit.begin():
                audit.execute(
                    text("SELECT set_config('app.customer_ids', :ids, true)"),
                    {"ids": str(entry.customerId)},
                )
                record_audit(
                    audit,
                    actor_id=self.actor_id,
                    action="CLOUD_MODEL_EGRESS_AUDIT",
                    object_type="cloud_model_call",
                    object_id=entry.id,
                    customer_id=entry.customerId,
                    payload=entry.model_dump(mode="json"),
                )
            return
        record_audit(
            self.session,
            actor_id=self.actor_id,
            action="CLOUD_MODEL_EGRESS_AUDIT",
            object_type="cloud_model_call",
            object_id=entry.id,
            customer_id=entry.customerId,
            payload=entry.model_dump(mode="json"),
        )


# ---------------------------------------------------------------------------
# Bridge
# ---------------------------------------------------------------------------


class HypothesisBridge:
    """Consumes a linked report and creates one PROPOSED hypothesis per run."""

    def __init__(
        self,
        *,
        feed_reader: AuthorizedFeedReader,
        report_reader: TenantReportReader,
        registry: MetadataRegistry,
        model: HypothesisModelPort | None = None,
        model_factory: HypothesisModelFactory | None = None,
        store: HypothesisStore,
        clock: Callable[[], datetime] | None = None,
        budget: BudgetLimits | None = None,
    ) -> None:
        if (model is None) == (model_factory is None):
            raise ValueError("pass exactly one of model or model_factory")
        self.feed_reader = feed_reader
        self.report_reader = report_reader
        self.registry = registry
        self.model = model
        self.model_factory = model_factory
        self.store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self.budget = budget or DEFAULT_BUDGET

    def _model_for(self, api_key_ref: str | None) -> HypothesisModelPort:
        """One model per run; a factory always requires the analyst's own ref."""
        if self.model_factory is None:
            if api_key_ref is not None:
                raise ValidationError(
                    "a per-call key requires a model factory, not a shared model"
                )
            assert self.model is not None
            return self.model
        if not api_key_ref:
            raise ForbiddenError("Analyst API key is not configured")
        validate_api_key_ref(api_key_ref)
        return self.model_factory(api_key_ref)

    def read_feed_item(
        self, *, customer_id: uuid.UUID, feed_item_id: uuid.UUID, scope_key: str
    ) -> AuthorizedFeedItem:
        """The ``read_feed_item`` tool: tenant-scoped, zero raw output."""
        feed_item = self.feed_reader.item_for_customer(
            scope_key=scope_key,
            customer_id=customer_id,
            feed_item_id=feed_item_id,
        )
        if feed_item is None or feed_item.customer_id != customer_id:
            raise NotFoundError("Feed item not found")
        return feed_item

    def propose(
        self,
        *,
        customer_id: uuid.UUID,
        author_id: uuid.UUID,
        worker_id: uuid.UUID,
        feed_item_id: uuid.UUID,
        expected_definition_version: int,
        input_digest: str,
        scope_key: str,
        api_key_ref: str | None = None,
    ) -> HypothesisProposalOut:
        """Read the linked report and write exactly one ``PROPOSED`` proposal."""
        if not _DIGEST.fullmatch(input_digest):
            raise ValidationError("inputDigest must be a sha256 hex digest")
        if expected_definition_version < 1:
            raise ValidationError("expectedDefinitionVersion must be >= 1")

        existing = self.store.find(
            customer_id=customer_id,
            worker_id=worker_id,
            input_digest=input_digest,
            prompt_version=expected_definition_version,
        )
        if existing is not None:
            return _proposal_out(existing)

        # M9-05: the model and its per-call reference exist before the report is
        # read, so a keyless run never touches the tenant report projection.
        model = self._model_for(api_key_ref)

        feed_item = self.read_feed_item(
            customer_id=customer_id, feed_item_id=feed_item_id, scope_key=scope_key
        )
        if feed_item.report_id is None:
            raise NotFoundError("Report not found")

        report = self.report_reader.latest_for_customer(
            report_id=feed_item.report_id,
            customer_id=customer_id,
            scope_key=scope_key,
        )
        if report.customer_id != customer_id:
            raise NotFoundError("Report not found")

        techniques = report.technique_ids or feed_item.technique_ids
        technique = techniques[0] if techniques else None
        try:
            request = CloudHypothesisRequest(
                organizationName=self.registry.organization_alias(customer_id),
                logSourceTypes=list(
                    self.registry.connected_log_source_types(customer_id)
                ),
                fieldNames=list(self.registry.approved_field_names(customer_id)),
                techniqueId=technique,
            )
        except PydanticValidationError as exc:
            raise ValidationError("metadata is not safe for outbound egress") from exc
        assert_outbound_safe(request)

        response = model.complete_hypothesis(
            request, customer_id=customer_id, budget=self.budget
        )
        if not isinstance(response, CloudModelResponseRef):
            raise ValidationError("the model returned an unexpected object")

        hypothesis = response.text[:MAX_HYPOTHESIS]
        proposal_id = uuid.uuid4()
        proposal = StoredProposal(
            id=proposal_id,
            customer_id=customer_id,
            worker_id=worker_id,
            feed_item_id=feed_item_id,
            report_id=report.report_id,
            input_digest=input_digest,
            # Signature over the revision that was actually read through the
            # tenant-scoped function, not the processed feed item's digest: an
            # older link still signs the newest authorized revision.
            report_digest=hashlib.sha256(
                f"{report.report_id}:{report.report_revision_id}:{report.content_digest}".encode()
            ).hexdigest(),
            prompt_version=expected_definition_version,
            model=_model_ref(model),
            hypothesis_digest=hashlib.sha256(hypothesis.encode("utf-8")).hexdigest(),
            hypothesis=hypothesis,
            author_id=author_id,
            created_at=self._clock(),
            revision_id=proposal_id,
            content_digest=report.content_digest,
            link_digest=feed_item.content_digest,
            tokens=response.promptTokens + response.completionTokens,
            cost=response.costEstimate,
        )
        try:
            self.store.insert(proposal)
        except ConflictError:
            replay = self.store.find(
                customer_id=customer_id,
                worker_id=worker_id,
                input_digest=input_digest,
                prompt_version=expected_definition_version,
            )
            if replay is None:
                raise
            return _proposal_out(replay)
        return _proposal_out(proposal)

    def propose_hypothesis(
        self,
        *,
        customer_id: uuid.UUID,
        author_id: uuid.UUID,
        worker_id: uuid.UUID,
        feed_item_id: uuid.UUID,
        expected_definition_version: int,
        input_digest: str,
        scope_key: str,
        api_key_ref: str | None = None,
    ) -> HypothesisProposalOut:
        """The declared ``propose_hypothesis`` tool, wired by M8-E/M9-05."""
        return self.propose(
            customer_id=customer_id,
            author_id=author_id,
            worker_id=worker_id,
            feed_item_id=feed_item_id,
            expected_definition_version=expected_definition_version,
            input_digest=input_digest,
            scope_key=scope_key,
            api_key_ref=api_key_ref,
        )

    def decide(
        self,
        *,
        customer_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        reviewer_roles: Sequence[str],
        proposal_id: uuid.UUID,
        request: HypothesisDecisionRequest,
    ) -> HypothesisDecisionOut:
        """One append-only human decision under CAS; never mutates the proposal."""
        if "REVIEWER" not in set(reviewer_roles):
            raise ForbiddenError("REVIEWER role is required")
        if request.reviewerId is not None and request.reviewerId != reviewer_id:
            raise ForbiddenError("Reviewer identity does not match the caller")

        self.store.lock(customer_id=customer_id, proposal_id=proposal_id)
        proposal = self.store.get(customer_id=customer_id, proposal_id=proposal_id)
        if proposal is None:
            raise NotFoundError("Hypothesis proposal not found")
        if request.expectedRevisionId != proposal.revision_id:
            raise ConflictError("Stale proposal revision")
        if self.store.decision(customer_id=customer_id, proposal_id=proposal_id):
            raise ConflictError("This proposal already has a decision")
        if reviewer_id == proposal.author_id:
            self.store.append_review_denied(
                customer_id=customer_id,
                proposal_id=proposal_id,
                reviewer_id=reviewer_id,
            )
            raise ForbiddenError("The author cannot review their own proposal")

        record = self.store.append_decision(
            DecisionRecord(
                id=uuid.uuid4(),
                customer_id=customer_id,
                proposal_id=proposal_id,
                reviewer_id=reviewer_id,
                decision=request.decision,
                expected_revision_id=request.expectedRevisionId,
                decided_at=self._clock(),
            )
        )
        return HypothesisDecisionOut(
            proposalId=proposal_id,
            status="ACCEPTED" if record.decision == "ACCEPT" else "REJECTED",
            decision=record.decision,
            reviewerId=reviewer_id,
            auditId=record.id,
            decidedAt=record.decided_at,
        )


def _proposal_out(proposal: StoredProposal) -> HypothesisProposalOut:
    return HypothesisProposalOut(
        id=proposal.id,
        customerId=proposal.customer_id,
        feedItemId=proposal.feed_item_id,
        reportId=proposal.report_id,
        promptVersion=proposal.prompt_version,
        model=proposal.model,
        status=PROPOSED_STATUS,
        createdAt=proposal.created_at,
    )


def _model_ref(model: HypothesisModelPort) -> str:
    ref = getattr(model, "model_ref", DEFAULT_MODEL_REF)
    return str(ref)[:120] if ref else DEFAULT_MODEL_REF


__all__ = [
    "ACCEPTED_ACTION",
    "DEFAULT_BUDGET",
    "DEFAULT_MODEL_REF",
    "DENIED_ACTION",
    "LOG_SOURCE_TYPES",
    "OBJECT_TYPE",
    "PROPOSED_ACTION",
    "AuthorizedFeedItem",
    "AuthorizedFeedReader",
    "DecisionRecord",
    "HypothesisBridge",
    "HypothesisDecisionOut",
    "HypothesisDecisionRequest",
    "HypothesisModelFactory",
    "HypothesisProposalOut",
    "HypothesisProposalRequest",
    "HypothesisStore",
    "InMemoryHypothesisStore",
    "MetadataRegistry",
    "ReportContext",
    "ReportContextRef",
    "SqlAuthorizedFeedReader",
    "SqlCloudAuditSink",
    "SqlHypothesisStore",
    "SqlMetadataRegistry",
    "SqlTenantReportReader",
    "StoredProposal",
    "TenantReportReader",
    "extract_technique_ids",
    "proposal_context_ref",
]
