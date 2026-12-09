"""Immutable skill library with an explicit human review state (M7-C).

A skill is bounded text or rules, never executable code. Each version is an
append-only row; only an `APPROVED` version can be bound to a definition, and
marking a version approved requires the `REVIEWER` role, so an agent or an
analyst cannot self-approve a skill.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.policy import require_customer_access, require_role
from app.modules.agents.guardrails import (
    MAX_NAME,
    digest_text,
    validate_name,
)
from app.modules.audit.service import record as record_audit

ReviewState = Literal["PENDING", "APPROVED"]

SKILL_IMPORTED_ACTION = "AGENT_SKILL_IMPORTED"
SKILL_APPROVED_ACTION = "AGENT_SKILL_APPROVED"
MAX_CONTENT = 20000


class SkillIn(BaseModel):
    """One bounded skill version; `content` is text, never code."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME)
    content: str = Field(min_length=1, max_length=MAX_CONTENT)
    version: int = Field(ge=1, le=10000)
    reviewState: ReviewState

    def validated(self) -> SkillIn:
        validate_name(self.name)
        return self


class SkillOut(SkillIn):
    """A stored skill version; `id` is the stable logical skill id."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    contentDigest: str = Field(min_length=64, max_length=64)
    createdBy: uuid.UUID
    createdAt: datetime


class SkillRef(BaseModel):
    """A frozen pointer to one exact skill version."""

    model_config = ConfigDict(extra="forbid")

    skillId: uuid.UUID
    version: int = Field(ge=1, le=10000)


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _rows(
    session: Session,
    customer_id: uuid.UUID,
    *,
    skill_id: uuid.UUID | None = None,
) -> Sequence[Mapping[Any, Any]]:
    return (
        session.execute(
            text(
                "SELECT revision_id, customer_id, skill_id, version, name, "
                "content, content_digest, review_state, created_by, created_at "
                "FROM agents.authorized_skills(CAST(:ids AS uuid[])) "
                "WHERE (CAST(:skill_id AS uuid) IS NULL "
                "OR skill_id = CAST(:skill_id AS uuid)) "
                "ORDER BY skill_id, version DESC"
            ),
            {"ids": [customer_id], "skill_id": skill_id},
        )
        .mappings()
        .all()
    )


def _row(
    session: Session,
    customer_id: uuid.UUID,
    skill_id: uuid.UUID,
    version: int | None = None,
) -> Mapping[Any, Any] | None:
    rows = _rows(session, customer_id, skill_id=skill_id)
    if version is None:
        return rows[0] if rows else None
    for row in rows:
        if int(row["version"]) == version:
            return row
    return None


def _out(row: Mapping[Any, Any]) -> SkillOut:
    return SkillOut(
        id=cast(uuid.UUID, row["skill_id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        name=str(row["name"]),
        content=str(row["content"]),
        version=int(row["version"]),
        reviewState=cast(ReviewState, row["review_state"]),
        contentDigest=str(row["content_digest"]),
        createdBy=cast(uuid.UUID, row["created_by"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def _insert(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    skill_id: uuid.UUID,
    body: SkillIn,
) -> SkillOut:
    if body.reviewState == "APPROVED":
        # A human reviewer owns the approval transition; an agent or analyst
        # importing a skill may only propose it as PENDING.
        require_role(identity, "REVIEWER")
    session.execute(
        text(
            "INSERT INTO agents.skills ("
            "customer_id, skill_id, version, name, content, content_digest, "
            "review_state, created_by) VALUES ("
            ":customer_id, :skill_id, :version, :name, :content, :digest, "
            ":review_state, :created_by)"
        ),
        {
            "customer_id": customer_id,
            "skill_id": skill_id,
            "version": body.version,
            "name": body.name,
            "content": body.content,
            "digest": digest_text(body.content),
            "review_state": body.reviewState,
            "created_by": identity.user_id,
        },
    )
    row = _row(session, customer_id, skill_id, body.version)
    if row is None:
        raise RuntimeError("the skill was not readable after insert")
    record_audit(
        session,
        actor_id=identity.user_id,
        action=(
            SKILL_APPROVED_ACTION
            if body.reviewState == "APPROVED"
            else SKILL_IMPORTED_ACTION
        ),
        object_type="agent_skill",
        object_id=skill_id,
        customer_id=customer_id,
        payload={
            "version": body.version,
            "reviewState": body.reviewState,
            "contentDigest": str(row["content_digest"]),
        },
    )
    return _out(row)


def import_skill(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, body: SkillIn
) -> SkillOut:
    """Import a new skill (version 1 or a caller-chosen first version)."""
    _ids(identity, customer_id)
    body.validated()
    return _insert(
        session,
        identity,
        customer_id=customer_id,
        skill_id=uuid.uuid4(),
        body=body,
    )


def create_skill_version(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    skill_id: uuid.UUID,
    body: SkillIn,
) -> SkillOut:
    """Append the next immutable version of an existing skill."""
    _ids(identity, customer_id)
    body.validated()
    latest = _row(session, customer_id, skill_id)
    if latest is None:
        raise NotFoundError("Skill not found")
    expected = int(latest["version"]) + 1
    if body.version != expected:
        raise ConflictError(message=f"Expected skill version {expected}")
    return _insert(
        session,
        identity,
        customer_id=customer_id,
        skill_id=skill_id,
        body=body,
    )


def get_skill(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    skill_id: uuid.UUID,
    version: int | None = None,
) -> SkillOut:
    _ids(identity, customer_id)
    row = _row(session, customer_id, skill_id, version)
    if row is None:
        raise NotFoundError("Skill not found")
    return _out(row)


def list_skills(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[SkillOut]:
    _ids(identity, customer_id)
    latest: dict[uuid.UUID, Mapping[Any, Any]] = {}
    for row in _rows(session, customer_id):
        latest.setdefault(cast(uuid.UUID, row["skill_id"]), row)
    return [_out(row) for row in latest.values()]


def require_approved_skill(
    session: Session, *, customer_id: uuid.UUID, ref: SkillRef
) -> SkillOut:
    """A definition may bind only an APPROVED version; PENDING is a 422."""
    row = _row(session, customer_id, ref.skillId, ref.version)
    if row is None:
        raise ValidationError("A referenced skill version does not exist")
    if str(row["review_state"]) != "APPROVED":
        raise ValidationError("A skill without review-state cannot be bound")
    return _out(row)


__all__ = [
    "MAX_CONTENT",
    "SKILL_APPROVED_ACTION",
    "SKILL_IMPORTED_ACTION",
    "ReviewState",
    "SkillIn",
    "SkillOut",
    "SkillRef",
    "create_skill_version",
    "get_skill",
    "import_skill",
    "list_skills",
    "require_approved_skill",
]
