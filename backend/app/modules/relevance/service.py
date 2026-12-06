"""Recompute relevance as the migrator; creates new revisions only when needed."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.modules.customers.importing import canonical_digest
from app.modules.customers.models import Organization, ProfileRevision
from app.modules.intelligence.models import Report, ReportRevision
from app.modules.relevance.engine import RelevanceInput, evaluate
from app.modules.relevance.models import Match, MatchReason, MatchRevision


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


def recompute_all(session: Session) -> int:
    """Recompute every (organization, report) pair; return the number of new revisions."""
    created = 0
    organizations = session.execute(select(Organization)).scalars().all()
    reports = session.execute(select(Report)).scalars().all()

    for organization in organizations:
        profile = _latest_profile(session, organization.id)
        declared = profile.content
        for report in reports:
            revision = _latest_report(session, report.id)
            data = RelevanceInput(
                platforms=tuple(revision.affected_platforms),
                applicability=revision.applicability,  # type: ignore[arg-type]
                sectors=tuple(revision.sectors),
                geography=tuple(revision.geography),
                org_platforms=tuple(declared.get("platforms") or []),
                org_sector=declared.get("sector"),
                org_geo=tuple(declared.get("geo") or []),
            )
            result = evaluate(data)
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
