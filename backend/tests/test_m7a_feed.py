"""M7-A: generic MCP source, threadlinqs feed ingestion and Admiralty proposals.

The port, DTO and digest tests need no database. The storage, scope and human
gate tests run against the real test database at head 0035 and are skipped when
the test database URLs are unset.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.integrations.mcp_source import (
    McpSourceConfig,
    McpSourceDisabledError,
    McpToolNotAllowedError,
    MockMcpSourcePort,
)
from app.integrations.threadlinqs_feed_port import (
    FeedItemRaw,
    FeedItemRef,
    MockThreadlinqsFeedPort,
)
from app.interfaces.analyst_api.feed_routes import router as feed_router
from app.main import create_app
from app.modules.intel import admiralty, feed_ingestion
from app.modules.intel.feed_ingestion import McpSourceConfigIn
from tests.conftest import build_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "organizations"
BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0042"
BASE = "/api/analyst/v1"

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000007a0a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000007a0b1")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _lines(name: str) -> list[dict[str, Any]]:
    path = FIXTURES / name
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _config_data() -> dict[str, Any]:
    document = yaml.safe_load(
        (FIXTURES / "m7a_synthetic_mcp_sources.yml").read_text(encoding="utf-8")
    )
    return dict(document["sources"][0])


def _raw(item: Mapping[str, Any]) -> FeedItemRaw:
    return FeedItemRaw(
        external_id=str(item["external_id"]),
        source_id="synthetic-source",
        published_at=str(item["published_at"]),
        payload=dict(item["payload"]),
    )


def _config(
    *,
    customer_id: uuid.UUID = ORG_A,
    enabled: bool = True,
    allowlist: Sequence[str] = ("list_reports", "get_report"),
) -> McpSourceConfig:
    return McpSourceConfig(
        config_id=uuid.uuid4(),
        customer_id=customer_id,
        url="https://intel.threadlinqs.com/mcp",
        auth_mode="token_header",
        auth_secret_ref="vault://m7a/synthetic/source",
        tool_allowlist=tuple(allowlist),
        sync_schedule="*/15 * * * *",
        enabled=enabled,
        source_reliability="B",
    )


# --- DTOs: closed provider-neutral MCP configuration (AC-13) ---------------


def test_valid_mcp_config_parses_and_is_disabled_by_default() -> None:
    data = _config_data()
    data.pop("enabled", None)
    parsed = McpSourceConfigIn.model_validate(data)
    assert parsed.enabled is False
    assert parsed.authMode == "cimd_oauth"
    assert parsed.toolAllowlist == ["list_reports", "get_report"]


@pytest.mark.parametrize("auth_mode", ["oauth", "basic", "", "TOKEN_HEADER"])
def test_auth_mode_outside_the_closed_set_is_refused(auth_mode: str) -> None:
    with pytest.raises(ValidationError):
        McpSourceConfigIn.model_validate(
            {**_config_data(), "authMode": auth_mode}
        )


def test_a_raw_secret_is_not_accepted_as_a_vault_reference() -> None:
    with pytest.raises(ValidationError):
        McpSourceConfigIn.model_validate(
            {**_config_data(), "authSecretRef": "bearer abc123"}
        )


@pytest.mark.parametrize(
    "allowlist",
    [[], ["threadlinqs_query"], ["List Reports"], ["list reports"], ["list_reports", ""]],
)
def test_tool_allowlist_must_be_non_empty_and_generic(allowlist: list[str]) -> None:
    with pytest.raises(ValidationError):
        McpSourceConfigIn.model_validate(
            {**_config_data(), "toolAllowlist": allowlist}
        )


def test_provider_shaped_or_secret_keys_are_refused() -> None:
    for key in ("token", "provider", "providerName", "protocol", "spend", "rawError"):
        with pytest.raises(ValidationError):
            McpSourceConfigIn.model_validate({**_config_data(), key: "x"})


def test_plain_http_source_url_is_refused() -> None:
    with pytest.raises(ValidationError):
        McpSourceConfigIn.model_validate(
            {**_config_data(), "url": "http://intel.example.invalid/mcp"}
        )


def test_sync_schedule_is_bounded_to_cron_or_interval() -> None:
    McpSourceConfigIn.model_validate({**_config_data(), "syncSchedule": "interval:15m"})
    with pytest.raises(ValidationError):
        McpSourceConfigIn.model_validate(
            {**_config_data(), "syncSchedule": "every morning"}
        )


# --- digest and frozen cross-ticket contract -------------------------------


def test_feed_digest_is_stable_under_key_permutation() -> None:
    raw = _raw(_lines("m7a_synthetic_feed_valid.ndjson")[0])
    permuted_payload = dict(reversed(list(raw.payload.items())))
    permuted = replace(raw, payload=permuted_payload)
    assert feed_ingestion.feed_content_digest(raw) == feed_ingestion.feed_content_digest(
        permuted
    )
    assert len(feed_ingestion.feed_content_digest(raw)) == 64


def test_feed_digest_sorts_nested_objects() -> None:
    first = FeedItemRaw(
        external_id="nested",
        source_id="synthetic-source",
        published_at="2026-12-01T00:00:00Z",
        payload={"outer": {"b": 2, "a": 1}, "title": "nested"},
    )
    second = replace(
        first,
        payload={"title": "nested", "outer": {"a": 1, "b": 2}},
    )
    assert feed_ingestion.feed_content_digest(first) == feed_ingestion.feed_content_digest(
        second
    )


def test_feed_item_ref_is_frozen_and_carries_the_published_fields() -> None:
    ref = FeedItemRef(digest="a" * 64, external_id="ext-1", source_id="src-1")
    assert (ref.digest, ref.external_id, ref.source_id) == (
        "a" * 64,
        "ext-1",
        "src-1",
    )
    with pytest.raises(FrozenInstanceError):
        ref.digest = "b" * 64  # type: ignore[misc]


# --- deterministic Admiralty prefilter (AC-03) -----------------------------


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {
                "indicators": ["198.51.100.10"],
                "ttps": ["T1071"],
                "references": ["https://example.invalid/report"],
            },
            2,
        ),
        ({"references": ["https://example.invalid/report"]}, 4),
        ({"summary": "a retelling without any sources"}, 5),
    ],
)
def test_credibility_prefilter_is_deterministic(
    payload: dict[str, Any], expected: int
) -> None:
    credibility, rationale = admiralty.deterministic_credibility(payload)
    assert credibility == expected
    assert rationale
    assert credibility != 1


def test_redacted_excerpt_masks_secret_shaped_keys_and_is_bounded() -> None:
    excerpt = admiralty.redacted_excerpt(
        {
            "title": "Synthetic report",
            "token": "super-secret-value",
            "password": "hunter2",
            "body": "x" * 5000,
        }
    )
    assert "super-secret-value" not in excerpt
    assert "hunter2" not in excerpt
    assert len(excerpt) <= 2000


# --- mock MCP port: allowlist and disabled = no calls (AC-01/AC-13) --------


def test_mock_mcp_port_calls_only_allowlisted_tools_and_never_when_disabled() -> None:
    items = _lines("m7a_synthetic_feed_valid.ndjson")
    port = MockMcpSourcePort(items)
    enabled = _config(allowlist=("list_reports",))
    assert port.list_tools(enabled) == ("list_reports",)
    page = port.call_tool(enabled, "list_reports", {"cursor": None, "limit": 10})
    assert len(page["items"]) == 2
    with pytest.raises(McpToolNotAllowedError):
        port.call_tool(enabled, "get_report", {"external_id": "m7a-report-1"})

    disabled = _config(enabled=False, allowlist=("list_reports",))
    with pytest.raises(McpSourceDisabledError):
        port.call_tool(disabled, "list_reports", {})


def test_mock_feed_port_is_socket_free() -> None:
    config = _config()
    mcp = MockMcpSourcePort(_lines("m7a_synthetic_feed_valid.ndjson"))
    port = MockThreadlinqsFeedPort(mcp, config)

    original_socket = socket.socket

    class RefuseSocket:
        def __init__(self, *_: object, **__: object) -> None:
            raise AssertionError("a socket was opened by the feed port")

    socket.socket = RefuseSocket  # type: ignore[assignment]
    try:
        page = port.list_since(None, 10)
    finally:
        socket.socket = original_socket
    assert len(page.items) == 2
    assert all(isinstance(item, FeedItemRaw) for item in page.items)


# --- database: scoped immutable storage and the human gate -----------------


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


def _sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None) or getattr(
        error.orig, "pgcode", None
    )


def _create_user(
    connection: Any, key: str, roles: Sequence[str]
) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"m7a-{key}-{uuid.uuid4().hex[:10]}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :display_name)"
        ),
        {"id": user_id, "email": email, "display_name": email},
    )
    for role in roles:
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
        {"id": user_id, "customer": ORG_A},
    )
    return user_id, email


def _disable_write_guards(connection: Any) -> None:
    for table in (
        "intel.feed_item_ratings",
        "intel.feed_items",
        "intel.feed_sources",
        "intel.mcp_sources",
        "intel.feed_report_link_events",
        "governance.audit_events",
    ):
        connection.execute(
            text(
                f"ALTER TABLE {table} DISABLE TRIGGER "
                f"trg_{table.replace('.', '_')}_immutable"
            )
        )


def _enable_write_guards(connection: Any) -> None:
    for table in (
        "intel.feed_item_ratings",
        "intel.feed_items",
        "intel.feed_sources",
        "intel.mcp_sources",
        "intel.feed_report_link_events",
        "governance.audit_events",
    ):
        connection.execute(
            text(
                f"ALTER TABLE {table} ENABLE TRIGGER "
                f"trg_{table.replace('.', '_')}_immutable"
            )
        )


def _reset_work(engine: Engine) -> None:
    with engine.begin() as connection:
        _disable_write_guards(connection)
        params = {"a": ORG_A, "b": ORG_B}
        connection.execute(
            text(
                "DELETE FROM intel.feed_report_link_events "
                "WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events "
                "WHERE customer_id IN (:a, :b) "
                "AND object_type IN ('feed_source', 'feed_item', 'feed_rating')"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM intel.feed_item_ratings WHERE customer_id IN (:a, :b)"),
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
        _enable_write_guards(connection)


def _purge_all(engine: Engine, user_ids: Sequence[uuid.UUID]) -> None:
    with engine.begin() as connection:
        _disable_write_guards(connection)
        connection.execute(
            text(
                "DELETE FROM intel.feed_report_link_events "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM intel.feed_item_ratings WHERE customer_id IN (:a, :b)"),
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
                "WHERE customer_id IN (:a, :b) OR actor_id = ANY(CAST(:users AS uuid[]))"
            ),
            {"a": ORG_A, "b": ORG_B, "users": list(user_ids)},
        )
        _enable_write_guards(connection)
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE user_id = "
                "ANY(CAST(:users AS uuid[])) OR customer_id IN (:a, :b)"
            ),
            {"a": ORG_A, "b": ORG_B, "users": list(user_ids)},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles WHERE user_id = ANY(CAST(:users AS uuid[]))"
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
                    "(:a, 'M7-A tenant A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'M7-A tenant B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar')"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
            users["analyst"] = _create_user(connection, "analyst", ("ANALYST",))
            users["reviewer"] = _create_user(connection, "reviewer", ("REVIEWER",))
            users["self_review"] = _create_user(
                connection, "self-review", ("ANALYST", "REVIEWER")
            )

        settings = build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
        app = create_app(settings)
        parent = APIRouter(prefix=BASE)
        parent.include_router(feed_router)
        app.include_router(parent)
        with TestClient(app) as client:
            yield {
                "client": client,
                "migrator": migrator,
                "runtime": runtime,
                "users": users,
            }
    finally:
        _purge_all(migrator, [item[0] for item in users.values()])
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    _reset_work(harness["migrator"])
    return harness


def _headers(harness: dict[str, Any], key: str) -> dict[str, str]:
    return {"X-Dev-User": harness["users"][key][1]}


def _identity(harness: dict[str, Any], key: str) -> Identity:
    user_id, email = harness["users"][key]
    roles = ("REVIEWER",) if key == "reviewer" else (
        ("ANALYST", "REVIEWER") if key == "self_review" else ("ANALYST",)
    )
    return Identity(
        user_id=user_id,
        email=email,
        display_name=email,
        roles=roles,
        customer_ids=(ORG_A,),
    )


def _create_source_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "url": "https://intel.threadlinqs.com/mcp",
        "authMode": "token_header",
        "authSecretRef": "vault://m7a/synthetic/source",
        "toolAllowlist": ["list_reports", "get_report"],
        "syncSchedule": "*/15 * * * *",
        "enabled": True,
        "sourceReliability": "B",
    }
    body.update(overrides)
    return body


def _create_source(
    harness: dict[str, Any], key: str = "analyst", **overrides: Any
) -> dict[str, Any]:
    response = harness["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-sources",
        json=_create_source_body(**overrides),
        headers=_headers(harness, key),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _fetch_via_api(harness: dict[str, Any], source_id: str) -> dict[str, Any]:
    response = harness["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-sources/{source_id}/fetch",
        headers=_headers(harness, "analyst"),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _items_via_api(harness: dict[str, Any]) -> list[dict[str, Any]]:
    response = harness["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items",
        headers=_headers(harness, "analyst"),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _propose(
    harness: dict[str, Any], item_id: str, key: str = "analyst"
) -> list[dict[str, Any]]:
    response = harness["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-proposals",
        json={"itemId": item_id},
        headers=_headers(harness, key),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _decide(
    harness: dict[str, Any],
    proposal_id: str,
    expected_revision_id: str,
    key: str = "reviewer",
) -> Any:
    return harness["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-proposals/{proposal_id}/decisions",
        json={
            "proposalId": proposal_id,
            "expectedRevisionId": expected_revision_id,
            "decision": "ACCEPT",
            "reviewerId": str(harness["users"][key][0]),
            "rationale": "synthetic human decision",
        },
        headers=_headers(harness, key),
    )


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": ORG_A, "b": ORG_B},
            ).scalar_one()
        )


@db
def test_migration_head_is_the_current_chain(harness: dict[str, Any]) -> None:
    assert _version(harness["migrator"]) == "0042"


@db
def test_invalid_source_config_is_422_over_http(api: dict[str, Any]) -> None:
    response = api["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-sources",
        json=_create_source_body(authMode="oauth"),
        headers=_headers(api, "analyst"),
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION"


@db
def test_disabled_source_makes_zero_mcp_calls(api: dict[str, Any]) -> None:
    created = _create_source(api, enabled=False)
    mcp = MockMcpSourcePort(_lines("m7a_synthetic_feed_valid.ndjson"))
    feed = MockThreadlinqsFeedPort(mcp, _config(enabled=False))

    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        outcome = feed_ingestion.fetch_source(
            session,
            _identity(api, "analyst"),
            customer_id=ORG_A,
            source_id=uuid.UUID(created["id"]),
            feed_port=feed,
        )
        session.commit()
    assert outcome.fetched == 0
    assert outcome.stored == 0
    assert feed.calls == []
    assert mcp.calls == []


@db
def test_status_mutation_enables_only_the_scoped_source(api: dict[str, Any]) -> None:
    created = _create_source(api, enabled=False)
    enabled = api["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-sources/{created['id']}/status",
        json={"enabled": True},
        headers=_headers(api, "analyst"),
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["enabled"] is True
    assert _fetch_via_api(api, created["id"])["stored"] == 3


@db
def test_enabled_source_calls_only_allowlisted_tools(api: dict[str, Any]) -> None:
    created = _create_source(api, toolAllowlist=["list_reports"])
    mcp = MockMcpSourcePort(_lines("m7a_synthetic_feed_valid.ndjson"))
    feed = MockThreadlinqsFeedPort(mcp, _config(allowlist=("list_reports",)))

    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        outcome = feed_ingestion.fetch_source(
            session,
            _identity(api, "analyst"),
            customer_id=ORG_A,
            source_id=uuid.UUID(created["id"]),
            feed_port=feed,
        )
        session.commit()
    assert outcome.stored == 2
    assert mcp.calls
    assert {tool for _, tool in mcp.calls} <= {"list_reports"}


@db
def test_repeated_fetch_is_one_row_and_permuted_digest_matches(
    api: dict[str, Any],
) -> None:
    created = _create_source(api)
    first = _fetch_via_api(api, created["id"])
    second = _fetch_via_api(api, created["id"])
    assert first["stored"] == 3
    assert second["stored"] == 0
    assert second["duplicates"] == 3
    assert _count(api["migrator"], "intel.feed_items") == 3

    original = _raw(_lines("m7a_synthetic_feed_valid.ndjson")[0])
    permuted = _raw(_lines("m7a_synthetic_feed_duplicate.ndjson")[0])
    assert feed_ingestion.feed_content_digest(original) == (
        feed_ingestion.feed_content_digest(permuted)
    )


@db
def test_tlp_restricted_item_is_not_stored(api: dict[str, Any]) -> None:
    created = _create_source(api)
    mcp = MockMcpSourcePort(_lines("m7a_synthetic_feed_tlp_restricted.ndjson"))
    feed = MockThreadlinqsFeedPort(mcp, _config())

    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        outcome = feed_ingestion.fetch_source(
            session,
            _identity(api, "analyst"),
            customer_id=ORG_A,
            source_id=uuid.UUID(created["id"]),
            feed_port=feed,
        )
        session.commit()
    assert outcome.fetched == 1
    assert outcome.stored == 0
    assert outcome.tlpRestricted == 1
    assert _count(api["migrator"], "intel.feed_items") == 0


@db
def test_feed_items_are_immutable_for_the_migrator_too(api: dict[str, Any]) -> None:
    created = _create_source(api)
    _fetch_via_api(api, created["id"])
    with api["migrator"].begin() as connection, pytest.raises(DBAPIError):
        connection.execute(
            text(
                "UPDATE intel.feed_items SET external_id = 'tampered' "
                "WHERE customer_id = :customer"
            ),
            {"customer": ORG_A},
        )


@db
def test_ai_proposal_and_human_decision_are_separate_append_only_rows(
    api: dict[str, Any],
) -> None:
    created = _create_source(api)
    _fetch_via_api(api, created["id"])
    items = _items_via_api(api)
    # The third default report carries references only: rule proposes 4 while
    # the mock AI proposal says 2. The human accepts the rule proposal.
    advisory = next(item for item in items if item["externalId"] == "m7a-report-3")
    proposals = _propose(api, advisory["id"])
    by_kind = {proposal["proposedBy"]: proposal for proposal in proposals}
    assert set(by_kind) == {"rule", "ai"}
    rule = next(proposal for proposal in proposals if proposal["credibility"] == 4)
    ai = next(proposal for proposal in proposals if proposal["proposedBy"] == "ai")
    assert ai["credibility"] == 2

    decision = _decide(api, rule["id"], rule["revisionId"])
    assert decision.status_code == 201, decision.text
    body = decision.json()
    assert body["decision"] == "ACCEPTED"
    assert body["credibility"] == 4
    assert body["proposedBy"] == "rule"
    assert body["decidedBy"] == str(api["users"]["reviewer"][0])

    ratings = _count(api["migrator"], "intel.feed_item_ratings")
    assert ratings == 3
    with api["migrator"].connect() as connection:
        stored_ai = connection.execute(
            text(
                "SELECT credibility FROM intel.feed_item_ratings "
                "WHERE id = :id AND record_kind = 'PROPOSAL'"
            ),
            {"id": uuid.UUID(ai["id"])},
        ).scalar_one()
    assert stored_ai == "2"


@db
def test_self_review_is_403_and_is_audited(api: dict[str, Any]) -> None:
    created = _create_source(api)
    _fetch_via_api(api, created["id"])
    item = _items_via_api(api)[0]
    proposals = _propose(api, item["id"], key="self_review")
    proposal = proposals[0]
    response = _decide(api, proposal["id"], proposal["revisionId"], key="self_review")
    assert response.status_code == 403, response.text
    with api["migrator"].connect() as connection:
        audits = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id = :customer "
                    "AND action = 'FEED_RATING_REVIEW_DENIED'"
                ),
                {"customer": ORG_A},
            ).scalar_one()
        )
    assert audits == 1


@db
def test_foreign_customer_is_404_and_projection_never_widens_scope(
    api: dict[str, Any],
) -> None:
    response = api["client"].get(
        f"{BASE}/customers/{ORG_B}/feed-items",
        headers=_headers(api, "analyst"),
    )
    assert response.status_code == 404, response.text

    with api["runtime"].connect() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        leaked = connection.execute(
            text(
                "SELECT count(*) FROM intel.authorized_feed_items("
                "'customer:' || :b, CAST(:ids AS uuid[]))"
            ),
            {"b": str(ORG_B), "ids": [ORG_B]},
        ).scalar_one()
    assert leaked == 0


@db
def test_direct_select_by_the_runtime_role_is_refused(api: dict[str, Any]) -> None:
    for table in (
        "intel.mcp_sources",
        "intel.feed_sources",
        "intel.feed_items",
        "intel.feed_item_ratings",
    ):
        with api["runtime"].connect() as connection:
            connection.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(ORG_A)},
            )
            with pytest.raises(DBAPIError) as error:
                connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        assert _sqlstate(error.value) == "42501", table


@db
def test_feed_ingestion_does_not_change_relevance_digests(api: dict[str, Any]) -> None:
    def snapshot() -> str:
        with api["migrator"].connect() as connection:
            return str(
                connection.execute(
                    text(
                        "SELECT coalesce(md5(string_agg(content_digest, '|' "
                        "ORDER BY id)), '') FROM relevance.match_revisions"
                    )
                ).scalar_one()
            )

    before = snapshot()
    created = _create_source(api)
    _fetch_via_api(api, created["id"])
    assert snapshot() == before

@db
def test_a_repeated_feed_source_is_a_409_not_a_500(api: dict[str, Any]) -> None:
    _create_source(api)
    response = api["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-sources",
        json=_create_source_body(),
        headers=_headers(api, "analyst"),
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CONFLICT"


@db
def test_feed_raw_above_64_kib_is_refused_by_the_database(api: dict[str, Any]) -> None:
    _create_source(api)
    oversized = base64.b64encode(os.urandom(80_000)).decode("ascii")
    with api["migrator"].connect() as connection:
        feed_id = connection.execute(
            text(
                "SELECT id FROM intel.feed_sources WHERE customer_id = :customer "
                "ORDER BY created_at, id LIMIT 1"
            ),
            {"customer": ORG_A},
        ).scalar_one()
        transaction = connection.get_transaction()
        with pytest.raises(DBAPIError), connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO intel.feed_items ("
                    "id, customer_id, scope_key, source_id, external_id, "
                    "content_digest, raw) VALUES ("
                    ":id, :customer, :scope, :source, :external, :digest, "
                    "CAST(:raw AS jsonb))"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": ORG_A,
                    "scope": "customer:" + str(ORG_A),
                    "source": feed_id,
                    "external": "oversized-raw",
                    "digest": "a" * 64,
                    "raw": json.dumps({"body": oversized}),
                },
            )
        assert transaction is not None
        transaction.rollback()


@db
def test_feed_list_is_one_bounded_page(api: dict[str, Any]) -> None:
    created = _create_source(api)
    _fetch_via_api(api, created["id"])
    analyst = _identity(api, "analyst")
    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        page = feed_ingestion.list_items(
            session, analyst, customer_id=ORG_A, limit=1
        )
    assert len(page) == 1
