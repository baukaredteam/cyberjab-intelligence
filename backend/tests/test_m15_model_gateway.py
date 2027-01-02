"""M15-03: the in-contour LLM gateway, its egress/budget audit and skills context.

The invariants the ticket fixes are: the kill-switch and the endpoint pin fire
*before* any secret read or transport call, a cloud provider alias never sees a
report/YAML/PIR context, the model answer is refused unless it is the closed
``LlmCandidateDraft`` set (3-5 candidates, no tool/function output), every
attempt writes digest/counters/ref/mask only, the budget stops before the next
call, and only APPROVED pinned skills of the same tenant reach the context.

Every non-database test runs under ``socket_guard()``: the gateway is proved
socket-free. Database cases for the SQL audit sink and the skills loader are
skipped when ``TEST_DATABASE_URL*`` is unset; a skip is a truthful PARTIAL,
never a pass.
"""

from __future__ import annotations

import inspect
import json
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import ForbiddenError
from app.integrations.model_port.cloud_model_adapter import (
    CloudModelAdapter,
    InMemoryAuditSink,
)
from app.integrations.model_port.cloud_model_config import CloudModelProviderConfig
from app.modules.agents.workers import BudgetLimits
from app.modules.multiagent import audit, model_gateway, skills_context
from app.modules.multiagent.contracts import SCHEMA_REFUSED, LlmSchemaRefused
from app.modules.multiagent.model_gateway import (
    DEFAULT_PRICE_TABLE,
    InContourLlmGateway,
    LlmBudgetStopped,
    LlmEndpointDenied,
    LlmFailure,
    LlmKilled,
    LlmRequestInvalid,
    MockLlmGateway,
    ProviderNotAllowedForReportContext,
    assert_provider_allowed,
    has_structured_output,
)
from app.modules.multiagent.yaml_snapshot import (
    PinnedInventory,
    PinnedPir,
    PinnedReport,
    render_yaml_snapshot,
)
from tests.m15_llm_spy import LlmTransportSpy, SecretResolverSpy, socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0049"

ORG_A = uuid.UUID("00000000-0000-4000-8000-0000003a0a01")
ORG_B = uuid.UUID("00000000-0000-4000-8000-0000003a0b01")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-0000003ad1a1")
RUN_ID = uuid.UUID("00000000-0000-4000-8000-0000003a0c01")
TASK_ID = uuid.UUID("00000000-0000-4000-8000-0000003a0d01")
SKILL_APPROVED = uuid.UUID("00000000-0000-4000-8000-0000003a0e01")
SKILL_PENDING = uuid.UUID("00000000-0000-4000-8000-0000003a0e02")

REPORT_REV = uuid.UUID("00000000-0000-4000-8000-0000003a00a1")
INVENTORY_REV = uuid.UUID("00000000-0000-4000-8000-0000003a00a2")
PIR_REV = uuid.UUID("00000000-0000-4000-8000-0000003a00a3")
REPORT_DIGEST = "a" * 64
INVENTORY_DIGEST = "b" * 64
PIR_DIGEST = "c" * 64
SKILL_DIGEST = "d" * 64

BASE_URL = "https://llm.contour.example/v1"
ALLOWED_HOSTS = "llm.contour.example"
ENDPOINT_REF = f"{BASE_URL}/chat/completions"
KEY_REF = (
    f"vault://cyberjab/customers/{ORG_A}/analysts/{ANALYST_A}/in_contour-key"
)
RAW_KEY = "sk-m15-CANARY-0123456789abcdef"
QUOTES = ("the actor used a signed binary", "telemetry shows a child process")
NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set (PARTIAL)",
)


# --- fixtures ---------------------------------------------------------------


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "MULTIAGENT_LLM_BASE_URL": BASE_URL,
        "MULTIAGENT_LLM_ALLOWED_HOSTS": ALLOWED_HOSTS,
        "MULTIAGENT_LLM_MODEL_REF": "in-contour-local",
    }
    env.update(overrides)
    return env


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


def _budget(**overrides: Any) -> BudgetLimits:
    values: dict[str, Any] = {
        "maxTokens": 100_000,
        "maxCost": 5.0,
        "maxToolCalls": 10,
        "maxDurationSeconds": 600,
    }
    values.update(overrides)
    return BudgetLimits(**values)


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


def _gateway(
    *,
    transport: LlmTransportSpy | None = None,
    resolver: SecretResolverSpy | None = None,
    sink: audit.InMemoryMultiAgentAuditSink | None = None,
    env: dict[str, str] | None = None,
    provider_alias: str = "in_contour",
    **kwargs: Any,
) -> InContourLlmGateway:
    return InContourLlmGateway(
        transport=transport or LlmTransportSpy(response=_response()),
        secret_resolver=resolver or SecretResolverSpy(),
        audit_sink=sink or audit.InMemoryMultiAgentAuditSink(),
        analyst_id=ANALYST_A,
        candidate_run_id=RUN_ID,
        worker_task_id=TASK_ID,
        provider_alias=provider_alias,  # type: ignore[arg-type]
        env=_env() if env is None else env,
        clock=lambda: NOW,
        **kwargs,
    )


