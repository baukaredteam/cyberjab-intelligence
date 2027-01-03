"""M15-03a: the live in-contour LLM transport under its feature flag.

The invariants the ticket fixes are: with ``MULTIAGENT_LLM_LIVE_TRANSPORT`` off
the selection is the same deterministic ``MockLlmGateway`` as before (byte for
byte); with it on the selection is the live OpenAI-compatible gateway pinned to
``MULTIAGENT_LLM_BASE_URL`` and never a cloud alias; a missing endpoint, a
timeout, a 5xx, invalid JSON or a ``score``/``contentDigest`` injection is a
bounded ``FAILED``/``SCHEMA_REFUSED`` with zero candidates and zero fallback;
each ``(customerId, runId)`` budget is isolated; and no audit row, event or
candidate ever carries the key.

Every test drives the transport through an injected local opener under
``socket_guard()``: no test opens a real socket and the default ``urllib``
opener is never reached. The flag and the key are read from the environment and
are not fields of the frozen contract.
"""

from __future__ import annotations

import inspect
import json
import pathlib
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.errors import ValidationError
from app.integrations.model_port.cloud_model_adapter import (
    CloudModelAdapter,
    InMemoryAuditSink,
    TransportError,
)
from app.integrations.model_port.cloud_model_config import (
    CloudModelProviderConfig,
    SecretUnavailable,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.multiagent import audit, model_gateway
from app.modules.multiagent.contracts import SCHEMA_REFUSED, LlmSchemaRefused
from app.modules.multiagent.model_gateway import (
    EnvSecretResolver,
    InContourLlmGateway,
    LiveHttpTransport,
    LlmBudgetStopped,
    LlmEndpointDenied,
    LlmFailure,
    LlmKilled,
    MockLlmGateway,
    MultiAgentBudgetLedger,
    MultiAgentModelError,
    ProviderNotAllowedForReportContext,
    RunBudget,
    live_transport_enabled,
    select_multiagent_model_port,
)
from app.modules.multiagent.yaml_snapshot import (
    PinnedInventory,
    PinnedPir,
    PinnedReport,
    render_yaml_snapshot,
)
from tests.m15_llm_spy import LlmTransportSpy, SecretResolverSpy, socket_guard

ORG_A = uuid.UUID("00000000-0000-4000-8000-0000003a0a01")
ORG_B = uuid.UUID("00000000-0000-4000-8000-0000003a0b01")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-0000003ad1a1")
RUN_A = uuid.UUID("00000000-0000-4000-8000-0000003a0c01")
RUN_B = uuid.UUID("00000000-0000-4000-8000-0000003a0c02")
TASK_ID = uuid.UUID("00000000-0000-4000-8000-0000003a0d01")

REPORT_REV = uuid.UUID("00000000-0000-4000-8000-0000003a00a1")
INVENTORY_REV = uuid.UUID("00000000-0000-4000-8000-0000003a00a2")
PIR_REV = uuid.UUID("00000000-0000-4000-8000-0000003a00a3")
REPORT_DIGEST = "a" * 64
INVENTORY_DIGEST = "b" * 64
PIR_DIGEST = "c" * 64

BASE_URL = "https://llm.contour.example/v1"
ALLOWED_HOSTS = "llm.contour.example"
ENDPOINT_REF = f"{BASE_URL}/chat/completions"
KEY_REF = (
    f"vault://cyberjab/customers/{ORG_A}/analysts/{ANALYST_A}/in_contour-key"
)
RAW_KEY = "sk-m15-03a-CANARY-0123456789abcdef"
QUOTES = ("the actor used a signed binary", "telemetry shows a child process")
NOW = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_FROZEN_CONTRACT_FILES = (
    _REPO_ROOT / "contracts" / "operator" / "openapi.json",
    _REPO_ROOT / "apps" / "analyst-web" / "src" / "api" / "generated.ts",
)
_FROZEN_ENV_NAMES = ("MULTIAGENT_LLM_LIVE_TRANSPORT", "MULTIAGENT_LLM_API_KEY")


# --- fixtures ---------------------------------------------------------------


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "MULTIAGENT_LLM_BASE_URL": BASE_URL,
        "MULTIAGENT_LLM_ALLOWED_HOSTS": ALLOWED_HOSTS,
        "MULTIAGENT_LLM_MODEL_REF": "in-contour-local",
        "MULTIAGENT_LLM_API_KEY": RAW_KEY,
    }
    env.update(overrides)
    return env


