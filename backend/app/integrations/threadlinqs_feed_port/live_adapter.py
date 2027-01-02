"""M8-B / M15-02a live feed port: normalize one MCP tool response into ``FeedPage``.

Socket-free; asks the live MCP port for one authorized read-only response.
Lean v9 rows are mapped by ``v9_mapping``, normalized M8-B rows pass through.
Digest, dedup and the TLP gate stay in ``feed_ingestion.fetch_source``; this
module only normalizes shape. The shared CTI cache lives at the transport layer
(``fetch_source_live``) so a hit never costs a paid call yet every item still
flows through the existing ingest dedup/digest contract.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.integrations.mcp_source.egress_policy import (
    READ_ONLY_TOOLS,
    V9_READ_ONLY_TOOLS,
    EgressQueryWire,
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
    expires_at: float
    value: Mapping[str, Any]


@dataclass(frozen=True)
class FlightResult:
    """Outcome shared by a single-flight cohort waiting on one cache miss."""

    response: Mapping[str, object] | None = None
    status: str | None = None
    reason: str | None = None


@dataclass
class _Flight:
    event: threading.Event
    result: FlightResult | None = None


class V9GlobalCache:
    """Global (customer-free) bounded TTL cache of shared CTI rows and responses.

    Row key is ``(source_key, external_id, payload_digest)``; a response index is
    keyed by ``(source_key, request_digest)`` and only references cached rows.
    ``source_key`` is the pinned provider destination (not a per-customer
    ``mcp_sources.id``), so every customer shares one purchased threat. No
    ``customer_id`` is accepted, stored or returned.
    """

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
        self._lock = threading.RLock()
        self._flight_timeout = 30.0
        self._rows: dict[tuple[str, str, str], _CacheEntry] = {}
        self._responses: dict[tuple[str, str], _CacheEntry] = {}
        self._flights: dict[tuple[str, str], _Flight] = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def request_digest(wire: EgressQueryWire) -> str:
        material = json.dumps(
            wire.model_dump(exclude_none=True),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _alive(self, entry: _CacheEntry) -> bool:
        return self._clock() < entry.expires_at

    def _evict(self, store: dict[Any, _CacheEntry]) -> None:
        if len(store) >= self._max_entries:
            oldest = min(store, key=lambda item: store[item].expires_at)
            del store[oldest]

    def _get_response_unlocked(
        self, source_key: str, request_digest: str
    ) -> Mapping[str, object] | None:
        key = (source_key, request_digest)
        entry = self._responses.get(key)
        if entry is None:
            self.misses += 1
            return None
        if not self._alive(entry):
            del self._responses[key]
            self.misses += 1
            return None
        self.hits += 1
        return entry.value

    def _put_unlocked(
        self, source_key: str, external_id: str, digest: str, row: Mapping[str, Any]
    ) -> None:
        key = (source_key, external_id, digest)
        if key not in self._rows:
            self._evict(self._rows)
        self._rows[key] = _CacheEntry(
            expires_at=self._clock() + self._ttl, value=dict(row)
        )

    def _put_response_unlocked(
        self, source_key: str, request_digest: str, response: Mapping[str, object]
    ) -> None:
        try:
            rows = _item_rows(response, "search_threats")
        except FeedAdapterUnavailableError:
            return
        for raw in rows:
            try:
                normalized = map_v9_threat_row(raw)
            except FeedAdapterUnavailableError:
                continue
            digest = payload_digest(dict(normalized["payload"]))
            self._put_unlocked(
                source_key, str(normalized["external_id"]), digest, normalized
            )
        key = (source_key, request_digest)
        if key not in self._responses:
            self._evict(self._responses)
        self._responses[key] = _CacheEntry(
            expires_at=self._clock() + self._ttl, value=dict(response)
        )

    def get(
        self, source_key: str, external_id: str, digest: str
    ) -> Mapping[str, Any] | None:
        with self._lock:
            key = (source_key, external_id, digest)
            entry = self._rows.get(key)
            if entry is None:
                return None
            if not self._alive(entry):
                del self._rows[key]
                return None
            return entry.value

    def get_response(
        self, source_key: str, request_digest: str
    ) -> Mapping[str, object] | None:
        with self._lock:
            return self._get_response_unlocked(source_key, request_digest)

    def put_response(
        self,
        source_key: str,
        request_digest: str,
        response: Mapping[str, object],
    ) -> None:
        with self._lock:
            self._put_response_unlocked(source_key, request_digest, response)

    def start_flight(
        self, source_key: str, request_digest: str, *, timeout: float | None = None
    ) -> tuple[bool, FlightResult]:
        """Return ``(is_leader, shared_result)`` for one global cache-miss cohort."""
        key = (source_key, request_digest)
        wait_seconds = self._flight_timeout if timeout is None else max(0.1, timeout)
        with self._lock:
            cached = self._get_response_unlocked(source_key, request_digest)
            if cached is not None:
                return False, FlightResult(response=cached)
            flight = self._flights.get(key)
            if flight is None:
                self._flights[key] = _Flight(event=threading.Event())
                return True, FlightResult()
        if not flight.event.wait(timeout=wait_seconds):
            stale = FlightResult(status="FLIGHT_TIMEOUT", reason="leader_timeout")
            with self._lock:
                if self._flights.get(key) is flight:
                    self._flights[key] = _Flight(event=threading.Event(), result=stale)
                    flight.event.set()
            return False, stale
        with self._lock:
            shared = flight.result
        if shared is None or shared.response is None:
            return False, shared or FlightResult(
                status="ACCOUNT_UNAVAILABLE", reason="flight_failed"
            )
        return False, shared

    def finish_flight(
        self, source_key: str, request_digest: str, result: FlightResult
    ) -> None:
        with self._lock:
            if result.response is not None:
                self._put_response_unlocked(source_key, request_digest, result.response)
            flight = self._flights.pop((source_key, request_digest), None)
            if flight is not None:
                flight.result = result
                flight.event.set()

    def row_keys(self) -> tuple[tuple[str, str, str], ...]:
        with self._lock:
            return tuple(self._rows)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "rows": [
                    {"sourceKey": key, "externalId": ext, "digest": digest}
                    for key, ext, digest in self._rows
                ],
                "responses": len(self._responses),
                "inflight": len(self._flights),
                "hits": self.hits,
                "misses": self.misses,
            }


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


@dataclass(frozen=True)
class LiveFeedItemRef:
    """Frozen cross-ticket reference, compatible with M7 ``FeedItemRef``."""

    digest: str
    external_id: str
    source_id: str
    published_at: str


class _InvalidItem(ValueError):
    """One normalized row could not become a ``FeedItemRaw``."""


def _as_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _InvalidItem(f"{field_name} is not a non-empty string")
    return value.strip()


def _normalize_item(item: Mapping[str, Any], source_id: str) -> FeedItemRaw:
    external_id = _as_text(item.get("external_id"), "external_id")
    if len(external_id) > MAX_EXTERNAL_ID:
        raise _InvalidItem("external_id exceeds the 300-character column")
    published_at = _as_text(item.get("published_at"), "published_at")
    try:
        datetime.fromisoformat(published_at)
    except ValueError as exc:
        raise _InvalidItem("published_at is not ISO-8601") from exc
    payload = item.get("payload")
    if not isinstance(payload, Mapping) or not payload:
        raise _InvalidItem("missing payload")
    tlp = item.get("tlp")
    return FeedItemRaw(
        external_id=external_id,
        source_id=source_id,
        published_at=published_at,
        payload=dict(payload),
        tlp=tlp.strip().upper() if isinstance(tlp, str) and tlp.strip() else None,
    )


def _item_rows(result: Mapping[str, object], tool: str) -> Sequence[object]:
    keys = ("threats", *_ITEM_KEYS) if tool in V9_READ_ONLY_TOOLS else _ITEM_KEYS
    for key in keys:
        value = result.get(key)
        if isinstance(value, list):
            return value
    if "external_id" in result:
        return [result]
    raise FeedAdapterUnavailableError("the tool result has no report array")


class LiveThreadlinqsFeedPort(ThreadlinqsFeedPort):
    """One read-only page from the configured MCP source; no caching/suppression."""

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
        self.skip_reasons: list[str] = []

    def get_item(self, external_id: str) -> FeedItemRaw:
        raise FeedAdapterUnavailableError("the item is not in the live feed")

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
        rows = _item_rows(result, tool)
        source_id = str(self._config.config_id)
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
                items.append(_normalize_item(normalized, source_id))
            except _InvalidItem:
                self.skipped += 1
                self._record_skip("invalid_item")
                continue
        next_cursor = result.get("next_cursor")
        return FeedPage(
            items=tuple(items),
            next_cursor=str(next_cursor) if next_cursor is not None else None,
        )

    def list_since(self, cursor: str | None, limit: int = MAX_PAGE) -> FeedPage:
        bounded = require_page_limit(limit)
        self.calls.append((cursor, bounded))
        return self._page(bounded)


__all__ = [
    "FlightResult",
    "LiveFeedItemRef",
    "LiveThreadlinqsFeedPort",
    "V9GlobalCache",
    "build_v9_row_adapter",
]
