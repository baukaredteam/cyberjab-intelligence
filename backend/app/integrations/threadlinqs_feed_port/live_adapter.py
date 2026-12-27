"""M8-B live feed port: normalize one MCP tool response into ``FeedPage``.

The feed port stays provider-neutral and socket-free: it asks the live MCP port
for the single authorized response and turns it into ``FeedItemRaw`` values.
Digest, dedup and the TLP gate remain in ``feed_ingestion.fetch_source``; this
module only normalizes shape.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from app.integrations.mcp_source.port import McpSourceConfig, McpSourcePort
from app.integrations.threadlinqs_feed_port.port import (
    MAX_PAGE,
    FeedAdapterUnavailableError,
    FeedItemRaw,
    FeedPage,
    ThreadlinqsFeedPort,
    require_page_limit,
)

_ITEM_KEYS = ("items", "reports", "results", "data", "threats")
_V9_REQUIRED_KEYS = frozenset({"external_id", "published_at", "payload"})
_V9_ROW_KEYS = _V9_REQUIRED_KEYS | {"tlp"}
MAX_EXTERNAL_ID = 300


def build_v9_row_adapter(row: object) -> Mapping[str, Any]:
    """Accept only normalized rows; the unmapped lean v9 threat shape fails closed."""
    if not isinstance(row, Mapping):
        raise FeedAdapterUnavailableError(
            "the v9 threat row shape is not supported yet"
        )
    keys = set(row)
    if not _V9_REQUIRED_KEYS.issubset(keys) or not keys.issubset(_V9_ROW_KEYS):
        raise FeedAdapterUnavailableError(
            "the v9 threat row shape is not supported yet"
        )
    return cast(Mapping[str, Any], row)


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


def _item_rows(result: Mapping[str, object]) -> tuple[Sequence[object], str]:
    for key in _ITEM_KEYS:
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
    ) -> None:
        self._mcp = mcp
        self._config = config
        self._tool = tool
        self.calls: list[tuple[str | None, int]] = []
        self.skipped = 0

    def _tool_name(self) -> str:
        tools = self._mcp.list_tools(self._config)
        if self._tool is not None:
            if self._tool not in tools:
                raise FeedAdapterUnavailableError("the configured tool is unavailable")
            return self._tool
        for name in tools:
            if name.startswith("search_"):
                return name
        for name in tools:
            if name.startswith("list_"):
                return name
        raise FeedAdapterUnavailableError("the allowlist has no query tool")

    def _page(self, limit: int) -> FeedPage:
        result = self._mcp.call_tool(self._config, self._tool_name(), {})
        rows, row_key = _item_rows(result)
        source_id = str(self._config.config_id)
        items: list[FeedItemRaw] = []
        for row in rows:
            if len(items) >= limit:
                break
            if row_key == "threats":
                row = build_v9_row_adapter(row)
            if not isinstance(row, Mapping):
                self.skipped += 1
                continue
            try:
                items.append(_normalize_item(row, source_id))
            except _InvalidItem:
                self.skipped += 1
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


__all__ = ["LiveFeedItemRef", "LiveThreadlinqsFeedPort", "build_v9_row_adapter"]