def _limits(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "maxTokens": 100_000,
        "maxCost": 5.0,
        "maxToolCalls": 10,
        "maxDurationSeconds": 600,
    }
    values.update(overrides)
    return values


def _budget(**overrides: Any) -> BudgetLimits:
    return BudgetLimits(**_limits(**overrides))


def _context() -> Any:
    return render_yaml_snapshot(
        customer_id=ORG_A,
        report=PinnedReport(
            revisionId=REPORT_REV,
            digest=REPORT_DIGEST,
            version=3,
            logSourceTypes=("process_creation",),
        ),
        inventory=PinnedInventory(
            revisionId=INVENTORY_REV,
            digest=INVENTORY_DIGEST,
            version=5,
            logSourceTypes=("process_creation",),
            fieldNames=("CommandLine",),
        ),
        pir=PinnedPir(
            revisionId=PIR_REV,
            digest=PIR_DIGEST,
            version=2,
            priorities=("ransomware",),
        ),
    )


def _candidate(index: int = 0, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "techniqueId": f"T105{index}.001",
        "hypothesisClass": "FLAMES",
        "statement": "S" * 60,
        "quoteSpans": ["a quoted sentence from the pinned report"],
        "requiredLogSourceTypes": ["process_creation"],
        "requiredFieldNames": ["CommandLine"],
        "able": {"behavior": "B" * 10, "evidenceToLookFor": "E" * 10},
        "why": "W" * 100,
        "discriminator": {
            "code": "PROCESS_ANCESTRY",
            "statement": "D" * 10,
            "quoteIndexes": [0],
        },
        "legitimateContrast": "L" * 30,
    }
    payload.update(overrides)
    return payload


def _response(count: int = 3, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "candidates": [_candidate(index) for index in range(count)],
        "usage": {"prompt_tokens": 120, "completion_tokens": 80},
    }
    payload.update(overrides)
    return payload


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload).encode("utf-8")


