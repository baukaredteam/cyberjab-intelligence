"""Link one stored feed item to its shared report by canonical digest.

The active link is the existing nullable `intel.feed_items.report_id` slot: this
module resolves the report id before the feed INSERT so the caller writes it in
the same row, never through an UPDATE of an immutable row. Resolution is
deterministic (`uuid5(NAMESPACE, 'report:' + source_key)`, the same namespace as
`app.modules.intelligence.importing`) and idempotent on the feed dedupe key,
which stays `(source_id, external_id, content_digest)`.

The report revision is committed through the single SECURITY DEFINER function
added in 0041; the same feed digest becomes the immutable revision digest, so
the link is verifiable end to end. `intel.feed_report_link_events` only journals
each resolution (`LINKED`/`NO_MATCH`) and is never the active pointer.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError
from app.core.policy import require_customer_access
from app.integrations.threadlinqs_feed_port.port import FeedItemRaw
from app.modules.intelligence.importing import report_id as deterministic_report_id

MAX_TITLE = 300
MAX_SUMMARY = 20000
MAX_SOURCE_KEY = 300
MAX_ARRAY_ITEM = 100
MAX_ARRAY_LENGTH = 50
MAX_EVENTS = 200
SOURCE_KEY_PREFIX = "feed:"
SOURCE_KIND = "threadlinqs-feed"
APPLICABILITY = frozenset({"partial", "exhaustive"})
DEFAULT_APPLICABILITY = "partial"
STATUS_LINKED: LinkStatus = "LINKED"
STATUS_NO_MATCH: LinkStatus = "NO_MATCH"
LinkStatus = Literal["LINKED", "NO_MATCH"]


class ReportLinkError(ValueError):
    """The feed payload cannot be normalized into a linked report."""


@dataclass(frozen=True)
class ReportLink:
    """One resolution outcome; NO_MATCH carries no report identity."""

    status: LinkStatus
    report_id: uuid.UUID | None
    report_digest: str | None
    revision_no: int | None
    reason: str | None = None
    report_revision_id: uuid.UUID | None = None


class FeedReportLinkOut(BaseModel):
    """Read model over the active `feed_items.report_id` plus its audit."

    ``reportDigest`` is the immutable revision digest and ``version`` its
    revision number.
    """

    model_config = ConfigDict(extra="forbid")

    feedItemId: uuid.UUID
    customerId: uuid.UUID
    reportId: uuid.UUID
    feedDigest: str
    reportDigest: str
    version: int
    createdAt: datetime


class FeedReportLinkEventOut(BaseModel):
    """One append-only resolution event; not the active link."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    feedItemDigest: str
    reportId: uuid.UUID | None
    reportDigest: str | None
    status: LinkStatus
    createdAt: datetime


def report_source_key(external_id: str) -> str:
    """Stable report identity across content revisions of one feed item."""
    key = f"{SOURCE_KEY_PREFIX}{external_id}"
    if len(key) > MAX_SOURCE_KEY:
        raise ReportLinkError("external_id exceeds the 300-character source key")
    return key


def report_id_for(external_id: str) -> uuid.UUID:
    """The deterministic id written into the same INSERT as the feed item."""
    return deterministic_report_id(report_source_key(external_id))


def _required_text(payload: dict[str, Any], name: str, *, limit: int) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ReportLinkError(f"payload has no {name}")
    if len(value) > limit:
        raise ReportLinkError(f"{name} exceeds {limit} characters")
    return value


def _text_list(payload: dict[str, Any], name: str) -> list[str]:
    value = payload.get(name)
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ARRAY_LENGTH:
        raise ReportLinkError(f"{name} must be a bounded list of strings")
    if any(
        not isinstance(item, str) or not item or len(item) > MAX_ARRAY_ITEM
        for item in value
    ):
        raise ReportLinkError(f"{name} has a non-string or oversized item")
    return list(value)


