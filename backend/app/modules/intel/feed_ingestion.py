"""Generic MCP source configuration, idempotent feed ingestion and scoped reads.

The runtime role never SELECTs an `intel` table: every read goes through a
SECURITY DEFINER projection that intersects the caller-supplied customer ids
with `app.current_customer_ids()`. Ingestion is idempotent on
`(source_id, external_id, content_digest)`, and an item whose TLP forbids
redistribution is counted but never stored.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.db_errors import integrity_error
from app.core.errors import NotFoundError
from app.core.policy import require_customer_access
from app.integrations.mcp_source.config import (
    validate_auth_mode,
    validate_auth_secret_ref,
    validate_source_reliability,
    validate_sync_schedule,
    validate_tool_allowlist,
    validate_url,
)
from app.integrations.mcp_source.mock_adapter import MockMcpSourcePort
from app.integrations.mcp_source.port import (
    McpSourceConfig,
    SourceReliability,
)
from app.integrations.threadlinqs_feed_port.mock_adapter import (
    MockThreadlinqsFeedPort,
)
from app.integrations.threadlinqs_feed_port.port import (
    MAX_PAGE,
    FeedItemRaw,
    ThreadlinqsFeedPort,
)
from app.modules.audit.service import record as record_audit
from app.modules.intel import report_link

SCOPE_PREFIX = "customer:"
RESTRICTED_TLP = frozenset({"RED", "AMBER+STRICT"})
FEED_ITEM_UNIQUE = "uq_intel_item_exact"
FETCHED_ACTION = "FEED_FETCHED"
SOURCE_CREATED_ACTION = "FEED_SOURCE_CREATED"
SOURCE_STATUS_ACTION = "FEED_SOURCE_STATUS"


class McpSourceConfigIn(BaseModel):
    """A generic MCP source; the URL/token are configuration, not domain data."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)
    authMode: Literal["cimd_oauth", "token_header"]
    authSecretRef: str = Field(min_length=1, max_length=300)
    toolAllowlist: list[str] = Field(min_length=1, max_length=32)
    syncSchedule: str = Field(min_length=1, max_length=80)
    enabled: bool = False
    sourceReliability: SourceReliability

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        return validate_url(value)

    @field_validator("authMode")
    @classmethod
    def _auth_mode(cls, value: str) -> str:
        return validate_auth_mode(value)

    @field_validator("authSecretRef")
    @classmethod
    def _secret_ref(cls, value: str) -> str:
        return validate_auth_secret_ref(value)

    @field_validator("toolAllowlist")
    @classmethod
    def _tools(cls, value: list[str]) -> list[str]:
        return list(validate_tool_allowlist(value))

    @field_validator("syncSchedule")
    @classmethod
    def _schedule(cls, value: str) -> str:
        return validate_sync_schedule(value)

    @field_validator("sourceReliability")
    @classmethod
    def _reliability(cls, value: str) -> str:
        return validate_source_reliability(value)


class McpSourceConfigOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    url: str
    authMode: Literal["cimd_oauth", "token_header"]
    authSecretRef: str
    toolAllowlist: list[str]
    syncSchedule: str
    enabled: bool
    sourceReliability: SourceReliability
    status: Literal["ACTIVE", "PAUSED"]
    createdAt: datetime


class McpSourceStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class FeedItemIn(BaseModel):
    """Bounded transport shape for a normalized item; provider-neutral."""

    model_config = ConfigDict(extra="forbid")

    sourceId: uuid.UUID
    externalId: str = Field(min_length=1, max_length=300)
    payload: dict[str, Any]
    tlp: str | None = Field(default=None, max_length=20)


class FeedItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    sourceId: uuid.UUID
    externalId: str
    contentDigest: str
    title: str | None
    tlp: str | None
    publishedAt: datetime | None
    fetchedAt: datetime
    reportId: uuid.UUID | None


class FeedSyncOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sourceId: uuid.UUID
    enabled: bool
    fetched: int
    stored: int
    duplicates: int
    tlpRestricted: int
    nextCursor: str | None


IngestStatus = Literal["STORED", "DUPLICATE", "RESTRICTED"]


@dataclass(frozen=True)
class IngestedItem:
    """One item's ingestion result; ids are present for stored and duplicate items."""

    status: IngestStatus
    external_id: str
    content_digest: str | None = None
    feed_item_id: uuid.UUID | None = None
    report_id: uuid.UUID | None = None
    report_revision_id: uuid.UUID | None = None
    revision_no: int | None = None


