"""Additive HTTP generation path for hunt-hypothesis cards.

One request turns an authorized report revision into a ``PROPOSED`` card and
records its author for the human review gate. Authorization (customer access,
role, tool allowlist and agent enabled) is checked before any report, profile
or model work. No query is executed and no SIEM API is called.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.integrations.model_port.cloud_model_adapter import HypothesisModelPort
from app.modules.agents import definitions
from app.modules.agents.hypothesis_bridge import (
    HUNT_CARD_AGENT_ROLE,
    HUNT_CARD_TOOL,
    SqlAuthorizedReportRevisionReader,
    SqlHuntCardStore,
    SqlHuntFewShotReader,
    SqlMetadataRegistry,
    authorize_hunt_card_generation,
)
from app.modules.customers import approval_service
from app.modules.customers import field_onboarding as m7b
from app.modules.hunting import log_onboarding as hunt_log_onboarding
from app.modules.hunting.contracts import (
    TECHNIQUE_ID_PATTERN,
    HuntHypothesisCard,
)
from app.modules.hunting.evidence_verifier import MissingVerifiedEvidence
from app.modules.hunting.hunt_card_generator import (
    CardRefused,
    build_transpiled_aql_draft,
    generate_hunt_card,
    resolve_technique_id,
)
from app.modules.hunting.log_onboarding import HuntLogStructureOut
from app.modules.hunting.relevance_gate import RelevanceGateOut
from app.modules.hunting.review_service import (
    HuntHypothesisView,
    SqlHuntReviewStore,
    record_generated_hypothesis_author,
)
from app.modules.intel.admiralty import accepted_report_admiralty
from app.modules.intel.report_link import (
    ReportLinkError,
    ReportQueryAttachment,
    read_query_attachments,
)
from app.modules.relevance.service import Applicability, gate_report

_DIGEST_PATTERN = r"^[0-9a-f]{64}$"
_GENERATION_LOCK_TIMEOUT = "70s"


class HuntGenerateRequest(BaseModel):
    """Strict input for one card generation; clients cannot inject queries."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reportId: uuid.UUID
    expectedReportDigest: str | None = Field(
        default=None, pattern=_DIGEST_PATTERN
    )
    techniqueId: str | None = Field(default=None, pattern=TECHNIQUE_ID_PATTERN)
    uploadId: uuid.UUID | None = None
    agentDefinitionId: uuid.UUID


class RelevanceGateNotApproved(ConflictError):
    """The deterministic gate did not return GENERATE; nothing was generated."""

    message = "Relevance gate did not approve hypothesis generation"


def _latest_report_digest(
    session: Session, *, customer_id: uuid.UUID, report_id: uuid.UUID
) -> str:
    digest = session.execute(
        text(
            "SELECT content_digest FROM intelligence.authorized_latest_report("
            "CAST(:report_id AS uuid), CAST(:ids AS uuid[]))"
        ),
        {"report_id": report_id, "ids": [str(customer_id)]},
    ).scalar_one_or_none()
    if digest is None:
        raise NotFoundError("Report not found")
    return str(digest)


def _require_definition_enabled(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
) -> None:
    """Fail closed before any report/profile read or model call.

    Reuses the tenant-scoped ``agents.authorized_definitions`` projection and
    the same append-only approval + toggle semantics as the Agents UI:
    unknown/foreign definition -> 404; not APPROVED, wrong role/tool or
    disabled -> 403; an absent toggle row means enabled, exactly like
    ``definitions.definition_enabled``.
    """
    definition = definitions.get_definition(
        session,
        identity,
        customer_id=customer_id,
        definition_id=definition_id,
    )
    if definition.status != "APPROVED":
        raise ForbiddenError("Agent definition is not approved")
    if (
        definition.role != HUNT_CARD_AGENT_ROLE
        or HUNT_CARD_TOOL not in definition.toolAllowlist
    ):
        raise ForbiddenError("Agent definition is not a hunt hypothesis generator")
    toggle = definitions.definition_enabled(
        session,
        identity,
        customer_id=customer_id,
        definition_id=definition_id,
    )
    if not toggle.enabled:
        raise ForbiddenError("Agent is disabled")


