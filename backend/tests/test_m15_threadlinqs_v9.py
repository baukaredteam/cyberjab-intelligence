"""M15-02a: Threadlinqs v9 read-only adapter, global CTI cache, credits, allowlist.

Pure tests only: no database, no sockets, no live provider calls. Every outbound
path is driven through an in-memory spy/fake opener and ``socket_guard()``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.integrations.mcp_source.egress_policy import (
    ACCOUNT_TOOLS,
    QUERY_TERM_ALLOWLIST,
    READ_ONLY_TOOLS,
    THREADLINQS_DESTINATION,
    V9_READ_ONLY_TOOLS,
    WIRE_ARGUMENTS,
    AccountWire,
    EgressDisabledError,
    EgressPolicy,
    EgressPolicyError,
    EgressQueryArguments,
    EgressQueryWire,
    build_account_wire,
    build_query,
    build_wire,
    canonical_query_digest,
    pinned_destination,
    select_tool,
    wire_argument,
)
from app.integrations.mcp_source.live_adapter import LiveMcpSourcePort
from app.integrations.mcp_source.port import McpSourceConfig
from app.integrations.threadlinqs_feed_port.credits import (
    DEFAULT_CREDIT_RESERVE,
    PURPLE_DAILY_CREDITS,
    THREAT_CREDIT_COST,
    CreditBudget,
    CreditGuard,
    CreditLedger,
    parse_account_response,
)
from app.integrations.threadlinqs_feed_port.live_adapter import (
    LiveThreadlinqsFeedPort,
    V9GlobalCache,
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
from app.modules.intel import egress_policy as intel_egress_policy
from app.modules.intel import live_fetch as intel_live_fetch
from app.modules.intel.feed_ingestion import feed_content_digest
from app.modules.intel.live_fetch import fetch_source_live
from tests import test_m8b_live_adapter as m8b
from tests.m8_egress_spy import EgressSpy
from tests.m8_llm_spy import socket_guard

REPO_ROOT = Path(__file__).resolve().parents[2]
db = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL") or not os.environ.get("TEST_DATABASE_URL_MIGRATOR"),
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000015a2a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000015a2b1")
SOURCE_URL = "https://intel.threadlinqs.com/mcp"
SECRET_REF = "vault://m15-02a/synthetic/egress"

# Synthetic lean v9 row; ids, hosts and payload values are invented.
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


def _config(
    *,
    customer_id: uuid.UUID = ORG_A,
    tool_allowlist: Sequence[str] = ("search_threats",),
) -> McpSourceConfig:
    return McpSourceConfig(
        config_id=uuid.UUID("00000000-0000-4000-8000-00000015c0a1"),
        customer_id=customer_id,
        url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        tool_allowlist=tuple(tool_allowlist),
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


def test_feed_port_maps_v9_row_to_feed_item_raw_with_socket_guard() -> None:
    config = _config()
    mcp = _FakeMcp({"threats": [V9_ROW], "page": {"next": None}})
    feed = LiveThreadlinqsFeedPort(mcp, config, tool="search_threats")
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
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_threats")
    with socket_guard():
        page = feed.list_since(None, 10)
    assert [item.external_id for item in page.items] == ["TL-2026-5315"]
    assert feed.skipped == 1
    assert any("unsupported_v9_row" in reason for reason in feed.skip_reasons)
    assert mcp.calls == [("search_threats", {})]


def test_adapter_never_suppresses_rows_so_ingest_dedup_stays_intact() -> None:
    """Cache belongs to transport, never to the feed adapter."""
    mcp = _FakeMcp({"threats": [V9_ROW]})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_threats")

    first = feed.list_since(None, 10)
    second = feed.list_since(None, 10)
    assert (len(first.items), len(second.items)) == (1, 1)
    assert not hasattr(feed, "cache_hits")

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
    same = FeedItemRaw(
        external_id=str(original["external_id"]),
        source_id=str(config.config_id),
        published_at=str(original["published_at"]),
        payload=dict(reversed(list(original["payload"].items()))),
        tlp=original.get("tlp"),
    )
    assert feed_content_digest(base) == feed_content_digest(same)


def test_global_cache_is_shared_across_customers_and_has_no_customer_data() -> None:
    clock = {"now": 100.0}
    cache = V9GlobalCache(ttl_seconds=10.0, clock=lambda: clock["now"])
    source_key = THREADLINQS_DESTINATION
    normalized = map_v9_threat_row(V9_ROW)
    digest = payload_digest(dict(normalized["payload"]))
    response = {"threats": [normalized]}
    wire = build_wire("search_threats", ["phishing"])
    request_digest = cache.request_digest(wire)

    cache.put_response(source_key, request_digest, response)
    assert cache.get_response(source_key, request_digest) == response
    assert cache.get(source_key, "TL-2026-5315", digest) == normalized
    assert cache.get("other-provider", "TL-2026-5315", digest) is None
    assert cache.get(source_key, "TL-2026-5315", "other-digest") is None
    assert "customer_id" not in json.dumps(cache.snapshot(), sort_keys=True)
    assert "customer" not in repr(cache)

    clock["now"] = 109.9
    assert cache.get_response(source_key, request_digest) == response
    clock["now"] = 110.0
    assert cache.get_response(source_key, request_digest) is None
    assert cache.get(source_key, "TL-2026-5315", digest) is None


def test_twenty_clients_read_one_cached_threat_with_one_charge() -> None:
    clock = {"now": 100.0}
    cache = V9GlobalCache(clock=lambda: clock["now"])
    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    wire = build_wire("search_threats", ["phishing"])
    request_digest = cache.request_digest(wire)
    normalized = map_v9_threat_row(V9_ROW)
    response = {"threats": [normalized]}
    paid_calls = 0

    def fetch(customer_id: uuid.UUID) -> Mapping[str, Any]:
        nonlocal paid_calls
        config = _config(customer_id=customer_id)
        cached = cache.get_response(THREADLINQS_DESTINATION, request_digest)
        if cached is not None:
            feed = LiveThreadlinqsFeedPort(_FakeMcp(cached), config, tool="search_threats")
            return {"rows": [r.external_id for r in feed.list_since(None, 10).items], "hit": True}
        decision = budget.authorize(
            parse_account_response(
                {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}
            ),
            cost=THREAT_CREDIT_COST,
        )
        assert decision.status == "ALLOW"
        paid_calls += 1
        ledger.record_spend(THREAT_CREDIT_COST, decision)
        cache.put_response(THREADLINQS_DESTINATION, request_digest, response)
        feed = LiveThreadlinqsFeedPort(_FakeMcp(response), config, tool="search_threats")
        return {"rows": [r.external_id for r in feed.list_since(None, 10).items], "hit": False}

    customers = [uuid.uuid4() for _ in range(20)]
    results = [fetch(cid) for cid in customers]
    assert len(results) == 20
    assert all(set(r["rows"]) == {"TL-2026-5315"} for r in results)
    assert [r["hit"] for r in results] == [False] + [True] * 19
    assert paid_calls == 1
    assert ledger.spent_today == THREAT_CREDIT_COST
    assert budget.remaining_credits == PURPLE_DAILY_CREDITS - THREAT_CREDIT_COST
    assert len(cache.row_keys()) == 1


def test_account_is_read_only_allowlisted_and_never_unlocks() -> None:
    assert "account" in ACCOUNT_TOOLS
    assert "account" in READ_ONLY_TOOLS
    assert WIRE_ARGUMENTS["account"] == ""
    wire = build_account_wire()
    assert wire.model_dump() == {"name": "account", "arguments": {}}
    assert "confirm" not in wire.model_dump_json()
    assert "unlock" not in wire.model_dump_json()
    assert _policy().authorize_account() == wire
    with pytest.raises(EgressDisabledError):
        _policy(kill_switch=True).authorize_account()
    with pytest.raises(EgressPolicyError):
        _policy(destination_url="https://evil.example/mcp").authorize_account()


def test_account_parser_fail_closed_on_missing_or_invalid_credit_fields() -> None:
    account = parse_account_response(
        {"credits_remaining": 417, "credits_spent": 33, "daily_limit": 450}
    )
    assert (account.remaining, account.spent, account.daily_limit) == (417, 33, 450)
    for bad in ({}, {"credits_remaining": "many"}, {"credits_remaining": -1}, "nope"):
        with pytest.raises(ValueError):
            parse_account_response(bad)


def test_credit_guard_account_check_reserve_and_daily_budget_stop() -> None:
    clock = {"now": datetime(2026, 12, 31, 12, 0, tzinfo=UTC)}
    ledger = CreditLedger(clock=lambda: clock["now"])
    budget = CreditBudget(ledger=ledger, clock=lambda: clock["now"])
    calls = {"account": 0}
    accounts = iter(
        [
            {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450},
            {"credits_remaining": 20, "credits_spent": 430, "daily_limit": 450},
            {"credits_remaining": 3, "credits_spent": 447, "daily_limit": 450},
        ]
    )

    def reader() -> Mapping[str, object]:
        calls["account"] += 1
        return next(accounts)

    guard = CreditGuard(budget=budget, account_reader=reader)
    with socket_guard():
        first = guard.authorize(cost=THREAT_CREDIT_COST)
        assert first.status == "ALLOW"
        guard.record_spend(THREAT_CREDIT_COST, first)
        second = guard.authorize(cost=THREAT_CREDIT_COST)
        assert second.status == "BUDGET_STOP"
        third = guard.authorize(cost=THREAT_CREDIT_COST)
        assert third.status == "BUDGET_STOP"
    assert ledger.spent_today == 3
    assert budget.remaining_credits == PURPLE_DAILY_CREDITS - 3
    assert budget.remaining_credits - budget.reserve == (
        PURPLE_DAILY_CREDITS - DEFAULT_CREDIT_RESERVE - 3
    )
    assert len(ledger.events) == 3
    assert all(e.day_window == "2026-12-31" for e in ledger.events)
    assert calls["account"] == 3


@pytest.mark.parametrize(
    ("marker", "expected"),
    [
        ({"credits_required": True}, "CREDITS_REQUIRED"),
        ({"error": {"code": "TL_CREDITS_REQUIRED"}}, "CREDITS_REQUIRED"),
        ({"error": {"code": "API_CAP_REACHED"}}, "API_CAP_REACHED"),
        ({"api_cap_reached": True}, "API_CAP_REACHED"),
    ],
)
def test_credit_guard_stops_without_retries_on_credit_or_cap_errors(
    marker: Mapping[str, object], expected: str
) -> None:
    calls = {"account": 0, "sleep": 0}
    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))

    def reader() -> Mapping[str, object]:
        calls["account"] += 1
        return marker

    def sleeper(_: float) -> None:
        calls["sleep"] += 1

    guard = CreditGuard(
        budget=CreditBudget(ledger=ledger),
        account_reader=reader,
        sleeper=sleeper,
    )
    with socket_guard():
        decision = guard.authorize(cost=THREAT_CREDIT_COST)
    assert decision.status == expected
    assert calls == {"account": 1, "sleep": 0}
    assert ledger.spent_today == 0
    assert ledger.events[-1].status == expected
    assert expected.lower() in ledger.events[-1].reason


def test_credit_guard_bounded_backoff_on_rate_limited() -> None:
    calls = {"account": 0, "sleep": 0}
    delays: list[float] = []
    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))

    def reader() -> Mapping[str, object]:
        calls["account"] += 1
        return {"error": {"code": "RATE_LIMITED"}}

    def sleeper(delay: float) -> None:
        calls["sleep"] += 1
        delays.append(delay)

    guard = CreditGuard(
        budget=CreditBudget(ledger=ledger),
        account_reader=reader,
        sleeper=sleeper,
        max_backoff_retries=2,
        backoff_seconds=0.01,
    )
    with socket_guard():
        decision = guard.authorize(cost=THREAT_CREDIT_COST)
    assert decision.status == "RATE_LIMITED"
    assert calls["account"] == 3
    assert delays == [0.01, 0.02]
    assert ledger.spent_today == 0
    assert ledger.events[-1].status == "RATE_LIMITED"


def test_smoke_script_refuses_honestly_without_credentials() -> None:
    clean = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("THREADLINQS_", "VAULT_"))
    }
    clean["THREADLINQS_LIVE_ENABLED"] = "0"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "m15_threadlinqs_smoke.py")],
        env=clean,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 2
    assert "REFUSED" in proc.stdout
    assert '"networkCalls": 0' in proc.stdout
    assert '"simulated": false' in proc.stdout


class _AccountAndThreatTransport:
    """Read-only spy: one account snapshot plus one shared paid threat response."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.connects = 0

    def connect(self, timeout_ms: int) -> None:
        self.connects += 1

    def call_tool(
        self, wire: EgressQueryWire | AccountWire, timeout_ms: int
    ) -> Mapping[str, object]:
        self.calls.append(wire.name)
        if wire.name == "account":
            return {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}
        return {"threats": [V9_ROW]}

    def close(self) -> None:
        return None