@dataclass(frozen=True)
class IngestOutcome:
    """Per-item results plus the counts a fetch cycle reports."""

    items: tuple[IngestedItem, ...]
    stored: int
    duplicates: int
    tlp_restricted: int


def scope_key(customer_id: uuid.UUID) -> str:
    return f"{SCOPE_PREFIX}{customer_id}"


def feed_content_digest(raw: FeedItemRaw) -> str:
    """Canonical sha256 over the normalized item; key order never matters."""
    material = {
        "external_id": raw.external_id,
        "source_id": raw.source_id,
        "published_at": raw.published_at,
        "payload": dict(raw.payload),
    }
    canonical = json.dumps(
        material,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _row(mapping: Mapping[Any, Any]) -> dict[str, Any]:
    return {str(key): value for key, value in mapping.items()}


def _is_expected_duplicate(exc: IntegrityError) -> bool:
    """Only the item dedupe unique violation counts as a duplicate.

    A foreign-key or grant failure inside the savepoint must surface instead of
    being counted as a benign repeat.
    """
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    constraint = getattr(getattr(orig, "diag", None), "constraint_name", None)
    return sqlstate == "23505" and constraint == FEED_ITEM_UNIQUE


def _source_row(
    session: Session, identity: Identity, customer_id: uuid.UUID, source_id: uuid.UUID
) -> dict[str, Any] | None:
    row = session.execute(
        text(
            "SELECT id, customer_id, url, auth_mode, auth_secret_ref, "
            "tool_allowlist, sync_schedule, enabled, source_reliability, status, "
            "created_at FROM intel.authorized_mcp_sources("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :source_id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "source_id": source_id,
        },
    ).mappings().one_or_none()
    return _row(row) if row else None


def _source_out(row: Mapping[str, Any]) -> McpSourceConfigOut:
    return McpSourceConfigOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        url=str(row["url"]),
        authMode=cast(Any, row["auth_mode"]),
        authSecretRef=str(row["auth_secret_ref"]),
        toolAllowlist=list(cast(Sequence[str], row["tool_allowlist"])),
        syncSchedule=str(row["sync_schedule"]),
        enabled=bool(row["enabled"]),
        sourceReliability=cast(Any, row["source_reliability"]),
        status=cast(Any, row["status"]),
        createdAt=cast(datetime, row["created_at"]),
    )


def _config(row: Mapping[str, Any]) -> McpSourceConfig:
    return McpSourceConfig(
        config_id=cast(uuid.UUID, row["id"]),
        customer_id=cast(uuid.UUID, row["customer_id"]),
        url=str(row["url"]),
        auth_mode=cast(Any, row["auth_mode"]),
        auth_secret_ref=str(row["auth_secret_ref"]),
        tool_allowlist=tuple(cast(Sequence[str], row["tool_allowlist"])),
        sync_schedule=str(row["sync_schedule"]),
        enabled=bool(row["enabled"]),
        source_reliability=cast(Any, row["source_reliability"]),
    )


def _feed_source_id(
    session: Session, identity: Identity, customer_id: uuid.UUID, source_id: uuid.UUID
) -> uuid.UUID | None:
    return session.execute(
        text(
            "SELECT id FROM intel.authorized_feed_sources("
            ":scope_key, CAST(:ids AS uuid[])) WHERE mcp_source_id = :source_id "
            "ORDER BY created_at, id LIMIT 1"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "source_id": source_id,
        },
    ).scalar_one_or_none()