def _call(
    gateway: Any,
    *,
    count: int = 3,
    budget: BudgetLimits | None = None,
    key_ref: str = KEY_REF,
    quotes: tuple[str, ...] = QUOTES,
) -> Any:
    return gateway.complete_candidates(
        context=_context(),
        report_quotes=quotes,
        specialty="threat_hunter",
        count=count,
        budget=budget or _budget(),
        customer_id=ORG_A,
        api_key_ref=key_ref,
    )


# --- AC1: the kill-switch stops before the secret and the transport ----------


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE", " 1 "])
def test_m15_kill_switch_refuses_before_secret_and_transport(value: str) -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(
        transport=transport,
        resolver=resolver,
        sink=sink,
        env=_env(MULTIAGENT_LLM_KILL_SWITCH=value),
    )
    with socket_guard(), pytest.raises(LlmKilled) as error:
        _call(gateway)
    assert error.value.status_code == 503
    assert error.value.reason_code == "KILLED"
    assert resolver.calls == 0
    assert transport.calls == 0
    assert [call.status for call in sink.calls] == ["KILLED"]
    assert sink.events == []
    assert RAW_KEY not in str(error.value)


def test_m15_kill_switch_off_lets_the_call_through() -> None:
    transport = LlmTransportSpy(response=_response())
    gateway = _gateway(transport=transport, env=_env(MULTIAGENT_LLM_KILL_SWITCH="0"))
    with socket_guard():
        drafts = _call(gateway)
    assert len(drafts) == 3
    assert transport.calls == 1


# --- AC2: no key is a closed 403, never a server-side fallback ---------------


@pytest.mark.parametrize(
    "key_ref",
    ["", "not-a-vault-ref", "https://vault/cyberjab/x"],
)
def test_m15_missing_key_is_403_without_fallback(key_ref: str) -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(transport=transport, resolver=resolver, sink=sink)
    with socket_guard(), pytest.raises(ForbiddenError) as error:
        _call(gateway, key_ref=key_ref)
    assert error.value.status_code == 403
    assert resolver.calls == 0
    assert transport.calls == 0
    assert sink.calls == []
    assert [event.status for event in sink.events] == ["DENIED"]


# --- AC3: the endpoint pin refuses anything outside the pinned host ----------


def test_m15_endpoint_host_outside_the_pin_is_denied() -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(
        transport=transport,
        resolver=resolver,
        sink=sink,
        env=_env(MULTIAGENT_LLM_ALLOWED_HOSTS="other.example"),
    )
    with socket_guard(), pytest.raises(LlmEndpointDenied) as error:
        _call(gateway)
    assert error.value.reason_code == "DENIED"
    assert resolver.calls == 0
    assert transport.calls == 0
    assert [event.status for event in sink.events] == ["DENIED"]


@pytest.mark.parametrize(
    "base_url",
    [
        "http://llm.contour.example/v1",
        "https://user:secret@llm.contour.example/v1",
        "https://localhost/v1",
        "https://10.0.0.5/v1",
        "https://llm.contour.example.evil.test/v1",
        "not-a-url",
        "/relative/path",
    ],
)
def test_m15_base_url_that_fails_validate_url_is_denied(base_url: str) -> None:
    transport = LlmTransportSpy(response=_response())
    gateway = _gateway(
        transport=transport,
        env=_env(MULTIAGENT_LLM_BASE_URL=base_url),
    )
    with socket_guard(), pytest.raises(LlmEndpointDenied):
        _call(gateway)
    assert transport.calls == 0


def test_m15_missing_base_url_is_fail_closed_denied() -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    env = _env()
    del env["MULTIAGENT_LLM_BASE_URL"]
    gateway = _gateway(transport=transport, resolver=resolver, sink=sink, env=env)
    with socket_guard(), pytest.raises(LlmEndpointDenied):
        _call(gateway)
    assert transport.calls == 0
    assert resolver.calls == 0
    assert [event.status for event in sink.events] == ["DENIED"]


# --- AC4: the answer is refused unless it is the closed candidate set --------


@pytest.mark.parametrize(
    "payload",
    [
        {"tool_calls": [{"id": "call_1"}]},
        {"function_call": {"name": "exec"}},
        {"choices": [{"message": {"arguments": {"cmd": "ls"}}}]},
        {"nested": {"deep": {"tool_calls": []}}},
    ],
)
def test_m15_structured_output_is_schema_refused(payload: dict[str, Any]) -> None:
    transport = LlmTransportSpy(response=_response(**payload))
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(transport=transport, sink=sink)
    with socket_guard(), pytest.raises(LlmSchemaRefused) as error:
        _call(gateway)
    assert error.value.reason_code == SCHEMA_REFUSED
    assert error.value.status_code == 422
    assert [call.status for call in sink.calls] == ["FAILED"]