@db
def test_fetch_source_live_global_cache_charges_once_across_customers() -> None:
    runtime_url = os.environ["TEST_DATABASE_URL"]
    migrator_url = os.environ["TEST_DATABASE_URL_MIGRATOR"]
    migrator = create_engine(migrator_url)
    runtime = create_engine(runtime_url)
    user_id: uuid.UUID | None = None
    cache = V9GlobalCache(clock=lambda: 1.0)
    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))
    guard = CreditGuard(
        budget=CreditBudget(ledger=ledger),
        account_reader=lambda: {
            "credits_remaining": 450,
            "credits_spent": 0,
            "daily_limit": 450,
        },
    )
    transport = _AccountAndThreatTransport()
    try:
        m8b._ensure_head(migrator)
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'M15-02a tenant A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'M15-02a tenant B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar')"
                ),
                {"a": m8b.ORG_A, "b": m8b.ORG_B},
            )
            user_id, email = m8b._create_user(connection, "m15")
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) VALUES (:id, :customer, 'read')"
                ),
                {"id": user_id, "customer": m8b.ORG_B},
            )
        source_a = m8b._seed_source(migrator, tool_allowlist=("search_threats",))
        with migrator.begin() as connection:
            row = connection.execute(
                text(
                    "SELECT url, auth_secret_ref, tool_allowlist, destination_allowlist "
                    "FROM intel.mcp_sources WHERE id = :id"
                ),
                {"id": source_a},
            ).one()
            source_b = uuid.uuid4()
            feed_b = uuid.uuid4()
            connection.execute(
                text(
                    "INSERT INTO intel.mcp_sources ("
                    "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                    "tool_allowlist, sync_schedule, enabled, source_reliability, status, "
                    "egress_enabled, destination_allowlist, query_profile_ref, "
                    "max_attempts, timeout_ms, rate_per_minute, max_concurrency) VALUES ("
                    ":id, :customer, :scope, :url, 'token_header', :secret, :tools, "
                    "'*/15 * * * *', true, 'B', 'ACTIVE', true, :allowlist, "
                    "'m8b/synthetic/query-profile', 1, 5000, 6, 1)"
                ),
                {
                    "id": source_b,
                    "customer": m8b.ORG_B,
                    "scope": f"customer:{m8b.ORG_B}",
                    "url": row[0],
                    "secret": row[1],
                    "tools": list(row[2]),
                    "allowlist": list(row[3]),
                },
            )
            connection.execute(
                text(
                    "INSERT INTO intel.feed_sources ("
                    "id, customer_id, scope_key, mcp_source_id, channel_key, "
                    "source_reliability, status) VALUES ("
                    ":id, :customer, :scope, :source, 'primary', 'B', 'ACTIVE')"
                ),
                {
                    "id": feed_b,
                    "customer": m8b.ORG_B,
                    "scope": f"customer:{m8b.ORG_B}",
                    "source": source_b,
                },
            )

        def identity_for(customer_id: uuid.UUID) -> Identity:
            return Identity(
                user_id=user_id,
                email=email,
                display_name=email,
                roles=("ANALYST",),
                customer_ids=(customer_id,),
            )

        def call(customer_id: uuid.UUID, source_id: uuid.UUID) -> Any:
            with Session(runtime) as session, session.begin():
                session.execute(
                    text("SELECT set_config('app.customer_ids', :ids, true)"),
                    {"ids": str(customer_id)},
                )
                return fetch_source_live(
                    session,
                    identity_for(customer_id),
                    customer_id=customer_id,
                    source_id=source_id,
                    terms=["phishing"],
                    transport_factory=lambda _policy: transport,
                    global_cache=cache,
                    credit_guard=guard,
                )

        first = call(m8b.ORG_A, source_a)
        other_tenant = call(m8b.ORG_B, source_b)
        repeat = call(m8b.ORG_A, source_a)
        assert (first.stored, first.duplicates, first.cacheHit) == (1, 0, False)
        assert (other_tenant.stored, other_tenant.duplicates, other_tenant.cacheHit) == (
            1,
            0,
            True,
        )
        assert (repeat.stored, repeat.duplicates, repeat.cacheHit) == (0, 1, True)
        assert transport.calls.count("account") == 1
        assert transport.calls.count("search_threats") == 1
        assert ledger.spent_today == THREAT_CREDIT_COST
        assert len(cache.row_keys()) == 1
        assert cache.hits == 2
    finally:
        m8b._purge(migrator, [user_id] if user_id is not None else [])
        migrator.dispose()
        runtime.dispose()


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
    feed = LiveThreadlinqsFeedPort(mcp, config, tool="search_threats")
    with socket_guard():
        page = feed.list_since(None, 10)
    assert [item.external_id for item in page.items] == expected_ids
    assert any(reason in r for r in feed.skip_reasons)
    assert [tool for tool, _ in mcp.calls] == ["search_threats"]


