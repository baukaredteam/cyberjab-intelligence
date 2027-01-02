"""APPROVED pinned skills in the runtime context (M15-03, AC8).

Only text with review state ``APPROVED``, the pinned ``version``/``digest`` and
the same ``customer_id`` reaches the model. Anything else is fail-closed: a
missing version, a foreign tenant, a non-approved state or a digest that does
not match the pin raises :class:`SkillContextError` *before* the model is
called. The text is data, never code: this module has no evaluator and no
dynamic importer, and every loaded digest is written to the audit trail.

The loader is a port: :class:`SqlSkillContextLoader` reads the definer
projection ``agents.authorized_skills(uuid[])`` (double tenant filter), so a
cross-tenant read is impossible, and the domain logic is unit-tested with an
in-memory loader.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import ValidationError
from app.modules.multiagent.contracts import DIGEST_PATTERN

DEFAULT_MAX_SKILLS = 8
DEFAULT_MAX_BYTES = 32_768
MAX_SKILL_CONTENT = 20_000
MAX_SKILL_NAME = 120
APPROVED_STATE = "APPROVED"


class SkillContextError(ValidationError):
    """The approved skills context could not be built; no model call is made."""

    code = "SKILL_CONTEXT_REFUSED"
    reason_code = "SKILL_CONTEXT_REFUSED"
    message = "The approved skills context could not be built"


class PinnedSkillRef(BaseModel):
    """A frozen pointer to one exact skill version and its digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    skillId: uuid.UUID
    version: int = Field(ge=1, le=10_000)
    digest: str = Field(pattern=DIGEST_PATTERN)


class ApprovedSkill(BaseModel):
    """One stored skill version as the loader returns it, before the checks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    skillId: uuid.UUID
    customerId: uuid.UUID
    version: int = Field(ge=1, le=10_000)
    name: str = Field(min_length=1, max_length=MAX_SKILL_NAME)
    content: str = Field(min_length=1, max_length=MAX_SKILL_CONTENT)
    contentDigest: str = Field(pattern=DIGEST_PATTERN)
    reviewState: str = Field(min_length=1, max_length=16)


class SkillContextEntry(BaseModel):
    """One approved skill that reached the context."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    skillId: uuid.UUID
    version: int = Field(ge=1)
    digest: str = Field(pattern=DIGEST_PATTERN)
    name: str = Field(min_length=1, max_length=MAX_SKILL_NAME)
    content: str = Field(min_length=1, max_length=MAX_SKILL_CONTENT)


class SkillContext(BaseModel):
    """The rendered, bounded context and the digests it was built from."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    digest: str = Field(pattern=DIGEST_PATTERN)
    byteLength: int = Field(ge=0)
    entries: tuple[SkillContextEntry, ...]


class SkillContextLoader(Protocol):
    """Resolve one pinned skill version for one tenant, or ``None``."""

    def load(
        self, *, customer_id: uuid.UUID, ref: PinnedSkillRef
    ) -> ApprovedSkill | None: ...


class SkillContextAuditSink(Protocol):
    """Record the digest of one skill that reached the context."""

    def record_skill(
        self,
        *,
        customer_id: uuid.UUID,
        skill_id: uuid.UUID,
        version: int,
        digest: str,
    ) -> None: ...


def _block(entry: SkillContextEntry) -> str:
    return (
        f'<skill id="{entry.skillId}" version="{entry.version}" '
        f'digest="{entry.digest}">\n{entry.content}\n</skill>'
    )


def build_skills_context(
    *,
    loader: SkillContextLoader,
    customer_id: uuid.UUID,
    refs: Sequence[PinnedSkillRef],
    audit: SkillContextAuditSink | None = None,
    max_skills: int = DEFAULT_MAX_SKILLS,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> SkillContext:
    """Load the pinned APPROVED skills, fail-closed on any mismatch.

    A non-approved state, a foreign tenant, a missing version, a digest that
    does not match the pin or a context over the size/skill bound raises
    :class:`SkillContextError`; the caller never reaches the model.
    """
    if len(refs) > max_skills:
        raise SkillContextError("too many skills were pinned for one context")
    entries: list[SkillContextEntry] = []
    blocks: list[str] = []
    total_bytes = 0
    for ref in sorted(refs, key=lambda item: (str(item.skillId), item.version)):
        row = loader.load(customer_id=customer_id, ref=ref)
        if row is None:
            raise SkillContextError("a pinned skill version does not exist")
        if row.customerId != customer_id:
            raise SkillContextError("a pinned skill belongs to another tenant")
        if row.reviewState != APPROVED_STATE:
            raise SkillContextError("a pinned skill is not approved")
        if row.contentDigest != ref.digest:
            raise SkillContextError("a pinned skill digest does not match")
        entry = SkillContextEntry(
            skillId=row.skillId,
            version=row.version,
            digest=row.contentDigest,
            name=row.name,
            content=row.content,
        )
        block = _block(entry)
        total_bytes += len(block.encode("utf-8"))
        if total_bytes > max_bytes:
            raise SkillContextError("the approved skills context exceeds its size bound")
        blocks.append(block)
        entries.append(entry)
        if audit is not None:
            audit.record_skill(
                customer_id=customer_id,
                skill_id=row.skillId,
                version=row.version,
                digest=row.contentDigest,
            )
    text_value = "\n".join(blocks)
    return SkillContext(
        text=text_value,
        digest=hashlib.sha256(text_value.encode("utf-8")).hexdigest(),
        byteLength=len(text_value.encode("utf-8")),
        entries=tuple(entries),
    )


class SqlSkillContextLoader:
    """Read one pinned skill version through the ``agents`` definer projection.

    The projection intersects ``p_customer_ids`` with ``app.current_customer_ids()``
    and pins the caller's tenant, so the loader cannot return another tenant's
    row even if asked for one.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def load(
        self, *, customer_id: uuid.UUID, ref: PinnedSkillRef
    ) -> ApprovedSkill | None:
        row = (
            self.session.execute(
                text(
                    "SELECT skill_id, customer_id, version, name, content, "
                    "content_digest, review_state "
                    "FROM agents.authorized_skills(CAST(:ids AS uuid[])) "
                    "WHERE skill_id = CAST(:skill_id AS uuid) "
                    "AND version = :version"
                ),
                {
                    "ids": [customer_id],
                    "skill_id": ref.skillId,
                    "version": ref.version,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        return ApprovedSkill(
            skillId=row["skill_id"],
            customerId=row["customer_id"],
            version=int(row["version"]),
            name=str(row["name"]),
            content=str(row["content"]),
            contentDigest=str(row["content_digest"]),
            reviewState=str(row["review_state"]),
        )


__all__ = [
    "APPROVED_STATE",
    "DEFAULT_MAX_BYTES",
    "DEFAULT_MAX_SKILLS",
    "MAX_SKILL_CONTENT",
    "ApprovedSkill",
    "PinnedSkillRef",
    "SkillContext",
    "SkillContextAuditSink",
    "SkillContextEntry",
    "SkillContextError",
    "SkillContextLoader",
    "SqlSkillContextLoader",
    "build_skills_context",
]
