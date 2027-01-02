"""M15-02d: ID requests (``get_threat``/``get_detection``) pass without taxonomy.

Pure tests only: no database, no sockets, no live provider calls. The runtime
``run_egress`` path is driven through an in-memory source row and ``EgressSpy``
with ``socket_guard()``; the closed ``QUERY_TERM_ALLOWLIST`` stays the rule for
text search (``q``/``query``). A refused request never reaches the transport.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.auth import Identity
from app.core.errors import ValidationError as AppValidationError
from app.integrations.mcp_source.egress_policy import (
    QUERY_TERM_ALLOWLIST,
    THREADLINQS_DESTINATION,
    EgressPolicyError,
    EgressQueryArguments,
    build_wire,
    canonical_query_digest,
    canonical_request_digest,
    canonical_request_terms,
    select_tool,
)
from app.modules.intel import egress_policy as intel_egress_policy
from tests.m8_egress_spy import EgressSpy
from tests.m8_llm_spy import socket_guard

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000015a2a1")
SOURCE_ID = uuid.UUID("00000000-0000-4000-8000-00000015c0d1")
SOURCE_URL = "https://intel.threadlinqs.com/mcp"
REAL_ID = "TL-2026-9208"
ID_TOOLS = ("get_threat", "get_detection")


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