def test_denied_tool_makes_zero_calls() -> None:
    config = _config(tool_allowlist=("unlock_threat",))
    spy = EgressSpy(response={"threats": [V9_ROW]})
    mcp = LiveMcpSourcePort(config, tool="unlock_threat", runner=spy.call_tool)
    feed = LiveThreadlinqsFeedPort(mcp, config, tool="unlock_threat")
    with socket_guard(), pytest.raises(FeedAdapterUnavailableError):
        feed.list_since(None, 10)
    assert (spy.connects, spy.calls) == (0, 0)


def test_wire_arguments_pin_read_only_tools_explicitly() -> None:
    assert WIRE_ARGUMENTS == {
        "search_threats": "q",
        "get_threat": "id",
        "search_detections": "q",
        "get_detection": "id",
        "account": "",
    }
    assert frozenset(V9_READ_ONLY_TOOLS) == set(WIRE_ARGUMENTS) - {"account"}
    assert V9_READ_ONLY_TOOLS | {
        "search_reports",
        "get_report",
        "list_reports",
        "account",
    } == READ_ONLY_TOOLS
    for tool, key in WIRE_ARGUMENTS.items():
        assert wire_argument(tool) == key
        if tool == "account":
            continue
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
        select_tool([tool])
    with socket_guard(), pytest.raises(EgressPolicyError):
        _policy(tool=tool).authorize(["phishing"])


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


