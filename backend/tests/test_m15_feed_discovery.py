"""M15-02e: free Threadlinqs discovery over the pinned JSON Feed 1.1 endpoint.

Pure tests only: no database, no sockets, no live provider calls. The feed read
is injected, so every assertion runs under ``socket_guard()``. The main
``fixtures/multiagent/feed.json`` sample is derived from a real ``feed.json``
capture (real envelope, real items); ``fixtures/multiagent/feed_locked.json`` is
a small synthetic sample for the withheld-entry path, because the live feed
never marks an entry ``locked``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.integrations.mcp_source.egress_policy import (
    THREADLINQS_DESTINATION,
    THREADLINQS_FEED_DESTINATION,
    EgressPolicyError,
    pinned_destination,
    validate_destination_allowlist,
)
from app.integrations.threadlinqs_feed_port import credits as credits_module
from app.integrations.threadlinqs_feed_port import feed_discovery as discovery_module
from app.integrations.threadlinqs_feed_port.feed_discovery import (
    FEED_JSON_URL,
    LOCKED_UNLOCK_CODES,
    MAX_DISCOVERY_ITEMS,
    DiscoveryCache,
    DiscoveryPolicyError,
    DiscoveryResult,
    FeedDiscovery,
    FeedDiscoveryItem,
    classify_locked,
    feed_items,
    map_feed_item,
    require_free_discovery_tool,
)
from app.integrations.threadlinqs_feed_port.port import FeedAdapterUnavailableError
from app.modules.intel import egress_policy as intel_egress_policy
from tests.m8_llm_spy import socket_guard

FIXTURE = Path(__file__).parent / "fixtures" / "multiagent" / "feed.json"
LOCKED_FIXTURE = Path(__file__).parent / "fixtures" / "multiagent" / "feed_locked.json"

# Real external ids as they appear in a live capture: the JSON Feed ``id`` is a
# full threat URL, used verbatim when ``external_id`` is absent.
REAL_IDS = (
    "https://intel.threadlinqs.com/threat/TL-2027-0004",
    "https://intel.threadlinqs.com/threat/TL-2027-0003",
    "https://intel.threadlinqs.com/threat/TL-2027-0002",
)


def _load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _load_locked_fixture() -> dict[str, Any]:
    return json.loads(LOCKED_FIXTURE.read_text(encoding="utf-8"))


def _feed(items: Sequence[object], version: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "version": version or "https://jsonfeed.org/version/1.1",
        "title": "Synthetic discovery feed",
        "items": list(items),
    }
    return payload


def _item(external_id: str, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": external_id,
        "external_id": external_id,
        "url": f"https://intel.threadlinqs.com/threats/{external_id}",
        "title": f"Synthetic {external_id}",
        "date_published": "2027-01-01T09:15:00Z",
    }
    item.update(extra)
    return item


def test_feed_json_fixture_is_a_valid_json_feed_1_1() -> None:
    payload = _load_fixture()
    assert payload["version"] == "https://jsonfeed.org/version/1.1"
    assert payload["title"] == "Threadlinqs Intelligence Feed"
    assert payload["home_page_url"] == "https://intel.threadlinqs.com"
    assert payload["feed_url"] == FEED_JSON_URL
    assert payload["description"] == (
        "Real-time threat intelligence and detection engineering"
    )
    assert payload["language"] == "en"
    raw = feed_items(payload)
    assert len(raw) == 3
    assert [entry["id"] for entry in raw] == list(REAL_IDS)
    # The real item fields survive into the fixture unchanged.
    first = raw[0]
    assert first["id"] == first["url"] == REAL_IDS[0]
    assert first["title"].startswith("Fake NVIDIA Broadcast")
    assert first["summary"].startswith("Fake software download sites")
    assert first["content_html"].startswith("<p>Fake software download sites")
    assert first["date_published"] == "2027-01-01T13:39:29Z"
    assert first["date_modified"] == "2027-01-01T13:39:29Z"
    assert first["authors"] == [{"name": "Threadlinqs Team"}]
    assert "Malware" in first["tags"] and "T1036" in first["tags"]


def test_pinned_feed_destination_is_added_without_widening_the_mcp_allowlist() -> None:
    assert pinned_destination(FEED_JSON_URL) == THREADLINQS_FEED_DESTINATION
    assert THREADLINQS_FEED_DESTINATION == "intel.threadlinqs.com/feed.json"
    assert THREADLINQS_FEED_DESTINATION != THREADLINQS_DESTINATION
    assert validate_destination_allowlist([THREADLINQS_FEED_DESTINATION]) == (
        THREADLINQS_FEED_DESTINATION,
    )
    assert validate_destination_allowlist(
        [THREADLINQS_DESTINATION, THREADLINQS_FEED_DESTINATION]
    ) == (THREADLINQS_DESTINATION, THREADLINQS_FEED_DESTINATION)
    assert "THREADLINQS_FEED_DESTINATION" in discovery_module.__all__


def test_discovery_classifies_free_and_locked_statuses() -> None:
    result = FeedDiscovery(lambda: _load_fixture()).discover()
    assert isinstance(result, DiscoveryResult)
    assert [item.externalId for item in result.items] == list(REAL_IDS)
    assert [item.status for item in result.items] == ["free", "free", "free"]
    assert [item.locked for item in result.items] == [False, False, False]
    assert result.skipped == 0
    assert result.duplicates == 0
    assert result.newItems == 3
    assert all(isinstance(item, FeedDiscoveryItem) for item in result.items)
    assert all(isinstance(item.publishedAt, datetime) for item in result.items)
    assert result.sourceDigest

    free = result.items[0]
    assert free.metadata["url"] == REAL_IDS[0]
    assert "unlockCode" not in free.metadata

    # The live feed never marks an entry locked; the withheld path is exercised
    # on the clearly-synthetic sample.
    locked_payload = _load_locked_fixture()
    assert "synthetic" in locked_payload["title"].lower()
    locked_result = FeedDiscovery(lambda: locked_payload).discover()
    assert {item.externalId: item.status for item in locked_result.items} == {
        "TL-2027-9001": "locked",
        "TL-2027-9002": "locked",
        "TL-2027-9003": "free",
    }
    assert [item.locked for item in locked_result.items] == [True, True, False]
    locked = next(item for item in locked_result.items if item.externalId == "TL-2027-9001")
    assert locked.metadata["unlockCode"] == "credits_required"
    unlocked = next(item for item in locked_result.items if item.externalId == "TL-2027-9003")
    assert "unlockCode" not in unlocked.metadata


def test_repeat_discovery_yields_zero_new_records_and_no_duplicates() -> None:
    cache = DiscoveryCache()
    discovery = FeedDiscovery(lambda: _load_fixture(), cache=cache)
    first = discovery.discover()
    second = discovery.discover()
    assert (first.newItems, first.duplicates) == (3, 0)
    assert (second.newItems, second.duplicates) == (0, 3)
    for result in (first, second):
        ids = [item.externalId for item in result.items]
        assert len(set(ids)) == len(ids)
    assert first.sourceDigest == second.sourceDigest
    assert len(cache) == 3


def test_intra_page_duplicates_are_deduplicated_by_external_id() -> None:
    payload = _feed(
        [
            _item("TL-2027-2001"),
            _item("TL-2027-2001", title="Duplicate of the same threat"),
            _item("TL-2027-2002", locked=True, unlock={"code": "credits_required"}),
        ]
    )
    result = FeedDiscovery(lambda: payload).discover()
    assert [item.externalId for item in result.items] == [
        "TL-2027-2001",
        "TL-2027-2002",
    ]
    assert result.duplicates == 1
    assert result.newItems == 2


def test_locked_item_is_never_cached_as_a_full_threat() -> None:
    cache = DiscoveryCache()
    FeedDiscovery(lambda: _load_locked_fixture(), cache=cache).discover()
    locked = cache.get("TL-2027-9001")
    assert locked is not None and locked.locked and locked.status == "locked"
    assert cache.full_threat("TL-2027-9001") is None
    with pytest.raises(DiscoveryPolicyError):
        cache.attach_full_threat("TL-2027-9001", {"body": "withheld by the provider"})
    assert cache.full_threat("TL-2027-9001") is None
    # The cached summary carries discovery metadata only, never a report body.
    assert "body" not in locked.metadata
    assert "summary" not in locked.metadata
    assert "content_text" not in locked.metadata


def test_free_item_may_carry_a_full_threat() -> None:
    cache = DiscoveryCache()
    FeedDiscovery(lambda: _load_fixture(), cache=cache).discover()
    cache.attach_full_threat(REAL_IDS[0], {"body": "free full threat"})
    assert cache.full_threat(REAL_IDS[0]) == {"body": "free full threat"}
    assert cache.full_threat(REAL_IDS[2]) is None


def test_unknown_item_cannot_attach_a_full_threat() -> None:
    cache = DiscoveryCache()
    with pytest.raises(DiscoveryPolicyError):
        cache.attach_full_threat("TL-2027-9999", {"body": "unknown"})


@pytest.mark.parametrize(
    ("raw", "expected_status", "expected_code"),
    [
        ({"locked": True}, "locked", None),
        ({"locked": False}, "free", None),
        ({"unlock": {"code": "credits_required"}}, "locked", "credits_required"),
        ({"unlock": {"code": "API_CAP_REACHED"}}, "locked", "api_cap_reached"),
        ({"unlock": {"code": "rate_limited"}}, "locked", "rate_limited"),
        ({"unlock": {"cost": 3}}, "locked", "unlock_required"),
        (
            {"locked": False, "unlock": {"code": "credits_required"}},
            "locked",
            "credits_required",
        ),
        ({}, "free", None),
    ],
)
def test_classify_locked_codes(
    raw: Mapping[str, Any], expected_status: str, expected_code: str | None
) -> None:
    status, code = classify_locked(raw)
    assert (status, code) == (expected_status, expected_code)
    if expected_status == "locked" and expected_code in LOCKED_UNLOCK_CODES:
        assert expected_code in LOCKED_UNLOCK_CODES


def test_paid_tools_are_unreachable_from_discovery() -> None:
    for tool in (
        "get_threat",
        "get_detection",
        "unlock",
        "unlock_threat",
        "hunt",
        "confirm",
    ):
        with pytest.raises(DiscoveryPolicyError):
            require_free_discovery_tool(tool)


def test_discovery_never_calls_the_paid_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("discovery must never reach the paid path")

    monkeypatch.setattr(intel_egress_policy, "run_egress", _boom)
    monkeypatch.setattr(credits_module.CreditGuard, "authorize", _boom)
    calls = {"fetch": 0}

    def fetch() -> Mapping[str, Any]:
        calls["fetch"] += 1
        return _load_fixture()

    with socket_guard():
        result = FeedDiscovery(fetch).discover()
    assert calls["fetch"] == 1
    assert len(result.items) == 3


def test_discovery_module_has_no_network_or_paid_imports() -> None:
    source = Path(discovery_module.__file__).read_text(encoding="utf-8")
    for forbidden in (
        "import socket",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "run_egress",
        "CreditGuard",
        "call_tool",
        "authorize_account",
        "build_wire",
    ):
        assert forbidden not in source, forbidden


def test_oversized_feed_fails_closed() -> None:
    payload = _feed(
        [_item(f"TL-2027-{index:04d}", title="x" * 400) for index in range(60)]
    )
    with pytest.raises(EgressPolicyError):
        FeedDiscovery(lambda: payload, max_bytes=4096).discover()


def test_malformed_items_are_skipped_without_dropping_the_page() -> None:
    payload = _feed(
        [
            "not-a-mapping",
            _item("TL-2027-3001", date_published="not-a-date"),
            {**_item("TL-2027-3002"), "external_id": "   "},
            _item("TL-2027-3003"),
            _item("TL-2027-3004", locked=True, unlock={"code": "credits_required"}),
        ]
    )
    result = FeedDiscovery(lambda: payload).discover()
    assert [item.externalId for item in result.items] == [
        "TL-2027-3003",
        "TL-2027-3004",
    ]
    assert result.skipped == 3
    assert [item.locked for item in result.items] == [False, True]


@pytest.mark.parametrize(
    "payload",
    [
        "not-an-object",
        [],
        {"title": "no items"},
        {"version": "https://jsonfeed.org/version/1.1", "items": "not-a-list"},
        {"version": "not-jsonfeed", "items": []},
    ],
)
def test_missing_items_or_wrong_version_fails_closed(payload: object) -> None:
    with pytest.raises(FeedAdapterUnavailableError):
        feed_items(payload)


def test_map_feed_item_requires_a_usable_external_id_and_timestamp() -> None:
    assert map_feed_item(_item("TL-2027-4001")).externalId == "TL-2027-4001"
    for bad in (
        "not-a-mapping",
        {"title": "no id", "date_published": "2027-01-01T09:15:00Z"},
        {"id": "   ", "date_published": "2027-01-01T09:15:00Z"},
        {"id": "x" * 301, "date_published": "2027-01-01T09:15:00Z"},
        {"id": "TL-2027-4001", "date_published": "not-a-date"},
        {"id": "TL-2027-4001"},
    ):
        with pytest.raises(FeedAdapterUnavailableError):
            map_feed_item(bad)


def test_feed_discovery_item_is_frozen_and_forbids_extra_fields() -> None:
    item = map_feed_item(_item("TL-2027-5001"))
    with pytest.raises(PydanticValidationError):
        item.locked = True  # type: ignore[misc]
    with pytest.raises(PydanticValidationError):
        FeedDiscoveryItem(
            externalId="TL-2027-5001",
            publishedAt=item.publishedAt,
            locked=False,
            body="not allowed",
        )


def test_discovery_never_opens_a_socket() -> None:
    with socket_guard():
        result = FeedDiscovery(lambda: _load_fixture()).discover()
    assert len(result.items) == 3


def test_discovery_caps_items_at_fifty() -> None:
    payload = _feed([_item(f"TL-2027-{index:04d}") for index in range(60)])
    result = FeedDiscovery(lambda: payload).discover()
    assert len(result.items) == MAX_DISCOVERY_ITEMS == 50
