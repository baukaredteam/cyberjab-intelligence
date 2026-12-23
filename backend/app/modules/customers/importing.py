"""Import organization profiles from bounded YAML as immutable revisions.

Parsing keeps the M0 limits in `app.core.parsing` (1 MiB, depth 20, 10k keys,
no aliases, duplicate-key rejection). The commit path and approval share one
advisory lock key and write author audit in the same transaction.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.errors import ConflictError
from app.core.parsing import BoundedParseError, check_depth, load_bounded_yaml
from app.modules.audit.service import record
from app.modules.customers.approval_service import lock_revision_writes
from app.modules.customers.models import (
    Organization,
    ProfileRevision,
    validate_website,
)

NAMESPACE = uuid.UUID("6f1c6f8e-2d5a-4f5e-9c1e-1d2a3b4c5d6e")

PROFILE_IMPORT_ACTION = "PROFILE_IMPORT_COMMIT"
PROFILE_FORM_ACTION = "PROFILE_FORM_COMMIT"
FIXTURE_ACTOR_EMAIL = "fixture-importer@cyberjab.local"
FIXTURE_BACKFILL_CORRELATION = "backfill-m3-02-fixture-author"

# Imported text is data. These markers make a document unusable as a profile
# rather than something the UI would render; unknown keys never widen trust.
UNSAFE_TEXT_MARKERS = (
    "<script",
    "</script",
    "javascript:",
    "ignore previous instructions",
    "ignore all previous instructions",
    "disregard previous instructions",
    "system prompt",
    "reveal your instructions",
)


@dataclass(frozen=True)
class ProfileIssue:
    field: str | None
    code: str
    message: str


@dataclass(frozen=True)
class CommitOutcome:
    revision: ProfileRevision
    created: bool


@dataclass(frozen=True)
class ParsedProfile:
    content: dict[str, Any]
    timestamp_fields: frozenset[str]


def canonical_digest(payload: object, *, allow_nan: bool = True) -> str:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=allow_nan,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def organization_id(name: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"organization:{name}")


def decode_yaml_text(document: str) -> bytes:
    """A JSON string can carry lone surrogates; they are not valid UTF-8."""
    try:
        return document.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise BoundedParseError("document is not valid UTF-8") from exc


def _unsafe_value(value: object, path: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _unsafe_value(key, f"{path} key" if path else "key")
            _unsafe_value(item, f"{path}.{key}" if path else str(key))
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _unsafe_value(item, f"{path}[{index}]")
        return
    if isinstance(value, str):
        lowered = value.lower()
        for marker in UNSAFE_TEXT_MARKERS:
            if marker in lowered:
                raise BoundedParseError(f"unsafe text at {path or 'document'}")


def assert_safe_content(content: dict[str, Any]) -> None:
    """Reject embedded script and instruction-like text before it can reach the UI."""
    _unsafe_value(content, "")


def _normalize_json(value: Any, path: str, timestamps: set[str]) -> Any:
    """Project YAML-native values onto JSON-safe ones, or reject unsupported types."""
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise BoundedParseError(
                    f"mapping keys must be strings at {path or 'document'}"
                )
            child = f"{path}.{key}" if path else key
            normalized[key] = _normalize_json(item, child, timestamps)
        return normalized
    if isinstance(value, (list, tuple)):
        return [
            _normalize_json(item, f"{path}[{index}]", timestamps)
            for index, item in enumerate(value)
        ]
    if isinstance(value, (datetime, date)):
        timestamps.add(path)
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        raise BoundedParseError(f"unsupported YAML type (binary) at {path or 'document'}")
    if isinstance(value, (set, frozenset)):
        raise BoundedParseError(f"unsupported YAML type (set) at {path or 'document'}")
    if isinstance(value, float) and not math.isfinite(value):
        raise BoundedParseError(f"non-finite number at {path or 'document'}")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise BoundedParseError(f"unsupported YAML type at {path or 'document'}")


def parse_profile_document(raw: bytes) -> ParsedProfile:
    """Parse bounded YAML and normalize the `profile` mapping for JSON storage."""
    data = load_bounded_yaml(raw)
    profile = data.get("profile")
    if not isinstance(profile, dict) or not profile:
        raise BoundedParseError("document must contain a non-empty 'profile' mapping")
    assert_safe_content(profile)
    timestamps: set[str] = set()
    content = cast(dict[str, Any], _normalize_json(profile, "", timestamps))
    return ParsedProfile(content=content, timestamp_fields=frozenset(timestamps))


def normalize_profile_content(content: dict[str, Any]) -> dict[str, Any]:
    """Normalize a form/JSON projection for digest and storage.

    Raises `BoundedParseError` for values JSON/JSONB cannot store (NaN/Infinity,
    binary, sets, non-string keys) instead of failing later in the digest.
    """
    check_depth(content)
    timestamps: set[str] = set()
    return cast(dict[str, Any], _normalize_json(content, "", timestamps))


def parse_profile_file(path: Path) -> dict[str, Any]:
    try:
        return parse_profile_document(path.read_bytes()).content
    except BoundedParseError as exc:
        raise BoundedParseError(f"{path.name}: {exc}") from exc


def validate_profile(
    profile: dict[str, Any],
    *,
    timestamp_fields: frozenset[str] = frozenset(),
) -> list[ProfileIssue]:
    """Blocking semantic issues; unknown keys are preserved and never block."""
    issues: list[ProfileIssue] = []
    for field in ("company", "schema", "sector", "siem", "website", "updated"):
        if field in timestamp_fields:
            issues.append(
                ProfileIssue(
                    field=field,
                    code="PROFILE_FIELD_TYPE",
                    message=f"profile.{field} must be a quoted string (YAML timestamp)",
                )
            )

    company = profile.get("company")
    if not isinstance(company, str) or not company.strip():
        issues.append(
            ProfileIssue(
                field="company",
                code="PROFILE_COMPANY_REQUIRED",
                message="profile.company must be a non-empty string",
            )
        )

    for field in ("schema", "sector", "siem", "website", "updated"):
        value = profile.get(field)
        if value is not None and not isinstance(value, str):
            issues.append(
                ProfileIssue(
                    field=field,
                    code="PROFILE_FIELD_TYPE",
                    message=f"profile.{field} must be a string",
                )
            )

    website = profile.get("website")
    if isinstance(website, str):
        try:
            validate_website(website)
        except ValueError as exc:
            issues.append(
                ProfileIssue(
                    field="website",
                    code="PROFILE_WEBSITE_INVALID",
                    message=f"profile.website is invalid: {exc}",
                )
            )

    for field in ("geo", "platforms", "technologies"):
        value = profile.get(field)
        if value is None:
            continue
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            issues.append(
                ProfileIssue(
                    field=field,
                    code="PROFILE_FIELD_TYPE",
                    message=f"profile.{field} must be a list of strings",
                )
            )
    return issues


def latest_revision(session: Session, customer_id: uuid.UUID) -> ProfileRevision | None:
    return session.execute(
        select(ProfileRevision)
        .where(ProfileRevision.customer_id == customer_id)
        .order_by(ProfileRevision.revision_no.desc())
        .limit(1)
    ).scalar_one_or_none()


def _commit_locked(
    session: Session,
    *,
    customer_id: uuid.UUID,
    profile: dict[str, Any],
    expected_revision: int | None,
    actor_id: uuid.UUID | None,
    action: str,
) -> CommitOutcome:
    current = latest_revision(session, customer_id)
    current_no = current.revision_no if current is not None else 0
    if expected_revision is not None and expected_revision != current_no:
        raise ConflictError("Stale revision: a newer revision exists")

    digest = canonical_digest(profile, allow_nan=False)
    existing = session.execute(
        select(ProfileRevision).where(
            ProfileRevision.customer_id == customer_id,
            ProfileRevision.content_digest == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.revision_no != current_no:
            # Digest uniqueness means an older A cannot be re-appended as A2;
            # say so instead of pretending the current revision is a no-op.
            message = f"Content already exists as revision {existing.revision_no}"
            raise ConflictError(message.lower(), message=message)
        return CommitOutcome(existing, False)

    revision = ProfileRevision(
        id=uuid.uuid4(),
        customer_id=customer_id,
        revision_no=current_no + 1,
        content=profile,
        content_digest=digest,
    )
    session.add(revision)
    session.flush()

    if actor_id is not None:
        record(
            session,
            actor_id=actor_id,
            action=action,
            object_type="profile_revision",
            object_id=revision.id,
            customer_id=customer_id,
            revision_id=revision.id,
            payload={
                "revision_no": revision.revision_no,
                "content_digest": revision.content_digest,
            },
        )
    return CommitOutcome(revision, True)


def commit_profile_revision(
    session: Session,
    *,
    customer_id: uuid.UUID,
    profile: dict[str, Any],
    expected_revision: int | None,
    actor_id: uuid.UUID | None,
    action: str,
) -> CommitOutcome:
    """Append the next revision under CAS and the shared revision lock."""
    lock_revision_writes(session, customer_id, "profile")
    return _commit_locked(
        session,
        customer_id=customer_id,
        profile=profile,
        expected_revision=expected_revision,
        actor_id=actor_id,
        action=action,
    )


def fixture_actor_id(session: Session) -> uuid.UUID | None:
    """The stable non-human actor used by fixture imports and backfill."""
    return cast(
        uuid.UUID | None,
        session.execute(
            text("SELECT id FROM identity.users WHERE email = :email"),
            {"email": FIXTURE_ACTOR_EMAIL},
        ).scalar_one_or_none(),
    )


def require_fixture_actor(session: Session) -> uuid.UUID:
    """The fixture actor is a seed precondition; never create users here."""
    actor_id = fixture_actor_id(session)
    if actor_id is None:
        raise RuntimeError(
            f"fixture actor {FIXTURE_ACTOR_EMAIL} is missing; run seed.py first"
        )
    return actor_id


def _authorless_profile_organizations(session: Session) -> set[str]:
    rows = session.execute(
        text(
            "SELECT DISTINCT o.name FROM customers.profile_revisions r "
            "JOIN customers.organizations o ON o.id = r.customer_id "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM governance.audit_events e "
            "  WHERE e.revision_id = r.id AND e.action = ANY("
            "    ARRAY['PROFILE_IMPORT_COMMIT','PROFILE_FORM_COMMIT']))"
        )
    ).scalars()
    return {str(name) for name in rows}


def backfill_fixture_authors(
    session: Session,
    actor_id: uuid.UUID,
    *,
    allowed_organization_names: Sequence[str] | None = None,
    allow_non_fixture: bool = False,
) -> int:
    """Insert truthful author audit for fixture profile revisions that have none.

    Append-only: only INSERTs audit rows, never updates/deletes a revision or an
    existing audit row. `occurred_at` is the revision's own `created_at`.
    Idempotent through `WHERE NOT EXISTS`.

    By default the caller must name the known fixture organizations; any
    authorless revision outside that set aborts before a single INSERT. An
    explicit `allow_non_fixture=True` is the only way to include it.
    """
    authorless = _authorless_profile_organizations(session)
    allowed = set(allowed_organization_names or ())
    outside = authorless - allowed
    if outside and not allow_non_fixture:
        names = ", ".join(sorted(outside))
        raise ValueError(
            "authorless profile revisions outside fixture organizations: "
            f"{names}; pass allow_non_fixture=True (CLI --allow-non-fixture)"
        )

    filters = [
        "FROM customers.profile_revisions r ",
        "WHERE NOT EXISTS (",
        "  SELECT 1 FROM governance.audit_events e ",
        "  WHERE e.revision_id = r.id AND e.action = ANY(",
        "    ARRAY['PROFILE_IMPORT_COMMIT','PROFILE_FORM_COMMIT']))",
    ]
    parameters: dict[str, object] = {
        "actor_id": actor_id,
        "correlation_id": FIXTURE_BACKFILL_CORRELATION,
    }
    if not allow_non_fixture:
        filters.append(
            " AND r.customer_id IN ("
            "SELECT id FROM customers.organizations WHERE name = ANY(:names))"
        )
        parameters["names"] = sorted(allowed)
    result = session.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, occurred_at, actor_id, action, object_type, object_id, "
            "revision_id, customer_id, correlation_id, payload) "
            "SELECT gen_random_uuid(), r.created_at, :actor_id, "
            "'PROFILE_IMPORT_COMMIT', 'profile_revision', r.id, r.id, "
            "r.customer_id, :correlation_id, "
            "jsonb_build_object('revision_no', r.revision_no, "
            "'content_digest', r.content_digest, 'backfilled', true) "
            + "".join(filters)
        ),
        parameters,
    )
    return int(getattr(result, "rowcount", 0) or 0)


def import_profile(
    session: Session,
    profile: dict[str, Any],
    *,
    actor_id: uuid.UUID | None = None,
    allow_authorless: bool = False,
    action: str = PROFILE_IMPORT_ACTION,
) -> tuple[uuid.UUID, bool]:
    """CLI/fixture import: upsert the organization, then add a revision if changed."""
    if actor_id is None and not allow_authorless:
        raise ValueError("actor_id is required for profile imports")
    name = str(profile["company"])
    existing_id = session.execute(
        select(Organization.id).where(Organization.name == name)
    ).scalar_one_or_none()
    org_id = existing_id or organization_id(name)

    # The lock is taken before the organization upsert so two writers cannot
    # interleave in opposite lock order (advisory key first, row locks second).
    lock_revision_writes(session, org_id, "profile")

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

    outcome = _commit_locked(
        session,
        customer_id=org_id,
        profile=profile,
        expected_revision=None,
        actor_id=actor_id,
        action=action,
    )
    return org_id, outcome.created