def test_get_threat_id_accepts_real_v9_identifier_and_rejects_injection() -> None:
    wire = build_wire("get_threat", ["TL-2026-5315"])
    assert wire.model_dump(exclude_none=True) == {
        "name": "get_threat",
        "arguments": {"id": "TL-2026-5315"},
    }
    for bad in ("phishing; unlock", "id with spaces", "x" * 301, "", "../etc/passwd"):
        with pytest.raises(EgressPolicyError):
            build_wire("get_threat", [bad])
    with pytest.raises(EgressPolicyError):
        build_wire("get_threat", ["TL-1", "TL-2"])
    with pytest.raises(EgressPolicyError):
        build_wire("search_threats", ["TL-2026-5315"])  # taxonomy unchanged


def test_smoke_get_threat_id_with_fake_transport_and_no_real_socket(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util

    path = REPO_ROOT / "scripts" / "m15_threadlinqs_smoke.py"
    spec = importlib.util.spec_from_file_location("m15_threadlinqs_smoke", path)
    assert spec is not None and spec.loader is not None
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)

    seen: list[dict[str, Any]] = []

    class _FakeTransport:
        def __init__(self, **_kwargs: Any) -> None:
            return None

        def connect(self, timeout_ms: int) -> None:
            return None

        def call_tool(
            self, wire: EgressQueryWire, timeout_ms: int
        ) -> Mapping[str, object]:
            seen.append(wire.model_dump(exclude_none=True))
            if wire.name == "account":
                return {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}
            return {"threats": [V9_ROW]}

        def close(self) -> None:
            return None

    monkeypatch.setattr(smoke, "LiveMcpTransport", _FakeTransport)
    monkeypatch.setenv("THREADLINQS_LIVE_ENABLED", "1")
    monkeypatch.setenv("THREADLINQS_API_KEY", "synthetic-only")
    with socket_guard():
        exit_code = smoke.main(["--id", "TL-2026-5315"])
    out = capsys.readouterr().out
    body = json.loads(out)
    assert exit_code == 0, out
    assert body["status"] == "OK"
    assert body["tool"] == "get_threat"
    assert body["creditsSpent"] == THREAT_CREDIT_COST
    assert [item["name"] for item in seen] == ["account", "get_threat"]
    assert seen[1]["arguments"] == {"id": "TL-2026-5315"}


