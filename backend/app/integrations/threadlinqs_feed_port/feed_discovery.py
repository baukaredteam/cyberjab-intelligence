"""M15-02e free Threadlinqs discovery over the pinned JSON Feed 1.1 endpoint.

Discovery reads the keyless ``https://intel.threadlinqs.com/feed.json`` surface
(JSON Feed 1.1, the ~50 latest entries), deduplicates by ``external_id`` and
classifies every entry as ``free`` or ``locked``. It never calls an MCP tool,
never spends a credit and never caches a ``locked`` entry as a full threat: the
paid ``get_threat``/``unlock`` path belongs to the sync worker (M15-SVC-01).

The read itself is injected as ``fetch_json``, so this module opens no socket,
builds no transport and is fully testable under ``socket_guard()``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Literal, NoReturn

from pydantic import BaseModel, ConfigDict, Field

from app.integrations.mcp_source.egress_policy import (
    THREADLINQS_FEED_DESTINATION,
    EgressPolicyError,
)
from app.integrations.threadlinqs_feed_port.port import FeedAdapterUnavailableError
from app.integrations.threadlinqs_feed_port.v9_mapping import (
    MAX_EXTERNAL_ID,
    normalize_v9_timestamp,
    payload_digest,
)
from app.modules.intel.egress_policy import bounded_response_size

FEED_JSON_URL: Final = "https://intel.threadlinqs.com/feed.json"
JSONFEED_VERSION_PREFIX: Final = "https://jsonfeed.org/version/1"
MAX_FEED_BYTES = 64 * 1024
MAX_DISCOVERY_ITEMS = 50
# Provider unlock codes that mean the entry is withheld until a paid call. Any
# other explicit lock is treated the same way; discovery never unlocks.
LOCKED_UNLOCK_CODES: Final[frozenset[str]] = frozenset(
    {"credits_required", "api_cap_reached"}
)

DiscoveryStatus = Literal["free", "locked"]


class DiscoveryPolicyError(EgressPolicyError):
    """A discovery action the free-feed policy refuses (fail-closed)."""


class FeedDiscoveryItem(BaseModel):
    """One discovery summary; a locked entry never carries a report body."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    externalId: str = Field(min_length=1, max_length=MAX_EXTERNAL_ID)
    title: str = ""
    publishedAt: datetime
    locked: bool
    metadata: Mapping[str, Any] = Field(default_factory=dict)

    @property
    def status(self) -> DiscoveryStatus:
        return "locked" if self.locked else "free"


