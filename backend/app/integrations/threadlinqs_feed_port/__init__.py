"""Normalized feed port and its socket-free mock implementation."""

from app.integrations.threadlinqs_feed_port.mock_adapter import (
    MockThreadlinqsFeedPort,
)
from app.integrations.threadlinqs_feed_port.port import (
    MAX_PAGE,
    FeedAdapterUnavailableError,
    FeedItemRaw,
    FeedItemRef,
    FeedPage,
    FeedPageLimitError,
    ThreadlinqsFeedPort,
)

__all__ = [
    "MAX_PAGE",
    "FeedAdapterUnavailableError",
    "FeedItemRaw",
    "FeedItemRef",
    "FeedPage",
    "FeedPageLimitError",
    "MockThreadlinqsFeedPort",
    "ThreadlinqsFeedPort",
]
