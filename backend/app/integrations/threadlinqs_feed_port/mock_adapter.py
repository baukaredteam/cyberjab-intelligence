"""Mock threadlinqs feed: normalizes mock MCP tool results into `FeedItemRaw`.

The adapter is bound to one validated source configuration and calls only tools
from its allowlist. Nothing here opens a socket.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.integrations.mcp_source.port import McpSourceConfig, McpSourcePort
from app.integrations.threadlinqs_feed_port.port import (
    FeedAdapterUnavailableError,
    FeedItemRaw,
    FeedPage,
    require_page_limit,
)


def _as_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FeedAdapterUnavailableError(f"normalized item has no {field_name}")
    return value


def _normalize(item: Mapping[str, Any], source_id: str) -> FeedItemRaw:
    payload = item.get("payload")
    if not isinstance(payload, Mapping):
        raise FeedAdapterUnavailableError("normalized item has no payload object")
    tlp = item.get("tlp")
    return FeedItemRaw(
        external_id=_as_text(item.get("external_id"), "external_id"),
        source_id=source_id,
        published_at=_as_text(item.get("published_at"), "published_at"),
        payload=dict(payload),
        tlp=tlp.strip().upper() if isinstance(tlp, str) and tlp.strip() else None,
    )


class MockThreadlinqsFeedPort:
    """Deterministic normalized feed over a mock MCP source."""

    def __init__(self, mcp: McpSourcePort, config: McpSourceConfig) -> None:
        self._mcp = mcp
        self._config = config
        self.calls: list[tuple[str | None, int]] = []

    def _list_tool(self) -> str:
        tools = self._mcp.list_tools(self._config)
        for tool in tools:
            if tool.startswith("list_"):
                return tool
        raise FeedAdapterUnavailableError("the allowlist has no list tool")

    def get_item(self, external_id: str) -> FeedItemRaw:
        tools = self._mcp.list_tools(self._config)
        if "get_report" in tools:
            payload = self._mcp.call_tool(
                self._config, "get_report", {"external_id": external_id}
            )
            return _normalize(payload, str(self._config.config_id))
        page = self.list_since(None, 200)
        for candidate in page.items:
            if candidate.external_id == external_id:
                return candidate
        raise FeedAdapterUnavailableError("the item is not in the synthetic feed")

    def list_since(self, cursor: str | None, limit: int) -> FeedPage:
        bounded = require_page_limit(limit)
        self.calls.append((cursor, bounded))
        tool = self._list_tool()
        result = self._mcp.call_tool(
            self._config, tool, {"cursor": cursor, "limit": bounded}
        )
        raw_items = result.get("items")
        if not isinstance(raw_items, list):
            raise FeedAdapterUnavailableError("the list tool returned no items array")
        if len(raw_items) > bounded:
            raise FeedAdapterUnavailableError(
                f"the list tool returned {len(raw_items)} items for a {bounded} limit"
            )
        items = tuple(
            _normalize(item, str(self._config.config_id))
            for item in raw_items
            if isinstance(item, Mapping)
        )
        next_cursor = result.get("next_cursor")
        return FeedPage(
            items=items,
            next_cursor=next_cursor if isinstance(next_cursor, str) else None,
        )


__all__ = ["MockThreadlinqsFeedPort"]
