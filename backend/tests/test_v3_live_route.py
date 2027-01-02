"""V3-02: live fetch route, wire ``q`` for search_threats, Vault DI, audit/errors.

Pure tests need no database. Route, storage, idempotency, TLP and audit tests
run against the real test database at the current Alembic head and skip when
the test database URLs are unset. Every cycle uses an in-memory spy or a fake
opener: no socket is opened and no provider call is made.
"""

from __future__ import annotations

import json
import os
import socket
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.integrations.mcp_source.egress_policy import (
    THREADLINQS_DESTINATION,
    WIRE_ARGUMENTS,
    EgressDisabledError,
    EgressPolicy,
    EgressPolicyError,
    EgressQueryArguments,
    EgressQueryWire,
    build_wire,
    canonical_query_digest,
    wire_argument,
)
from app.integrations.mcp_source.live_adapter import (
    LiveMcpTransport,
)
from app.integrations.mcp_source.port import (
    McpAdapterUnavailableError,
    McpSourceConfig,
)
from app.integrations.threadlinqs_feed_port.live_adapter import (
    LiveThreadlinqsFeedPort,
    build_v9_row_adapter,
)
from app.integrations.threadlinqs_feed_port.port import (
    FeedAdapterUnavailableError,
)
from app.integrations.vault_reader import VaultSecretResolver
from app.main import create_app
from app.modules.intel import live_fetch
from app.modules.intel.egress_policy import MAX_RESPONSE_BYTES
from tests.conftest import build_settings
from tests.m8_egress_spy import EgressSpy

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"

ORG_A = uuid.UUID("00000000-0000-4000-8000-0000000e30a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-0000000e30b1")
SOURCE_URL = "https://intel.threadlinqs.com/mcp"
SECRET_REF = "vault://v302/synthetic/egress"
SYNTHETIC_TOKEN = "synthetic-token-value"

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _identity(
    *,
    roles: Sequence[str] = ("ANALYST",),
    customer: uuid.UUID = ORG_A,
) -> Identity:
    return Identity(
        user_id=uuid.uuid4(),
        email="v302@test.local",
        display_name="v302@test.local",
        roles=tuple(roles),
        customer_ids=(customer,),
    )


def _config(
    *,
    enabled: bool = True,
    allowlist: Sequence[str] = ("search_threats",),
) -> McpSourceConfig:
    return McpSourceConfig(
        config_id=uuid.uuid4(),
        customer_id=ORG_A,
        url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        tool_allowlist=tuple(allowlist),
        sync_schedule="*/15 * * * *",
        enabled=enabled,
        source_reliability="B",
    )


def _row(
    external_id: str = "v302-live-1",
    *,
    tlp: str | None = "CLEAR",
    published_at: str = "2026-12-27T09:00:00Z",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "external_id": external_id,
        "published_at": published_at,
        "payload": {
            "title": f"Synthetic threat {external_id}",
            "summary": "Synthetic only; no customer data.",
            "affected_platforms": ["synthetic"],
            "applicability": "exhaustive",
            "sectors": ["aviation"],
            "geography": ["Kazakhstan"],
        },
    }
    if tlp is not None:
        row["tlp"] = tlp
    return row


class _FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self, amount: int | None = None) -> bytes:
        return self._body if amount is None else self._body[:amount]

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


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
        self.calls.append((tool, args))
        return dict(self._response)


def test_wire_table_maps_search_threats_to_q() -> None:
    assert dict(WIRE_ARGUMENTS) == {
        "search_threats": "q",
        "get_threat": "id",
        "search_detections": "q",
        "get_detection": "id",
        "account": "",
    }
    assert wire_argument("search_threats") == "q"
    assert wire_argument("search_reports") == "query"
    assert wire_argument("get_threat") == "id"


def test_build_wire_search_threats_sends_only_q() -> None:
    wire = build_wire("search_threats", ["phishing"])
    assert wire.name == "search_threats"
    assert wire.arguments.model_dump(exclude_none=True) == {"q": "phishing"}
    assert wire.model_dump(exclude_none=True) == {
        "name": "search_threats",
        "arguments": {"q": "phishing"},
    }
    assert wire.model_dump() == {
        "name": "search_threats",
        "arguments": {"q": "phishing"},
    }
    dumped = wire.model_dump_json()
    assert '"q":"phishing"' in dumped
    assert "query" not in dumped


def test_build_wire_other_tools_keep_query() -> None:
    wire = build_wire("search_reports", ["phishing", "ipv4", "phishing"])
    assert wire.name == "search_reports"
    assert wire.arguments.model_dump(exclude_none=True) == {"query": "ipv4 phishing"}
    assert wire.model_dump() == {
        "name": "search_reports",
        "arguments": {"query": "ipv4 phishing"},
    }
    assert wire.model_dump_json() == (
        '{"name":"search_reports","arguments":{"query":"ipv4 phishing"}}'
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": None, "q": None},
        {"query": "phishing", "q": "malware"},
        {"query": ""},
        {"q": ""},
        {"query": "x" * 513},
        {"q": "x" * 513},
        {"q": "phishing", "customer_id": "forbidden"},
    ],
)
def test_egress_query_arguments_require_exactly_one_bounded_key(
    payload: dict[str, Any],
) -> None:
    with pytest.raises(PydanticValidationError):
        EgressQueryArguments.model_validate(payload)