def _normalize(raw: FeedItemRaw) -> dict[str, Any]:
    payload = dict(raw.payload)
    applicability = payload.get("applicability", DEFAULT_APPLICABILITY)
    if not isinstance(applicability, str) or applicability not in APPLICABILITY:
        raise ReportLinkError("applicability is not partial or exhaustive")
    return {
        "source_key": report_source_key(raw.external_id),
        "title": _required_text(payload, "title", limit=MAX_TITLE),
        "summary": _required_text(payload, "summary", limit=MAX_SUMMARY),
        "affected_platforms": _text_list(payload, "affected_platforms"),
        "applicability": applicability,
        "sectors": _text_list(payload, "sectors"),
        "geography": _text_list(payload, "geography"),
    }


def resolve_report_id(
    session: Session,
    raw: FeedItemRaw,
    *,
    feed_digest: str,
    source_kind: str = SOURCE_KIND,
) -> ReportLink:
    """Commit (or reuse) the immutable report revision for one feed item.

    A payload that is not a bounded report is a `NO_MATCH`, not an error: the
    feed item is still stored and the journal records why it stayed unlinked.
    """
    try:
        normalized = _normalize(raw)
    except ReportLinkError as exc:
        return ReportLink(
            status=STATUS_NO_MATCH,
            report_id=None,
            report_digest=None,
            revision_no=None,
            reason=str(exc),
        )

    rid = deterministic_report_id(str(normalized["source_key"]))
    row = session.execute(
        text(
            "SELECT linked_report_id AS report_id, "
            "linked_revision_id AS report_revision_id, "
            "linked_revision_no AS revision_no "
            "FROM intel.commit_feed_report_revision("
            ":report_id, :source_key, :title, :summary, "
            "CAST(:platforms AS text[]), :applicability, "
            "CAST(:sectors AS text[]), CAST(:geography AS text[]), "
            ":digest, :source_kind)"
        ),
        {
            "report_id": rid,
            "source_key": normalized["source_key"],
            "title": normalized["title"],
            "summary": normalized["summary"],
            "platforms": normalized["affected_platforms"],
            "applicability": normalized["applicability"],
            "sectors": normalized["sectors"],
            "geography": normalized["geography"],
            "digest": feed_digest,
            "source_kind": source_kind,
        },
    ).mappings().one()
    return ReportLink(
        status=STATUS_LINKED,
        report_id=cast(uuid.UUID, row["report_id"]),
        report_digest=feed_digest,
        revision_no=int(row["revision_no"]),
        report_revision_id=cast(uuid.UUID | None, row["report_revision_id"]),
    )


def record_link_event(
    session: Session,
    *,
    customer_id: uuid.UUID,
    scope: str,
    feed_digest: str,
    link: ReportLink,
) -> None:
    """Append the audit row inside the caller's insert savepoint."""
    session.execute(
        text(
            "INSERT INTO intel.feed_report_link_events ("
            "id, customer_id, scope_key, feed_item_digest, report_id, "
            "report_digest, status) VALUES ("
            ":id, :customer_id, :scope_key, :feed_digest, :report_id, "
            ":report_digest, :status)"
        ),
        {
            "id": uuid.uuid4(),
            "customer_id": customer_id,
            "scope_key": scope,
            "feed_digest": feed_digest,
            "report_id": link.report_id,
            "report_digest": link.report_digest,
            "status": link.status,
        },
    )


