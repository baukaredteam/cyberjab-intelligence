"""Two-phase operator intake: durable reservation, adapter, audited commit.

The deterministic adapter result is parsed first only because the content digest
is the reservation key. TX1 then reserves one `adapter_calls` row, one durable
job and one outbox event and commits before anything from the provider result is
written (INV-23-4). TX2 calls the single SECURITY DEFINER write path, finalizes
the ledger/outbox and appends the `MOCK_INGESTION_COMMIT` audit row in the same
transaction. The recorded invocation is therefore committed at most once per
digest, even under parallel repeats.

Every transaction sets `app.operator` with `SET LOCAL` (transaction-local); a
pooled connection never carries the flag into the next request. A repeat of the
same document key never records another invocation: it returns the durable job,
waiting briefly while the winning request finalizes. A reserved call is never
retried automatically.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError, ServiceUnavailableError, ValidationError
from app.core.logging import get_correlation_id
from app.integrations.intelligence_port.port import (
    AdapterUnavailableError,
    PrivateIntelligencePort,
)
from app.operations.normalization import (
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
SOURCE_KIND = "synthetic-advisory"

# A parallel repeat may arrive while the winner is between TX1 and TX2. It waits
# on durable state only (no provider retry) for a bounded time.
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
    existing = _find_job(session, operator_source_key(document_key))
    if existing is not None:
        if existing.status == "QUEUED":
            return _await_terminal_state(session, existing.job_id)
        return existing

    try:
        raw = port.fetch(document_key)
    except AdapterUnavailableError as exc:
        logger.warning("operator adapter unavailable: %s", exc)
        raise ServiceUnavailableError("The intelligence adapter is unavailable") from exc

    try:
        normalized = normalize(raw, document_key=document_key)
    except NormalizationError as exc:
        logger.warning("operator document %s rejected: %s", document_key, exc)
        raise ValidationError("The document is not a valid intelligence report") from exc

    digest = dedupe_key(normalized)
    reservation = _reserve(
        session,
        source_key=normalized.source_key,
        dedupe=digest,
        payload=normalized_payload(normalized),
    )
    if reservation.won:
        return _finalize(
            session,
            identity=identity,
            reservation=reservation,
            normalized=normalized,
            digest=digest,
            document_key=document_key,
        )
    return _await_terminal_state(session, reservation.job_id)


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


def _reserve(
    session: Session,
    *,
    source_key: str,
    dedupe: str,
    payload: dict[str, Any],
) -> _Reservation:
    """TX1: job + adapter ledger + outbox intent, committed before the write."""
    job_id = uuid.uuid4()
    call_id = uuid.uuid4()
    event_id = uuid.uuid4()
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
            {"id": job_id, "key": source_key, "dedupe": dedupe},
        ).scalar_one_or_none()
        if inserted is None:
            existing = session.execute(
                text(
                    "SELECT id FROM operations.ingestion_jobs "
                    "WHERE idempotency_key = :key"
                ),
                {"key": source_key},
            ).scalar_one()
            return _Reservation(won=False, job_id=cast(uuid.UUID, existing))

        session.execute(
            text(
                "INSERT INTO operations.adapter_calls "
                "(id, adapter_key, dedupe_key, job_id, status, invoke_count) "
                "VALUES (:id, :adapter, :dedupe, :job_id, 'RESERVED', 0)"
            ),
            {
                "id": call_id,
                "adapter": ADAPTER_KEY,
                "dedupe": dedupe,
                "job_id": job_id,
            },
        )
        session.execute(
            text(
                "INSERT INTO operations.outbox_events "
                "(id, job_id, event_type, dedupe_key, payload, status, attempts) "
                "VALUES (:id, :job_id, :event_type, :dedupe, "
                "CAST(:payload AS jsonb), 'PENDING', 0)"
            ),
            {
                "id": event_id,
                "job_id": job_id,
                "event_type": OUTBOX_EVENT_TYPE,
                "dedupe": dedupe,
                "payload": json.dumps(payload, ensure_ascii=False, sort_keys=True),
            },
        )
        return _Reservation(won=True, job_id=job_id)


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
                    "invoke_count = invoke_count + 1 "
                    "WHERE job_id = :job_id AND status = 'RESERVED'"
                ),
                {"revision_id": revision_id, "job_id": reservation.job_id},
            )
            session.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'SUCCEEDED', result_revision_id = :revision_id, "
                    "finished_at = now() "
                    "WHERE id = :job_id AND status = 'QUEUED'"
                ),
                {"revision_id": revision_id, "job_id": reservation.job_id},
            )
            session.execute(
                text(
                    "UPDATE operations.outbox_events "
                    "SET status = 'DONE', attempts = attempts + 1 "
                    "WHERE job_id = :job_id AND event_type = :event_type"
                ),
                {"job_id": reservation.job_id, "event_type": OUTBOX_EVENT_TYPE},
            )
            # Operator audit rows are not customer-scoped. A plain INSERT (no
            # RETURNING) passes the INSERT check; RETURNING would additionally
            # require the scoped SELECT policy and fail for customer_id NULL.
            # Same pattern as audit.service.record_denial.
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
                    "action": AUDIT_ACTION,
                    "object_id": reservation.job_id,
                    "revision_id": revision_id,
                    "correlation_id": get_correlation_id() or "-",
                    "payload": json.dumps(
                        {
                            "source_key": normalized.source_key,
                            "dedupe_key": digest,
                            "document_key": document_key,
                            "adapter_key": ADAPTER_KEY,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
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
    except SQLAlchemyError:
        logger.exception("operator recovery failed for job %s", job_id)
        raise ServiceUnavailableError("Ingestion finalization failed") from None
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
    """Map a database failure onto the closed operator category set."""
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    if isinstance(sqlstate, str) and sqlstate.startswith("22"):
        return "INVALID_PAYLOAD"
    return "AMBIGUOUS_RESULT"


def _view(row: RowMapping) -> IngestionView:
    return IngestionView(
        job_id=cast(uuid.UUID, row["id"]),
        status=str(row["status"]),
        result_revision_id=cast(uuid.UUID | None, row["result_revision_id"]),
        error_category=cast(str | None, row["error_category"]),
    )
