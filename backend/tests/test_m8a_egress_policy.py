"""M8-A: egress policy, closed query wire, audit and downgrade guard.

Pure tests need no database. Storage, scope and spy tests run against the real
test database at head 0040 and skip when the test database URLs are unset.
"""

from __future__ import annotations

import os
import subprocess
import threading
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ValidationError as AppValidationError
from app.integrations.mcp_source.config import McpConfigError
from app.integrations.mcp_source.egress_policy import (
    THREADLINQS_DESTINATION,
    EgressDisabledError,
    EgressPolicy,
    EgressPolicyError,
    EgressQueryWire,
    build_query,
    canonical_query_digest,
    pinned_destination,
    validate_destination_allowlist,
)
from app.interfaces.analyst_api.egress_routes import router as egress_router
from app.main import create_app
from app.modules.intel import egress_policy
from app.modules.intel.egress_policy import (
    MAX_RESPONSE_BYTES,
    EgressPolicyAdminIn,
    EgressPolicyIn,
    QueryPreviewIn,
    RuntimeLimits,
    bounded_response_size,
    retry_delay,
)
from tests.conftest import build_settings
from tests.m8_egress_spy import EgressSpy

BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0042"
BASE = "/api/analyst/v1"

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000008a0a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000008a0b1")
SOURCE_URL = "https://intel.threadlinqs.com/mcp"

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

FORBIDDEN_URLS = [
    "https://127.0.0.1/mcp",
    "https://localhost/mcp",
    "https://[::1]/mcp",
    "https://10.0.0.1/mcp",
    "https://192.168.1.1/mcp",
    "https://172.16.0.1/mcp",
    "https://169.254.1.1/mcp",
    "https://240.0.0.1/mcp",
    "https://0.0.0.0/mcp",
    "https://db.internal/mcp",
    "https://printer.local/mcp",
    "https://host.home.arpa/mcp",
    "https://app.corp/mcp",
    "https://2130706433/mcp",
    "https://0x7f000001/mcp",
    "https://[::ffff:127.0.0.1]/mcp",
]

PUBLIC_URLS = [
    SOURCE_URL,
    "https://api.example.com/mcp",
    "https://93.184.216.34/mcp",
]


def _policy(
    *,
    enabled: bool = True,
    egress_enabled: bool = True,
    allowlist: Sequence[str] = (THREADLINQS_DESTINATION,),
    tool: str = "search_reports",
    max_attempts: int = 1,
    url: str = SOURCE_URL,
    kill_switch: bool = False,
) -> EgressPolicy:
    return EgressPolicy(
        enabled=enabled,
        egress_enabled=egress_enabled,
        destination_allowlist=tuple(allowlist),
        query_profile_ref="m8a/synthetic/query-profile",
        tool=tool,
        max_attempts=max_attempts,
        timeout_ms=5000,
        rate_per_minute=6,
        max_concurrency=1,
        destination_url=url,
        kill_switch=kill_switch,
    )


# --- data policy: SSRF forms and destination pinning (AC-M8-01/03) ---------


@pytest.mark.parametrize("url", FORBIDDEN_URLS)
def test_sixteen_forbidden_urls_are_refused(url: str) -> None:
    with pytest.raises(McpConfigError):
        pinned_destination(url)


@pytest.mark.parametrize("url", PUBLIC_URLS)
def test_three_public_urls_are_allowed(url: str) -> None:
    assert pinned_destination(url)


@pytest.mark.parametrize(
    "suffix", ["?redirect=https://evil.example", "#fragment"]
)
def test_destination_with_query_or_fragment_is_refused(suffix: str) -> None:
    with pytest.raises(EgressPolicyError):
        pinned_destination(f"{SOURCE_URL}{suffix}")


def test_destination_allowlist_pins_host_and_path() -> None:
    assert validate_destination_allowlist([THREADLINQS_DESTINATION]) == (
        THREADLINQS_DESTINATION,
    )
    assert validate_destination_allowlist(["INTEL.threadlinqs.com/mcp"]) == (
        THREADLINQS_DESTINATION,
    )
    for bad in (
        "https://intel.threadlinqs.com/mcp",
        "intel.threadlinqs.com/mcp?x=1",
        "intel.threadlinqs.com/mcp#frag",
        "intel.threadlinqs.com:8443/mcp",
        "intel.threadlinqs.com",
        "intel.threadlinqs.com/",
        "single-label/mcp",
        "user@intel.threadlinqs.com/mcp",
    ):
        with pytest.raises(EgressPolicyError):
            validate_destination_allowlist([bad])


