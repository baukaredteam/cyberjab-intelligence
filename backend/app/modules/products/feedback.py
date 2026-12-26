"""Feedback tasks: DRAFT only, due after two business hours of the P1 clock.

The clock is measured on UTC business hours, Monday to Friday, 09:00-17:00.
Weekends are skipped; an optional holiday set closes a weekday. Nothing here
sends, notifies or queues: the task stays `DRAFT` until a human triages it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.modules.audit import service as audit

SLA_BUSINESS_HOURS = 2
WORKDAY_START = time(9, 0)
WORKDAY_END = time(17, 0)
STATUS_DRAFT = "DRAFT"
STATUS_TRIAGED = "TRIAGED"
TRIAGE_VERDICTS = ("USEFUL", "NOT_USEFUL", "NEEDS_FOLLOWUP")
P1_SEVERITY = "P1"

_FEEDBACK_COLUMNS = (
    "id, customer_id, delivery_id, status, due_at, occurred_at, created_by"
)


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("Business-hour arithmetic needs a timezone-aware instant")
    return moment.astimezone(UTC)


def _is_workday(day: date, holidays: frozenset[date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def _window(day: date, holidays: frozenset[date]) -> tuple[datetime, datetime] | None:
    if not _is_workday(day, holidays):
        return None
    start = datetime.combine(day, WORKDAY_START, tzinfo=UTC)
    end = datetime.combine(day, WORKDAY_END, tzinfo=UTC)
    return start, end


def _next_open(moment: datetime, holidays: frozenset[date]) -> datetime:
    """First open business instant at or after `moment`."""
    cursor = _utc(moment)
    for _ in range(4 * 366):
        window = _window(cursor.date(), holidays)
        if window is not None:
            start, end = window
            if cursor < start:
                return start
            if cursor < end:
                return cursor
        cursor = datetime.combine(
            cursor.date() + timedelta(days=1), time(0, 0), tzinfo=UTC
        )
    raise ValueError("No business day found within four years")


def add_business_hours(
    start: datetime, hours: int, *, holidays: Iterable[date] = ()
) -> datetime:
    """Advance `start` by whole business hours, skipping nights and weekends."""
    if hours <= 0:
        raise ValueError("Business-hour offset must be positive")
    closed = frozenset(holidays)
    cursor = _next_open(start, closed)
    remaining = timedelta(hours=hours)
    for _ in range(4 * 366):
        day_end = datetime.combine(
            cursor.date(), WORKDAY_END, tzinfo=UTC
        )
        available = day_end - cursor
        if remaining <= available:
            return cursor + remaining
        remaining -= available
        cursor = _next_open(day_end, closed)
    raise ValueError("Business-hour offset did not resolve within four years")


def business_hours_between(
    start: datetime, end: datetime, *, holidays: Iterable[date] = ()
) -> float:
    """Elapsed business hours between two instants; both ends count only inside windows."""
    first = _utc(start)
    last = _utc(end)
    if last < first:
        raise ValueError("End must not precede start")
    closed = frozenset(holidays)
    total = timedelta()
    day = first.date()
    while day <= last.date():
        window = _window(day, closed)
        if window is not None:
            window_start, window_end = window
            overlap_start = max(first, window_start)
            overlap_end = min(last, window_end)
            if overlap_end > overlap_start:
                total += overlap_end - overlap_start
        day += timedelta(days=1)
    return total.total_seconds() / 3600


@dataclass(frozen=True)
class SlaVerdict:
    """The 2-business-hour triage check for one detected/triaged pair."""

    detected_at: datetime
    triaged_at: datetime
    business_hours: float
    breached: bool
    severity: str | None


@dataclass(frozen=True)
class SlaWindow:
    """Detected and triaged instants read from `governance.audit_events`."""

    detected_at: datetime
    triaged_at: datetime


def sla_verdict(
    detected_at: datetime,
    triaged_at: datetime,
    *,
    holidays: Iterable[date] = (),
) -> SlaVerdict:
    """P1 when triage took more than two business hours."""
    elapsed = business_hours_between(detected_at, triaged_at, holidays=holidays)
    breached = elapsed > SLA_BUSINESS_HOURS
    return SlaVerdict(
        detected_at=_utc(detected_at),
        triaged_at=_utc(triaged_at),
        business_hours=elapsed,
        breached=breached,
        severity=P1_SEVERITY if breached else None,
    )


def audit_window(
    session: Session, *, delivery_id: uuid.UUID, feedback_id: uuid.UUID
) -> SlaWindow | None:
    """Read the detected and triaged instants from the audit trail.

    `product.delivery.recorded` is the detection; `product.feedback.triaged` is
    the human triage. The function returns `None` until both exist, so an open
    task is never reported as a breach.
    """
    rows = session.execute(
        text(
            "SELECT action, occurred_at, payload FROM governance.audit_events "
            "WHERE (action = 'product.delivery.recorded' "
            "       AND payload ->> 'delivery_id' = :delivery_id) "
            "   OR (action = 'product.feedback.triaged' "
            "       AND payload ->> 'feedback_id' = :feedback_id) "
            "ORDER BY occurred_at, id"
        ),
        {"delivery_id": str(delivery_id), "feedback_id": str(feedback_id)},
    ).mappings()
    detected_at: datetime | None = None
    triaged_at: datetime | None = None
    for row in rows:
        if row["action"] == "product.delivery.recorded" and detected_at is None:
            detected_at = row["occurred_at"]
        elif row["action"] == "product.feedback.triaged" and triaged_at is None:
            triaged_at = row["occurred_at"]
    if detected_at is None or triaged_at is None:
        return None
    return SlaWindow(detected_at=detected_at, triaged_at=triaged_at)


def open_draft(
    session: Session,
    *,
    customer_id: uuid.UUID,
    delivery_id: uuid.UUID,
    occurred_at: datetime,
    created_by: uuid.UUID,
    holidays: Iterable[date] = (),
) -> dict[str, Any]:
    """Open the DRAFT feedback task for a delivery inside the caller's transaction.

    The unique `delivery_id` makes a repeated call (forward-recovery) return the
    existing task instead of a duplicate.
    """
    due_at = add_business_hours(
        occurred_at, SLA_BUSINESS_HOURS, holidays=holidays
    )
    inserted = session.execute(
        text(
            "INSERT INTO products.feedback_tasks "
            "(id, customer_id, delivery_id, status, due_at, occurred_at, created_by) "
            "VALUES (:id, :customer_id, :delivery_id, :status, :due_at, "
            ":occurred_at, :created_by) "
            "ON CONFLICT (delivery_id) DO NOTHING "
            "RETURNING id"
        ),
        {
            "id": uuid.uuid4(),
            "customer_id": str(customer_id),
            "delivery_id": str(delivery_id),
            "status": STATUS_DRAFT,
            "due_at": due_at,
            "occurred_at": occurred_at,
            "created_by": str(created_by),
        },
    ).scalar_one_or_none()
    row = session.execute(
        text(
            f"SELECT {_FEEDBACK_COLUMNS} FROM products.authorized_feedback_feed() "
            "WHERE delivery_id = :delivery_id"
        ),
        {"delivery_id": delivery_id},
    ).mappings().one_or_none()
    if row is None:
        raise RuntimeError(
            f"Feedback task for delivery {delivery_id} is missing (inserted={inserted})"
        )
    return dict(row)


def _has_triage(session: Session, feedback_id: uuid.UUID) -> bool:
    return (
        session.execute(
            text(
                "SELECT 1 FROM products.feedback_triage "
                "WHERE feedback_id = :feedback_id"
            ),
            {"feedback_id": feedback_id},
        ).scalar_one_or_none()
        is not None
    )


def _is_duplicate_triage(exc: IntegrityError) -> bool:
    orig = exc.orig
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    constraint = getattr(getattr(orig, "diag", None), "constraint_name", None)
    return sqlstate == "23505" and constraint == "uq_feedback_triage_feedback"


def triage_feedback(
    session: Session,
    identity: Identity,
    *,
    feedback_id: uuid.UUID,
    verdict: str,
    note: str | None,
) -> dict[str, Any]:
    """Append one triage verdict and its audit event to the delivery chain."""
    if verdict not in TRIAGE_VERDICTS:
        raise ValidationError("Unsupported feedback verdict")
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"products.feedback_triage:{feedback_id}"},
    )
    feedback_row = (
        session.execute(
            text(
                f"SELECT {_FEEDBACK_COLUMNS} FROM products.authorized_feedback_feed() "
                "WHERE id = :feedback_id"
            ),
            {"feedback_id": feedback_id},
        )
        .mappings()
        .one_or_none()
    )
    if feedback_row is None or feedback_row["customer_id"] not in identity.customer_ids:
        raise NotFoundError("Feedback task not found")
    if _has_triage(session, feedback_id):
        raise ConflictError(
            "Feedback task is already triaged", message="FEEDBACK_ALREADY_TRIAGED"
        )
    from app.modules.products import delivery

    clean_note = delivery.sanitize_note(note)
    delivery_row = (
        session.execute(
            text(
                "SELECT id, customer_id, product_id, revision_id "
                "FROM products.authorized_delivery_feed() "
                "WHERE id = :delivery_id AND customer_id = :customer_id"
            ),
            {
                "delivery_id": feedback_row["delivery_id"],
                "customer_id": feedback_row["customer_id"],
            },
        )
        .mappings()
        .one_or_none()
    )
    if delivery_row is None:
        raise NotFoundError("Delivery not found")
    try:
        created_at = session.execute(
            text(
                "INSERT INTO products.feedback_triage "
                "(id, customer_id, feedback_id, verdict, note, actor_id) "
                "VALUES (:id, :customer_id, :feedback_id, :verdict, :note, "
                ":actor_id) RETURNING created_at"
            ),
            {
                "id": uuid4(),
                "customer_id": feedback_row["customer_id"],
                "feedback_id": feedback_id,
                "verdict": verdict,
                "note": clean_note,
                "actor_id": identity.user_id,
            },
        ).scalar_one()
    except IntegrityError as exc:
        if _is_duplicate_triage(exc):
            raise ConflictError(
                "Feedback task is already triaged",
                message="FEEDBACK_ALREADY_TRIAGED",
            ) from exc
        raise
    audit.record(
        session,
        actor_id=identity.user_id,
        action="product.feedback.triaged",
        object_type="product",
        object_id=delivery_row["product_id"],
        customer_id=feedback_row["customer_id"],
        revision_id=delivery_row["revision_id"],
        payload={
            "feedback_id": str(feedback_id),
            "delivery_id": str(delivery_row["id"]),
            "verdict": verdict,
        },
    )
    return {
        "id": feedback_row["id"],
        "delivery_id": feedback_row["delivery_id"],
        "status": STATUS_TRIAGED,
        "due_at": feedback_row["due_at"],
        "occurred_at": feedback_row["occurred_at"],
        "verdict": verdict,
        "triaged_at": created_at,
        "triaged_by": identity.user_id,
    }
