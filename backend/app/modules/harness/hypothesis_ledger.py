"""The only SQL here is a SELECT over the definer projection
``hunting.authorized_hunt_hypotheses``; direct tables and memory lookups are
never referenced. Callers must already have applied the identity scope.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

_LEDGER_SQL = text(
    "SELECT id, customer_id, report_id, technique_id, statement, created_at "
    "FROM hunting.authorized_hunt_hypotheses(CAST(:ids AS uuid[])) "
    "WHERE customer_id = :customer AND created_at >= :cutoff AND created_at <= :now "
    "ORDER BY created_at, id"
)


@dataclass(frozen=True)
class LedgerRow:
    id: uuid.UUID
    customer_id: uuid.UUID
    report_id: uuid.UUID
    technique_id: str
    statement: str
    created_at: datetime


def read_novelty_ledger(
    session: Session,
    customer_id: uuid.UUID,
    *,
    now: datetime,
    window_days: int = 180,
) -> tuple[LedgerRow, ...]:
    cutoff = now - timedelta(days=window_days)
    rows = session.execute(
        _LEDGER_SQL,
        {
            "ids": [str(customer_id)],
            "customer": str(customer_id),
            "cutoff": cutoff,
            "now": now,
        },
    ).mappings()
    return tuple(
        LedgerRow(
            id=uuid.UUID(str(row["id"])),
            customer_id=uuid.UUID(str(row["customer_id"])),
            report_id=uuid.UUID(str(row["report_id"])),
            technique_id=str(row["technique_id"]),
            statement=str(row["statement"]),
            created_at=row["created_at"],
        )
        for row in rows
    )


__all__ = ["LedgerRow", "read_novelty_ledger"]
