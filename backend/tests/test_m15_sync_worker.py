"""M15-SVC-01: scheduled Threadlinqs sync worker.

Pure tests only: no database, no sockets, no live provider calls. The discovery
reader and the paid fetcher are injected fakes, so every path runs under
``socket_guard()``. The durable ``0050`` layer is proved separately by the
``tests/sql/0050_sync_*.sql`` probes.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.integrations.threadlinqs_feed_port.credits import (
    THREAT_CREDIT_COST,
    CreditBudget,
    CreditGuard,
    CreditLedger,
)
from app.integrations.threadlinqs_feed_port.feed_discovery import FeedDiscovery
from app.modules.feed_sync import cache as cache_module
from app.modules.feed_sync import fanout as fanout_module
from app.modules.feed_sync import store as store_module
from app.modules.feed_sync import worker as worker_module
from app.modules.feed_sync.cache import GlobalThreatCache
from app.modules.feed_sync.contracts import (
    CachedThreat,
    ClientFanout,
    ClientTarget,
    JobContext,
    SyncFeedItem,
    SyncRun,
)
from app.modules.feed_sync.cursor import compute_delta, cursor_token
from app.modules.feed_sync.fanout import (
    DeterministicHypothesisFanout,
    HarnessHypothesisFanout,
    deterministic_artifact_id,
)
from app.modules.feed_sync.store import InMemorySyncStore, SqlSyncStore
from app.modules.feed_sync.worker import SyncWorker, sync_feed_item
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    HypothesisProposalBatch,
    RunContext,
    TriggerRef,
    trigger_digest,
)
from app.modules.hunting.hunt_card_generator import HuntReportRevision
from app.integrations.model_port.cloud_model_adapter import (
    CloudHypothesisRequest,
    CloudModelResponseRef,
    HypothesisModelPort,
    canonical_body,
)
from app.modules.agents.workers import BudgetLimits
from tests.m8_llm_spy import socket_guard

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)
FIXED_CLOCK = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
SOURCE_KEY = "intel.threadlinqs.com/mcp"

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000015a000")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000015b000")
ORG_C = uuid.UUID("00000000-0000-4000-8000-00000015c000")
REPORT_REV = uuid.UUID("00000000-0000-4000-8000-00000015e001")
INVENTORY_REV = uuid.UUID("00000000-0000-4000-8000-00000015e002")
DIGEST_A = "a" * 64
DIGEST_B = "b" * 64

# M15-SVC-01c: job-level inputs for the real harness adapter.
HARNESS_REPORT_ID = uuid.UUID("00000000-0000-4000-8000-00000015f001")
HARNESS_REVISION_ID = uuid.UUID("00000000-0000-4000-8000-00000015f002")
HARNESS_REPORT_DIGEST = "5a" * 32
HARNESS_PROFILE_REV = uuid.UUID("00000000-0000-4000-8000-00000015f003")
HARNESS_PROFILE_DIGEST = "5b" * 32
HARNESS_REPORT_BODY = (
    "SYNTHETIC_M15_SVC_01C_REPORT Campaign overview. "
    "WINWORD.EXE spawned powershell.exe with -enc from "
    "C:\\Users\\alice\\AppData\\Temp\\dropper.bin during T1059.001 and T1053.005 "
    "execution. A second stage used -EncodedCommand with EventID=4688 from "
    "C:\\ProgramData\\svc\\payload.ps1 during T1105 transfer."
)


def _feed(items: Sequence[object]) -> dict[str, Any]:
    return {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "Synthetic sync feed",
        "items": list(items),
    }


def _item(external_id: str, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": external_id,
        "external_id": external_id,
        "title": f"Synthetic {external_id}",
        "date_published": "2027-01-01T09:15:00Z",
    }
    item.update(extra)
    return item


def _locked(external_id: str) -> dict[str, Any]:
    return _item(external_id, locked=True, unlock={"code": "credits_required"})


def _target(
    customer_id: uuid.UUID = ORG_A, techniques: Sequence[str] = ("T1059.001",)
) -> ClientTarget:
    return ClientTarget(
        customerId=customer_id,
        reportRevisionId=REPORT_REV,
        inventoryRevisionId=INVENTORY_REV,
        inventoryDigest=DIGEST_A,
        approvedTechniques=tuple(techniques),
    )


def _job(*targets: ClientTarget, run_id: uuid.UUID | None = None) -> JobContext:
    return JobContext(runId=run_id or uuid.uuid4(), customers=tuple(targets))


def _threat(external_id: str, techniques: Sequence[str] = ("T1059.001",)) -> CachedThreat:
    return CachedThreat(
        externalId=external_id,
        payloadDigest=DIGEST_B,
        publishedAt=FIXED_CLOCK,
        title=f"Threat {external_id}",
        techniques=tuple(techniques),
        locked=False,
        source="synthetic-v9",
    )


class _Fetch:
    def __init__(self, techniques: Sequence[str] = ("T1059.001",)) -> None:
        self.calls: list[str] = []
        self._techniques = tuple(techniques)

    def __call__(self, external_id: str) -> CachedThreat:
        self.calls.append(external_id)
        return _threat(external_id, self._techniques)


def _guard(
    *,
    accounts: Sequence[Mapping[str, object]] | None = None,
    reserve: int = 0,
    max_backoff_retries: int = 0,
) -> CreditGuard:
    responses = list(
        accounts
        or [{"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}]
    )
    ledger = CreditLedger(clock=lambda: FIXED_CLOCK)
    budget = CreditBudget(ledger=ledger, reserve=reserve)
    state = {"index": 0}

    def reader() -> Mapping[str, object]:
        index = min(state["index"], len(responses) - 1)
        state["index"] += 1
        return responses[index]

    return CreditGuard(
        budget=budget,
        account_reader=reader,
        max_backoff_retries=max_backoff_retries,
        sleeper=lambda _delay: None,
    )


def _worker(
    *,
    payload: Mapping[str, object],
    fetch: _Fetch,
    guard: CreditGuard,
    store: InMemorySyncStore,
    cache: GlobalThreatCache | None = None,
    kill_switch: bool = False,
    max_threats_per_run: int = 150,
) -> SyncWorker:
    return SyncWorker(
        discovery=FeedDiscovery(lambda: payload),
        paid_fetcher=fetch,
        cache=cache if cache is not None else GlobalThreatCache(),
        credit_guard=guard,
        fanout=DeterministicHypothesisFanout(),
        store=store,
        source_key=SOURCE_KEY,
        clock=lambda: FIXED_CLOCK,
        kill_switch=kill_switch,
        max_threats_per_run=max_threats_per_run,
    )


# --- AC1: one threat bought once, N clients share one copy ----------------


def test_one_locked_threat_is_bought_once_for_many_clients() -> None:
    payload = _feed([_locked("TL-2027-1001")])
    fetch = _Fetch()
    store = InMemorySyncStore()
    guard = _guard()
    worker = _worker(payload=payload, fetch=fetch, guard=guard, store=store)
    with socket_guard():
        result = worker.run(_job(_target(ORG_A), _target(ORG_B)))

    assert fetch.calls == ["TL-2027-1001"]
    assert result.run.threatsFetched == 1
    assert result.run.creditsSpent == THREAT_CREDIT_COST
    assert result.run.status == "COMPLETED"
    assert result.run.reasonCode == "ok"
    assert {fanout.customerId for fanout in result.fanouts} == {ORG_A, ORG_B}
    assert len(result.fanouts) == 2
    assert guard.budget.ledger.spent_today == THREAT_CREDIT_COST
    assert len(store.fanouts) == 2
    assert len(store.runs) == 1


def test_every_delta_threat_is_bought_once_even_when_unlocked() -> None:
    # The discovery summary carries no technique, so the worker buys the full
    # threat once; an unlocked entry is still one purchase, not a free pass.
    payload = _feed([_item("TL-2027-1002")])
    fetch = _Fetch()
    guard = _guard()
    worker = _worker(payload=payload, fetch=fetch, guard=guard, store=InMemorySyncStore())
    with socket_guard():
        result = worker.run(_job(_target(ORG_A)))
    assert fetch.calls == ["TL-2027-1002"]
    assert result.run.creditsSpent == THREAT_CREDIT_COST
    assert result.run.threatsFetched == 1
    assert guard.budget.ledger.spent_today == THREAT_CREDIT_COST
    assert len(result.fanouts) == 1


def test_a_second_run_reuses_the_global_cache_without_a_second_charge() -> None:
    payload = _feed([_locked("TL-2027-1003")])
    fetch = _Fetch()
    guard = _guard()
    cache = GlobalThreatCache()
    worker_a = _worker(
        payload=payload, fetch=fetch, guard=guard, store=InMemorySyncStore(), cache=cache
    )
    # A fresh store has an empty cursor, so the entry is a delta again; only the
    # shared global cache stops a second purchase.
    worker_b = _worker(
        payload=payload, fetch=fetch, guard=guard, store=InMemorySyncStore(), cache=cache
    )
    with socket_guard():
        first = worker_a.run(_job(_target(ORG_A), _target(ORG_B)))
        second = worker_b.run(_job(_target(ORG_A), _target(ORG_B)))
    assert first.run.creditsSpent == THREAT_CREDIT_COST
    assert second.run.creditsSpent == 0
    assert second.run.threatsFetched == 1
    assert fetch.calls == ["TL-2027-1003"]
    assert len(cache) == 1


# --- AC2: the client comes from the job context, never from feed data ------


def test_feed_tenant_fields_never_select_the_address() -> None:
    item = _item("TL-2027-2001")
    item["customerId"] = str(ORG_B)
    item["customer_id"] = str(ORG_B)
    item["tenant"] = str(ORG_B)
    payload = _feed([item])
    fetch = _Fetch()
    store = InMemorySyncStore()
    worker = _worker(payload=payload, fetch=fetch, guard=_guard(), store=store)
    with socket_guard():
        result = worker.run(_job(_target(ORG_A)))

    assert {fanout.customerId for fanout in result.fanouts} == {ORG_A}
    assert ORG_B not in {fanout.customerId for fanout in result.fanouts}
    assert len(result.fanouts) == 1


def test_client_fanout_copies_the_tenant_from_the_job_context() -> None:
    payload = _feed([_item("TL-2027-2002")])
    worker = _worker(payload=payload, fetch=_Fetch(), guard=_guard(), store=InMemorySyncStore())
    with socket_guard():
        result = worker.run(_job(_target(ORG_B), _target(ORG_A)))
    assert [fanout.customerId for fanout in result.fanouts] == [ORG_B, ORG_A]


# --- AC3: incremental cursor / delta ---------------------------------------


def test_repeat_run_without_new_data_buys_nothing_and_duplicates_nothing() -> None:
    payload = _feed([_locked("TL-2027-3001")])
    fetch = _Fetch()
    guard = _guard()
    store = InMemorySyncStore()
    worker = _worker(payload=payload, fetch=fetch, guard=guard, store=store)
    with socket_guard():
        first = worker.run(_job(_target(ORG_A)))
        second = worker.run(_job(_target(ORG_A)))

    assert first.run.reasonCode == "ok"
    assert second.run.reasonCode == "no_new_data"
    assert second.run.status == "COMPLETED"
    assert second.run.threatsFetched == 0
    assert second.run.creditsSpent == 0
    assert second.fanouts == ()
    assert second.run.cursorAfter == second.run.cursorBefore == first.run.cursorAfter
    assert fetch.calls == ["TL-2027-3001"]


def test_an_updated_threat_is_a_delta_and_is_bought_again() -> None:
    fetch = _Fetch()
    guard = _guard()
    store = InMemorySyncStore()
    first_worker = _worker(
        payload=_feed([_item("TL-2027-3002")]), fetch=fetch, guard=guard, store=store
    )
    second_worker = _worker(
        payload=_feed(
            [_item("TL-2027-3002", title="Updated", date_published="2027-01-02T09:15:00Z")]
        ),
        fetch=fetch,
        guard=guard,
        store=store,
    )
    with socket_guard():
        first = first_worker.run(_job(_target(ORG_A)))
        second = second_worker.run(_job(_target(ORG_A)))
    assert first.run.reasonCode == "ok"
    assert second.run.reasonCode == "ok"
    assert second.run.threatsFetched == 1
    assert second.run.cursorAfter != first.run.cursorAfter


def test_cursor_token_is_stable_and_order_independent() -> None:
    state = {"b": DIGEST_B, "a": DIGEST_A}
    assert cursor_token(state) == cursor_token({"a": DIGEST_A, "b": DIGEST_B})
    assert cursor_token({}) != cursor_token(state)


def test_compute_delta_flags_new_and_updated_items_only() -> None:
    def _sync_item(external_id: str, digest: str) -> SyncFeedItem:
        return SyncFeedItem(
            externalId=external_id,
            publishedAt=FIXED_CLOCK,
            digest=digest,
            title="t",
        )

    previous = {"old": DIGEST_A}
    delta, state = compute_delta(
        previous,
        [_sync_item("old", DIGEST_A), _sync_item("new", DIGEST_B)],
    )
    assert [item.externalId for item in delta] == ["new"]
    assert state == {"old": DIGEST_A, "new": DIGEST_B}

    updated, _ = compute_delta({"old": DIGEST_A}, [_sync_item("old", DIGEST_B)])
    assert [item.externalId for item in updated] == ["old"]


def test_sync_feed_item_folds_id_time_lock_and_title_into_the_digest() -> None:
    base = _item("TL-2027-3003")
    discovery = FeedDiscovery(lambda: _feed([base]))
    first = sync_feed_item(discovery.discover().items[0])
    changed = FeedDiscovery(lambda: _feed([_item("TL-2027-3003", title="New")]))
    second = sync_feed_item(changed.discover().items[0])
    assert first.externalId == second.externalId == "TL-2027-3003"
    assert first.digest != second.digest


# --- AC4: deterministic hypothesis per client, 0 LLM ------------------------


def test_deterministic_hypothesis_pass_and_fail_by_inventory() -> None:
    payload = _feed([_item("TL-2027-4001")])
    fetch = _Fetch(("T1059.001",))
    worker = _worker(payload=payload, fetch=fetch, guard=_guard(), store=InMemorySyncStore())
    with socket_guard():
        result = worker.run(
            _job(_target(ORG_A, ("T1059.001",)), _target(ORG_B, ("T1566.001",)))
        )
    by_customer = {fanout.customerId: fanout for fanout in result.fanouts}
    assert by_customer[ORG_A].verdict == "PASS"
    assert by_customer[ORG_A].score == 25
    assert by_customer[ORG_A].reasonCodes == ()
    assert by_customer[ORG_B].verdict == "FAIL"
    assert by_customer[ORG_B].score == 0
    assert "no_approved_technique" in by_customer[ORG_B].reasonCodes
    assert all(fanout.queueRef for fanout in result.fanouts)
    assert all(fanout.artifactId is not None for fanout in result.fanouts)


def test_deterministic_artifact_id_is_stable() -> None:
    target = _target(ORG_A)
    threat = _threat("TL-2027-4002")
    first = deterministic_artifact_id(target, threat)
    second = deterministic_artifact_id(target, threat)
    assert first == second
    assert deterministic_artifact_id(_target(ORG_B), threat) != first


def test_feed_sync_has_no_llm_or_network_imports() -> None:
    for module in (worker_module, fanout_module, cache_module, store_module):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for forbidden in (
            "import socket",
            "urllib",
            "requests",
            "httpx",
            "aiohttp",
            "openai",
            "anthropic",
            "cloud_model_adapter",
            "model_gateway",
            "run_egress",
            "call_tool",
        ):
            assert forbidden not in source, f"{module.__name__}: {forbidden}"


# --- M15-SVC-01c: the real adapter runs the existing v2 generator -> H1 ----


def _harness_report() -> HuntReportRevision:
    return HuntReportRevision(
        report_id=HARNESS_REPORT_ID,
        report_revision_id=HARNESS_REVISION_ID,
        revision_no=1,
        report_digest=HARNESS_REPORT_DIGEST,
        title="Synthetic M15-SVC-01c report",
        body=HARNESS_REPORT_BODY,
        affected_platforms=("synthetic-vpn",),
        applicability="partial",
        sectors=("aviation",),
        geography=("Kazakhstan",),
    )


def _harness_context() -> RunContext:
    ref = TriggerRef.model_validate(
        {
            "reportId": str(HARNESS_REPORT_ID),
            "reportRevisionId": str(HARNESS_REVISION_ID),
            "reportDigest": HARNESS_REPORT_DIGEST,
        }
    )
    return RunContext.model_validate(
        {
            "schemaVersion": 1,
            "customerId": str(ORG_A),
            "runId": str(uuid.uuid4()),
            "trigger": {
                "kind": "REPORT_REVISION",
                "ref": ref.model_dump(mode="json"),
                "triggerDigest": trigger_digest(ref),
            },
            "reportId": str(HARNESS_REPORT_ID),
            "reportRevisionId": str(HARNESS_REVISION_ID),
            "reportDigest": HARNESS_REPORT_DIGEST,
            "profileRevisionId": str(HARNESS_PROFILE_REV),
            "profileDigest": HARNESS_PROFILE_DIGEST,
            "inventoryRevisionId": str(INVENTORY_REV),
            "inventoryDigest": DIGEST_A,
            "relevance": {
                "outcome": "MATCH",
                "ruleVersion": "relevance-v1",
                "factors": ["platform:MATCH"],
            },
            "scope": {"assets": ["asset-a"], "segments": ["segment-a"], "exclusions": []},
            "budget": {
                "maxTokens": 2000,
                "maxCost": 1,
                "maxToolCalls": 12,
                "maxStages": 12,
            },
            "stageSetVersion": STAGE_SET_VERSION,
        }
    )


def _harness_inventory() -> dict[str, Any]:
    return {
        "log_sources": [
            {
                "name": "Windows Sysmon",
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": "verified",
            }
        ],
        "fields": [
            {
                "name": name,
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": "verified",
            }
            for name in ("Image", "CommandLine", "ParentImage", "User")
        ],
    }


def _harness_target(customer_id: uuid.UUID, techniques: Sequence[str]) -> ClientTarget:
    return ClientTarget(
        customerId=customer_id,
        reportRevisionId=HARNESS_REVISION_ID,
        inventoryRevisionId=INVENTORY_REV,
        inventoryDigest=DIGEST_A,
        approvedTechniques=tuple(techniques),
    )


class _HarnessRegistry:
    """The injected metadata registry: server-side alias and approved names only."""

    def organization_alias(self, customer_id: uuid.UUID) -> str:
        del customer_id
        return "synthetic-alias"

    def connected_log_source_types(self, customer_id: uuid.UUID) -> list[str]:
        del customer_id
        return ["windows_sysmon"]

    def approved_field_names(self, customer_id: uuid.UUID) -> list[str]:
        del customer_id
        return ["Image", "CommandLine", "ParentImage", "User"]


class _HarnessModel(HypothesisModelPort):
    """In-memory model port: records the four-field request, opens no socket."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def complete_hypothesis(
        self,
        request: CloudHypothesisRequest,
        *,
        customer_id: uuid.UUID,
        budget: BudgetLimits,
    ) -> CloudModelResponseRef:
        del customer_id, budget
        self.requests.append(canonical_body(request))
        return CloudModelResponseRef(
            text="in-contour synthetic completion",
            promptTokens=0,
            completionTokens=0,
            costEstimate=0.0,
            status="OK",
            attempts=1,
            payloadDigest="00" * 32,
        )


