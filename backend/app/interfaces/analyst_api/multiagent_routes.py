"""Thin analyst routes for the M15 multi-agent surface (M15-07).

The router carries absolute customer paths and no `/api/analyst/v1` prefix: the
shared analyst router registers it once, so every path is
`/api/analyst/v1/customers/{customer_id}/multiagent/...`. Tenant scope comes only
from the path `{customer_id}` (`require_customer_access`); no DTO carries a
tenant id, and every read goes through the `0049` definer projections so the
database, not the caller, enforces the fence.

The surface is deliberately narrow (M15 spec section 6.2): profiles, provider
keys, the read-only tool catalog, candidate runs, the append-only execution
stream and per-agent memory. There is no `POST /execute`, no `POST /siem/*`, no
`PATCH`/`DELETE` on profiles, candidates or memory, and no `approve`; a profile
is approved only through `:decide` (`REVIEWER`, `lock_decision`, CAS) plus an
append-only `governance.audit_events` row. A provider key never leaves the
Vault: the write returns a `vault://` reference and an opaque mask, and the read
returns only `apiKeyRefPresent` + `keyMask`.

The heavy lifting lives in `app.modules.multiagent` and `app.modules.agents`;
these handlers translate HTTP only.
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ErrorEnvelope,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
)
from app.core.locking import lock_decision
from app.core.logging import get_correlation_id
from app.core.policy import require_customer_access, require_role
from app.integrations.vault_writer import VaultWriter
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.agents.definitions import assert_definition_approved
from app.modules.agents.workers import BudgetLimits
from app.modules.audit.service import record as record_audit
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    BudgetSpec,
    RelevanceAssessment,
    RunContext,
    RunContextTrigger,
    Scope,
    TriggerRef,
    digest_body,
    trigger_digest,
)
from app.modules.hunting.hunt_card_generator import HuntReportRevision
from app.modules.multiagent.candidate_promotion import (
    CandidateValidationOut,
    PromotionContext,
    promote_candidates,
)
from app.modules.multiagent.consolidation import ConsolidationOut
from app.modules.multiagent.contracts import (
    DIGEST_PATTERN,
    AgentProfileIn,
    AgentSpecialty,
    CandidateClass,
    ProviderAlias,
    ProviderKeyIn,
    ProviderKeyOut,
    ValidationStatus,
)
from app.modules.multiagent.keys import (
    SqlProviderKeyAuditSink,
    SqlProviderKeyStore,
    write_provider_key,
)
from app.modules.multiagent.memory import (
    MemoryEntryType,
    retention_cutoff,
)
from app.modules.multiagent.store import (
    ExecutionEvent,
    SqlAgentMemoryStore,
    SqlOrchestratorStore,
    WorkerTaskOut,
    order_execution_events,
)
from app.modules.multiagent.tool_schemas import (
    ROLE_SPECIALTY_TOOLS,
    TOOL_ARGUMENT_SCHEMAS,
    TOOL_NAMES,
    ToolName,
)
from app.modules.multiagent.yaml_snapshot import (
    PinnedInventory,
    PinnedPir,
    PinnedReport,
    render_yaml_snapshot,
)

router = APIRouter(tags=["multiagent"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}

PROFILE_STATUS = Literal["PROPOSED", "APPROVED"]
RUN_STATUS = Literal[
    "QUEUED",
    "RUNNING",
    "CONSOLIDATING",
    "AWAITING_H1",
    "REJECTED",
    "FAILED",
    "CANCELLED",
]
DECISION = Literal["ACCEPT", "REJECT"]

PROFILE_APPROVED_ACTION = "AGENT_PROFILE_APPROVED"
PROFILE_REJECTED_ACTION = "AGENT_PROFILE_REJECTED"
PROFILE_DENIED_ACTION = "AGENT_PROFILE_REVIEW_DENIED"
MEMORY_READ_ACTION = "AGENT_MEMORY_READ"
TOOL_CATALOG_VERSION = "chokepoints-v1"
MAX_RATIONALE = 2000
MAX_RUN_PROFILES = 4
MAX_PROMOTE_CANDIDATES = 64
RUN_ENABLED_ENV = "HARNESS_HYPOTHESIS_MULTIAGENT"
_APPROVED_ACTION = PROFILE_APPROVED_ACTION
_REJECTED_ACTION = PROFILE_REJECTED_ACTION
_ACTION_STATUS: dict[str, PROFILE_STATUS] = {
    PROFILE_APPROVED_ACTION: "APPROVED",
    PROFILE_REJECTED_ACTION: "PROPOSED",
}
_TECHNIQUE_IN_TEXT = re.compile(r"T\d{4}(?:\.\d{3})?")

_TOOL_DESCRIPTIONS: Mapping[ToolName, str] = {
    "extract_ttps": "Extract ATT&CK technique identifiers from bounded text.",
    "map_to_attck": "Resolve technique identifiers against the pinned ATT&CK catalog.",
    "check_telemetry_coverage": (
        "Assess telemetry requirements against the pinned tenant inventory."
    ),
    "draft_aql": "Draft a read-only AQL candidate for static checking.",
    "find_chokepoints": "List the pinned chokepoint catalog for the tenant.",
}


class AgentProfileOut(BaseModel):
    """A profile read model: the row plus its definition name and decision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)
    definitionId: uuid.UUID
    definitionVersion: int = Field(ge=1)
    roleSpecialty: AgentSpecialty
    providerAlias: ProviderAlias
    status: PROFILE_STATUS
    approvedBy: uuid.UUID | None = None
    routingPolicy: Mapping[str, Any]
    memoryPolicy: Mapping[str, Any]
    createdAt: datetime