def _latest_confirmed_structure(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> HuntLogStructureOut:
    """Most recent hunt log upload whose redaction a reviewer confirmed."""
    candidates: list[tuple[datetime, str, uuid.UUID]] = []
    for thread in m7b._thread_rows(session, identity.customer_ids):
        if cast(uuid.UUID, thread["customer_id"]) != customer_id:
            continue
        title = str(thread["title"])
        if not title.startswith(hunt_log_onboarding.HUNT_THREAD_PREFIX):
            continue
        thread_id = cast(uuid.UUID, thread["id"])
        for upload in m7b._upload_rows(session, identity.customer_ids, thread_id):
            upload_id = cast(uuid.UUID, upload["id"])
            if cast(uuid.UUID, upload["customer_id"]) != customer_id:
                continue
            if hunt_log_onboarding._redaction_confirmed(session, customer_id, upload_id):
                candidates.append(
                    (cast(datetime, upload["created_at"]), str(upload_id), upload_id)
                )
    if not candidates:
        raise CardRefused(
            "no redaction-confirmed hunt log upload exists for this customer"
        )
    candidates.sort(reverse=True)
    return hunt_log_onboarding.get_hunt_structure(
        session, identity, customer_id=customer_id, upload_id=candidates[0][2]
    )


def read_report_attachments(
    session: Session, *, customer_id: uuid.UUID, report_id: uuid.UUID
) -> ReportQueryAttachment:
    """Sigma/Splunk attachments from the tenant-scoped feed item payload."""
    rows = (
        session.execute(
            text(
                "SELECT raw FROM intel.authorized_feed_items("
                ":scope_key, CAST(:ids AS uuid[])) "
                "WHERE report_id = :report_id "
                "ORDER BY fetched_at DESC, id DESC"
            ),
            {
                "scope_key": f"customer:{customer_id}",
                "ids": [str(customer_id)],
                "report_id": report_id,
            },
        )
        .mappings()
        .all()
    )
    for row in rows:
        raw: object = row["raw"]
        if isinstance(raw, str):
            raw = json.loads(raw)
        if not isinstance(raw, Mapping):
            continue
        payload = cast(Mapping[str, Any], raw)
        if "sigma" not in payload and "splunk" not in payload:
            continue
        try:
            attachment = read_query_attachments(payload)
        except ReportLinkError as exc:
            raise ValidationError("report query attachments are malformed") from exc
        if attachment.sigma or attachment.splunk:
            return attachment
    return read_query_attachments({})


def _generation_lock_key(
    *, customer_id: uuid.UUID, report_id: uuid.UUID, technique_id: str
) -> int:
    payload = f"hunt-generation:{customer_id}:{report_id}:{technique_id}".encode()
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big", signed=True)


def _lock_generation(
    session: Session,
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    technique_id: str,
) -> None:
    """Serialize one card generation until commit.

    The transaction-scoped advisory lock is taken per
    ``(customer_id, report_id, technique_id)`` before any model call, so a
    concurrent request waits, then observes the committed card and returns it
    without calling the model again. The wait is bounded by ``lock_timeout``;
    a busy generation returns 409 instead of holding the connection forever.
    """
    previous_timeout = str(
        session.execute(text("SELECT current_setting('lock_timeout')")).scalar_one()
    )
    session.execute(
        text("SELECT set_config('lock_timeout', :timeout, true)"),
        {"timeout": _GENERATION_LOCK_TIMEOUT},
    )
    try:
        session.execute(
            text("SELECT pg_advisory_xact_lock(CAST(:lock_key AS bigint))"),
            {
                "lock_key": _generation_lock_key(
                    customer_id=customer_id,
                    report_id=report_id,
                    technique_id=technique_id,
                )
            },
        )
    except DBAPIError as exc:
        orig = getattr(exc, "orig", None)
        sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
        if sqlstate == "55P03":
            raise ConflictError("Hunt card generation is already in progress") from exc
        raise
    session.execute(
        text("SELECT set_config('lock_timeout', :timeout, true)"),
        {"timeout": previous_timeout},
    )


def _existing_card_id(
    session: Session,
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    technique_id: str,
) -> uuid.UUID | None:
    row = session.execute(
        text(
            "SELECT id FROM hunting.authorized_hunt_hypotheses("
            "CAST(:ids AS uuid[])) "
            "WHERE report_id = :report_id AND technique_id = :technique "
            "ORDER BY created_at, id LIMIT 1"
        ),
        {
            "ids": [str(customer_id)],
            "report_id": report_id,
            "technique": technique_id,
        },
    ).scalar_one_or_none()
    return cast(uuid.UUID, row) if row is not None else None


def _view_of(stored_card: HuntHypothesisCard, revision_id: uuid.UUID) -> HuntHypothesisView:
    return HuntHypothesisView.model_validate(
        {**stored_card.model_dump(mode="json"), "revisionId": str(revision_id)}
    )


def generate_hunt_hypothesis(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    request: HuntGenerateRequest,
    model: HypothesisModelPort,
    agent_role: str = HUNT_CARD_AGENT_ROLE,
    tool_allowlist: Sequence[str] = (HUNT_CARD_TOOL,),
    clock: Callable[[], datetime] | None = None,
) -> tuple[HuntHypothesisView, bool]:
    """Generate (or idempotently return) one card and record its author.

    Returns ``(view, created)``. Static denials happen before any session
    read; the definition ownership and enabled toggle are then required
    fail-closed before any report, profile or model work. A non-GENERATE gate
    raises ``RelevanceGateNotApproved`` after the caller has had the chance to
    commit the gate's append-only SKIP audit row.
    """
    # Static layers only; the enabled gate is resolved from the tenant-owned
    # definition row below and never defaults to open.
    authorize_hunt_card_generation(
        identity,
        customer_id,
        agent_role=agent_role,
        agent_enabled=True,
        tool_allowlist=tool_allowlist,
    )
    _require_definition_enabled(
        session,
        identity,
        customer_id=customer_id,
        definition_id=request.agentDefinitionId,
    )

    review_store = SqlHuntReviewStore(session)
    sector = review_store.customer_sector(customer_id)

    profile = approval_service.profile_state(session, identity, customer_id)
    profile_content: Mapping[str, Any] = (
        profile.approved.revision.content if profile.approved is not None else {}
    )
    context_complete = profile.approved is not None

    pinned_digest = request.expectedReportDigest or _latest_report_digest(
        session, customer_id=customer_id, report_id=request.reportId
    )
    report = SqlAuthorizedReportRevisionReader(session).read_authorized_report(
        customer_id=customer_id,
        report_id=request.reportId,
        expected_digest=pinned_digest,
    )
    gate: RelevanceGateOut = gate_report(
        session,
        customer_id=customer_id,
        profile_content=profile_content,
        report_revision_id=report.report_revision_id,
        platforms=report.affected_platforms,
        applicability=cast(Applicability, report.applicability),
        sectors=report.sectors,
        geography=report.geography,
        context_complete=context_complete,
        inventory_approved=False,
        actor_id=identity.user_id,
    )
    if gate.decision != "GENERATE":
        raise RelevanceGateNotApproved(f"gate outcome={gate.outcome}")

    if request.uploadId is not None:
        log_structure = hunt_log_onboarding.get_hunt_structure(
            session, identity, customer_id=customer_id, upload_id=request.uploadId
        )
    else:
        log_structure = _latest_confirmed_structure(
            session, identity, customer_id=customer_id
        )
    if not log_structure.redactionConfirmed:
        raise CardRefused("the hunt log redaction is not confirmed")

    # Attachments are mapped deterministically only: ambiguous fields keep the
    # deterministic name, fail the static check and return 422, with no extra
    # outbound fields or sockets.
    attachments = read_report_attachments(
        session, customer_id=customer_id, report_id=request.reportId
    )
    technique_id = resolve_technique_id(report, request.techniqueId)
    _lock_generation(
        session,
        customer_id=customer_id,
        report_id=request.reportId,
        technique_id=technique_id,
    )
    existing_id = _existing_card_id(
        session,
        customer_id=customer_id,
        report_id=request.reportId,
        technique_id=technique_id,
    )
    if existing_id is not None:
        stored_existing = review_store.get(
            customer_id=customer_id, hypothesis_id=existing_id
        )
        if stored_existing is None:
            raise ConflictError("Hunt hypothesis exists but is not readable")
        return _view_of(stored_existing.card, stored_existing.revision_id), False
    examples = SqlHuntFewShotReader(session).for_sector_and_technique(
        customer_id=customer_id, sector=sector, technique_id=technique_id
    )
    admiralty_codes = accepted_report_admiralty(
        session, identity, customer_id=customer_id, report_id=request.reportId
    )
    try:
        card = generate_hunt_card(
            report,
            customer_id=customer_id,
            gate=gate,
            log_structure=log_structure,
            registry=SqlMetadataRegistry(session),
            model=model,
            sector=sector,
            technique_id=technique_id,
            few_shot=examples,
            admiralty_codes=admiralty_codes,
            attachments=attachments,
            clock=clock,
            require_passing_aql=True,
        )
    except MissingVerifiedEvidence as exc:
        raise CardRefused(
            "the authorized report has no verifiable verbatim quote for this technique"
        ) from exc
    saved = (SqlHuntCardStore(session)).save(card)
    record_generated_hypothesis_author(
        session,
        customer_id=customer_id,
        hypothesis_id=saved.id,
        author_id=identity.user_id,
        store=review_store,
    )
    stored = review_store.get(customer_id=customer_id, hypothesis_id=saved.id)
    if stored is None:
        raise NotFoundError("Hunt hypothesis not found")
    return _view_of(stored.card, stored.revision_id), True


__all__ = [
    "HuntGenerateRequest",
    "RelevanceGateNotApproved",
    "build_transpiled_aql_draft",
    "generate_hunt_hypothesis",
    "read_report_attachments",
]
