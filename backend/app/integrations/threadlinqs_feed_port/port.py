"""Frozen feed contract between M7-A (feed) and M7-C (agents).

`ThreadlinqsFeedPort` is a normalized report source, not an MCP client: the
provider-specific adapter lives behind it and the domain sees only
`FeedItemRaw`/`FeedPage`. `FeedItemRef` is the small digest/external/source
triple M7-C may consume without any MCP or network access.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

MAX_PAGE = 200


class FeedAdapterUnavailableError(Exception):
    """The feed source could not answer; the message is server-log material."""


class FeedPageLimitError(ValueError):
    """A page request outside the bounded 1..MAX_PAGE window."""


@dataclass(frozen=True)
class FeedItemRaw:
    """One normalized report before storage; `payload` is the report body."""

    external_id: str
    source_id: str
    published_at: str
    payload: Mapping[str, object]
    tlp: str | None = None


@dataclass(frozen=True)
class FeedPage:
    items: tuple[FeedItemRaw, ...] = field(default_factory=tuple)
    next_cursor: str | None = None


@dataclass(frozen=True)
class FeedItemRef:
    """The frozen cross-ticket reference (digest, external id, source id)."""

    digest: str
    external_id: str
    source_id: str


class ThreadlinqsFeedPort(Protocol):
    """A normalized report feed; only the mock implementation exists in M7."""

    def get_item(self, external_id: str) -> FeedItemRaw: ...

    def list_since(self, cursor: str | None, limit: int) -> FeedPage: ...


def require_page_limit(limit: int) -> int:
    if not 1 <= limit <= MAX_PAGE:
        raise FeedPageLimitError(f"limit must be within 1..{MAX_PAGE}")
    return limit


__all__ = [
    "MAX_PAGE",
    "FeedAdapterUnavailableError",
    "FeedItemRaw",
    "FeedItemRef",
    "FeedPage",
    "FeedPageLimitError",
    "ThreadlinqsFeedPort",
    "require_page_limit",
]
