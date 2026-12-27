"""Manual single-report import into an existing feed source; ``enabled`` does not gate it."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import InternalError, NotFoundError
from app.core.logging import get_correlation_id
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record as record_audit
from app.modules.intel import feed_ingestion, report_link

logger = logging.getLogger(__name__)

IMPORT_ROLES = ("ANALYST", "CUSTOMER_STEWARD")
IMPORTED_ACTION = "FEED_REPORT_IMPORTED"
SOURCE_KIND_MANUAL = "manual-import"

MAX_ATTACHMENTS = 20
MAX_ATTACHMENT_CHARS = 200_000
MAX_ATTACHMENT_ITEM_CHARS = 20_000
MAX_EXTERNAL_ID = 295
EXTERNAL_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:+/=-]{0,294}$"
PUBLISHED_AT_PATTERN = (
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)
_PUBLISHED_AT = re.compile(PUBLISHED_AT_PATTERN)
MAX_RAW_BYTES = 64 * 1024
# intel.feed_items.ck_intel_item_raw_size caps pg_column_size(raw) at 65536;
# jsonb adds container/JEntry/key overhead over canonical JSON text (<= 230 B
# measured for this fixed schema), so 1024 B of headroom keeps every accepted
# canonical payload under the constraint.
RAW_JSONB_SAFETY_BYTES = 1024
MAX_CANONICAL_RAW_BYTES = MAX_RAW_BYTES - RAW_JSONB_SAFETY_BYTES
MIN_PUBLISHED_AT = datetime(1970, 1, 1, tzinfo=UTC)
# Max IANA offset is +14:00: 09:59:59Z stays within year 9999 in any session
# timezone, while 10:00:00Z becomes year 10000 under +14:00 and breaks reads.
MAX_PUBLISHED_AT = datetime(9999, 12, 31, 9, 59, 59, tzinfo=UTC)

ListText = Annotated[str, Field(min_length=1, max_length=100)]
QueryText = Annotated[str, Field(min_length=1, max_length=MAX_ATTACHMENT_ITEM_CHARS)]
AllowedTlp = Literal["CLEAR", "GREEN", "AMBER", "UNKNOWN"]
_INVISIBLE_FILLERS = frozenset(
    {
        "\u00ad",
        "\u034f",
        "\u115f",
        "\u1160",
        "\u180e",
        "\u2800",
        "\u3164",
        "\uffa0",
        "\ufeff",
    }
)


def _has_visible_char(value: str) -> bool:
    return any(
        ch not in _INVISIBLE_FILLERS
        and ch.isprintable()
        and not ch.isspace()
        and unicodedata.category(ch)[0] not in {"C", "Z", "M"}
        for ch in value
    )


def _valid_text(value: str) -> bool:
    return "\x00" not in value and _has_visible_char(value)


class ReportBodyIn(BaseModel):
    """Bounded report body; field names match the report revision columns."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=20000)
    affectedPlatforms: list[ListText] = Field(default_factory=list, max_length=50)
    applicability: Literal["partial", "exhaustive"] = "partial"
    sectors: list[ListText] = Field(default_factory=list, max_length=50)
    geography: list[ListText] = Field(default_factory=list, max_length=50)
    sigma: list[QueryText] = Field(default_factory=list)
    splunk: list[QueryText] = Field(default_factory=list)

    @field_validator("title", "summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not _valid_text(value):
            raise ValueError("must contain a visible character and no NUL")
        return value

    @field_validator("affectedPlatforms", "sectors", "geography")
    @classmethod
    def _no_blank_entries(cls, value: list[str]) -> list[str]:
        if any(not _valid_text(item) for item in value):
            raise ValueError("entries must contain a visible character and no NUL")
        return value

    @model_validator(mode="after")
    def _bounded_attachments(self) -> ReportBodyIn:
        attachments = (*self.sigma, *self.splunk)
        if any(not _valid_text(item) for item in attachments):
            raise ValueError(
                "attachments must contain a visible character and no NUL"
            )
        if len(attachments) > MAX_ATTACHMENTS:
            raise ValueError(f"at most {MAX_ATTACHMENTS} attachments are allowed")
        if sum(len(item) for item in attachments) > MAX_ATTACHMENT_CHARS:
            raise ValueError(
                f"attachments exceed {MAX_ATTACHMENT_CHARS} characters in total"
            )
        return self


class ReportImportIn(BaseModel):
    """One manual report import request; unknown keys are refused, not ignored.
    The canonical JSON payload is limited to 64512 bytes (422 above it);
    publishedAt must normalize to UTC within 1970-01-01T00:00:00Z..9999-12-31T09:59:59Z."""

    model_config = ConfigDict(extra="forbid")

    externalId: str = Field(
        min_length=1, max_length=MAX_EXTERNAL_ID, pattern=EXTERNAL_ID_PATTERN
    )
    publishedAt: datetime
    tlp: AllowedTlp = "UNKNOWN"
    report: ReportBodyIn

    @field_validator("publishedAt", mode="before")
    @classmethod
    def _iso_string(cls, value: Any) -> Any:
        if not isinstance(value, str) or _PUBLISHED_AT.fullmatch(value) is None:
            raise ValueError("publishedAt must be an ISO-8601 datetime with timezone")
        return value

    @field_validator("publishedAt")
    @classmethod
    def _timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("publishedAt must include a timezone offset")
        try:
            utc = value.astimezone(UTC)
        except (OverflowError, ValueError) as exc:
            raise ValueError("publishedAt is out of the supported range") from exc
        if not MIN_PUBLISHED_AT <= utc <= MAX_PUBLISHED_AT:
            raise ValueError("publishedAt is out of the supported range")
        return utc

    @model_validator(mode="after")
    def _canonical_raw_budget(self) -> ReportImportIn:
        raw = canonical_raw_json(_report_payload(self.report))
        if len(raw.encode("utf-8")) > MAX_CANONICAL_RAW_BYTES:
            raise ValueError(
                "canonical report payload exceeds "
                f"{MAX_CANONICAL_RAW_BYTES} bytes"
            )
        return self


class ReportImportOut(BaseModel):
    """The immutable result of one import; duplicates replay the same values."""

    model_config = ConfigDict(extra="forbid")

    feedItemId: uuid.UUID
    customerId: uuid.UUID
    sourceId: uuid.UUID
    externalId: str
    contentDigest: str
    tlp: AllowedTlp
    publishedAt: datetime
    reportId: uuid.UUID
    reportRevisionId: uuid.UUID
    revisionNo: int
    status: Literal["LINKED"]
    created: bool


def canonical_utc(value: datetime) -> str:
    """Canonical UTC timestamp used both in the digest and the stored item."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _report_payload(report: ReportBodyIn) -> dict[str, object]:
    payload: dict[str, object] = {
        "title": report.title,
        "summary": report.summary,
        "affected_platforms": list(report.affectedPlatforms),
        "applicability": report.applicability,
        "sectors": list(report.sectors),
        "geography": list(report.geography),
    }
    if report.sigma:
        payload["sigma"] = list(report.sigma)
    if report.splunk:
        payload["splunk"] = list(report.splunk)
    return payload


def canonical_raw_json(payload: dict[str, object]) -> str:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def _raw_item(
    body: ReportImportIn, *, mcp_source_id: uuid.UUID
) -> feed_ingestion.FeedItemRaw:
    return feed_ingestion.FeedItemRaw(
        external_id=body.externalId,
        source_id=str(mcp_source_id),
        published_at=canonical_utc(body.publishedAt),
        payload=_report_payload(body.report),
        tlp=body.tlp,
    )


def _feed_channel_id(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
) -> uuid.UUID:
    source = feed_ingestion._source_row(session, identity, customer_id, source_id)
    if source is None:
        raise NotFoundError("Feed source not found")
    feed_id = feed_ingestion._feed_source_id(
        session, identity, customer_id, source_id
    )
    if feed_id is None:
        raise NotFoundError("Feed source not found")
    return feed_id


def _existing_revision(
    session: Session, raw: feed_ingestion.FeedItemRaw, *, digest: str
) -> report_link.ReportLink:
    """Re-read the revision of an already stored digest without writing.

    ``commit_feed_report_revision`` is idempotent on ``(report_id, digest)``:
    for an existing revision it returns the same revision id and number.
    """
    with session.begin_nested():
        session.execute(text("SELECT set_config('app.feed_ingest', 'true', true)"))
        link = report_link.resolve_report_id(
            session, raw, feed_digest=digest, source_kind=SOURCE_KIND_MANUAL
        )
        session.execute(text("SELECT set_config('app.feed_ingest', 'false', true)"))
    if (
        link.status != report_link.STATUS_LINKED
        or link.report_id is None
        or link.report_revision_id is None
        or link.revision_no is None
    ):
        raise RuntimeError("existing feed item has no linked report revision")
    return link


def _log_db_failure(exc: SQLAlchemyError) -> None:
    orig = getattr(exc, "orig", None)
    sqlstate = (
        getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None) or "-"
    )
    logger.warning(
        "report import db failure: %s %s %s",
        type(exc).__name__,
        sqlstate,
        get_correlation_id() or "-",
    )


def commit_import(session: Session) -> None:
    try:
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        _log_db_failure(exc)
        raise InternalError() from None


def import_report(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: ReportImportIn,
) -> tuple[ReportImportOut, bool]:
    """Returns the response and whether the import created a new item."""
    require_customer_access(identity, customer_id)
    require_role(identity, *IMPORT_ROLES)
    try:
        return _import_report(
            session,
            identity,
            customer_id=customer_id,
            source_id=source_id,
            body=body,
        )
    except SQLAlchemyError as exc:
        session.rollback()
        _log_db_failure(exc)
        raise InternalError() from None


def _import_report(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: ReportImportIn,
) -> tuple[ReportImportOut, bool]:
    feed_id = _feed_channel_id(
        session, identity, customer_id=customer_id, source_id=source_id
    )
    raw = _raw_item(body, mcp_source_id=source_id)
    outcome = feed_ingestion.ingest_items(
        session,
        identity,
        customer_id=customer_id,
        feed_id=feed_id,
        items=(raw,),
        source_kind=SOURCE_KIND_MANUAL,
    )
    entry = outcome.items[0]
    if entry.status == "RESTRICTED":
        raise RuntimeError("a restricted TLP item reached the report import")

    created = entry.status == "STORED"
    digest = entry.content_digest
    if digest is None or entry.feed_item_id is None:
        raise RuntimeError("the report import produced no feed item identity")

    if created:
        report_id = entry.report_id
        revision_id = entry.report_revision_id
        revision_no = entry.revision_no
    else:
        if entry.report_id is None:
            raise RuntimeError("existing feed item has no linked report")
        link = _existing_revision(session, raw, digest=digest)
        if link.report_id != entry.report_id:
            raise RuntimeError("existing feed item links to another report")
        report_id = link.report_id
        revision_id = link.report_revision_id
        revision_no = link.revision_no

    if report_id is None or revision_id is None or revision_no is None:
        raise RuntimeError("the report import did not resolve a LINKED revision")

    if created:
        record_audit(
            session,
            actor_id=identity.user_id,
            action=IMPORTED_ACTION,
            object_type="feed_source",
            object_id=feed_id,
            customer_id=customer_id,
            payload={
                "feedItemId": str(entry.feed_item_id),
                "reportId": str(report_id),
                "reportRevisionId": str(revision_id),
                "externalId": raw.external_id,
                "contentDigest": digest,
            },
        )

    out = ReportImportOut(
        feedItemId=entry.feed_item_id,
        customerId=customer_id,
        sourceId=source_id,
        externalId=body.externalId,
        contentDigest=digest,
        tlp=body.tlp,
        publishedAt=body.publishedAt.astimezone(UTC),
        reportId=report_id,
        reportRevisionId=revision_id,
        revisionNo=revision_no,
        status="LINKED",
        created=created,
    )
    return out, created


__all__ = [
    "EXTERNAL_ID_PATTERN",
    "IMPORTED_ACTION",
    "IMPORT_ROLES",
    "MAX_ATTACHMENTS",
    "MAX_ATTACHMENT_CHARS",
    "MAX_CANONICAL_RAW_BYTES",
    "MAX_PUBLISHED_AT",
    "MAX_RAW_BYTES",
    "MIN_PUBLISHED_AT",
    "PUBLISHED_AT_PATTERN",
    "RAW_JSONB_SAFETY_BYTES",
    "SOURCE_KIND_MANUAL",
    "ReportBodyIn",
    "ReportImportIn",
    "ReportImportOut",
    "canonical_raw_json",
    "canonical_utc",
    "commit_import",
    "import_report",
]