def test_harness_fanout_delivers_the_existing_v2_batch_to_h1_per_tenant() -> None:
    # AC4: the real HypothesisFanoutPort adapter runs the existing deterministic
    # generator and publishes its sealed S2 batch to the H1 queue, per client,
    # with the tenant taken only from the job context.
    published: list[Any] = []

    def enqueue(artifact: Any) -> str:
        published.append(artifact)
        return f"h1:{artifact.body['customerId']}:{artifact.digest[:12]}"

    model = _HarnessModel()
    fanout = HarnessHypothesisFanout(
        context=_harness_context(),
        report=_harness_report(),
        inventory_content=_harness_inventory(),
        metadata_registry=_HarnessRegistry(),
        enqueue=enqueue,
        model=model,
        clock=lambda: FIXED_CLOCK,
    )
    # A feed item that claims a foreign tenant must not move the address.
    item = _item("TL-2027-8001")
    item["customerId"] = str(ORG_C)
    item["tenant"] = str(ORG_C)
    payload = _feed([item])
    store = InMemorySyncStore()
    worker = SyncWorker(
        discovery=FeedDiscovery(lambda: payload),
        paid_fetcher=_Fetch(),
        cache=GlobalThreatCache(),
        credit_guard=_guard(),
        fanout=fanout,
        store=store,
        source_key=SOURCE_KEY,
        clock=lambda: FIXED_CLOCK,
    )
    with socket_guard():
        result = worker.run(
            _job(
                _harness_target(ORG_A, ("T1059.001",)),
                _harness_target(ORG_B, ("T1566.001",)),
            )
        )

    # One sealed S2 HYPOTHESIS_PROPOSAL artifact reached the H1 queue per client.
    assert len(published) == 2
    assert {artifact.artifact_type for artifact in published} == {"HYPOTHESIS_PROPOSAL"}
    assert {artifact.stage for artifact in published} == {"S2"}
    by_tenant = {artifact.body["customerId"]: artifact for artifact in published}
    assert set(by_tenant) == {str(ORG_A), str(ORG_B)}
    assert str(ORG_C) not in by_tenant  # the feed tenant claim never selects an address

    batch_a = HypothesisProposalBatch.model_validate(by_tenant[str(ORG_A)].body)
    batch_b = HypothesisProposalBatch.model_validate(by_tenant[str(ORG_B)].body)
    assert batch_a.schemaVersion == 2 and batch_b.schemaVersion == 2
    assert batch_a.customerId == ORG_A and batch_b.customerId == ORG_B
    assert "T1059.001" in {p.techniqueId for p in batch_a.proposals}
    assert all(p.assessment.quality.status == "PASS" for p in batch_a.proposals)

    # The adapter's own verdict mirrors the existing batch, not a private generator.
    assert {fanout.customerId for fanout in result.fanouts} == {ORG_A, ORG_B}
    assert all(fanout.verdict == "PASS" for fanout in result.fanouts)
    assert all(
        fanout.queueRef is not None and fanout.queueRef.startswith("h1:")
        for fanout in result.fanouts
    )
    assert model.requests  # the four-field model request ran (in-memory, no socket)
    assert all(set(request) <= {"organizationName", "logSourceTypes", "fieldNames", "techniqueId"} for request in model.requests)