def test_smoke_empty_id_refuses_without_paid_call(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util

    path = REPO_ROOT / "scripts" / "m15_threadlinqs_smoke.py"
    spec = importlib.util.spec_from_file_location("m15_threadlinqs_smoke", path)
    assert spec is not None and spec.loader is not None
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)

    seen: list[str] = []

    class _FakeTransport:
        def __init__(self, **_kwargs: Any) -> None:
            return None

        def connect(self, timeout_ms: int) -> None:
            return None

        def call_tool(
            self, wire: EgressQueryWire, timeout_ms: int
        ) -> Mapping[str, object]:
            seen.append(wire.name)
            return {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}

        def close(self) -> None:
            return None

    monkeypatch.setattr(smoke, "LiveMcpTransport", _FakeTransport)
    monkeypatch.setenv("THREADLINQS_LIVE_ENABLED", "1")
    monkeypatch.setenv("THREADLINQS_API_KEY", "synthetic-only")
    with socket_guard():
        exit_code = smoke.main(["--id", ""])
    out = capsys.readouterr().out
    body = json.loads(out)
    assert exit_code == 2, out
    assert body["status"] == "REFUSED"
    assert body["networkCalls"] == 0
    assert body["creditsSpent"] == 0
    assert seen == []


def test_twenty_concurrent_clients_one_threat_one_paid_call_one_charge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = map_v9_threat_row(V9_ROW)
    paid_wire = build_wire("search_threats", ["phishing"])
    config = _config()
    policy = _policy(tool="search_threats")
    calls: list[str] = []
    calls_lock = threading.Lock()

    class _SpyTransport:
        def connect(self, timeout_ms: int) -> None:
            return None

        def call_tool(
            self, wire: EgressQueryWire, timeout_ms: int
        ) -> Mapping[str, object]:
            with calls_lock:
                calls.append(wire.name)
            time.sleep(0.01 if wire.name == "account" else 0.05)
            if wire.name == "account":
                return {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}
            return {"threats": [row]}

        def close(self) -> None:
            return None

    def fake_egress_status(
        session: object,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
    ) -> object:
        return intel_egress_policy.EgressPolicyOut(
            id=source_id,
            customerId=customer_id,
            sourceId=source_id,
            enabled=True,
            egressEnabled=True,
            destinationAllowlist=(THREADLINQS_DESTINATION,),
            queryProfileRef="m15-02a/concurrency",
            tool="search_threats",
            maxAttempts=1,
            timeoutMs=5000,
            ratePerMinute=60,
            maxConcurrency=1,
            authMode="token_header",
            authSecretRef=SECRET_REF,
            status="ACTIVE",
        )

    def fake_run_egress(
        session: object,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        terms: Sequence[str],
        transport_factory: object,
        kill_switch: bool = False,
        runtime: object = None,
    ) -> object:
        transport = transport_factory(policy)  # type: ignore[operator]
        transport.connect(5000)
        time.sleep(0.05)
        transport.call_tool(paid_wire, 5000)
        transport.close()
        return SimpleNamespace(
            status="OK",
            queryDigest="synthetic",
            attempts=1,
            id=uuid.uuid4(),
            tool="search_threats",
            bytesOut=10,
            bytesIn=100,
            destinationHost=THREADLINQS_DESTINATION.split("/")[0],
            failureReason=None,
        )

    def fake_fetch_source(
        session: object,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        feed_port: object,
    ) -> object:
        page = feed_port.list_since(None, 10)  # type: ignore[attr-defined]
        return SimpleNamespace(stored=len(page.items), duplicates=0, tlpRestricted=0)

    monkeypatch.setattr(intel_egress_policy, "egress_status", fake_egress_status)
    monkeypatch.setattr(intel_egress_policy, "run_egress", fake_run_egress)
    monkeypatch.setattr(intel_live_fetch, "_source_config", lambda *_a, **_k: config)
    monkeypatch.setattr(intel_live_fetch.feed_ingestion, "fetch_source", fake_fetch_source)

    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger, daily_cap=15, reserve=0)
    guard = CreditGuard(
        budget=budget,
        account_reader=lambda: {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450},
    )
    cache = V9GlobalCache()
    barrier = threading.Barrier(20)

    def worker(_: int) -> object:
        customer_id = uuid.uuid4()
        identity = Identity(
            user_id=uuid.uuid4(),
            email="analyst@synthetic.invalid",
            display_name="analyst",
            roles=("ANALYST",),
            customer_ids=(customer_id,),
        )
        barrier.wait()
        return fetch_source_live(
            None,  # type: ignore[arg-type]
            identity,
            customer_id=customer_id,
            source_id=uuid.uuid4(),
            terms=["phishing"],
            transport_factory=lambda _policy: _SpyTransport(),
            global_cache=cache,
            credit_guard=guard,
        )

    with socket_guard(), ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(worker, range(20)))

    assert calls.count("search_threats") == 1
    assert calls.count("account") == 1
    assert ledger.spent_today == THREAT_CREDIT_COST
    assert ledger.reserved_today == 0
    assert budget.remaining_credits == budget.daily_cap - THREAT_CREDIT_COST
    assert len(cache.row_keys()) == 1
    assert cache.snapshot()["responses"] == 1
    assert cache.snapshot()["inflight"] == 0
    assert all(result.stored == 1 for result in results)
    assert sum(bool(result.cacheHit) for result in results) == 19
    assert all(result.creditStatus is None for result in results)