def create_source(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    body: McpSourceConfigIn,
) -> McpSourceConfigOut:
    """Create one source configuration and its primary feed channel."""
    require_customer_access(identity, customer_id)
    source_id = uuid.uuid4()
    feed_id = uuid.uuid4()
    try:
        session.execute(
            text(
                "INSERT INTO intel.mcp_sources ("
                "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, status) "
                "VALUES (:id, :customer_id, :scope_key, :url, :auth_mode, "
                ":auth_secret_ref, :tool_allowlist, :sync_schedule, :enabled, "
                ":source_reliability, 'ACTIVE')"
            ),
            {
                "id": source_id,
                "customer_id": customer_id,
                "scope_key": scope_key(customer_id),
                "url": body.url,
                "auth_mode": body.authMode,
                "auth_secret_ref": body.authSecretRef,
                "tool_allowlist": body.toolAllowlist,
                "sync_schedule": body.syncSchedule,
                "enabled": body.enabled,
                "source_reliability": body.sourceReliability,
            },
        )
        session.execute(
            text(
                "INSERT INTO intel.feed_sources ("
                "id, customer_id, scope_key, mcp_source_id, channel_key, "
                "source_reliability, status) VALUES ("
                ":id, :customer_id, :scope_key, :mcp_source_id, 'primary', "
                ":source_reliability, 'ACTIVE')"
            ),
            {
                "id": feed_id,
                "customer_id": customer_id,
                "scope_key": scope_key(customer_id),
                "mcp_source_id": source_id,
                "source_reliability": body.sourceReliability,
            },
        )
    except IntegrityError as exc:
        raise integrity_error(
            exc,
            conflict="Feed source already exists",
            missing="Customer not found",
        ) from exc
    record_audit(
        session,
        actor_id=identity.user_id,
        action=SOURCE_CREATED_ACTION,
        object_type="feed_source",
        object_id=feed_id,
        customer_id=customer_id,
        payload={
            "mcpSourceId": str(source_id),
            "authMode": body.authMode,
            "enabled": body.enabled,
            "toolCount": len(body.toolAllowlist),
        },
    )
    session.flush()
    row = _source_row(session, identity, customer_id, source_id)
    if row is None:
        raise RuntimeError("the created MCP source is not visible to its owner")
    return _source_out(row)


def update_source_status(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    body: McpSourceStatusIn,
) -> McpSourceConfigOut:
    """Enable/disable through the definer mutation; no direct UPDATE grant."""
    require_customer_access(identity, customer_id)
    changed = session.execute(
        text(
            "SELECT intel.set_mcp_source_enabled("
            ":scope_key, CAST(:ids AS uuid[]), :source_id, :enabled)"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "source_id": source_id,
            "enabled": body.enabled,
        },
    ).scalar_one()
    if not changed:
        raise NotFoundError("Feed source not found")
    record_audit(
        session,
        actor_id=identity.user_id,
        action=SOURCE_STATUS_ACTION,
        object_type="feed_source",
        object_id=source_id,
        customer_id=customer_id,
        payload={"enabled": body.enabled},
    )
    session.flush()
    row = _source_row(session, identity, customer_id, source_id)
    if row is None:
        raise RuntimeError("the updated MCP source is not visible to its owner")
    return _source_out(row)