# --- AC5: account, budget, reserve and fail-closed stops --------------------


@pytest.mark.parametrize(
    ("accounts", "reserve", "expected_reason"),
    [
        (
            [{"credits_remaining": 0, "credits_spent": 450, "daily_limit": 450}],
            0,
            "credits_required",
        ),
        ([{"error": {"code": "API_CAP_REACHED"}}], 0, "api_cap_reached"),
        ([{"error": {"code": "RATE_LIMITED"}}], 0, "rate_limited"),
        (
            [{"credits_remaining": 10, "credits_spent": 440, "daily_limit": 450}],
            30,
            "budget_stop",
        ),
    ],
)
def test_credit_stop_is_fail_closed_and_audited(
    accounts: Sequence[Mapping[str, object]], reserve: int, expected_reason: str
) -> None:
    payload = _feed([_locked("TL-2027-5001")])
    fetch = _Fetch()
    store = InMemorySyncStore()
    guard = _guard(accounts=accounts, reserve=reserve)
    worker = _worker(payload=payload, fetch=fetch, guard=guard, store=store)
    with socket_guard():
        result = worker.run(_job(_target(ORG_A)))

    assert result.run.status == "STOPPED"
    assert result.run.reasonCode == expected_reason
    assert result.run.threatsFetched == 0
    assert result.run.creditsSpent == 0
    assert result.fanouts == ()
    assert fetch.calls == []
    # The cursor does not advance, so the unpurchased threat is retried.
    assert result.run.cursorAfter == result.run.cursorBefore
    assert guard.budget.ledger.spent_today == 0
    assert guard.budget.ledger.events[-1].status in {
        "BUDGET_STOP",
        "CREDITS_REQUIRED",
        "API_CAP_REACHED",
        "RATE_LIMITED",
    }
    assert store.ledger  # the stop is audited
    assert store.runs[-1].status == "STOPPED"