class ProfileDecisionIn(BaseModel):
    """One human decision on a profile version under CAS."""

    model_config = ConfigDict(extra="forbid")

    expectedVersion: int = Field(ge=1)
    decision: DECISION
    rationale: str = Field(default="", max_length=MAX_RATIONALE)


class CandidateRunIn(BaseModel):
    """A run request over pinned revisions; the tenant comes from the path only.

    The budget field is named ``budgetLimits`` (not ``budget``) because the
    analyst contract reserves the operator-only property name ``budget``
    (``test_analyst_contract_has_no_operator_surface``); the value is the same
    ``BudgetLimits`` component the agent worker surface already exposes.
    """

    model_config = ConfigDict(extra="forbid")

    reportRevisionId: uuid.UUID
    inventoryRevisionId: uuid.UUID
    pirRevisionId: uuid.UUID
    profileIds: tuple[uuid.UUID, ...] = Field(min_length=1, max_length=MAX_RUN_PROFILES)
    budgetLimits: BudgetLimits


class CandidateRunOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    status: RUN_STATUS
    yamlSnapshotDigest: str = Field(pattern=DIGEST_PATTERN)
    createdAt: datetime


class CandidateOut(BaseModel):
    """A stored candidate read model; no raw report text and no tenant id."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    techniqueId: str
    hypothesisClass: CandidateClass
    statement: str
    quoteSpans: tuple[str, ...]
    validationStatus: ValidationStatus
    reasonCodes: tuple[str, ...]
    assessmentDigest: str | None = None
    promotedArtifactId: uuid.UUID | None = None


class ModelCallSummaryOut(BaseModel):
    """Aggregate model-call cost only: no key reference, no prompt or answer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    count: int = Field(ge=0)
    promptTokens: int = Field(ge=0)
    completionTokens: int = Field(ge=0)
    costEstimate: float = Field(ge=0)
    statuses: tuple[str, ...]


class CandidateRunDetailOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    status: RUN_STATUS
    yamlSnapshotDigest: str = Field(pattern=DIGEST_PATTERN)
    routingSnapshot: Mapping[str, Any]
    tasks: tuple[WorkerTaskOut, ...]
    candidates: tuple[CandidateOut, ...]
    consolidation: ConsolidationOut | None = None
    modelCalls: ModelCallSummaryOut


class PromoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRunDigest: str = Field(pattern=DIGEST_PATTERN)
    candidateIds: tuple[uuid.UUID, ...] = Field(
        min_length=1, max_length=MAX_PROMOTE_CANDIDATES
    )


class PromotionOut(BaseModel):
    """The deterministic promotion result: an S2 artifact, never an H1 decision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    artifactId: uuid.UUID
    artifactDigest: str = Field(pattern=DIGEST_PATTERN)
    promotedCount: int = Field(ge=0)
    rejected: tuple[CandidateValidationOut, ...]


class AgentMemoryOut(BaseModel):
    """One memory row; no tenant id and no author id leave the tenant fence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    agentProfileId: uuid.UUID
    profileVersion: int = Field(ge=1)
    candidateRunId: uuid.UUID | None = None
    entryType: MemoryEntryType
    contentDigest: str = Field(pattern=DIGEST_PATTERN)
    payload: Mapping[str, Any]
    createdAt: datetime


class ToolDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: ToolName
    description: str = Field(min_length=1, max_length=200)
    argumentSchema: Mapping[str, Any]
    roles: tuple[str, ...]
    catalogVersion: str = Field(min_length=1, max_length=64)


class ProviderKeyEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    providerAlias: ProviderAlias
    apiKeyRefPresent: bool
    keyMask: str = Field(min_length=1, max_length=32)


class ProviderKeysOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    userId: uuid.UUID
    entries: tuple[ProviderKeyEntry, ...]


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _run_enabled() -> bool:
    """The fail-safe feature guard: only an explicit truthy value enables runs."""
    raw = os.environ.get(RUN_ENABLED_ENV, "").strip().lower()
    return raw in {"1", "true", "on", "yes"}


def _record_self_review_denial(
    request: Request,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    profile_id: uuid.UUID,
) -> None:
    """Persist the denial on its own connection; the request transaction rolls back."""
    engine = getattr(request.app.state, "denial_engine", None)
    if engine is None:
        return
    with Session(engine) as denial, denial.begin():
        denial.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer_id)},
        )
        denial.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "correlation_id, payload) VALUES "
                "(:id, :actor_id, :action, 'agent_profile', :object_id, "
                ":customer_id, :correlation_id, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": identity.user_id,
                "action": PROFILE_DENIED_ACTION,
                "object_id": profile_id,
                "customer_id": customer_id,
                "correlation_id": get_correlation_id() or "-",
                "payload": '{"reason": "author_self_review_denied"}',
            },
        )


def _profile_rows(
    session: Session,
    customer_id: uuid.UUID,
    *,
    profile_id: uuid.UUID | None = None,
) -> Sequence[Mapping[Any, Any]]:
    return (
        session.execute(
            text(
                "SELECT p.profile_id, p.version, p.definition_id, p.definition_version, "
                "p.role_specialty, p.provider_alias, p.routing_policy, p.memory_policy, "
                "p.created_by, p.created_at, d.name AS definition_name "
                "FROM multiagent.authorized_profiles(CAST(:ids AS uuid[])) p "
                "LEFT JOIN agents.agent_definitions d "
                "  ON d.customer_id = p.customer_id "
                " AND d.definition_id = p.definition_id "
                " AND d.version = p.definition_version "
                "WHERE (CAST(:profile_id AS uuid) IS NULL "
                "OR p.profile_id = CAST(:profile_id AS uuid)) "
                "ORDER BY p.profile_id, p.version DESC"
            ),
            {"ids": [customer_id], "profile_id": profile_id},
        )
        .mappings()
        .all()
    )