def test_empty_allowlist_cannot_authorize() -> None:
    with pytest.raises(EgressDisabledError):
        _policy(allowlist=()).authorize(["phishing"])


def test_destination_outside_the_allowlist_is_refused() -> None:
    policy = _policy(allowlist=("api.example.com/mcp",))
    with pytest.raises(EgressPolicyError):
        policy.authorize(["phishing"])


# --- query profile and the exact wire (AC-M8-01/08) ------------------------


@pytest.mark.parametrize(
    "terms",
    [
        ["free text from a customer"],
        ["198.51.100.10"],
        ["evil.example.com"],
        ["customer_account_id"],
        ["phishing", "contact@example.com"],
    ],
)
def test_terms_outside_the_closed_allowlist_are_refused(
    terms: list[str],
) -> None:
    with pytest.raises(EgressPolicyError):
        build_query(terms)


def test_more_than_32_terms_is_refused() -> None:
    terms = [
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
    assert len(set(terms)) > 32
    with pytest.raises(EgressPolicyError):
        build_query(terms)


def test_more_than_512_characters_is_refused() -> None:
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
    assert len(" ".join(sorted(terms))) > 512
    with pytest.raises(EgressPolicyError):
        build_query(terms)


def test_permuted_terms_produce_the_same_digest() -> None:
    first = ["phishing", "ipv4", "windows"]
    second = ["windows", "phishing", "ipv4", "phishing"]
    assert canonical_query_digest(first) == canonical_query_digest(second)
    assert len(canonical_query_digest(first)) == 64
    assert build_query(first) == build_query(second)


def test_authorize_returns_exactly_one_query_key() -> None:
    wire = _policy().authorize(["ipv4", "phishing"])
    dumped = wire.model_dump()
    assert set(dumped) == {"name", "arguments"}
    assert dumped["name"] == "search_reports"
    assert set(dumped["arguments"]) == {"query"}
    assert dumped["arguments"]["query"] == "ipv4 phishing"


def test_a_second_argument_field_is_refused_before_any_socket() -> None:
    with pytest.raises(ValidationError):
        EgressQueryWire.model_validate(
            {
                "name": "search_reports",
                "arguments": {"query": "phishing", "customer_id": str(ORG_A)},
            }
        )


def test_kill_switch_disables_authorize() -> None:
    with pytest.raises(EgressDisabledError):
        _policy(kill_switch=True).authorize(["phishing"])


def test_environment_kill_switch_is_honoured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EGRESS_KILL_SWITCH", "true")
    assert egress_policy.kill_switch_active()
    monkeypatch.setenv("EGRESS_KILL_SWITCH", "0")
    assert not egress_policy.kill_switch_active()
    assert egress_policy.kill_switch_active(explicit=True)


def test_either_flag_off_disables_authorize() -> None:
    with pytest.raises(EgressDisabledError):
        _policy(enabled=False).authorize(["phishing"])
    with pytest.raises(EgressDisabledError):
        _policy(egress_enabled=False).authorize(["phishing"])


# --- DTO surface: no secret, no address, no provider (AC-M8-01/09) ---------


def _policy_in(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "sourceId": str(uuid.uuid4()),
        "destinationAllowlist": [THREADLINQS_DESTINATION],
        "queryProfileRef": "m8a/synthetic/query-profile",
        "tool": "search_reports",
        "maxAttempts": 1,
        "timeoutMs": 5000,
        "ratePerMinute": 6,
        "maxConcurrency": 1,
        "authMode": "cimd_oauth",
        "authSecretRef": "vault://m8a/synthetic/egress",
    }
    body.update(overrides)
    return body


def test_policy_dto_is_client_scoped_and_flag_free() -> None:
    parsed = EgressPolicyIn.model_validate(_policy_in())
    assert parsed.destinationAllowlist == [THREADLINQS_DESTINATION]
    assert "enabled" not in EgressPolicyIn.model_fields
    assert "egressEnabled" not in EgressPolicyIn.model_fields


@pytest.mark.parametrize("flag", ["enabled", "egressEnabled"])
def test_client_dto_cannot_enable_egress(flag: str) -> None:
    with pytest.raises(ValidationError):
        EgressPolicyIn.model_validate({**_policy_in(), flag: True})
    admin = EgressPolicyAdminIn.model_validate({**_policy_in(), flag: True})
    assert getattr(admin, flag) is True


@pytest.mark.parametrize("auth_mode", ["oauth", "basic", "", "TOKEN_HEADER"])
def test_unknown_auth_mode_is_refused(auth_mode: str) -> None:
    with pytest.raises(ValidationError):
        EgressPolicyIn.model_validate(_policy_in(authMode=auth_mode))


@pytest.mark.parametrize(
    "secret_ref", ["bearer abc123", "env://TOKEN", "vault://", "vault://x" * 100]
)
def test_a_raw_secret_is_not_a_vault_reference(secret_ref: str) -> None:
    with pytest.raises(ValidationError):
        EgressPolicyIn.model_validate(_policy_in(authSecretRef=secret_ref))


@pytest.mark.parametrize(
    "key", ["token", "accessToken", "provider", "providerName", "reportBody", "queryText"]
)
def test_raw_secret_or_provider_fields_are_refused(key: str) -> None:
    with pytest.raises(ValidationError):
        EgressPolicyIn.model_validate({**_policy_in(), key: "x"})


def test_dto_and_wire_schemas_carry_no_secret_or_address_field() -> None:
    policy_fields = set(EgressPolicyIn.model_json_schema()["properties"])
    wire_fields = set(EgressQueryWire.model_json_schema()["properties"])
    forbidden = {
        "token",
        "accessToken",
        "password",
        "provider",
        "providerName",
        "queryText",
        "reportBody",
        "customerId",
        "enabled",
        "egressEnabled",
    }
    assert policy_fields.isdisjoint(forbidden)
    assert wire_fields.isdisjoint(forbidden)
    assert wire_fields == {"name", "arguments"}


# --- database: scope, audit and the spy ------------------------------------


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


def _constraint_name(error: DBAPIError) -> str | None:
    diag = getattr(error.orig, "diag", None)
    return cast(str | None, getattr(diag, "constraint_name", None))


def _create_user(connection: Any, key: str) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"m8a-{key}-{uuid.uuid4().hex[:10]}@test.local"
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


def _set_guards(connection: Any, *, enable: bool) -> None:
    action = "ENABLE" if enable else "DISABLE"
    for table, trigger in (
        ("intel.mcp_egress_audit", "trg_intel_mcp_egress_audit_immutable"),
        ("intel.mcp_sources", "trg_intel_mcp_sources_immutable"),
    ):
        connection.execute(text(f"ALTER TABLE {table} {action} TRIGGER {trigger}"))


def _reset_work(engine: Engine) -> None:
    with engine.begin() as connection:
        _set_guards(connection, enable=False)
        connection.execute(
            text("DELETE FROM intel.mcp_egress_audit WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM intel.mcp_sources WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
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
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intel.mcp_sources ("
                "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, "
                "status, egress_enabled, destination_allowlist, query_profile_ref, "
                "max_attempts, timeout_ms, rate_per_minute, max_concurrency) VALUES ("
                ":id, :customer, :scope, :url, 'cimd_oauth', "
                "'vault://m8a/synthetic/egress', :tools, '*/15 * * * *', "
                ":enabled, 'B', 'ACTIVE', :egress_enabled, :allowlist, "
                "'m8a/synthetic/query-profile', :max_attempts, :timeout_ms, "
                ":rate_per_minute, :max_concurrency)"
            ),
            {
                "id": source_id,
                "customer": ORG_A,
                "scope": f"customer:{ORG_A}",
                "url": url,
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
                    "(:a, 'M8-A tenant A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'M8-A tenant B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar')"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
            users["analyst"] = _create_user(connection, "analyst")

        settings = build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
        app = create_app(settings)
        parent = APIRouter(prefix=BASE)
        parent.include_router(egress_router)
        app.include_router(parent)
        with TestClient(app) as client:
            yield {
                "client": client,
                "migrator": migrator,
                "runtime": runtime,
                "users": users,
            }
    finally:
        _purge(migrator, [item[0] for item in users.values()])
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    _reset_work(harness["migrator"])
    return harness


def _headers(harness: dict[str, Any]) -> dict[str, str]:
    return {"X-Dev-User": harness["users"]["analyst"][1]}


def _identity(harness: dict[str, Any]) -> Identity:
    user_id, email = harness["users"]["analyst"]
    return Identity(
        user_id=user_id,
        email=email,
        display_name=email,
        roles=("ANALYST",),
        customer_ids=(ORG_A,),
    )


def _run(
    harness: dict[str, Any],
    source_id: uuid.UUID,
    terms: Sequence[str],
    spy: EgressSpy,
    *,
    kill_switch: bool = False,
    runtime: RuntimeLimits | None = None,
) -> Any:
    with Session(harness["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        outcome = egress_policy.run_egress(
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
    return outcome


@db
def test_migration_head_is_the_current_chain(api: dict[str, Any]) -> None:
    assert _version(api["migrator"]) == "0042"


@db
def test_status_route_returns_the_server_policy(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/egress/sources/{source_id}",
        headers=_headers(api),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["egressEnabled"] is True
    assert body["destinationAllowlist"] == [THREADLINQS_DESTINATION]
    assert body["tool"] == "search_reports"


@db
def test_preview_is_stable_under_term_permutation(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    first = api["client"].post(
        f"{BASE}/customers/{ORG_A}/egress/sources/{source_id}/preview",
        json={"terms": ["phishing", "ipv4", "windows"]},
        headers=_headers(api),
    )
    second = api["client"].post(
        f"{BASE}/customers/{ORG_A}/egress/sources/{source_id}/preview",
        json={"terms": ["windows", "phishing", "ipv4", "phishing"]},
        headers=_headers(api),
    )
    assert first.status_code == 200, first.text
    assert first.json()["queryDigest"] == second.json()["queryDigest"]
    assert set(first.json()["wire"]) == {"name", "arguments"}
    assert set(first.json()["wire"]["arguments"]) == {"query"}
    assert api["client"].post(
        f"{BASE}/customers/{ORG_A}/egress/sources/{source_id}/preview",
        json={"terms": ["raw customer text"]},
        headers=_headers(api),
    ).status_code == 422


@db
def test_foreign_customer_is_404(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    response = api["client"].get(
        f"{BASE}/customers/{ORG_B}/egress/sources/{source_id}",
        headers=_headers(api),
    )
    assert response.status_code == 404, response.text


@db
def test_direct_select_on_audit_is_42501(api: dict[str, Any]) -> None:
    with api["runtime"].connect() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        with pytest.raises(DBAPIError) as error:
            connection.execute(
                text("SELECT count(*) FROM intel.mcp_egress_audit")
            ).scalar_one()
    assert _sqlstate(error.value) == "42501"


@db
def test_empty_allowlist_makes_zero_egress(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], allowlist=())
    spy = EgressSpy()
    assert _run(api, source_id, ["phishing"], spy) is None
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_egress_disabled_makes_zero_sockets_calls_and_audit(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], egress_enabled=False)
    spy = EgressSpy()
    assert _run(api, source_id, ["phishing"], spy) is None
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_kill_switch_is_egress_disabled_before_the_transport(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy()
    with pytest.raises(EgressDisabledError):
        _run(api, source_id, ["phishing"], spy, kill_switch=True)
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_enabled_egress_makes_exactly_one_call_and_one_audit(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy()
    outcome = _run(api, source_id, ["phishing", "ipv4"], spy)
    assert outcome is not None
    assert outcome.status == "OK"
    assert outcome.attempts == 1
    assert outcome.destinationHost == "intel.threadlinqs.com"
    assert outcome.queryDigest == canonical_query_digest(["phishing", "ipv4"])
    assert (spy.connects, spy.calls) == (1, 1)
    assert spy.closes == 1
    assert outcome.failureReason is None
    assert spy.payloads[0].model_dump() == {
        "name": "search_reports",
        "arguments": {"query": "ipv4 phishing"},
    }
    assert spy.audit_rows(api["migrator"], ORG_A) == 1


@db
def test_retry_is_bounded_and_reuses_the_digest(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=3)
    spy = EgressSpy(fail_calls=1)
    outcome = _run(api, source_id, ["phishing"], spy)
    assert outcome is not None
    assert outcome.status == "OK"
    assert outcome.attempts == 2
    assert spy.calls == 2
    assert len({wire.arguments.query for wire in spy.payloads}) == 1
    assert len({canonical_query_digest([wire.arguments.query]) for wire in spy.payloads}) == 1
    assert spy.audit_rows(api["migrator"], ORG_A) == 1


@db
def test_destination_with_query_is_refused_before_any_socket(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(
        api["migrator"], url=f"{SOURCE_URL}?redirect=https://evil.example"
    )
    spy = EgressSpy()
    with pytest.raises(AppValidationError):
        _run(api, source_id, ["phishing"], spy)
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_destination_with_fragment_is_refused_before_any_socket(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], url=f"{SOURCE_URL}#fragment")
    spy = EgressSpy()
    with pytest.raises(AppValidationError):
        _run(api, source_id, ["phishing"], spy)
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


@db
def test_timeout_is_failed_with_reason_and_bounded_attempts(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=2)
    spy = EgressSpy(timeout_calls=2)
    outcome = _run(api, source_id, ["phishing"], spy)
    assert outcome is not None
    assert outcome.status == "FAILED"
    assert outcome.failureReason == "timeout"
    assert outcome.attempts == 2
    assert (spy.connects, spy.calls, spy.closes) == (2, 2, 1)
    assert spy.audit_rows(api["migrator"], ORG_A) == 1


@db
def test_transport_error_is_failed_and_the_transport_is_closed(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=2)
    spy = EgressSpy(fail_calls=99)
    outcome = _run(api, source_id, ["phishing"], spy)
    assert outcome is not None
    assert outcome.status == "FAILED"
    assert outcome.failureReason == "transport_error"
    assert outcome.attempts == 2
    assert (spy.calls, spy.closes) == (2, 1)


@db
def test_rate_limit_writes_a_denied_cycle(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], rate_per_minute=1)
    runtime = RuntimeLimits()
    first = _run(api, source_id, ["phishing"], EgressSpy(), runtime=runtime)
    assert first is not None and first.status == "OK"
    second_spy = EgressSpy()
    second = _run(api, source_id, ["phishing"], second_spy, runtime=runtime)
    assert second is not None
    assert second.status == "DENIED"
    assert second.failureReason == "rate_limited"
    assert second.attempts == 0
    assert (second_spy.connects, second_spy.calls) == (0, 0)
    assert second_spy.audit_rows(api["migrator"], ORG_A) == 2


@db
def test_concurrency_is_serialized_to_one(api: dict[str, Any]) -> None:
    source_id = _seed_source(
        api["migrator"], rate_per_minute=600, max_concurrency=1
    )
    runtime = RuntimeLimits()
    spy = EgressSpy(call_delay=0.1)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            _run(api, source_id, ["phishing"], spy, runtime=runtime)
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert not errors, errors
    assert spy.calls == 2
    assert spy.max_active_calls == 1
    assert spy.closes == 2
    assert spy.audit_rows(api["migrator"], ORG_A) == 2


@db
def test_over_limit_response_fails_without_retry(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"], max_attempts=3)
    spy = EgressSpy(
        response={"items": ["x" * (MAX_RESPONSE_BYTES + 1)]}
    )
    outcome = _run(api, source_id, ["phishing"], spy)
    assert outcome is not None
    assert outcome.status == "FAILED"
    assert outcome.failureReason == "response_too_large"
    assert outcome.attempts == 1
    assert spy.calls == 1


@db
def test_killed_terminal_status_is_supported(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    with api["migrator"].begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intel.mcp_egress_audit ("
                "id, customer_id, scope_key, source_id, tool, query_digest, "
                "destination_host, status, attempts, failure_reason) VALUES ("
                ":id, :customer, :scope, :source, 'search_reports', "
                "repeat('c', 64), 'intel.threadlinqs.com', 'KILLED', 1, "
                "'kill_switch')"
            ),
            {
                "id": uuid.uuid4(),
                "customer": ORG_A,
                "scope": f"customer:{ORG_A}",
                "source": source_id,
            },
        )
    response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/egress/audit",
        headers=_headers(api),
    )
    assert response.status_code == 200, response.text
    assert response.json()[0]["status"] == "KILLED"
    assert response.json()[0]["failureReason"] == "kill_switch"


def test_bounded_response_size_refuses_without_serializing() -> None:
    with pytest.raises(EgressPolicyError):
        bounded_response_size({"items": ["x" * (MAX_RESPONSE_BYTES + 1)]})
    assert bounded_response_size({"items": ["ok"]}) > 0


def test_retry_delay_is_capped_exponential() -> None:
    assert retry_delay(1) == 0.02
    assert retry_delay(2) == 0.04
    assert retry_delay(100) == 0.5


def test_token_bucket_meters_the_rate() -> None:
    now = [0.0]
    runtime = RuntimeLimits(clock=lambda: now[0], sleeper=lambda _: None)
    bucket = runtime.bucket(ORG_A, 60)
    assert all(bucket.acquire() for _ in range(60))
    assert bucket.acquire() is False
    now[0] += 1.0
    assert bucket.acquire() is True


@db
def test_audit_list_is_scoped_and_has_only_contract_fields(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(api["migrator"])
    spy = EgressSpy()
    _run(api, source_id, ["phishing"], spy)
    response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/egress/audit",
        headers=_headers(api),
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    assert len(rows) == 1
    assert set(rows[0]) == {
        "id",
        "customerId",
        "sourceId",
        "tool",
        "queryDigest",
        "destinationHost",
        "status",
        "bytesOut",
        "bytesIn",
        "attempts",
        "tlpDecision",
        "failureReason",
        "createdAt",
    }


@db
def test_a_foreign_scope_sees_zero_audit_rows(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    _run(api, source_id, ["phishing"], EgressSpy())
    with api["runtime"].connect() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        leaked = connection.execute(
            text(
                "SELECT count(*) FROM intel.authorized_egress_audit("
                "'customer:' || :b, CAST(:ids AS uuid[]))"
            ),
            {"b": str(ORG_B), "ids": [ORG_B]},
        ).scalar_one()
    assert leaked == 0


@db
def test_audit_is_immutable(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    _run(api, source_id, ["phishing"], EgressSpy())
    with api["migrator"].begin() as connection, pytest.raises(DBAPIError):
        connection.execute(
            text(
                "UPDATE intel.mcp_egress_audit SET status = 'KILLED' "
                "WHERE customer_id = :customer"
            ),
            {"customer": ORG_A},
        )


@db
def test_oversized_destination_host_hits_the_host_check(api: dict[str, Any]) -> None:
    """The audit payload is bounded per column; no unreachable aggregate CHECK."""
    source_id = _seed_source(api["migrator"])
    with api["migrator"].connect() as connection:
        connection.execute(text("SELECT 1"))
        transaction = connection.get_transaction()
        with pytest.raises(DBAPIError) as error, connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO intel.mcp_egress_audit ("
                    "id, customer_id, scope_key, source_id, tool, query_digest, "
                    "destination_host, status) VALUES ("
                    ":id, :customer, :scope, :source, 'search_reports', "
                    "repeat('a', 64), :host, 'OK')"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": ORG_A,
                    "scope": f"customer:{ORG_A}",
                    "source": source_id,
                    "host": "a" * 256,
                },
            )
        assert _sqlstate(error.value) == "23514"
        assert _constraint_name(error.value) == "ck_intel_egress_host"
        assert transaction is not None
        transaction.rollback()


@db
def test_unreachable_aggregate_size_check_is_not_shipped(
    api: dict[str, Any],
) -> None:
    with api["migrator"].connect() as connection:
        count = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM pg_constraint "
                    "WHERE conname = 'ck_intel_egress_size'"
                )
            ).scalar_one()
        )
    assert count == 0


@db
def test_foreign_audit_insert_is_42501(api: dict[str, Any]) -> None:
    source_id = _seed_source(api["migrator"])
    with api["runtime"].connect() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        transaction = connection.get_transaction()
        with pytest.raises(DBAPIError) as error, connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO intel.mcp_egress_audit ("
                    "id, customer_id, scope_key, source_id, tool, query_digest, "
                    "destination_host, status) VALUES ("
                    ":id, :customer, :scope, :source, 'search_reports', "
                    "repeat('b', 64), 'intel.threadlinqs.com', 'OK')"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": ORG_B,
                    "scope": f"customer:{ORG_B}",
                    "source": source_id,
                },
            )
        assert _sqlstate(error.value) == "42501"
        assert transaction is not None
        transaction.rollback()


@db
def test_a_source_without_egress_config_makes_zero_egress(
    api: dict[str, Any],
) -> None:
    source_id = _seed_source(
        api["migrator"],
        enabled=False,
        egress_enabled=False,
        allowlist=(),
    )
    spy = EgressSpy()
    assert _run(api, source_id, ["phishing"], spy) is None
    assert (spy.connects, spy.calls) == (0, 0)
    assert spy.audit_rows(api["migrator"], ORG_A) == 0


def test_query_preview_dto_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        QueryPreviewIn.model_validate({"terms": ["phishing"], "customerId": "x"})