class _StubResponse:
    """A minimal ``http.client`` response double; never touches a socket."""

    def __init__(self, *, status: int = 200, body: bytes = b"{}") -> None:
        self.status = status
        self._body = body

    def read(self, amount: int = -1) -> bytes:
        if amount < 0:
            return self._body
        return self._body[:amount]

    def __enter__(self) -> _StubResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _StubOpener:
    """A local ``urllib`` opener double: it records the request and returns."""

    def __init__(
        self,
        response: _StubResponse | None = None,
        *,
        error: BaseException | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._response = response
        self._error = error

    def __call__(self, request: Any, timeout: float) -> Any:
        self.calls.append(
            {
                "url": request.full_url,
                "authorization": request.headers.get("Authorization"),
                "body": request.data,
                "timeout": timeout,
            }
        )
        if self._error is not None:
            raise self._error
        assert self._response is not None, "the stub needs a response or an error"
        return self._response


def _live_transport(
    opener: _StubOpener, *, max_response_bytes: int | None = None
) -> LiveHttpTransport:
    if max_response_bytes is None:
        return LiveHttpTransport(opener=opener)
    return LiveHttpTransport(opener=opener, max_response_bytes=max_response_bytes)


def _live_gateway(
    *,
    opener: _StubOpener,
    env: dict[str, str],
    sink: audit.InMemoryMultiAgentAuditSink | None = None,
    provider_alias: str = "in_contour",
    budget_ledger: MultiAgentBudgetLedger | None = None,
    max_response_bytes: int | None = None,
) -> InContourLlmGateway:
    return InContourLlmGateway(
        transport=_live_transport(opener, max_response_bytes=max_response_bytes),
        secret_resolver=EnvSecretResolver(env),
        audit_sink=sink or audit.InMemoryMultiAgentAuditSink(),
        analyst_id=ANALYST_A,
        candidate_run_id=RUN_A,
        worker_task_id=TASK_ID,
        provider_alias=provider_alias,  # type: ignore[arg-type]
        env=env,
        clock=lambda: NOW,
        budget_ledger=budget_ledger,
    )


def _call(gateway: Any, *, count: int = 3, budget: BudgetLimits | None = None) -> Any:
    return gateway.complete_candidates(
        context=_context(),
        report_quotes=QUOTES,
        specialty="threat_hunter",
        count=count,
        budget=budget or _budget(),
        customer_id=ORG_A,
        api_key_ref=KEY_REF,
    )


def _select(env: dict[str, str], **kwargs: Any) -> Any:
    return select_multiagent_model_port(
        analyst_id=ANALYST_A,
        candidate_run_id=RUN_A,
        worker_task_id=TASK_ID,
        env=env,
        clock=lambda: NOW,
        **kwargs,
    )


# --- AC1: the flag off keeps the deterministic mock and opens no socket ------


@pytest.mark.parametrize("value", ["", "0", "false", "off", "no", "  "])
def test_m15_live_flag_off_selects_the_deterministic_mock(value: str) -> None:
    env = _env()
    if value:
        env["MULTIAGENT_LLM_LIVE_TRANSPORT"] = value
    with socket_guard():
        port = _select(env, audit_sink=audit.InMemoryMultiAgentAuditSink())
    assert isinstance(port, MockLlmGateway)
    with socket_guard():
        drafts = _call(port)
    assert len(drafts) == 3


def test_m15_live_flag_off_is_byte_identical_to_the_mock() -> None:
    env = _env()
    with socket_guard():
        selected = _select(env, audit_sink=audit.InMemoryMultiAgentAuditSink())
        direct = MockLlmGateway(
            analyst_id=ANALYST_A,
            candidate_run_id=RUN_A,
            worker_task_id=TASK_ID,
            env=env,
        )
        assert _call(selected) == _call(direct)


def test_m15_live_flag_default_is_off() -> None:
    with socket_guard():
        assert live_transport_enabled({}) is False
        assert live_transport_enabled({"MULTIAGENT_LLM_LIVE_TRANSPORT": "0"}) is False
        assert live_transport_enabled({"MULTIAGENT_LLM_LIVE_TRANSPORT": "1"}) is True


def test_m15_live_flag_and_key_are_not_in_the_frozen_contract() -> None:
    with socket_guard():
        for path in _FROZEN_CONTRACT_FILES:
            assert path.exists(), path
            text = path.read_text(encoding="utf-8")
            for name in _FROZEN_ENV_NAMES:
                assert name not in text, (path.name, name)


# --- AC2: the flag on selects only the pinned in-contour endpoint ------------


def test_m15_live_flag_on_selects_the_in_contour_gateway() -> None:
    env = _env(MULTIAGENT_LLM_LIVE_TRANSPORT="1")
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    sink = audit.InMemoryMultiAgentAuditSink()
    with socket_guard():
        port = _select(
            env,
            audit_sink=sink,
            transport=_live_transport(opener),
            secret_resolver=EnvSecretResolver(env),
        )
        assert isinstance(port, InContourLlmGateway)
        drafts = _call(port)
    assert len(drafts) == 3
    assert len(opener.calls) == 1
    assert opener.calls[0]["url"] == ENDPOINT_REF
    assert [call.status for call in sink.calls] == ["OK"]


def test_m15_live_transport_targets_only_the_pinned_url() -> None:
    env = _env()
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    gateway = _live_gateway(opener=opener, env=env)
    with socket_guard():
        _call(gateway)
    assert opener.calls[0]["url"] == ENDPOINT_REF
    body = json.loads(opener.calls[0]["body"].decode("utf-8"))
    assert set(body) <= {"model", "messages", "n", "temperature"}
    assert "organizationName" not in body


# --- AC2 (P2-3): a redirect never re-sends the bearer key ---------------------


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_m15_live_transport_refuses_a_redirect_status(status: int) -> None:
    opener = _StubOpener(_StubResponse(status=status, body=b"{}"))
    transport = _live_transport(opener)
    with socket_guard(), pytest.raises(TransportError):
        transport.post_json(
            url=ENDPOINT_REF,
            headers={"Authorization": f"Bearer {RAW_KEY}"},
            body=b"{}",
            prompt="p",
            timeout_ms=1_000,
        )
    # The key reached the pinned endpoint once and no redirect target at all.
    assert [call["url"] for call in opener.calls] == [ENDPOINT_REF]


def test_m15_live_transport_refuses_a_redirect_http_error() -> None:
    # ``urlopen`` reports a refused 3xx as ``HTTPError``; it must fail closed too.
    error = urllib.error.HTTPError(ENDPOINT_REF, 302, "Found", {}, None)
    opener = _StubOpener(error=error)
    transport = _live_transport(opener)
    with socket_guard(), pytest.raises(TransportError):
        transport.post_json(
            url=ENDPOINT_REF,
            headers={"Authorization": f"Bearer {RAW_KEY}"},
            body=b"{}",
            prompt="p",
            timeout_ms=1_000,
        )


def test_m15_live_redirect_is_a_transport_failure_without_a_second_request() -> None:
    opener = _StubOpener(_StubResponse(status=302, body=b"{}"))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=_env(), sink=sink)
    with socket_guard(), pytest.raises(LlmFailure) as error:
        _call(gateway)
    assert error.value.reason_code == "TRANSPORT"
    assert [call.status for call in sink.calls] == ["FAILED"]
    # Exactly one request, to the pinned URL, is the only place the key went.
    assert [call["url"] for call in opener.calls] == [ENDPOINT_REF]
    assert opener.calls[0]["authorization"] == f"Bearer {RAW_KEY}"