def test_egress_query_arguments_accept_q_or_query() -> None:
    assert EgressQueryArguments.model_validate({"q": "phishing"}).model_dump() == {
        "q": "phishing"
    }
    assert EgressQueryArguments.model_validate({"query": "phishing"}).model_dump() == {
        "query": "phishing"
    }
    wire = EgressQueryWire.model_validate(
        {"name": "search_threats", "arguments": {"q": "phishing"}}
    )
    assert wire.arguments.q == "phishing"


_TERMS_33 = [
    "phishing",
    "ransomware",
    "malware",
    "credential-theft",
    "vulnerability",
    "data-leak",
    "botnet",
    "insider-threat",
    "supply-chain",
    "web-shell",
    "remote-code-execution",
    "privilege-escalation",
    "command-and-control",
    "data-exfiltration",
    "denial-of-service",
    "backdoor",
    "trojan",
    "windows",
    "linux",
    "macos",
    "kubernetes",
    "m365",
    "aws",
    "azure",
    "gcp",
    "exchange",
    "vpn",
    "firewall",
    "edr",
    "web-application-firewall",
    "identity-provider",
    "endpoint-detection",
    "ipv4",
]


@pytest.mark.parametrize(
    "terms",
    [
        ["free text from a customer"],
        ["198.51.100.10"],
        ["phishing", "contact@example.com"],
        [""],
        _TERMS_33,
    ],
)
def test_build_wire_refuses_invalid_or_oversized_terms(terms: list[str]) -> None:
    with pytest.raises(EgressPolicyError):
        build_wire("search_threats", terms)


def test_build_wire_refuses_query_longer_than_512_characters() -> None:
    terms = [
        "remote-code-execution",
        "privilege-escalation",
        "command-and-control",
        "command-and-control-server",
        "data-exfiltration",
        "denial-of-service",
        "distributed-denial-of-service",
        "web-application-firewall",
        "identity-provider",
        "endpoint-detection",
        "endpoint-detection-response",
        "extended-detection-response",
        "network-detection-response",
        "security-information-event",
        "identity-and-access-management",
        "vulnerability-management",
        "threat-intelligence-platform",
        "incident-response-playbook",
        "data-loss-prevention",
        "zero-trust-network-access",
        "multi-factor-authentication",
        "certificate-transparency",
        "domain-generation-algorithm",
        "supply-chain-compromise",
        "credential-stuffing",
        "session-hijacking",
        "lateral-movement",
        "persistence-mechanism",
        "defense-evasion",
        "initial-access",
        "exfiltration-channel",
        "credential-theft",
    ]
    assert len(terms) <= 32
    assert len(" ".join(sorted(terms))) > 512
    with pytest.raises(EgressPolicyError):
        build_wire("search_threats", terms)


def test_live_transport_posts_one_tools_call_with_q_and_clears_token() -> None:
    captured: list[Any] = []

    def opener(request: Any, timeout: float) -> _FakeResponse:
        captured.append(request)
        return _FakeResponse(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": "server-echo",
                    "result": {"structuredContent": {"threats": []}},
                }
            ).encode("utf-8")
        )

    transport = LiveMcpTransport(
        destination_url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        secret_resolver=lambda _ref: SYNTHETIC_TOKEN,
        opener=opener,
    )
    wire = build_wire("search_threats", ["phishing"])
    transport.connect(1000)
    response = transport.call_tool(wire, 1000)
    assert len(captured) == 1
    request = captured[0]
    assert request.full_url == SOURCE_URL
    body = json.loads(bytes(request.data).decode("utf-8"))
    assert body["method"] == "tools/call"
    assert body["params"] == {
        "name": "search_threats",
        "arguments": {"q": "phishing"},
    }
    assert "query" not in json.dumps(body["params"])
    assert "customer" not in json.dumps(body)
    assert SYNTHETIC_TOKEN not in json.dumps(body)
    assert request.get_header("Authorization") == f"Bearer {SYNTHETIC_TOKEN}"
    assert response == {"threats": []}
    transport.close()
    with pytest.raises(McpAdapterUnavailableError):
        transport.call_tool(wire, 1000)


@pytest.mark.parametrize(
    "body",
    [
        b"not-json",
        b'{"jsonrpc":"2.0","id":"1","error":{"code":-32001,"message":"no"}}',
        b'{"jsonrpc":"2.0","id":"1","result":{"isError":true}}',
    ],
)
def test_live_transport_maps_error_json_is_error_and_broken_json(
    body: bytes,
) -> None:
    transport = LiveMcpTransport(
        destination_url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        secret_resolver=lambda _ref: SYNTHETIC_TOKEN,
        opener=lambda _request, _timeout: _FakeResponse(body),
    )
    transport.connect(1000)
    with pytest.raises(McpAdapterUnavailableError):
        transport.call_tool(build_wire("search_threats", ["phishing"]), 1000)


def test_feed_port_reads_normalized_threats_rows() -> None:
    mcp = _FakeMcp({"threats": [_row("v302-pure-1")], "page": {"next": None}})
    config = _config()
    feed = LiveThreadlinqsFeedPort(mcp, config, tool="search_threats")
    page = feed.list_since(None, 10)
    assert len(page.items) == 1
    assert page.items[0].external_id == "v302-pure-1"
    assert page.items[0].tlp == "CLEAR"
    assert page.items[0].source_id == str(config.config_id)
    assert page.next_cursor is None
    assert feed.skipped == 0
    assert mcp.calls == [("search_threats", {})]


