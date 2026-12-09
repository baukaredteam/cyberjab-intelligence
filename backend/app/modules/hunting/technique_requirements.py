"""Synthetic technique -> required sources/fields catalog (M6-R4-B).

The runtime role cannot read `m6.technique_requirements` directly;
`m6.authorized_requirements()` is the only read path and returns the shared
synthetic rows. The seed runs under the migrator role and
`ON CONFLICT (technique_id) DO NOTHING` keeps a repeated run idempotent. The
catalog is shared and synthetic: it never names a customer or a provider.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

MAX_TECHNIQUE_ID = 64
MAX_REQUIREMENT_NAMES = 500


class TechniqueRequirement(BaseModel):
    """One synthetic technique: the declared sources and fields it needs."""

    model_config = ConfigDict(extra="forbid")

    techniqueId: str = Field(min_length=1, max_length=MAX_TECHNIQUE_ID)
    requiredSources: list[str] = Field(
        default_factory=list, max_length=MAX_REQUIREMENT_NAMES
    )
    requiredFields: list[str] = Field(
        default_factory=list, max_length=MAX_REQUIREMENT_NAMES
    )


SYNTHETIC_REQUIREMENTS: tuple[TechniqueRequirement, ...] = (
    TechniqueRequirement(
        techniqueId="T9101",
        requiredSources=["endpoint-telemetry"],
        requiredFields=["process_name", "command_line"],
    ),
    TechniqueRequirement(
        techniqueId="T9102",
        requiredSources=["identity-events"],
        requiredFields=["user_name", "mfa_result"],
    ),
    TechniqueRequirement(
        techniqueId="T9103",
        requiredSources=["a-source", "z-source"],
        requiredFields=["a-field", "z-field"],
    ),
)


def load_requirements(session: Session) -> dict[str, TechniqueRequirement]:
    """Read the whole catalog through the definer projection, keyed by id."""
    rows = (
        session.execute(
            text(
                "SELECT technique_id, required_sources, required_fields "
                "FROM m6.authorized_requirements()"
            )
        )
        .mappings()
        .all()
    )
    catalog: dict[str, TechniqueRequirement] = {}
    for row in rows:
        requirement = TechniqueRequirement(
            techniqueId=str(row["technique_id"]),
            requiredSources=list(cast(Sequence[str], row["required_sources"])),
            requiredFields=list(cast(Sequence[str], row["required_fields"])),
        )
        catalog[requirement.techniqueId] = requirement
    return catalog


def seed_synthetic_requirements(
    session: Session, requirements: Sequence[TechniqueRequirement] = SYNTHETIC_REQUIREMENTS
) -> int:
    """Insert the synthetic rows; return how many were new (0 on a re-run)."""
    created = 0
    for requirement in requirements:
        result = session.execute(
            text(
                "INSERT INTO m6.technique_requirements "
                "(technique_id, required_sources, required_fields) VALUES "
                "(:technique_id, CAST(:required_sources AS text[]), "
                "CAST(:required_fields AS text[])) "
                "ON CONFLICT (technique_id) DO NOTHING"
            ),
            {
                "technique_id": requirement.techniqueId,
                "required_sources": requirement.requiredSources,
                "required_fields": requirement.requiredFields,
            },
        )
        created += int(cast(CursorResult[Any], result).rowcount or 0)
    return created