def _profile_row(
    session: Session, customer_id: uuid.UUID, profile_id: uuid.UUID, version: int | None
) -> Mapping[Any, Any] | None:
    rows = _profile_rows(session, customer_id, profile_id=profile_id)
    if version is None:
        return rows[0] if rows else None
    for row in rows:
        if int(row["version"]) == version:
            return row
    return None


def _profile_decisions(
    session: Session, customer_id: uuid.UUID, profile_id: uuid.UUID
) -> dict[int, tuple[PROFILE_STATUS, uuid.UUID | None]]:
    rows = (
        session.execute(
            text(
                "SELECT action, actor_id, payload->>'version' AS version "
                "FROM governance.audit_events "
                "WHERE customer_id = :customer_id "
                "AND object_type = 'agent_profile' AND object_id = :object_id "
                "AND action IN (:approved, :rejected) "
                "ORDER BY occurred_at, id"
            ),
            {
                "customer_id": customer_id,
                "object_id": profile_id,
                "approved": _APPROVED_ACTION,
                "rejected": _REJECTED_ACTION,
            },
        )
        .mappings()
        .all()
    )
    latest: dict[int, tuple[PROFILE_STATUS, uuid.UUID | None]] = {}
    for row in rows:
        raw_version = row["version"]
        if raw_version is None:
            continue
        status = _ACTION_STATUS.get(str(row["action"]))
        if status is None:
            continue
        latest[int(raw_version)] = (status, cast(uuid.UUID, row["actor_id"]))
    return latest


def _profile_out(
    row: Mapping[Any, Any],
    decisions: Mapping[int, tuple[PROFILE_STATUS, uuid.UUID | None]],
) -> AgentProfileOut:
    version = int(row["version"])
    status, approved_by = decisions.get(version, ("PROPOSED", None))
    name = row["definition_name"]
    return AgentProfileOut(
        id=cast(uuid.UUID, row["profile_id"]),
        version=version,
        name=str(name) if name is not None else f"profile-{row['profile_id']}",
        definitionId=cast(uuid.UUID, row["definition_id"]),
        definitionVersion=int(row["definition_version"]),
        roleSpecialty=cast(AgentSpecialty, str(row["role_specialty"])),
        providerAlias=cast(ProviderAlias, str(row["provider_alias"])),
        status=status,
        approvedBy=approved_by,
        routingPolicy=cast(Mapping[str, Any], row["routing_policy"]),
        memoryPolicy=cast(Mapping[str, Any], row["memory_policy"]),
        createdAt=cast(datetime, row["created_at"]),
    )


@router.post(
    "/customers/{customer_id}/multiagent/profiles",
    response_model=AgentProfileOut,
    status_code=201,
    responses=RESPONSES,
)
def create_profile(
    customer_id: uuid.UUID,
    body: AgentProfileIn,
    identity: IdentityDep,
    session: SessionDep,
) -> AgentProfileOut:
    """Propose a profile over an APPROVED definition version (always PROPOSED)."""
    _ids(identity, customer_id)
    assert_definition_approved(
        session,
        customer_id=customer_id,
        definition_id=body.definitionId,
        version=body.definitionVersion,
    )
    profile_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO multiagent.agent_profiles ("
            "customer_id, profile_id, version, definition_id, definition_version, "
            "role_specialty, provider_alias, routing_policy, memory_policy, created_by) "
            "VALUES (CAST(:customer_id AS uuid), CAST(:profile_id AS uuid), 1, "
            "CAST(:definition_id AS uuid), :definition_version, :role_specialty, "
            ":provider_alias, CAST(:routing_policy AS jsonb), "
            "CAST(:memory_policy AS jsonb), CAST(:created_by AS uuid))"
        ),
        {
            "customer_id": customer_id,
            "profile_id": profile_id,
            "definition_id": body.definitionId,
            "definition_version": body.definitionVersion,
            "role_specialty": body.roleSpecialty,
            "provider_alias": body.providerAlias,
            "routing_policy": _json(body.routingPolicy),
            "memory_policy": _json(body.memoryPolicy),
            "created_by": identity.user_id,
        },
    )
    row = _profile_row(session, customer_id, profile_id, 1)
    if row is None:
        raise RuntimeError("the profile was not readable after insert")
    return _profile_out(row, {})


