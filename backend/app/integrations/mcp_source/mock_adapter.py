"""Deterministic, socket-free MCP source adapter over synthetic reports.

There is no client library and no network code: the adapter answers from an
in-memory corpus, enforces `enabled`, and refuses any tool outside the
allowlist. That is what lets M7 prove "disabled = zero calls" without egress.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.integrations.mcp_source.port import (
    McpSourceConfig,
    require_allowed_tool,
    require_enabled,
)

MAX_PAGE = 200

# Three synthetic reports: a fully sourced report, a retelling without sources,
# and a reference-only advisory. They exercise the deterministic credibility
# prefilter without any provider-specific field.
DEFAULT_REPORTS: tuple[Mapping[str, Any], ...] = (
    {
        "external_id": "m7a-report-1",
        "published_at": "2026-12-01T10:00:00Z",
        "tlp": "CLEAR",
        "payload": {
            "title": "Synthetic credential phishing cluster",
            "summary": "A synthetic report used only in tests.",
            "indicators": ["198.51.100.10", "evil.invalid"],
            "ttps": ["T1566", "T1071"],
            "references": ["https://example.invalid/reports/m7a-1"],
        },
    },
    {
        "external_id": "m7a-report-2",
        "published_at": "2026-12-02T11:30:00Z",
        "tlp": "GREEN",
        "payload": {
            "title": "Synthetic edge device scanning",
            "summary": "A synthetic summary without external references.",
            "detected_ports": [22, 443],
        },
    },
    {
        "external_id": "m7a-report-3",
        "published_at": "2026-12-03T08:15:00Z",
        "tlp": "CLEAR",
        "payload": {
            "title": "Synthetic vendor advisory",
            "summary": "A reference-only advisory used for the human gate.",
            "references": ["https://example.invalid/advisories/m7a-3"],
        },
    },
)


class MockMcpSourcePort:
    """In-memory MCP source with an explicit call log for assertions."""

    def __init__(self, reports: Sequence[Mapping[str, Any]] | None = None) -> None:
        self._reports = tuple(dict(report) for report in (reports or DEFAULT_REPORTS))
        self.calls: list[tuple[str, str]] = []

    def list_tools(self, config: McpSourceConfig) -> tuple[str, ...]:
        require_enabled(config)
        catalog = ("list_reports", "get_report")
        return tuple(tool for tool in catalog if tool in config.tool_allowlist)

    def call_tool(
        self,
        config: McpSourceConfig,
        tool: str,
        args: Mapping[str, object],
    ) -> Mapping[str, object]:
        require_enabled(config)
        require_allowed_tool(config, tool)
        self.calls.append((str(config.config_id), tool))
        if tool == "list_reports":
            limit = args.get("limit", 50)
            bounded = limit if isinstance(limit, int) and 1 <= limit <= MAX_PAGE else 50
            cursor = args.get("cursor")
            start = 0
            if isinstance(cursor, str) and cursor.isdigit():
                start = int(cursor)
            page = self._reports[start : start + bounded]
            next_cursor = str(start + len(page)) if start + len(page) < len(
                self._reports
            ) else None
            return {"items": [dict(report) for report in page], "next_cursor": next_cursor}
        if tool == "get_report":
            external_id = args.get("external_id")
            for report in self._reports:
                if report.get("external_id") == external_id:
                    return dict(report)
            return {}
        raise AssertionError(f"the synthetic adapter has no tool {tool!r}")


__all__ = ["DEFAULT_REPORTS", "MAX_PAGE", "MockMcpSourcePort"]