def test_m15_unknown_field_in_a_candidate_is_schema_refused() -> None:
    bad = _candidate(0, score=100)
    transport = LlmTransportSpy(response=_response(candidates=[bad, _candidate(1), _candidate(2)]))
    gateway = _gateway(transport=transport)
    with socket_guard(), pytest.raises(LlmSchemaRefused) as error:
        _call(gateway)
    assert error.value.reason_code == SCHEMA_REFUSED


def test_m15_oversized_response_is_refused() -> None:
    transport = LlmTransportSpy(response=_response(padding="x" * 40_000))
    gateway = _gateway(transport=transport)
    with socket_guard(), pytest.raises(LlmSchemaRefused) as error:
        _call(gateway)
    assert error.value.reason_code == SCHEMA_REFUSED


@pytest.mark.parametrize("returned", [0, 1, 2, 4, 6])
def test_m15_candidate_count_mismatch_is_refused(returned: int) -> None:
    transport = LlmTransportSpy(response=_response(returned))
    gateway = _gateway(transport=transport)
    with socket_guard(), pytest.raises(LlmSchemaRefused) as error:
        _call(gateway, count=3)
    assert error.value.reason_code == SCHEMA_REFUSED


@pytest.mark.parametrize("count", [0, 2, 6])
def test_m15_requested_count_outside_three_to_five_is_refused(count: int) -> None:
    transport = LlmTransportSpy(response=_response())
    gateway = _gateway(transport=transport)
    with socket_guard(), pytest.raises(LlmRequestInvalid) as error:
        _call(gateway, count=count)
    assert error.value.status_code == 422
    assert transport.calls == 0


def test_m15_a_valid_answer_returns_the_closed_drafts() -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(transport=transport, resolver=resolver, sink=sink)
    with socket_guard():
        drafts = _call(gateway)
    assert len(drafts) == 3
    assert resolver.calls == 1
    assert transport.calls == 1
    assert [call.status for call in sink.calls] == ["OK"]
    assert sink.calls[0].promptTokens == 120
    assert sink.calls[0].completionTokens == 80


def test_m15_transport_failure_is_failed_without_candidates() -> None:
    class _Broken(LlmTransportSpy):
        def post_json(self, **kwargs: Any) -> Any:
            raise OSError("synthetic transport failure")

    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(transport=_Broken(), sink=sink)
    with socket_guard(), pytest.raises(LlmFailure):
        _call(gateway)
    assert [call.status for call in sink.calls] == ["FAILED"]


# --- AC5: request bytes, the audit row and the cloud egress spy --------------


def test_m15_request_bytes_are_bounded_and_audited() -> None:
    transport = LlmTransportSpy(response=_response())
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(transport=transport, sink=sink)
    with socket_guard():
        _call(gateway)
    sent = transport.captured[0]
    assert len(sent.body_bytes) == sink.calls[0].requestBytes
    assert sink.calls[0].requestBytes <= audit.MAX_REQUEST_BYTES
    assert sent.url == ENDPOINT_REF
    assert sent.headers["Authorization"] == "<MASKED>"


def test_m15_oversized_request_is_refused_before_the_transport() -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(transport=transport, resolver=resolver, sink=sink)
    huge = tuple("q" * 2_000 for _ in range(200))
    with socket_guard(), pytest.raises(LlmFailure) as error:
        _call(gateway, quotes=huge)
    assert error.value.reason_code == "REQUEST_TOO_LARGE"
    assert transport.calls == 0
    assert resolver.calls == 0


def test_m15_model_call_audit_carries_only_digest_counters_ref_mask() -> None:
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(sink=sink)
    with socket_guard():
        _call(gateway)
    entry = sink.calls[0]
    assert set(entry.model_dump()) == {
        "id",
        "customerId",
        "analystId",
        "candidateRunId",
        "workerTaskId",
        "providerAlias",
        "endpointRef",
        "promptDigest",
        "requestBytes",
        "responseDigest",
        "promptTokens",
        "completionTokens",
        "costEstimate",
        "status",
        "attempts",
        "apiKeyRef",
        "keyMask",
        "createdAt",
    }
    assert entry.apiKeyRef == KEY_REF
    assert entry.keyMask == audit.KEY_MASK
    blob = json.dumps(entry.model_dump(mode="json")) + entry.model_dump_json()
    assert RAW_KEY not in blob
    assert "W" * 100 not in blob  # the candidate text never reaches the audit
    assert entry.promptDigest != entry.responseDigest


def test_m15_model_call_event_carries_no_raw_text() -> None:
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(sink=sink, env=_env(MULTIAGENT_LLM_ALLOWED_HOSTS="other.example"))
    with socket_guard(), pytest.raises(LlmEndpointDenied):
        _call(gateway)
    event = sink.events[0]
    assert event.status == "DENIED"
    assert set(event.audit_payload()) == {
        "status",
        "reasonCode",
        "providerAlias",
        "promptDigest",
        "requestBytes",
    }
    assert RAW_KEY not in json.dumps(event.audit_payload())