@router.get(
    "/customers/{customer_id}/multiagent/profiles",
    response_model=list[AgentProfileOut],
    responses=RESPONSES,
)
def list_profiles(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[AgentProfileOut]:
    _ids(identity, customer_id)
    latest: dict[uuid.UUID, Mapping[Any, Any]] = {}
    for row in _profile_rows(session, customer_id):
        latest.setdefault(cast(uuid.UUID, row["profile_id"]), row)
    return [
        _profile_out(row, _profile_decisions(session, customer_id, profile_id))
        for profile_id, row in latest.items()
    ]


@router.post(
    "/customers/{customer_id}/multiagent/profiles/{profile_id}:decide",
    response_model=AgentProfileOut,
    responses=RESPONSES,
)
def decide_profile(
    customer_id: uuid.UUID,
    profile_id: uuid.UUID,
    body: ProfileDecisionIn,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> AgentProfileOut:
    """Approve or reject one profile version under CAS; the author may not decide."""
    _ids(identity, customer_id)
    require_role(identity, "REVIEWER")
    lock_decision(
        session,
        customer_id=customer_id,
        kind="agent_profile",
        object_id=profile_id,
    )
    row = _profile_row(session, customer_id, profile_id, None)
    if row is None:
        raise NotFoundError("Agent profile not found")
    if int(row["version"]) != body.expectedVersion:
        raise ConflictError(message="Stale profile version")
    author = cast(uuid.UUID, row["created_by"])
    if author == identity.user_id:
        _record_self_review_denial(
            request, identity, customer_id=customer_id, profile_id=profile_id
        )
        raise ForbiddenError("The author cannot review their own profile")
    decisions = _profile_decisions(session, customer_id, profile_id)
    if body.expectedVersion in decisions:
        raise ConflictError(message="This profile version already has a decision")
    action = PROFILE_APPROVED_ACTION if body.decision == "ACCEPT" else PROFILE_REJECTED_ACTION
    record_audit(
        session,
        actor_id=identity.user_id,
        action=action,
        object_type="agent_profile",
        object_id=profile_id,
        customer_id=customer_id,
        payload={
            "version": body.expectedVersion,
            "decision": body.decision,
            "rationale": body.rationale,
            "authorId": str(author),
        },
    )
    updated = _profile_decisions(session, customer_id, profile_id)
    return _profile_out(row, updated)


def get_vault_writer(request: Request) -> VaultWriter | None:
    """The deployment writer, or ``None``: never a database fallback."""
    return cast(
        VaultWriter | None, getattr(request.app.state, "vault_writer", None)
    )


@router.post(
    "/customers/{customer_id}/multiagent/provider-keys",
    response_model=ProviderKeyOut,
    status_code=201,
    responses=RESPONSES,
)
def write_key(
    customer_id: uuid.UUID,
    body: ProviderKeyIn,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> ProviderKeyOut:
    """Store the caller's provider key in the Vault; only ref + mask come back."""
    _ids(identity, customer_id)
    vault = get_vault_writer(request)
    if vault is None:
        raise ServiceUnavailableError("Vault is not configured")
    out = write_provider_key(
        store=SqlProviderKeyStore(session),
        audit=SqlProviderKeyAuditSink(session, actor_id=identity.user_id),
        vault=vault,
        customer_id=customer_id,
        user_id=identity.user_id,
        body=body,
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/multiagent/provider-keys",
    response_model=ProviderKeysOut,
    responses=RESPONSES,
)
def list_keys(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> ProviderKeysOut:
    """The caller's own key references only; the raw `api_key_ref` never leaves."""
    _ids(identity, customer_id)
    rows = (
        session.execute(
            text(
                "SELECT provider_alias, api_key_ref_present, key_mask "
                "FROM multiagent.authorized_provider_keys(CAST(:ids AS uuid[])) "
                "WHERE user_id = CAST(:user_id AS uuid) "
                "ORDER BY provider_alias"
            ),
            {"ids": [customer_id], "user_id": identity.user_id},
        )
        .mappings()
        .all()
    )
    return ProviderKeysOut(
        customerId=customer_id,
        userId=identity.user_id,
        entries=tuple(
            ProviderKeyEntry(
                providerAlias=cast(ProviderAlias, str(row["provider_alias"])),
                apiKeyRefPresent=bool(row["api_key_ref_present"]),
                keyMask=str(row["key_mask"]),
            )
            for row in rows
        ),
    )


@router.get(
    "/customers/{customer_id}/multiagent/tools",
    response_model=list[ToolDescriptor],
    responses=RESPONSES,
)
def list_tools(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[ToolDescriptor]:
    """The closed, read-only tool catalog; human-only tools are never listed."""
    del session
    _ids(identity, customer_id)
    return [
        ToolDescriptor(
            name=name,
            description=_TOOL_DESCRIPTIONS[name],
            argumentSchema=TOOL_ARGUMENT_SCHEMAS[name],
            roles=tuple(
                sorted(
                    role
                    for role, tools in ROLE_SPECIALTY_TOOLS.items()
                    if name in tools
                )
            ),
            catalogVersion=TOOL_CATALOG_VERSION,
        )
        for name in TOOL_NAMES
    ]


def _pinned_report(
    session: Session, customer_id: uuid.UUID, report_revision_id: uuid.UUID
) -> tuple[HuntReportRevision, PinnedReport]:
    found = (
        session.execute(
            text(
                "SELECT report_id FROM intelligence.authorized_report_feed() "
                "WHERE report_revision_id = CAST(:rev AS uuid)"
            ),
            {"rev": report_revision_id},
        )
        .mappings()
        .first()
    )
    if found is None:
        raise NotFoundError("Report revision not found")
    report_id = cast(uuid.UUID, found["report_id"])
    row = (
        session.execute(
            text(
                "SELECT report_id, report_revision_id, revision_no, title, summary, "
                "affected_platforms, applicability, sectors, geography, content_digest "
                "FROM intelligence.authorized_latest_report("
                "CAST(:report AS uuid), CAST(:ids AS uuid[]))"
            ),
            {"report": report_id, "ids": [customer_id]},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("Report revision not found")
    if cast(uuid.UUID, row["report_revision_id"]) != report_revision_id:
        raise ConflictError(message="Stale report revision")
    revision = HuntReportRevision(
        report_id=cast(uuid.UUID, row["report_id"]),
        report_revision_id=cast(uuid.UUID, row["report_revision_id"]),
        revision_no=int(row["revision_no"]),
        report_digest=str(row["content_digest"]),
        title=str(row["title"]),
        body=str(row["summary"]),
        affected_platforms=tuple(
            str(item) for item in cast(Sequence[str], row["affected_platforms"] or ())
        ),
        applicability=str(row["applicability"]),
        sectors=tuple(str(item) for item in cast(Sequence[str], row["sectors"] or ())),
        geography=tuple(
            str(item) for item in cast(Sequence[str], row["geography"] or ())
        ),
    )
    pinned = PinnedReport(
        revisionId=revision.report_revision_id,
        digest=revision.report_digest,
        version=revision.revision_no,
        logSourceTypes=tuple(_tokens(revision.affected_platforms)),
    )
    return revision, pinned


def _pinned_inventory(
    session: Session, customer_id: uuid.UUID, inventory_revision_id: uuid.UUID
) -> tuple[Mapping[str, Any], PinnedInventory]:
    row = (
        session.execute(
            text(
                "SELECT id, revision_no, content, content_digest "
                "FROM customers.inventory_revisions "
                "WHERE customer_id = CAST(:cid AS uuid) AND id = CAST(:rev AS uuid)"
            ),
            {"cid": customer_id, "rev": inventory_revision_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("Inventory revision not found")
    content = dict(cast(Mapping[str, Any], row["content"]))
    pinned = PinnedInventory(
        revisionId=cast(uuid.UUID, row["id"]),
        digest=str(row["content_digest"]),
        version=int(row["revision_no"]),
        logSourceTypes=tuple(_inventory_sources(content)),
        fieldNames=tuple(_inventory_fields(content)),
    )
    return content, pinned


def _pinned_pir(
    session: Session, customer_id: uuid.UUID, pir_revision_id: uuid.UUID
) -> PinnedPir:
    row = (
        session.execute(
            text(
                "SELECT id, revision_no, content, content_digest "
                "FROM customers.pir_revisions "
                "WHERE customer_id = CAST(:cid AS uuid) AND id = CAST(:rev AS uuid)"
            ),
            {"cid": customer_id, "rev": pir_revision_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("PIR revision not found")
    content = dict(cast(Mapping[str, Any], row["content"]))
    return PinnedPir(
        revisionId=cast(uuid.UUID, row["id"]),
        digest=str(row["content_digest"]),
        version=int(row["revision_no"]),
        priorities=tuple(_pir_priorities(content)),
    )


def _validate_profiles(
    session: Session, customer_id: uuid.UUID, profile_ids: Sequence[uuid.UUID]
) -> None:
    known = {
        cast(uuid.UUID, row["profile_id"])
        for row in _profile_rows(session, customer_id)
    }
    missing = [str(profile_id) for profile_id in profile_ids if profile_id not in known]
    if missing:
        raise NotFoundError("Agent profile not found")


def _requested_profiles(profile_ids: Sequence[uuid.UUID]) -> list[str]:
    """The canonical, order-free profile selection persisted with the run.

    The routing is a pure function of the profile *set* (``plan_routes`` is
    order-independent), so the stored selection is sorted: the same set always
    serializes to the same bytes and the same idempotency key.
    """
    return sorted(str(profile_id) for profile_id in profile_ids)


def _profiles_json(profiles: Sequence[str]) -> str:
    import json

    return json.dumps(list(profiles), separators=(",", ":"), ensure_ascii=False)


@router.post(
    "/customers/{customer_id}/multiagent/runs",
    response_model=CandidateRunOut,
    status_code=201,
    responses=RESPONSES,
)
def create_run(
    customer_id: uuid.UUID,
    body: CandidateRunIn,
    identity: IdentityDep,
    session: SessionDep,
) -> CandidateRunOut:
    """Create (or idempotently return) one candidate run over pinned revisions."""
    if not _run_enabled():
        raise ServiceUnavailableError("Multi-agent hypothesis runs are not enabled")
    _ids(identity, customer_id)
    _validate_profiles(session, customer_id, body.profileIds)
    requested = _requested_profiles(body.profileIds)
    requested_json = _profiles_json(requested)
    report, pinned_report = _pinned_report(
        session, customer_id, body.reportRevisionId
    )
    inventory_content, pinned_inventory = _pinned_inventory(
        session, customer_id, body.inventoryRevisionId
    )
    del inventory_content
    pinned_pir = _pinned_pir(session, customer_id, body.pirRevisionId)
    snapshot = render_yaml_snapshot(
        customer_id=customer_id,
        report=pinned_report,
        inventory=pinned_inventory,
        pir=pinned_pir,
    )
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {
            "key": (
                f"multiagent-run:{customer_id}:{report.report_revision_id}:"
                f"{snapshot.digest}:{requested_json}"
            )
        },
    )
    existing = (
        session.execute(
            text(
                "SELECT id, status, yaml_snapshot_digest, created_at "
                "FROM multiagent.authorized_candidate_runs(CAST(:ids AS uuid[])) "
                "WHERE report_revision_id = CAST(:rev AS uuid) "
                "AND yaml_snapshot_digest = :digest "
                "AND routing_snapshot -> 'requestedProfileIds' = CAST(:profiles AS jsonb) "
                "ORDER BY created_at, id LIMIT 1"
            ),
            {
                "ids": [customer_id],
                "rev": report.report_revision_id,
                "digest": snapshot.digest,
                "profiles": requested_json,
            },
        )
        .mappings()
        .first()
    )
    if existing is not None:
        return CandidateRunOut(
            id=cast(uuid.UUID, existing["id"]),
            status=cast(RUN_STATUS, str(existing["status"])),
            yamlSnapshotDigest=str(existing["yaml_snapshot_digest"]),
            createdAt=cast(datetime, existing["created_at"]),
        )
    run_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO multiagent.candidate_runs ("
            "id, customer_id, analyst_id, report_revision_id, report_digest, "
            "inventory_revision_id, inventory_digest, pir_revision_id, pir_digest, "
            "yaml_snapshot_digest, status, routing_snapshot, budget) VALUES ("
            "CAST(:id AS uuid), CAST(:customer_id AS uuid), CAST(:analyst_id AS uuid), "
            "CAST(:report_revision_id AS uuid), :report_digest, "
            "CAST(:inventory_revision_id AS uuid), :inventory_digest, "
            "CAST(:pir_revision_id AS uuid), :pir_digest, :yaml_digest, 'QUEUED', "
            "CAST(:routing_snapshot AS jsonb), CAST(:budget AS jsonb))"
        ),
        {
            "id": run_id,
            "customer_id": customer_id,
            "analyst_id": identity.user_id,
            "report_revision_id": report.report_revision_id,
            "report_digest": report.report_digest,
            "inventory_revision_id": pinned_inventory.revisionId,
            "inventory_digest": pinned_inventory.digest,
            "pir_revision_id": pinned_pir.revisionId,
            "pir_digest": pinned_pir.digest,
            "yaml_digest": snapshot.digest,
            "routing_snapshot": _json({"requestedProfileIds": requested}),
            "budget": _json(body.budgetLimits.model_dump(mode="json")),
        },
    )
    row = (
        session.execute(
            text(
                "SELECT id, status, yaml_snapshot_digest, created_at "
                "FROM multiagent.authorized_candidate_runs(CAST(:ids AS uuid[])) "
                "WHERE id = CAST(:id AS uuid)"
            ),
            {"ids": [customer_id], "id": run_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise RuntimeError("the candidate run was not readable after insert")
    return CandidateRunOut(
        id=cast(uuid.UUID, row["id"]),
        status=cast(RUN_STATUS, str(row["status"])),
        yamlSnapshotDigest=str(row["yaml_snapshot_digest"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def _run_row(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> Mapping[Any, Any]:
    row = (
        session.execute(
            text(
                "SELECT id, report_revision_id, report_digest, inventory_revision_id, "
                "inventory_digest, pir_revision_id, pir_digest, yaml_snapshot_digest, "
                "status, routing_snapshot, budget, created_at "
                "FROM multiagent.authorized_candidate_runs(CAST(:ids AS uuid[])) "
                "WHERE id = CAST(:run AS uuid)"
            ),
            {"ids": [customer_id], "run": run_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFoundError("Candidate run not found")
    return row


def _task_outs(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> tuple[WorkerTaskOut, ...]:
    store = SqlOrchestratorStore(session)
    events = store.list_task_events(customer_id=customer_id, candidate_run_id=run_id)
    return tuple(
        WorkerTaskOut(
            id=event.id,
            candidateRunId=event.candidateRunId,
            roleSpecialty=_task_specialty(session, customer_id, event.id),
            status=cast(Any, event.status),
            tokens=0,
            cost=0.0,
            resultDigest=event.digest,
            reasonCode=event.reasonCode,
        )
        for event in events
    )


def _task_specialty(
    session: Session, customer_id: uuid.UUID, task_id: uuid.UUID
) -> AgentSpecialty:
    value = session.execute(
        text(
            "SELECT role_specialty FROM multiagent.authorized_worker_tasks("
            "CAST(:ids AS uuid[])) WHERE id = CAST(:task AS uuid)"
        ),
        {"ids": [customer_id], "task": task_id},
    ).scalar()
    return cast(AgentSpecialty, str(value))


def _candidate_outs(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> tuple[CandidateOut, ...]:
    rows = (
        session.execute(
            text(
                "SELECT id, technique_id, hypothesis_class, candidate_body, "
                "validation_status, reason_codes, assessment_digest, promoted_artifact_id "
                "FROM multiagent.authorized_candidates(CAST(:ids AS uuid[])) "
                "WHERE candidate_run_id = CAST(:run AS uuid) "
                "ORDER BY created_at, id"
            ),
            {"ids": [customer_id], "run": run_id},
        )
        .mappings()
        .all()
    )
    return tuple(_candidate_out(row) for row in rows)


def _candidate_out(row: Mapping[Any, Any]) -> CandidateOut:
    body = cast(Mapping[str, Any], row["candidate_body"])
    statement = body.get("statement")
    quote_spans = body.get("quoteSpans")
    return CandidateOut(
        id=cast(uuid.UUID, row["id"]),
        techniqueId=str(row["technique_id"]),
        hypothesisClass=cast(CandidateClass, str(row["hypothesis_class"])),
        statement=str(statement) if statement is not None else "",
        quoteSpans=tuple(str(item) for item in cast(Sequence[str], quote_spans or ())),
        validationStatus=cast(ValidationStatus, str(row["validation_status"])),
        reasonCodes=tuple(
            str(item) for item in cast(Sequence[str], row["reason_codes"] or ())
        ),
        assessmentDigest=(
            None if row["assessment_digest"] is None else str(row["assessment_digest"])
        ),
        promotedArtifactId=(
            None
            if row["promoted_artifact_id"] is None
            else cast(uuid.UUID, row["promoted_artifact_id"])
        ),
    )


def _model_call_summary(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> ModelCallSummaryOut:
    rows = (
        session.execute(
            text(
                "SELECT status, prompt_tokens, completion_tokens, cost_estimate "
                "FROM multiagent.authorized_model_calls(CAST(:ids AS uuid[])) "
                "WHERE candidate_run_id = CAST(:run AS uuid)"
            ),
            {"ids": [customer_id], "run": run_id},
        )
        .mappings()
        .all()
    )
    return ModelCallSummaryOut(
        count=len(rows),
        promptTokens=sum(int(row["prompt_tokens"]) for row in rows),
        completionTokens=sum(int(row["completion_tokens"]) for row in rows),
        costEstimate=sum(float(row["cost_estimate"]) for row in rows),
        statuses=tuple(sorted({str(row["status"]) for row in rows})),
    )


def _consolidation_out(
    session: Session, customer_id: uuid.UUID, run_id: uuid.UUID
) -> ConsolidationOut | None:
    row = (
        session.execute(
            text(
                "SELECT strategy, selected_candidate_ids, rejected_candidate_ids, "
                "output_digest FROM multiagent.authorized_consolidations("
                "CAST(:ids AS uuid[])) WHERE candidate_run_id = CAST(:run AS uuid)"
            ),
            {"ids": [customer_id], "run": run_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return ConsolidationOut(
        customerId=customer_id,
        candidateRunId=run_id,
        strategy=cast(Any, str(row["strategy"])),
        selected=tuple(
            str(item)
            for item in cast(Sequence[uuid.UUID], row["selected_candidate_ids"] or ())
        ),
        rejected=tuple(
            str(item)
            for item in cast(Sequence[uuid.UUID], row["rejected_candidate_ids"] or ())
        ),
        reasonNotes=(),
        outputDigest=str(row["output_digest"]),
    )


@router.get(
    "/customers/{customer_id}/multiagent/runs/{run_id}",
    response_model=CandidateRunDetailOut,
    responses=RESPONSES,
)
def get_run(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> CandidateRunDetailOut:
    """The definer projections only: no raw logs, no keys, no report text."""
    _ids(identity, customer_id)
    row = _run_row(session, customer_id, run_id)
    return CandidateRunDetailOut(
        id=cast(uuid.UUID, row["id"]),
        status=cast(RUN_STATUS, str(row["status"])),
        yamlSnapshotDigest=str(row["yaml_snapshot_digest"]),
        routingSnapshot=cast(Mapping[str, Any], row["routing_snapshot"]),
        tasks=_task_outs(session, customer_id, run_id),
        candidates=_candidate_outs(session, customer_id, run_id),
        consolidation=_consolidation_out(session, customer_id, run_id),
        modelCalls=_model_call_summary(session, customer_id, run_id),
    )


@router.get(
    "/customers/{customer_id}/multiagent/runs/{run_id}/stream",
    response_model=list[ExecutionEvent],
    responses=RESPONSES,
)
def run_stream(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> list[ExecutionEvent]:
    """The append-only execution stream: ordered `(created_at, id)`, no polling."""
    _ids(identity, customer_id)
    _run_row(session, customer_id, run_id)
    store = SqlOrchestratorStore(session)
    memory = SqlAgentMemoryStore(session)
    task_events = store.list_task_events(
        customer_id=customer_id, candidate_run_id=run_id
    )
    memory_events = tuple(
        ExecutionEvent(
            id=entry.id,
            candidateRunId=run_id,
            eventType="MEMORY",
            status=entry.entryType,
            reasonCode=None,
            digest=entry.contentDigest,
            createdAt=entry.createdAt,
        )
        for entry in memory.list_for_run(customer_id=customer_id, candidate_run_id=run_id)
    )
    return list(order_execution_events((*task_events, *memory_events)))


@router.get(
    "/customers/{customer_id}/multiagent/memory",
    response_model=list[AgentMemoryOut],
    responses=RESPONSES,
)
def list_memory(
    customer_id: uuid.UUID,
    profile_id: Annotated[uuid.UUID, Query(alias="profileId")],
    profile_version: Annotated[int, Query(alias="profileVersion", ge=1)],
    identity: IdentityDep,
    session: SessionDep,
) -> list[AgentMemoryOut]:
    """One profile's retained memory window; the access is audited."""
    _ids(identity, customer_id)
    store = SqlAgentMemoryStore(session)
    entries = store.list_for_profile(
        customer_id=customer_id,
        agent_profile_id=profile_id,
        profile_version=profile_version,
        since=retention_cutoff(datetime.now(UTC)),
    )
    record_audit(
        session,
        actor_id=identity.user_id,
        action=MEMORY_READ_ACTION,
        object_type="agent_profile",
        object_id=profile_id,
        customer_id=customer_id,
        payload={"profileVersion": profile_version, "count": len(entries)},
    )
    return [
        AgentMemoryOut(
            id=entry.id,
            agentProfileId=entry.agentProfileId,
            profileVersion=entry.profileVersion,
            candidateRunId=entry.candidateRunId,
            entryType=entry.entryType,
            contentDigest=entry.contentDigest,
            payload=entry.payload,
            createdAt=entry.createdAt,
        )
        for entry in entries
    ]


@router.post(
    "/customers/{customer_id}/multiagent/runs/{run_id}:promote",
    response_model=PromotionOut,
    responses=RESPONSES,
)
def promote_run(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    body: PromoteIn,
    identity: IdentityDep,
    session: SessionDep,
) -> PromotionOut:
    """Deterministically promote a run's PASS candidates into one S2 artifact.

    This is not an H1 decision and calls no SIEM: it seals the run's validated
    candidates into the existing v2 batch through the pure ``promote_candidates``
    checkpoint. The run's pinned revisions fence the tenant.
    """
    _ids(identity, customer_id)
    row = _run_row(session, customer_id, run_id)
    if str(row["yaml_snapshot_digest"]) != body.expectedRunDigest:
        raise ConflictError(message="Stale run digest")
    report, _pinned = _pinned_report(
        session, customer_id, cast(uuid.UUID, row["report_revision_id"])
    )
    inventory_content, _inv = _pinned_inventory(
        session, customer_id, cast(uuid.UUID, row["inventory_revision_id"])
    )
    candidates = _candidate_drafts(session, customer_id, run_id, body.candidateIds)
    context = _promotion_context(
        customer_id=customer_id,
        run_id=run_id,
        report=report,
        inventory_content=inventory_content,
        run_row=row,
    )
    result = promote_candidates(context, candidates)
    return PromotionOut(
        artifactId=result.artifact_id,
        artifactDigest=digest_body(result.batch),
        promotedCount=len(result.promoted),
        rejected=result.outcomes,
    )


def _candidate_drafts(
    session: Session,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    candidate_ids: Sequence[uuid.UUID],
) -> tuple[Mapping[str, Any], ...]:
    rows = (
        session.execute(
            text(
                "SELECT id, candidate_body FROM multiagent.authorized_candidates("
                "CAST(:ids AS uuid[])) WHERE candidate_run_id = CAST(:run AS uuid) "
                "AND id = ANY(CAST(:candidates AS uuid[]))"
            ),
            {
                "ids": [customer_id],
                "run": run_id,
                "candidates": [str(candidate_id) for candidate_id in candidate_ids],
            },
        )
        .mappings()
        .all()
    )
    by_id = {cast(uuid.UUID, row["id"]): row for row in rows}
    missing = [str(candidate_id) for candidate_id in candidate_ids if candidate_id not in by_id]
    if missing:
        raise NotFoundError("Hypothesis candidate not found")
    ordered: list[Mapping[str, Any]] = []
    for candidate_id in candidate_ids:
        body = cast(Mapping[str, Any], by_id[candidate_id]["candidate_body"])
        ordered.append(body)
    return tuple(ordered)


def _promotion_context(
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    report: HuntReportRevision,
    inventory_content: Mapping[str, Any],
    run_row: Mapping[Any, Any],
) -> PromotionContext:
    ref = TriggerRef(
        reportId=report.report_id,
        reportRevisionId=report.report_revision_id,
        reportDigest=report.report_digest,
    )
    budget = cast(Mapping[str, Any], run_row["budget"])
    run_context = RunContext(
        customerId=customer_id,
        runId=run_id,
        trigger=RunContextTrigger(
            kind="REPORT_REVISION",
            ref=ref,
            triggerDigest=trigger_digest(ref),
        ),
        reportId=report.report_id,
        reportRevisionId=report.report_revision_id,
        reportDigest=report.report_digest,
        profileRevisionId=uuid.uuid5(run_id, "multiagent-promotion-profile"),
        profileDigest=report.report_digest,
        inventoryRevisionId=cast(uuid.UUID, run_row["inventory_revision_id"]),
        inventoryDigest=str(run_row["inventory_digest"]),
        relevance=RelevanceAssessment(
            outcome="MATCH", ruleVersion="relevance-v1", factors=()
        ),
        scope=Scope(),
        budget=BudgetSpec(
            maxTokens=int(budget["maxTokens"]),
            maxCost=float(budget["maxCost"]),
            maxToolCalls=int(budget["maxToolCalls"]),
            maxStages=12,
        ),
        stageSetVersion=STAGE_SET_VERSION,
    )
    return PromotionContext(
        run_context=run_context,
        candidate_run_id=run_id,
        report=report,
        allowed_techniques=_allowed_techniques(report.body),
        inventory_content=inventory_content,
        now=datetime.now(UTC),
    )


def _json(value: Mapping[str, Any]) -> str:
    import json

    return json.dumps(dict(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _tokens(values: Sequence[str]) -> list[str]:
    return [token for value in values if (token := _normalize(value))]


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _inventory_sources(content: Mapping[str, Any]) -> list[str]:
    raw = content.get("sources")
    tokens: list[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                tokens.extend(_tokens((item,)))
            elif isinstance(item, Mapping):
                candidate = item.get("type") or item.get("name") or item.get("source")
                if isinstance(candidate, str):
                    tokens.extend(_tokens((candidate,)))
    return tokens


def _inventory_fields(content: Mapping[str, Any]) -> list[str]:
    raw = content.get("fields")
    names: list[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, Mapping) and isinstance(item.get("name"), str):
                names.append(str(item["name"]))
    return names


def _pir_priorities(content: Mapping[str, Any]) -> list[str]:
    raw = content.get("priorities") or content.get("priority")
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw if isinstance(item, str)]
    return []


def _allowed_techniques(body: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_TECHNIQUE_IN_TEXT.findall(body)))


__all__ = [
    "AgentMemoryOut",
    "AgentProfileOut",
    "CandidateOut",
    "CandidateRunDetailOut",
    "CandidateRunIn",
    "CandidateRunOut",
    "ModelCallSummaryOut",
    "ProfileDecisionIn",
    "PromoteIn",
    "PromotionOut",
    "ProviderKeyEntry",
    "ProviderKeysOut",
    "ToolDescriptor",
    "router",
]
