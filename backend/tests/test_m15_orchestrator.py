"""M15-05: the orchestrator, deterministic routing, worker tasks and per-agent memory.

Pure tests only: no database, no sockets, no live provider calls. The worker
executor and the profile source are injected, so every path runs under
``socket_guard()``. The invariants the ticket fixes are: routing is a
deterministic pure function of ``(PIR, inventory, profiles, active load)``, a
foreign profile is 404 and an unapproved definition version is 409, a repeated
submit is idempotent with zero duplicate rows, the budget stops a task *before*
it can exceed a ceiling while ``AgentPool`` bounds parallelism, memory is a
closed digest/fact record that never carries a raw report, PII or a key, and the
``ExecutionEvent`` stream is ordered by ``(created_at, id)`` with no report text.

The durable ``0049`` adapters are proved by one database case that skips when
``TEST_DATABASE_URL*`` are unset; a skip is a truthful PARTIAL, never a pass.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.modules.agents.agent_pool import AgentPool, load_pool_limits
from app.modules.agents.workers import BudgetLimits
from app.modules.multiagent import memory as memory_module
from app.modules.multiagent import orchestrator as orchestrator_module
from app.modules.multiagent import routing as routing_module
from app.modules.multiagent import store as store_module
from app.modules.multiagent.memory import (
    MEMORY_MAX_PAYLOAD_BYTES,
    MEMORY_RETENTION_DAYS,
    InMemoryAgentMemoryStore,
    MemoryPolicyError,
    MemoryWrite,
    build_memory_entry,
    content_digest,
    retention_cutoff,
)
from app.modules.multiagent.orchestrator import (
    BUDGET_STOPPED,
    BudgetState,
    Orchestrator,
    TaskContext,
    WorkerTaskResult,
)
from app.modules.multiagent.routing import (
    REASON_ROLE_DEPARTMENT_MATCH,
    REASON_ROLE_MATCH,
    RoutingCandidate,
    RoutingRequest,
    plan_routes,
)
from app.modules.multiagent.store import (
    ExecutionEvent,
    InMemoryOrchestratorStore,
    SqlAgentMemoryStore,
    SqlOrchestratorStore,
    WorkerTaskOut,
    WorkerTaskRecord,
    order_execution_events,
)
from tests.m8_llm_spy import socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0051"
db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000015c0a0")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000015c0b0")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-00000015c0a1")
RUN_ID = uuid.UUID("00000000-0000-4000-8000-00000015c0c0")
PROFILE_CTI = uuid.UUID("00000000-0000-4000-8000-00000015c0d1")
PROFILE_HUNT = uuid.UUID("00000000-0000-4000-8000-00000015c0d2")
DEF_CTI = uuid.UUID("00000000-0000-4000-8000-00000015c0e1")
REPORT_REV = uuid.UUID("00000000-0000-4000-8000-00000015c0f1")
INVENTORY_REV = uuid.UUID("00000000-0000-4000-8000-00000015c0f2")
PIR_REV = uuid.UUID("00000000-0000-4000-8000-00000015c0f3")
DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64
DIGEST_D = "d" * 64
FIXED_CLOCK = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


def _candidate(
    profile_id: uuid.UUID,
    specialty: str,
    *,
    customer: uuid.UUID = ORG_A,
    version: int = 1,
    definition_version: int = 1,
    approved: bool = True,
    departments: Sequence[str] = (),
) -> RoutingCandidate:
    return RoutingCandidate(
        customerId=customer,
        profileId=profile_id,
        version=version,
        definitionVersion=definition_version,
        roleSpecialty=specialty,  # type: ignore[arg-type]
        definitionApproved=approved,
        departments=tuple(departments),
    )


def _budget(**over: Any) -> BudgetLimits:
    values: dict[str, Any] = {
        "maxTokens": 1000,
        "maxCost": 10.0,
        "maxToolCalls": 10,
        "maxDurationSeconds": 600,
    }
    values.update(over)
    return BudgetLimits(**values)


def _request(
    *,
    candidate_run_id: uuid.UUID = RUN_ID,
    specialties: Sequence[str] = ("cti_analyst",),
    departments: Sequence[str] = (),
    active: Mapping[uuid.UUID, int] | None = None,
    budget: BudgetLimits | None = None,
    remaining: float = 10.0,
    min_cost: float = 0.0,
    cap: int = 1,
    customer: uuid.UUID = ORG_A,
) -> RoutingRequest:
    return RoutingRequest(
        customerId=customer,
        analystId=ANALYST_A,
        candidateRunId=candidate_run_id,
        reportRevisionId=REPORT_REV,
        reportDigest=DIGEST_A,
        inventoryRevisionId=INVENTORY_REV,
        inventoryDigest=DIGEST_B,
        pirRevisionId=PIR_REV,
        pirDigest=DIGEST_C,
        requiredSpecialties=tuple(specialties),  # type: ignore[arg-type]
        departments=tuple(departments),
        activeTasks=dict(active or {}),
        budget=budget or _budget(),
        remainingCost=remaining,
        minTaskCost=min_cost,
        perProfileCap=cap,
    )


def _completed(**over: Any) -> WorkerTaskResult:
    values: dict[str, Any] = {
        "status": "COMPLETED",
        "tokens": 10,
        "cost": 0.5,
        "toolCalls": 1,
        "resultDigest": DIGEST_D,
        "reasonCode": None,
    }
    values.update(over)
    return WorkerTaskResult(**values)


def _run(coro_fn: Callable[[AgentPool], Any]) -> Any:
    async def scenario() -> Any:
        pool = AgentPool(max_concurrency=4, max_queue=64)
        await pool.start()
        try:
            return await coro_fn(pool)
        finally:
            await pool.stop()

    return asyncio.run(scenario())


def _orchestrator(
    pool: AgentPool,
    *,
    store: InMemoryOrchestratorStore,
    memory: InMemoryAgentMemoryStore,
    executor: Callable[[Any, TaskContext], WorkerTaskResult],
) -> Orchestrator:
    return Orchestrator(
        pool=pool, store=store, memory=memory, executor=executor, clock=lambda: FIXED_CLOCK
    )


def test_routing_is_deterministic_for_identical_input() -> None:
    profiles = (
        _candidate(PROFILE_HUNT, "threat_hunter"),
        _candidate(PROFILE_CTI, "cti_analyst"),
    )
    request = _request(specialties=("cti_analyst", "threat_hunter"))
    first = plan_routes(request=request, profiles=profiles)
    second = plan_routes(request=request, profiles=profiles)
    assert first == second
    assert [d.profileId for d in first] == [PROFILE_CTI, PROFILE_HUNT]
    assert all(re.fullmatch(r"[0-9a-f]{64}", d.inputDigest) for d in first)


def test_routing_is_deterministic_under_input_shuffle() -> None:
    profiles = [
        _candidate(PROFILE_CTI, "cti_analyst"),
        _candidate(PROFILE_HUNT, "threat_hunter"),
    ]
    request = _request(specialties=("cti_analyst", "threat_hunter"))
    forward = plan_routes(request=request, profiles=profiles)
    backward = plan_routes(request=request, profiles=list(reversed(profiles)))
    assert forward == backward


def test_routing_orders_by_specialty_then_load_then_id() -> None:
    low_load = uuid.UUID("00000000-0000-4000-8000-00000015c0d3")
    profiles = (
        _candidate(PROFILE_CTI, "cti_analyst"),
        _candidate(low_load, "cti_analyst"),
    )
    request = _request(active={PROFILE_CTI: 1, low_load: 0}, cap=2)
    decisions = plan_routes(request=request, profiles=profiles)
    assert [d.profileId for d in decisions] == [low_load, PROFILE_CTI]


def test_routing_excludes_a_profile_at_its_load_cap() -> None:
    profiles = (
        _candidate(PROFILE_CTI, "cti_analyst"),
        _candidate(PROFILE_HUNT, "threat_hunter"),
    )
    request = _request(
        specialties=("cti_analyst", "threat_hunter"),
        active={PROFILE_CTI: 1},
        cap=1,
    )
    decisions = plan_routes(request=request, profiles=profiles)
    assert [d.profileId for d in decisions] == [PROFILE_HUNT]


def test_routing_marks_a_department_match_reason() -> None:
    profiles = (_candidate(PROFILE_CTI, "cti_analyst", departments=("soc",)),)
    matched = plan_routes(
        request=_request(departments=("soc",)), profiles=profiles
    )
    plain = plan_routes(request=_request(), profiles=profiles)
    assert matched[0].reasonCode == REASON_ROLE_DEPARTMENT_MATCH
    assert plain[0].reasonCode == REASON_ROLE_MATCH


def test_routing_stops_when_budget_is_below_the_minimum_task_cost() -> None:
    profiles = (_candidate(PROFILE_CTI, "cti_analyst"),)
    request = _request(remaining=0.4, min_cost=0.5)
    assert plan_routes(request=request, profiles=profiles) == ()


def test_routing_rejects_a_foreign_customer_profile() -> None:
    profiles = (_candidate(PROFILE_CTI, "cti_analyst", customer=ORG_B),)
    with pytest.raises(NotFoundError) as error:
        plan_routes(request=_request(), profiles=profiles)
    assert error.value.status_code == 404


def test_routing_rejects_an_unapproved_definition_version() -> None:
    profiles = (_candidate(PROFILE_CTI, "cti_analyst", approved=False),)
    with pytest.raises(ConflictError) as error:
        plan_routes(request=_request(), profiles=profiles)
    assert error.value.status_code == 409


def test_repeated_submit_is_idempotent_with_zero_duplicate_rows() -> None:
    calls: list[uuid.UUID] = []

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        calls.append(decision.profileId)
        return _completed()

    store = InMemoryOrchestratorStore(
        profiles=(
            _candidate(PROFILE_CTI, "cti_analyst"),
            _candidate(PROFILE_HUNT, "threat_hunter"),
        )
    )
    memory = InMemoryAgentMemoryStore()
    request = _request(specialties=("cti_analyst", "threat_hunter"))

    def scenario(pool: AgentPool) -> Any:
        orch = _orchestrator(pool, store=store, memory=memory, executor=executor)
        return orch.run(request=request)

    first = _run(scenario)
    second = _run(scenario)
    assert len(calls) == 2
    assert store.task_count() == 2
    assert [t.id for t in first.tasks] == [t.id for t in second.tasks]
    assert first.tasks == second.tasks


def test_routing_keeps_a_distinct_profile_version_per_revision() -> None:
    calls: list[uuid.UUID] = []

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        calls.append(decision.profileId)
        return _completed()

    store = InMemoryOrchestratorStore(
        profiles=(
            _candidate(PROFILE_CTI, "cti_analyst", version=1),
            _candidate(PROFILE_CTI, "cti_analyst", version=2),
        )
    )
    memory = InMemoryAgentMemoryStore()

    def scenario(pool: AgentPool) -> Any:
        orch = _orchestrator(pool, store=store, memory=memory, executor=executor)
        return orch.run(request=_request())

    result = _run(scenario)
    assert [decision.profileVersion for decision in result.decisions] == [1, 2]
    assert result.decisions[0].inputDigest != result.decisions[1].inputDigest
    assert [task.profileVersion for task in result.tasks] == [1, 2]
    assert calls == [PROFILE_CTI, PROFILE_CTI]
    assert store.task_count() == 2
    for version in (1, 2):
        facts = memory.list_for_profile(
            customer_id=ORG_A,
            agent_profile_id=PROFILE_CTI,
            profile_version=version,
            since=retention_cutoff(FIXED_CLOCK),
        )
        assert len(facts) == 1


def test_worker_task_out_matches_the_closed_contract() -> None:
    assert set(WorkerTaskOut.model_fields) == {
        "id",
        "candidateRunId",
        "roleSpecialty",
        "status",
        "tokens",
        "cost",
        "resultDigest",
        "reasonCode",
    }
    record = WorkerTaskRecord(
        id=uuid.uuid4(),
        customerId=ORG_A,
        candidateRunId=RUN_ID,
        agentProfileId=PROFILE_CTI,
        profileVersion=1,
        roleSpecialty="cti_analyst",
        inputDigest=DIGEST_A,
        status="COMPLETED",
        resultDigest=DIGEST_B,
        tokens=3,
        cost=0.25,
        reasonCode=None,
        attempts=1,
        createdAt=FIXED_CLOCK,
    )
    assert record.out() == WorkerTaskOut(
        id=record.id,
        candidateRunId=RUN_ID,
        roleSpecialty="cti_analyst",
        status="COMPLETED",
        tokens=3,
        cost=0.25,
        resultDigest=DIGEST_B,
        reasonCode=None,
    )


def test_budget_stops_the_next_task_before_exceeding_max_cost() -> None:
    calls: list[uuid.UUID] = []

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        calls.append(decision.profileId)
        return _completed(cost=1.0)

    store = InMemoryOrchestratorStore(
        profiles=(
            _candidate(PROFILE_CTI, "cti_analyst"),
            _candidate(PROFILE_HUNT, "threat_hunter"),
        )
    )
    request = _request(
        specialties=("cti_analyst", "threat_hunter"),
        budget=_budget(maxCost=1.0),
        min_cost=0.5,
    )

    def scenario(pool: AgentPool) -> Any:
        orch = _orchestrator(
            pool, store=store, memory=InMemoryAgentMemoryStore(), executor=executor
        )
        return orch.run(request=request)

    result = _run(scenario)
    assert calls == [PROFILE_CTI]
    statuses = {t.roleSpecialty: t.status for t in result.tasks}
    assert statuses == {"cti_analyst": "COMPLETED", "threat_hunter": BUDGET_STOPPED}
    assert result.stoppedReasonCode == BUDGET_STOPPED
    stopped = next(t for t in result.tasks if t.status == BUDGET_STOPPED)
    assert stopped.reasonCode == BUDGET_STOPPED
    assert stopped.tokens == 0 and stopped.cost == 0.0


def test_budget_stops_when_max_tokens_is_reached() -> None:
    calls: list[uuid.UUID] = []

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        calls.append(decision.profileId)
        return _completed(tokens=100)

    store = InMemoryOrchestratorStore(
        profiles=(
            _candidate(PROFILE_CTI, "cti_analyst"),
            _candidate(PROFILE_HUNT, "threat_hunter"),
        )
    )
    request = _request(
        specialties=("cti_analyst", "threat_hunter"),
        budget=_budget(maxTokens=100, maxCost=1000.0),
        min_cost=0.0,
    )

    def scenario(pool: AgentPool) -> Any:
        orch = _orchestrator(
            pool, store=store, memory=InMemoryAgentMemoryStore(), executor=executor
        )
        return orch.run(request=request)

    result = _run(scenario)
    assert calls == [PROFILE_CTI]
    assert result.stoppedReasonCode == BUDGET_STOPPED


def test_budget_state_charges_counters_and_reports_exhaustion() -> None:
    state = BudgetState(_budget(maxCost=1.0, maxTokens=10), clock=lambda: FIXED_CLOCK)
    assert state.can_afford(0.5)
    state.charge(_completed(tokens=10, cost=0.6, toolCalls=2))
    assert not state.can_afford(0.5)
    assert state.remaining_cost() == pytest.approx(0.4)


def test_agent_pool_bounds_concurrent_runs() -> None:
    gauge = _Gauge()

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        gauge.enter()
        try:
            time.sleep(0.05)
            return _completed(tokens=1, cost=0.0)
        finally:
            gauge.leave()

    limits = load_pool_limits({"AGENT_POOL_CONCURRENCY": "2", "AGENT_POOL_QUEUE": "16"})

    async def scenario() -> Any:
        pool = AgentPool(max_concurrency=limits[0], max_queue=limits[1])
        await pool.start()
        try:
            orch = _orchestrator(
                pool,
                store=InMemoryOrchestratorStore(
                    profiles=(
                        _candidate(PROFILE_CTI, "cti_analyst"),
                        _candidate(PROFILE_HUNT, "threat_hunter"),
                    )
                ),
                memory=InMemoryAgentMemoryStore(),
                executor=executor,
            )
            await asyncio.gather(
                *(
                    orch.run(
                        request=_request(
                            candidate_run_id=uuid.uuid4(),
                            specialties=("cti_analyst", "threat_hunter"),
                        )
                    )
                    for _ in range(6)
                )
            )
            return pool.stats()
        finally:
            await pool.stop()

    stats = asyncio.run(scenario())
    assert limits == (2, 16)
    assert gauge.peak <= 2, f"semaphore breached: peak {gauge.peak}"
    assert stats.peak <= 2
    assert stats.completed == 12


def _memory_write(**over: Any) -> MemoryWrite:
    values: dict[str, Any] = {
        "customerId": ORG_A,
        "agentProfileId": PROFILE_CTI,
        "profileVersion": 1,
        "candidateRunId": RUN_ID,
        "reportRevisionId": None,
        "entryType": "ROUTING_DECISION",
        "payload": {
            "profileId": str(PROFILE_CTI),
            "reasonCode": REASON_ROLE_MATCH,
            "inputDigest": DIGEST_A,
        },
        "createdBy": ANALYST_A,
    }
    values.update(over)
    return MemoryWrite(**values)


def test_memory_append_and_read_are_bounded_to_a_180_day_window() -> None:
    store = InMemoryAgentMemoryStore()
    now = FIXED_CLOCK
    fresh = build_memory_entry(
        _memory_write(), entry_id=uuid.uuid4(), created_at=now - timedelta(days=10)
    )
    stale = build_memory_entry(
        _memory_write(), entry_id=uuid.uuid4(), created_at=now - timedelta(days=200)
    )
    store.append(fresh)
    store.append(stale)
    cutoff = retention_cutoff(now)
    assert cutoff == now - timedelta(days=MEMORY_RETENTION_DAYS)
    rows = store.list_for_profile(
        customer_id=ORG_A,
        agent_profile_id=PROFILE_CTI,
        profile_version=1,
        since=cutoff,
    )
    assert [row.id for row in rows] == [fresh.id]


def test_memory_never_returns_another_tenant() -> None:
    store = InMemoryAgentMemoryStore()
    foreign = build_memory_entry(
        _memory_write(customerId=ORG_B),
        entry_id=uuid.uuid4(),
        created_at=FIXED_CLOCK,
    )
    store.append(foreign)
    assert (
        store.list_for_profile(
            customer_id=ORG_A,
            agent_profile_id=PROFILE_CTI,
            profile_version=1,
            since=retention_cutoff(FIXED_CLOCK),
        )
        == ()
    )


def test_memory_rejects_a_secret_or_raw_report_payload() -> None:
    with pytest.raises(MemoryPolicyError):
        memory_module.validate_payload("REPORT_PROCESSED", {"apiKey": "sk-synthetic"})
    with pytest.raises(MemoryPolicyError):
        memory_module.validate_payload(
            "REPORT_PROCESSED", {"reportBody": "SYNTHETIC_REPORT_BODY_x"}
        )
    with pytest.raises(MemoryPolicyError):
        memory_module.validate_payload("REPORT_PROCESSED", {"unknown": "value"})


def test_memory_rejects_a_digest_that_is_not_64_hex_and_an_oversize_payload() -> None:
    with pytest.raises(MemoryPolicyError):
        memory_module.validate_payload(
            "TOOL_RESULT_DIGEST",
            {"tool": "extract_ttps", "argsDigest": "not-a-digest", "resultDigest": DIGEST_A},
        )
    with pytest.raises(MemoryPolicyError):
        memory_module.validate_payload(
            "REPORT_PROCESSED",
            {"reportDigest": DIGEST_A, "reportRevisionId": "x" * (MEMORY_MAX_PAYLOAD_BYTES + 1)},
        )


def test_memory_digest_is_stable_and_order_independent() -> None:
    payload_a = {"profileId": str(PROFILE_CTI), "reasonCode": "ROLE_MATCH", "inputDigest": DIGEST_A}
    payload_b = {"inputDigest": DIGEST_A, "reasonCode": "ROLE_MATCH", "profileId": str(PROFILE_CTI)}
    assert content_digest(payload_a) == content_digest(payload_b)
    assert re.fullmatch(r"[0-9a-f]{64}", content_digest(payload_a))
    entry = build_memory_entry(_memory_write(), entry_id=uuid.uuid4(), created_at=FIXED_CLOCK)
    assert entry.contentDigest == content_digest(payload_a)


def test_memory_write_binds_a_report_revision_only_to_a_processed_report() -> None:
    with pytest.raises(PydanticValidationError):
        _memory_write(entryType="ROUTING_DECISION", reportRevisionId=REPORT_REV)


def test_orchestrator_writes_a_routing_memory_entry_per_new_task() -> None:
    store = InMemoryOrchestratorStore(profiles=(_candidate(PROFILE_CTI, "cti_analyst"),))
    memory = InMemoryAgentMemoryStore()

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        return _completed()

    def scenario(pool: AgentPool) -> Any:
        orch = _orchestrator(pool, store=store, memory=memory, executor=executor)
        return orch.run(request=_request())

    _run(scenario)
    entries = memory.list_for_profile(
        customer_id=ORG_A,
        agent_profile_id=PROFILE_CTI,
        profile_version=1,
        since=retention_cutoff(FIXED_CLOCK),
    )
    assert len(entries) == 1
    assert entries[0].entryType == "ROUTING_DECISION"
    assert entries[0].payload["inputDigest"] == plan_routes(
        request=_request(), profiles=(_candidate(PROFILE_CTI, "cti_analyst"),)
    )[0].inputDigest


def test_routing_memory_fact_uses_the_decision_reason_not_the_executor() -> None:
    def fact_reason(executor_reason: str | None) -> str:
        store = InMemoryOrchestratorStore(
            profiles=(_candidate(PROFILE_CTI, "cti_analyst", departments=("soc",)),)
        )
        memory = InMemoryAgentMemoryStore()

        def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
            return _completed(reasonCode=executor_reason)

        def scenario(pool: AgentPool) -> Any:
            orch = _orchestrator(pool, store=store, memory=memory, executor=executor)
            return orch.run(request=_request(departments=("soc",)))

        _run(scenario)
        entries = memory.list_for_profile(
            customer_id=ORG_A,
            agent_profile_id=PROFILE_CTI,
            profile_version=1,
            since=retention_cutoff(FIXED_CLOCK),
        )
        assert len(entries) == 1
        return str(entries[0].payload["reasonCode"])

    assert fact_reason(None) == REASON_ROLE_DEPARTMENT_MATCH
    assert fact_reason("EXECUTOR_REASON") == REASON_ROLE_DEPARTMENT_MATCH


def test_memory_modules_never_reference_other_stores() -> None:
    for module in (routing_module, memory_module, orchestrator_module, store_module):
        source = inspect.getsource(module)
        for forbidden in ("analysis.hypotheses", "products.", "memory.entries", "memory.facts"):
            assert forbidden not in source
        assert not re.search(r"(?<![a-z_])memory\.\w", source)


def test_execution_events_order_by_created_at_then_id() -> None:
    base = FIXED_CLOCK
    same_moment = [
        ExecutionEvent(
            id=uuid.UUID(int=value),
            candidateRunId=RUN_ID,
            eventType="TASK",
            status="COMPLETED",
            reasonCode=None,
            digest=None,
            createdAt=base,
        )
        for value in (5, 1, 3)
    ]
    later = ExecutionEvent(
        id=uuid.UUID(int=2),
        candidateRunId=RUN_ID,
        eventType="MEMORY",
        status="ROUTING_DECISION",
        reasonCode=None,
        digest=DIGEST_A,
        createdAt=base + timedelta(seconds=1),
    )
    ordered = order_execution_events([*same_moment, later])
    expected = [*sorted(uuid.UUID(int=value) for value in (5, 1, 3)), later.id]
    assert [event.id for event in ordered] == expected


def test_execution_event_carries_no_report_text() -> None:
    assert set(ExecutionEvent.model_fields) == {
        "id",
        "candidateRunId",
        "eventType",
        "status",
        "reasonCode",
        "digest",
        "createdAt",
    }


def test_execution_event_stream_after_a_run_is_ordered_and_text_free() -> None:
    store = InMemoryOrchestratorStore(profiles=(_candidate(PROFILE_CTI, "cti_analyst"),))

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        return _completed()

    async def scenario(pool: AgentPool) -> Any:
        orch = _orchestrator(
            pool, store=store, memory=InMemoryAgentMemoryStore(), executor=executor
        )
        orch_result = await orch.run(request=_request())
        events = orch.execution_events(customer_id=ORG_A, candidate_run_id=RUN_ID)
        return orch_result, events

    _result, events = _run(scenario)
    assert {event.eventType for event in events} == {"TASK", "MEMORY"}
    assert list(events) == list(order_execution_events(events))
    for event in events:
        assert set(event.model_dump()) == {
            "id",
            "candidateRunId",
            "eventType",
            "status",
            "reasonCode",
            "digest",
            "createdAt",
        }


def test_orchestrator_modules_have_no_execution_or_network_primitives() -> None:
    for module in (routing_module, memory_module, orchestrator_module):
        source = inspect.getsource(module)
        for forbidden in ("subprocess", "eval(", "exec(", "socket"):
            assert forbidden not in source


def test_orchestrator_run_opens_no_socket() -> None:
    store = InMemoryOrchestratorStore(profiles=(_candidate(PROFILE_CTI, "cti_analyst"),))

    def executor(decision: Any, context: TaskContext) -> WorkerTaskResult:
        # The worker path is the only egress-capable step; the asyncio plumbing
        # itself may use a local socketpair, so the guard wraps the executor.
        with socket_guard():
            return _completed()

    def scenario(pool: AgentPool) -> Any:
        orch = _orchestrator(
            pool, store=store, memory=InMemoryAgentMemoryStore(), executor=executor
        )
        return orch.run(request=_request())

    result = _run(scenario)
    assert result.tasks[0].status == "COMPLETED"


def _guarded(engine: Any) -> Any:
    return _guard_context(engine)


@contextmanager
def _guard_context(engine: Any) -> Any:
    # The seed and the scoped cleanup touch append-only tables whose immutable
    # triggers reject every DELETE, so all user triggers must be off while the
    # fixture rows are written and removed.
    tables = (
        "multiagent.agent_memory",
        "multiagent.worker_tasks",
        "multiagent.candidate_runs",
        "multiagent.agent_profiles",
        "governance.audit_events",
        "customers.pir_revisions",
        "customers.inventory_revisions",
        "intelligence.report_revisions",
        "intelligence.reports",
        "agents.agent_definitions",
        "identity.customer_access",
        "identity.user_roles",
        "identity.users",
        "customers.organizations",
    )
    try:
        with engine.begin() as connection:
            for table in tables:
                connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            yield connection
    finally:
        with engine.begin() as connection:
            for table in tables:
                connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _delete_scoped(connection: Any) -> None:
    for statement in (
        "DELETE FROM multiagent.agent_memory WHERE customer_id = :a",
        "DELETE FROM multiagent.worker_tasks WHERE customer_id = :a",
        "DELETE FROM multiagent.candidate_runs WHERE customer_id = :a",
        "DELETE FROM multiagent.agent_profiles WHERE customer_id = :a",
        "DELETE FROM governance.audit_events WHERE customer_id = :a",
        "DELETE FROM customers.pir_revisions WHERE customer_id = :a",
        "DELETE FROM customers.inventory_revisions WHERE customer_id = :a",
        "DELETE FROM intelligence.report_revisions WHERE report_id = :report",
        "DELETE FROM intelligence.reports WHERE id = :report",
        "DELETE FROM agents.agent_definitions WHERE customer_id = :a",
        "DELETE FROM identity.customer_access WHERE customer_id = :a",
        "DELETE FROM identity.user_roles WHERE user_id = :analyst",
        "DELETE FROM identity.users WHERE id = :analyst",
        "DELETE FROM customers.organizations WHERE id = :a",
    ):
        connection.execute(
            text(statement),
            {"a": ORG_A, "analyst": ANALYST_A, "report": REPORT_REV},
        )


def _seed(connection: Any) -> None:
    connection.execute(
        text(
            "INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem) "
            "VALUES (:a, 'M15-05 orchestrator', 'aviation', ARRAY['Kazakhstan'], "
            "ARRAY['synthetic'], 'qradar') ON CONFLICT DO NOTHING"
        ),
        {"a": ORG_A},
    )
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
            "VALUES (:id, :email, 'M15-05 analyst', true) ON CONFLICT DO NOTHING"
        ),
        {"id": ANALYST_A, "email": "m15o-analyst@example.test"},
    )
    connection.execute(
        text(
            "INSERT INTO identity.user_roles (user_id, role_name) "
            "VALUES (:id, 'ANALYST') ON CONFLICT DO NOTHING"
        ),
        {"id": ANALYST_A},
    )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
            "VALUES (:id, :a, 'write') ON CONFLICT DO NOTHING"
        ),
        {"id": ANALYST_A, "a": ORG_A},
    )
    connection.execute(
        text(
            "INSERT INTO agents.agent_definitions (revision_id, customer_id, definition_id, "
            "version, name, role, system_prompt, skills, model, tool_allowlist, customer_scope, "
            "guardrails, output_schema, status, created_by) VALUES "
            "(:rev, :a, :def, 1, 'M15-05 def', 'hypothesis_generator', 'Synthetic M15-05.', "
            "'[]'::jsonb, 'synthetic-model', ARRAY['extract_ttps'], :a, '{}'::jsonb, "
            "'{}'::jsonb, 'PROPOSED', :analyst) ON CONFLICT DO NOTHING"
        ),
        {"rev": DEF_CTI, "a": ORG_A, "def": DEF_CTI, "analyst": ANALYST_A},
    )
    connection.execute(
        text(
            "INSERT INTO governance.audit_events (id, actor_id, action, object_type, "
            "object_id, customer_id, correlation_id, payload) VALUES "
            "(:id, :analyst, 'AGENT_DEFINITION_APPROVED', 'agent_definition', :def, :a, "
            "'-', jsonb_build_object('version', 1))"
        ),
        {"id": uuid.uuid4(), "analyst": ANALYST_A, "def": DEF_CTI, "a": ORG_A},
    )
    connection.execute(
        text(
            "INSERT INTO intelligence.reports (id, source_key) VALUES (:report, 'feed:m15-05') "
            "ON CONFLICT DO NOTHING"
        ),
        {"report": REPORT_REV},
    )
    connection.execute(
        text(
            "INSERT INTO intelligence.report_revisions (id, report_id, revision_no, title, "
            "summary, affected_platforms, applicability, sectors, geography, content_digest) "
            "VALUES (:id, :report, 1, 'M15-05 report', 'Synthetic.', ARRAY['synthetic-vpn'], "
            "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :digest) ON CONFLICT DO NOTHING"
        ),
        {"id": REPORT_REV, "report": REPORT_REV, "digest": DIGEST_A},
    )
    connection.execute(
        text(
            "INSERT INTO customers.inventory_revisions (id, customer_id, revision_no, "
            "content, content_digest, schema_marker, created_by) VALUES "
            "(:id, :a, 1, '{\"sources\":[]}'::jsonb, :digest, 'synthetic-v1', :analyst) "
            "ON CONFLICT DO NOTHING"
        ),
        {"id": INVENTORY_REV, "a": ORG_A, "digest": DIGEST_B, "analyst": ANALYST_A},
    )
    connection.execute(
        text(
            "INSERT INTO customers.pir_revisions (id, customer_id, revision_no, content, "
            "content_digest, schema_marker, created_by) VALUES "
            "(:id, :a, 1, '{\"priority\":[]}'::jsonb, :digest, 'synthetic-v1', :analyst) "
            "ON CONFLICT DO NOTHING"
        ),
        {"id": PIR_REV, "a": ORG_A, "digest": DIGEST_C, "analyst": ANALYST_A},
    )
    connection.execute(
        text(
            "INSERT INTO multiagent.agent_profiles (revision_id, customer_id, profile_id, "
            "version, definition_id, definition_version, role_specialty, provider_alias, "
            "routing_policy, memory_policy, created_by) VALUES "
            "(:rev, :a, :profile, 1, :def, 1, 'cti_analyst', 'in_contour', '{}'::jsonb, "
            "'{}'::jsonb, :analyst) ON CONFLICT DO NOTHING"
        ),
        {
            "rev": DEF_CTI,
            "a": ORG_A,
            "profile": PROFILE_CTI,
            "def": DEF_CTI,
            "analyst": ANALYST_A,
        },
    )
    connection.execute(
        text(
            "INSERT INTO multiagent.candidate_runs (id, customer_id, analyst_id, "
            "report_revision_id, report_digest, inventory_revision_id, inventory_digest, "
            "pir_revision_id, pir_digest, yaml_snapshot_digest, status, budget) VALUES "
            "(:run, :a, :analyst, :report, :rd, :inv, :idig, :pir, :pdig, :yd, 'QUEUED', "
            "CAST(:budget AS jsonb)) ON CONFLICT DO NOTHING"
        ),
        {
            "run": RUN_ID,
            "a": ORG_A,
            "analyst": ANALYST_A,
            "report": REPORT_REV,
            "rd": DIGEST_A,
            "inv": INVENTORY_REV,
            "idig": DIGEST_B,
            "pir": PIR_REV,
            "pdig": DIGEST_C,
            "yd": "0" * 64,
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


@db
def test_sql_adapters_round_trip_against_current_head() -> None:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    try:
        with _guarded(migrator) as connection:
            version = str(
                connection.execute(
                    text("SELECT version_num FROM public.alembic_version")
                ).scalar_one()
            )
            assert version == HEAD_REVISION, "0051 must be the head"
            _delete_scoped(connection)
            _seed(connection)

        with Session(runtime) as session, session.begin():
            orchestrator_store = SqlOrchestratorStore(session)
            profiles = orchestrator_store.list_profiles(customer_id=ORG_A)
            assert [profile.profileId for profile in profiles] == [PROFILE_CTI]
            assert profiles[0].definitionApproved is True

            record = WorkerTaskRecord(
                id=uuid.uuid4(),
                customerId=ORG_A,
                candidateRunId=RUN_ID,
                agentProfileId=PROFILE_CTI,
                profileVersion=1,
                roleSpecialty="cti_analyst",
                inputDigest=DIGEST_A,
                status="COMPLETED",
                resultDigest=DIGEST_D,
                tokens=5,
                cost=0.25,
                reasonCode=None,
                attempts=1,
                createdAt=FIXED_CLOCK,
            )
            stored, created = orchestrator_store.record_worker_task(record)
            repeat, created_again = orchestrator_store.record_worker_task(record)
            assert created is True and created_again is False
            assert stored.id == repeat.id == record.id

            memory_store = SqlAgentMemoryStore(session)
            entry = build_memory_entry(
                MemoryWrite(
                    customerId=ORG_A,
                    agentProfileId=PROFILE_CTI,
                    profileVersion=1,
                    candidateRunId=RUN_ID,
                    entryType="ROUTING_DECISION",
                    payload={
                        "profileId": str(PROFILE_CTI),
                        "reasonCode": REASON_ROLE_MATCH,
                        "inputDigest": DIGEST_A,
                    },
                    createdBy=ANALYST_A,
                ),
                entry_id=uuid.uuid4(),
                created_at=FIXED_CLOCK,
            )
            memory_store.append(entry)
            rows = memory_store.list_for_profile(
                customer_id=ORG_A,
                agent_profile_id=PROFILE_CTI,
                profile_version=1,
                since=retention_cutoff(FIXED_CLOCK),
            )
            assert [row.id for row in rows] == [entry.id]

            events = orchestrator_store.list_task_events(
                customer_id=ORG_A, candidate_run_id=RUN_ID
            )
            assert [event.eventType for event in events] == ["TASK"]
            assert events[0].status == "COMPLETED"

        with migrator.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM multiagent.worker_tasks "
                    "WHERE candidate_run_id = :run"
                ),
                {"run": RUN_ID},
            ).scalar_one() == 1
    finally:
        with _guarded(migrator) as connection:
            _delete_scoped(connection)
        migrator.dispose()
        runtime.dispose()


class _Gauge:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active = 0
        self.peak = 0

    def enter(self) -> None:
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)

    def leave(self) -> None:
        with self._lock:
            self.active -= 1
