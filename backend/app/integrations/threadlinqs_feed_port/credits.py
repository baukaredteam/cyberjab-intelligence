"""Credit preflight and daily budget for the read-only Threadlinqs feed.

Every paid call is preceded by a read-only ``account`` check. The accounting is
process-global (the CTI feed is shared by all customers) and never stores a
customer id, token or report body. The daily budget is the provider's own daily
norm from ``account`` (Purple: 150 credits/day, 3 credits/threat); 450 is the
configurable ceiling for the API + MCP plan and never raises the budget by
itself. A missing norm fails closed. The window resets at midnight in
America/Toronto and a reservation is always settled in the window it was
created. No network, no secrets, no paid ``unlock``.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

PURPLE_DAILY_CREDITS = 450
CREDIT_RESET_TIMEZONE = "America/Toronto"
THREAT_CREDIT_COST = 3
DEFAULT_CREDIT_RESERVE = 30
MAX_AUDIT_EVENTS = 256
MAX_BACKOFF_RETRIES = 2
DEFAULT_BACKOFF_SECONDS = 0.05

_TORONTO: Final = ZoneInfo(CREDIT_RESET_TIMEZONE)

CreditStatus = Literal[
    "ALLOW",
    "BUDGET_STOP",
    "CREDITS_REQUIRED",
    "API_CAP_REACHED",
    "RATE_LIMITED",
    "ACCOUNT_UNAVAILABLE",
    "FAILED",
]

_REMAINING_KEYS = ("credits_remaining", "remaining_credits", "remaining")
_SPENT_KEYS = ("credits_spent", "spent_credits", "spent")
_NORM_KEYS = ("daily_limit",)
_RESET_KEYS = ("reset_at", "resets_at", "window_end")


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def configured_daily_cap() -> int:
    return _env_int(
        "THREADLINQS_DAILY_CREDIT_CAP", PURPLE_DAILY_CREDITS, 1, PURPLE_DAILY_CREDITS
    )


def configured_reserve() -> int:
    return _env_int(
        "THREADLINQS_CREDIT_RESERVE", DEFAULT_CREDIT_RESERVE, 0, PURPLE_DAILY_CREDITS - 1
    )


def _credit_int(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("account credit value must be a non-negative integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError("account credit value must be a whole number")
        number = int(value)
    elif isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            raise ValueError("account credit value must be a non-negative integer") from None
        if not parsed.is_integer():
            raise ValueError("account credit value must be a whole number")
        number = int(parsed)
    else:
        raise ValueError("account credit value must be a non-negative integer")
    if number < 0:
        raise ValueError("account credit value must be a non-negative integer")
    return number


_STOP_KEYS: Final = frozenset(
    {
        "credits_required",
        "tl_creds",
        "requires_confirm",
        "paywall",
        "api_cap_reached",
        "quota_exceeded",
        "rate_limited",
        "throttled",
    }
)


def classify_provider_marker(payload: object) -> CreditStatus | None:
    """Classify an explicit provider stop marker without triggering any paid verb."""
    if not isinstance(payload, Mapping):
        return None
    parts: list[str] = []
    error = payload.get("error")
    if isinstance(error, Mapping):
        for key in ("code", "message", "type"):
            value = error.get(key)
            if isinstance(value, str):
                parts.append(value.lower())
    elif isinstance(error, str):
        parts.append(error.lower())
    for key, value in payload.items():
        if isinstance(key, str) and key.lower() in _STOP_KEYS and value:
            parts.append(key.lower())
        if isinstance(value, str) and key in ("status", "reason", "code"):
            parts.append(value.lower())
    text = " ".join(parts)
    if "credit" in text or "tl_creds" in text or "confirm" in text:
        return "CREDITS_REQUIRED"
    if "api_cap" in text or "cap_reached" in text or "quota" in text:
        return "API_CAP_REACHED"
    if "rate_limit" in text or "throttl" in text:
        return "RATE_LIMITED"
    return None


@dataclass(frozen=True)
class AccountSnapshot:
    remaining: int
    spent: int = 0
    daily_limit: int | None = None
    reset_at: str | None = None


def parse_account_response(
    payload: object, *, daily_cap: int = PURPLE_DAILY_CREDITS
) -> AccountSnapshot:
    """Parse the read-only ``account`` result; a missing norm fails closed."""
    if not isinstance(payload, Mapping):
        raise ValueError("account response is not an object")

    def pick(keys: tuple[str, ...]) -> object:
        for key in keys:
            if key in payload:
                return payload[key]
        return None

    remaining = _credit_int(pick(_REMAINING_KEYS))
    spent_value = pick(_SPENT_KEYS)
    spent = 0 if spent_value is None else _credit_int(spent_value)
    norm_value = pick(_NORM_KEYS)
    if norm_value is None:
        raise ValueError("account response has no daily credit norm")
    norm = min(_credit_int(norm_value), daily_cap)
    reset_value = pick(_RESET_KEYS)
    reset_at: str | None = None
    if reset_value is not None:
        if not isinstance(reset_value, str) or not reset_value.strip() or len(reset_value) > 80:
            raise ValueError("account reset window is not a bounded string")
        reset_at = reset_value.strip()
    return AccountSnapshot(remaining=remaining, spent=spent, daily_limit=norm, reset_at=reset_at)


@dataclass(frozen=True)
class CreditDecision:
    status: CreditStatus
    reason: str
    cost: int
    spent: int
    remaining: int
    daily_cap: int
    reserve: int
    day_window: str
    retries: int = 0


@dataclass(frozen=True)
class CreditAuditEvent:
    at: str
    reason: str
    status: CreditStatus
    cost: int
    spent: int
    remaining: int
    day_window: str


@dataclass
class CreditLedger:
    """Thread-safe in-memory service-wide ledger; persist in M15-SVC-01."""

    clock: Callable[[], datetime] = field(default_factory=lambda: lambda: datetime.now(UTC))
    daily_cap: int = field(default_factory=configured_daily_cap)
    spent_today: int = 0
    reserved_today: int = 0
    events: list[CreditAuditEvent] = field(default_factory=list)
    _lock: threading.RLock = field(
        default_factory=threading.RLock, init=False, repr=False, compare=False
    )
    _window: str | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def day_window(self) -> str:
        return self.clock().astimezone(_TORONTO).strftime("%Y-%m-%d")

    def roll_day(self) -> None:
        with self._lock:
            window = self.day_window
            if self._window != window:
                self._window = window
                self.spent_today = 0
                self.reserved_today = 0

    def record(self, decision: CreditDecision) -> CreditAuditEvent:
        with self._lock:
            self.roll_day()
            if decision.status == "ALLOW" and decision.day_window == self._window:
                self.spent_today += decision.cost
            event = CreditAuditEvent(
                at=self.clock().astimezone(UTC).isoformat().replace("+00:00", "Z"),
                reason=decision.reason,
                status=decision.status,
                cost=decision.cost,
                spent=self.spent_today,
                remaining=decision.remaining,
                day_window=decision.day_window,
            )
            self.events.append(event)
            if len(self.events) > MAX_AUDIT_EVENTS:
                del self.events[: len(self.events) - MAX_AUDIT_EVENTS]
            return event

    def _settle(self, decision: CreditDecision) -> None:
        """Release a reservation only inside the window that created it."""
        self.roll_day()
        if decision.day_window == self._window:
            self.reserved_today = max(0, self.reserved_today - decision.cost)

    def commit(self, decision: CreditDecision) -> CreditAuditEvent:
        with self._lock:
            self._settle(decision)
            return self.record(decision)

    def rollback(self, decision: CreditDecision) -> CreditAuditEvent:
        with self._lock:
            self._settle(decision)
            return self.record(decision)

    def record_spend(
        self, cost: int, decision: CreditDecision | None = None
    ) -> CreditAuditEvent:
        with self._lock:
            if decision is not None:
                self._settle(decision)
                return self.record(decision)
            return self.record(
                CreditDecision(
                    status="ALLOW",
                    reason=f"allow:cost={cost}:{self.day_window}",
                    cost=cost,
                    spent=self.spent_today,
                    remaining=0,
                    daily_cap=self.daily_cap,
                    reserve=0,
                    day_window=self.day_window,
                )
            )


@dataclass
class CreditBudget:
    ledger: CreditLedger = field(default_factory=CreditLedger)
    daily_cap: int = field(default_factory=configured_daily_cap)
    reserve: int = field(default_factory=configured_reserve)
    clock: Callable[[], datetime] | None = None
    effective_cap: int = field(init=False, default=0)
    _cap_window: str | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.daily_cap < 1 or self.daily_cap > PURPLE_DAILY_CREDITS:
            raise ValueError("daily_cap must be within the Purple plan limit")
        if self.reserve < 0 or self.reserve >= self.daily_cap:
            raise ValueError("reserve must be smaller than daily_cap")
        self.effective_cap = self.daily_cap

    @property
    def day_window(self) -> str:
        clock = self.clock or self.ledger.clock
        return clock().astimezone(_TORONTO).strftime("%Y-%m-%d")

    @property
    def remaining_credits(self) -> int:
        with self.ledger._lock:
            self.ledger.clock = self.clock or self.ledger.clock
            self.ledger.roll_day()
            return max(
                0,
                self.effective_cap - self.ledger.spent_today - self.ledger.reserved_today,
            )

    @property
    def planned_threats(self) -> int:
        """Automatic per-day plan for the budget in force."""
        return max(0, (self.effective_cap - self.reserve) // THREAT_CREDIT_COST)

    def authorize(self, account: AccountSnapshot, *, cost: int) -> CreditDecision:
        """Atomically check the day window and reserve ``cost`` before any paid call."""
        with self.ledger._lock:
            self.ledger.clock = self.clock or self.ledger.clock
            self.ledger.roll_day()
            window = self.day_window
            spent = self.ledger.spent_today
            committed = spent + self.ledger.reserved_today
            norm = account.daily_limit
            if norm is not None:
                cap = min(self.daily_cap, norm)
                if self._cap_window != window:
                    self._cap_window = window
                    self.effective_cap = cap
                else:
                    self.effective_cap = min(self.effective_cap, cap)
            common: dict[str, Any] = {
                "cost": cost,
                "spent": spent,
                "remaining": account.remaining,
                "daily_cap": self.effective_cap,
                "reserve": self.reserve,
                "day_window": window,
            }
            if norm is None:
                return CreditDecision(
                    status="ACCOUNT_UNAVAILABLE",
                    reason=f"account_unavailable:no_daily_norm:{window}",
                    **common,
                )
            if cost < 1 or cost > self.effective_cap:
                return CreditDecision(
                    status="BUDGET_STOP",
                    reason=f"budget_stop:invalid_cost:{window}",
                    **common,
                )
            if account.remaining < cost:
                return CreditDecision(
                    status="CREDITS_REQUIRED",
                    reason=f"credits_required:remaining={account.remaining}:{window}",
                    **common,
                )
            if account.remaining < self.reserve:
                return CreditDecision(
                    status="BUDGET_STOP",
                    reason=f"budget_stop:reserve={self.reserve}:{window}",
                    **common,
                )
            if self.effective_cap - self.reserve - committed < cost:
                return CreditDecision(
                    status="BUDGET_STOP",
                    reason=f"budget_stop:daily_cap={self.effective_cap}:spent={committed}:{window}",
                    **common,
                )
            self.ledger.reserved_today += cost
            return CreditDecision(
                status="ALLOW",
                reason=f"allow:cost={cost}:spent={spent}:{window}",
                **common,
            )


@dataclass(frozen=True)
class CreditGuard:
    """Read-only ``account`` preflight with bounded backoff and stop auditing."""

    budget: CreditBudget
    account_reader: Callable[[], Mapping[str, object]]
    sleeper: Callable[[float], None] = field(default=time.sleep)
    max_backoff_retries: int = MAX_BACKOFF_RETRIES
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS

    def _deny(
        self, status: CreditStatus, reason: str, cost: int, retries: int = 0
    ) -> CreditDecision:
        with self.budget.ledger._lock:
            decision = CreditDecision(
                status=status,
                reason=reason,
                cost=cost,
                spent=self.budget.ledger.spent_today,
                remaining=0,
                daily_cap=self.budget.effective_cap,
                reserve=self.budget.reserve,
                day_window=self.budget.day_window,
                retries=retries,
            )
            self.budget.ledger.record(decision)
            return decision

    def authorize(self, *, cost: int = THREAT_CREDIT_COST) -> CreditDecision:
        """Double-checked reservation: account I/O runs outside the shared lock."""
        with self.budget.ledger._lock:
            window = self.budget.day_window
            # The pinned cap is only trustworthy once this window's norm has been
            # read; a new window must re-read the account before any refusal, so a
            # stale low cap can never wedge the feed until restart.
            if (
                self.budget._cap_window == window
                and self.budget.remaining_credits - self.budget.reserve < cost
            ):
                return self._deny(
                    "BUDGET_STOP",
                    f"budget_stop:daily_cap={self.budget.effective_cap}:"
                    f"spent={self.budget.ledger.spent_today}:{window}",
                    cost,
                )

        retries = 0
        for attempt in range(self.max_backoff_retries + 1):
            try:
                response = self.account_reader()
            except Exception:
                return self._deny(
                    "ACCOUNT_UNAVAILABLE", "account_unavailable", cost, retries
                )
            marker = classify_provider_marker(response)
            if marker == "RATE_LIMITED" and attempt < self.max_backoff_retries:
                retries += 1
                self.sleeper(self.backoff_seconds * retries)
                continue
            if marker is not None:
                return self._deny(marker, f"{marker.lower()}:{window}", cost, retries)
            try:
                account = parse_account_response(
                    response, daily_cap=self.budget.daily_cap
                )
            except ValueError:
                return self._deny(
                    "ACCOUNT_UNAVAILABLE", "account_unavailable", cost, retries
                )
            with self.budget.ledger._lock:
                decision = replace(
                    self.budget.authorize(account, cost=cost), retries=retries
                )
                if decision.status != "ALLOW":
                    self.budget.ledger.record(decision)
                return decision
        return self._deny("RATE_LIMITED", f"rate_limited:{window}", cost, retries)

    def commit(
        self, decision: CreditDecision, cost: int = THREAT_CREDIT_COST
    ) -> CreditAuditEvent:
        with self.budget.ledger._lock:
            confirmed = replace(decision, status="ALLOW", cost=cost)
            return self.budget.ledger.commit(confirmed)

    def rollback(
        self,
        decision: CreditDecision,
        status: CreditStatus,
        reason: str,
        cost: int = THREAT_CREDIT_COST,
    ) -> CreditAuditEvent:
        with self.budget.ledger._lock:
            stopped = replace(
                decision,
                status=status,
                reason=reason,
                cost=cost,
                spent=self.budget.ledger.spent_today,
            )
            return self.budget.ledger.rollback(stopped)

    def record_spend(
        self, cost: int = THREAT_CREDIT_COST, decision: CreditDecision | None = None
    ) -> CreditAuditEvent:
        return self.budget.ledger.record_spend(cost, decision)


__all__ = [
    "CREDIT_RESET_TIMEZONE",
    "DEFAULT_BACKOFF_SECONDS",
    "DEFAULT_CREDIT_RESERVE",
    "MAX_BACKOFF_RETRIES",
    "PURPLE_DAILY_CREDITS",
    "THREAT_CREDIT_COST",
    "AccountSnapshot",
    "CreditAuditEvent",
    "CreditBudget",
    "CreditDecision",
    "CreditGuard",
    "CreditLedger",
    "classify_provider_marker",
    "configured_daily_cap",
    "configured_reserve",
    "parse_account_response",
]