class DiscoveryResult(BaseModel):
    """One deduplicated discovery pass; ``newItems`` counts previously unseen ids."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    items: tuple[FeedDiscoveryItem, ...] = ()
    fetchedAt: datetime
    sourceDigest: str
    newItems: int = 0
    duplicates: int = 0
    skipped: int = 0


@dataclass
class DiscoveryCache:
    """Discovery summaries only; a locked entry can never hold a full threat."""

    _items: dict[str, FeedDiscoveryItem] = field(default_factory=dict)
    _full_threats: dict[str, dict[str, object]] = field(default_factory=dict)

    def remember(self, item: FeedDiscoveryItem) -> bool:
        """Store a summary; return ``False`` when the id was already known."""
        if item.externalId in self._items:
            return False
        self._items[item.externalId] = item
        return True

    def get(self, external_id: str) -> FeedDiscoveryItem | None:
        return self._items.get(external_id)

    def status(self, external_id: str) -> DiscoveryStatus | None:
        item = self._items.get(external_id)
        return None if item is None else item.status

    def attach_full_threat(
        self, external_id: str, payload: Mapping[str, object]
    ) -> None:
        """Attach a full threat only for a known ``free`` entry."""
        item = self._items.get(external_id)
        if item is None:
            raise DiscoveryPolicyError(
                "cannot attach a full threat to an unknown discovery item"
            )
        if item.locked:
            raise DiscoveryPolicyError(
                "a locked discovery item is never cached as a full threat"
            )
        self._full_threats[external_id] = dict(payload)

    def full_threat(self, external_id: str) -> Mapping[str, object] | None:
        return self._full_threats.get(external_id)

    def __len__(self) -> int:
        return len(self._items)


def require_free_discovery_tool(tool: str) -> NoReturn:
    """Discovery reads ``feed.json`` only; every MCP tool is refused fail-closed."""
    raise DiscoveryPolicyError(
        f"discovery is free-only; tool {tool!r} is outside the free feed surface"
    )


def _optional_text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _unlock_code(unlock: object) -> str | None:
    if isinstance(unlock, Mapping):
        code = unlock.get("code")
        if isinstance(code, str) and code.strip():
            return code.strip().lower()
        return "unlock_required" if unlock else None
    if isinstance(unlock, str) and unlock.strip():
        return unlock.strip().lower()
    return None


def classify_locked(raw: Mapping[str, object]) -> tuple[DiscoveryStatus, str | None]:
    """Classify one feed entry; an explicit lock or unlock code means ``locked``."""
    code = _unlock_code(raw.get("unlock"))
    if bool(raw.get("locked")) or code is not None:
        return "locked", code
    return "free", None


def _external_id(raw: Mapping[str, object]) -> str:
    # ``external_id`` is authoritative when present; a blank one fails closed
    # instead of silently falling back to the JSON Feed ``id``.
    if "external_id" in raw:
        value = raw["external_id"]
        if not isinstance(value, str) or not value.strip():
            raise FeedAdapterUnavailableError("the feed entry external_id is unusable")
        cleaned = value.strip()
    else:
        value = raw.get("id")
        if not isinstance(value, str) or not value.strip():
            raise FeedAdapterUnavailableError("the feed entry has no usable id")
        cleaned = value.strip()
    if len(cleaned) > MAX_EXTERNAL_ID:
        raise FeedAdapterUnavailableError("the feed entry id exceeds the column limit")
    return cleaned


def _published_at(raw: Mapping[str, object]) -> datetime:
    canonical = normalize_v9_timestamp(
        raw.get("date_published") or raw.get("published_at")
    )
    return datetime.fromisoformat(canonical.replace("Z", "+00:00"))


def feed_items(payload: object) -> Sequence[object]:
    """Validate the JSON Feed 1.x envelope and return its raw ``items`` array."""
    if not isinstance(payload, Mapping):
        raise FeedAdapterUnavailableError("the feed response is not an object")
    version = payload.get("version")
    if not isinstance(version, str) or not version.strip().startswith(
        JSONFEED_VERSION_PREFIX
    ):
        raise FeedAdapterUnavailableError("the feed response is not JSON Feed 1.x")
    items = payload.get("items")
    if not isinstance(items, list):
        raise FeedAdapterUnavailableError("the feed response has no items array")
    return items


def map_feed_item(raw: object) -> FeedDiscoveryItem:
    """Map one JSON Feed entry to a summary, fail-closed on a broken entry.

    ``metadata`` carries discovery-level fields only (the entry URL and, for a
    locked entry, the unlock code) so a withheld report body is never copied.
    """
    if not isinstance(raw, Mapping):
        raise FeedAdapterUnavailableError("the feed entry is not an object")
    external_id = _external_id(raw)
    published_at = _published_at(raw)
    status, unlock_code = classify_locked(raw)
    metadata: dict[str, Any] = {}
    url = _optional_text(raw.get("url"))
    if url is not None:
        metadata["url"] = url
    if unlock_code is not None:
        metadata["unlockCode"] = unlock_code
    return FeedDiscoveryItem(
        externalId=external_id,
        title=_optional_text(raw.get("title")) or "",
        publishedAt=published_at,
        locked=status == "locked",
        metadata=metadata,
    )


class FeedDiscovery:
    """One free discovery pass over an injected JSON Feed reader."""

    def __init__(
        self,
        fetch_json: Callable[[], object],
        *,
        cache: DiscoveryCache | None = None,
        max_items: int = MAX_DISCOVERY_ITEMS,
        max_bytes: int = MAX_FEED_BYTES,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_items < 1 or max_bytes < 1:
            raise ValueError("max_items and max_bytes must be positive")
        self._fetch_json = fetch_json
        self._cache = cache
        self._max_items = max_items
        self._max_bytes = max_bytes
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def destination(self) -> str:
        """The pinned, keyless discovery destination (host/path, no scheme)."""
        return THREADLINQS_FEED_DESTINATION

    def discover(self) -> DiscoveryResult:
        """Read the bounded feed, deduplicate by ``external_id`` and classify."""
        payload = self._fetch_json()
        bounded_response_size(payload, self._max_bytes)
        seen: set[str] = set()
        items: list[FeedDiscoveryItem] = []
        duplicates = 0
        new_items = 0
        skipped = 0
        for raw in feed_items(payload):
            if len(items) >= self._max_items:
                break
            try:
                item = map_feed_item(raw)
            except FeedAdapterUnavailableError:
                skipped += 1
                continue
            if item.externalId in seen:
                duplicates += 1
                continue
            seen.add(item.externalId)
            items.append(item)
            if self._cache is None or self._cache.remember(item):
                new_items += 1
            else:
                duplicates += 1
        source_digest = payload_digest(
            {
                "items": [
                    [item.externalId, item.publishedAt.isoformat(), item.locked]
                    for item in items
                ]
            }
        )
        return DiscoveryResult(
            items=tuple(items),
            fetchedAt=self._clock(),
            sourceDigest=source_digest,
            newItems=new_items,
            duplicates=duplicates,
            skipped=skipped,
        )


__all__ = [
    "FEED_JSON_URL",
    "JSONFEED_VERSION_PREFIX",
    "LOCKED_UNLOCK_CODES",
    "MAX_DISCOVERY_ITEMS",
    "MAX_FEED_BYTES",
    "THREADLINQS_FEED_DESTINATION",
    "DiscoveryCache",
    "DiscoveryPolicyError",
    "DiscoveryResult",
    "DiscoveryStatus",
    "FeedDiscovery",
    "FeedDiscoveryItem",
    "classify_locked",
    "feed_items",
    "map_feed_item",
    "require_free_discovery_tool",
]