def test_stopped_run_keeps_already_purchased_items_in_the_cursor() -> None:
    # The first threat is bought; the second is stopped by the budget, so the
    # cursor advances only over the purchased item and the rest is retried.
    payload = _feed([_item("TL-2027-5002"), _item("TL-2027-5003")])
    fetch = _Fetch()
    store = InMemorySyncStore()
    guard = _guard(
        accounts=[
            {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450},
            {"credits_remaining": 0, "credits_spent": 450, "daily_limit": 450},
        ]
    )
    worker = _worker(payload=payload, fetch=fetch, guard=guard, store=store)
    with socket_guard():
        result = worker.run(_job(_target(ORG_A)))
    assert result.run.status == "STOPPED"
    assert result.run.reasonCode == "credits_required"
    assert result.run.threatsFetched == 1
    assert fetch.calls == ["TL-2027-5002"]
    assert "TL-2027-5002" in dict(store.load_cursor())
    assert "TL-2027-5003" not in dict(store.load_cursor())


def test_per_run_cap_defers_the_remainder_to_the_next_run() -> None:
    payload = _feed([_item(f"TL-2027-6{index:03d}") for index in range(5)])
    fetch = _Fetch()
    store = InMemorySyncStore()
    worker = _worker(
        payload=payload, fetch=fetch, guard=_guard(), store=store, max_threats_per_run=2
    )
    with socket_guard():
        first = worker.run(_job(_target(ORG_A)))
        second = worker.run(_job(_target(ORG_A)))
    assert first.run.threatsFetched == 2
    assert second.run.threatsFetched == 2
    assert len(store.load_cursor()) == 4


