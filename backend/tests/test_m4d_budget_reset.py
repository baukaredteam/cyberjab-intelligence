"""M4-D unit tests: Toronto reset windows, terminal taxonomy, composite, vocabulary.

These tests need no database and open no socket. The DB behaviour (DEFERRED
marker, one ledger row, append-only windows) is covered by
`test_m4d_budget_deferral.py` and the 0029 SQL probe.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from app.integrations.intelligence_port.mock_adapter import MockIntelligenceAdapter
from app.integrations.intelligence_port.port import (
    MAX_COMPOSITE_IDS,
    CompositeRequest,
    ConfirmationRequiredError,
    TerminalProviderError,
    UnknownVocabularyValue,
    UnverifiedEmptyResult,
    require_verified_empty,
)
from app.operations import budget
from app.operations.errors import (
    NO_TERMINAL_ERROR,
    OPERATOR_CATEGORY,
    RESET_TIMEZONE,
    TERMINAL_ERROR_CODES,
    is_retryable,
    is_terminal_error,
    require_terminal_code,
)

TERMINAL_KEYS = {
    "terminal-credits-required": "CREDITS_REQUIRED",
    "terminal-api-cap-reached": "API_CAP_REACHED",
    "terminal-free-mcp-limit": "FREE_MCP_LIMIT_REACHED",
    "terminal-free-mcp-excluded": "FREE_MCP_TOOL_EXCLUDED",
}


@pytest.fixture
def no_sockets(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a unit test tried to open a socket")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    yield


def test_next_reset_at_is_toronto_midnight() -> None:
    # 2026-12-07 22:00 EST is late evening; the window closes at local midnight.
    moment = datetime(2026, 12, 8, 3, 0, tzinfo=UTC)
    assert budget.next_reset_at(moment) == datetime(2026, 12, 8, 5, 0, tzinfo=UTC)


def test_next_reset_at_from_noon() -> None:
    moment = datetime(2026, 12, 8, 17, 0, tzinfo=UTC)  # 12:00 EST
    assert budget.next_reset_at(moment) == datetime(2026, 12, 9, 5, 0, tzinfo=UTC)


def test_next_reset_at_crosses_spring_forward() -> None:
    # 2026-03-08 01:30 EST; the next local midnight is EDT (UTC-4).
    moment = datetime(2026, 3, 8, 6, 30, tzinfo=UTC)
    assert budget.next_reset_at(moment) == datetime(2026, 3, 9, 4, 0, tzinfo=UTC)


def test_next_reset_at_crosses_fall_back() -> None:
    # 2026-11-01 01:30 EDT; the next local midnight is EST (UTC-5).
    moment = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert budget.next_reset_at(moment) == datetime(2026, 11, 2, 5, 0, tzinfo=UTC)


def test_next_reset_at_rejects_a_naive_moment() -> None:
    with pytest.raises(ValueError):
        budget.next_reset_at(datetime(2026, 12, 8, 3, 0))


def test_calls_on_two_toronto_days_use_different_windows() -> None:
    evening = datetime(2026, 12, 8, 3, 0, tzinfo=UTC)  # Dec 7 local
    morning = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)  # Dec 8 local
    assert budget.next_reset_at(evening) != budget.next_reset_at(morning)


def test_window_start_is_the_opening_toronto_midnight() -> None:
    assert budget.window_start(datetime(2026, 12, 8, 5, 0, tzinfo=UTC)) == datetime(
        2026, 12, 7, 5, 0, tzinfo=UTC
    )


def test_terminal_taxonomy_is_closed_and_not_retryable() -> None:
    assert {
        "CREDITS_REQUIRED",
        "API_CAP_REACHED",
        "FREE_MCP_LIMIT_REACHED",
        "FREE_MCP_TOOL_EXCLUDED",
    } == TERMINAL_ERROR_CODES
    for code in TERMINAL_ERROR_CODES:
        assert is_terminal_error(code) is True
        assert is_retryable(code) is False
        assert require_terminal_code(code) == code
    assert is_terminal_error(NO_TERMINAL_ERROR) is False
    assert is_terminal_error(None) is False
    assert is_retryable(None) is True
    with pytest.raises(ValueError):
        require_terminal_code("NOT_A_PROVIDER_CODE")


def test_operator_category_and_cost_model_stay_coarse() -> None:
    # The frozen operator DTO has no terminal code and no tariff.
    assert OPERATOR_CATEGORY == "BUDGET_EXHAUSTED"
    assert RESET_TIMEZONE == "America/Toronto"
    assert budget.COST_MODEL == "abstract-unit"
    assert budget.UNITS_PER_REQUEST == 1


def test_composite_request_caps_the_batch_at_twenty_ids() -> None:
    request = CompositeRequest("get_threat", tuple(f"indicator-{n}" for n in range(20)))
    assert len(request.item_ids) == MAX_COMPOSITE_IDS == 20
    with pytest.raises(ValueError):
        CompositeRequest("get_threat", tuple(f"indicator-{n}" for n in range(21)))
    with pytest.raises(ValueError):
        CompositeRequest("get_threat", ())
    with pytest.raises(ValueError):
        CompositeRequest("get_threat", ("ok", ""))


def test_composite_tools_answer_with_one_aggregate(no_sockets: None) -> None:
    adapter = MockIntelligenceAdapter()
    threat = adapter.get_threat([f"indicator-{n}" for n in range(20)])
    assert threat.item_count == 20
    assert threat.composite is True
    assert threat.tool_family == "get_threat"

    cves = adapter.bulk_get_cves(["CVE-2026-0001", "CVE-2026-0002"])
    assert cves.item_count == 2
    assert cves.composite is True

    hunt = adapter.hunt("synthetic query")
    assert hunt.item_count == 1
    assert hunt.composite is True


def test_terminal_fixtures_raise_codes_without_network(no_sockets: None) -> None:
    adapter = MockIntelligenceAdapter()
    for document_key, code in TERMINAL_KEYS.items():
        with pytest.raises(TerminalProviderError) as error:
            adapter.fetch(document_key)
        assert error.value.code == code
        assert str(error.value)


def test_vocabulary_is_validated_before_filtering(no_sockets: None) -> None:
    adapter = MockIntelligenceAdapter()
    assert adapter.search({"category": "malware"}) == ["synthetic-1"]
    assert adapter.search({"category": "phishing"}) == []
    with pytest.raises(UnknownVocabularyValue):
        adapter.search({"category": "not-a-category"})
    with pytest.raises(UnknownVocabularyValue):
        adapter.search({"unknown-dimension": "malware"})


def test_an_unverified_empty_result_is_not_no_data() -> None:
    with pytest.raises(UnverifiedEmptyResult):
        require_verified_empty(0, catalog_checked=False)
    require_verified_empty(0, catalog_checked=True)
    require_verified_empty(3, catalog_checked=False)


def test_confirmation_is_never_set_automatically(no_sockets: None) -> None:
    adapter = MockIntelligenceAdapter()
    with pytest.raises(ConfirmationRequiredError):
        adapter.confirmation_gated()
    assert adapter.confirmation_gated(confirm=True) == b'{"confirmed": true}'