def list_sources(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[McpSourceConfigOut]:
    rows = session.execute(
        text(
            "SELECT id, customer_id, url, auth_mode, auth_secret_ref, "
            "tool_allowlist, sync_schedule, enabled, source_reliability, status, "
            "created_at FROM intel.authorized_mcp_sources("
            ":scope_key, CAST(:ids AS uuid[])) ORDER BY created_at, id"
        ),
        {"scope_key": scope_key(customer_id), "ids": _ids(identity, customer_id)},
    ).mappings()
    return [_source_out(_row(row)) for row in rows]


def _existing_item(
    session: Session,
    *,
    customer_id: uuid.UUID,
    feed_id: uuid.UUID,
    external_id: str,
    content_digest: str,
) -> Mapping[str, Any] | None:
    """Definer-projection duplicate check; the runtime role cannot read the table."""
    row = session.execute(
        text(
            "SELECT id, report_id FROM intel.authorized_feed_items("
            ":scope_key, CAST(:ids AS uuid[])) "
            "WHERE source_id = :source_id AND external_id = :external_id "
            "AND content_digest = :content_digest LIMIT 1"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": [customer_id],
            "source_id": feed_id,
            "external_id": external_id,
            "content_digest": content_digest,
        },
    ).mappings().first()
    return _row(row) if row is not None else None


def _duplicate_item(
    raw: FeedItemRaw, *, digest: str, existing: Mapping[str, Any] | None
) -> IngestedItem:
    return IngestedItem(
        status="DUPLICATE",
        external_id=raw.external_id,
        content_digest=digest,
        feed_item_id=cast(uuid.UUID | None, existing["id"]) if existing else None,
        report_id=(
            cast(uuid.UUID | None, existing["report_id"]) if existing else None
        ),
    )


def ingest_items(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    feed_id: uuid.UUID,
    items: Sequence[FeedItemRaw],
    source_kind: str = report_link.SOURCE_KIND,
) -> IngestOutcome:
    """Ingest normalized items into one feed channel; idempotent per digest."""
    require_customer_access(identity, customer_id)
    results: list[IngestedItem] = []
    stored = 0
    duplicates = 0
    restricted = 0
    for raw in items:
        if (raw.tlp or "").upper() in RESTRICTED_TLP:
            restricted += 1
            results.append(
                IngestedItem(status="RESTRICTED", external_id=raw.external_id)
            )
            continue
        digest = feed_content_digest(raw)
        # The runtime role has no SELECT privilege, so ON CONFLICT (which
        # needs to read the arbiter index) is replaced by a definer-projection
        # existence check plus a savepoint for the rare insert race.
        existing = _existing_item(
            session,
            customer_id=customer_id,
            feed_id=feed_id,
            external_id=raw.external_id,
            content_digest=digest,
        )
        if existing is not None:
            duplicates += 1
            results.append(_duplicate_item(raw, digest=digest, existing=existing))
            continue
        try:
            with session.begin_nested():
                # The definer commit path requires the transaction-local
                # service flag; it is set only around this call, so a rolled
                # back savepoint restores the previous value.
                session.execute(
                    text("SELECT set_config('app.feed_ingest', 'true', true)")
                )
                # Resolve before the INSERT so the link lands in the same
                # immutable row; a malformed payload becomes NO_MATCH, never an
                # error that would drop the item.
                link = report_link.resolve_report_id(
                    session, raw, feed_digest=digest, source_kind=source_kind
                )
                session.execute(
                    text("SELECT set_config('app.feed_ingest', 'false', true)")
                )
                item_id = uuid.uuid4()
                session.execute(
                    text(
                        "INSERT INTO intel.feed_items ("
                        "id, customer_id, scope_key, source_id, external_id, "
                        "content_digest, raw, tlp, published_at, fetched_at, "
                        "report_id) VALUES ("
                        ":id, :customer_id, :scope_key, :source_id, :external_id, "
                        ":content_digest, CAST(:raw AS jsonb), :tlp, "
                        "CAST(:published_at AS timestamptz), now(), :report_id)"
                    ),
                    {
                        "id": item_id,
                        "customer_id": customer_id,
                        "scope_key": scope_key(customer_id),
                        "source_id": feed_id,
                        "external_id": raw.external_id,
                        "content_digest": digest,
                        "raw": json.dumps(
                            dict(raw.payload),
                            sort_keys=True,
                            separators=(",", ":"),
                            ensure_ascii=True,
                        ),
                        "tlp": raw.tlp,
                        "published_at": raw.published_at,
                        "report_id": link.report_id,
                    },
                )
                report_link.record_link_event(
                    session,
                    customer_id=customer_id,
                    scope=scope_key(customer_id),
                    feed_digest=digest,
                    link=link,
                )
        except IntegrityError as exc:
            if _is_expected_duplicate(exc):
                duplicates += 1
                results.append(
                    _duplicate_item(
                        raw,
                        digest=digest,
                        existing=_existing_item(
                            session,
                            customer_id=customer_id,
                            feed_id=feed_id,
                            external_id=raw.external_id,
                            content_digest=digest,
                        ),
                    )
                )
                continue
            raise
        stored += 1
        results.append(
            IngestedItem(
                status="STORED",
                external_id=raw.external_id,
                content_digest=digest,
                feed_item_id=item_id,
                report_id=link.report_id,
                report_revision_id=link.report_revision_id,
                revision_no=link.revision_no,
            )
        )
    return IngestOutcome(
        items=tuple(results),
        stored=stored,
        duplicates=duplicates,
        tlp_restricted=restricted,
    )


def fetch_source(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    feed_port: ThreadlinqsFeedPort | None = None,
) -> FeedSyncOut:
    """One idempotent fetch cycle; a disabled source makes zero port calls."""
    require_customer_access(identity, customer_id)
    row = _source_row(session, identity, customer_id, source_id)
    if row is None:
        raise NotFoundError("Feed source not found")
    config = _config(row)
    if not config.enabled:
        return FeedSyncOut(
            sourceId=source_id,
            enabled=False,
            fetched=0,
            stored=0,
            duplicates=0,
            tlpRestricted=0,
            nextCursor=None,
        )

    feed_id = _feed_source_id(session, identity, customer_id, source_id)
    if feed_id is None:
        raise NotFoundError("Feed source not found")
    port = feed_port or MockThreadlinqsFeedPort(MockMcpSourcePort(), config)
    page = port.list_since(None, MAX_PAGE)
    outcome = ingest_items(
        session,
        identity,
        customer_id=customer_id,
        feed_id=feed_id,
        items=page.items,
    )

    record_audit(
        session,
        actor_id=identity.user_id,
        action=FETCHED_ACTION,
        object_type="feed_source",
        object_id=feed_id,
        customer_id=customer_id,
        payload={
            "mcpSourceId": str(source_id),
            "fetched": len(page.items),
            "stored": outcome.stored,
            "duplicates": outcome.duplicates,
            "tlpRestricted": outcome.tlp_restricted,
        },
    )
    return FeedSyncOut(
        sourceId=source_id,
        enabled=True,
        fetched=len(page.items),
        stored=outcome.stored,
        duplicates=outcome.duplicates,
        tlpRestricted=outcome.tlp_restricted,
        nextCursor=page.next_cursor,
    )


def _item_out(row: Mapping[str, Any]) -> FeedItemOut:
    raw = row["raw"]
    title = raw.get("title") if isinstance(raw, Mapping) else None
    return FeedItemOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        sourceId=cast(uuid.UUID, row["source_id"]),
        externalId=str(row["external_id"]),
        contentDigest=str(row["content_digest"]),
        title=title if isinstance(title, str) else None,
        tlp=cast(str | None, row["tlp"]),
        publishedAt=cast(datetime | None, row["published_at"]),
        fetchedAt=cast(datetime, row["fetched_at"]),
        reportId=cast(uuid.UUID | None, row["report_id"]),
    )


