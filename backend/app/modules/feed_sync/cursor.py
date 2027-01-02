"""M15-SVC-01 incremental cursor and delta.

The cursor is the set of ``external_id -> digest`` pairs the worker has already
bought and fanned out. A repeat run with no new or updated entry produces an
empty delta, so nothing is bought and no duplicate hypothesis is created. The
opaque ``cursorToken`` is a sha256 over the sorted pairs and is what a
``SyncRun`` records as ``cursorBefore``/``cursorAfter``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

from app.modules.feed_sync.contracts import SyncFeedItem

EMPTY_CURSOR_TOKEN = "sha256:" + ("0" * 64)


def cursor_token(state: Mapping[str, str]) -> str:
    """A stable token over the sorted ``external_id -> digest`` pairs."""
    material = "\n".join(f"{key}\t{state[key]}" for key in sorted(state))
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def normalize_cursor(state: Mapping[str, str]) -> dict[str, str]:
    """Copy the cursor into a plain ``dict`` with sorted keys."""
    return {key: state[key] for key in sorted(state)}


def compute_delta(
    previous: Mapping[str, str], items: Sequence[SyncFeedItem]
) -> tuple[tuple[SyncFeedItem, ...], dict[str, str]]:
    """Return the new/updated items and the cursor after consuming them.

    An item is a delta when its id is unseen or its digest changed; an item with
    an unchanged id and digest is a duplicate and stays out of the delta.
    """
    delta: list[SyncFeedItem] = []
    seen: dict[str, str] = {}
    for item in items:
        if seen.get(item.externalId) == item.digest:
            continue
        if previous.get(item.externalId) == item.digest:
            continue
        seen[item.externalId] = item.digest
        delta.append(item)
    next_state = dict(previous)
    next_state.update(seen)
    return tuple(delta), normalize_cursor(next_state)


__all__ = [
    "EMPTY_CURSOR_TOKEN",
    "compute_delta",
    "cursor_token",
    "normalize_cursor",
]
