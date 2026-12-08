"""Two-phase operator intake: durable reservation, adapter, audited commit.

TX0 commits the durable job intent, a RESERVED adapter-call row and one budget
unit *before* the paid provider is touched. The deterministic adapter result is
then parsed and its digest fills the job, the call and the outbox payload. TX2
calls the single SECURITY DEFINER write path, finalizes the ledger/outbox and
appends the `MOCK_INGESTION_COMMIT` audit row in the same transaction. The
recorded invocation is therefore committed at most once per digest, even under
parallel repeats, and a parallel request can never spend past the budget limit.

An explicit adapter refusal (unavailable or invalid payload) appends
`REVERSAL -1` and leaves a FAILED durable job, so the paid attempt is visible
without an automatic retry. A failure between TX1 and TX2 keeps the reservation
and marks the job NEEDS_RECONCILIATION; only the drain/reconciliation path may
resolve it (INV-23-4).

Every transaction sets `app.operator` with `SET LOCAL` (transaction-local); a
pooled connection never carries the flag into the next request.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import cast

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from app.core.logging import get_correlation_id
from app.integrations.intelligence_port.port import (
    AdapterUnavailableError,
    PrivateIntelligencePort,
    TerminalProviderError,
)
from app.operations import budget
from app.operations.errors import NO_TERMINAL_ERROR, OPERATOR_CATEGORY
from app.operations.normalization import (
    SOURCE_KEY_PREFIX,
    NormalizationError,
    NormalizedReport,
    dedupe_key,
    normalize,
    normalized_payload,
    operator_source_key,
)

logger = logging.getLogger(__name__)

ADAPTER_KEY = "mock-v1"
OUTBOX_EVENT_TYPE = "INGESTION_COMMIT"
AUDIT_ACTION = "MOCK_INGESTION_COMMIT"
RETRY_AUDIT_ACTION = "OPERATOR_INGESTION_RETRY"
DEFER_AUDIT_ACTION = "OPERATOR_INGESTION_DEFERRED"
SOURCE_KIND = "synthetic-advisory"
RETRYABLE_CATEGORIES = frozenset(
    {
        "BUDGET_EXHAUSTED",
        "ADAPTER_UNAVAILABLE",
        "INVALID_PAYLOAD",
        "CONFIGURATION_ERROR",
    }
)

# A parallel repeat may arrive while the winner is between TX0 and TX2. It waits
# on durable state only (no provider retry) for a bounded time. The 5-second
# polling window is a known T4 limitation (Reviewer P2-2, waived to T5).
WAIT_ATTEMPTS = 200
WAIT_POLL_SECONDS = 0.025

_JOB_SELECT = text(
    "SELECT id, status, result_revision_id, error_category "
    "FROM operations.ingestion_jobs WHERE id = :id"
)

_JOB_BY_SOURCE = text(
    "SELECT id, status, result_revision_id, error_category "
    "FROM operations.ingestion_jobs WHERE idempotency_key = :key"
)

_COMMIT_SQL = text(
    "SELECT operations.commit_report_revision("
    ":source_key, :title, :summary, CAST(:platforms AS text[]), :applicability, "
    "CAST(:sectors AS text[]), CAST(:geography AS text[]), :digest, :source_kind)"
)


@dataclass(frozen=True)
class IngestionView:
    """Transport-neutral job state; the HTTP DTO is built in the interface."""

    job_id: uuid.UUID
    status: str
    result_revision_id: uuid.UUID | None
    error_category: str | None


@dataclass(frozen=True)
class _Reservation:
    won: bool
    job_id: uuid.UUID
    call_id: uuid.UUID | None
    budget_reservation_id: uuid.UUID | None


def set_operator_scope(session: Session) -> None:
    """Set `app.operator` for the current transaction only."""
    if not session.in_transaction():
        raise RuntimeError("app.operator may only be set inside a transaction")
    session.execute(text("SELECT set_config('app.operator', 'true', true)"))


def submit(
    session: Session,
    *,
    identity: Identity,
    document_key: str,
    port: PrivateIntelligencePort,
) -> IngestionView:
    """Accept one document key and return the durable job state."""
    # A repeat is answered from durable state without touching the adapter at
    # all, including a failed/reconciliation job (no automatic retry).
    source_key = operator_source_key(document_key)
    existing = _find_job(session, source_key)
    if existing is not None:
        if existing.status == "QUEUED":
            return _await_terminal_state(session, existing.job_id)
        return existing

    reservation = _open(session, source_key=source_key)
    if not reservation.won:
        return _await_terminal_state(session, reservation.job_id)
    if reservation.budget_reservation_id is None:
        return load_job(session, reservation.job_id)
    return _run(
        session,
        identity=identity,
        reservation=reservation,
        document_key=document_key,
        port=port,
    )


def retry(
    session: Session,
    *,
    identity: Identity,
    job_id: uuid.UUID,
    port: PrivateIntelligencePort,
) -> IngestionView:
    """Operator-triggered retry of one terminally FAILED job.

    The idempotency key is kept, so this is the only way to unlock a document
    key after a safe failure. A new RESERVED call and a new budget reservation
    are created in their own transaction; the old FAILED call stays as history.
    `NEEDS_RECONCILIATION` is never retried here: the drain path owns it.
    """
    reservation, source_key = _reopen_failed(
        session, identity=identity, job_id=job_id
    )
    if reservation.budget_reservation_id is None:
        return load_job(session, job_id)
    document_key = _document_key(source_key)
    return _run(
        session,
        identity=identity,
        reservation=reservation,
        document_key=document_key,
        port=port,
    )


def _run(
    session: Session,
    *,
    identity: Identity,
    reservation: _Reservation,
    document_key: str,
    port: PrivateIntelligencePort,
) -> IngestionView:
    """Shared paid tail: fetch, normalize, attach and finalize."""
    try:
        raw = port.fetch(document_key)
    except TerminalProviderError as exc:
        # A quota/entitlement refusal cannot be retried or swapped for another
        # tool; hold the job until the provider's Toronto window opens.
        logger.warning("operator adapter terminal refusal: %s", exc.code)
        return _defer(
            session,
            identity=identity,
            reservation=reservation,
            terminal_error=exc.code,
        )
    except AdapterUnavailableError as exc:
        logger.warning("operator adapter unavailable: %s", exc)
        _fail_job(session, reservation, "ADAPTER_UNAVAILABLE")
        raise ServiceUnavailableError("The intelligence adapter is unavailable") from exc

    try:
        normalized = normalize(raw, document_key=document_key)
    except NormalizationError as exc:
        logger.warning("operator document %s rejected: %s", document_key, exc)
        _fail_job(session, reservation, "INVALID_PAYLOAD")
        raise ValidationError("The document is not a valid intelligence report") from exc

    digest = dedupe_key(normalized)
    try:
        _attach_payload(session, reservation, normalized, digest)
    except SQLAlchemyError as exc:
        logger.warning(
            "operator artifact write failed for job %s", reservation.job_id, exc_info=True
        )
        return _recover(
            session, job_id=reservation.job_id, category=_failure_category(exc)
        )

    return _finalize(
        session,
        identity=identity,
        reservation=reservation,
        normalized=normalized,
        digest=digest,
        document_key=document_key,
    )


def _document_key(source_key: str) -> str:
    if not source_key.startswith(SOURCE_KEY_PREFIX):
        raise ConflictError("The job has no operator document key")
    return source_key[len(SOURCE_KEY_PREFIX) :]


def load_job(session: Session, job_id: uuid.UUID) -> IngestionView:
    """Read one job under the operator GUC; unknown ids are a 404."""
    with session.begin():
        set_operator_scope(session)
        row = session.execute(_JOB_SELECT, {"id": job_id}).mappings().one_or_none()
    if row is None:
        raise NotFoundError("No such ingestion job")
    return _view(row)


def _find_job(session: Session, source_key: str) -> IngestionView | None:
    """Look up the durable job before doing any adapter work."""
    with session.begin():
        set_operator_scope(session)
        row = session.execute(_JOB_BY_SOURCE, {"key": source_key}).mappings().one_or_none()
    return None if row is None else _view(row)


def _provisional_digest(source_key: str, nonce: str | None = None) -> str:
    """A per-attempt placeholder until the fetched document supplies the digest."""
    suffix = f":{nonce}" if nonce else ""
    return hashlib.sha256(f"pending:{source_key}{suffix}".encode()).hexdigest()


def _reopen_failed(
    session: Session,
    *,
    identity: Identity,
    job_id: uuid.UUID,
) -> tuple[_Reservation, str]:
    """TX: turn one retryable FAILED job back into a fresh paid attempt."""
    call_id = uuid.uuid4()
    with session.begin():
        set_operator_scope(session)
        row = session.execute(
            text(
                "SELECT idempotency_key, status, error_category, "
                "coalesce(deferred_until > now(), false) AS deferred_active "
                "FROM operations.ingestion_jobs WHERE id = :job_id FOR UPDATE"
            ),
            {"job_id": job_id},
        ).mappings().one_or_none()
        if row is None:
            raise NotFoundError("No such ingestion job")
        status = str(row["status"])
        category = str(row["error_category"] or "")
        if status != "FAILED" or category not in RETRYABLE_CATEGORIES:
            raise ConflictError("The job is not retryable")
        if row["deferred_active"]:
            raise ConflictError(
                "The job is deferred until its provider reset window"
            )
        source_key = str(row["idempotency_key"])
        if not source_key.startswith(SOURCE_KEY_PREFIX):
            raise ConflictError("The job has no operator document key")

        provisional = _provisional_digest(source_key, nonce=str(uuid.uuid4()))
        session.execute(
            text(
                "UPDATE operations.ingestion_jobs "
                "SET status = 'QUEUED', error_category = NULL, "
                "result_revision_id = NULL, finished_at = NULL, "
                "deferred_until = NULL, dedupe_key = :dedupe "
                "WHERE id = :job_id AND status = 'FAILED'"
            ),
            {"dedupe": provisional, "job_id": job_id},
        )
        session.execute(
            text(
                "INSERT INTO operations.adapter_calls "
                "(id, adapter_key, dedupe_key, job_id, status, invoke_count) "
                "VALUES (:id, :adapter, :dedupe, :job_id, 'RESERVED', 0)"
            ),
            {
                "id": call_id,
                "adapter": ADAPTER_KEY,
                "dedupe": provisional,
                "job_id": job_id,
            },
        )
        reservation_id = budget.reserve(
            session, job_id=job_id, adapter_call_id=call_id
        )
        if reservation_id is None:
            session.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'FAILED', error_category = 'BUDGET_EXHAUSTED', "
                    "finished_at = now() "
                    "WHERE id = :job_id AND status = 'QUEUED'"
                ),
                {"job_id": job_id},
            )
            session.execute(
                text(
                    "UPDATE operations.adapter_calls SET status = 'FAILED' "
                    "WHERE id = :call_id AND status = 'RESERVED'"
                ),
                {"call_id": call_id},
            )
        record_operator_audit(
            session,
            identity=identity,
            action=RETRY_AUDIT_ACTION,
            job_id=job_id,
            revision_id=None,
            payload={
                "source_key": source_key,
                "previous_error_category": category,
                "adapter_key": ADAPTER_KEY,
                "outcome": "QUEUED"
                if reservation_id is not None
                else "BUDGET_EXHAUSTED",
            },
        )
        return (
            _Reservation(
                won=True,
                job_id=job_id,
                call_id=call_id,
                budget_reservation_id=reservation_id,
            ),
            source_key,
        )


def record_operator_audit(
    session: Session,
    *,
    identity: Identity,
    action: str,
    job_id: uuid.UUID,
    revision_id: uuid.UUID | None,
    payload: dict[str, object],
) -> None:
    """The single operator audit writer; callers own the transaction."""
    session.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, revision_id, "
            "customer_id, attempted_customer_id, correlation_id, payload) "
            "VALUES (:id, :actor_id, :action, 'ingestion_job', :object_id, "
            ":revision_id, NULL, NULL, :correlation_id, "
            "CAST(:payload AS jsonb))"
        ),
        {
            "id": uuid.uuid4(),
            "actor_id": identity.user_id,
            "action": action,
            "object_id": job_id,
            "revision_id": revision_id,
            "correlation_id": get_correlation_id() or "-",
            "payload": json.dumps(
                payload, ensure_ascii=False, sort_keys=True
            ),
        },
    )


def _open(
    session: Session,
    *,
    source_key: str,
) -> _Reservation:
    """TX0: durable job + adapter ledger + budget reservation, before the fetch."""
    job_id = uuid.uuid4()
    call_id = uuid.uuid4()
    provisional = _provisional_digest(source_key)
    with session.begin():
        set_operator_scope(session)
        inserted = session.execute(
            text(
                "INSERT INTO operations.ingestion_jobs "
                "(id, idempotency_key, dedupe_key, status) "
                "VALUES (:id, :key, :dedupe, 'QUEUED') "
                "ON CONFLICT (idempotency_key) DO NOTHING "
                "RETURNING id"
            ),
            {"id": job_id, "key": source_key, "dedupe": provisional},
        ).scalar_one_or_none()
        if inserted is None:
            existing = session.execute(
                text(
                    "SELECT id FROM operations.ingestion_jobs "
                    "WHERE idempotency_key = :key"
                ),
                {"key": source_key},
            ).scalar_one()
            return _Reservation(
                won=False,
                job_id=cast(uuid.UUID, existing),
                call_id=None,
                budget_reservation_id=None,
            )

        session.execute(
            text(
                "INSERT INTO operations.adapter_calls "
                "(id, adapter_key, dedupe_key, job_id, status, invoke_count) "
                "VALUES (:id, :adapter, :dedupe, :job_id, 'RESERVED', 0)"
            ),
            {
                "id": call_id,
                "adapter": ADAPTER_KEY,
                "dedupe": provisional,
                "job_id": job_id,
            },
        )
        reservation_id = budget.reserve(
            session, job_id=job_id, adapter_call_id=call_id
        )
        if reservation_id is None:
            session.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'FAILED', error_category = 'BUDGET_EXHAUSTED', "
                    "finished_at = now() "
                    "WHERE id = :job_id AND status = 'QUEUED'"
                ),
                {"job_id": job_id},
            )
            session.execute(
                text(
                    "UPDATE operations.adapter_calls SET status = 'FAILED' "
                    "WHERE id = :call_id AND status = 'RESERVED'"
                ),
                {"call_id": call_id},
            )
        return _Reservation(
            won=True,
            job_id=job_id,
            call_id=call_id,
            budget_reservation_id=reservation_id,
        )


def _attach_payload(
    session: Session,
    reservation: _Reservation,
    normalized: NormalizedReport,
    digest: str,
) -> None:
    """TX1: fill the real digest and commit the outbox intent before TX2."""
    assert reservation.call_id is not None
    with session.begin():
        set_operator_scope(session)
        session.execute(
            text(
                "UPDATE operations.ingestion_jobs SET dedupe_key = :digest "
                "WHERE id = :job_id AND status = 'QUEUED'"
            ),
            {"digest": digest, "job_id": reservation.job_id},
        )
        session.execute(
            text(
                "UPDATE operations.adapter_calls SET dedupe_key = :digest "
                "WHERE id = :call_id"
            ),
            {"digest": digest, "call_id": reservation.call_id},
        )
        session.execute(
            text(
                "INSERT INTO operations.outbox_events "
                "(id, job_id, event_type, dedupe_key, payload, status, attempts) "
                "VALUES (:id, :job_id, :event_type, :dedupe, "
                "CAST(:payload AS jsonb), 'PENDING', 0) "
                "ON CONFLICT (job_id, event_type, dedupe_key) DO UPDATE "
                "SET payload = EXCLUDED.payload, status = 'PENDING', "
                "attempts = 0, last_error_category = NULL, available_at = now()"
            ),
            {
                "id": uuid.uuid4(),
                "job_id": reservation.job_id,
                "event_type": OUTBOX_EVENT_TYPE,
                "dedupe": digest,
                "payload": json.dumps(
                    normalized_payload(normalized),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            },
        )


def _fail_job(
    session: Session,
    reservation: _Reservation,
    category: str,
    *,
    terminal_error: str = NO_TERMINAL_ERROR,
) -> None:
    """Close a refused paid attempt and reverse its reservation, never retrying.

    The reversal keeps the precise terminal code when one is known; the job
    keeps only the coarse operator category.
    """
    assert reservation.call_id is not None
    try:
        with session.begin():
            set_operator_scope(session)
            session.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'FAILED', error_category = :category, "
                    "finished_at = now() "
                    "WHERE id = :job_id AND status = 'QUEUED'"
                ),
                {"category": category, "job_id": reservation.job_id},
            )
            session.execute(
                text(
                    "UPDATE operations.adapter_calls SET status = 'FAILED' "
                    "WHERE id = :call_id AND status = 'RESERVED'"
                ),
                {"call_id": reservation.call_id},
            )
            if reservation.budget_reservation_id is not None:
                budget.release(
                    session,
                    reservation_id=reservation.budget_reservation_id,
                    terminal_error=terminal_error,
                )
    except (SQLAlchemyError, RuntimeError):
        # The original refusal is still the truthful answer; a stale QUEUED job
        # is picked up by the drain stale sweep instead.
        logger.exception(
            "operator refusal cleanup failed for job %s", reservation.job_id
        )


def _defer(
    session: Session,
    *,
    identity: Identity,
    reservation: _Reservation,
    terminal_error: str,
) -> IngestionView:
    """Close a terminal refusal into the next provider reset window.

    The job stays `FAILED` with `BUDGET_EXHAUSTED` (the frozen operator DTO has
    no fifth status), `deferred_until` holds the Toronto midnight, and the
    reversal ledger row carries the precise terminal code. No new reservation
    is taken and no automatic retry is scheduled.

    A job that is no longer QUEUED lost a race with another attempt; the paid
    attempt is still cancelled, so its reservation is returned through the
    FAIL path instead of staying charged.
    """
    assert reservation.call_id is not None
    outcome: budget.DeferralOutcome | None = None
    try:
        with session.begin():
            set_operator_scope(session)
            outcome = budget.defer_terminal(
                session,
                job_id=reservation.job_id,
                adapter_call_id=reservation.call_id,
                budget_reservation_id=reservation.budget_reservation_id,
                terminal_error=terminal_error,
            )
            if outcome is not None:
                record_operator_audit(
                    session,
                    identity=identity,
                    action=DEFER_AUDIT_ACTION,
                    job_id=reservation.job_id,
                    revision_id=None,
                    payload={
                        "terminal_error": terminal_error,
                        "adapter_key": ADAPTER_KEY,
                        "outcome": "DEFERRED",
                    },
                )
    except (SQLAlchemyError, RuntimeError):
        logger.exception("operator deferral failed for job %s", reservation.job_id)
        _fail_job(
            session,
            reservation,
            OPERATOR_CATEGORY,
            terminal_error=terminal_error,
        )
        raise ServiceUnavailableError("Ingestion deferral failed") from None
    if outcome is None:
        logger.warning("operator deferral raced for job %s", reservation.job_id)
        _fail_job(
            session,
            reservation,
            OPERATOR_CATEGORY,
            terminal_error=terminal_error,
        )
        raise ServiceUnavailableError("Ingestion deferral failed")
    return load_job(session, reservation.job_id)


def _finalize(
    session: Session,
    *,
    identity: Identity,
    reservation: _Reservation,
    normalized: NormalizedReport,
    digest: str,
    document_key: str,
) -> IngestionView:
    """TX2: helper write, ledger, job, outbox and audit in one transaction."""
    assert reservation.call_id is not None
    try:
        with session.begin():
            set_operator_scope(session)
            revision_id = cast(
                uuid.UUID,
                session.execute(
                    _COMMIT_SQL,
                    {
                        "source_key": normalized.source_key,
                        "title": normalized.title,
                        "summary": normalized.summary,
                        "platforms": normalized.affected_platforms,
                        "applicability": normalized.applicability,
                        "sectors": normalized.sectors,
                        "geography": normalized.geography,
                        "digest": digest,
                        "source_kind": SOURCE_KIND,
                    },
                ).scalar_one(),
            )
            session.execute(
                text(
                    "UPDATE operations.adapter_calls "
                    "SET status = 'SUCCEEDED', result_revision_id = :revision_id, "
                    "invoke_count = invoke_count + 1, dedupe_key = :digest "
                    "WHERE job_id = :job_id AND id = :call_id "
                    "AND status = 'RESERVED'"
                ),
                {
                    "revision_id": revision_id,
                    "digest": digest,
                    "job_id": reservation.job_id,
                    "call_id": reservation.call_id,
                },
            )
            session.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'SUCCEEDED', result_revision_id = :revision_id, "
                    "dedupe_key = :digest, finished_at = now() "
                    "WHERE id = :job_id AND status = 'QUEUED'"
                ),
                {
                    "revision_id": revision_id,
                    "digest": digest,
                    "job_id": reservation.job_id,
                },
            )
            session.execute(
                text(
                    "UPDATE operations.outbox_events "
                    "SET status = 'DONE', attempts = attempts + 1 "
                    "WHERE job_id = :job_id AND event_type = :event_type"
                ),
                {"job_id": reservation.job_id, "event_type": OUTBOX_EVENT_TYPE},
            )
            record_operator_audit(
                session,
                identity=identity,
                action=AUDIT_ACTION,
                job_id=reservation.job_id,
                revision_id=revision_id,
                payload={
                    "source_key": normalized.source_key,
                    "dedupe_key": digest,
                    "document_key": document_key,
                    "adapter_key": ADAPTER_KEY,
                },
            )
    except SQLAlchemyError as exc:
        logger.warning(
            "operator finalization failed for job %s",
            reservation.job_id,
            exc_info=True,
        )
        return _recover(
            session, job_id=reservation.job_id, category=_failure_category(exc)
        )

    return IngestionView(
        job_id=reservation.job_id,
        status="SUCCEEDED",
        result_revision_id=revision_id,
        error_category=None,
    )


def _recover(session: Session, *, job_id: uuid.UUID, category: str) -> IngestionView:
    """Leave a reserved call for reconciliation; never retry the adapter."""
    totals: tuple[int, int] | None = None
    try:
        with session.begin():
            set_operator_scope(session)
            session.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'NEEDS_RECONCILIATION', error_category = :category, "
                    "finished_at = now() "
                    "WHERE id = :job_id AND status = 'QUEUED'"
                ),
                {"category": category, "job_id": job_id},
            )
            session.execute(
                text(
                    "UPDATE operations.outbox_events "
                    "SET status = 'FAILED', last_error_category = :category "
                    "WHERE job_id = :job_id AND status IN ('PENDING','PROCESSING')"
                ),
                {"category": category, "job_id": job_id},
            )
            totals = budget.safe_totals(session)
    except SQLAlchemyError:
        logger.exception("operator recovery failed for job %s", job_id)
        raise ServiceUnavailableError("Ingestion finalization failed") from None
    logger.info(
        "operator job %s needs reconciliation (%s); budget totals %s",
        job_id,
        category,
        totals,
    )
    return load_job(session, job_id)


def _await_terminal_state(session: Session, job_id: uuid.UUID) -> IngestionView:
    """Return the winner's job; wait on durable state, never on the provider."""
    view = load_job(session, job_id)
    for _ in range(WAIT_ATTEMPTS):
        if view.status != "QUEUED":
            return view
        time.sleep(WAIT_POLL_SECONDS)
        view = load_job(session, job_id)
    return view


def _failure_category(exc: SQLAlchemyError) -> str:
    """Map a database failure onto the closed operator category set.

    Configuration errors (missing/revoked helper, missing schema/table/column)
    are not an ambiguous provider result: they need an operator fix and are kept
    distinct so they cannot be mistaken for a retryable paid outcome (P2-5).
    """
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if isinstance(sqlstate, str) and sqlstate.startswith("22"):
        return "INVALID_PAYLOAD"
    if sqlstate in {"42501", "42704", "42883", "3F000", "42P01", "42703"}:
        return "CONFIGURATION_ERROR"
    return "AMBIGUOUS_RESULT"


def _view(row: RowMapping) -> IngestionView:
    return IngestionView(
        job_id=cast(uuid.UUID, row["id"]),
        status=str(row["status"]),
        result_revision_id=cast(uuid.UUID | None, row["result_revision_id"]),
        error_category=cast(str | None, row["error_category"]),
    )
