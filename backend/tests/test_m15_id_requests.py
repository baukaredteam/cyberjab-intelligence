"""M15-02d: ID requests (``get_threat``/``get_detection``) pass without taxonomy.

Pure tests only: no database, no sockets, no live provider calls. The runtime
``run_egress`` path is driven through an in-memory source row and ``EgressSpy``
with ``socket_guard()``; the closed ``QUERY_TERM_ALLOWLIST`` stays the rule for
text search (``q``/``query``). A refused request never reaches the transport.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ValidationError as AppValidationError
from app.integrations.mcp_source.egress_policy import (
    QUERY_TERM_ALLOWLIST,
    THREADLINQS_DESTINATION,
    EgressPolicyError,
    EgressQueryArguments,
    EgressQueryWire,
    build_wire,
    canonical_query_digest,
    canonical_request_digest,
    canonical_request_terms,
    select_tool,
)
from app.integrations.threadlinqs_feed_port.credits import (
    THREAT_CREDIT_COST,
    CreditBudget,
    CreditGuard,
    CreditLedger,
)
from app.integrations.threadlinqs_feed_port.live_adapter import V9GlobalCache
from app.modules.intel import egress_policy as intel_egress_policy
from app.modules.intel.live_fetch import fetch_source_live
from tests import test_m8b_live_adapter as m8b
from tests.m8_egress_spy import EgressSpy
from tests.m8_llm_spy import socket_guard

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000015a2a1")
SOURCE_ID = uuid.UUID("00000000-0000-4000-8000-00000015c0d1")
SOURCE_URL = "https://intel.threadlinqs.com/mcp"
REAL_ID = "TL-2026-9208"
ID_TOOLS = ("get_threat", "get_detection")
db = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL")
    or not os.environ.get("TEST_DATABASE_URL_MIGRATOR"),
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

# Synthetic lean v9 row for the ID path; ids, hosts and values are invented.
ID_ROW: dict[str, Any] = {
    "id": REAL_ID,
    "title": "Synthetic ID row",
    "severity": "HIGH",
    "created_at": "2026-12-27T09:15:00Z",
    "description": "Synthetic only.",
    "summary": "Synthetic only.",
    "techniques": ["T1566.001"],
    "ttps": ["T1566"],
    "iocs": ["198.51.100.10"],
    "tlp": "clear",
}


def _identity() -> Identity:
    return Identity(
        user_id=uuid.UUID("00000000-0000-4000-8000-00000015a2f1"),
        email="m15-02d@test.local",
        display_name="m15-02d",
        roles=("ANALYST",),
        customer_ids=(ORG_A,),
    )


def _source_row(tool_allowlist: Sequence[str]) -> dict[str, Any]:
    return {
        "id": SOURCE_ID,
        "customer_id": ORG_A,
        "url": SOURCE_URL,
        "tool_allowlist": list(tool_allowlist),
        "destination_allowlist": [THREADLINQS_DESTINATION],
        "query_profile_ref": "m15-02d/synthetic/query-profile",
        "max_attempts": 1,
        "timeout_ms": 5000,
        "rate_per_minute": 6,
        "max_concurrency": 1,
        "enabled": True,
        "egress_enabled": True,
    }


def _install(
    monkeypatch: pytest.MonkeyPatch, tool_allowlist: Sequence[str]
) -> dict[str, Any]:
    """Replace the two definer statements so ``run_egress`` stays pure."""
    captured: dict[str, Any] = {}
    row = _source_row(tool_allowlist)

    def fake_source_row(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return row

    def fake_record_audit(
        _session: Any,
        *,
        customer_id: uuid.UUID,
        source_id: uuid.UUID,
        tool: str,
        query_digest: str,
        destination_host: str,
        status: str,
        bytes_out: int,
        bytes_in: int,
        attempts: int,
        failure_reason: str | None,
    ) -> intel_egress_policy.EgressAuditOut:
        captured.update(
            tool=tool,
            query_digest=query_digest,
            status=status,
            bytes_out=bytes_out,
            bytes_in=bytes_in,
            attempts=attempts,
            failure_reason=failure_reason,
            destination_host=destination_host,
        )
        return intel_egress_policy.EgressAuditOut(
            id=uuid.uuid4(),
            customerId=customer_id,
            sourceId=source_id,
            tool=tool,
            queryDigest=query_digest,
            destinationHost=destination_host,
            status=status,
            bytesOut=bytes_out,
            bytesIn=bytes_in,
            attempts=attempts,
            tlpDecision="UNKNOWN",
            failureReason=failure_reason,
            createdAt=datetime.now(UTC),
        )

    monkeypatch.setattr(intel_egress_policy, "_source_row", fake_source_row)
    monkeypatch.setattr(intel_egress_policy, "_record_audit", fake_record_audit)
    return captured


def _run(
    monkeypatch: pytest.MonkeyPatch,
    tool_allowlist: Sequence[str],
    terms: Sequence[str],
    spy: EgressSpy,
) -> tuple[Any, dict[str, Any]]:
    captured = _install(monkeypatch, tool_allowlist)
    outcome = intel_egress_policy.run_egress(
        None,  # type: ignore[arg-type]
        _identity(),
        customer_id=ORG_A,
        source_id=SOURCE_ID,
        terms=list(terms),
        transport_factory=spy.factory,
    )
    return outcome, captured


@pytest.mark.parametrize("tool", ID_TOOLS)
def test_run_egress_accepts_real_id_for_both_id_tools(
    monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    spy = EgressSpy(response={"threats": [{"id": REAL_ID}]})
    with socket_guard():
        outcome, captured = _run(monkeypatch, (tool,), [REAL_ID], spy)
    assert outcome is not None
    assert outcome.status == "OK"
    assert (spy.connects, spy.calls) == (1, 1)
    assert spy.payloads[0].model_dump(exclude_none=True) == {
        "name": tool,
        "arguments": {"id": REAL_ID},
    }
    assert captured["tool"] == tool
    assert captured["status"] == "OK"
    assert captured["query_digest"] == canonical_request_digest(tool, [REAL_ID])


def test_id_request_is_trimmed_and_digest_is_stable() -> None:
    assert canonical_request_terms("get_threat", [REAL_ID]) == (REAL_ID,)
    assert canonical_request_terms("get_detection", [f"  {REAL_ID}  "]) == (REAL_ID,)
    assert canonical_request_digest("get_threat", [REAL_ID]) == (
        canonical_request_digest("get_detection", [f" {REAL_ID} "])
    )
    assert len(canonical_request_digest("get_threat", [REAL_ID])) == 64


@pytest.mark.parametrize("tool", ID_TOOLS)
@pytest.mark.parametrize(
    "terms",
    [
        [],
        [""],
        ["   "],
        ["x" * 301],
        ["TL 2026 9208"],
        ["TL-2026-9208;unlock"],
        ["../etc/passwd"],
        ["TL-2026-9208", "TL-2026-9209"],
    ],
)
def test_invalid_id_is_refused_before_any_socket(
    monkeypatch: pytest.MonkeyPatch, tool: str, terms: list[str]
) -> None:
    spy = EgressSpy()
    with socket_guard(), pytest.raises(AppValidationError):
        _run(monkeypatch, (tool,), terms, spy)
    assert (spy.connects, spy.calls) == (0, 0)


def test_forbidden_tool_is_refused_before_any_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = EgressSpy()
    with socket_guard(), pytest.raises(EgressPolicyError):
        _run(monkeypatch, ("unlock_threat",), [REAL_ID], spy)
    assert (spy.connects, spy.calls) == (0, 0)
    for call in (
        lambda: canonical_request_terms("unlock_threat", [REAL_ID]),
        lambda: build_wire("unlock_threat", [REAL_ID]),
        lambda: select_tool(["unlock_threat"]),
    ):
        with pytest.raises(EgressPolicyError):
            call()


def test_text_search_keeps_the_closed_taxonomy(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "phishing" in QUERY_TERM_ALLOWLIST
    spy = EgressSpy(response={"threats": [{"id": REAL_ID}]})
    with socket_guard():
        outcome, captured = _run(monkeypatch, ("search_threats",), ["phishing"], spy)
    assert outcome is not None
    assert outcome.status == "OK"
    assert spy.payloads[0].model_dump(exclude_none=True) == {
        "name": "search_threats",
        "arguments": {"q": "phishing"},
    }
    assert captured["query_digest"] == canonical_query_digest(["phishing"])

    spy2 = EgressSpy()
    with socket_guard(), pytest.raises(AppValidationError):
        _run(monkeypatch, ("search_threats",), [REAL_ID], spy2)
    assert (spy2.connects, spy2.calls) == (0, 0)
    with pytest.raises(EgressPolicyError):
        canonical_request_terms("search_threats", [REAL_ID])


def test_public_wire_schema_stays_query_or_q_only() -> None:
    schema = EgressQueryArguments.model_json_schema()
    assert set(schema["properties"]) == {"query", "q"}
    assert "id" not in schema["properties"]


class _IdTransport:
    """Read-only spy recording every wire sent on the live ID path."""

    def __init__(self, response: Mapping[str, object]) -> None:
        self._response = dict(response)
        self.wires: list[EgressQueryWire] = []
        self.connects = 0

    def connect(self, timeout_ms: int) -> None:
        self.connects += 1

    def call_tool(self, wire: EgressQueryWire, timeout_ms: int) -> Mapping[str, object]:
        self.wires.append(wire)
        if wire.name == "account":
            return {"credits_remaining": 450, "credits_spent": 0, "daily_limit": 450}
        return dict(self._response)

    def close(self) -> None:
        return None


def _seed_id_harness(migrator: Any, tool: str) -> tuple[uuid.UUID, str, uuid.UUID]:
    m8b._ensure_head(migrator)
    with migrator.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M15-02d tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar')"
            ),
            {"a": m8b.ORG_A},
        )
        user_id, email = m8b._create_user(connection, "m15-02d")
    source_id = m8b._seed_source(migrator, tool_allowlist=(tool,))
    return user_id, email, source_id


def _live_call(
    runtime: Any,
    user_id: uuid.UUID,
    email: str,
    source_id: uuid.UUID,
    terms: Sequence[str],
    transport: _IdTransport,
    cache: V9GlobalCache,
    guard: CreditGuard,
) -> Any:
    with Session(runtime) as session, session.begin():
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(m8b.ORG_A)},
        )
        return fetch_source_live(
            session,
            Identity(
                user_id=user_id,
                email=email,
                display_name=email,
                roles=("ANALYST",),
                customer_ids=(m8b.ORG_A,),
            ),
            customer_id=m8b.ORG_A,
            source_id=source_id,
            terms=list(terms),
            transport_factory=lambda _policy: transport,
            global_cache=cache,
            credit_guard=guard,
        )


@db
@pytest.mark.parametrize("tool", ID_TOOLS)
def test_fetch_source_live_accepts_id_with_cache_and_credit_guard(tool: str) -> None:
    migrator = create_engine(os.environ["TEST_DATABASE_URL_MIGRATOR"])
    runtime = create_engine(os.environ["TEST_DATABASE_URL"])
    user_id: uuid.UUID | None = None
    cache = V9GlobalCache(clock=lambda: 1.0)
    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))
    guard = CreditGuard(
        budget=CreditBudget(ledger=ledger),
        account_reader=lambda: {
            "credits_remaining": 450,
            "credits_spent": 0,
            "daily_limit": 450,
        },
    )
    transport = _IdTransport({"threats": [ID_ROW]})
    try:
        user_id, email, source_id = _seed_id_harness(migrator, tool)
        result = _live_call(
            runtime, user_id, email, source_id, [REAL_ID], transport, cache, guard
        )
        assert result.creditStatus is None
        assert result.stored == 1
        assert result.queryDigest == canonical_request_digest(tool, [REAL_ID])
        assert [wire.name for wire in transport.wires] == ["account", tool]
        paid = next(wire for wire in transport.wires if wire.name == tool)
        assert paid.model_dump(exclude_none=True) == {
            "name": tool,
            "arguments": {"id": REAL_ID},
        }
        assert ledger.spent_today == THREAT_CREDIT_COST
    finally:
        m8b._purge(migrator, [user_id] if user_id is not None else [])
        migrator.dispose()
        runtime.dispose()


@db
@pytest.mark.parametrize("tool", ID_TOOLS)
@pytest.mark.parametrize(
    "bad", ["", "   ", "x" * 301, "TL 2026 9208", "TL-2026-9208;unlock", "../etc/passwd"]
)
def test_fetch_source_live_refuses_bad_id_before_network(
    tool: str, bad: str
) -> None:
    migrator = create_engine(os.environ["TEST_DATABASE_URL_MIGRATOR"])
    runtime = create_engine(os.environ["TEST_DATABASE_URL"])
    user_id: uuid.UUID | None = None
    cache = V9GlobalCache(clock=lambda: 1.0)
    ledger = CreditLedger(clock=lambda: datetime(2026, 12, 31, tzinfo=UTC))
    guard = CreditGuard(
        budget=CreditBudget(ledger=ledger),
        account_reader=lambda: {
            "credits_remaining": 450,
            "credits_spent": 0,
            "daily_limit": 450,
        },
    )
    transport = _IdTransport({"threats": [ID_ROW]})
    try:
        user_id, email, source_id = _seed_id_harness(migrator, tool)
        with pytest.raises(EgressPolicyError):
            _live_call(
                runtime, user_id, email, source_id, [bad], transport, cache, guard
            )
        assert transport.connects == 0
        assert transport.wires == []
        assert ledger.spent_today == 0
    finally:
        m8b._purge(migrator, [user_id] if user_id is not None else [])
        migrator.dispose()
        runtime.dispose()
