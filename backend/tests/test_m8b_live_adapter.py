"""M8-B: the live Threadlinqs adapter, one gated call and idempotent ingest.

Pure tests need no database. Storage, scope, idempotency, TLP and the egress spy
run against the real test database at the current Alembic head and skip when the
test database URLs are unset. Every cycle uses the read-only ``EgressSpy``: no
socket is opened and no live call is made.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError
from app.integrations.mcp_source.egress_policy import (
    THREADLINQS_DESTINATION,
    EgressDisabledError,
    EgressPolicy,
    EgressQueryWire,
)
from app.integrations.mcp_source.live_adapter import (
    CapturingTransport,
    LiveMcpSourcePort,
    LiveMcpTransport,
)
from app.integrations.mcp_source.port import (
    McpAdapterUnavailableError,
    McpSourceConfig,
    McpSourceError,
    McpToolNotAllowedError,
)
from app.integrations.threadlinqs_feed_port.live_adapter import (
    LiveFeedItemRef,
    LiveThreadlinqsFeedPort,
)
from app.integrations.threadlinqs_feed_port.port import (
    FeedAdapterUnavailableError,
    FeedItemRaw,
)
from app.modules.intel import feed_ingestion, live_fetch
from app.modules.intel.egress_policy import RuntimeLimits
from tests.m8_egress_spy import EgressSpy

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "organizations"
BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")


def _head_revision() -> str:
    """Read the head from Alembic so C/D/E migrations never stale this test."""
    config = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("path_separator", "os")
    head = ScriptDirectory.from_config(config).get_current_head()
    if head is None:
        raise RuntimeError("alembic has no head revision")
    return str(head)


HEAD_REVISION = _head_revision()

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000008b0a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000008b0b1")
SOURCE_URL = "https://intel.threadlinqs.com/mcp"
SECRET_REF = "vault://m8b/synthetic/egress"

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _pages() -> list[dict[str, Any]]:
    path = FIXTURES / "m8b_synthetic_live_pages.ndjson"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _config(
    *,
    enabled: bool = True,
    allowlist: Sequence[str] = ("search_reports", "get_report"),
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


def _policy(*, terms: Sequence[str] = ("phishing",)) -> EgressPolicy:
    policy = EgressPolicy(
        enabled=True,
        egress_enabled=True,
        destination_allowlist=(THREADLINQS_DESTINATION,),
        query_profile_ref="m8b/synthetic/query-profile",
        tool="search_reports",
        max_attempts=1,
        timeout_ms=5000,
        rate_per_minute=6,
        max_concurrency=1,
        destination_url=SOURCE_URL,
    )
    return policy


def _wire(terms: Sequence[str] = ("phishing",)) -> EgressQueryWire:
    return _policy().authorize(terms)


# --- live transport: exactly one tools/call, no client fields ---------------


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


def test_live_transport_sends_exactly_one_tools_call_with_one_query_key() -> None:
    captured: list[Any] = []

    def opener(request: Any, timeout: float) -> _FakeResponse:
        captured.append(request)
        return _FakeResponse(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": "server-echo",
                    "result": {
                        "structuredContent": {
                            "items": [
                                {
                                    "external_id": "m8b-live-1",
                                    "published_at": "2026-12-05T09:00:00Z",
                                    "payload": {"title": "synthetic"},
                                }
                            ]
                        }
                    },
                }
            ).encode("utf-8")
        )

    transport = LiveMcpTransport(
        destination_url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        secret_resolver=lambda _ref: "synthetic-token-value",
        opener=opener,
    )
    wire = _wire(("phishing", "ipv4"))
    transport.connect(1000)
    response = transport.call_tool(wire, 1000)
    transport.close()
    assert len(captured) == 1
    request = captured[0]
    body = json.loads(bytes(request.data).decode("utf-8"))
    assert set(body) == {"jsonrpc", "id", "method", "params"}
    assert body["jsonrpc"] == "2.0"
    assert body["method"] == "tools/call"
    assert set(body["params"]) == {"name", "arguments"}
    assert body["params"]["name"] == "search_reports"
    assert set(body["params"]["arguments"]) == {"query"}
    assert body["params"]["arguments"]["query"] == "ipv4 phishing"
    assert uuid.UUID(body["id"])
    serialized = json.dumps(body, sort_keys=True)
    assert "customer" not in serialized
    assert str(ORG_A) not in serialized
    assert "synthetic-token-value" not in serialized
    assert request.get_header("Authorization") == "Bearer synthetic-token-value"
    assert response["items"][0]["external_id"] == "m8b-live-1"


def test_live_transport_decodes_an_sse_answer() -> None:
    body = (
        b'event: message\ndata: {"jsonrpc":"2.0","id":"1","result":'
        b'{"structuredContent":{"items":[]}}}\n\n'
    )
    transport = LiveMcpTransport(
        destination_url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        secret_resolver=lambda _ref: "synthetic-token-value",
        opener=lambda _request, _timeout: _FakeResponse(body),
    )
    transport.connect(1000)
    assert transport.call_tool(_wire(), 1000) == {"items": []}


def test_live_transport_without_a_vault_resolver_stays_inert() -> None:
    transport = LiveMcpTransport(
        destination_url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
    )
    with pytest.raises(McpAdapterUnavailableError):
        transport.connect(1000)
    with pytest.raises(McpAdapterUnavailableError):
        transport.call_tool(_wire(), 1000)
    transport.close()


def test_live_transport_clears_the_token_on_close() -> None:
    transport = LiveMcpTransport(
        destination_url=SOURCE_URL,
        auth_mode="token_header",
        auth_secret_ref=SECRET_REF,
        secret_resolver=lambda _ref: "synthetic-token-value",
        opener=lambda _request, _timeout: _FakeResponse(b"{}", status=500),
    )
    transport.connect(1000)
    transport.close()
    with pytest.raises(McpAdapterUnavailableError):
        transport.call_tool(_wire(), 1000)


# --- live ports: allowlist, one runner call, page shape ---------------------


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


def test_live_mcp_port_refuses_client_arguments_and_foreign_tools() -> None:
    calls: list[bool] = []
    config = _config()

    def runner() -> Mapping[str, object]:
        calls.append(True)
        return {"items": []}

    port = LiveMcpSourcePort(config, tool="search_reports", runner=runner)
    assert port.list_tools(config) == ("search_reports",)
    assert port.call_tool(config, "search_reports", {}) == {"items": []}
    with pytest.raises(McpSourceError):
        port.call_tool(config, "search_reports", {"customer_id": str(ORG_A)})
    with pytest.raises(McpSourceError):
        port.call_tool(config, "search_reports", {"cursor": "next", "limit": 10})
    with pytest.raises(McpToolNotAllowedError):
        port.call_tool(config, "get_report", {})
    assert calls == [True]


def test_live_feed_port_normalizes_and_caps_the_page() -> None:
    rows = _pages()
    mcp = _FakeMcp({"items": rows, "next_cursor": "cursor-1"})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_reports")
    page = feed.list_since(None, 2)
    assert len(page.items) == 2
    assert page.next_cursor == "cursor-1"
    assert all(isinstance(item, FeedItemRaw) for item in page.items)
    assert mcp.calls == [("search_reports", {})]
    assert feed.calls == [(None, 2)]


def test_live_feed_port_refuses_a_payload_without_a_report_object() -> None:
    mcp = _FakeMcp({"items": [{"external_id": "m8b-live-1"}]})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_reports")
    page = feed.list_since(None, 10)
    assert page.items == ()
    assert feed.skipped == 1


def test_live_feed_port_skips_malformed_items_with_a_counter() -> None:
    valid = _pages()[0]
    too_long = dict(valid, external_id="x" * 301)
    bad_date = dict(valid, published_at="not-a-date")
    no_payload = {"external_id": "m8b-live-2", "published_at": "2026-12-05T10:15:00Z"}
    mcp = _FakeMcp({"items": [valid, too_long, bad_date, no_payload, 42]})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_reports")
    page = feed.list_since(None, 10)
    assert len(page.items) == 1
    assert page.items[0].external_id == "m8b-live-1"
    assert feed.skipped == 4
    assert mcp.calls == [("search_reports", {})]


def test_live_feed_port_refuses_a_result_without_a_report_array() -> None:
    mcp = _FakeMcp({"status": "ok"})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_reports")
    with pytest.raises(FeedAdapterUnavailableError):
        feed.list_since(None, 10)


def test_live_feed_port_limit_counts_only_valid_items() -> None:
    rows = _pages()
    bad = dict(rows[0], published_at="2026-13-40")
    mcp = _FakeMcp({"items": [bad, rows[0], rows[1]]})
    feed = LiveThreadlinqsFeedPort(mcp, _config(), tool="search_reports")
    page = feed.list_since(None, 2)
    assert [item.external_id for item in page.items] == [
        "m8b-live-1",
        "m8b-live-2",
    ]
    assert feed.skipped == 1


def test_live_feed_item_ref_matches_the_m7_shape() -> None:
    ref = LiveFeedItemRef(
        digest="a" * 64,
        external_id="m8b-live-1",
        source_id="synthetic",
        published_at="2026-12-05T09:00:00Z",
    )
    assert (ref.digest, ref.external_id, ref.source_id) == (
        "a" * 64,
        "m8b-live-1",
        "synthetic",
    )
    assert ref.published_at == "2026-12-05T09:00:00Z"


def test_capturing_transport_records_only_successful_responses() -> None:
    sink: list[Mapping[str, object]] = []

    class _Failing:
        def connect(self, timeout_ms: int) -> None:
            return None

        def call_tool(
            self, wire: EgressQueryWire, timeout_ms: int
        ) -> Mapping[str, object]:
            raise RuntimeError("synthetic transport failure")

        def close(self) -> None:
            return None

    wrapper = CapturingTransport(_Failing(), sink)
    with pytest.raises(RuntimeError):
        wrapper.call_tool(_wire(), 1000)
    assert sink == []


# --- database harness -------------------------------------------------------


def _alembic(*arguments: str) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _ensure_head(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == HEAD_REVISION


def _create_user(connection: Any, key: str) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"m8b-{key}-{uuid.uuid4().hex[:10]}@test.local"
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
            "VALUES (:id, 'ANALYST')"
        ),
        {"id": user_id},
    )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access "
            "(user_id, customer_id, access_level) VALUES (:id, :customer, 'read')"
        ),
        {"id": user_id, "customer": ORG_A},
    )
    return user_id, email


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


@contextmanager
def _guards_disabled(engine: Engine) -> Iterator[Connection]:
    """Disable write guards for one transaction, then restore them.

    The restore runs in a new transaction: ``ENABLE TRIGGER`` is refused
    while FK trigger events from the deletes are still pending.
    """
    try:
        with engine.begin() as connection:
            _set_guards(connection, enable=False)
            yield connection
    finally:
        with engine.begin() as connection:
            _set_guards(connection, enable=True)


def _reset_work(engine: Engine) -> None:
    with _guards_disabled(engine) as connection:
        connection.execute(
            text("DELETE FROM intel.mcp_egress_audit WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text(
                "DELETE FROM intel.feed_report_link_events "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM intel.feed_items WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM intel.feed_sources WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM intel.mcp_sources WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events "
                "WHERE customer_id IN (:a, :b) AND object_type IN "
                "('feed_source', 'feed_item')"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        # The live adapter commits one immutable revision per external_id to
        # intelligence.*. The report key is "feed:<external_id>", so every M8-B
        # test row is in the "feed:m8b-%" namespace; delete it, and nothing else,
        # children before parents, while the immutability triggers are off.
        #
        # A full suite can recompute relevance after M8-B has run, which leaves
        # relevance.matches/match_revisions/match_reasons and analysis rows for
        # those synthetic reports. Those are the blocking FK children of
        # intelligence.report_revisions; they must go first.
        connection.execute(
            text(
                "DELETE FROM analysis.validation_outcomes "
                "WHERE hypothesis_revision_id IN ("
                "SELECT hr.id FROM analysis.hypothesis_revisions hr "
                "JOIN analysis.hypotheses h ON h.id = hr.hypothesis_id "
                "WHERE h.analysis_id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%')))"
            )
        )
        connection.execute(
            text(
                "DELETE FROM analysis.observations WHERE hypothesis_revision_id IN ("
                "SELECT hr.id FROM analysis.hypothesis_revisions hr "
                "JOIN analysis.hypotheses h ON h.id = hr.hypothesis_id "
                "WHERE h.analysis_id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%')))"
            )
        )
        connection.execute(
            text(
                "DELETE FROM analysis.hypothesis_evidence "
                "WHERE hypothesis_revision_id IN ("
                "SELECT hr.id FROM analysis.hypothesis_revisions hr "
                "JOIN analysis.hypotheses h ON h.id = hr.hypothesis_id "
                "WHERE h.analysis_id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%')))"
            )
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = NULL "
                "WHERE analysis_id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%'))"
            )
        )
        connection.execute(
            text(
                "DELETE FROM analysis.hypothesis_revisions WHERE hypothesis_id IN ("
                "SELECT id FROM analysis.hypotheses WHERE analysis_id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%')))"
            )
        )
        connection.execute(
            text(
                "DELETE FROM analysis.hypotheses WHERE analysis_id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%'))"
            )
        )
        connection.execute(
            text(
                "DELETE FROM analysis.analysis_steps WHERE analysis_id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%'))"
            )
        )
        connection.execute(
            text(
                "DELETE FROM analysis.analyses WHERE id IN ("
                "SELECT a.id FROM analysis.analyses a WHERE a.report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m8b-%') "
                "OR a.match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%'))"
            )
        )
        connection.execute(
            text(
                "DELETE FROM relevance.match_reasons WHERE match_revision_id IN ("
                "SELECT mr.id FROM relevance.match_revisions mr "
                "JOIN intelligence.reports r ON r.id = mr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%')"
            )
        )
        # relevance.matches points at match_revisions twice; null those pointers
        # before the revisions go, or the parent delete is refused.
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = NULL, "
                "effective_revision_id = NULL WHERE report_id IN ("
                "SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:m8b-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM relevance.match_revisions WHERE report_id IN ("
                "SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:m8b-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM relevance.matches WHERE report_id IN ("
                "SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:m8b-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.source_refs WHERE report_revision_id IN ("
                "SELECT rr.id FROM intelligence.report_revisions rr "
                "JOIN intelligence.reports r ON r.id = rr.report_id "
                "WHERE r.source_key LIKE 'feed:m8b-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN ("
                "SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:m8b-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:m8b-%'"
            )
        )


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


def _seed_source(
    engine: Engine,
    *,
    enabled: bool = True,
    egress_enabled: bool = True,
    allowlist: Sequence[str] = (THREADLINQS_DESTINATION,),
    tool_allowlist: Sequence[str] = ("search_reports",),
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
                ":allowlist, 'm8b/synthetic/query-profile', :max_attempts, "
                ":timeout_ms, :rate_per_minute, :max_concurrency)"
            ),
            {
                "id": source_id,
                "customer": ORG_A,
                "scope": f"customer:{ORG_A}",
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
                "customer": ORG_A,
                "scope": f"customer:{ORG_A}",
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
        _ensure_head(migrator)
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'M8-B tenant A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'M8-B tenant B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar')"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
            users["analyst"] = _create_user(connection, "analyst")
        yield {"migrator": migrator, "runtime": runtime, "users": users}
    finally:
        _purge(migrator, [item[0] for item in users.values()])
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    _reset_work(harness["migrator"])
    return harness


def _identity(harness: dict[str, Any]) -> Identity:
    user_id, email = harness["users"]["analyst"]
    return Identity(
        user_id=user_id,
        email=email,
        display_name=email,
        roles=("ANALYST",),
        customer_ids=(ORG_A,),
    )


def _fetch(
    harness: dict[str, Any],
    source_id: uuid.UUID,
    spy: EgressSpy,
    terms: Sequence[str] = ("phishing",),
    *,
    runtime: RuntimeLimits | None = None,
    kill_switch: bool = False,
) -> live_fetch.LiveFetchResult:
    with Session(harness["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        result = live_fetch.fetch_source_live(
            session,
            _identity(harness),
            customer_id=ORG_A,
            source_id=source_id,
            terms=terms,
            transport_factory=spy.factory,
            kill_switch=kill_switch,
            runtime=runtime,
        )
        session.commit()
    return result


def _audit(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT status, tlp_decision, attempts, query_digest, "
                "failure_reason FROM intel.mcp_egress_audit "
                "WHERE customer_id = :customer ORDER BY created_at, id"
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


# --- database: flags, one call, idempotency, TLP, robustness ---------------


@db
def test_migration_head_is_the_current_chain(api: dict[str, Any]) -> None:
    assert _version(api["migrator"]) == HEAD_REVISION


@db
def test_egress_disabled_makes_zero_connects_calls_and_audit(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], egress_enabled=False)
    spy = EgressSpy()
    result = _fetch(api, source_id, spy)
    assert result.outcome is None
    assert result.stored == 0
    assert (spy.connects, spy.calls, spy.closes) == (0, 0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0
    assert _count(api["migrator"], "intel.feed_items") == 0


@db
def test_source_disabled_makes_zero_egress(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], enabled=False)
    spy = EgressSpy()
    assert _fetch(api, source_id, spy).outcome is None
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_empty_allowlist_makes_zero_egress(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], allowlist=())
    spy = EgressSpy()
    assert _fetch(api, source_id, spy).outcome is None
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_enabled_cycle_makes_exactly_one_call_with_one_query_key(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"items": _pages()[:2]})
    result = _fetch(api, source_id, spy, terms=("phishing", "ipv4"))
    assert result.outcome is not None
    assert result.outcome.status == "OK"
    assert result.outcome.attempts == 1
    assert result.stored == 2
    assert result.duplicates == 0
    assert result.rejectedTlp == 0
    assert (spy.connects, spy.calls, spy.closes) == (1, 1, 1)
    assert len(spy.payloads) == 1
    payload = spy.payloads[0].model_dump()
    assert set(payload) == {"name", "arguments"}
    assert payload["name"] in ("search_reports",)
    assert set(payload["arguments"]) == {"query"}
    assert payload["arguments"]["query"] == "ipv4 phishing"
    assert "customer" not in json.dumps(payload)
    assert str(ORG_A) not in json.dumps(payload)
    assert spy.wire_keys() <= {"name", "arguments", "query"}
    assert _count(api["migrator"], "intel.feed_items") == 2
    audit = _audit(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["status"] == "OK"
    assert audit[0]["attempts"] == 1


@db
def test_malformed_live_items_are_skipped_before_ingest(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    valid = _pages()[0]
    response = {
        "items": [
            valid,
            dict(valid, external_id="x" * 301),
            dict(valid, published_at="not-a-date"),
        ]
    }
    first = _fetch(api, source_id, EgressSpy(response=response))
    second = _fetch(api, source_id, EgressSpy(response=response))
    assert first.outcome is not None
    assert first.outcome.status == "OK"
    assert (first.stored, first.duplicates) == (1, 0)
    assert (second.stored, second.duplicates) == (0, 1)
    assert _count(api["migrator"], "intel.feed_items") == 1


@db
def test_fetch_writes_link_events_that_the_purge_cleans(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    _fetch(api, source_id, EgressSpy(response={"items": _pages()[:2]}))
    assert _count(api["migrator"], "intel.feed_report_link_events") == 2


@db
def test_second_fetch_is_idempotent(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    response = {"items": _pages()[:2]}
    first = _fetch(api, source_id, EgressSpy(response=response))
    second = _fetch(api, source_id, EgressSpy(response=response))
    assert (first.stored, first.duplicates) == (2, 0)
    assert (second.stored, second.duplicates) == (0, 2)
    assert _count(api["migrator"], "intel.feed_items") == 2
    assert len(_audit(api["migrator"])) == 2


@db
def test_permuted_payload_keeps_the_feed_digest(api: dict[str, Any]) -> None:
    raw = _pages()[0]
    permuted = dict(raw)
    permuted["payload"] = dict(reversed(list(raw["payload"].items())))
    original = FeedItemRaw(
        external_id=str(raw["external_id"]),
        source_id="synthetic",
        published_at=str(raw["published_at"]),
        payload=dict(raw["payload"]),
    )
    reordered = FeedItemRaw(
        external_id=str(permuted["external_id"]),
        source_id="synthetic",
        published_at=str(permuted["published_at"]),
        payload=dict(permuted["payload"]),
    )
    assert feed_ingestion.feed_content_digest(original) == (
        feed_ingestion.feed_content_digest(reordered)
    )


@db
def test_retry_is_bounded_and_reuses_the_query(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=3)
    spy = EgressSpy(fail_calls=1, response={"items": _pages()[:1]})
    result = _fetch(api, source_id, spy)
    assert result.outcome is not None
    assert result.outcome.status == "OK"
    assert result.outcome.attempts == 2
    assert spy.calls == 2
    assert len({wire.arguments.query for wire in spy.payloads}) == 1
    assert len({wire.model_dump_json() for wire in spy.payloads}) == 1
    assert spy.closes == 1
    assert result.stored == 1
    assert len(_audit(api["migrator"])) == 1


@db
def test_retry_exhaustion_lands_on_max_attempts_and_closes(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=2)
    spy = EgressSpy(fail_calls=99)
    result = _fetch(api, source_id, spy)
    assert result.outcome is not None
    assert result.outcome.status == "FAILED"
    assert result.outcome.failureReason == "transport_error"
    assert result.outcome.attempts == 2
    assert (spy.calls, spy.closes) == (2, 1)
    assert result.stored == 0
    audit = _audit(api["migrator"])
    assert len(audit) == 1
    assert audit[0]["failure_reason"] == "transport_error"


@db
def test_timeout_is_failed_with_reason(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=2)
    spy = EgressSpy(timeout_calls=2)
    result = _fetch(api, source_id, spy)
    assert result.outcome is not None
    assert result.outcome.status == "FAILED"
    assert result.outcome.failureReason == "timeout"
    assert result.outcome.attempts == 2
    assert (spy.connects, spy.calls, spy.closes) == (2, 2, 1)
    assert result.stored == 0
    assert _audit(api["migrator"])[0]["failure_reason"] == "timeout"


@db
def test_oversized_response_fails_without_retry(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=3)
    spy = EgressSpy(response={"items": ["x" * (64 * 1024 + 1)]})
    result = _fetch(api, source_id, spy)
    assert result.outcome is not None
    assert result.outcome.status == "FAILED"
    assert result.outcome.failureReason == "response_too_large"
    assert result.outcome.attempts == 1
    assert spy.calls == 1
    assert result.stored == 0


@db
def test_tlp_restricted_is_never_stored_and_audited_rejected(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy(response={"items": _pages()[2:]})
    result = _fetch(api, source_id, spy)
    assert result.outcome is not None
    assert result.outcome.status == "OK"
    assert result.stored == 0
    assert result.rejectedTlp == 2
    assert _count(api["migrator"], "intel.feed_items") == 0
    audit = _audit(api["migrator"])
    rejected = [row for row in audit if row["tlp_decision"] == "REJECTED"]
    assert len(rejected) == 1
    assert rejected[0]["failure_reason"] == "tlp_restricted"


@db
def test_foreign_scope_is_404_and_makes_zero_egress(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy()
    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        with pytest.raises(NotFoundError):
            live_fetch.fetch_source_live(
                session,
                _identity(api),
                customer_id=ORG_B,
                source_id=source_id,
                terms=("phishing",),
                transport_factory=spy.factory,
            )
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_kill_switch_is_egress_disabled_before_the_transport(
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
                _identity(api),
                customer_id=ORG_A,
                source_id=source_id,
                terms=("phishing",),
                transport_factory=spy.factory,
                kill_switch=True,
            )
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


def test_environment_kill_switch_is_honoured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EGRESS_KILL_SWITCH", "true")
    assert live_fetch.kill_switch_active()


@db
def test_verification_opens_no_real_socket(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    original_socket = socket.socket

    class RefuseSocket:
        def __init__(self, *_: object, **__: object) -> None:
            raise AssertionError("a real socket was opened by the live adapter")

    socket.socket = RefuseSocket  # type: ignore[assignment]
    try:
        result = _fetch(api, source_id, EgressSpy(response={"items": _pages()[:1]}))
    finally:
        socket.socket = original_socket
    assert result.stored == 1


@db
def test_the_token_never_reaches_logs_or_the_result(
    api: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    source_id = _seed_source(api["migrator"])
    with caplog.at_level(logging.DEBUG):
        result = _fetch(
            api, source_id, EgressSpy(response={"items": _pages()[:1]})
        )
    assert "vault://" not in caplog.text
    assert "synthetic-token" not in caplog.text
    assert "vault://" not in repr(result)


@db
def test_concurrency_is_serialized_to_one(api: dict[str, Any]) -> None:
    source_id = _seed_source(
        api["migrator"], rate_per_minute=600, max_concurrency=1
    )
    runtime = RuntimeLimits()
    spy = EgressSpy(call_delay=0.1, response={"items": _pages()[:1]})
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []
    results: list[live_fetch.LiveFetchResult] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            results.append(_fetch(api, source_id, spy, runtime=runtime))
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert not errors, errors
    assert len(results) == 2
    assert spy.calls == 2
    assert spy.max_active_calls == 1
    assert spy.closes == 2
    assert len(_audit(api["migrator"])) == 2


@db
def test_reset_work_deletes_analysis_children_before_the_parent() -> None:
    """E6 P2: an analysis tree for a feed:m8b report must not block cleanup."""
    assert MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    ids = {
        "report": uuid.uuid4(),
        "revision": uuid.uuid4(),
        "analysis": uuid.uuid4(),
        "step": uuid.uuid4(),
        "hypothesis": uuid.uuid4(),
        "hypothesis_revision": uuid.uuid4(),
        "evidence": uuid.uuid4(),
        "observation": uuid.uuid4(),
        "outcome": uuid.uuid4(),
    }
    try:
        _reset_work(migrator)
        with migrator.begin() as connection:
            refs = connection.execute(
                text(
                    "SELECT (SELECT id FROM customers.organizations LIMIT 1), "
                    "(SELECT id FROM identity.users LIMIT 1), "
                    "(SELECT id FROM relevance.match_revisions LIMIT 1), "
                    "(SELECT id FROM customers.profile_revisions LIMIT 1)"
                )
            ).one()
            org, user, match_revision, profile_revision = refs
            connection.execute(
                text(
                    "INSERT INTO intelligence.reports (id, source_key) "
                    "VALUES (:id, :source_key)"
                ),
                {"id": ids["report"], "source_key": f"feed:m8b-analysis-{ids['report']}"},
            )
            connection.execute(
                text(
                    "INSERT INTO intelligence.report_revisions (id, report_id, "
                    "revision_no, title, summary, affected_platforms, applicability, "
                    "sectors, geography, content_digest) VALUES "
                    "(:id, :report, 1, 'Synthetic analysis', 'Synthetic only.', "
                    "ARRAY['synthetic'], 'exhaustive', ARRAY['aviation'], "
                    "ARRAY['Kazakhstan'], :digest)"
                ),
                {"id": ids["revision"], "report": ids["report"], "digest": "e" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.analyses (id, customer_id, report_id, "
                    "match_revision_id, profile_revision_id, title, created_by) "
                    "VALUES (:id, :customer, :report, :match, :profile, "
                    "'Synthetic analysis', :author)"
                ),
                {
                    "id": ids["analysis"],
                    "customer": org,
                    "report": ids["report"],
                    "match": match_revision,
                    "profile": profile_revision,
                    "author": user,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.analysis_steps "
                    "(id, analysis_id, step_no, title) "
                    "VALUES (:id, :analysis, 1, 'Synthetic step')"
                ),
                {"id": ids["step"], "analysis": ids["analysis"]},
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.hypotheses "
                    "(id, analysis_id, customer_id, author_id, status) "
                    "VALUES (:id, :analysis, :customer, :author, 'DRAFT')"
                ),
                {
                    "id": ids["hypothesis"],
                    "analysis": ids["analysis"],
                    "customer": org,
                    "author": user,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.hypothesis_revisions (id, hypothesis_id, "
                    "customer_id, revision_no, statement, rationale, alternatives, "
                    "criteria, content_digest, author_id) VALUES "
                    "(:id, :hypothesis, :customer, 1, 'Synthetic statement', "
                    "'Synthetic rationale', 'none', 'synthetic', :digest, :author)"
                ),
                {
                    "id": ids["hypothesis_revision"],
                    "hypothesis": ids["hypothesis"],
                    "customer": org,
                    "digest": "f" * 64,
                    "author": user,
                },
            )
            connection.execute(
                text(
                    "UPDATE analysis.hypotheses SET current_revision_id = :revision "
                    "WHERE id = :id"
                ),
                {"revision": ids["hypothesis_revision"], "id": ids["hypothesis"]},
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.hypothesis_evidence "
                    "(id, hypothesis_revision_id, kind, value, source_ref) "
                    "VALUES (:id, :revision, 'synthetic', 'value', 'synthetic')"
                ),
                {"id": ids["evidence"], "revision": ids["hypothesis_revision"]},
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.observations (id, "
                    "hypothesis_revision_id, customer_id, scope, period_start, "
                    "period_end, method, result, verifier_id) VALUES "
                    "(:id, :revision, :customer, 'synthetic', DATE '2026-01-01', "
                    "DATE '2026-01-02', 'synthetic', 'OBSERVED', :author)"
                ),
                {
                    "id": ids["observation"],
                    "revision": ids["hypothesis_revision"],
                    "customer": org,
                    "author": user,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.validation_outcomes (id, "
                    "hypothesis_revision_id, customer_id, observation_id, outcome, "
                    "rationale, recorded_by) VALUES "
                    "(:id, :revision, :customer, :observation, 'OBSERVED', "
                    "'Synthetic rationale', :author)"
                ),
                {
                    "id": ids["outcome"],
                    "revision": ids["hypothesis_revision"],
                    "customer": org,
                    "observation": ids["observation"],
                    "author": user,
                },
            )
        _reset_work(migrator)
        with migrator.connect() as connection:
            for table, column, value in (
                ("analysis.validation_outcomes", "id", ids["outcome"]),
                ("analysis.observations", "id", ids["observation"]),
                ("analysis.hypothesis_evidence", "id", ids["evidence"]),
                ("analysis.hypothesis_revisions", "id", ids["hypothesis_revision"]),
                ("analysis.hypotheses", "id", ids["hypothesis"]),
                ("analysis.analysis_steps", "id", ids["step"]),
                ("analysis.analyses", "id", ids["analysis"]),
                ("intelligence.report_revisions", "id", ids["revision"]),
                ("intelligence.reports", "id", ids["report"]),
            ):
                count = connection.execute(
                    text(f"SELECT count(*) FROM {table} WHERE {column} = :value"),
                    {"value": value},
                ).scalar_one()
                assert int(count) == 0, table
    finally:
        _reset_work(migrator)
        migrator.dispose()