def list_items(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    limit: int = 100,
    offset: int = 0,
) -> list[FeedItemOut]:
    """One bounded page; the raw JSONB body never arrives for an unbounded set."""
    bounded = max(1, min(limit, MAX_PAGE))
    start = max(0, offset)
    rows = session.execute(
        text(
            "SELECT id, customer_id, source_id, external_id, content_digest, raw, "
            "tlp, published_at, fetched_at, report_id "
            "FROM intel.authorized_feed_items("
            ":scope_key, CAST(:ids AS uuid[])) "
            "ORDER BY fetched_at DESC, id LIMIT :limit OFFSET :offset"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "limit": bounded,
            "offset": start,
        },
    ).mappings()
    return [_item_out(_row(row)) for row in rows]


def item_row(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, item_id: uuid.UUID
) -> dict[str, Any] | None:
    """One item visible to the caller, or None for a foreign/unknown id."""
    row = session.execute(
        text(
            "SELECT id, customer_id, source_id, external_id, content_digest, raw, "
            "tlp, published_at, fetched_at, report_id "
            "FROM intel.authorized_feed_items("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :item_id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "item_id": item_id,
        },
    ).mappings().one_or_none()
    return _row(row) if row else None


def source_reliability(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, feed_id: uuid.UUID
) -> str:
    value = session.execute(
        text(
            "SELECT source_reliability FROM intel.authorized_feed_sources("
            ":scope_key, CAST(:ids AS uuid[])) WHERE id = :feed_id"
        ),
        {
            "scope_key": scope_key(customer_id),
            "ids": _ids(identity, customer_id),
            "feed_id": feed_id,
        },
    ).scalar_one_or_none()
    return str(value) if value is not None else "F"


__all__ = [
    "FETCHED_ACTION",
    "RESTRICTED_TLP",
    "SOURCE_CREATED_ACTION",
    "SOURCE_STATUS_ACTION",
    "FeedItemIn",
    "FeedItemOut",
    "FeedItemRaw",
    "FeedSyncOut",
    "IngestOutcome",
    "IngestedItem",
    "McpSourceConfigIn",
    "McpSourceConfigOut",
    "McpSourceStatusIn",
    "create_source",
    "feed_content_digest",
    "fetch_source",
    "ingest_items",
    "item_row",
    "list_items",
    "list_sources",
    "scope_key",
    "source_reliability",
    "update_source_status",
]