def test_m15_egress_spy_confirms_zero_cloud_adapter_calls() -> None:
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

    transport = LlmTransportSpy(response=_response())
    gateway = _gateway(transport=transport)
    with socket_guard():
        _call(gateway)

    # The in-contour path never reaches the frozen cloud adapter ...
    assert cloud_transport.calls == 0
    # ... and its outbound body is not the four-field cloud payload.
    body = transport.captured[0].body
    assert "organizationName" not in body
    assert set(body) <= {"model", "messages", "n", "temperature"}


# --- AC6: the budget stops before the next call ------------------------------


def test_m15_max_tokens_stops_before_the_call() -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(transport=transport, resolver=resolver, sink=sink)
    with socket_guard(), pytest.raises(LlmBudgetStopped) as error:
        _call(gateway, budget=_budget(maxTokens=1))
    assert error.value.reason_code == "BUDGET_STOPPED"
    assert resolver.calls == 0
    assert transport.calls == 0
    assert sink.calls == []
    assert [event.status for event in sink.events] == ["BUDGET_STOPPED"]
    assert sink.events[0].action == audit.ACTION_BUDGET_STOPPED


def test_m15_max_cost_stops_using_the_pinned_price_table() -> None:
    transport = LlmTransportSpy(response=_response())
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(
        transport=transport,
        sink=sink,
        env=_env(
            MULTIAGENT_LLM_MODEL_REF="in-contour-hosted",
            MULTIAGENT_LLM_PRICE_TABLE=json.dumps(
                {"in-contour-hosted": {"promptPerToken": 0.001, "completionPerToken": 0.001}}
            ),
        ),
    )
    with socket_guard(), pytest.raises(LlmBudgetStopped) as error:
        _call(gateway, budget=_budget(maxCost=0.0))
    assert error.value.reason_code == "BUDGET_STOPPED"
    assert transport.calls == 0
    assert [event.status for event in sink.events] == ["BUDGET_STOPPED"]


def test_m15_local_model_zero_cost_still_honours_max_tokens() -> None:
    transport = LlmTransportSpy(response=_response())
    gateway = _gateway(transport=transport, env=_env(MULTIAGENT_LLM_MODEL_REF="in-contour-local"))
    with socket_guard():
        drafts = _call(gateway, budget=_budget(maxCost=0.0))
    assert len(drafts) == 3
    assert transport.calls == 1


def test_m15_pinned_price_table_has_a_zero_cost_local_model() -> None:
    with socket_guard():
        assert DEFAULT_PRICE_TABLE["in-contour-local"].promptPerToken == 0
        assert DEFAULT_PRICE_TABLE["in-contour-local"].completionPerToken == 0
        assert DEFAULT_PRICE_TABLE["in-contour-hosted"].promptPerToken > 0
        table = model_gateway.load_price_table(_env())
        assert table["in-contour-hosted"].completionPerToken > 0


def test_m15_no_tenant_daily_or_monthly_limit_exists() -> None:
    """OQ-15: the MVP budget is per run/task; there is no tenant period limit."""
    with socket_guard():
        source = inspect.getsource(model_gateway)
        for absent in ("daily", "monthly", "tenant_budget", "period_limit"):
            assert absent not in source


# --- AC7 (OQ-14): a cloud alias never sees the report context ----------------


@pytest.mark.parametrize("alias", ["opencode", "openrouter", "openai", "anthropic"])
def test_m15_cloud_alias_with_report_context_is_denied_before_secret_and_transport(
    alias: str,
) -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(
        transport=transport,
        resolver=resolver,
        sink=sink,
        provider_alias=alias,
    )
    with socket_guard(), pytest.raises(ProviderNotAllowedForReportContext) as error:
        _call(gateway)
    assert error.value.code == "PROVIDER_NOT_ALLOWED_FOR_REPORT_CONTEXT"
    assert error.value.status_code in (422, 403)
    assert resolver.calls == 0
    assert transport.calls == 0
    assert sink.calls == []
    assert [event.status for event in sink.events] == ["DENIED"]
    assert [event.reasonCode for event in sink.events] == [
        "PROVIDER_NOT_ALLOWED_FOR_REPORT_CONTEXT"
    ]


def test_m15_in_contour_with_a_stubbed_transport_is_allowed() -> None:
    transport = LlmTransportSpy(response=_response())
    gateway = _gateway(transport=transport, provider_alias="in_contour")
    with socket_guard():
        assert len(_call(gateway)) == 3
    assert transport.calls == 1


def test_m15_assert_provider_allowed_accepts_no_context() -> None:
    with socket_guard():
        for alias in ("in_contour", "openai"):
            assert_provider_allowed(alias, None)


def test_m15_assert_provider_allowed_is_the_first_statement() -> None:
    import ast
    import textwrap

    with socket_guard():
        for gateway_type in (InContourLlmGateway, MockLlmGateway):
            tree = ast.parse(
                textwrap.dedent(inspect.getsource(gateway_type.complete_candidates))
            )
            first = tree.body[0].body[0]
            # The guard may be wrapped in a try only to audit the refusal first.
            if isinstance(first, ast.Try):
                first = first.body[0]
            assert isinstance(first, ast.Expr)
            assert isinstance(first.value, ast.Call)
            assert ast.unparse(first.value.func) == "assert_provider_allowed", (
                gateway_type.__name__
            )