# --- AC6: kill-switch stops before any secret or transport -----------------


class _BoomDiscovery:
    def discover(self) -> Any:
        raise AssertionError("discovery must not run under the kill-switch")


class _BoomFetcher:
    def __call__(self, external_id: str) -> CachedThreat:
        raise AssertionError("the paid path must not run under the kill-switch")


def test_kill_switch_stops_before_discovery_and_transport() -> None:
    store = InMemorySyncStore()
    worker = SyncWorker(
        discovery=_BoomDiscovery(),
        paid_fetcher=_BoomFetcher(),
        cache=GlobalThreatCache(),
        credit_guard=_guard(),
        fanout=DeterministicHypothesisFanout(),
        store=store,
        source_key=SOURCE_KEY,
        clock=lambda: FIXED_CLOCK,
        kill_switch=True,
    )
    with socket_guard():
        result = worker.run(_job(_target(ORG_A)))
    assert result.run.status == "STOPPED"
    assert result.run.reasonCode == "kill_switch"
    assert result.run.threatsFetched == 0
    assert result.run.creditsSpent == 0
    assert result.fanouts == ()
    assert store.runs[-1].reasonCode == "kill_switch"


# --- P2-3: an unexpected failure is audited as a FAILED run ------------------


class _BoomFanout:
    def generate(self, target: ClientTarget, threat: CachedThreat) -> Any:
        raise RuntimeError("fan-out boom")