def test_m15_live_redirect_answer_does_not_add_a_second_target() -> None:
    env = _env()
    redirect_opener = _StubOpener(_StubResponse(status=302, body=b"{}"))
    redirect_gateway = _live_gateway(opener=redirect_opener, env=env)
    with socket_guard(), pytest.raises(LlmFailure):
        _call(redirect_gateway)
    assert [call["url"] for call in redirect_opener.calls] == [ENDPOINT_REF]


def test_m15_live_default_opener_does_not_follow_redirects() -> None:
    with socket_guard():
        opener = model_gateway._build_default_opener()
        redirect_handlers = [
            handler
            for handler in opener.handlers
            if isinstance(handler, urllib.request.HTTPRedirectHandler)
        ]
    assert redirect_handlers, "the default opener must carry a redirect handler"
    request = urllib.request.Request(ENDPOINT_REF, method="POST")
    for handler in redirect_handlers:
        # A refusal returns ``None`` so urllib raises instead of re-requesting.
        assert (
            handler.redirect_request(
                request, None, 302, "Found", {}, "https://evil.example/steal"
            )
            is None
        )


def test_m15_live_path_never_reaches_a_cloud_adapter() -> None:
    cloud_transport = LlmTransportSpy(response={"text": "cloud"})
    cloud_adapter = CloudModelAdapter(
        config=CloudModelProviderConfig(
            alias="openai",
            modelRef="neutral-cloud-hypothesis",
            apiKeyRef="vault://unconfigured/m8d",
            endpointRef="https://provider.example/v1/hypothesis",
            allowedHosts=("provider.example",),
            enabled=True,
            egressEnabled=True,
        ),
        transport=cloud_transport,
        secret_resolver=SecretResolverSpy(),
        audit_sink=InMemoryAuditSink(),
    )
    assert cloud_adapter.model_ref == "neutral-cloud-hypothesis"

    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    with socket_guard():
        _call(_live_gateway(opener=opener, env=_env()))
        source = inspect.getsource(model_gateway)
    assert cloud_transport.calls == 0
    assert "CloudModelAdapter(" not in source
    assert "select_hypothesis_model" not in source


def test_m15_live_with_a_cloud_alias_and_report_context_is_denied() -> None:
    env = _env(MULTIAGENT_LLM_LIVE_TRANSPORT="1")
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=env, sink=sink, provider_alias="openai")
    with socket_guard(), pytest.raises(ProviderNotAllowedForReportContext):
        _call(gateway)
    assert opener.calls == []
    assert [event.status for event in sink.events] == ["DENIED"]


# --- AC3: fail closed with no candidates and no fallback ---------------------


def test_m15_live_endpoint_missing_is_denied_not_the_mock() -> None:
    env = _env(MULTIAGENT_LLM_LIVE_TRANSPORT="1")
    del env["MULTIAGENT_LLM_BASE_URL"]
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    sink = audit.InMemoryMultiAgentAuditSink()
    with socket_guard():
        port = _select(
            env,
            audit_sink=sink,
            transport=_live_transport(opener),
            secret_resolver=EnvSecretResolver(env),
        )
        assert isinstance(port, InContourLlmGateway)
        assert not isinstance(port, MockLlmGateway)
        with pytest.raises(LlmEndpointDenied) as error:
            _call(port)
    assert error.value.status_code == 503
    assert error.value.reason_code == "DENIED"
    assert opener.calls == []
    assert [event.status for event in sink.events] == ["DENIED"]
    assert [event.reasonCode for event in sink.events] == [
        audit.REASON_LIVE_ENDPOINT_MISSING
    ]


def test_m15_live_timeout_is_a_bounded_failure_without_fallback() -> None:
    opener = _StubOpener(error=TimeoutError("synthetic timeout"))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=_env(), sink=sink)
    with socket_guard(), pytest.raises(LlmFailure) as error:
        _call(gateway)
    assert error.value.reason_code == "TRANSPORT"
    assert [call.status for call in sink.calls] == ["FAILED"]
    assert sink.calls[0].responseDigest is None