# --- AC8: the APPROVED pinned skills context ---------------------------------


class _FakeSkillLoader:
    """In-memory ``SkillContextLoader``; never touches a database."""

    def __init__(
        self, rows: dict[tuple[uuid.UUID, int], skills_context.ApprovedSkill]
    ) -> None:
        self.rows = rows

    def load(
        self, *, customer_id: uuid.UUID, ref: skills_context.PinnedSkillRef
    ) -> skills_context.ApprovedSkill | None:
        return self.rows.get((ref.skillId, ref.version))


def _approved_skill(
    *,
    skill_id: uuid.UUID = SKILL_APPROVED,
    customer_id: uuid.UUID = ORG_A,
    version: int = 1,
    name: str = "synthetic skill",
    content: str = "Prefer process ancestry over file hashes.",
    content_digest: str = SKILL_DIGEST,
    review_state: str = "APPROVED",
) -> skills_context.ApprovedSkill:
    return skills_context.ApprovedSkill(
        skillId=skill_id,
        customerId=customer_id,
        version=version,
        name=name,
        content=content,
        contentDigest=content_digest,
        reviewState=review_state,
    )


def _ref(
    skill_id: uuid.UUID = SKILL_APPROVED, *, version: int = 1, digest: str = SKILL_DIGEST
) -> skills_context.PinnedSkillRef:
    return skills_context.PinnedSkillRef(
        skillId=skill_id, version=version, digest=digest
    )


def test_m15_skills_context_loads_only_approved_pinned_same_tenant() -> None:
    sink = audit.InMemoryMultiAgentAuditSink()
    loader = _FakeSkillLoader({(SKILL_APPROVED, 1): _approved_skill()})
    with socket_guard():
        context = skills_context.build_skills_context(
            loader=loader,
            customer_id=ORG_A,
            refs=[_ref()],
            audit=sink,
        )
    assert context.entries[0].content == "Prefer process ancestry over file hashes."
    assert SKILL_DIGEST in context.text
    assert context.digest == context.digest.lower()
    assert len(context.digest) == 64
    assert sink.skills == [
        {
            "customerId": str(ORG_A),
            "skillId": str(SKILL_APPROVED),
            "version": 1,
            "digest": SKILL_DIGEST,
        }
    ]


@pytest.mark.parametrize("review_state", ["PENDING", "PROPOSED"])
def test_m15_skills_context_refuses_a_non_approved_skill(review_state: str) -> None:
    loader = _FakeSkillLoader(
        {(SKILL_APPROVED, 1): _approved_skill(review_state=review_state)}
    )
    with socket_guard(), pytest.raises(skills_context.SkillContextError):
        skills_context.build_skills_context(
            loader=loader, customer_id=ORG_A, refs=[_ref()]
        )


def test_m15_skills_context_refuses_a_foreign_tenant() -> None:
    loader = _FakeSkillLoader({(SKILL_APPROVED, 1): _approved_skill(customer_id=ORG_B)})
    with socket_guard(), pytest.raises(skills_context.SkillContextError):
        skills_context.build_skills_context(
            loader=loader, customer_id=ORG_A, refs=[_ref()]
        )


def test_m15_skills_context_refuses_a_missing_skill() -> None:
    loader = _FakeSkillLoader({})
    with socket_guard(), pytest.raises(skills_context.SkillContextError):
        skills_context.build_skills_context(
            loader=loader, customer_id=ORG_A, refs=[_ref()]
        )


def test_m15_skills_context_refuses_a_digest_mismatch() -> None:
    loader = _FakeSkillLoader({(SKILL_APPROVED, 1): _approved_skill()})
    with socket_guard(), pytest.raises(skills_context.SkillContextError):
        skills_context.build_skills_context(
            loader=loader,
            customer_id=ORG_A,
            refs=[_ref(digest="f" * 64)],
        )


def test_m15_skills_context_enforces_the_volume_limit() -> None:
    loader = _FakeSkillLoader(
        {(SKILL_APPROVED, 1): _approved_skill(content="x" * 5_000)}
    )
    with socket_guard(), pytest.raises(skills_context.SkillContextError):
        skills_context.build_skills_context(
            loader=loader,
            customer_id=ORG_A,
            refs=[_ref()],
            max_bytes=1_000,
        )


def test_m15_skills_context_enforces_the_skill_count_limit() -> None:
    loader = _FakeSkillLoader({})
    with socket_guard(), pytest.raises(skills_context.SkillContextError):
        skills_context.build_skills_context(
            loader=loader,
            customer_id=ORG_A,
            refs=[_ref()] * 3,
            max_skills=2,
        )


def test_m15_gateway_with_a_failing_skill_loader_makes_no_llm_call() -> None:
    transport = LlmTransportSpy(response=_response())
    resolver = SecretResolverSpy()
    gateway = _gateway(
        transport=transport,
        resolver=resolver,
        skill_loader=_FakeSkillLoader({}),
        skill_refs=[_ref()],
    )
    with socket_guard(), pytest.raises(skills_context.SkillContextError):
        _call(gateway)
    assert transport.calls == 0
    assert resolver.calls == 0