@pytest.mark.parametrize(
    "row",
    [
        {"id": "TL-2026-5315", "title": "Lean v9 row without created_at"},
        {**_row("v302-extra"), "unexpected": "key"},
        {"external_id": "v302-no-payload", "published_at": "2026-12-27T09:00:00Z"},
        "not-a-mapping",
        42,
    ],
)
def test_feed_port_skips_unknown_v9_threat_row_shape(row: object) -> None:
    mcp = _FakeMcp({"threats": [row]})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_threats")
    page = feed.list_since(None, 10)
    assert page.items == ()
    assert feed.skipped == 1


def test_build_v9_row_adapter_rejects_incomplete_rows() -> None:
    row = _row("v302-pure-2")
    assert build_v9_row_adapter(row) == row
    with pytest.raises(FeedAdapterUnavailableError):
        build_v9_row_adapter({"id": "TL-2026-5315"})
    with pytest.raises(FeedAdapterUnavailableError):
        build_v9_row_adapter("not-a-mapping")


def test_feed_port_skips_malformed_normalized_threat_row() -> None:
    bad = _row("v302-bad-date", published_at="not-a-date")
    mcp = _FakeMcp({"threats": [bad, _row("v302-good")]})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_threats")
    page = feed.list_since(None, 10)
    assert [item.external_id for item in page.items] == ["v302-good"]
    assert feed.skipped == 1


def test_fetch_source_live_without_factory_or_resolver_is_disabled() -> None:
    with pytest.raises(EgressDisabledError):
        live_fetch.fetch_source_live(
            cast(Session, None),
            _identity(),
            customer_id=ORG_A,
            source_id=uuid.uuid4(),
            terms=("phishing",),
        )


_GUARDED = (
    ("intel.mcp_egress_audit", "trg_intel_mcp_egress_audit_immutable"),
    ("intel.mcp_sources", "trg_intel_mcp_sources_immutable"),
    ("intel.feed_report_link_events", "trg_intel_feed_report_link_events_immutable"),
    ("intel.feed_items", "trg_intel_feed_items_immutable"),
    ("intel.feed_sources", "trg_intel_feed_sources_immutable"),
    ("governance.audit_events", "trg_governance_audit_events_immutable"),
    ("intelligence.source_refs", "trg_intelligence_source_refs_immutable"),
    ("intelligence.report_revisions", "trg_intelligence_report_revisions_immutable"),
    ("relevance.match_reasons", "trg_relevance_match_reasons_immutable"),
    ("relevance.match_revisions", "trg_relevance_match_revisions_immutable"),
    ("analysis.hypotheses", "trg_hypotheses_tenant_immutable"),
    ("analysis.hypothesis_evidence", "trg_analysis_hypothesis_evidence_immutable"),
    ("analysis.hypothesis_revisions", "trg_analysis_hypothesis_revisions_immutable"),
    ("analysis.observations", "trg_analysis_observations_immutable"),
    ("analysis.validation_outcomes", "trg_analysis_validation_outcomes_immutable"),
)


def _set_guards(connection: Any, *, enable: bool) -> None:
    action = "ENABLE" if enable else "DISABLE"
    for table, trigger in _GUARDED:
        connection.execute(text(f"ALTER TABLE {table} {action} TRIGGER {trigger}"))