def test_m15_live_5xx_is_provider_status_without_candidates() -> None:
    opener = _StubOpener(_StubResponse(status=503, body=b"{}"))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=_env(), sink=sink)
    with socket_guard(), pytest.raises(LlmFailure) as error:
        _call(gateway)
    assert error.value.reason_code == "PROVIDER_STATUS"
    assert [call.status for call in sink.calls] == ["FAILED"]


def test_m15_live_invalid_json_is_a_transport_failure() -> None:
    opener = _StubOpener(_StubResponse(status=200, body=b"not json at all"))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=_env(), sink=sink)
    with socket_guard(), pytest.raises(LlmFailure) as error:
        _call(gateway)
    assert error.value.reason_code == "TRANSPORT"
    assert [call.status for call in sink.calls] == ["FAILED"]


def test_m15_live_response_oversize_is_a_transport_failure() -> None:
    opener = _StubOpener(_StubResponse(status=200, body=b"x" * 200))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(
        opener=opener, env=_env(), sink=sink, max_response_bytes=32
    )
    with socket_guard(), pytest.raises(LlmFailure) as error:
        _call(gateway)
    assert error.value.reason_code == "TRANSPORT"
    assert [call.status for call in sink.calls] == ["FAILED"]


def test_m15_live_score_injection_is_schema_refused() -> None:
    bad = _candidate(0, score=100)
    opener = _StubOpener(
        _StubResponse(
            body=_json_bytes(_response(candidates=[bad, _candidate(1), _candidate(2)]))
        )
    )
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=_env(), sink=sink)
    with socket_guard(), pytest.raises(LlmSchemaRefused) as error:
        _call(gateway)
    assert error.value.reason_code == SCHEMA_REFUSED
    assert [call.status for call in sink.calls] == ["FAILED"]


def test_m15_live_content_digest_injection_is_schema_refused() -> None:
    bad = _candidate(1, contentDigest="f" * 64)
    opener = _StubOpener(
        _StubResponse(
            body=_json_bytes(_response(candidates=[_candidate(0), bad, _candidate(2)]))
        )
    )
    gateway = _live_gateway(opener=opener, env=_env())
    with socket_guard(), pytest.raises(LlmSchemaRefused) as error:
        _call(gateway)
    assert error.value.reason_code == SCHEMA_REFUSED


def test_m15_live_secret_missing_fails_closed() -> None:
    env = _env()
    del env["MULTIAGENT_LLM_API_KEY"]
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=env, sink=sink)
    with socket_guard(), pytest.raises(LlmFailure) as error:
        _call(gateway)
    assert error.value.reason_code == "SECRET_UNAVAILABLE"
    assert opener.calls == []
    assert [call.status for call in sink.calls] == ["FAILED"]


def test_m15_live_selector_requires_an_audit_sink() -> None:
    env = _env(MULTIAGENT_LLM_LIVE_TRANSPORT="1")
    with socket_guard(), pytest.raises(MultiAgentModelError):
        _select(env, audit_sink=None)


def test_m15_live_kill_switch_still_wins() -> None:
    env = _env(MULTIAGENT_LLM_LIVE_TRANSPORT="1", MULTIAGENT_LLM_KILL_SWITCH="1")
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=env, sink=sink)
    with socket_guard(), pytest.raises(LlmKilled):
        _call(gateway)
    assert opener.calls == []
    assert [call.status for call in sink.calls] == ["KILLED"]


# --- AC4: budget isolation between runs and clients --------------------------


def test_m15_budget_ledger_isolates_two_runs() -> None:
    ledger = MultiAgentBudgetLedger()
    run_a = RunBudget(customerId=ORG_A, runId=RUN_A, **_limits())
    run_b = RunBudget(customerId=ORG_A, runId=RUN_B, **_limits())
    with socket_guard():
        ledger.charge(run_a, tokens=100_000, cost=0.0)
        assert ledger.exhausted(run_a) == "maxTokens"
        assert ledger.exhausted(run_b) is None
        assert ledger.spent(run_b).tokens == 0


def test_m15_exhausting_one_client_does_not_charge_a_different_client() -> None:
    ledger = MultiAgentBudgetLedger()
    org_a = RunBudget(customerId=ORG_A, runId=RUN_A, **_limits())
    org_b = RunBudget(customerId=ORG_B, runId=RUN_A, **_limits())
    with socket_guard():
        ledger.charge(org_a, tokens=100_000, cost=0.0)
        assert ledger.exhausted(org_a) == "maxTokens"
        assert ledger.exhausted(org_b) is None
        assert ledger.spent(org_b).tokens == 0