def test_m15_gateway_includes_approved_skills_in_the_prompt() -> None:
    transport = LlmTransportSpy(response=_response())
    sink = audit.InMemoryMultiAgentAuditSink()
    gateway = _gateway(
        transport=transport,
        sink=sink,
        skill_loader=_FakeSkillLoader({(SKILL_APPROVED, 1): _approved_skill()}),
        skill_refs=[_ref()],
    )
    with socket_guard():
        _call(gateway)
    assert "Prefer process ancestry over file hashes." in transport.captured[0].prompt
    assert sink.skills and sink.skills[0]["digest"] == SKILL_DIGEST


def test_m15_skills_context_module_carries_no_executable_code() -> None:
    with socket_guard():
        source = inspect.getsource(skills_context)
        for forbidden in ("eval(", "exec(", "subprocess", "importlib", "__import__"):
            assert forbidden not in source


# --- the mock port (OQ-12) ---------------------------------------------------


def test_m15_mock_gateway_is_deterministic_and_socket_free() -> None:
    gateway = MockLlmGateway(
        analyst_id=ANALYST_A,
        candidate_run_id=RUN_ID,
        worker_task_id=TASK_ID,
    )
    with socket_guard():
        first = _call(gateway)
        second = _call(gateway)
    assert len(first) == 3
    assert first == second
    for draft in first:
        assert draft.techniqueId.startswith("T")
        assert draft.statement


def test_m15_mock_gateway_honours_the_kill_switch() -> None:
    gateway = MockLlmGateway(
        analyst_id=ANALYST_A,
        candidate_run_id=RUN_ID,
        env={"MULTIAGENT_LLM_KILL_SWITCH": "1"},
    )
    with socket_guard(), pytest.raises(LlmKilled):
        _call(gateway)


# --- module hygiene ----------------------------------------------------------


@pytest.mark.parametrize("module", [model_gateway, audit, skills_context])
def test_m15_modules_are_socket_and_process_free(module: Any) -> None:
    with socket_guard():
        source = inspect.getsource(module)
        for forbidden in (
            "import socket",
            "socket.socket",
            "import subprocess",
            "eval(",
            "exec(",
        ):
            assert forbidden not in source, (module.__name__, forbidden)


def test_m15_structured_output_scan_is_bounded() -> None:
    with socket_guard():
        assert has_structured_output({"tool_calls": []}) is True
        assert has_structured_output({"a": {"b": {"function_call": {}}}}) is True
        assert has_structured_output({"candidates": [{"statement": "x"}]}) is False


def test_m15_audit_out_is_frozen_and_closed() -> None:
    entry = audit.ModelCallAuditOut(
        id=uuid.uuid4(),
        customerId=ORG_A,
        analystId=ANALYST_A,
        candidateRunId=RUN_ID,
        workerTaskId=TASK_ID,
        providerAlias="in_contour",
        endpointRef=ENDPOINT_REF,
        promptDigest="0" * 64,
        requestBytes=0,
        responseDigest=None,
        promptTokens=0,
        completionTokens=0,
        costEstimate=0.0,
        status="KILLED",
        attempts=0,
        apiKeyRef=KEY_REF,
        keyMask=audit.KEY_MASK,
        createdAt=NOW,
    )
    with socket_guard():
        with pytest.raises(PydanticValidationError):
            entry.status = "OK"  # type: ignore[misc]
        with pytest.raises(PydanticValidationError):
            audit.ModelCallAuditOut.model_validate(
                {**entry.model_dump(), "promptText": "leak"}
            )
        with pytest.raises(PydanticValidationError):
            audit.ModelCallAuditOut.model_validate(
                {**entry.model_dump(), "keyMask": "sk-1234"}
            )


# --- database: the SQL audit sink and the skills loader ----------------------

_GUARDED_TABLES: tuple[tuple[str, str], ...] = (
    ("multiagent.model_calls", "trg_multiagent_model_calls_immutable"),
    ("multiagent.candidate_runs", "trg_multiagent_candidate_runs_immutable"),
    ("agents.skills", "trg_agents_skills_immutable"),
    ("governance.audit_events", "trg_governance_audit_events_immutable"),
    ("customers.inventory_revisions", "trg_customers_inventory_revisions_immutable"),
    ("customers.pir_revisions", "trg_customers_pir_revisions_immutable"),
    (
        "intelligence.report_revisions",
        "trg_intelligence_report_revisions_immutable",
    ),
)


@contextmanager
def _guards_disabled(engine: Any) -> Iterator[Any]:
    from sqlalchemy import text

    try:
        with engine.begin() as connection:
            for table, trigger in _GUARDED_TABLES:
                connection.execute(
                    text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
                )
            yield connection
    finally:
        with engine.begin() as connection:
            for table, trigger in _GUARDED_TABLES:
                connection.execute(
                    text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
                )


