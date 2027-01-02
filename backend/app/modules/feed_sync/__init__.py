"""M15-SVC-01: scheduled Threadlinqs sync worker.

The worker syncs the free discovery feed, buys each new or updated threat once
through the shared, customer-free global cache, and fans one deterministic,
LLM-free hypothesis per client out of the job context into the existing H1
queue. It depends on no LLM, no UI and no ``M15-07/08/09`` surface.
"""

from __future__ import annotations

from app.modules.feed_sync.cache import GlobalThreatCache
from app.modules.feed_sync.contracts import (
    CachedThreat,
    ClientFanout,
    ClientTarget,
    HypothesisArtifact,
    JobContext,
    SyncFeedItem,
    SyncReasonCode,
    SyncRun,
    SyncStatus,
)
from app.modules.feed_sync.cursor import compute_delta, cursor_token
from app.modules.feed_sync.fanout import (
    DeterministicHypothesisFanout,
    HypothesisFanoutPort,
)
from app.modules.feed_sync.store import (
    InMemorySyncStore,
    SqlSyncStore,
    SyncStore,
)
from app.modules.feed_sync.worker import (
    DiscoveryPort,
    PaidThreatFetcher,
    SyncResult,
    SyncWorker,
    sync_feed_item,
)

__all__ = [
    "CachedThreat",
    "ClientFanout",
    "ClientTarget",
    "DeterministicHypothesisFanout",
    "DiscoveryPort",
    "GlobalThreatCache",
    "HypothesisArtifact",
    "HypothesisFanoutPort",
    "InMemorySyncStore",
    "JobContext",
    "PaidThreatFetcher",
    "SqlSyncStore",
    "SyncFeedItem",
    "SyncReasonCode",
    "SyncResult",
    "SyncRun",
    "SyncStatus",
    "SyncStore",
    "SyncWorker",
    "compute_delta",
    "cursor_token",
    "sync_feed_item",
]