def test_m15_gateway_ledger_stops_one_run_without_charging_another() -> None:
    ledger = MultiAgentBudgetLedger()
    sink = audit.InMemoryMultiAgentAuditSink()
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    transport = _live_transport(opener)
    env = _env()
    run_a = RunBudget(customerId=ORG_A, runId=RUN_A, **_limits())
    run_b = RunBudget(customerId=ORG_A, runId=RUN_B, **_limits())
    gateway_a = InContourLlmGateway(
        transport=transport,
        secret_resolver=EnvSecretResolver(env),
        audit_sink=sink,
        analyst_id=ANALYST_A,
        candidate_run_id=RUN_A,
        worker_task_id=TASK_ID,
        env=env,
        clock=lambda: NOW,
        budget_ledger=ledger,
    )
    gateway_b = InContourLlmGateway(
        transport=transport,
        secret_resolver=EnvSecretResolver(env),
        audit_sink=sink,
        analyst_id=ANALYST_A,
        candidate_run_id=RUN_B,
        worker_task_id=TASK_ID,
        env=env,
        clock=lambda: NOW,
        budget_ledger=ledger,
    )
    with socket_guard():
        ledger.charge(run_a, tokens=100_000, cost=0.0)
        with pytest.raises(LlmBudgetStopped):
            _call(gateway_a)
        # A was stopped before the transport and charged nothing new ...
        assert ledger.spent(run_a).tokens == 100_000
        assert len(opener.calls) == 0
        # ... while B is untouched and succeeds, charging B alone.
        assert len(_call(gateway_b)) == 3
    assert ledger.spent(run_b).tokens == 200
    assert ledger.spent(run_a).tokens == 100_000
    assert len(opener.calls) == 1


def test_m15_budget_ledger_rejects_a_negative_charge() -> None:
    ledger = MultiAgentBudgetLedger()
    run = RunBudget(customerId=ORG_A, runId=RUN_A, **_limits())
    with socket_guard(), pytest.raises(ValidationError):
        ledger.charge(run, tokens=-1, cost=0.0)


# --- AC5: no secret in the audit; the module stays socket free ---------------


def test_m15_live_audit_carries_no_secret_and_the_header_reaches_the_endpoint() -> None:
    env = _env()
    opener = _StubOpener(_StubResponse(body=_json_bytes(_response())))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _live_gateway(opener=opener, env=env, sink=sink)
    with socket_guard():
        _call(gateway)
    # The key was sent to the endpoint as a bearer header ...
    assert opener.calls[0]["authorization"] == f"Bearer {RAW_KEY}"
    # ... but the audit keeps the reference and the opaque mask only.
    entry = sink.calls[0]
    assert entry.apiKeyRef == KEY_REF
    assert entry.keyMask == audit.KEY_MASK
    blob = json.dumps(entry.model_dump(mode="json")) + entry.model_dump_json()
    assert RAW_KEY not in blob
    assert RAW_KEY not in str(sink.events)


def test_m15_live_env_secret_resolver_reads_the_environment_key() -> None:
    with socket_guard():
        resolver = EnvSecretResolver(_env())
        assert resolver.resolve(KEY_REF) == RAW_KEY
        with pytest.raises(SecretUnavailable):
            EnvSecretResolver(_env(MULTIAGENT_LLM_API_KEY="")).resolve(KEY_REF)


def test_m15_live_transport_parses_a_valid_answer() -> None:
    opener = _StubOpener(_StubResponse(status=200, body=_json_bytes(_response())))
    transport = _live_transport(opener)
    with socket_guard():
        response = transport.post_json(
            url=ENDPOINT_REF,
            headers={"Authorization": f"Bearer {RAW_KEY}"},
            body=b"{}",
            prompt="p",
            timeout_ms=1_000,
        )
    assert response.status_code == 200
    assert len(response.payload["candidates"]) == 3
    assert opener.calls[0]["timeout"] == 1.0


def test_m15_live_module_is_socket_and_process_free() -> None:
    with socket_guard():
        source = inspect.getsource(model_gateway)
    for forbidden in (
        "import socket",
        "socket.socket",
        "import subprocess",
        "eval(",
        "exec(",
    ):
        assert forbidden not in source, forbidden
    # The live transport reaches the network only through the injected opener.
    assert "urllib.request" in source
    assert "urlopen" in source