def _reset_work(engine: Engine) -> None:
    try:
        with engine.begin() as connection:
            _set_guards(connection, enable=False)
            params = {"a": ORG_A, "b": ORG_B}
            connection.execute(
                text("DELETE FROM intel.mcp_egress_audit WHERE customer_id IN (:a, :b)"),
                params,
            )
            connection.execute(
                text(
                    "DELETE FROM intel.feed_report_link_events "
                    "WHERE customer_id IN (:a, :b)"
                ),
                params,
            )
            connection.execute(
                text("DELETE FROM intel.feed_items WHERE customer_id IN (:a, :b)"),
                params,
            )
            connection.execute(
                text("DELETE FROM intel.feed_sources WHERE customer_id IN (:a, :b)"),
                params,
            )
            connection.execute(
                text("DELETE FROM intel.mcp_sources WHERE customer_id IN (:a, :b)"),
                params,
            )
            connection.execute(
                text(
                    "DELETE FROM governance.audit_events "
                    "WHERE customer_id IN (:a, :b) AND object_type IN "
                    "('feed_source', 'feed_item')"
                ),
                params,
            )
            for child, parent_col in (
                ("analysis.validation_outcomes", "hypothesis_revision_id"),
                ("analysis.observations", "hypothesis_revision_id"),
                ("analysis.hypothesis_evidence", "hypothesis_revision_id"),
            ):
                connection.execute(
                    text(
                        f"DELETE FROM {child} WHERE {parent_col} IN ("
                        "SELECT hr.id FROM analysis.hypothesis_revisions hr "
                        "JOIN analysis.hypotheses h ON h.id = hr.hypothesis_id "
                        "WHERE h.analysis_id IN ("
                        "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                        "SELECT id FROM intelligence.reports "
                        "WHERE source_key LIKE 'feed:v302-%') "
                        "OR a.match_revision_id IN ("
                        "SELECT mr.id FROM relevance.match_revisions mr "
                        "JOIN intelligence.reports r ON r.id = mr.report_id "
                        "WHERE r.source_key LIKE 'feed:v302-%')))"
                    )
                )
            connection.execute(
                text(
                    "UPDATE analysis.hypotheses SET current_revision_id = NULL "
                    "WHERE analysis_id IN ("
                    "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%') "
                    "OR a.match_revision_id IN ("
                    "SELECT mr.id FROM relevance.match_revisions mr "
                    "JOIN intelligence.reports r ON r.id = mr.report_id "
                    "WHERE r.source_key LIKE 'feed:v302-%'))"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM analysis.hypothesis_revisions WHERE hypothesis_id IN ("
                    "SELECT id FROM analysis.hypotheses WHERE analysis_id IN ("
                    "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%') "
                    "OR a.match_revision_id IN ("
                    "SELECT mr.id FROM relevance.match_revisions mr "
                    "JOIN intelligence.reports r ON r.id = mr.report_id "
                    "WHERE r.source_key LIKE 'feed:v302-%')))"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM analysis.hypotheses WHERE analysis_id IN ("
                    "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%') "
                    "OR a.match_revision_id IN ("
                    "SELECT mr.id FROM relevance.match_revisions mr "
                    "JOIN intelligence.reports r ON r.id = mr.report_id "
                    "WHERE r.source_key LIKE 'feed:v302-%'))"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM analysis.analysis_steps WHERE analysis_id IN ("
                    "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%') "
                    "OR a.match_revision_id IN ("
                    "SELECT mr.id FROM relevance.match_revisions mr "
                    "JOIN intelligence.reports r ON r.id = mr.report_id "
                    "WHERE r.source_key LIKE 'feed:v302-%'))"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM analysis.analyses WHERE id IN ("
                    "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%') "
                    "OR a.match_revision_id IN ("
                    "SELECT mr.id FROM relevance.match_revisions mr "
                    "JOIN intelligence.reports r ON r.id = mr.report_id "
                    "WHERE r.source_key LIKE 'feed:v302-%'))"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM relevance.match_reasons WHERE match_revision_id IN ("
                    "SELECT mr.id FROM relevance.match_revisions mr "
                    "JOIN intelligence.reports r ON r.id = mr.report_id "
                    "WHERE r.source_key LIKE 'feed:v302-%')"
                )
            )
            connection.execute(
                text(
                    "UPDATE relevance.matches SET current_revision_id = NULL, "
                    "effective_revision_id = NULL WHERE report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%')"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM relevance.match_revisions WHERE report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%')"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM relevance.matches WHERE report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%')"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM intelligence.source_refs WHERE report_revision_id IN ("
                    "SELECT rr.id FROM intelligence.report_revisions rr "
                    "JOIN intelligence.reports r ON r.id = rr.report_id "
                    "WHERE r.source_key LIKE 'feed:v302-%')"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM intelligence.report_revisions WHERE report_id IN ("
                    "SELECT id FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%')"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM intelligence.reports "
                    "WHERE source_key LIKE 'feed:v302-%'"
                )
            )
    finally:
        with engine.begin() as connection:
            _set_guards(connection, enable=True)


def _purge(engine: Engine, user_ids: Sequence[uuid.UUID]) -> None:
    _reset_work(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE user_id = ANY("
                "CAST(:users AS uuid[])) OR customer_id IN (:a, :b)"
            ),
            {"a": ORG_A, "b": ORG_B, "users": list(user_ids)},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles WHERE user_id = ANY("
                "CAST(:users AS uuid[]))"
            ),
            {"users": list(user_ids)},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = ANY(CAST(:users AS uuid[]))"),
            {"users": list(user_ids)},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )


def _create_user(
    connection: Any, key: str, role: str, customer: uuid.UUID
) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"v302-{key}-{uuid.uuid4().hex[:10]}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :display_name)"
        ),
        {"id": user_id, "email": email, "display_name": email},
    )
    connection.execute(
        text(
            "INSERT INTO identity.user_roles (user_id, role_name) "
            "VALUES (:id, :role)"
        ),
        {"id": user_id, "role": role},
    )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access "
            "(user_id, customer_id, access_level) VALUES (:id, :customer, 'read')"
        ),
        {"id": user_id, "customer": customer},
    )
    return user_id, email


def _seed_source(
    engine: Engine,
    *,
    org: uuid.UUID = ORG_A,
    enabled: bool = True,
    egress_enabled: bool = True,
    allowlist: Sequence[str] = (THREADLINQS_DESTINATION,),
    tool_allowlist: Sequence[str] = ("search_threats",),
    max_attempts: int = 1,
    timeout_ms: int = 5000,
    rate_per_minute: int = 6,
    max_concurrency: int = 1,
    url: str = SOURCE_URL,
) -> uuid.UUID:
    source_id = uuid.uuid4()
    feed_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intel.mcp_sources ("
                "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, "
                "status, egress_enabled, destination_allowlist, query_profile_ref, "
                "max_attempts, timeout_ms, rate_per_minute, max_concurrency) VALUES ("
                ":id, :customer, :scope, :url, 'token_header', :secret, :tools, "
                "'*/15 * * * *', :enabled, 'B', 'ACTIVE', :egress_enabled, "
                ":allowlist, 'v3/demo', :max_attempts, :timeout_ms, "
                ":rate_per_minute, :max_concurrency)"
            ),
            {
                "id": source_id,
                "customer": org,
                "scope": f"customer:{org}",
                "url": url,
                "secret": SECRET_REF,
                "tools": list(tool_allowlist),
                "enabled": enabled,
                "egress_enabled": egress_enabled,
                "allowlist": list(allowlist),
                "max_attempts": max_attempts,
                "timeout_ms": timeout_ms,
                "rate_per_minute": rate_per_minute,
                "max_concurrency": max_concurrency,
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
                "id": feed_id,
                "customer": org,
                "scope": f"customer:{org}",
                "source": source_id,
            },
        )
    return source_id


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    users: dict[str, tuple[uuid.UUID, str]] = {}
    try:
        _reset_work(migrator)
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'V3-02 tenant A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'V3-02 tenant B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar')"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
            users["analyst"] = _create_user(connection, "analyst", "ANALYST", ORG_A)
            users["reviewer"] = _create_user(connection, "reviewer", "REVIEWER", ORG_A)
            users["foreign"] = _create_user(connection, "foreign", "ANALYST", ORG_B)

        settings = build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
        app = create_app(settings)
        with TestClient(app) as client:
            yield {
                "app": app,
                "client": client,
                "migrator": migrator,
                "runtime": runtime,
                "users": users,
            }
    finally:
        _purge(migrator, [value[0] for value in users.values()])
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> Iterator[dict[str, Any]]:
    _reset_work(harness["migrator"])
    app = harness["app"]
    app.state.threadlinqs_live_enabled = True
    app.state.vault_secret_resolver = lambda _ref: SYNTHETIC_TOKEN
    app.state.egress_transport_factory = None
    if hasattr(app.state, "threadlinqs_feed_port"):
        delattr(app.state, "threadlinqs_feed_port")
    yield harness
    if hasattr(app.state, "threadlinqs_feed_port"):
        delattr(app.state, "threadlinqs_feed_port")
    app.state.egress_transport_factory = None


