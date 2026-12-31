"""M8-B / M15-02a live feed port: normalize one MCP tool response into ``FeedPage``.

The feed port stays provider-neutral and socket-free: it asks the live MCP port
for the single authorized read-only response and turns it into ``FeedItemRaw``
values. Real lean v9 ``threats[]`` rows are mapped by ``v9_mapping``; already
normalized M8-B rows pass through unchanged. Digest, dedup and the TLP gate
remain in ``feed_ingestion.fetch_source``; this module only normalizes shape,
skips malformed/paid elements without failing the page, and keeps a bounded,
tenant-scoped cache of received reports. Paid unlock tools are never called.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.integrations.mcp_source.egress_policy import (
    READ_ONLY_TOOLS,
    V9_READ_ONLY_TOOLS,
)
from app.integrations.mcp_source.port import McpSourceConfig, McpSourcePort
from app.integrations.threadlinqs_feed_port.port import (
    MAX_PAGE,
    FeedAdapterUnavailableError,
    FeedItemRaw,
    FeedPage,
    ThreadlinqsFeedPort,
    require_page_limit,
)
from app.integrations.threadlinqs_feed_port.v9_mapping import (
    map_v9_threat_row,
    payload_digest,
)

_ITEM_KEYS = ("items", "reports", "results", "data", "threats")
MAX_EXTERNAL_ID = 300
_MAX_SKIP_REASONS = 64
# Truthy markers on a response or a row that require a paid/confirmed unlock or
# mean the provider withheld the report. Never trigger an unlock on these.
_PAID_MARKERS = (
    "error",
    "requires_confirm",
    "tl_creds",
    "credits_required",
    "paywall",
    "paid",
    "locked",
    "unavailable",
)
_DEFAULT_CACHE_TTL_SECONDS = 900.0
_DEFAULT_CACHE_MAX_ENTRIES = 256


@dataclass(frozen=True)
class _CacheEntry:
    customer_id: uuid.UUID
    expires_at: float
    row: Mapping[str, Any]


class V9ReportCache:
    """Bounded, tenant- and source-scoped TTL cache of received reports."""

    def __init__(
        self,
        *,
        ttl_seconds: float = _DEFAULT_CACHE_TTL_SECONDS,
        max_entries: int = _DEFAULT_CACHE_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_entries < 1:
            raise ValueError("cache ttl_seconds and max_entries must be positive")
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._entries: dict[tuple[uuid.UUID, uuid.UUID, str, str], _CacheEntry] = {}

    @staticmethod
    def _key(
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        external_id: str,
        digest: str,
    ) -> tuple[uuid.UUID, uuid.UUID, str, str]:
        return (customer_id, source_id, external_id, digest)

    def get(
        self,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        external_id: str,
        digest: str,
    ) -> Mapping[str, Any] | None:
        key = self._key(customer_id, source_id, external_id, digest)
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.customer_id != customer_id:
            return None
        if self._clock() >= entry.expires_at:
            del self._entries[key]
            return None
        return entry.row

    def put(
        self,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        external_id: str,
        digest: str,
        row: Mapping[str, Any],
    ) -> None:
        key = self._key(customer_id, source_id, external_id, digest)
        if key not in self._entries and len(self._entries) >= self._max_entries:
            oldest = min(self._entries, key=lambda item: self._entries[item].expires_at)
            del self._entries[oldest]
        self._entries[key] = _CacheEntry(
            customer_id=customer_id,
            expires_at=self._clock() + self._ttl,
            row=dict(row),
        )


_DEFAULT_CACHE = V9ReportCache()


def build_v9_row_adapter(row: object) -> Mapping[str, Any]:
    """Map a real v9 row or pass an already-normalized M8-B row through."""
    return map_v9_threat_row(row)


def _paid_marker_reason(value: object) -> str | None:
    if not isinstance(value, Mapping):
        return None
    for marker in _PAID_MARKERS:
        marker_value = value.get(marker)
        if not marker_value:
            continue
        if isinstance(marker_value, Mapping):
            code = marker_value.get("code")
            if isinstance(code, str) and code.strip():
                return f"paid_or_unavailable:{code.strip()[:80]}"
        return f"paid_or_unavailable:{marker}"
    return None


class _InvalidItem(ValueError):
    """One malformed element; the page skips it instead of failing the batch."""


@dataclass(frozen=True)
class LiveFeedItemRef:
    """Frozen cross-ticket reference, compatible with M7 ``FeedItemRef``.

    Adds the published timestamp without changing the M7 triple used for
    deduplication; it is a read value, never an insert payload.
    """

    digest: str
    external_id: str
    source_id: str
    published_at: str


def _as_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _InvalidItem(f"normalized item has no {field_name}")
    return value


def _normalize_item(item: Mapping[str, Any], source_id: str) -> FeedItemRaw:
    payload = item.get("payload")
    if not isinstance(payload, Mapping):
        raise _InvalidItem("normalized item has no payload object")
    external_id = _as_text(item.get("external_id"), "external_id")
    if len(external_id) > MAX_EXTERNAL_ID:
        raise _InvalidItem("external_id exceeds the 300-character column")
    published_at = _as_text(item.get("published_at"), "published_at")
    try:
        datetime.fromisoformat(published_at)
    except ValueError as exc:
        raise _InvalidItem("published_at is not ISO-8601") from exc
    tlp = item.get("tlp")
    return FeedItemRaw(
        external_id=external_id,
        source_id=source_id,
        published_at=published_at,
        payload=dict(payload),
        tlp=tlp.strip().upper() if isinstance(tlp, str) and tlp.strip() else None,
    )


def _item_rows(result: Mapping[str, object], tool: str) -> tuple[Sequence[object], str]:
    keys = ("threats", *_ITEM_KEYS) if tool in V9_READ_ONLY_TOOLS else _ITEM_KEYS
    for key in keys:
        value = result.get(key)
        if isinstance(value, list):
            return value, key
    if "external_id" in result:
        return [result], "item"
    raise FeedAdapterUnavailableError("the tool result has no report array")


class LiveThreadlinqsFeedPort(ThreadlinqsFeedPort):
    """``ThreadlinqsFeedPort`` over the live MCP source port."""

    def __init__(
        self,
        mcp: McpSourcePort,
        config: McpSourceConfig,
        *,
        tool: str | None = None,
        cache: V9ReportCache | None = None,
    ) -> None:
        self._mcp = mcp
        self._config = config
        self._tool = tool
        self._cache = cache if cache is not None else _DEFAULT_CACHE
        self.calls: list[tuple[str | None, int]] = []
        self.skipped = 0
        self.cache_hits = 0
        self.skip_reasons: list[str] = []

    def _record_skip(self, reason: str) -> None:
        if len(self.skip_reasons) < _MAX_SKIP_REASONS:
            self.skip_reasons.append(reason)

    def _tool_name(self) -> str:
        tools = self._mcp.list_tools(self._config)
        if self._tool is not None:
            if self._tool not in tools or self._tool not in READ_ONLY_TOOLS:
                raise FeedAdapterUnavailableError(
                    "the configured tool is unavailable or not read-only"
                )
            return self._tool
        for name in tools:
            if name in V9_READ_ONLY_TOOLS and name.startswith("search_"):
                return name
        for name in tools:
            if name in READ_ONLY_TOOLS:
                return name
        raise FeedAdapterUnavailableError("the allowlist has no read-only query tool")

    def _page(self, limit: int) -> FeedPage:
        tool = self._tool_name()
        result = self._mcp.call_tool(self._config, tool, {})
        response_reason = _paid_marker_reason(result)
        if response_reason is not None:
            self._record_skip(response_reason)
            return FeedPage()
        rows, _row_key = _item_rows(result, tool)
        source_id = self._config.config_id
        customer_id = self._config.customer_id
        items: list[FeedItemRaw] = []
        for row in rows:
            if len(items) >= limit:
                break
            row_reason = _paid_marker_reason(row)
            if row_reason is not None:
                self.skipped += 1
                self._record_skip(row_reason)
                continue
            try:
                normalized = build_v9_row_adapter(row)
            except FeedAdapterUnavailableError:
                self.skipped += 1
                self._record_skip("unsupported_v9_row")
                continue
            try:
                item = _normalize_item(normalized, str(source_id))
            except _InvalidItem:
                self.skipped += 1
                self._record_skip("invalid_item")
                continue
            digest = payload_digest(item.payload)
            if (
                self._cache.get(customer_id, source_id, item.external_id, digest)
                is not None
            ):
                self.cache_hits += 1
                continue
            self._cache.put(customer_id, source_id, item.external_id, digest, normalized)
            items.append(item)
        next_cursor = result.get("next_cursor")
        return FeedPage(
            items=tuple(items),
            next_cursor=next_cursor if isinstance(next_cursor, str) else None,
        )

    def get_item(self, external_id: str) -> FeedItemRaw:
        for item in self._page(MAX_PAGE).items:
            if item.external_id == external_id:
                return item
        raise FeedAdapterUnavailableError("the item is not in the live feed")

    def list_since(self, cursor: str | None, limit: int) -> FeedPage:
        bounded = require_page_limit(limit)
        self.calls.append((cursor, bounded))
        return self._page(bounded)


__all__ = [
    "LiveFeedItemRef",
    "LiveThreadlinqsFeedPort",
    "V9ReportCache",
    "build_v9_row_adapter",
]