def test_unexpected_discovery_error_is_recorded_as_a_failed_run() -> None:
    store = InMemorySyncStore()
    worker = SyncWorker(
        discovery=_BoomDiscovery(),
        paid_fetcher=_Fetch(),
        cache=GlobalThreatCache(),
        credit_guard=_guard(),
        fanout=DeterministicHypothesisFanout(),
        store=store,
        source_key=SOURCE_KEY,
        clock=lambda: FIXED_CLOCK,
    )
    with socket_guard():
        result = worker.run(_job(_target(ORG_A)))

    assert result.run.status == "FAILED"
    assert result.run.reasonCode == "denied"
    assert result.run.threatsFetched == 0
    assert result.run.creditsSpent == 0
    assert result.run.cursorAfter == result.run.cursorBefore
    assert result.fanouts == ()
    assert store.runs[-1].status == "FAILED"
    assert store.runs[-1].id == result.run.id
    assert dict(store.load_cursor()) == {}


def test_unexpected_fanout_error_records_the_credit_audit() -> None:
    # The threat is bought (a credit event) before the fan-out fails, so the
    # FAILED run must carry that credit audit instead of dropping it.
    payload = _feed([_item("TL-2027-5501")])
    fetch = _Fetch()
    store = InMemorySyncStore()
    worker = SyncWorker(
        discovery=FeedDiscovery(lambda: payload),
        paid_fetcher=fetch,
        cache=GlobalThreatCache(),
        credit_guard=_guard(),
        fanout=_BoomFanout(),
        store=store,
        source_key=SOURCE_KEY,
        clock=lambda: FIXED_CLOCK,
    )
    with socket_guard():
        result = worker.run(_job(_target(ORG_A)))

    assert fetch.calls == ["TL-2027-5501"]
    assert result.run.status == "FAILED"
    assert result.run.threatsFetched == 1
    assert result.run.creditsSpent == THREAT_CREDIT_COST
    assert result.fanouts == ()
    assert store.runs[-1].status == "FAILED"
    assert [event.status for _, event in store.ledger] == ["ALLOW"]


# --- contracts and the customer-free global cache ---------------------------