def test_concurrent_distinct_keys_reserve_budget_without_exceeding_cap() -> None:
    """Atomic ledger reservation holds across the paid-call window."""
    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger, daily_cap=15, reserve=0)
    guard = CreditGuard(
        budget=budget,
        account_reader=lambda: {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450},
    )
    barrier = threading.Barrier(20)

    def worker(_: int) -> object:
        barrier.wait()
        decision = guard.authorize(cost=THREAT_CREDIT_COST)
        if decision.status == "ALLOW":
            time.sleep(0.01)
            guard.commit(decision)
        return decision

    with socket_guard(), ThreadPoolExecutor(max_workers=20) as pool:
        decisions = list(pool.map(worker, range(20)))

    assert sum(d.status == "ALLOW" for d in decisions) == budget.daily_cap // THREAT_CREDIT_COST
    assert ledger.spent_today == budget.daily_cap
    assert ledger.reserved_today == 0
    assert budget.remaining_credits == 0
    assert all(d.status == "BUDGET_STOP" for d in decisions if d.status != "ALLOW")


class _ExceptionPathTransport:
    """Fails the first paid call with an exception, then succeeds."""

    def __init__(self, calls: list[str], fail_paid: list[bool]) -> None:
        self._calls = calls
        self._fail_paid = fail_paid

    def connect(self, timeout_ms: int) -> None:
        return None

    def call_tool(
        self, wire: EgressQueryWire, timeout_ms: int
    ) -> Mapping[str, object]:
        self._calls.append(wire.name)
        if wire.name == "account":
            time.sleep(0.01)
            return {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}
        if self._fail_paid and self._fail_paid.pop(0):
            time.sleep(0.02)
            raise RuntimeError("synthetic transport crash")
        time.sleep(0.02)
        return {"threats": [map_v9_threat_row(V9_ROW)]}

    def close(self) -> None:
        return None


