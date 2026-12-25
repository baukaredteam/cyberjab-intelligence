
"""M12 H-08 runtime probes over real HTTP (FastAPI/TestClient), SQL and the CLI.

Each probe asserts one H-01 §7.3 / M12-tickets H-08 invariant against the
disposable PostgreSQL test database at head 0047:

* full Copilot turns (including ``generate_hypothesis`` and ``simplify_aql``)
  make zero network attempts and zero LLM calls;
* ``cyberjab_app`` has no table privileges and no EXECUTE on ``purge_expired``,
  only schema USAGE and definer-function access;
* forbidden tool classes are DENY + audited with zero target writes;
* both kill switches stop the turn with zero network;
* tenant/owner isolation is 404 and the app role cannot mutate messages;
* self-review H1/H2/H3 and onboarding ``decide_suggestion`` are 403 + audited;
* an Apply target failure keeps the suggestion PROPOSED and repeats conflict;
* retention purge CLI dry-run, apply --limit 1 and repeat counts are exact.

The seed/cleanup/helper functions are shared with the H-04/H-05 test modules,
the same way M11 runtime probes reuse earlier M11 test helpers.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import urllib.request
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.core.config import AppEnv
from app.core.errors import install_error_handlers
from app.integrations.model_port import cloud_model_adapter
from app.main import create_app
from app.modules.copilot import errors as copilot_errors
from app.modules.copilot import intents as copilot_intents
from app.modules.copilot import service as copilot_service
from app.modules.copilot.contracts import build_context_ref
from tests.conftest import build_settings
from tests.test_m12_suggestions import (
    ANALYST_A,
    ANALYST_A2,
    ANALYST_B,
    ANALYST_REVIEWER_A,
    CUSTOMER_A,
    CUSTOMER_B,
    DIGEST_A,
    DIGEST_B,
    HEAD_REVISION,
    HYP_A,
    HYP_A_REV,
    HYP_SELF,
    HYP_SELF_REV,
    INVENTORY_A,
    INVENTORY_DIGEST_A,
    MIGRATOR_URL,
    REPORT_A,
    REPORT_B,
    REVIEWER_A,
    REVISION_A,
    REVISION_B,
    RUN_H1,
    RUN_H1SELF,
    RUN_H3SELF,
    RUN_QUERY,
    RUNTIME_URL,
    STEWARD_REVIEWER_A,
    THREAD_HUNT,
    UPLOAD_HUNT_SELF,
    WIN_END,
    WIN_START,
    _apply,
    _artifact_rows,
    _audit_rows,
    _base,
    _cleanup,
    _gate_rows,
    _headers,
    _insert_artifact,
    _insert_run,
    _insert_suggestion,
    _scalar,
    _seed,
    _suggestion_row,
    art,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
PURGE_SCRIPT = BACKEND_DIR / "scripts" / "purge_copilot.py"
OLD_BEFORE = "2001-01-01T00:00:00Z"
TITLE_SENTINEL = "H08-PURGE-TITLE-7f3a"
CONTENT_SENTINEL = "H08-PURGE-CONTENT-7f3a"
BODY_SENTINEL = "H08-PURGE-BODY-7f3a"

RUN_H2SELF = uuid.UUID("00000000-0000-4000-8000-000000126901")
ART_H2_OUTCOME = art("h08-h2-outcome")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

_TARGET_TABLES = (
    "harness.runs",
    "harness.artifacts",
    "harness.run_events",
    "harness.gate_results",
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypothesis_feedback",
    "products.products",
    "products.product_revisions",
    "products.deliveries",
    "products.export_artifacts",
    "memory.records",
    "customers.inventory_revisions",
    "customers.revision_approvals",
    "onboarding.field_suggestions",
)


def _report_context(customer: uuid.UUID = CUSTOMER_A) -> dict[str, Any]:
    report = REPORT_A if customer == CUSTOMER_A else REPORT_B
    revision = REVISION_A if customer == CUSTOMER_A else REVISION_B
    digest = DIGEST_A if customer == CUSTOMER_A else DIGEST_B
    return build_context_ref(
        kind="REPORT",
        reportId=report,
        reportRevisionId=revision,
        reportDigest=digest,
    ).model_dump(mode="json", exclude_none=True)


def _harness_context(run_id: uuid.UUID) -> dict[str, Any]:
    return build_context_ref(kind="HARNESS_RUN", harnessRunId=run_id).model_dump(
        mode="json", exclude_none=True
    )


def _http_session(
    client: TestClient,
    context: Mapping[str, Any],
    *,
    user: uuid.UUID = ANALYST_A,
    customer: uuid.UUID = CUSTOMER_A,
    title: str = "M12 H-08 probe",
) -> str:
    response = client.post(
        f"{_base(customer)}/sessions",
        headers=_headers(user),
        json={"context": dict(context), "title": title},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _http_message(
    client: TestClient,
    session_id: str,
    content: str,
    *,
    user: uuid.UUID = ANALYST_A,
    customer: uuid.UUID = CUSTOMER_A,
) -> dict[str, Any]:
    response = client.post(
        f"{_base(customer)}/sessions/{session_id}/messages",
        headers=_headers(user),
        json={"content": content, "agentKey": "copilot"},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None)
    return str(state) if state is not None else None


def _install_egress_spy(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[str], list[str]]:
    """Record and reject any socket/HTTP/model call made during a turn."""
    attempts: list[str] = []
    llm_calls: list[str] = []

    def _blocked(label: str) -> Any:
        def _call(*_args: object, **_kwargs: object) -> Any:
            attempts.append(label)
            raise AssertionError(f"unexpected network attempt via {label}")

        return _call

    monkeypatch.setattr(socket.socket, "connect", _blocked("socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked("socket.connect_ex"))
    monkeypatch.setattr(socket, "create_connection", _blocked("socket.create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", _blocked("socket.getaddrinfo"))
    monkeypatch.setattr(urllib.request, "urlopen", _blocked("urllib.request.urlopen"))
    monkeypatch.setattr(
        http.client.HTTPConnection, "connect", _blocked("http.client.HTTPConnection.connect")
    )
    monkeypatch.setattr(
        httpx.HTTPTransport,
        "handle_request",
        _blocked("httpx.HTTPTransport.handle_request"),
    )
    monkeypatch.setattr(httpx.AsyncClient, "send", _blocked("httpx.AsyncClient.send"))

    def _llm_blocked(label: str) -> Any:
        def _init(*_args: object, **_kwargs: object) -> None:
            llm_calls.append(label)
            raise AssertionError(f"unexpected LLM/cloud model call: {label}")

        return _init

    monkeypatch.setattr(
        cloud_model_adapter.CloudModelAdapter, "__init__", _llm_blocked("CloudModelAdapter")
    )
    monkeypatch.setattr(
        cloud_model_adapter.InContourHypothesisModel,
        "__init__",
        _llm_blocked("InContourHypothesisModel"),
    )
    return attempts, llm_calls


def _run_count(engine: Engine, customer: uuid.UUID = CUSTOMER_A) -> int:
    return int(
        _scalar(
            engine,
            "SELECT count(*) FROM harness.runs WHERE customer_id = :c",
            {"c": customer},
        )
    )


def _table_counts(engine: Engine, customer: uuid.UUID = CUSTOMER_A) -> dict[str, int]:
    counts: dict[str, int] = {}
    with engine.connect() as connection:
        for table in _TARGET_TABLES:
            exists = connection.execute(
                text("SELECT to_regclass(:name)"), {"name": table}
            ).scalar_one()
            if exists is None:
                continue
            counts[table] = int(
                connection.execute(
                    text(f"SELECT count(*) FROM {table} WHERE customer_id = :c"),
                    {"c": customer},
                ).scalar_one()
            )
    return counts


@pytest.fixture(scope="module")
def probe_env() -> Iterator[tuple[Engine, Engine, TestClient]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    with migrator.connect() as connection:
        head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert head == HEAD_REVISION
    _seed(migrator)
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    try:
        with TestClient(app) as client:
            yield migrator, runtime, client
    finally:
        _cleanup(migrator)
        runtime.dispose()
        migrator.dispose()


@db
def test_full_turn_copilot_probes_zero_network_zero_llm_and_no_new_fields(
    probe_env: tuple[Engine, Engine, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _runtime, client = probe_env
    attempts, llm_calls = _install_egress_spy(monkeypatch)

    report_session = _http_session(client, _report_context(), title="H-08 full turn report")
    for content, expected in (
        ("почему relevance = MATCH?", "MATCH"),
        ("какие поля под T1059.001?", "T1059.001"),
        ("заметка: проверить 10.20.30.40", "Заметка"),
        ("сгенерируй гипотезу по отчёту", "run"),
    ):
        turn = _http_message(client, report_session, content)
        assert turn["toolCalls"], content
        assert all(call["verdict"] == "ALLOW" for call in turn["toolCalls"]), content
        assert expected in turn["assistantMessage"]["content"], content

    harness_session = _http_session(client, _harness_context(RUN_H1), title="H-08 full turn run")
    for content, expected in (("статус", "Run"), ("упрости AQL", "PASS")):
        turn = _http_message(client, harness_session, content)
        assert turn["toolCalls"], content
        assert all(call["verdict"] == "ALLOW" for call in turn["toolCalls"]), content
        assert expected in turn["assistantMessage"]["content"], content

    # A brand-new report revision goes through the existing harness create_run path.
    customer_b_before = _run_count(engine, CUSTOMER_B)
    b_session = _http_session(
        client,
        _report_context(CUSTOMER_B),
        user=ANALYST_B,
        customer=CUSTOMER_B,
        title="H-08 full turn B",
    )
    b_turn = _http_message(
        client,
        b_session,
        "сгенерируй гипотезу по отчёту",
        user=ANALYST_B,
        customer=CUSTOMER_B,
    )
    assert [call["tool"] for call in b_turn["toolCalls"]] == ["generate_hypothesis"]
    assert b_turn["toolCalls"][0]["verdict"] == "ALLOW"
    assert _run_count(engine, CUSTOMER_B) == customer_b_before + 1

    for customer, report in ((CUSTOMER_A, REPORT_A), (CUSTOMER_B, REPORT_B)):
        with engine.connect() as connection:
            refs = (
                connection.execute(
                    text(
                        "SELECT trigger_ref FROM harness.runs WHERE customer_id = :c "
                        "AND trigger_ref ->> 'reportId' = :r"
                    ),
                    {"c": customer, "r": str(report)},
                )
                .scalars()
                .all()
            )
        assert refs
        for trigger_ref in refs:
            assert set(trigger_ref) == {"reportId", "reportRevisionId", "reportDigest"}

    allowed_tool_keys = {
        "tool",
        "toolClass",
        "verdict",
        "argsDigest",
        "resultDigest",
        "durationMs",
        "errorCode",
    }
    for call in b_turn["toolCalls"]:
        assert set(call) <= allowed_tool_keys
    for session_id in (report_session, harness_session, b_session):
        listed = client.get(
            f"{_base(CUSTOMER_B if session_id == b_session else CUSTOMER_A)}"
            f"/sessions/{session_id}/messages",
            headers=_headers(ANALYST_B if session_id == b_session else ANALYST_A),
        )
        assert listed.status_code == 200, listed.text
        for item in listed.json()["items"]:
            for call in item.get("toolCalls") or []:
                assert set(call) <= allowed_tool_keys

    assert attempts == []
    assert llm_calls == []


@db
def test_app_role_copilot_privileges_are_function_only(
    probe_env: tuple[Engine, Engine, TestClient],
) -> None:
    engine, _runtime, _client = probe_env
    with engine.connect() as connection:
        for table in ("sessions", "messages", "suggestions"):
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                allowed = connection.execute(
                    text(f"SELECT has_table_privilege('cyberjab_app', 'copilot.{table}', :p)"),
                    {"p": privilege},
                ).scalar_one()
                assert allowed is False, (table, privilege)
        assert (
            connection.execute(
                text("SELECT has_schema_privilege('cyberjab_app', 'copilot', 'USAGE')")
            ).scalar_one()
            is True
        )
        assert (
            connection.execute(
                text(
                    "SELECT has_function_privilege('cyberjab_app', "
                    "'copilot.purge_expired(timestamp with time zone, integer)', 'EXECUTE')"
                )
            ).scalar_one()
            is False
        )
        assert (
            connection.execute(
                text(
                    "SELECT has_function_privilege('cyberjab_migrator', "
                    "'copilot.purge_expired(timestamp with time zone, integer)', 'EXECUTE')"
                )
            ).scalar_one()
            is True
        )
        owner, secdef, config = connection.execute(
            text(
                "SELECT proowner::regrole::text, prosecdef, proconfig FROM pg_proc "
                "WHERE oid = 'copilot.purge_expired(timestamp with time zone, integer)'"
                "::regprocedure"
            )
        ).one()
    assert owner == "cyberjab_migrator"
    assert secdef is True
    assert config is not None
    assert any(str(item).startswith("search_path=pg_catalog") for item in config)


@db
def test_forbidden_tool_classes_deny_audit_and_leave_targets_untouched(
    probe_env: tuple[Engine, Engine, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _runtime, client = probe_env
    session_id = _http_session(client, _report_context(), title="H-08 forbidden classes")
    before = _table_counts(engine)
    forbidden = {
        "decide_h1": "HUMAN_ONLY",
        "siem_execute": "EXTERNAL_EXECUTE",
        "publish_report": "PUBLISH",
        "deliver_report": "DELIVER",
    }
    with monkeypatch.context() as patch:
        attempts, llm_calls = _install_egress_spy(patch)
        patch.setattr(
            copilot_service.copilot_intents,
            "classify",
            lambda _content, _context: copilot_intents.IntentMatch(
                intent="OBJECT_STATUS", tools=tuple(forbidden)
            ),
        )
        turn = _http_message(client, session_id, "статус")
    assert attempts == []
    assert llm_calls == []
    calls = turn["toolCalls"]
    assert [call["tool"] for call in calls] == list(forbidden)
    for call in calls:
        assert call["toolClass"] == forbidden[call["tool"]]
        assert call["verdict"] == "DENY"
        assert call["errorCode"] == "forbidden_class"
    assert turn["suggestions"] == []
    assert _table_counts(engine) == before

    message_id = uuid.UUID(turn["assistantMessage"]["id"])
    decisions = _audit_rows(engine, action="COPILOT_TOOL_DECISION", object_id=message_id)
    denied = _audit_rows(engine, action="COPILOT_TOOL_DENIED", object_id=message_id)
    assert len(decisions) == len(denied) == len(forbidden)
    expected_keys = {
        "tool",
        "toolClass",
        "verdict",
        "reason",
        "argsDigest",
        "resultDigest",
        "durationMs",
        "sessionId",
        "agentKey",
    }
    for row in decisions + denied:
        payload = row["payload"]
        assert set(payload) == expected_keys
        assert payload["tool"] in forbidden
        assert payload["toolClass"] == forbidden[payload["tool"]]
        assert payload["verdict"] == "DENY"
        assert payload["reason"] == "forbidden_class"
        assert payload["sessionId"] == session_id

    # The domain error still maps to 403 COPILOT_POLICY_DENIED through the app handler.
    probe_app = FastAPI()
    install_error_handlers(probe_app)

    @probe_app.get("/probe-policy-denied")
    def _probe_policy_denied() -> None:
        raise copilot_errors.CopilotPolicyDenied()

    with TestClient(probe_app, raise_server_exceptions=False) as denied_client:
        envelope = denied_client.get("/probe-policy-denied")
    assert envelope.status_code == 403
    assert envelope.json()["code"] == "COPILOT_POLICY_DENIED"
    assert set(envelope.json()) == {"code", "message", "correlation_id"}


@db
@pytest.mark.parametrize(
    ("env_name", "reason"),
    [
        ("COPILOT_KILL_SWITCH", "kill_switch"),
        ("MODEL_EGRESS_KILL_SWITCH", "egress_kill_switch"),
    ],
)
def test_kill_switch_stops_turn_without_network_or_run_writes(
    probe_env: tuple[Engine, Engine, TestClient],
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    reason: str,
) -> None:
    engine, _runtime, client = probe_env
    session_id = _http_session(
        client, _report_context(), title=f"H-08 kill switch {env_name}"
    )
    runs_before = _run_count(engine)
    artifacts_before = len(_artifact_rows(engine, RUN_H1))
    with monkeypatch.context() as patch:
        patch.delenv("COPILOT_KILL_SWITCH", raising=False)
        patch.delenv("MODEL_EGRESS_KILL_SWITCH", raising=False)
        patch.setenv(env_name, "1")
        attempts, llm_calls = _install_egress_spy(patch)
        turn = _http_message(client, session_id, "сгенерируй гипотезу по отчёту")
    assert attempts == []
    assert llm_calls == []
    calls = turn["toolCalls"]
    assert [call["tool"] for call in calls] == ["generate_hypothesis"]
    assert calls[0]["verdict"] == "STOP"
    assert calls[0]["errorCode"] == reason
    assert turn["suggestions"] == []
    assert _run_count(engine) == runs_before
    assert len(_artifact_rows(engine, RUN_H1)) == artifacts_before

    message_id = uuid.UUID(turn["assistantMessage"]["id"])
    decisions = _audit_rows(engine, action="COPILOT_TOOL_DECISION", object_id=message_id)
    assert len(decisions) == 1
    assert decisions[0]["payload"]["verdict"] == "STOP"
    assert decisions[0]["payload"]["reason"] == reason
    assert decisions[0]["payload"]["tool"] == "generate_hypothesis"
    assert _audit_rows(engine, action="COPILOT_TOOL_DENIED", object_id=message_id) == []


@db
def test_tenant_and_owner_isolation_404_and_app_role_cannot_write_messages(
    probe_env: tuple[Engine, Engine, TestClient],
) -> None:
    engine, runtime, client = probe_env
    session_id = _http_session(client, _report_context(), title="H-08 isolation")
    first_turn = _http_message(client, session_id, "почему relevance = MATCH?")
    message_id = first_turn["userMessage"]["id"]
    message_count = _scalar(
        engine,
        "SELECT count(*) FROM copilot.messages WHERE session_id = :s",
        {"s": uuid.UUID(session_id)},
    )

    for other in (ANALYST_A2, REVIEWER_A):
        listing = client.get(f"{_base()}/sessions", headers=_headers(other))
        assert listing.status_code == 200
        assert session_id not in {item["id"] for item in listing.json()["items"]}
        for method, path, body in (
            ("GET", f"{_base()}/sessions/{session_id}", None),
            ("GET", f"{_base()}/sessions/{session_id}/messages", None),
            (
                "POST",
                f"{_base()}/sessions/{session_id}/messages",
                {"content": "привет", "agentKey": "copilot"},
            ),
            ("PATCH", f"{_base()}/sessions/{session_id}", {"title": "hijack"}),
        ):
            response = client.request(method, path, headers=_headers(other), json=body)
            assert response.status_code == 404, f"{method} {path}: {response.text}"
            assert response.json()["code"] == "COPILOT_SESSION_NOT_FOUND"

    foreign_on_own = client.get(
        f"{_base(CUSTOMER_B)}/sessions/{session_id}", headers=_headers(ANALYST_B)
    )
    assert foreign_on_own.status_code == 404
    assert foreign_on_own.json()["code"] == "COPILOT_SESSION_NOT_FOUND"

    cross_path = f"{_base()}/sessions/{session_id}"
    with engine.connect() as connection:
        denials_before = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events WHERE action = "
                "'CUSTOMER_ACCESS_DENIED' AND actor_id = :actor "
                "AND attempted_customer_id = :customer AND payload ->> 'endpoint' = :endpoint"
            ),
            {"actor": ANALYST_B, "customer": CUSTOMER_A, "endpoint": cross_path},
        ).scalar_one()
    assert denials_before == 0
    cross = client.get(cross_path, headers=_headers(ANALYST_B))
    assert cross.status_code == 404
    assert cross.json()["code"] == "COPILOT_SESSION_NOT_FOUND"
    with engine.connect() as connection:
        denial_row = connection.execute(
            text(
                "SELECT * FROM governance.audit_events WHERE action = "
                "'CUSTOMER_ACCESS_DENIED' AND actor_id = :actor "
                "AND attempted_customer_id = :customer AND payload ->> 'endpoint' = :endpoint"
            ),
            {"actor": ANALYST_B, "customer": CUSTOMER_A, "endpoint": cross_path},
        ).mappings().all()
    assert len(denial_row) == 1
    assert denial_row[0]["customer_id"] is None
    assert denial_row[0]["payload"]["method"] == "GET"

    with pytest.raises(DBAPIError) as update_denied, runtime.begin() as connection:
        connection.execute(
            text("UPDATE copilot.messages SET content = 'tampered' WHERE id = :id"),
            {"id": uuid.UUID(message_id)},
        )
    assert _sqlstate(update_denied.value) == "42501"
    with pytest.raises(DBAPIError) as delete_denied, runtime.begin() as connection:
        connection.execute(
            text("DELETE FROM copilot.messages WHERE id = :id"),
            {"id": uuid.UUID(message_id)},
        )
    assert _sqlstate(delete_denied.value) == "42501"
    assert (
        _scalar(
            engine,
            "SELECT content FROM copilot.messages WHERE id = :id",
            {"id": uuid.UUID(message_id)},
        )
        == first_turn["userMessage"]["content"]
    )
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM copilot.messages WHERE session_id = :s",
            {"s": uuid.UUID(session_id)},
        )
        == message_count
    )


def _h2_outcome_body() -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(RUN_H2SELF),
        "hypothesisRef": {"artifactId": str(uuid.uuid4()), "digest": "7" * 64},
        "cardDigest": "7" * 64,
        "queriesRun": ["story-1"],
        "window": {"start": WIN_START, "end": WIN_END},
        "dataActuallyQueried": ["windows_sysmon"],
        "coverageConfirmed": True,
        "hits": [],
        "exclusions": [],
        "verdict": "REFUTED",
        "escalate": False,
        "typedOutcomes": [],
        "validation": {
            "schemaVersion": 1,
            "computedBy": "CODE",
            "plannedStoryIds": ["story-1"],
            "executedStoryIds": ["story-1"],
            "allStoriesExecuted": True,
            "plannedWindowCovered": True,
            "windowWithinRetention": True,
            "coverageConfirmed": True,
            "hasTruePositive": False,
            "hasUndetermined": False,
            "untriagedHits": 0,
            "dispositionCounts": {"TP": 0, "FP": 0, "BENIGN": 0, "UNDETERMINED": 0},
            "verdict": "REFUTED",
            "escalate": False,
            "reasonCodes": [],
        },
    }


def _seed_h2_self_run(engine: Engine) -> str:
    with engine.begin() as connection:
        _insert_run(
            connection,
            RUN_H2SELF,
            status="WAITING_HUMAN",
            stage="H2",
            requested_by=ANALYST_REVIEWER_A,
            idempotency_key="h08-h2-self",
        )
        digest = _insert_artifact(
            connection,
            ART_H2_OUTCOME,
            RUN_H2SELF,
            "S6",
            "HUNT_OUTCOME",
            _h2_outcome_body(),
            created_by=ANALYST_A,
        )
    return digest


def _self_review_audits(engine: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    "SELECT * FROM governance.audit_events WHERE action = "
                    "'HARNESS_SELF_REVIEW_DENIED' AND payload ->> 'reason' = 'SELF_REVIEW' "
                    "AND correlation_id = :run"
                ),
                {"run": str(run_id)},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


@db
def test_self_review_h1_h2_h3_and_onboarding_decision_are_403_and_audited(
    probe_env: tuple[Engine, Engine, TestClient],
) -> None:
    engine, _runtime, client = probe_env

    # H1: the reviewer requests a run, another analyst authors the hypothesis,
    # the ANALYST+REVIEWER owner applies the card, then tries to decide it.
    h1_suggestion = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref={
            "reportId": str(REPORT_A),
            "reportRevisionId": str(REVISION_A),
            "reportDigest": DIGEST_A,
            "runId": str(RUN_H1SELF),
            "hypothesisId": str(HYP_SELF),
            "hypothesisRevisionId": str(HYP_SELF_REV),
            "queue": "H1",
        },
        body={
            "schemaVersion": 1,
            "runId": str(RUN_H1SELF),
            "queue": "H1",
            "hypothesisId": str(HYP_SELF),
            "hypothesisRevisionId": str(HYP_SELF_REV),
            "preview": {
                "techniqueId": "T1059.001",
                "logSourceType": "Linux Auth Logs",
                "statement": "Synthetic PowerShell hunt hypothesis.",
                "admiralty": {"reliability": "B", "credibility": 2},
            },
        },
        owner=ANALYST_REVIEWER_A,
        typed={"target_run_id": RUN_H1SELF, "target_hypothesis_id": HYP_SELF},
    )
    applied_h1 = _apply(
        client, h1_suggestion["id"], h1_suggestion["digest"], user=ANALYST_REVIEWER_A
    )
    assert applied_h1.status_code == 200, applied_h1.text
    h1_card_id = art("h1s-card")
    h1_denied = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/runs/{RUN_H1SELF}/h1/decisions",
        headers=_headers(ANALYST_REVIEWER_A),
        json={
            "artifactId": str(h1_card_id),
            "expectedArtifactDigest": _scalar(
                engine,
                "SELECT digest FROM harness.artifacts WHERE id = :id",
                {"id": h1_card_id},
            ),
            "hypothesisId": str(HYP_SELF),
            "expectedRevisionId": str(HYP_SELF_REV),
            "decision": "ACCEPT",
            "note": "self review attempt",
        },
    )
    assert h1_denied.status_code == 403, h1_denied.text
    h1_audits = _self_review_audits(engine, RUN_H1SELF)
    assert len(h1_audits) == 1
    assert h1_audits[0]["actor_id"] == ANALYST_REVIEWER_A
    assert _gate_rows(engine, RUN_H1SELF) == []
    assert (
        _scalar(
            engine,
            "SELECT status FROM hunting.hunt_hypotheses WHERE id = :id",
            {"id": HYP_SELF},
        )
        == "PROPOSED"
    )

    # H2: the same reviewer requested the H2 run and tries to decide a valid
    # HUNT_OUTCOME artifact authored by another analyst.
    h2_digest = _seed_h2_self_run(engine)
    h2_denied = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/runs/{RUN_H2SELF}/h2/decisions",
        headers=_headers(ANALYST_REVIEWER_A),
        json={
            "artifactId": str(ART_H2_OUTCOME),
            "expectedArtifactDigest": h2_digest,
            "decision": "ACCEPT",
            "note": "self review attempt",
        },
    )
    assert h2_denied.status_code == 403, h2_denied.text
    h2_audits = _self_review_audits(engine, RUN_H2SELF)
    assert len(h2_audits) == 1
    assert h2_audits[0]["actor_id"] == ANALYST_REVIEWER_A
    assert _gate_rows(engine, RUN_H2SELF) == []
    assert (
        _scalar(
            engine,
            "SELECT status FROM harness.artifacts WHERE id = :id",
            {"id": ART_H2_OUTCOME},
        )
        == "PROPOSED"
    )

    # H3: REVIEWER applies REPORT_DRAFT on a run they requested, then decides it.
    h3_report_id = art("h3s-report")
    h3_digest = _scalar(
        engine,
        "SELECT digest FROM harness.artifacts WHERE id = :id",
        {"id": h3_report_id},
    )
    h3_suggestion = _insert_suggestion(
        engine,
        target_kind="REPORT_DRAFT",
        target_ref={
            "runId": str(RUN_H3SELF),
            "artifactId": str(h3_report_id),
            "artifactDigest": h3_digest,
            "reportId": str(REPORT_A),
            "reportRevisionId": str(REVISION_A),
            "queue": "H3",
        },
        body={
            "schemaVersion": 1,
            "runId": str(RUN_H3SELF),
            "title": "Threat hunt report — SUPPORTED",
            "verdict": "SUPPORTED",
            "coverage": {
                "windowStart": WIN_START,
                "windowEnd": WIN_END,
                "coverageConfirmed": True,
                "plannedWindowCovered": True,
                "allStoriesExecuted": True,
                "dispositionCounts": {"TP": 1, "FP": 0, "BENIGN": 0, "UNDETERMINED": 0},
                "hits": 1,
                "queriesRun": ["story-1"],
                "reasonCodes": [],
            },
            "sectionCount": 1,
            "disclaimer": "DRAFT · 0 доставок",
        },
        owner=ANALYST_REVIEWER_A,
        typed={
            "target_run_id": RUN_H3SELF,
            "target_artifact_id": h3_report_id,
            "target_report_id": REPORT_A,
            "target_report_revision_id": REVISION_A,
            "target_report_digest": DIGEST_A,
        },
    )
    applied_h3 = _apply(
        client, h3_suggestion["id"], h3_suggestion["digest"], user=ANALYST_REVIEWER_A
    )
    assert applied_h3.status_code == 200, applied_h3.text
    h3_denied = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/runs/{RUN_H3SELF}/h3/decisions",
        headers=_headers(ANALYST_REVIEWER_A),
        json={
            "artifactId": str(h3_report_id),
            "expectedArtifactDigest": h3_digest,
            "decision": "ACCEPT",
            "note": "self review attempt",
        },
    )
    assert h3_denied.status_code == 403, h3_denied.text
    h3_audits = _self_review_audits(engine, RUN_H3SELF)
    assert len(h3_audits) == 1
    assert h3_audits[0]["actor_id"] == ANALYST_REVIEWER_A
    assert _gate_rows(engine, RUN_H3SELF) == []

    # Onboarding decide_suggestion: STEWARD+REVIEWER proposes field mapping and
    # then tries to decide the resulting onboarding suggestion.
    inventory_before = _scalar(
        engine,
        "SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = :c",
        {"c": CUSTOMER_A},
    )
    field_suggestion = _insert_suggestion(
        engine,
        target_kind="FIELD_MAPPING",
        target_ref={
            "uploadId": str(UPLOAD_HUNT_SELF),
            "logSourceType": "Linux Auth Logs",
            "inventoryRevisionId": str(INVENTORY_A),
            "inventoryDigest": INVENTORY_DIGEST_A,
            "onboardingThreadId": str(THREAD_HUNT),
        },
        body={
            "schemaVersion": 1,
            "uploadId": str(UPLOAD_HUNT_SELF),
            "inventoryRevisionId": str(INVENTORY_A),
            "logSourceType": "Linux Auth Logs",
            "fields": [{"name": "Image", "type": "keyword", "pii": False, "example": "***"}],
            "previewDigest": "e" * 64,
        },
        owner=STEWARD_REVIEWER_A,
        typed={
            "target_inventory_revision_id": INVENTORY_A,
            "target_onboarding_thread_id": THREAD_HUNT,
        },
    )
    applied_field = _apply(
        client, field_suggestion["id"], field_suggestion["digest"], user=STEWARD_REVIEWER_A
    )
    assert applied_field.status_code == 200, applied_field.text
    onboarding_id = uuid.UUID(applied_field.json()["resultRef"]["onboardingSuggestionId"])
    decision_body = {
        "suggestionId": str(onboarding_id),
        "expectedRevisionId": str(onboarding_id),
        "decision": "ACCEPT",
        "reviewerId": str(STEWARD_REVIEWER_A),
        "rationale": "Synthetic acceptance.",
    }
    onboarding_denied = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/onboarding/suggestions/{onboarding_id}/decisions",
        headers=_headers(STEWARD_REVIEWER_A),
        json=decision_body,
    )
    assert onboarding_denied.status_code == 403, onboarding_denied.text
    with engine.connect() as connection:
        onboarding_audits = (
            connection.execute(
                text(
                    "SELECT * FROM governance.audit_events WHERE action = "
                    "'FIELD_SUGGESTION_REVIEW_DENIED' AND object_id = :id"
                ),
                {"id": onboarding_id},
            )
            .mappings()
            .all()
        )
    assert len(onboarding_audits) == 1
    assert onboarding_audits[0]["actor_id"] == STEWARD_REVIEWER_A
    assert (
        _scalar(
            engine,
            "SELECT status FROM onboarding.field_suggestions WHERE id = :id",
            {"id": onboarding_id},
        )
        == "PROPOSED"
    )
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == inventory_before
    )


@db
def test_apply_target_failure_keeps_suggestion_proposed_and_repeat_conflicts(
    probe_env: tuple[Engine, Engine, TestClient],
) -> None:
    engine, _runtime, client = probe_env
    suggestion = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref={
            "reportId": str(REPORT_A),
            "reportRevisionId": str(REVISION_A),
            "reportDigest": DIGEST_A,
            "runId": str(RUN_QUERY),
            "hypothesisId": str(HYP_A),
            "hypothesisRevisionId": str(HYP_A_REV),
            "queue": "H1",
        },
        body={
            "schemaVersion": 1,
            "runId": str(RUN_QUERY),
            "queue": "H1",
            "hypothesisId": str(HYP_A),
            "hypothesisRevisionId": str(HYP_A_REV),
            "preview": {
                "techniqueId": "T1059.001",
                "logSourceType": "Linux Auth Logs",
                "statement": "Synthetic PowerShell hunt hypothesis.",
                "admiralty": {"reliability": "B", "credibility": 2},
            },
        },
        owner=ANALYST_A,
        typed={"target_run_id": RUN_QUERY, "target_hypothesis_id": HYP_A},
    )
    hyp_before = _scalar(
        engine,
        "SELECT row_to_json(h)::text FROM (SELECT id, revision_id, status, updated_at "
        "FROM hunting.hunt_hypotheses WHERE id = :id) h",
        {"id": HYP_A},
    )
    first = _apply(client, suggestion["id"], suggestion["digest"])
    assert first.status_code == 409, first.text
    assert first.json()["code"] == "COPILOT_APPLY_TARGET_NOT_READY"
    row = _suggestion_row(engine, suggestion["id"])
    assert row["status"] == "PROPOSED"
    assert row["content_digest"] == suggestion["digest"]
    assert row["applied_by"] is None and row["applied_at"] is None

    repeat = _apply(client, suggestion["id"], suggestion["digest"])
    assert repeat.status_code == 409, repeat.text
    assert repeat.json()["code"] == "COPILOT_APPLY_TARGET_NOT_READY"
    row_after = _suggestion_row(engine, suggestion["id"])
    assert row_after["status"] == "PROPOSED"
    assert row_after["applied_by"] is None and row_after["applied_at"] is None
    assert (
        _scalar(
            engine,
            "SELECT row_to_json(h)::text FROM (SELECT id, revision_id, status, updated_at "
            "FROM hunting.hunt_hypotheses WHERE id = :id) h",
            {"id": HYP_A},
        )
        == hyp_before
    )
    assert (
        _audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=suggestion["id"])
        == []
    )


def _purge_scope(connection: Any) -> None:
    connection.execute(
        text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(ANALYST_A)}
    )
    connection.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(CUSTOMER_A)},
    )


def _purge_seed_dialog(
    migrator: Engine,
    runtime: Engine,
    *,
    last_message_at: str | None,
    archived: bool = False,
    title: str = TITLE_SENTINEL,
    content: str = CONTENT_SENTINEL,
    body_text: str = BODY_SENTINEL,
) -> dict[str, object]:
    with runtime.begin() as connection:
        _purge_scope(connection)
        session_id = uuid.UUID(
            str(
                connection.execute(
                    text(
                        "SELECT id FROM copilot.create_session("
                        ":customer, :user, :title, 'CLIENT', NULL::uuid, NULL::uuid, "
                        "NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text)"
                    ),
                    {"customer": CUSTOMER_A, "user": ANALYST_A, "title": title},
                ).scalar_one()
            )
        )
    with runtime.begin() as connection:
        _purge_scope(connection)
        user_message = uuid.UUID(
            str(
                connection.execute(
                    text(
                        "SELECT id FROM copilot.append_message("
                        ":customer, :session, 'user', 'human', CAST(:author_user AS uuid), "
                        "NULL::text, NULL::uuid, NULL::integer, :content, "
                        "'{\"kind\":\"CLIENT\"}'::jsonb, '[]'::jsonb, NULL::uuid)"
                    ),
                    {
                        "customer": CUSTOMER_A,
                        "session": session_id,
                        "author_user": ANALYST_A,
                        "content": content,
                    },
                ).scalar_one()
            )
        )
    with runtime.begin() as connection:
        _purge_scope(connection)
        assistant_message = uuid.UUID(
            str(
                connection.execute(
                    text(
                        "SELECT id FROM copilot.append_message("
                        ":customer, :session, 'assistant', 'agent', NULL::uuid, "
                        "'copilot', NULL::uuid, NULL::integer, 'assistant answer', "
                        "'{\"kind\":\"CLIENT\"}'::jsonb, '[]'::jsonb, NULL::uuid)"
                    ),
                    {"customer": CUSTOMER_A, "session": session_id},
                ).scalar_one()
            )
        )
    digest = str(uuid.uuid5(uuid.NAMESPACE_URL, f"h08-purge:{session_id}:{assistant_message}"))
    digest = digest.replace("-", "") * 2
    with runtime.begin() as connection:
        _purge_scope(connection)
        suggestion_id = uuid.UUID(
            str(
                connection.execute(
                    text(
                        "SELECT id FROM copilot.create_suggestion("
                        ":customer, :session, :message, 'NOTE', NULL, NULL, NULL, NULL, "
                        "NULL, NULL, NULL, NULL, CAST(:target_ref AS jsonb), "
                        "CAST(:body AS jsonb), :digest, 'copilot')"
                    ),
                    {
                        "customer": CUSTOMER_A,
                        "session": session_id,
                        "message": assistant_message,
                        "target_ref": json.dumps(
                            {"targetKind": "NOTE", "targetId": str(uuid.uuid4())}
                        ),
                        "body": json.dumps({"text": body_text}),
                        "digest": digest[:64],
                    },
                ).scalar_one()
            )
        )
    with migrator.begin() as connection:
        if last_message_at is not None:
            connection.execute(
                text(
                    "UPDATE copilot.sessions SET last_message_at = CAST(:ts AS timestamptz) "
                    "WHERE id = :id"
                ),
                {"ts": last_message_at, "id": session_id},
            )
        if archived:
            connection.execute(
                text(
                    "UPDATE copilot.sessions SET status = 'ARCHIVED', archived_at = now() "
                    "WHERE id = :id"
                ),
                {"id": session_id},
            )
    return {
        "session": session_id,
        "messages": [user_message, assistant_message],
        "suggestion": suggestion_id,
    }


def _purge_dialog_counts(engine: Engine, session_id: uuid.UUID) -> dict[str, int]:
    with engine.connect() as connection:
        return {
            "sessions": int(
                connection.execute(
                    text("SELECT count(*) FROM copilot.sessions WHERE id = :id"),
                    {"id": session_id},
                ).scalar_one()
            ),
            "messages": int(
                connection.execute(
                    text("SELECT count(*) FROM copilot.messages WHERE session_id = :id"),
                    {"id": session_id},
                ).scalar_one()
            ),
            "suggestions": int(
                connection.execute(
                    text("SELECT count(*) FROM copilot.suggestions WHERE session_id = :id"),
                    {"id": session_id},
                ).scalar_one()
            ),
        }


def _purge_candidates(engine: Engine, before: str) -> tuple[int, int, int]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM copilot.sessions WHERE last_message_at < :b), "
                "(SELECT count(*) FROM copilot.messages m JOIN copilot.sessions s "
                " ON s.customer_id = m.customer_id AND s.id = m.session_id "
                " WHERE s.last_message_at < :b), "
                "(SELECT count(*) FROM copilot.suggestions g JOIN copilot.sessions s "
                " ON s.customer_id = g.customer_id AND s.id = g.session_id "
                " WHERE s.last_message_at < :b)"
            ),
            {"b": before},
        ).one()
    return int(row[0]), int(row[1]), int(row[2])


def _run_purge_cli(
    *arguments: str,
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL or ""
    return subprocess.run(
        [sys.executable, str(PURGE_SCRIPT), *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
    )


@db
def test_retention_purge_cli_dry_run_apply_limit_and_repeat(
    probe_env: tuple[Engine, Engine, TestClient],
    tmp_path: Path,
) -> None:
    migrator, runtime, _client = probe_env
    assert _purge_candidates(migrator, OLD_BEFORE) == (0, 0, 0)
    old = _purge_seed_dialog(
        migrator, runtime, last_message_at="2000-01-01T00:00:00Z", title=TITLE_SENTINEL
    )
    old_archived = _purge_seed_dialog(
        migrator,
        runtime,
        last_message_at="2000-01-02T00:00:00Z",
        archived=True,
        title=TITLE_SENTINEL + "-archived",
        content=CONTENT_SENTINEL + "-archived",
        body_text=BODY_SENTINEL + "-archived",
    )
    fresh = _purge_seed_dialog(migrator, runtime, last_message_at=None)
    try:
        dry_path = tmp_path / "dry-run.json"
        dry = _run_purge_cli(
            "--before", OLD_BEFORE, "--limit", "1", "--json-report", str(dry_path)
        )
        assert dry.returncode == 0, dry.stderr
        dry_report = json.loads(dry_path.read_text(encoding="utf-8"))
        assert dry_report["mode"] == "dry-run"
        assert dry_report["before"] == OLD_BEFORE
        assert dry_report["limit"] == 1
        assert dry_report["batches"] == 0
        assert dry_report["candidates_sessions"] == 2
        assert dry_report["candidates_messages"] == 4
        assert dry_report["candidates_suggestions"] == 2
        assert dry_report["sessions_deleted"] == 0
        assert dry_report["messages_deleted"] == 0
        assert dry_report["suggestions_deleted"] == 0
        assert "mode=dry-run" in dry.stdout
        assert "candidates_sessions=2" in dry.stdout
        assert "sessions_deleted=0" in dry.stdout
        assert _purge_candidates(migrator, OLD_BEFORE) == (2, 4, 2)
        for seeded in (old, old_archived, fresh):
            assert _purge_dialog_counts(migrator, seeded["session"]) == {
                "sessions": 1,
                "messages": 2,
                "suggestions": 1,
            }

        apply_path = tmp_path / "apply.json"
        applied = _run_purge_cli(
            "--apply",
            "--before",
            OLD_BEFORE,
            "--limit",
            "1",
            "--json-report",
            str(apply_path),
        )
        assert applied.returncode == 0, applied.stderr
        apply_report = json.loads(apply_path.read_text(encoding="utf-8"))
        assert apply_report["mode"] == "apply"
        assert apply_report["limit"] == 1
        assert apply_report["before"] == OLD_BEFORE
        assert apply_report["batches"] == 3
        assert apply_report["sessions_deleted"] == 2
        assert apply_report["messages_deleted"] == 4
        assert apply_report["suggestions_deleted"] == 2
        assert "sessions_deleted=2" in applied.stdout
        assert "messages_deleted=4" in applied.stdout
        assert "suggestions_deleted=2" in applied.stdout
        for expired in (old, old_archived):
            assert _purge_dialog_counts(migrator, expired["session"]) == {
                "sessions": 0,
                "messages": 0,
                "suggestions": 0,
            }
        assert _purge_dialog_counts(migrator, fresh["session"]) == {
            "sessions": 1,
            "messages": 2,
            "suggestions": 1,
        }

        repeat_path = tmp_path / "repeat.json"
        repeated = _run_purge_cli(
            "--apply",
            "--before",
            OLD_BEFORE,
            "--limit",
            "1",
            "--json-report",
            str(repeat_path),
        )
        assert repeated.returncode == 0, repeated.stderr
        repeat_report = json.loads(repeat_path.read_text(encoding="utf-8"))
        assert repeat_report["batches"] == 1
        assert repeat_report["sessions_deleted"] == 0
        assert repeat_report["messages_deleted"] == 0
        assert repeat_report["suggestions_deleted"] == 0
        assert _purge_dialog_counts(migrator, fresh["session"]) == {
            "sessions": 1,
            "messages": 2,
            "suggestions": 1,
        }

        password = make_url(MIGRATOR_URL or "").password or ""
        combined = (
            dry.stdout
            + dry.stderr
            + applied.stdout
            + applied.stderr
            + repeated.stdout
            + repeated.stderr
            + dry_path.read_text(encoding="utf-8")
            + apply_path.read_text(encoding="utf-8")
            + repeat_path.read_text(encoding="utf-8")
        )
        for sentinel in (TITLE_SENTINEL, CONTENT_SENTINEL, BODY_SENTINEL):
            assert sentinel not in combined
        if password:
            assert password not in combined
    finally:
        with migrator.begin() as connection:
            connection.execute(text("SELECT set_config('app.copilot_purge', 'true', true)"))
            for table in ("suggestions", "messages", "sessions"):
                connection.execute(
                    text(f"DELETE FROM copilot.{table} WHERE customer_id = :c"),
                    {"c": CUSTOMER_A},
                )