def _delete_scoped_rows(connection: Any) -> None:
    from sqlalchemy import text

    connection.execute(
        text("DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM multiagent.model_calls WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM multiagent.candidate_runs WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM agents.skills WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM customers.inventory_revisions WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM customers.pir_revisions WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM intelligence.report_revisions WHERE id = :r"),
        {"r": REPORT_REV},
    )
    connection.execute(
        text("DELETE FROM intelligence.reports WHERE id = :r"),
        {"r": uuid.UUID("00000000-0000-4000-8000-0000003a0f01")},
    )
    connection.execute(
        text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM identity.user_roles WHERE user_id = :a"),
        {"a": ANALYST_A},
    )
    connection.execute(
        text("DELETE FROM identity.users WHERE id = :a"), {"a": ANALYST_A}
    )
    connection.execute(
        text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )


def _db_harness() -> tuple[Any, Any]:
    from sqlalchemy import create_engine, text

    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    with _guards_disabled(migrator) as connection:
        version = str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )
        assert version == HEAD_REVISION, "0049 must be the head"
        _delete_scoped_rows(connection)
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M15-03 gateway tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar')"
            ),
            {"a": ORG_A},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                "VALUES (:id, :email, :email, true)"
            ),
            {"id": ANALYST_A, "email": "m15g-03@test.local"},
        )
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:id, 'ANALYST')"
            ),
            {"id": ANALYST_A},
        )
        connection.execute(
            text(
                "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
                "VALUES (:u, :c, 'write')"
            ),
            {"u": ANALYST_A, "c": ORG_A},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) "
                "VALUES (:id, 'feed:m15-03-gateway')"
            ),
            {"id": uuid.UUID("00000000-0000-4000-8000-0000003a0f01")},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES ("
                ":id, :report, 1, 'M15-03 gateway report', 'synthetic', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :digest)"
            ),
            {
                "id": REPORT_REV,
                "report": uuid.UUID("00000000-0000-4000-8000-0000003a0f01"),
                "digest": REPORT_DIGEST,
            },
        )
        connection.execute(
            text(
                "INSERT INTO customers.inventory_revisions ("
                "id, customer_id, revision_no, content, content_digest, "
                "schema_marker, created_by) VALUES ("
                ":id, :c, 1, '{\"sources\":[]}'::jsonb, :digest, 'synthetic-v1', :u)"
            ),
            {
                "id": INVENTORY_REV,
                "c": ORG_A,
                "digest": INVENTORY_DIGEST,
                "u": ANALYST_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO customers.pir_revisions ("
                "id, customer_id, revision_no, content, content_digest, "
                "schema_marker, created_by) VALUES ("
                ":id, :c, 1, '{\"priority\":[]}'::jsonb, :digest, 'synthetic-v1', :u)"
            ),
            {"id": PIR_REV, "c": ORG_A, "digest": PIR_DIGEST, "u": ANALYST_A},
        )
        connection.execute(
            text(
                "INSERT INTO multiagent.candidate_runs ("
                "id, customer_id, analyst_id, report_revision_id, report_digest, "
                "inventory_revision_id, inventory_digest, pir_revision_id, "
                "pir_digest, yaml_snapshot_digest, status, budget) VALUES ("
                ":id, :c, :u, :report, :rd, :inventory, :ind, :pir, :pd, "
                ":yaml, 'RUNNING', CAST(:budget AS jsonb))"
            ),
            {
                "id": RUN_ID,
                "c": ORG_A,
                "u": ANALYST_A,
                "report": REPORT_REV,
                "rd": REPORT_DIGEST,
                "inventory": INVENTORY_REV,
                "ind": INVENTORY_DIGEST,
                "pir": PIR_REV,
                "pd": PIR_DIGEST,
                "yaml": "0" * 64,
                "budget": json.dumps(
                    {
                        "maxTokens": 1000,
                        "maxCost": 5,
                        "maxToolCalls": 10,
                        "maxDurationSeconds": 600,
                    }
                ),
            },
        )
        connection.execute(
            text(
                "INSERT INTO agents.skills ("
                "customer_id, skill_id, version, name, content, content_digest, "
                "review_state, created_by) VALUES "
                "(:c, :approved, 1, 'approved skill', 'Approved guidance text.', "
                ":digest, 'APPROVED', :u), "
                "(:c, :pending, 1, 'pending skill', 'Pending guidance text.', "
                ":digest2, 'PENDING', :u)"
            ),
            {
                "c": ORG_A,
                "approved": SKILL_APPROVED,
                "pending": SKILL_PENDING,
                "digest": SKILL_DIGEST,
                "digest2": "e" * 64,
                "u": ANALYST_A,
            },
        )
    return migrator, runtime


def _teardown(migrator: Any) -> None:
    with _guards_disabled(migrator) as connection:
        _delete_scoped_rows(connection)


def _scoped_session(runtime: Any, *, customer: uuid.UUID, user: uuid.UUID) -> Any:
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    session = Session(runtime)
    session.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )
    session.execute(
        text("SELECT set_config('app.user_id', :user, true)"),
        {"user": str(user)},
    )
    return session