def test_sync_run_and_fanout_contracts_are_closed_and_frozen() -> None:
    run = SyncRun(
        id=uuid.uuid4(),
        startedAt=FIXED_CLOCK,
        cursorBefore=None,
        cursorAfter="sha256:" + "0" * 64,
        threatsFetched=1,
        creditsSpent=3,
        status="COMPLETED",
        reasonCode="ok",
    )
    with pytest.raises(PydanticValidationError):
        run.status = "DONE"  # type: ignore[misc]
    with pytest.raises(PydanticValidationError):
        SyncRun.model_validate({**run.model_dump(), "extra": 1})
    with pytest.raises(PydanticValidationError):
        ClientFanout.model_validate(
            {
                "customerId": str(ORG_A),
                "reportRevisionId": str(REPORT_REV),
                "inventoryRevisionId": str(INVENTORY_REV),
                "verdict": "MAYBE",
                "score": 1,
            }
        )


def test_global_cache_never_carries_customer_data() -> None:
    cache = GlobalThreatCache()
    cache.put(SOURCE_KEY, _threat("TL-2027-7001"))
    snapshot = repr(cache.keys())
    assert "customer" not in snapshot
    assert "customer_id" not in snapshot
    assert "customerId" not in repr(cache_module.CachedThreat.model_fields)
    stored = cache.get(SOURCE_KEY, "TL-2027-7001", DIGEST_B)
    assert stored is not None
    assert set(stored.model_dump()) == {
        "externalId",
        "payloadDigest",
        "publishedAt",
        "title",
        "techniques",
        "locked",
        "source",
    }


def test_in_memory_store_round_trips_the_cursor() -> None:
    store = InMemorySyncStore({"a": DIGEST_A})
    assert dict(store.load_cursor()) == {"a": DIGEST_A}
    store.save_cursor({"a": DIGEST_A, "b": DIGEST_B})
    assert dict(store.load_cursor()) == {"a": DIGEST_A, "b": DIGEST_B}
    assert store_module.store_metadata()["revision"] == "0050"


@db
def test_sql_sync_store_round_trips_against_0050() -> None:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    run_id = uuid.uuid4()
    external_id = "TL-2027-9001"
    try:
        with migrator.begin() as connection:
            if not connection.execute(
                text("SELECT to_regclass('multiagent.sync_runs') IS NOT NULL")
            ).scalar_one():
                pytest.skip("0050 tables are absent (head below 0050)")
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'M15-SVC-01 sync A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'M15-SVC-01 sync B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar') ON CONFLICT DO NOTHING"
                ),
                {"a": ORG_A, "b": ORG_B},
            )

        payload = _feed([_item(external_id)])
        with Session(runtime) as session, session.begin():
            worker = SyncWorker(
                discovery=FeedDiscovery(lambda: payload),
                paid_fetcher=_Fetch(),
                cache=GlobalThreatCache(),
                credit_guard=_guard(),
                fanout=DeterministicHypothesisFanout(),
                store=SqlSyncStore(session),
                source_key=SOURCE_KEY,
                clock=lambda: FIXED_CLOCK,
            )
            result = worker.run(_job(_target(ORG_A), _target(ORG_B), run_id=run_id))
        assert result.run.status == "COMPLETED"
        assert len(result.fanouts) == 2

        with migrator.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM multiagent.sync_runs WHERE id = :id"),
                {"id": run_id},
            ).scalar_one() == 1
            assert connection.execute(
                text(
                    "SELECT count(*) FROM multiagent.sync_cursor "
                    "WHERE external_id = :external_id"
                ),
                {"external_id": external_id},
            ).scalar_one() == 1
            assert connection.execute(
                text(
                    "SELECT count(*) FROM multiagent.sync_credit_ledger "
                    "WHERE sync_run_id = :id"
                ),
                {"id": run_id},
            ).scalar_one() == 1
            assert connection.execute(
                text(
                    "SELECT count(*) FROM multiagent.sync_client_fanouts "
                    "WHERE sync_run_id = :id"
                ),
                {"id": run_id},
            ).scalar_one() == 2
    finally:
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE multiagent.sync_client_fanouts "
                    "DISABLE TRIGGER trg_multiagent_sync_client_fanouts_immutable"
                )
            )
            connection.execute(
                text("DELETE FROM multiagent.sync_client_fanouts WHERE sync_run_id = :id"),
                {"id": run_id},
            )
            connection.execute(
                text(
                    "ALTER TABLE multiagent.sync_client_fanouts "
                    "ENABLE TRIGGER trg_multiagent_sync_client_fanouts_immutable"
                )
            )
            for table in ("sync_credit_ledger", "sync_cursor", "sync_runs"):
                connection.execute(
                    text(
                        f"ALTER TABLE multiagent.{table} DISABLE TRIGGER "
                        f"trg_multiagent_{table}_immutable"
                    )
                )
            connection.execute(
                text("DELETE FROM multiagent.sync_credit_ledger WHERE sync_run_id = :id"),
                {"id": run_id},
            )
            connection.execute(
                text("DELETE FROM multiagent.sync_cursor WHERE external_id = :external_id"),
                {"external_id": external_id},
            )
            connection.execute(
                text("DELETE FROM multiagent.sync_runs WHERE id = :id"), {"id": run_id}
            )
            for table in ("sync_credit_ledger", "sync_cursor", "sync_runs"):
                connection.execute(
                    text(
                        f"ALTER TABLE multiagent.{table} ENABLE TRIGGER "
                        f"trg_multiagent_{table}_immutable"
                    )
                )
            connection.execute(
                text(
                    "DELETE FROM customers.organizations WHERE id IN (:a, :b)"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
        migrator.dispose()
        runtime.dispose()


@db
def test_sql_cursor_tolerates_a_reverted_digest() -> None:
    # A feed can flip an entry's digest back to an earlier value; the append-only
    # cursor must accept the repeat and keep the newest digest (P2-1).
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    external_id = "TL-2027-9101"
    try:
        with migrator.begin() as connection:
            if not connection.execute(
                text("SELECT to_regclass('multiagent.sync_cursor') IS NOT NULL")
            ).scalar_one():
                pytest.skip("0050 tables are absent (head below 0050)")

        for digest in (DIGEST_A, DIGEST_B, DIGEST_A):
            with Session(runtime) as session, session.begin():
                store = SqlSyncStore(session)
                store.save_cursor({external_id: digest})
                assert dict(store.load_cursor())[external_id] == digest

        with migrator.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM multiagent.sync_cursor "
                    "WHERE external_id = :external_id"
                ),
                {"external_id": external_id},
            ).scalar_one() == 3
    finally:
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE multiagent.sync_cursor "
                    "DISABLE TRIGGER trg_multiagent_sync_cursor_immutable"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM multiagent.sync_cursor WHERE external_id = :external_id"
                ),
                {"external_id": external_id},
            )
            connection.execute(
                text(
                    "ALTER TABLE multiagent.sync_cursor "
                    "ENABLE TRIGGER trg_multiagent_sync_cursor_immutable"
                )
            )
        migrator.dispose()
        runtime.dispose()