def _headers(harness: dict[str, Any], key: str = "analyst") -> dict[str, str]:
    return {"X-Dev-User": harness["users"][key][1]}


def _url(customer: uuid.UUID, source_id: uuid.UUID) -> str:
    return f"{BASE}/customers/{customer}/feed-sources/{source_id}/fetch-live"


def _post(
    harness: dict[str, Any],
    source_id: uuid.UUID,
    *,
    terms: Sequence[str] = ("phishing",),
    customer: uuid.UUID = ORG_A,
    key: str = "analyst",
    body: Mapping[str, Any] | None = None,
) -> Any:
    payload = dict(body) if body is not None else {"terms": list(terms)}
    return harness["client"].post(
        _url(customer, source_id),
        json=payload,
        headers=_headers(harness, key),
    )


def _audit_rows(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT id, status, tlp_decision, attempts, tool, query_digest, "
                "destination_host, bytes_out, bytes_in, failure_reason "
                "FROM intel.mcp_egress_audit WHERE customer_id = :customer "
                "ORDER BY created_at, id"
            ),
            {"customer": ORG_A},
        ).mappings()
        return [{str(k): v for k, v in row.items()} for row in rows]


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": ORG_A, "b": ORG_B},
            ).scalar_one()
        )


def _transport_factory(
    body: bytes, requests: list[Any] | None = None
) -> Callable[[EgressPolicy], LiveMcpTransport]:
    def opener(request: Any, timeout: float) -> _FakeResponse:
        if requests is not None:
            requests.append(request)
        return _FakeResponse(body)

    def factory(policy: EgressPolicy) -> LiveMcpTransport:
        return LiveMcpTransport(
            destination_url=policy.destination_url,
            auth_mode="token_header",
            auth_secret_ref=SECRET_REF,
            secret_resolver=lambda _ref: SYNTHETIC_TOKEN,
            opener=opener,
        )

    return factory


