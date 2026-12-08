"""Unit budget for the paid mock adapter (0024, INV-24-1) and M4-D reset windows.

The account row is the single source of truth (`used_units`), and every change
is a ledger entry so `sum(delta_units) = used_units` always holds. A reservation
is taken in its own transaction *before* the paid fetch; an explicit adapter
refusal or a lost reservation race appends `REVERSAL -1`. `COMMIT +1` is only
used when a recovered job has no reservation to keep (the reconciliation path),
never on top of an existing reservation.

M4-D adds the operator-only economy facts:

* a reset window is the next midnight in `America/Toronto`; two calls on
  different Toronto days have different windows, and a closed window is
  appended once to `operations.provider_reset_windows`;
* a terminal provider refusal defers the job to that window with
  `deferred_until`, keeps the coarse `BUDGET_EXHAUSTED` operator category, and
  writes the precise terminal code on the reversal ledger row;
* one composite call (at most 20 ids, a bulk lookup or one hunt aggregate) is
  one `RESERVATION` row and one abstract unit.

All functions here are transaction participants: the caller owns the
transaction and must already have set `app.operator` with SET LOCAL.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import ServiceUnavailableError
from app.integrations.intelligence_port.port import MAX_COMPOSITE_IDS
from app.operations.errors import (
    NO_TERMINAL_ERROR,
    OPERATOR_CATEGORY,
    RESET_TIMEZONE,
    TERMINAL_ERROR_VALUES,
    TerminalErrorCode,
    require_terminal_code,
)
from app.operations.models import BudgetAccount, BudgetLedgerEntry

SCOPE_KEY = "mock-intelligence"
UNITS_PER_REQUEST = 1
COST_MODEL = "abstract-unit"
TORONTO = ZoneInfo(RESET_TIMEZONE)

_LOCK_ACCOUNT = text(
    "SELECT id, used_units, limit_units "
    "FROM operations.budget_accounts WHERE scope_key = :scope FOR UPDATE"
)
_ACCOUNT_ID = text(
    "SELECT id FROM operations.budget_accounts WHERE scope_key = :scope"
)
_RESERVATION = text(
    "SELECT account_id, job_id, adapter_call_id, delta_units, cost_code, "
    "tool_family, composite "
    "FROM operations.budget_ledger_entries "
    "WHERE id = :id AND reason = 'RESERVATION'"
)
_REVERSED_ATTEMPT = text(
    "SELECT 1 FROM operations.budget_ledger_entries "
    "WHERE adapter_call_id = :call_id AND reason = 'REVERSAL' LIMIT 1"
)
_REVERSED_JOB = text(
    "SELECT 1 FROM operations.budget_ledger_entries "
    "WHERE job_id = :job_id AND reason = 'REVERSAL' LIMIT 1"
)
_CHARGED_JOB = text(
    "SELECT 1 FROM operations.budget_ledger_entries "
    "WHERE job_id = :job_id AND reason IN ('RESERVATION','COMMIT') LIMIT 1"
)
_INSERT_LEDGER = text(
    "INSERT INTO operations.budget_ledger_entries "
    "(id, account_id, job_id, adapter_call_id, delta_units, reason, "
    "cost_code, tool_family, composite, terminal_error) "
    "VALUES (:id, :account_id, :job_id, :adapter_call_id, :delta, :reason, "
    ":cost_code, :tool_family, :composite, :terminal_error)"
)
_LOCK_RESET = text(
    "SELECT reset_at FROM operations.budget_accounts "
    "WHERE scope_key = :scope FOR UPDATE"
)
_WINDOW_USED = text(
    "SELECT coalesce(sum(e.delta_units), 0) "
    "FROM operations.budget_ledger_entries e "
    "JOIN operations.budget_accounts a ON a.id = e.account_id "
    "WHERE a.scope_key = :scope "
    "AND e.created_at >= :start AND e.created_at < :end"
)
_INSERT_WINDOW = text(
    "INSERT INTO operations.provider_reset_windows "
    "(id, scope_key, reset_at, timezone, used_units) "
    "VALUES (:id, :scope, :reset_at, :timezone, :used) "
    "ON CONFLICT (scope_key, reset_at) DO NOTHING"
)
_SET_ACCOUNT_RESET = text(
    "UPDATE operations.budget_accounts SET reset_at = :reset_at "
    "WHERE scope_key = :scope"
)
_DEFER_JOB = text(
    "UPDATE operations.ingestion_jobs "
    "SET status = 'FAILED', error_category = :category, "
    "deferred_until = :reset_at, finished_at = now() "
    "WHERE id = :job_id AND status = 'QUEUED' "
    "RETURNING id"
)
_FAIL_CALL = text(
    "UPDATE operations.adapter_calls SET status = 'FAILED' "
    "WHERE id = :call_id AND status = 'RESERVED'"
)


@dataclass(frozen=True)
class BudgetSnapshot:
    """What the operator sees; abstract units, never a currency or a price."""

    period_start: datetime
    period_end: datetime
    limit_units: int
    used_units: int
    reset_timezone: str
    reset_at: datetime | None
    cost_model: str


@dataclass(frozen=True)
class DeferralOutcome:
    """The durable result of one terminal provider refusal."""

    reset_at: datetime
    terminal_error: TerminalErrorCode
    cancelled_units: int


def next_reset_at(moment: datetime) -> datetime:
    """The next midnight in Toronto, returned in UTC.

    A call at exactly midnight belongs to the window that is starting, so the
    answer is always strictly after `moment`.
    """
    if moment.tzinfo is None:
        raise ValueError("reset windows need a timezone-aware moment")
    local = moment.astimezone(TORONTO)
    midnight = datetime.combine(
        local.date() + timedelta(days=1), time.min, tzinfo=TORONTO
    )
    return midnight.astimezone(UTC)


def window_start(reset_at: datetime) -> datetime:
    """The Toronto midnight that opens the window ending at `reset_at`."""
    local = reset_at.astimezone(TORONTO)
    return datetime.combine(
        local.date() - timedelta(days=1), time.min, tzinfo=TORONTO
    ).astimezone(UTC)


def _require_transaction(session: Session) -> None:
    if not session.in_transaction():
        raise RuntimeError("budget operations only run inside a caller transaction")


def load_budget(session: Session) -> BudgetSnapshot:
    """Read the current account under the operator GUC in its own transaction."""
    with session.begin():
        session.execute(text("SELECT set_config('app.operator', 'true', true)"))
        account = session.execute(
            select(BudgetAccount).where(BudgetAccount.scope_key == SCOPE_KEY)
        ).scalar_one_or_none()
    if account is None:
        raise ServiceUnavailableError("The operator budget account is not configured")
    return BudgetSnapshot(
        period_start=account.period_start,
        period_end=account.period_end,
        limit_units=account.limit_units,
        used_units=account.used_units,
        reset_timezone=account.reset_timezone,
        reset_at=account.reset_at,
        cost_model=account.cost_model,
    )


def ensure_reset_window(
    session: Session, *, moment: datetime | None = None
) -> datetime:
    """Return the current Toronto window and append the previous one once.

    The account's `reset_at` is the open-window marker. When the clock moves to
    a later window, the window that was open is appended as an immutable
    snapshot: its `used_units` is the ledger sum inside its bounds. The row lock
    keeps parallel reservations from closing the same window twice; the unique
    constraint is the second barrier.
    """
    _require_transaction(session)
    current = next_reset_at(moment or datetime.now(UTC))
    open_reset = session.execute(_LOCK_RESET, {"scope": SCOPE_KEY}).scalar_one_or_none()
    if open_reset is not None and open_reset < current:
        used = int(
            session.execute(
                _WINDOW_USED,
                {
                    "scope": SCOPE_KEY,
                    "start": window_start(open_reset),
                    "end": open_reset,
                },
            ).scalar_one()
        )
        session.execute(
            _INSERT_WINDOW,
            {
                "id": uuid.uuid4(),
                "scope": SCOPE_KEY,
                "reset_at": open_reset,
                "timezone": RESET_TIMEZONE,
                "used": used,
            },
        )
    session.execute(_SET_ACCOUNT_RESET, {"reset_at": current, "scope": SCOPE_KEY})
    return current


def reserve(
    session: Session,
    *,
    job_id: uuid.UUID,
    adapter_call_id: uuid.UUID,
    units: int = UNITS_PER_REQUEST,
    cost_code: str | None = None,
    tool_family: str | None = None,
    composite: bool = False,
    moment: datetime | None = None,
) -> uuid.UUID | None:
    """Take one reservation; return its ledger id, or None when exhausted.

    `FOR UPDATE` serialises concurrent reservations on the single account row,
    so a limit of one admits exactly one caller across parallel requests. A
    composite batch passes `composite=True`; it still writes exactly one row
    and spends exactly one abstract unit.
    """
    _require_transaction(session)
    ensure_reset_window(session, moment=moment)
    account = session.execute(_LOCK_ACCOUNT, {"scope": SCOPE_KEY}).mappings().one_or_none()
    if account is None:
        raise ServiceUnavailableError("The operator budget account is not configured")
    used = int(account["used_units"])
    limit = int(account["limit_units"])
    if used + units > limit:
        return None

    session.execute(
        update(BudgetAccount)
        .where(BudgetAccount.id == account["id"])
        .values(used_units=used + units)
    )
    entry_id = uuid.uuid4()
    session.execute(
        _INSERT_LEDGER,
        {
            "id": entry_id,
            "account_id": account["id"],
            "job_id": job_id,
            "adapter_call_id": adapter_call_id,
            "delta": units,
            "reason": "RESERVATION",
            "cost_code": cost_code,
            "tool_family": tool_family,
            "composite": composite,
            "terminal_error": NO_TERMINAL_ERROR,
        },
    )
    return entry_id


def reserve_composite(
    session: Session,
    *,
    job_id: uuid.UUID,
    adapter_call_id: uuid.UUID,
    tool_family: str,
    cost_code: str | None,
    item_count: int,
    moment: datetime | None = None,
) -> uuid.UUID | None:
    """Reserve one unit for a whole composite batch (1..20 ids)."""
    if not 1 <= item_count <= MAX_COMPOSITE_IDS:
        raise ValueError(
            f"{tool_family} takes 1..{MAX_COMPOSITE_IDS} ids, got {item_count}"
        )
    return reserve(
        session,
        job_id=job_id,
        adapter_call_id=adapter_call_id,
        cost_code=cost_code,
        tool_family=tool_family,
        composite=True,
        moment=moment,
    )


def release(
    session: Session,
    *,
    reservation_id: uuid.UUID,
    units: int | None = None,
    terminal_error: str = NO_TERMINAL_ERROR,
) -> int:
    """Append `REVERSAL -units` for a reservation that will not be charged.

    `units` defaults to the reservation's own `delta_units`, so a tariff that
    reserves more than one unit is fully returned and `used_units` keeps
    matching `sum(delta_units)`. Returns the number of units returned (0 when
    the reservation was already reversed).

    The reservation row is the durable link; the reversal copies its job,
    adapter-call, cost and composite facts. A second release for the same job
    is a no-op so a retry cannot drive `used_units` below the ledger total.

    A terminal refusal passes its code here: the reversal row is the immutable
    evidence of *why* the paid attempt was cancelled, while the job keeps the
    coarse operator category.
    """
    _require_transaction(session)
    if terminal_error not in TERMINAL_ERROR_VALUES:
        raise ValueError(f"unknown terminal error value: {terminal_error!r}")
    reservation = (
        session.execute(_RESERVATION, {"id": reservation_id}).mappings().one_or_none()
    )
    if reservation is None:
        raise RuntimeError(f"unknown budget reservation {reservation_id}")
    if units is None:
        units = int(reservation["delta_units"])
    call_id = reservation["adapter_call_id"]
    job_id = reservation["job_id"]
    if call_id is not None:
        if session.execute(
            _REVERSED_ATTEMPT, {"call_id": call_id}
        ).scalar_one_or_none():
            return 0
    elif job_id is not None and session.execute(
        _REVERSED_JOB, {"job_id": job_id}
    ).scalar_one_or_none():
        # Legacy/reservation rows without a call id still use the job key.
        return 0

    account = session.execute(_LOCK_ACCOUNT, {"scope": SCOPE_KEY}).mappings().one()
    used = int(account["used_units"])
    if used < units:
        raise RuntimeError("budget ledger and account drift: used_units < reversal")
    session.execute(
        update(BudgetAccount)
        .where(BudgetAccount.id == account["id"])
        .values(used_units=used - units)
    )
    session.execute(
        _INSERT_LEDGER,
        {
            "id": uuid.uuid4(),
            "account_id": reservation["account_id"],
            "job_id": job_id,
            "adapter_call_id": reservation["adapter_call_id"],
            "delta": -units,
            "reason": "REVERSAL",
            "cost_code": reservation["cost_code"],
            "tool_family": reservation["tool_family"],
            "composite": bool(reservation["composite"]),
            "terminal_error": terminal_error,
        },
    )
    return units


def ensure_committed(
    session: Session,
    *,
    job_id: uuid.UUID,
    adapter_call_id: uuid.UUID | None,
    units: int = UNITS_PER_REQUEST,
) -> bool:
    """Record a recovered commit only when the job was never reserved.

    The reconciliation worker uses this for a job that predates its reservation
    (or lost its ledger row). A reserved job is already charged, so this is a
    no-op and a recovered commit never adds a second unit.
    """
    _require_transaction(session)
    if session.execute(_CHARGED_JOB, {"job_id": job_id}).scalar_one_or_none():
        return True

    account = session.execute(_LOCK_ACCOUNT, {"scope": SCOPE_KEY}).mappings().one_or_none()
    if account is None:
        raise ServiceUnavailableError("The operator budget account is not configured")
    used = int(account["used_units"])
    limit = int(account["limit_units"])
    if used + units > limit:
        return False

    session.execute(
        update(BudgetAccount)
        .where(BudgetAccount.id == account["id"])
        .values(used_units=used + units)
    )
    session.execute(
        _INSERT_LEDGER,
        {
            "id": uuid.uuid4(),
            "account_id": account["id"],
            "job_id": job_id,
            "adapter_call_id": adapter_call_id,
            "delta": units,
            "reason": "COMMIT",
            "cost_code": None,
            "tool_family": None,
            "composite": False,
            "terminal_error": NO_TERMINAL_ERROR,
        },
    )
    return True


def defer_terminal(
    session: Session,
    *,
    job_id: uuid.UUID,
    adapter_call_id: uuid.UUID,
    budget_reservation_id: uuid.UUID | None,
    terminal_error: str,
    moment: datetime | None = None,
) -> DeferralOutcome | None:
    """Defer one job to the next Toronto window after a terminal refusal.

    The job keeps `status = 'FAILED'` (the frozen operator DTO has no fifth
    value) and carries `deferred_until`; the coarse category is
    `BUDGET_EXHAUSTED`, and the precise code is written on the reversal ledger
    row. The existing reservation is reversed, so a terminal refusal spends
    nothing and the caller must not reserve again before the window opens.

    Returns None when the job is no longer QUEUED: another attempt won the
    race. Nothing was deferred and nothing was reversed, so the caller owns
    the cleanup of its own reservation (the `_defer` FAIL path does exactly
    that); a lost reservation can never stay charged.
    """
    _require_transaction(session)
    code = require_terminal_code(terminal_error)
    reset_at = ensure_reset_window(session, moment=moment)
    deferred = session.execute(
        _DEFER_JOB,
        {
            "job_id": job_id,
            "category": OPERATOR_CATEGORY,
            "reset_at": reset_at,
        },
    ).scalar_one_or_none()
    if deferred is None:
        return None
    session.execute(_FAIL_CALL, {"call_id": adapter_call_id})
    cancelled = 0
    if budget_reservation_id is not None:
        cancelled = release(
            session, reservation_id=budget_reservation_id, terminal_error=code
        )
    return DeferralOutcome(
        reset_at=reset_at, terminal_error=code, cancelled_units=cancelled
    )


def totals(session: Session) -> tuple[int, int]:
    """Return `(ledger delta sum, account used_units)` for the invariant check."""
    _require_transaction(session)
    account_id = session.execute(_ACCOUNT_ID, {"scope": SCOPE_KEY}).scalar_one_or_none()
    if account_id is None:
        raise ServiceUnavailableError("The operator budget account is not configured")
    ledger_sum = session.execute(
        select(BudgetLedgerEntry.delta_units).where(
            BudgetLedgerEntry.account_id == account_id
        )
    ).scalars()
    return sum(ledger_sum), int(
        session.execute(
            select(BudgetAccount.used_units).where(BudgetAccount.id == account_id)
        ).scalar_one()
    )


def safe_totals(session: Session) -> tuple[int, int] | None:
    """Best-effort invariant read for recovery logging; never masks the cause."""
    try:
        _require_transaction(session)
        return totals(session)
    except (SQLAlchemyError, RuntimeError, ServiceUnavailableError):
        return None