# --- entrypoint: refuse and kill-switch, no sockets -------------------------


def _load_entrypoint() -> Any:
    path = REPO_ROOT / "scripts" / "m15_sync_worker.py"
    spec = importlib.util.spec_from_file_location("m15_sync_worker", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["m15_sync_worker"] = module
    spec.loader.exec_module(module)
    return module


def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "THREADLINQS_SYNC_LIVE_ENABLED",
        "THREADLINQS_SYNC_KILL_SWITCH",
        "THREADLINQS_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)


def _write_job(tmp_path: Path) -> Path:
    job = {
        "runId": str(uuid.uuid4()),
        "customers": [
            {
                "customerId": str(ORG_A),
                "reportRevisionId": str(REPORT_REV),
                "inventoryRevisionId": str(INVENTORY_REV),
                "inventoryDigest": DIGEST_A,
                "approvedTechniques": ["T1059.001"],
            }
        ],
    }
    path = tmp_path / "job.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    return path


def test_entrypoint_refuses_without_live_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    module = _load_entrypoint()
    _clean_env(monkeypatch)
    with socket_guard():
        code = module.main(["--job", str(_write_job(tmp_path))])
    body = json.loads(capsys.readouterr().out)
    assert code == 2
    assert body["status"] == "REFUSED"
    assert body["networkCalls"] == 0
    assert body["simulated"] is False


def test_entrypoint_kill_switch_runs_without_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    module = _load_entrypoint()
    _clean_env(monkeypatch)
    monkeypatch.setenv("THREADLINQS_SYNC_KILL_SWITCH", "1")
    with socket_guard():
        code = module.main(["--job", str(_write_job(tmp_path))])
    body = json.loads(capsys.readouterr().out)
    assert code == 0
    assert body["status"] == "STOPPED"
    assert body["reasonCode"] == "kill_switch"
    assert body["threatsFetched"] == 0
    assert body["fanouts"] == 0


def test_entrypoint_live_flag_without_key_refuses(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    module = _load_entrypoint()
    _clean_env(monkeypatch)
    monkeypatch.setenv("THREADLINQS_SYNC_LIVE_ENABLED", "1")
    with socket_guard():
        code = module.main(["--job", str(_write_job(tmp_path))])
    body = json.loads(capsys.readouterr().out)
    assert code == 2
    assert body["status"] == "REFUSED"
    assert body["networkCalls"] == 0


def test_entrypoint_mints_a_fresh_run_id_per_invocation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # The documented cron reuses one static job.json; the run id must be minted
    # per invocation so a second tick cannot collide on the sync_runs key (P2-2).
    module = _load_entrypoint()
    _clean_env(monkeypatch)
    monkeypatch.setenv("THREADLINQS_SYNC_KILL_SWITCH", "1")
    job_path = _write_job(tmp_path)
    static_run_id = json.loads(job_path.read_text(encoding="utf-8"))["runId"]

    with socket_guard():
        first = module.main(["--job", str(job_path)])
    first_body = json.loads(capsys.readouterr().out)
    with socket_guard():
        second = module.main(["--job", str(job_path)])
    second_body = json.loads(capsys.readouterr().out)

    assert first == 0
    assert second == 0
    assert first_body["runId"] != second_body["runId"]
    assert first_body["runId"] != static_run_id
