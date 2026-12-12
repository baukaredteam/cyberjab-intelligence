"""The agent pool and hypothesis bridge are live HTTP wiring.

Both routes are additive to the frozen contract and delegate to the real
components without changing the existing transaction or the human gate.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request

from app.core.auth import Identity
from app.core.config import AppEnv, AuthMode, Settings
from app.core.errors import ServiceUnavailableError
from app.interfaces.analyst_api import agent_routes
from app.main import create_app
from app.modules.agents import runs
from app.modules.agents.hypothesis_bridge import (
    HypothesisProposalOut,
    HypothesisProposalRequest,
)

CUSTOMER = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
WORKER = uuid.UUID("33333333-3333-3333-3333-333333333333")
FEED_ITEM = uuid.UUID("44444444-4444-4444-4444-444444444444")
REF = "vault://cyberjab/tests/analyst-key"
LIMITS = {
    "maxTokens": 2000,
    "maxCost": 1.0,
    "maxToolCalls": 2,
    "maxDurationSeconds": 60,
}


def _identity() -> Identity:
    return Identity(
        user_id=USER,
        email="analyst@cyberjab.local",
        display_name="Analyst",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER,),
    )


def _request(state: Any) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [],
            "app": SimpleNamespace(state=state),
        }
    )


class _Session:
    def __init__(self) -> None:
        self.committed = False
        self.scope: list[tuple[str, str]] = []

    def __enter__(self) -> _Session:
        return self

    def __exit__(self, *_: object) -> bool:
        return False

    def execute(self, _: object, params: dict[str, Any] | None = None) -> None:
        if params is not None:
            self.scope.append((str(params["key"]), str(params["value"])))

    def commit(self) -> None:
        self.committed = True


class _Pool:
    def __init__(self) -> None:
        self.calls = 0

    async def submit(self, function: Any) -> Any:
        self.calls += 1
        return function()


def _run_body() -> runs.RunRequest:
    return runs.RunRequest(
        workerId=WORKER,
        inputDigest="a" * 64,
        expectedDefinitionVersion=1,
    )


def _agent_run() -> runs.AgentRunOut:
    return runs.AgentRunOut(
        id=uuid.uuid4(),
        customerId=CUSTOMER,
        workerId=WORKER,
        inputDigest="a" * 64,
        promptVersion=1,
        model="neutral-analyst-model",
        toolCalls=[],
        tokens=0,
        cost=0.0,
        status="completed",
        reason="proposal only",
        resultDigest=None,
        createdAt=datetime.now(UTC),
    )


def test_pooled_route_runs_on_its_own_session_through_the_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _Pool()
    worker_session = _Session()
    state = SimpleNamespace(
        agent_pool=pool,
        session_factory=lambda: worker_session,
        agent_executor_factory=None,
    )
    calls: list[object] = []

    def fake_request_run(*args: Any, **kwargs: Any) -> runs.AgentRunOut:
        calls.append((args, kwargs))
        return _agent_run()

    monkeypatch.setattr(agent_routes.runs, "request_run", fake_request_run)
    out = asyncio.run(
        agent_routes.request_pooled_run(
            CUSTOMER, _run_body(), _request(state), _identity()
        )
    )
    assert pool.calls == 1
    assert worker_session.committed is True
    assert len(calls) == 1
    assert out.status == "completed"


def test_pooled_route_scopes_the_worker_session_to_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _Pool()
    worker_session = _Session()
    state = SimpleNamespace(
        agent_pool=pool,
        session_factory=lambda: worker_session,
        agent_executor_factory=None,
    )
    monkeypatch.setattr(
        agent_routes.runs, "request_run", lambda *args, **kwargs: _agent_run()
    )

    asyncio.run(
        agent_routes.request_pooled_run(
            CUSTOMER, _run_body(), _request(state), _identity()
        )
    )

    assert worker_session.scope == [
        ("app.user_id", str(USER)),
        ("app.customer_ids", str(CUSTOMER)),
    ]


def test_pooled_route_fails_closed_without_a_pool() -> None:
    state = SimpleNamespace(
        agent_pool=None, session_factory=None, agent_executor_factory=None
    )
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(
            agent_routes.request_pooled_run(
                CUSTOMER, _run_body(), _request(state), _identity()
            )
        )


def test_bridge_factory_uses_the_per_call_analyst_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def fake_model(*args: Any, **kwargs: Any) -> Any:
        seen.append(str(kwargs["api_key_ref"]))
        return object()

    monkeypatch.setattr(
        agent_routes, "build_analyst_hypothesis_model", fake_model
    )
    bridge = agent_routes.build_hypothesis_bridge(
        _request(SimpleNamespace()),
        _identity(),
        cast(Any, object()),
        api_key_ref=REF,
    )
    assert bridge.model_factory is not None
    bridge.model_factory(REF)
    assert seen == [REF]


def test_hypothesis_route_passes_the_caller_key_and_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _Bridge:
        def propose(self, **kwargs: Any) -> HypothesisProposalOut:
            captured.update(kwargs)
            return HypothesisProposalOut(
                id=uuid.uuid4(),
                customerId=CUSTOMER,
                feedItemId=FEED_ITEM,
                reportId=uuid.uuid4(),
                promptVersion=2,
                model="neutral-analyst-model",
                createdAt=datetime.now(UTC),
            )

    monkeypatch.setattr(
        agent_routes.analyst_keys,
        "key_ref_for_run",
        lambda *args, **kwargs: REF,
    )
    monkeypatch.setattr(
        agent_routes.workers,
        "worker_row",
        lambda *args, **kwargs: {"definition_version": 2, "limits": LIMITS},
    )
    executors: list[dict[str, Any]] = []

    def fake_bridge(*args: Any, **kwargs: Any) -> _Bridge:
        executors.append(kwargs)
        return _Bridge()

    monkeypatch.setattr(agent_routes, "build_hypothesis_bridge", fake_bridge)
    session = _Session()
    body = HypothesisProposalRequest(
        workerId=WORKER,
        feedItemId=FEED_ITEM,
        expectedDefinitionVersion=2,
        inputDigest="b" * 64,
    )
    out = agent_routes.propose_hypothesis_from_feed(
        CUSTOMER, body, _request(SimpleNamespace()), _identity(), cast(Any, session)
    )
    assert out.status == "PROPOSED"
    assert captured["api_key_ref"] == REF
    assert captured["author_id"] == USER
    assert captured["scope_key"] == f"customer:{CUSTOMER}"
    assert executors and executors[0]["api_key_ref"] == REF
    assert executors[0]["budget"] is not None
    assert session.committed is True


def test_the_new_routes_are_in_the_frozen_openapi_contract() -> None:
    settings = Settings(  # type: ignore[call-arg]
        app_env=AppEnv.TEST, auth_mode=AuthMode.MOCK, _env_file=None
    )
    paths = create_app(settings).openapi()["paths"]
    agent = "/api/analyst/v1/customers/{customer_id}/agents"
    published = {
        (f"{agent}/definitions/{{definition_id}}/enabled", "get"),
        (f"{agent}/definitions/{{definition_id}}/enabled", "post"),
        (f"{agent}/sessions", "get"),
        (f"{agent}/sessions", "post"),
        (f"{agent}/sessions/{{session_id}}", "get"),
        (f"{agent}/runs/pooled", "post"),
        (f"{agent}/hypotheses/from-feed", "post"),
        ("/api/analyst/v1/customers/{customer_id}/analyst-keys", "post"),
        ("/api/analyst/v1/customers/{customer_id}/analyst-keys/rotate", "post"),
        ("/api/analyst/v1/customers/{customer_id}/analyst-keys/me", "get"),
    }
    for path, method in published:
        assert path in paths, path
        assert method in paths[path], (path, method)