@db
def test_guard_without_factory_or_resolver_zero_audit_and_calls(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy()
    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        with pytest.raises(EgressDisabledError):
            live_fetch.fetch_source_live(
                session,
                _identity(),
                customer_id=ORG_A,
                source_id=source_id,
                terms=("phishing",),
                transport_factory=None,
                secret_resolver=None,
            )
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0
    assert _count(api["migrator"], "intel.feed_items") == 0


@db
def test_route_503_when_live_flag_is_off(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.threadlinqs_live_enabled = False
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_route_503_when_vault_resolver_is_missing(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.vault_secret_resolver = None
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_route_reviewer_only_is_403_with_zero_egress(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id, key="reviewer")
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_route_foreign_tenant_and_unknown_source_are_404(
    api: dict[str, Any],
) -> None:
    source_a = _seed_source(api["migrator"])
    source_b = _seed_source(api["migrator"], org=ORG_B)
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.egress_transport_factory = spy.factory
    foreign_tenant = _post(api, source_b, customer=ORG_B)
    foreign_source = _post(api, source_b, customer=ORG_A)
    unknown_source = _post(api, uuid.uuid4(), customer=ORG_A)
    foreign_analyst = api["client"].post(
        _url(ORG_A, source_a),
        json={"terms": ["phishing"]},
        headers=_headers(api, "foreign"),
    )
    assert foreign_tenant.status_code == 404
    assert foreign_source.status_code == 404
    assert unknown_source.status_code == 404
    assert foreign_analyst.status_code == 404
    assert source_a != source_b
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0
    assert spy.audit_rows(api["migrator"], ORG_B) == 0


@db
@pytest.mark.parametrize(
    "terms",
    [
        [],
        [""],
        ["free text from a customer"],
        ["198.51.100.10"],
        ["phishing", "contact@example.com"],
        _TERMS_33,
        ["x" * 513],
    ],
)
def test_route_invalid_terms_are_422_with_zero_egress(
    api: dict[str, Any], terms: list[str]
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id, body={"terms": terms})
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION"
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_route_rejects_malformed_bodies_with_422(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.egress_transport_factory = spy.factory
    missing = _post(api, source_id, body={})
    extra = _post(api, source_id, body={"terms": ["phishing"], "unknown": True})
    wrong_type = _post(api, source_id, body={"terms": "phishing"})
    assert missing.status_code == 422
    assert extra.status_code == 422
    assert wrong_type.status_code == 422
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_route_kill_switch_is_503_with_zero_egress(
    api: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.egress_transport_factory = spy.factory
    monkeypatch.setenv("EGRESS_KILL_SWITCH", "1")
    response = _post(api, source_id)
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
@pytest.mark.parametrize(
    "flags",
    [
        {"enabled": False},
        {"egress_enabled": False},
        {"allowlist": ()},
    ],
)
def test_route_disabled_source_flags_return_disabled_without_egress(
    api: dict[str, Any], flags: dict[str, Any]
) -> None:
    source_id = _seed_source(api["migrator"], **flags)
    spy = EgressSpy(response={"threats": [_row()]})
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sourceId"] == str(source_id)
    assert body["egressStatus"] == "DISABLED"
    assert body["auditId"] is None
    assert body["attempts"] == 0
    assert body["stored"] == 0
    assert body["duplicates"] == 0
    assert body["tlpRestricted"] == 0
    assert body["adapterError"] is False
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0
    assert _count(api["migrator"], "intel.feed_items") == 0


@db
def test_route_success_cycle_audits_ingests_and_links(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row("v302-live-1")]})
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    digest = canonical_query_digest(["phishing"])
    assert body["sourceId"] == str(source_id)
    assert body["egressStatus"] == "OK"
    assert body["auditId"] is not None
    assert body["tool"] == "search_threats"
    assert body["queryDigest"] == digest
    assert body["attempts"] == 1
    assert body["bytesOut"] > 0
    assert body["bytesIn"] > 0
    assert body["destinationHost"] == "intel.threadlinqs.com"
    assert body["failureReason"] is None
    assert body["stored"] == 1
    assert body["duplicates"] == 0
    assert body["tlpRestricted"] == 0
    assert body["adapterError"] is False
    assert (spy.connects, spy.calls, spy.closes) == (1, 1, 1)
    assert len(spy.payloads) == 1
    wire = spy.payloads[0]
    assert wire.name == "search_threats"
    assert wire.arguments.model_dump(exclude_none=True) == {"q": "phishing"}
    assert wire.model_dump(exclude_none=True) == {
        "name": "search_threats",
        "arguments": {"q": "phishing"},
    }
    assert spy.wire_keys() == {"name", "arguments", "q"}

    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    row = audit[0]
    assert str(row["id"]) == body["auditId"]
    assert row["status"] == "OK"
    assert row["attempts"] == 1
    assert row["tool"] == "search_threats"
    assert row["query_digest"] == digest
    assert row["destination_host"] == "intel.threadlinqs.com"
    assert row["tlp_decision"] == "UNKNOWN"
    assert row["failure_reason"] is None
    assert row["bytes_out"] == body["bytesOut"]
    assert row["bytes_in"] == body["bytesIn"]
    assert _count(api["migrator"], "intel.feed_items") == 1
    assert _count(api["migrator"], "intel.feed_report_link_events") == 1
    with api["migrator"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM intel.feed_report_link_events "
                    "WHERE customer_id = :customer AND status = 'LINKED'"
                ),
                {"customer": ORG_A},
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM intelligence.reports "
                    "WHERE source_key = 'feed:v302-live-1'"
                )
            ).scalar_one()
            == 1
        )

    audit_api = api["client"].get(
        f"{BASE}/customers/{ORG_A}/egress/audit", headers=_headers(api)
    )
    assert audit_api.status_code == 200
    listed = audit_api.json()
    assert len(listed) == 1
    assert listed[0]["id"] == body["auditId"]
    assert listed[0]["status"] == "OK"
    assert listed[0]["tool"] == "search_threats"
    assert listed[0]["queryDigest"] == digest
    assert listed[0]["destinationHost"] == "intel.threadlinqs.com"
    assert listed[0]["tlpDecision"] == "UNKNOWN"

    repeat = _post(api, source_id)
    assert repeat.status_code == 200, repeat.text
    second = repeat.json()
    assert second["egressStatus"] == "OK"
    assert second["stored"] == 0
    assert second["duplicates"] == 1
    assert second["attempts"] == 1
    assert (spy.connects, spy.calls, spy.closes) == (2, 2, 2)
    assert _count(api["migrator"], "intel.feed_items") == 1
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 2
    assert [row["status"] for row in audit] == ["OK", "OK"]


@db
def test_route_success_opens_no_real_socket(
    api: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row("v302-live-3")]})
    api["app"].state.egress_transport_factory = spy.factory

    class _RefuseSocket:
        def __init__(self, *_: object, **__: object) -> None:
            raise AssertionError("a real socket was opened by fetch-live")

    monkeypatch.setattr(socket, "socket", _RefuseSocket)
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    assert response.json()["stored"] == 1


