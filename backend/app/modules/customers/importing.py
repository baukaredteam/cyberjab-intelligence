"""Import organization profiles from bounded YAML as immutable revisions."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.parsing import load_bounded_yaml
from app.modules.customers.models import Organization, ProfileRevision

NAMESPACE = uuid.UUID("6f1c6f8e-2d5a-4f5e-9c1e-1d2a3b4c5d6e")


def canonical_digest(payload: object) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def organization_id(name: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"organization:{name}")


def parse_profile_file(path: Path) -> dict[str, Any]:
    data = load_bounded_yaml(path.read_bytes())
    profile = data.get("profile")
    if not isinstance(profile, dict):
        raise ValueError(f"{path.name}: missing 'profile' mapping")
    company = profile.get("company")
    if not isinstance(company, str) or not company:
        raise ValueError(f"{path.name}: missing 'profile.company'")
    return profile


def import_profile(session: Session, profile: dict[str, Any]) -> tuple[uuid.UUID, bool]:
    """Upsert the organization and add a revision only when content changed."""
    name = str(profile["company"])
    org_id = organization_id(name)
    session.execute(
        text(
            "INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem) "
            "VALUES (:id, :name, :sector, :geo, :platforms, :siem) "
            "ON CONFLICT (name) DO UPDATE SET sector = EXCLUDED.sector, "
            "geo = EXCLUDED.geo, platforms = EXCLUDED.platforms, siem = EXCLUDED.siem"
        ),
        {
            "id": org_id,
            "name": name,
            "sector": profile.get("sector"),
            "geo": list(profile.get("geo") or []),
            "platforms": list(profile.get("platforms") or []),
            "siem": profile.get("siem"),
        },
    )
    org_id = session.execute(
        select(Organization.id).where(Organization.name == name)
    ).scalar_one()

    # Approval reads the current revision under this same key. Serializing the
    # write path with approve prevents a revision commit from racing a stale
    # approval of the previous revision.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"revision-approval:{org_id}:profile"},
    )

    digest = canonical_digest(profile)
    existing = session.execute(
        select(ProfileRevision.id).where(
            ProfileRevision.customer_id == org_id,
            ProfileRevision.content_digest == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return org_id, False

    next_no = (
        session.execute(
            select(func.coalesce(func.max(ProfileRevision.revision_no), 0) + 1).where(
                ProfileRevision.customer_id == org_id
            )
        ).scalar_one()
    )
    session.add(
        ProfileRevision(
            id=uuid.uuid4(),
            customer_id=org_id,
            revision_no=next_no,
            content=profile,
            content_digest=digest,
        )
    )
    return org_id, True
