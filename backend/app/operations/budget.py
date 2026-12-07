"""Unit budget for the paid mock adapter (0024, INV-24-1).

The account row is the single source of truth (`used_units`), and every change
is a ledger entry so `sum(delta_units) = used_units` always holds. A reservation
is taken in its own transaction *before* the paid fetch; an explicit adapter
refusal or a lost reservation race appends `REVERSAL -1`. `COMMIT +1` is only
used when a recovered job has no reservation to keep (the reconciliation path),
never on top of an existing reservation.

All functions here are transaction participants: the caller owns the
transaction and must already have set `app.operator` with SET LOCAL.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import ServiceUnavailableError
from app.operations.models import BudgetAccount, BudgetLedgerEntry

SCOPE_KEY = "mock-intelligence"
UNITS_PER_REQUEST = 1

_LOCK_ACCOUNT = text(
    "SELECT id, used_units, limit_units "
    "FROM operations.budget_accounts WHERE scope_key = :scope FOR UPDATE"
)
_ACCOUNT_ID = text(
    "SELECT id FROM operations.budget_accounts WHERE scope_key = :scope"
)
_RESERVATION = text(
    "SELECT account_id, job_id, adapter_call_id "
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
    "(id, account_id, job_id, adapter_call_id, delta_units, reason) "
    "VALUES (:id, :account_id, :job_id, :adapter_call_id, :delta, :reason)"
)


@dataclass(frozen=True)
class BudgetSnapshot:
    """What the operator sees; abstract units, never a currency or a price."""

    period_start: datetime
    period_end: datetime
    limit_units: int
    used_units: int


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
    )


def reserve(
    session: Session,
    *,
    job_id: uuid.UUID,
    adapter_call_id: uuid.UUID,
    units: int = UNITS_PER_REQUEST,
) -> uuid.UUID | None:
    """Take one reservation; return its ledger id, or None when exhausted.

    `FOR UPDATE` serialises concurrent reservations on the single account row,
    so a limit of one admits exactly one caller across parallel requests.
    """
    _require_transaction(session)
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
        },
    )
    return entry_id


def release(
    session: Session,
    *,
    reservation_id: uuid.UUID,
    units: int = UNITS_PER_REQUEST,
) -> bool:
    """Append `REVERSAL -units` for a reservation that will not be charged.

    The reservation row is the durable link; the reversal copies its job and
    adapter-call ids. A second release for the same job is a no-op so a retry
    cannot drive `used_units` below the ledger total.
    """
    _require_transaction(session)
    reservation = (
        session.execute(_RESERVATION, {"id": reservation_id}).mappings().one_or_none()
    )
    if reservation is None:
        raise RuntimeError(f"unknown budget reservation {reservation_id}")
    call_id = reservation["adapter_call_id"]
    job_id = reservation["job_id"]
    if call_id is not None:
        if session.execute(
            _REVERSED_ATTEMPT, {"call_id": call_id}
        ).scalar_one_or_none():
            return False
    elif job_id is not None and session.execute(
        _REVERSED_JOB, {"job_id": job_id}
    ).scalar_one_or_none():
        # Legacy/reservation rows without a call id still use the job key.
        return False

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
        },
    )
    return True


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
        },
    )
    return True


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
