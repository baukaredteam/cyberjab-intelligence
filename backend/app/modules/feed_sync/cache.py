"""M15-SVC-01 global, customer-free threat cache.

The cache is keyed by ``(source_key, external_id, digest)`` and stores a
``CachedThreat`` -- which has no tenant field -- so a threat bought for the
shared CTI feed is bought exactly once and every client reads the same copy. It
is a plain bounded TTL map; the durable copy lives in the ``0050`` tables and is
written by the SQL store.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from app.modules.feed_sync.contracts import CachedThreat

DEFAULT_CACHE_TTL_SECONDS = 3600.0
DEFAULT_CACHE_MAX_ENTRIES = 4096


class GlobalThreatCache:
    """A bounded, thread-safe, tenant-free threat cache."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        max_entries: int = DEFAULT_CACHE_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_entries < 1:
            raise ValueError("cache ttl_seconds and max_entries must be positive")
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: dict[tuple[str, str, str], tuple[float, CachedThreat]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, source_key: str, external_id: str, digest: str) -> CachedThreat | None:
        key = (source_key, external_id, digest)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            expires_at, threat = entry
            if self._clock() >= expires_at:
                del self._entries[key]
                self.misses += 1
                return None
            self.hits += 1
            return threat

    def put(self, source_key: str, threat: CachedThreat) -> None:
        key = (source_key, threat.externalId, threat.payloadDigest)
        with self._lock:
            if key not in self._entries and len(self._entries) >= self._max_entries:
                oldest = min(self._entries, key=lambda item: self._entries[item][0])
                del self._entries[oldest]
            self._entries[key] = (self._clock() + self._ttl, threat)

    def keys(self) -> tuple[tuple[str, str, str], ...]:
        with self._lock:
            return tuple(self._entries)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


__all__ = [
    "DEFAULT_CACHE_MAX_ENTRIES",
    "DEFAULT_CACHE_TTL_SECONDS",
    "GlobalThreatCache",
]
