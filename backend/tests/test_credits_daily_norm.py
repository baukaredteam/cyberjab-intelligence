"""M15-02c: the Threadlinqs daily budget is the account's own daily norm.

Pure tests only: no database, no sockets, no live provider calls.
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


def test_norm_growth_mid_window_does_not_expand_the_budget() -> None:
    now = {"t": datetime(2027, 1, 1, 12, 0, tzinfo=UTC)}
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    with socket_guard():
        first = budget.authorize(parse_account_response(_account(150)), cost=THREAT_CREDIT_COST)
        assert first.status == "ALLOW"
        assert budget.effective_cap == 150
        assert budget.planned_threats == 40
        ledger.commit(first)
        second = budget.authorize(
            parse_account_response(_account(450, remaining=447)), cost=THREAT_CREDIT_COST
        )
        assert second.status == "ALLOW"
        assert budget.effective_cap == 150
        assert budget.planned_threats == 40
        ledger.commit(second)
    now["t"] = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
    with socket_guard():
        third = budget.authorize(parse_account_response(_account(450)), cost=THREAT_CREDIT_COST)
    assert third.status == "ALLOW"
    assert budget.effective_cap == 450
    assert budget.planned_threats == 140


def test_norm_shrink_mid_window_lowers_the_budget_to_the_new_norm() -> None:
    now = {"t": datetime(2027, 1, 1, 12, 0, tzinfo=UTC)}
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    with socket_guard():
        budget.authorize(parse_account_response(_account(150)), cost=THREAT_CREDIT_COST)
        assert budget.effective_cap == 150
        budget.authorize(
            parse_account_response(_account(90, remaining=90)), cost=THREAT_CREDIT_COST
        )
    assert budget.effective_cap == 90
    assert budget.planned_threats == 20


def test_record_spend_does_not_release_a_foreign_window_reservation() -> None:
    now = {"t": datetime(2027, 1, 1, 4, 30, tzinfo=UTC)}  # 2026-12-31 23:30 Toronto
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    with socket_guard():
        stale = budget.authorize(parse_account_response(_account(150)), cost=THREAT_CREDIT_COST)
        assert stale.status == "ALLOW"
        assert ledger.reserved_today == THREAT_CREDIT_COST
        now["t"] = datetime(2027, 1, 1, 5, 0, tzinfo=UTC)  # midnight passed in Toronto
        fresh = budget.authorize(parse_account_response(_account(150)), cost=THREAT_CREDIT_COST)
        assert fresh.status == "ALLOW"
        assert fresh.day_window == "2027-01-01"
        assert ledger.reserved_today == THREAT_CREDIT_COST
        ledger.record_spend(THREAT_CREDIT_COST, stale)
    assert ledger.reserved_today == THREAT_CREDIT_COST  # the fresh reservation survives


def test_generic_cap_key_is_not_accepted_as_the_daily_norm() -> None:
    with pytest.raises(ValueError):
        parse_account_response({"credits_remaining": 450, "credits_spent": 0, "cap": 450})
    ledger = CreditLedger(clock=lambda: datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    budget = CreditBudget(ledger=ledger)
    guard = CreditGuard(
        budget=budget,
        account_reader=lambda: {"credits_remaining": 450, "credits_spent": 0, "cap": 450},
    )
    with socket_guard():
        decision = guard.authorize(cost=THREAT_CREDIT_COST)
    assert decision.status == "ACCOUNT_UNAVAILABLE"
    assert ledger.spent_today == 0


@pytest.mark.parametrize("raw", [150.0, "150", " 150 "])
def test_numeric_norm_types_are_coerced(raw: object) -> None:
    account = parse_account_response(
        {"credits_remaining": 150, "credits_spent": 0, "daily_limit": raw}
    )
    assert account.daily_limit == 150


@pytest.mark.parametrize("raw", [150.5, "150.5", "many", True, None, -1])
def test_bad_norm_types_fail_closed(raw: object) -> None:
    with pytest.raises(ValueError):
        parse_account_response(
            {"credits_remaining": 150, "credits_spent": 0, "daily_limit": raw}
        )


def test_norm_below_reserve_recovers_next_window_without_restart() -> None:
    now = {"t": datetime(2027, 1, 1, 12, 0, tzinfo=UTC)}
    payload = {"v": _account(20)}
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    calls = {"n": 0}

    def reader() -> dict[str, Any]:
        calls["n"] += 1
        return payload["v"]

    guard = CreditGuard(budget=budget, account_reader=reader)
    with socket_guard():
        first = guard.authorize(cost=THREAT_CREDIT_COST)
    assert first.status == "BUDGET_STOP"  # norm 20 < reserve 30
    assert calls["n"] == 1
    assert budget.effective_cap == 20
    now["t"] = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)  # next Toronto window
    payload["v"] = _account(150)
    with socket_guard():
        second = guard.authorize(cost=THREAT_CREDIT_COST)
    assert calls["n"] == 2  # the account is re-read: the feed is not stuck
    assert second.status == "ALLOW"
    assert budget.effective_cap == 150


def test_zero_daily_norm_recovers_next_window_without_restart() -> None:
    now = {"t": datetime(2027, 1, 1, 12, 0, tzinfo=UTC)}
    payload = {"v": _account(0)}
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    calls = {"n": 0}

    def reader() -> dict[str, Any]:
        calls["n"] += 1
        return payload["v"]

    guard = CreditGuard(budget=budget, account_reader=reader)
    with socket_guard():
        first = guard.authorize(cost=THREAT_CREDIT_COST)
    assert first.status == "BUDGET_STOP"
    assert budget.effective_cap == 0
    now["t"] = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
    payload["v"] = _account(150)
    with socket_guard():
        second = guard.authorize(cost=THREAT_CREDIT_COST)
    assert calls["n"] == 2
    assert second.status == "ALLOW"
    assert budget.effective_cap == 150


def test_supported_large_reserve_does_not_stick_the_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("THREADLINQS_CREDIT_RESERVE", "200")
    now = {"t": datetime(2027, 1, 1, 12, 0, tzinfo=UTC)}
    payload = {"v": _account(150)}
    ledger = CreditLedger(clock=lambda: now["t"])
    budget = CreditBudget(ledger=ledger, clock=lambda: now["t"])
    assert budget.reserve == 200
    calls = {"n": 0}

    def reader() -> dict[str, Any]:
        calls["n"] += 1
        return payload["v"]

    guard = CreditGuard(budget=budget, account_reader=reader)
    with socket_guard():
        first = guard.authorize(cost=THREAT_CREDIT_COST)
    assert first.status == "BUDGET_STOP"  # reserve 200 > norm 150
    assert calls["n"] == 1
    now["t"] = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
    with socket_guard():
        second = guard.authorize(cost=THREAT_CREDIT_COST)
    assert calls["n"] == 2  # re-read, not stuck on the stale cap
    assert "reserve" in second.reason
    payload["v"] = _account(450)  # the account can now satisfy the reserve
    now["t"] = datetime(2027, 1, 3, 12, 0, tzinfo=UTC)
    with socket_guard():
        third = guard.authorize(cost=THREAT_CREDIT_COST)
    assert third.status == "ALLOW"
    assert budget.effective_cap == 450
