"""M15-02c: the Threadlinqs daily budget is the account's own daily norm.

Pure tests only: no database, no sockets, no live provider calls. The daily
budget equals the provider's ``account`` daily norm, clamped from above by a
configurable ceiling (450 by default); a missing norm fails closed; the
accounting window resets at midnight in America/Toronto and a reservation is
always settled in the window where it was created.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.integrations.threadlinqs_feed_port.credits import (
    CREDIT_RESET_TIMEZONE,
    PURPLE_DAILY_CREDITS,
    THREAT_CREDIT_COST,
    CreditBudget,
    CreditGuard,
    CreditLedger,
    configured_daily_cap,
    parse_account_response,
)
from tests.m8_llm_spy import socket_guard

TORONTO = ZoneInfo(CREDIT_RESET_TIMEZONE)


def _account(norm: int, *, remaining: int | None = None, spent: int = 0) -> dict[str, Any]:
    return {
        "credits_remaining": norm if remaining is None else remaining,
        "credits_spent": spent,
        "daily_limit": norm,
    }


def test_reset_timezone_is_toronto_and_ceiling_defaults_to_purple_plan() -> None:
    assert CREDIT_RESET_TIMEZONE == "America/Toronto"
    assert PURPLE_DAILY_CREDITS == 450
    assert configured_daily_cap() == PURPLE_DAILY_CREDITS


def test_account_norm_sets_budget_and_automatic_plan() -> None:
    ledger = CreditLedger(clock=lambda: datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    account = parse_account_response(_account(150))
    with socket_guard():
        decision = budget.authorize(account, cost=THREAT_CREDIT_COST)
    assert decision.status == "ALLOW"
    assert decision.daily_cap == 150
    assert budget.effective_cap == 150
    assert budget.planned_threats == (150 - budget.reserve) // THREAT_CREDIT_COST == 40
    ledger.commit(decision)
    assert budget.remaining_credits == 150 - THREAT_CREDIT_COST


def test_other_account_norm_scales_the_automatic_plan() -> None:
    ledger = CreditLedger(clock=lambda: datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    account = parse_account_response(_account(90))
    with socket_guard():
        decision = budget.authorize(account, cost=THREAT_CREDIT_COST)
    assert decision.daily_cap == 90
    assert budget.effective_cap == 90
    assert budget.planned_threats == (90 - budget.reserve) // THREAT_CREDIT_COST == 20


def test_missing_daily_norm_field_fails_closed() -> None:
    with pytest.raises(ValueError):
        parse_account_response({"credits_remaining": 150, "credits_spent": 0})
    ledger = CreditLedger(clock=lambda: datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    guard = CreditGuard(
        budget=budget,
        account_reader=lambda: {"credits_remaining": 150, "credits_spent": 0},
    )
    with socket_guard():
        decision = guard.authorize(cost=THREAT_CREDIT_COST)
    assert decision.status == "ACCOUNT_UNAVAILABLE"
    assert ledger.spent_today == 0
    assert ledger.reserved_today == 0


def test_ceiling_does_not_change_a_smaller_account_norm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("THREADLINQS_DAILY_CREDIT_CAP", "450")
    ledger = CreditLedger(clock=lambda: datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    assert budget.daily_cap == 450
    with socket_guard():
        decision = budget.authorize(parse_account_response(_account(150)), cost=THREAT_CREDIT_COST)
    assert decision.status == "ALLOW"
    assert budget.effective_cap == 150


def test_ceiling_is_configurable_and_clamps_a_larger_account_norm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("THREADLINQS_DAILY_CREDIT_CAP", "90")
    assert configured_daily_cap() == 90
    ledger = CreditLedger(clock=lambda: datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    assert budget.daily_cap == 90
    account = parse_account_response(_account(150), daily_cap=budget.daily_cap)
    with socket_guard():
        decision = budget.authorize(account, cost=THREAT_CREDIT_COST)
    assert decision.status == "ALLOW"
    assert budget.effective_cap == 90


def test_day_window_resets_at_toronto_midnight_not_utc() -> None:
    before = datetime(2027, 1, 1, 4, 30, tzinfo=UTC)  # 2026-12-31 23:30 in Toronto
    after = datetime(2027, 1, 1, 5, 0, tzinfo=UTC)  # 2027-01-01 00:00 in Toronto
    assert before.astimezone(TORONTO).strftime("%Y-%m-%d") == "2026-12-31"
    assert after.astimezone(TORONTO).strftime("%Y-%m-%d") == "2027-01-01"
    now = {"t": before}
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    assert ledger.day_window == "2026-12-31"
    assert budget.day_window == "2026-12-31"
    now["t"] = after
    assert ledger.day_window == "2027-01-01"
    assert budget.day_window == "2027-01-01"


def test_reservation_settles_in_the_window_where_it_was_created() -> None:
    now = {"t": datetime(2027, 1, 1, 4, 30, tzinfo=UTC)}  # 2026-12-31 23:30 Toronto
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    account = parse_account_response(_account(150))
    with socket_guard():
        decision = budget.authorize(account, cost=THREAT_CREDIT_COST)
    assert decision.status == "ALLOW"
    assert decision.day_window == "2026-12-31"
    assert ledger.reserved_today == THREAT_CREDIT_COST
    now["t"] = datetime(2027, 1, 1, 5, 0, tzinfo=UTC)  # midnight passed in Toronto
    ledger.commit(decision)
    assert ledger.day_window == "2027-01-01"
    assert ledger.spent_today == 0  # the new window is not charged
    assert ledger.reserved_today == 0
    assert ledger.events[-1].day_window == "2026-12-31"  # settled in its own window


def test_guard_budgets_by_account_norm_and_never_exceeds_the_plan() -> None:
    ledger = CreditLedger(clock=lambda: datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    guard = CreditGuard(budget=budget, account_reader=lambda: _account(150))
    with socket_guard():
        decision = guard.authorize(cost=THREAT_CREDIT_COST)
        assert decision.status == "ALLOW"
        assert decision.daily_cap == 150
        guard.commit(decision)
    assert budget.remaining_credits == 150 - THREAT_CREDIT_COST
    assert budget.planned_threats == 40