@db
def test_route_transport_error_is_failed_with_audit(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(fail_calls=99)
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "FAILED"
    assert body["failureReason"] == "transport_error"
    assert body["attempts"] == 1
    assert body["stored"] == 0
    assert body["auditId"] is not None
    assert (spy.connects, spy.calls, spy.closes) == (1, 1, 1)
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "FAILED"
    assert audit[0]["failure_reason"] == "transport_error"
    assert audit[0]["attempts"] == 1
    assert _count(api["migrator"], "intel.feed_items") == 0
    assert _count(api["migrator"], "governance.audit_events") == 0


@db
def test_route_timeout_is_failed_with_audit(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=2)
    spy = EgressSpy(timeout_calls=2)
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "FAILED"
    assert body["failureReason"] == "timeout"
    assert body["attempts"] == 2
    assert body["stored"] == 0
    assert (spy.connects, spy.calls, spy.closes) == (2, 2, 1)
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "FAILED"
    assert audit[0]["failure_reason"] == "timeout"
    assert audit[0]["attempts"] == 2
    assert _count(api["migrator"], "intel.feed_items") == 0
    assert _count(api["migrator"], "governance.audit_events") == 0


@db
def test_route_oversized_response_fails_without_retry(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=3)
    spy = EgressSpy(response={"threats": ["x" * (MAX_RESPONSE_BYTES + 1)]})
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "FAILED"
    assert body["failureReason"] == "response_too_large"
    assert body["attempts"] == 1
    assert body["stored"] == 0
    assert body["duplicates"] == 0
    assert body["tlpRestricted"] == 0
    assert body["adapterError"] is False
    assert spy.calls == 1
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "FAILED"
    assert audit[0]["failure_reason"] == "response_too_large"
    assert audit[0]["attempts"] == 1
    assert _count(api["migrator"], "intel.feed_items") == 0
    assert _count(api["migrator"], "intel.feed_report_link_events") == 0
    assert _count(api["migrator"], "governance.audit_events") == 0


@db
def test_route_failed_oversize_with_valid_threat_row_does_not_ingest(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=1)
    spy = EgressSpy(
        response={
            "threats": [_row("v302-oversize-valid")],
            "padding": "x" * (MAX_RESPONSE_BYTES + 32),
        }
    )
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "FAILED"
    assert body["failureReason"] == "response_too_large"
    assert body["attempts"] == 1
    assert body["stored"] == 0
    assert body["duplicates"] == 0
    assert body["tlpRestricted"] == 0
    assert body["adapterError"] is False
    assert (spy.connects, spy.calls, spy.closes) == (1, 1, 1)
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "FAILED"
    assert audit[0]["failure_reason"] == "response_too_large"
    assert _count(api["migrator"], "intel.feed_items") == 0
    assert _count(api["migrator"], "intel.feed_report_link_events") == 0
    assert _count(api["migrator"], "governance.audit_events") == 0


@db
def test_route_failed_late_timeout_with_valid_threat_row_does_not_ingest(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=1, timeout_ms=100)
    spy = EgressSpy(
        call_delay=0.2,
        response={"threats": [_row("v302-timeout-late-valid")]},
    )
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "FAILED"
    assert body["failureReason"] == "timeout"
    assert body["attempts"] == 1
    assert body["stored"] == 0
    assert body["duplicates"] == 0
    assert body["tlpRestricted"] == 0
    assert body["adapterError"] is False
    assert (spy.connects, spy.calls, spy.closes) == (1, 1, 1)
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "FAILED"
    assert audit[0]["failure_reason"] == "timeout"
    assert _count(api["migrator"], "intel.feed_items") == 0
    assert _count(api["migrator"], "intel.feed_report_link_events") == 0
    assert _count(api["migrator"], "governance.audit_events") == 0


@db
def test_route_real_transport_oversize_with_valid_threat_row_does_not_ingest(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=1)
    raw = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": "1",
            "result": {
                "structuredContent": {
                    "threats": [_row("v302-real-oversize-valid")],
                    "counts": [1] * 9000,
                }
            },
        },
        separators=(",", ":"),
    ).encode("utf-8")
    assert 16384 < len(raw) <= MAX_RESPONSE_BYTES
    requests: list[Any] = []
    api["app"].state.egress_transport_factory = _transport_factory(raw, requests)
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "FAILED"
    assert body["failureReason"] == "response_too_large"
    assert body["attempts"] == 1
    assert body["stored"] == 0
    assert body["duplicates"] == 0
    assert body["tlpRestricted"] == 0
    assert body["adapterError"] is False
    assert len(requests) == 1
    posted = json.loads(bytes(requests[0].data).decode("utf-8"))
    assert posted["params"] == {
        "name": "search_threats",
        "arguments": {"q": "phishing"},
    }
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "FAILED"
    assert audit[0]["failure_reason"] == "response_too_large"
    assert _count(api["migrator"], "intel.feed_items") == 0
    assert _count(api["migrator"], "intel.feed_report_link_events") == 0
    assert _count(api["migrator"], "governance.audit_events") == 0


@db
@pytest.mark.parametrize(
    "response_body",
    [
        b"not-json",
        b'{"jsonrpc":"2.0","id":"1","error":{"code":-32001,"message":"no"}}',
        b'{"jsonrpc":"2.0","id":"1","result":{"isError":true}}',
    ],
)
def test_route_transport_error_json_is_error_and_broken_json_are_failed(
    api: dict[str, Any], response_body: bytes
) -> None:
    source_id = _seed_source(api["migrator"])
    requests: list[Any] = []
    api["app"].state.egress_transport_factory = _transport_factory(
        response_body, requests
    )
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "FAILED"
    assert body["failureReason"] == "transport_error"
    assert body["stored"] == 0
    assert len(requests) == 1
    posted = json.loads(bytes(requests[0].data).decode("utf-8"))
    assert posted["params"] == {
        "name": "search_threats",
        "arguments": {"q": "phishing"},
    }
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "FAILED"
    assert audit[0]["failure_reason"] == "transport_error"