def _install_exception_path_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    calls: list[str],
    allowlist: tuple[str, ...] = (THREADLINQS_DESTINATION,),
) -> tuple[V9GlobalCache, CreditGuard]:
    config = _config()
    policy = _policy(tool="search_threats", allowlist=allowlist)
    paid_wire = build_wire("search_threats", ["phishing"])

    def fake_egress_status(
        session: object,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
    ) -> object:
        return intel_egress_policy.EgressPolicyOut(
            id=source_id,
            customerId=customer_id,
            sourceId=source_id,
            enabled=True,
            egressEnabled=True,
            destinationAllowlist=allowlist,
            queryProfileRef="m15-02a/exception-path",
            tool="search_threats",
            maxAttempts=1,
            timeoutMs=5000,
            ratePerMinute=60,
            maxConcurrency=1,
            authMode="token_header",
            authSecretRef=SECRET_REF,
            status="ACTIVE",
        )

    def fake_run_egress(
        session: object,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        terms: Sequence[str],
        transport_factory: object,
        kill_switch: bool = False,
        runtime: object = None,
    ) -> object:
        transport = transport_factory(policy)  # type: ignore[operator]
        transport.connect(5000)
        time.sleep(0.02)
        transport.call_tool(paid_wire, 5000)
        transport.close()
        return SimpleNamespace(
            status="OK",
            queryDigest="synthetic",
            attempts=1,
            id=uuid.uuid4(),
            tool="search_threats",
            bytesOut=10,
            bytesIn=100,
            destinationHost=THREADLINQS_DESTINATION.split("/")[0],
            failureReason=None,
        )

    def fake_fetch_source(
        session: object,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        feed_port: object,
    ) -> object:
        page = feed_port.list_since(None, 10)  # type: ignore[attr-defined]
        return SimpleNamespace(stored=len(page.items), duplicates=0, tlpRestricted=0)

    monkeypatch.setattr(intel_egress_policy, "egress_status", fake_egress_status)
    monkeypatch.setattr(intel_egress_policy, "run_egress", fake_run_egress)
    monkeypatch.setattr(intel_live_fetch, "_source_config", lambda *_a, **_k: config)
    monkeypatch.setattr(intel_live_fetch.feed_ingestion, "fetch_source", fake_fetch_source)

    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger, daily_cap=15, reserve=0)
    guard = CreditGuard(
        budget=budget,
        account_reader=lambda: {
            "credits_remaining": 450,
            "credits_spent": 0,
            "daily_limit": 450,
        },
    )
    return V9GlobalCache(), guard


