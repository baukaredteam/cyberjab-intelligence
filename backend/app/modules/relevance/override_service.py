"""Human override of a match outcome as an immutable revision (M2-06, D-05).

A human decision is a new `match_revision` with `actor='human'`, a required
rationale and a self-link to the revision it replaces. It never rewrites the
system revision. The override is bound to the current approved context so a
fresh decision is not stale; a later context change makes it stale until the
human confirms again (D-M2-05).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import cast

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record
from app.modules.customers import approval_service
from app.modules.customers.importing import canonical_digest
from app.modules.relevance.engine import RULE_VERSION_V2
from app.modules.relevance.models import Match, MatchRevision
from app.modules.relevance.reassessment_service import (
    approved_context,
    authorized_report_row,
    context_key,
    latest_revision,
)

OVERRIDE_ACTION = "MATCH_OVERRIDE"
OVERRIDE_ROLES = ("ANALYST", "CUSTOMER_STEWARD", "REVIEWER")
OUTCOMES = frozenset({"MATCH", "NO_MATCH", "UNKNOWN"})


@dataclass(frozen=True)
class OverrideOutcome:
    revision_id: uuid.UUID


def _match_for_write(
    session: Session, identity: Identity, match_id: uuid.UUID
) -> Match:
    match = session.execute(
        select(Match).where(Match.id == match_id).with_for_update()
    ).scalar_one_or_none()
    if match is None:
        raise NotFoundError("Match not found")
    # A foreign tenant is indistinguishable from a missing match.
    require_customer_access(identity, match.customer_id)
    return match


def latest_human_revision(
    session: Session, match_id: uuid.UUID
) -> MatchRevision | None:
    return session.execute(
        select(MatchRevision)
        .where(
            MatchRevision.match_id == match_id,
            MatchRevision.actor == "human",
        )
        .order_by(MatchRevision.revision_no.desc())
        .limit(1)
    ).scalar_one_or_none()


def override_is_stale(
    session: Session, customer_id: uuid.UUID, match_id: uuid.UUID
) -> bool:
    """True when the latest human decision was bound to older context.

    Mirrors the reassessment key: the latest authorized report revision and
    the still-active approved profile/PIR/inventory revisions. A missing
    approved revision compares equal to a NULL binding recorded by the human.
    """
    human = latest_human_revision(session, match_id)
    if human is None:
        return False
    latest_report = session.execute(
        text(
            "SELECT report_revision_id "
            "FROM intelligence.authorized_latest_report(:report_id)"
        ),
        {"report_id": human.report_id},
    ).scalar_one_or_none()
    if latest_report is not None and latest_report != human.report_revision_id:
        return True
    return (
        human.profile_revision_id
        != approval_service.approved_revision_id(session, customer_id, "profile")
        or human.pir_revision_id
        != approval_service.approved_revision_id(session, customer_id, "pir")
        or human.inventory_revision_id
        != approval_service.approved_revision_id(session, customer_id, "inventory")
    )


def override(
    session: Session,
    identity: Identity,
    *,
    match_id: uuid.UUID,
    expected_revision: int,
    outcome: str,
    rationale: str,
) -> OverrideOutcome:
    """Append one immutable human revision and make it effective."""
    match = _match_for_write(session, identity, match_id)
    require_role(identity, *OVERRIDE_ROLES)
    if outcome not in OUTCOMES:
        raise ValidationError("Unknown outcome")
    decision = rationale.strip()
    if not decision:
        raise ValidationError("Rationale is required")

    current = latest_revision(session, match.id)
    if current is None:
        raise ConflictError("Match has no revision to override", message="No revision")
    if expected_revision != current.revision_no:
        raise ConflictError("Stale revision: a newer revision exists")

    report = authorized_report_row(session, match.report_id)
    context = approved_context(session, match.customer_id)
    report_revision_id = cast(uuid.UUID, report["report_revision_id"])
    key = context_key(report_revision_id=report_revision_id, context=context)
    digest = canonical_digest(
        {
            **key,
            "actor": "human",
            "outcome": outcome,
            "rationale": decision,
            "overrides_revision_id": str(current.id),
        },
        allow_nan=False,
    )

    revision_id = uuid.uuid4()
    effective_before = match.effective_revision_id
    session.add(
        MatchRevision(
            id=revision_id,
            match_id=match.id,
            customer_id=match.customer_id,
            report_id=match.report_id,
            report_revision_id=report_revision_id,
            profile_revision_id=(
                context.profile.id if context.profile is not None else None
            ),
            pir_revision_id=context.pir.id if context.pir is not None else None,
            inventory_revision_id=(
                context.inventory.id if context.inventory is not None else None
            ),
            overrides_revision_id=current.id,
            revision_no=current.revision_no + 1,
            rule_version=RULE_VERSION_V2,
            outcome=outcome,
            rationale=decision,
            # The evidence the human saw stays attached; the outcome is theirs.
            factors=list(current.factors),
            content_digest=digest,
            actor="human",
        )
    )
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:
        raise ConflictError("Stale revision: a newer revision exists") from exc

    match.current_revision_id = revision_id
    match.effective_revision_id = revision_id
    session.flush()

    record(
        session,
        actor_id=identity.user_id,
        action=OVERRIDE_ACTION,
        object_type="match_revision",
        object_id=revision_id,
        customer_id=match.customer_id,
        revision_id=revision_id,
        payload={
            "match_id": str(match.id),
            "revision_no": current.revision_no + 1,
            "outcome": outcome,
            "rationale": decision,
            "content_digest": digest,
            "rule_version": RULE_VERSION_V2,
            "context_complete": context.complete,
            "overrides_revision_id": str(current.id),
            "effective_before": (
                str(effective_before) if effective_before is not None else None
            ),
            "effective_after": str(revision_id),
            **{
                key_name: value
                for key_name, value in key.items()
                if key_name.endswith("_revision_id")
            },
        },
    )
    return OverrideOutcome(revision_id)
