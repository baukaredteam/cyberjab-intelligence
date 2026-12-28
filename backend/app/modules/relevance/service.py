"""Recompute relevance as the migrator; creates new revisions only when needed."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.logging import get_correlation_id
from app.modules.audit.models import AuditEvent
from app.modules.customers.importing import canonical_digest
from app.modules.customers.models import Organization, ProfileRevision
from app.modules.hunting.relevance_gate import (
    RelevanceGateOut,
    gate_evaluate,
    profile_platforms,
)
from app.modules.intelligence.models import Report, ReportRevision
from app.modules.relevance.engine import (
    RULE_VERSION,
    RelevanceInput,
    RelevanceResult,
)
from app.modules.relevance.models import Match, MatchReason, MatchRevision

GATE_SKIP_ACTION = "RELEVANCE_GATE_SKIP"
GATE_OBJECT_TYPE = "relevance_gate"
Applicability = Literal["partial", "exhaustive"]


def relevance_input_for_profile(
    profile_content: Mapping[str, Any],
    *,
    platforms: Sequence[str],
    applicability: Applicability,
    sectors: Sequence[str] = (),
    geography: Sequence[str] = (),
    context_complete: bool = True,
    inventory_approved: bool = False,
    rule_version: str = RULE_VERSION,
) -> RelevanceInput:
    """Map declared profile content onto the deterministic engine input."""
    raw_geo = profile_content.get("geo")
    org_geo: tuple[str, ...] = ()
    if isinstance(raw_geo, Sequence) and not isinstance(raw_geo, (str, bytes)):
        org_geo = tuple(item for item in raw_geo if isinstance(item, str))
    raw_sector = profile_content.get("sector")
    org_sector = raw_sector if isinstance(raw_sector, str) else None
    return RelevanceInput(
        platforms=tuple(platforms),
        applicability=applicability,
        sectors=tuple(sectors),
        geography=tuple(geography),
        org_platforms=profile_platforms(profile_content),
        org_sector=org_sector,
        org_geo=org_geo,
        context_complete=context_complete,
        inventory_approved=inventory_approved,
        rule_version=rule_version,
    )


def _normalized_terms(values: Sequence[str]) -> list[str]:
    return sorted({value.strip().lower() for value in values if value.strip()})


def _gate_digest(
    out: RelevanceGateOut,
    *,
    customer_id: uuid.UUID,
    report_revision_id: uuid.UUID,
    data: RelevanceInput,
) -> str:
    return canonical_digest(
        {
            "customer_id": str(customer_id),
            "report_revision_id": str(report_revision_id),
            "platforms": _normalized_terms(data.platforms),
            "applicability": data.applicability,
            "sectors": _normalized_terms(data.sectors),
            "geography": _normalized_terms(data.geography),
            "org_platforms": _normalized_terms(data.org_platforms),
            "org_sector": (data.org_sector or "").strip().lower(),
            "org_geo": _normalized_terms(data.org_geo),
            "rule_version": out.ruleVersion,
            "outcome": out.outcome,
            "factors": [factor.model_dump() for factor in out.factors],
        },
        allow_nan=False,
    )


def _audit_skip(
    session: Session,
    *,
    out: RelevanceGateOut,
    customer_id: uuid.UUID,
    report_revision_id: uuid.UUID,
    data: RelevanceInput,
    actor_id: uuid.UUID | None,
) -> None:
    """Append one idempotent SKIP audit event for a NO_MATCH decision."""
    digest = _gate_digest(
        out,
        customer_id=customer_id,
        report_revision_id=report_revision_id,
        data=data,
    )
    exists = session.execute(
        text(
            "SELECT 1 FROM governance.audit_events "
            "WHERE customer_id = :customer AND action = :action "
            "AND object_id = :object_id "
            "AND payload ->> 'gateDigest' = :digest LIMIT 1"
        ),
        {
            "customer": customer_id,
            "action": GATE_SKIP_ACTION,
            "object_id": report_revision_id,
            "digest": digest,
        },
    ).scalar_one_or_none()
    if exists is not None:
        return
    session.add(
        AuditEvent(
            id=uuid.uuid4(),
            actor_id=actor_id,
            action=GATE_SKIP_ACTION,
            object_type=GATE_OBJECT_TYPE,
            object_id=report_revision_id,
            customer_id=customer_id,
            correlation_id=get_correlation_id() or "-",
            payload={
                "outcome": out.outcome,
                "decision": out.decision,
                "ruleVersion": out.ruleVersion,
                "reportRevisionId": str(report_revision_id),
                "gateDigest": digest,
                "factors": [factor.model_dump() for factor in out.factors],
            },
        )
    )
    session.flush()


def gate_report(
    session: Session,
    *,
    customer_id: uuid.UUID,
    profile_content: Mapping[str, Any],
    report_revision_id: uuid.UUID,
    platforms: Sequence[str],
    applicability: Applicability,
    sectors: Sequence[str] = (),
    geography: Sequence[str] = (),
    context_complete: bool = True,
    inventory_approved: bool = False,
    rule_version: str = RULE_VERSION,
    actor_id: uuid.UUID | None = None,
    audit_skip: bool = True,
) -> RelevanceGateOut:
    """Gate one report for one customer; a NO_MATCH decision writes an audit row."""
    data = relevance_input_for_profile(
        profile_content,
        platforms=platforms,
        applicability=applicability,
        sectors=sectors,
        geography=geography,
        context_complete=context_complete,
        inventory_approved=inventory_approved,
        rule_version=rule_version,
    )
    out, _ = gate_evaluate(customer_id, data)
    if audit_skip and out.decision == "SKIP":
        _audit_skip(
            session,
            out=out,
            customer_id=customer_id,
            report_revision_id=report_revision_id,
            data=data,
            actor_id=actor_id,
        )
    return out


def _latest_profile(session: Session, customer_id: uuid.UUID) -> ProfileRevision:
    return session.execute(
        select(ProfileRevision)
        .where(ProfileRevision.customer_id == customer_id)
        .order_by(ProfileRevision.revision_no.desc())
        .limit(1)
    ).scalar_one()


def _latest_report(session: Session, report_id: uuid.UUID) -> ReportRevision:
    return session.execute(
        select(ReportRevision)
        .where(ReportRevision.report_id == report_id)
        .order_by(ReportRevision.revision_no.desc())
        .limit(1)
    ).scalar_one()


def _revision_payload(
    report: ReportRevision, profile: ProfileRevision
) -> dict[str, Any]:
    content = profile.content
    return {
        "platforms": report.affected_platforms,
        "applicability": report.applicability,
        "sectors": report.sectors,
        "geography": report.geography,
        "org_platforms": content.get("platforms") or [],
        "org_sector": content.get("sector"),
        "org_geo": content.get("geo") or [],
        "report_revision_id": str(report.id),
        "profile_revision_id": str(profile.id),
        "rule_version": "relevance-v1",
    }


def recompute_all(session: Session, *, report_id: uuid.UUID | None = None) -> int:
    """Recompute every (organization, report) pair, or one report; return new revisions."""
    created = 0
    organizations = session.execute(select(Organization)).scalars().all()
    report_query = select(Report)
    if report_id is not None:
        report_query = report_query.where(Report.id == report_id)
    reports = session.execute(report_query).scalars().all()

    for organization in organizations:
        profile = _latest_profile(session, organization.id)
        declared = profile.content
        for report in reports:
            revision = _latest_report(session, report.id)
            data = relevance_input_for_profile(
                declared,
                platforms=tuple(revision.affected_platforms),
                applicability=cast(Applicability, revision.applicability),
                sectors=tuple(revision.sectors),
                geography=tuple(revision.geography),
                rule_version="relevance-v1",
            )
            gate_out, result = gate_evaluate(organization.id, data)
            if result is None:
                result = RelevanceResult(
                    outcome="UNKNOWN",
                    factors=(),
                    rationale=(
                        "Approved profile, PIR and inventory revisions are required; "
                        "missing context stays UNKNOWN rather than NO_MATCH."
                    ),
                    rule_version=gate_out.ruleVersion,
                )
            digest = canonical_digest(
                {**_revision_payload(revision, profile), "outcome": result.outcome,
                 "factors": [f.__dict__ for f in result.factors]}
            )

            match = session.execute(
                select(Match).where(
                    Match.customer_id == organization.id,
                    Match.report_id == report.id,
                )
            ).scalar_one_or_none()
            if match is None:
                match = Match(id=uuid.uuid4(), customer_id=organization.id, report_id=report.id)
                session.add(match)
                session.flush()

            exists = session.execute(
                select(MatchRevision.id).where(
                    MatchRevision.match_id == match.id,
                    MatchRevision.content_digest == digest,
                )
            ).scalar_one_or_none()
            if exists is not None:
                continue

            next_no = session.execute(
                select(text("coalesce(max(revision_no), 0) + 1")).select_from(
                    MatchRevision
                ).where(MatchRevision.match_id == match.id)
            ).scalar_one()
            revision_id = uuid.uuid4()
            session.add(
                MatchRevision(
                    id=revision_id,
                    match_id=match.id,
                    customer_id=organization.id,
                    report_id=report.id,
                    report_revision_id=revision.id,
                    profile_revision_id=profile.id,
                    revision_no=next_no,
                    rule_version=result.rule_version,
                    outcome=result.outcome,
                    rationale=result.rationale,
                    factors=[factor.__dict__ for factor in result.factors],
                    content_digest=digest,
                    actor="system",
                )
            )
            session.flush()
            for factor in result.factors:
                session.add(
                    MatchReason(
                        id=uuid.uuid4(),
                        match_revision_id=revision_id,
                        factor=factor.factor,
                        state=factor.state,
                        evidence_field=factor.evidence_field,
                        evidence_value=factor.evidence_value,
                        explanation=factor.explanation,
                    )
                )
            match.current_revision_id = revision_id
            match.effective_revision_id = revision_id
            created += 1
    return created