def get_link(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    item_id: uuid.UUID,
) -> FeedReportLinkOut:
    """Read one active link; a foreign id or an unlinked item is a 404."""
    require_customer_access(identity, customer_id)
    item = session.execute(
        text(
            "SELECT id, customer_id, content_digest, report_id "
            "FROM intel.authorized_feed_items("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :item_id"
        ),
        {
            "scope_key": _scope(customer_id),
            "ids": [customer_id],
            "item_id": item_id,
        },
    ).mappings().one_or_none()
    if item is None:
        raise NotFoundError("Feed item not found")
    if item["report_id"] is None:
        raise NotFoundError("Feed item has no report link")

    event = session.execute(
        text(
            "SELECT report_digest, report_version, created_at "
            "FROM intel.authorized_feed_report_events("
            ":scope_key, CAST(:ids AS uuid[])) "
            "WHERE feed_item_digest = :feed_digest AND status = 'LINKED' "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        {
            "scope_key": _scope(customer_id),
            "ids": [customer_id],
            "feed_digest": str(item["content_digest"]),
        },
    ).mappings().one_or_none()
    if event is None or event["report_digest"] is None:
        raise NotFoundError("Feed item has no report link")
    if event["report_version"] is None:
        raise NotFoundError("Feed item has no report link")

    return FeedReportLinkOut(
        feedItemId=cast(uuid.UUID, item["id"]),
        customerId=cast(uuid.UUID, item["customer_id"]),
        reportId=cast(uuid.UUID, item["report_id"]),
        feedDigest=str(item["content_digest"]),
        reportDigest=str(event["report_digest"]),
        version=int(event["report_version"]),
        createdAt=cast(datetime, event["created_at"]),
    )


def list_events(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    limit: int = 100,
) -> list[FeedReportLinkEventOut]:
    """One bounded page of resolution events for the caller's scope."""
    require_customer_access(identity, customer_id)
    bounded = max(1, min(limit, MAX_EVENTS))
    rows = session.execute(
        text(
            "SELECT id, customer_id, feed_item_digest, report_id, "
            "report_digest, status, created_at "
            "FROM intel.authorized_feed_report_events("
            ":scope_key, CAST(:ids AS uuid[])) "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        ),
        {
            "scope_key": _scope(customer_id),
            "ids": [customer_id],
            "limit": bounded,
        },
    ).mappings()
    return [
        FeedReportLinkEventOut(
            id=cast(uuid.UUID, row["id"]),
            customerId=cast(uuid.UUID, row["customer_id"]),
            feedItemDigest=str(row["feed_item_digest"]),
            reportId=cast(uuid.UUID | None, row["report_id"]),
            reportDigest=cast(str | None, row["report_digest"]),
            status=cast(LinkStatus, row["status"]),
            createdAt=cast(datetime, row["created_at"]),
        )
        for row in rows
    ]


def _scope(customer_id: uuid.UUID) -> str:
    return f"customer:{customer_id}"


MAX_QUERY_CHARS = 20000
MAX_QUERY_ITEMS = 20


@dataclass(frozen=True)
class ReportQueryAttachment:
    """Read-only Sigma/Splunk attachments extracted from a report payload."""

    sigma: tuple[str, ...] = ()
    splunk: tuple[str, ...] = ()


def _bounded_queries(payload: Mapping[str, Any], name: str) -> tuple[str, ...]:
    value = payload.get(name)
    if value is None:
        return ()
    if isinstance(value, str):
        raw_values: list[object] = [value]
    elif isinstance(value, list):
        raw_values = list(value)
    else:
        raise ReportLinkError(f"{name} must be a string or a list of strings")
    if len(raw_values) > MAX_QUERY_ITEMS:
        raise ReportLinkError(f"{name} exceeds {MAX_QUERY_ITEMS} entries")
    queries: list[str] = []
    for item in raw_values:
        if not isinstance(item, str) or not item.strip():
            raise ReportLinkError(f"{name} has a non-string or blank entry")
        if len(item) > MAX_QUERY_CHARS:
            raise ReportLinkError(f"{name} entry exceeds {MAX_QUERY_CHARS} characters")
        queries.append(item)
    return tuple(queries)


def read_query_attachments(payload: Mapping[str, Any]) -> ReportQueryAttachment:
    """Read attached Sigma/Splunk queries without mutating or executing them."""
    return ReportQueryAttachment(
        sigma=_bounded_queries(payload, "sigma"),
        splunk=_bounded_queries(payload, "splunk"),
    )


__all__ = [
    "MAX_EVENTS",
    "MAX_QUERY_CHARS",
    "MAX_QUERY_ITEMS",
    "STATUS_LINKED",
    "STATUS_NO_MATCH",
    "FeedReportLinkEventOut",
    "FeedReportLinkOut",
    "ReportLink",
    "ReportLinkError",
    "ReportQueryAttachment",
    "get_link",
    "list_events",
    "read_query_attachments",
    "record_link_event",
    "report_id_for",
    "report_source_key",
    "resolve_report_id",
]
