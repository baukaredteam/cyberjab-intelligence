"""Import shared intelligence reports as immutable revisions."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.parsing import load_bounded_yaml
from app.modules.customers.importing import canonical_digest
from app.modules.intelligence.models import Report, ReportRevision, SourceRef

NAMESPACE = uuid.UUID("6f1c6f8e-2d5a-4f5e-9c1e-1d2a3b4c5d6e")
APPLICABILITY = {"partial", "exhaustive"}


def report_id(source_key: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"report:{source_key}")


def parse_report_file(path: Path) -> dict[str, Any]:
    data = load_bounded_yaml(path.read_bytes())
    for field in ("source_key", "title", "summary", "applicability"):
        if not data.get(field):
            raise ValueError(f"{path.name}: missing '{field}'")
    if data["applicability"] not in APPLICABILITY:
        raise ValueError(f"{path.name}: applicability must be one of {sorted(APPLICABILITY)}")
    return data


def import_report(session: Session, data: dict[str, Any]) -> tuple[uuid.UUID, bool]:
    """Dedupe by (source_key, content_digest): same = no-op, new digest = revision."""
    source_key = str(data["source_key"])
    rid = report_id(source_key)
    session.execute(
        text(
            "INSERT INTO intelligence.reports (id, source_key) VALUES (:id, :key) "
            "ON CONFLICT (source_key) DO NOTHING"
        ),
        {"id": rid, "key": source_key},
    )
    rid = session.execute(
        select(Report.id).where(Report.source_key == source_key)
    ).scalar_one()

    digest = canonical_digest(data)
    existing = session.execute(
        select(ReportRevision.id).where(
            ReportRevision.report_id == rid,
            ReportRevision.content_digest == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return rid, False

    next_no = (
        session.execute(
            select(func.coalesce(func.max(ReportRevision.revision_no), 0) + 1).where(
                ReportRevision.report_id == rid
            )
        ).scalar_one()
    )
    revision_id = uuid.uuid4()
    session.add(
        ReportRevision(
            id=revision_id,
            report_id=rid,
            revision_no=next_no,
            title=str(data["title"]),
            summary=str(data["summary"]),
            affected_platforms=list(data.get("affected_platforms") or []),
            applicability=str(data["applicability"]),
            sectors=list(data.get("sectors") or []),
            geography=list(data.get("geography") or []),
            content_digest=digest,
        )
    )
    session.add(
        SourceRef(
            id=uuid.uuid4(),
            report_revision_id=revision_id,
            source_kind="synthetic-advisory",
            source_key=source_key,
        )
    )
    return rid, True
