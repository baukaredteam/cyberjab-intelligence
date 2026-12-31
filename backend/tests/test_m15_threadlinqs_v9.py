"""M15-02a: Threadlinqs v9 read-only adapter, tenant cache and egress allowlist.

Pure tests only: no database, no sockets, no live provider calls. Every outbound
path is driven through an in-memory spy/fake opener and ``socket_guard()``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.integrations.mcp_source.egress_policy import (
    QUERY_TERM_ALLOWLIST,
    READ_ONLY_TOOLS,
    THREADLINQS_DESTINATION,
    V9_READ_ONLY_TOOLS,
    WIRE_ARGUMENTS,
    EgressDisabledError,
    EgressPolicy,
    EgressPolicyError,
    EgressQueryArguments,
    build_query,
    build_wire,
    canonical_query_digest,
    pinned_destination,
    select_tool,
    wire_argument,
)
from app.integrations.mcp_source.live_adapter import LiveMcpSourcePort
from app.integrations.mcp_source.port import McpSourceConfig
from app.integrations.threadlinqs_feed_port.live_adapter import (
    LiveThreadlinqsFeedPort,
    V9ReportCache,
    build_v9_row_adapter,
)
from app.integrations.threadlinqs_feed_port.port import (
    FeedAdapterUnavailableError,
    FeedItemRaw,
)
from app.integrations.threadlinqs_feed_port.v9_mapping import (
    map_v9_threat_row,
    normalize_v9_timestamp,
    payload_digest,
)
from app.modules.intel.feed_ingestion import feed_content_digest
from tests.m8_egress_spy import EgressSpy
from tests.m8_llm_spy import socket_guard

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000015a2a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000015a2b1")
SOURCE_URL = "https://intel.threadlinqs.com/mcp"
SECRET_REF = "vault://m15-02a/synthetic/egress"

# Synthetic fixture shaped after the real lean v9 ``threats[]`` row:
# id/title/severity/created_at/... plus TLP and provenance.
V9_ROW: dict[str, Any] = {
    "id": "TL-2026-5315",
    "title": "Synthetic phishing campaign",
    "severity": "HIGH",
    "created_at": "2026-12-27T09:15:00Z",
    "description": "Synthetic description",
    "body": "Synthetic body text",
    "summary": "Synthetic summary",
    "techniques": ["T1566.001"],
    "ttps": ["T1566"],
    "iocs": ["198.51.100.10"],
    "references": ["https://example.invalid/synthetic"],
    "source": "synthetic-v9",
    "tlp": "clear",
    "provenance": {"catalog": "v9.0.2", "feed": "synthetic"},
}


def _row(external_id: str = "m15-v9-1", **extra: Any) -> dict[str, Any]:
    row = {
        "external_id": external_id,
        "published_at": "2026-12-27T09:15:00Z",
        "payload": {"title": "Synthetic normalized", "summary": "Synthetic only."},
    }
    row.update(extra)
    return row


def _config(*, customer_id: uuid.UUID = ORG_A) -> McpSourceConfig:
    return McpSourceConfig(
        config_id=uuid.UUID("00000000-0000-4000-8000-00000015c0a1"),
        customer_id=customer_id,
        url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        tool_allowlist=("search_threats",),
        sync_schedule="interval:24h",
        enabled=True,
        source_reliability="B",
    )


def _policy(
    *,
    tool: str = "search_threats",
    destination_url: str = SOURCE_URL,
    allowlist: Sequence[str] = (THREADLINQS_DESTINATION,),
    kill_switch: bool = False,
) -> EgressPolicy:
    return EgressPolicy(
        enabled=True,
        egress_enabled=True,
        destination_allowlist=tuple(allowlist),
        query_profile_ref="m15-02a/synthetic/query-profile",
        tool=tool,
        max_attempts=1,
        timeout_ms=5000,
        rate_per_minute=6,
        max_concurrency=1,
        destination_url=destination_url,
        kill_switch=kill_switch,
    )


class _FakeMcp:
    def __init__(self, response: Mapping[str, object]) -> None:
        self._response = dict(response)
        self.calls: list[tuple[str, Mapping[str, object]]] = []

    def list_tools(self, config: McpSourceConfig) -> tuple[str, ...]:
        return tuple(config.tool_allowlist)

    def call_tool(
        self,
        config: McpSourceConfig,
        tool: str,
        args: Mapping[str, object],
    ) -> Mapping[str, object]:
        self.calls.append((tool, dict(args)))
        return dict(self._response)


# --- 1. v9 row mapping (pure) ------------------------------------------------


def test_v9_lean_row_maps_to_normalized_shape_and_preserves_payload_tlp_provenance() -> None:
    mapped = map_v9_threat_row(V9_ROW)
    assert mapped["external_id"] == "TL-2026-5315"
    assert mapped["published_at"] == "2026-12-27T09:15:00Z"
    assert mapped["tlp"] == "CLEAR"
    payload = mapped["payload"]
    assert isinstance(payload, Mapping)
    for key in (
        "title",
        "severity",
        "description",
        "body",
        "summary",
        "techniques",
        "ttps",
        "iocs",
        "references",
        "source",
        "tlp",
        "provenance",
    ):
        assert payload[key] == V9_ROW[key]
    assert "id" not in payload
    assert "created_at" not in payload
    assert build_v9_row_adapter(V9_ROW) == mapped


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-12-27T11:15:00+02:00", "2026-12-27T09:15:00Z"),
        ("2026-12-27T09:15:00Z", "2026-12-27T09:15:00Z"),
        ("2026-12-27T09:15:00", "2026-12-27T09:15:00Z"),
    ],
)
def test_v9_timestamp_normalizes_to_utc_iso(raw: str, expected: str) -> None:
    assert normalize_v9_timestamp(raw) == expected


@pytest.mark.parametrize("bad", ["not-a-date", "", 42, None, "2026-13-40"])
def test_v9_timestamp_fails_closed_on_invalid_value(bad: object) -> None:
    with pytest.raises(FeedAdapterUnavailableError):
        normalize_v9_timestamp(bad)
    with pytest.raises(FeedAdapterUnavailableError):
        map_v9_threat_row({**V9_ROW, "created_at": bad})


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-mapping",
        42,
        {"title": "no id", "created_at": "2026-12-27T09:15:00Z"},
        {"id": "TL-2026-5315", "title": "no created_at"},
        {"id": "   ", "created_at": "2026-12-27T09:15:00Z"},
        {"id": "x" * 301, "created_at": "2026-12-27T09:15:00Z"},
        {**V9_ROW, "tlp": 42},
        {**V9_ROW, "provenance": object()},
    ],
)
def test_v9_unknown_or_broken_row_fails_closed(bad: object) -> None:
    with pytest.raises(FeedAdapterUnavailableError):
        build_v9_row_adapter(bad)


def test_normalized_format_is_backward_compatible() -> None:
    old = _row("m8b-normalized", tlp="CLEAR")
    assert build_v9_row_adapter(old) == old
    assert map_v9_threat_row(old) == old
    with pytest.raises(FeedAdapterUnavailableError):
        build_v9_row_adapter({**old, "unexpected": "key"})


# --- 2. Feed port: v9 -> FeedItemRaw, malformed row never kills the page ----


def test_feed_port_maps_v9_row_to_feed_item_raw_with_socket_guard() -> None:
    config = _config()
    mcp = _FakeMcp({"threats": [V9_ROW], "page": {"next": None}})
    feed = LiveThreadlinqsFeedPort(
        mcp, config, tool="search_threats", cache=V9ReportCache(clock=lambda: 1.0)
    )
    with socket_guard():
        page = feed.list_since(None, 10)
    assert len(page.items) == 1
    item = page.items[0]
    assert isinstance(item, FeedItemRaw)
    assert item.external_id == "TL-2026-5315"
    assert item.published_at == "2026-12-27T09:15:00Z"
    assert item.source_id == str(config.config_id)
    assert item.tlp == "CLEAR"
    assert item.payload["provenance"] == V9_ROW["provenance"]
    assert item.payload["severity"] == "HIGH"
    assert mcp.calls == [("search_threats", {})]
    assert feed.skipped == 0


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-mapping",
        42,
        {"id": "missing-created-at", "title": "broken"},
        {**V9_ROW, "created_at": "bad-timestamp"},
        {"title": "no id", "created_at": "2026-12-27T09:15:00Z"},
        {**_row("m15-bad-date"), "published_at": "not-a-date"},
        {**_row("m15-too-long"), "external_id": "x" * 301},
    ],
)
def test_bad_row_is_skipped_without_failing_the_page(bad: object) -> None:
    mcp = _FakeMcp({"threats": [bad, V9_ROW]})
    feed = LiveThreadlinqsFeedPort(
        mcp, _config(), tool="search_threats", cache=V9ReportCache(clock=lambda: 1.0)
    )
    with socket_guard():
        page = feed.list_since(None, 10)
    assert [item.external_id for item in page.items] == ["TL-2026-5315"]
    assert feed.skipped == 1
    assert any("unsupported_v9_row" in reason for reason in feed.skip_reasons)
    assert mcp.calls == [("search_threats", {})]


# --- 3. Cache: no duplicates, tenant-scoped, TTL, no paid unlock ------------


def test_repeat_load_creates_no_duplicates_and_digest_is_stable() -> None:
    cache = V9ReportCache(clock=lambda: 1.0)
    mcp = _FakeMcp({"threats": [V9_ROW]})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_threats", cache=cache)

    first = feed.list_since(None, 10)
    second = feed.list_since(None, 10)
    assert len(first.items) == 1
    assert second.items == ()
    assert feed.cache_hits == 1
    assert mcp.calls == [("search_threats", {}), ("search_threats", {})]

    permuted = dict(reversed(list(V9_ROW.items())))
    original = map_v9_threat_row(V9_ROW)
    assert map_v9_threat_row(permuted) == original
    assert payload_digest(dict(original["payload"])) == payload_digest(
        dict(reversed(list(original["payload"].items())))
    )
    config = _config()
    base = FeedItemRaw(
        external_id=str(original["external_id"]),
        source_id=str(config.config_id),
        published_at=str(original["published_at"]),
        payload=dict(original["payload"]),
        tlp=original.get("tlp"),
    )
    reordered = map_v9_threat_row(permuted)
    same = FeedItemRaw(
        external_id=str(reordered["external_id"]),
        source_id=str(config.config_id),
        published_at=str(reordered["published_at"]),
        payload=dict(reversed(list(reordered["payload"].items()))),
        tlp=reordered.get("tlp"),
    )
    assert feed_content_digest(base) == feed_content_digest(same)


def test_cache_is_isolated_by_customer_id_and_honours_ttl() -> None:
    clock = {"now": 100.0}
    cache = V9ReportCache(ttl_seconds=10.0, clock=lambda: clock["now"])
    source_id = _config().config_id
    digest = payload_digest(V9_ROW)
    cache.put(ORG_A, source_id, "TL-2026-5315", digest, V9_ROW)
    assert cache.get(ORG_A, source_id, "TL-2026-5315", digest) == V9_ROW
    assert cache.get(ORG_B, source_id, "TL-2026-5315", digest) is None
    assert cache.get(ORG_A, uuid.uuid4(), "TL-2026-5315", digest) is None
    assert cache.get(ORG_A, source_id, "TL-2026-5315", "other-digest") is None
    clock["now"] = 109.9
    assert cache.get(ORG_A, source_id, "TL-2026-5315", digest) == V9_ROW
    clock["now"] = 110.0
    assert cache.get(ORG_A, source_id, "TL-2026-5315", digest) is None


@pytest.mark.parametrize(
    ("response", "reason", "expected_ids"),
    [
        (
            {"threats": [], "error": {"code": "TL_CREDITS_REQUIRED"}},
            "TL_CREDITS_REQUIRED",
            [],
        ),
        ({"threats": [], "requires_confirm": True}, "requires_confirm", []),
        (
            {"threats": [{**V9_ROW, "locked": True}, V9_ROW]},
            "paid_or_unavailable",
            ["TL-2026-5315"],
        ),
    ],
)
def test_paid_or_unavailable_response_is_fail_closed_without_unlock(
    response: Mapping[str, object], reason: str, expected_ids: list[str]
) -> None:
    config = _config()
    mcp = _FakeMcp(response)
    feed = LiveThreadlinqsFeedPort(
        mcp, config, tool="search_threats", cache=V9ReportCache(clock=lambda: 1.0)
    )
    with socket_guard():
        page = feed.list_since(None, 10)
    assert [item.external_id for item in page.items] == expected_ids
    assert any(reason in r for r in feed.skip_reasons)
    # Exactly one read-only call; no unlock/sections/confirm tool is ever called.
    assert [tool for tool, _ in mcp.calls] == ["search_threats"]


def test_denied_tool_makes_zero_calls() -> None:
    config = _config()
    config = McpSourceConfig(
        config_id=config.config_id,
        customer_id=config.customer_id,
        url=config.url,
        auth_mode=config.auth_mode,
        auth_secret_ref=config.auth_secret_ref,
        tool_allowlist=("unlock_threat",),
        sync_schedule=config.sync_schedule,
        enabled=config.enabled,
        source_reliability=config.source_reliability,
    )
    spy = EgressSpy(response={"threats": [V9_ROW]})
    mcp = LiveMcpSourcePort(config, tool="unlock_threat", runner=spy.call_tool)
    feed = LiveThreadlinqsFeedPort(mcp, config, tool="unlock_threat")
    with socket_guard(), pytest.raises(FeedAdapterUnavailableError):
        feed.list_since(None, 10)
    assert (spy.connects, spy.calls) == (0, 0)


# --- 4. Egress policy: 4 read-only tools, closed allowlist, pins preserved --


def test_wire_arguments_pin_read_only_tools_explicitly() -> None:
    assert WIRE_ARGUMENTS == {
        "search_threats": "q",
        "get_threat": "id",
        "search_detections": "q",
        "get_detection": "id",
    }
    assert frozenset(WIRE_ARGUMENTS) == V9_READ_ONLY_TOOLS
    assert V9_READ_ONLY_TOOLS | {
        "search_reports",
        "get_report",
        "list_reports",
    } == READ_ONLY_TOOLS
    for tool, key in WIRE_ARGUMENTS.items():
        assert wire_argument(tool) == key
        wire = build_wire(tool, ["phishing"])
        assert wire.name == tool
        assert set(wire.arguments.model_dump()) == {key}
        assert "confirm" not in wire.model_dump_json()
        assert "mode" not in wire.model_dump_json()


@pytest.mark.parametrize(
    "tool", ["unlock_threat", "hunt", "execute_aql", "delete_threat", "admin_tool"]
)
def test_unknown_or_paid_tool_is_denied_before_transport(tool: str) -> None:
    with pytest.raises(EgressPolicyError):
        build_wire(tool, ["phishing"])
    with pytest.raises(EgressPolicyError):
        _policy(tool=tool).authorize(["phishing"])
    with pytest.raises(EgressPolicyError):
        select_tool([tool])
    spy = EgressSpy(response={"threats": []})
    with socket_guard(), pytest.raises(EgressPolicyError):
        _policy(tool=tool).authorize(["phishing"])
    assert (spy.connects, spy.calls) == (0, 0)


def test_destination_pin_query_taxonomy_and_single_key_arguments_preserved() -> None:
    assert pinned_destination(SOURCE_URL) == THREADLINQS_DESTINATION
    assert "phishing" in QUERY_TERM_ALLOWLIST
    with pytest.raises(EgressPolicyError):
        build_query(["free text from customer"])
    with pytest.raises(EgressPolicyError):
        _policy(destination_url="https://evil.example/mcp").authorize(["phishing"])
    with pytest.raises(EgressDisabledError):
        _policy(kill_switch=True).authorize(["phishing"])
    assert canonical_query_digest(["ipv4", "phishing"]) == canonical_query_digest(
        ["phishing", "ipv4"]
    )
    with pytest.raises(PydanticValidationError):
        EgressQueryArguments.model_validate({})
    with pytest.raises(PydanticValidationError):
        EgressQueryArguments.model_validate({"id": "TL-2026-5315", "q": "phishing"})
    with pytest.raises(PydanticValidationError):
        EgressQueryArguments.model_validate({"id": "TL-2026-5315", "confirm": True})
    assert EgressQueryArguments.model_validate({"id": "TL-2026-5315"}).model_dump() == {
        "id": "TL-2026-5315"
    }


def test_read_only_egress_wire_never_emits_secret_or_confirm() -> None:
    wire = build_wire("search_threats", ["phishing", "ipv4"])
    body = json.dumps(
        wire.model_dump(exclude_none=True), sort_keys=True, separators=(",", ":")
    )
    assert body == '{"arguments":{"q":"ipv4 phishing"},"name":"search_threats"}'
    assert SECRET_REF not in body
    assert "confirm" not in body
    assert "unlock" not in body