@db
@pytest.mark.parametrize(
    "spy_response",
    [
        {"status": "ok"},
        {"threats": "not-a-list"},
    ],
)
def test_route_adapter_error_commits_ok_audit_and_returns_200(
    api: dict[str, Any], spy_response: dict[str, Any]
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response=spy_response)
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "OK"
    assert body["adapterError"] is True
    assert body["stored"] == 0
    assert body["duplicates"] == 0
    assert body["attempts"] == 1
    assert body["auditId"] is not None
    assert (spy.connects, spy.calls, spy.closes) == (1, 1, 1)
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 1
    assert str(audit[0]["id"]) == body["auditId"]
    assert audit[0]["status"] == "OK"
    assert audit[0]["tlp_decision"] == "UNKNOWN"
    assert _count(api["migrator"], "intel.feed_items") == 0
    listed = api["client"].get(
        f"{BASE}/customers/{ORG_A}/egress/audit", headers=_headers(api)
    )
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [body["auditId"]]


@db
def test_route_success_ignores_a_poisoned_mock_feed_port(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"threats": [_row("v302-live-4")]})
    api["app"].state.egress_transport_factory = spy.factory

    class _PoisonFeedPort:
        def __init__(self) -> None:
            self.calls = 0

        def list_since(self, cursor: str | None, limit: int) -> Any:
            self.calls += 1
            raise AssertionError("the mock feed port was called by fetch-live")

        def get_item(self, external_id: str) -> Any:
            self.calls += 1
            raise AssertionError("the mock feed port was called by fetch-live")

    poison = _PoisonFeedPort()
    api["app"].state.threadlinqs_feed_port = poison
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "OK"
    assert body["adapterError"] is False
    assert body["stored"] == 1
    assert body["tool"] == "search_threats"
    assert poison.calls == 0
    assert spy.calls == 1


@db
@pytest.mark.parametrize("restricted_tlp", ["RED", "AMBER+STRICT"])
def test_route_tlp_restricted_is_not_stored_and_audited_rejected(
    api: dict[str, Any], restricted_tlp: str
) -> None:
    source_id = _seed_source(api["migrator"])
    restricted = _row("v302-live-restricted", tlp=restricted_tlp)
    allowed = _row("v302-live-allowed", tlp="CLEAR")
    spy = EgressSpy(response={"threats": [restricted, allowed]})
    api["app"].state.egress_transport_factory = spy.factory
    response = _post(api, source_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressStatus"] == "OK"
    assert body["stored"] == 1
    assert body["duplicates"] == 0
    assert body["tlpRestricted"] == 1
    assert body["adapterError"] is False
    assert _count(api["migrator"], "intel.feed_items") == 1
    with api["migrator"].connect() as connection:
        stored = connection.execute(
            text(
                "SELECT external_id FROM intel.feed_items "
                "WHERE customer_id = :customer"
            ),
            {"customer": ORG_A},
        ).scalars().all()
    assert list(stored) == ["v302-live-allowed"]
    audit = _audit_rows(api["migrator"])
    assert len(audit) == 2
    rejected = [row for row in audit if row["tlp_decision"] == "REJECTED"]
    unknown = [row for row in audit if row["tlp_decision"] == "UNKNOWN"]
    assert len(rejected) == 1
    assert len(unknown) == 1
    assert rejected[0]["failure_reason"] == "tlp_restricted"
    assert rejected[0]["status"] == "OK"
    assert unknown[0]["status"] == "OK"
    assert unknown[0]["failure_reason"] is None


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE", " On "])
def test_create_app_enables_live_flag_from_env(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("THREADLINQS_LIVE_ENABLED", value)
    app = create_app(build_settings())
    assert app.state.threadlinqs_live_enabled is True
    assert not hasattr(app.state, "threadlinqs_feed_port")


@pytest.mark.parametrize("value", [None, "", "0", "false", "no", "off"])
def test_create_app_live_flag_defaults_off(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("THREADLINQS_LIVE_ENABLED", raising=False)
    else:
        monkeypatch.setenv("THREADLINQS_LIVE_ENABLED", value)
    app = create_app(build_settings())
    assert app.state.threadlinqs_live_enabled is False
    assert not hasattr(app.state, "threadlinqs_feed_port")


def test_create_app_without_vault_settings_has_no_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "VAULT_ADDR",
        "VAULT_TOKEN",
        "VAULT_HOST_ALLOWLIST",
        "VAULT_KV_MOUNTS",
        "VAULT_TIMEOUT_MS",
        "VAULT_MAX_ATTEMPTS",
    ):
        monkeypatch.delenv(name, raising=False)
    app = create_app(build_settings())
    assert app.state.vault_secret_resolver is None
    assert app.state.vault_writer is None
    assert not hasattr(app.state, "threadlinqs_feed_port")


def test_create_app_wires_vault_secret_resolver_when_vault_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VAULT_ADDR", "https://vault.example.test")
    monkeypatch.setenv("VAULT_TOKEN", "synthetic-vault-token")
    monkeypatch.setenv("VAULT_HOST_ALLOWLIST", "vault.example.test")
    monkeypatch.setenv("VAULT_KV_MOUNTS", "cyberjab")
    app = create_app(build_settings())
    assert isinstance(app.state.vault_secret_resolver, VaultSecretResolver)
    assert not hasattr(app.state, "threadlinqs_feed_port")
    assert "synthetic-vault-token" not in repr(app.state.vault_secret_resolver)