@db
def test_sql_model_call_audit_stores_digest_counters_ref_mask_only() -> None:
    migrator, runtime = _db_harness()
    try:
        session = _scoped_session(runtime, customer=ORG_A, user=ANALYST_A)
        sink = audit.SqlMultiAgentAuditSink(session, actor_id=ANALYST_A)
        try:
            sink.append_call(
                audit.ModelCallAuditOut(
                    id=uuid.UUID("00000000-0000-4000-8000-0000003a0cff"),
                    customerId=ORG_A,
                    analystId=ANALYST_A,
                    candidateRunId=RUN_ID,
                    workerTaskId=None,
                    providerAlias="in_contour",
                    endpointRef=ENDPOINT_REF,
                    promptDigest="1" * 64,
                    requestBytes=1024,
                    responseDigest="2" * 64,
                    promptTokens=120,
                    completionTokens=80,
                    costEstimate=0.0,
                    status="OK",
                    attempts=1,
                    apiKeyRef=KEY_REF,
                    keyMask=audit.KEY_MASK,
                    createdAt=NOW,
                )
            )
            sink.append_event(
                audit.ModelCallEvent(
                    id=uuid.uuid4(),
                    customerId=ORG_A,
                    action=audit.ACTION_BUDGET_STOPPED,
                    status="BUDGET_STOPPED",
                    reasonCode="BUDGET_STOPPED",
                    providerAlias="in_contour",
                    promptDigest="1" * 64,
                    requestBytes=0,
                    createdAt=NOW,
                )
            )
            sink.record_skill(
                customer_id=ORG_A,
                skill_id=SKILL_APPROVED,
                version=1,
                digest=SKILL_DIGEST,
            )
            session.commit()
        finally:
            session.close()

        from sqlalchemy import text

        with migrator.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT provider_alias, endpoint_ref, prompt_digest, "
                        "request_bytes, response_digest, prompt_tokens, "
                        "completion_tokens, cost_estimate, status, attempts, "
                        "api_key_ref, key_mask FROM multiagent.model_calls "
                        "WHERE customer_id = :c"
                    ),
                    {"c": ORG_A},
                )
                .mappings()
                .one()
            )
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'multiagent' AND table_name = 'model_calls'"
                    )
                )
                .scalars()
                .all()
            )
            events = (
                connection.execute(
                    text(
                        "SELECT action, payload FROM governance.audit_events "
                        "WHERE customer_id = :c ORDER BY occurred_at"
                    ),
                    {"c": ORG_A},
                )
                .mappings()
                .all()
            )
        assert row["api_key_ref"] == KEY_REF
        assert row["key_mask"] == audit.KEY_MASK
        assert row["status"] == "OK"
        assert row["prompt_digest"] == "1" * 64
        assert set(row) == {
            "provider_alias",
            "endpoint_ref",
            "prompt_digest",
            "request_bytes",
            "response_digest",
            "prompt_tokens",
            "completion_tokens",
            "cost_estimate",
            "status",
            "attempts",
            "api_key_ref",
            "key_mask",
        }
        # The table has no column that could hold a prompt, a completion or a key.
        assert not {"prompt", "response", "text", "body", "api_key"} & columns
        actions = [event["action"] for event in events]
        assert audit.ACTION_BUDGET_STOPPED in actions
        assert audit.ACTION_SKILL_CONTEXT in actions
        budget_payload = next(
            event["payload"]
            for event in events
            if event["action"] == audit.ACTION_BUDGET_STOPPED
        )
        assert set(budget_payload) == {
            "status",
            "reasonCode",
            "providerAlias",
            "promptDigest",
            "requestBytes",
        }
        assert RAW_KEY not in json.dumps(budget_payload)
    finally:
        _teardown(migrator)
        runtime.dispose()
        migrator.dispose()


@db
def test_sql_skills_context_loader_reads_approved_and_refuses_pending() -> None:
    migrator, runtime = _db_harness()
    try:
        session = _scoped_session(runtime, customer=ORG_A, user=ANALYST_A)
        try:
            loader = skills_context.SqlSkillContextLoader(session)
            approved = loader.load(customer_id=ORG_A, ref=_ref())
            assert approved is not None
            assert approved.reviewState == "APPROVED"
            assert approved.content == "Approved guidance text."
            assert approved.contentDigest == SKILL_DIGEST

            pending_ref = _ref(SKILL_PENDING, digest="e" * 64)
            pending = loader.load(customer_id=ORG_A, ref=pending_ref)
            assert pending is not None
            assert pending.reviewState == "PENDING"

            context = skills_context.build_skills_context(
                loader=loader, customer_id=ORG_A, refs=[_ref()]
            )
            assert "Approved guidance text." in context.text

            with pytest.raises(skills_context.SkillContextError):
                skills_context.build_skills_context(
                    loader=loader, customer_id=ORG_A, refs=[pending_ref]
                )
            with pytest.raises(skills_context.SkillContextError):
                skills_context.build_skills_context(
                    loader=loader, customer_id=ORG_B, refs=[_ref()]
                )
        finally:
            session.close()
    finally:
        _teardown(migrator)
        runtime.dispose()
        migrator.dispose()