def _call_live(
    cache: V9GlobalCache, guard: CreditGuard, calls: list[str], fail_paid: list[bool]
) -> object:
    customer_id = uuid.uuid4()
    identity = Identity(
        user_id=uuid.uuid4(),
        email="analyst@synthetic.invalid",
        display_name="analyst",
        roles=("ANALYST",),
        customer_ids=(customer_id,),
    )
    return fetch_source_live(
        None,  # type: ignore[arg-type]
        identity,
        customer_id=customer_id,
        source_id=uuid.uuid4(),
        terms=["phishing"],
        transport_factory=lambda _p: _ExceptionPathTransport(calls, fail_paid),
        global_cache=cache,
        credit_guard=guard,
    )


def test_leader_exception_releases_reservation_and_unblocks_followers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: leader crash never hangs followers or leaks the 3-credit reservation."""
    calls: list[str] = []
    cache, guard = _install_exception_path_env(monkeypatch, calls=calls)
    fail_paid = [True]
    barrier = threading.Barrier(20)

    def worker(_: int) -> tuple[object, str | None]:
        barrier.wait()
        try:
            return _call_live(cache, guard, calls, fail_paid), None
        except Exception as exc:
            return None, f"{type(exc).__name__}:{exc}"

    with socket_guard(), ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(worker, index) for index in range(20)]
        outcomes = [future.result(timeout=10.0) for future in futures]

    assert sum(error is not None for _, error in outcomes) == 1
    assert any(
        error is not None and "synthetic transport crash" in error
        for _, error in outcomes
    )
    assert all(
        result is not None and result.creditStatus == "ACCOUNT_UNAVAILABLE"
        and result.creditReason and "leader_exception" in result.creditReason
        for result, error in outcomes
        if error is None
    )
    assert guard.budget.ledger.spent_today == 0
    assert guard.budget.ledger.reserved_today == 0
    assert guard.budget.remaining_credits == 15
    assert cache.snapshot()["inflight"] == 0
    assert calls.count("search_threats") == 1
    assert calls.count("account") == 1

    retry = _call_live(cache, guard, calls, [False])
    assert retry.stored == 1  # type: ignore[attr-defined]
    assert guard.budget.ledger.spent_today == THREAT_CREDIT_COST
    assert guard.budget.ledger.reserved_today == 0
    assert guard.budget.remaining_credits == 15 - THREAT_CREDIT_COST
    assert cache.snapshot()["inflight"] == 0
    assert calls.count("search_threats") == 2
    assert calls.count("account") == 2


def test_static_destination_mismatch_does_not_leak_flight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: EgressPolicyError after start_flight must settle the flight and reserve."""
    calls: list[str] = []
    bad_allowlist = ("other.example/mcp",)
    cache, guard = _install_exception_path_env(
        monkeypatch, calls=calls, allowlist=bad_allowlist
    )
    with socket_guard(), pytest.raises(EgressPolicyError):
        _call_live(cache, guard, calls, [False])
    assert guard.budget.ledger.spent_today == 0
    assert guard.budget.ledger.reserved_today == 0
    assert cache.snapshot()["inflight"] == 0
    assert calls == []

    # A valid cohort for the same key must not hit the stale flight.
    monkeypatch.setattr(
        intel_egress_policy,
        "egress_status",
        lambda session, identity, *, customer_id, source_id: SimpleNamespace(
            id=source_id,
            customerId=customer_id,
            sourceId=source_id,
            enabled=True,
            egressEnabled=True,
            destinationAllowlist=(THREADLINQS_DESTINATION,),
            queryProfileRef="m15-02a/exception-path",
            tool="search_threats",
            maxAttempts=1,
            timeoutMs=5000,
            ratePerMinute=60,
            maxConcurrency=1,
            authMode="token_header",
            authSecretRef=SECRET_REF,
            status="ACTIVE",
        ),
    )
    good = _call_live(cache, guard, calls, [False])
    assert good.stored == 1  # type: ignore[attr-defined]
    assert guard.budget.ledger.spent_today == THREAT_CREDIT_COST
    assert guard.budget.ledger.reserved_today == 0
    assert cache.snapshot()["inflight"] == 0
    assert calls.count("search_threats") == 1
