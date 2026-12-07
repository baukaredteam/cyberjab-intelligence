"""Synchronous outbox drain and manual reconciliation (M3-01 T4/INV-23-4).

`drain_once` is development/test only. It never calls the paid adapter:
a PENDING event whose job is still QUEUED is first moved to
NEEDS_RECONCILIATION (no automatic paid retry). A later drain reconciles that
job from the payload already stored in the outbox, reuses or writes the report
revision through the SECURITY DEFINER helper, and deliberately leaves
`adapter_calls.invoke_count` untouched: reconciliation recovers a commit, it is
not a second invocation.

A QUEUED job with no outbox event (the process died before TX1) is picked up by
an age-based sweep. It has no stored payload, so it is marked for a human and is
not guessed at.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.operations import budget
from app.operations.intake import (
    OUTBOX_EVENT_TYPE,
    SOURCE_KIND,
    set_operator_scope,
)
from app.operations.normalization import NormalizedReport, dedupe_key

logger = logging.getLogger(__name__)

STALE_AFTER_SECONDS = 60
_RECONCILE_COMMIT = text(
    "SELECT operations.commit_report_revision("
    ":source_key, :title, :summary, CAST(:platforms AS text[]), :applicability, "
    "CAST(:sectors AS text[]), CAST(:geography AS text[]), :digest, :source_kind)"
)


@dataclass(frozen=True)
class DrainOutcome:
    """Counters returned by one drain call; no provider detail is exposed."""

    processed: int
    succeeded: int
    failed: int
    skipped: int


def drain_once(
    session: Session,
    *,
    limit: int = 20,
    stale_after_seconds: int = STALE_AFTER_SECONDS,
) -> DrainOutcome:
    """Process at most `limit` events/jobs; safe to repeat."""
    processed = succeeded = failed = skipped = 0
    marked: set[uuid.UUID] = set()

    # 1. PENDING events. A QUEUED job is marked for reconciliation and the
    #    event stays PENDING so the next explicit drain can reconcile it.
    for _ in range(limit):
        result = _drain_one_event(session)
        if result is None:
            break
        processed += 1
        kind, job_id = result
        if kind == "marked":
            marked.add(job_id)
            failed += 1
            break
        if kind == "succeeded":
            succeeded += 1
        elif kind == "failed":
            failed += 1
        else:
            skipped += 1

    # 2. QUEUED jobs that never reached TX1 have no event; age marks them for a
    #    human instead of a silent automatic retry.
    for _ in range(limit):
        stale_id = _mark_one_stale_job(
            session, stale_after_seconds=stale_after_seconds
        )
        if stale_id is None:
            break
        processed += 1
        failed += 1
        marked.add(stale_id)

    # 3. Manual reconciliation for jobs already marked (including _recover rows
    #    whose event is FAILED, so the PENDING-only event pass cannot see them).
    for job_id in _reconciliation_candidates(session, limit=limit, exclude=marked):
        try:
            kind = _reconcile_job(session, job_id)
        except SQLAlchemyError:
            logger.exception("operator reconciliation failed for job %s", job_id)
            processed += 1
            failed += 1
            continue
        processed += 1
        if kind == "succeeded":
            succeeded += 1
        elif kind == "failed":
            failed += 1
        else:
            skipped += 1

    return DrainOutcome(
        processed=processed,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
    )


def _drain_one_event(session: Session) -> tuple[str, uuid.UUID] | None:
    with session.begin():
        set_operator_scope(session)
        event = session.execute(
            text(
                "SELECT e.id, e.job_id, e.payload, j.status AS job_status "
                "FROM operations.outbox_events e "
                "JOIN operations.ingestion_jobs j ON j.id = e.job_id "
                "WHERE e.status = 'PENDING' AND e.available_at <= now() "
                "ORDER BY e.available_at, e.id "
                "FOR UPDATE OF e SKIP LOCKED LIMIT 1"
            )
        ).mappings().one_or_none()
        if event is None:
            return None

        job_id = event["job_id"]
        job_status = str(event["job_status"])
        if job_status in {"SUCCEEDED", "FAILED"}:
            session.execute(
                text(
                    "UPDATE operations.outbox_events "
                    "SET status = 'DONE', attempts = attempts + 1 "
                    "WHERE id = :id AND status = 'PENDING'"
                ),
                {"id": event["id"]},
            )
            return ("skipped", job_id)

        if job_status == "QUEUED":
            session.execute(
                text(
                    "UPDATE operations.ingestion_jobs "
                    "SET status = 'NEEDS_RECONCILIATION', "
                    "error_category = coalesce(error_category, 'AMBIGUOUS_RESULT'), "
                    "finished_at = now() "
                    "WHERE id = :job_id AND status = 'QUEUED'"
                ),
                {"job_id": job_id},
            )
            session.execute(
                text(
                    "UPDATE operations.outbox_events "
                    "SET attempts = attempts + 1, "
                    "last_error_category = 'AMBIGUOUS_RESULT' "
                    "WHERE id = :id"
                ),
                {"id": event["id"]},
            )
            return ("marked", job_id)

        # NEEDS_RECONCILIATION: the only path that may finish the commit.
        category = _reconcile(session, job_id=job_id, payload=event["payload"])
        if category is None:
            return ("succeeded", job_id)
        session.execute(
            text(
                "UPDATE operations.outbox_events "
                "SET status = 'FAILED', attempts = attempts + 1, "
                "last_error_category = :category "
                "WHERE id = :id"
            ),
            {"category": category, "id": event["id"]},
        )
        return ("failed", job_id)


def _mark_one_stale_job(
    session: Session, *, stale_after_seconds: int
) -> uuid.UUID | None:
    with session.begin():
        set_operator_scope(session)
        row = session.execute(
            text(
                "SELECT id FROM operations.ingestion_jobs "
                "WHERE status = 'QUEUED' "
                "AND created_at < now() - (:seconds || ' seconds')::interval "
                "ORDER BY created_at "
                "FOR UPDATE SKIP LOCKED LIMIT 1"
            ),
            {"seconds": stale_after_seconds},
        ).mappings().one_or_none()
        if row is None:
            return None
        job_id = uuid.UUID(str(row["id"]))
        session.execute(
            text(
                "UPDATE operations.ingestion_jobs "
                "SET status = 'NEEDS_RECONCILIATION', "
                "error_category = coalesce(error_category, 'AMBIGUOUS_RESULT'), "
                "finished_at = now() "
                "WHERE id = :job_id AND status = 'QUEUED'"
            ),
            {"job_id": job_id},
        )
        return job_id


def _reconciliation_candidates(
    session: Session, *, limit: int, exclude: set[uuid.UUID]
) -> list[uuid.UUID]:
    with session.begin():
        set_operator_scope(session)
        rows = session.execute(
            text(
                "SELECT id FROM operations.ingestion_jobs "
                "WHERE status = 'NEEDS_RECONCILIATION' "
                "AND NOT (id = ANY(CAST(:exclude AS uuid[]))) "
                "ORDER BY created_at LIMIT :limit"
            ),
            {"exclude": list(exclude), "limit": limit},
        ).scalars()
        return [row for row in rows]


def _reconcile_job(session: Session, job_id: uuid.UUID) -> str:
    with session.begin():
        set_operator_scope(session)
        job = session.execute(
            text(
                "SELECT id FROM operations.ingestion_jobs "
                "WHERE id = :job_id AND status = 'NEEDS_RECONCILIATION' "
                "FOR UPDATE SKIP LOCKED"
            ),
            {"job_id": job_id},
        ).scalar_one_or_none()
        if job is None:
            return "skipped"

        event = session.execute(
            text(
                "SELECT payload FROM operations.outbox_events "
                "WHERE job_id = :job_id ORDER BY available_at DESC LIMIT 1"
            ),
            {"job_id": job_id},
        ).scalar_one_or_none()
        if event is None:
            # No durable payload: never guess and never retry the adapter.
            return "skipped"

        category = _reconcile(session, job_id=job_id, payload=event)
        if category is None:
            return "succeeded"
        session.execute(
            text(
                "UPDATE operations.ingestion_jobs SET error_category = :category "
                "WHERE id = :job_id AND status = 'NEEDS_RECONCILIATION'"
            ),
            {"category": category, "job_id": job_id},
        )
        return "failed"


def _reconcile(
    session: Session, *, job_id: uuid.UUID, payload: object
) -> str | None:
    """Recompute the digest from the stored payload and finish the commit.

    Returns None on success or a safe category string. It never calls the
    adapter and never increments `adapter_calls.invoke_count`.
    """
    try:
        report = NormalizedReport.model_validate(payload)
    except ValidationError:
        return "INVALID_PAYLOAD"
    digest = dedupe_key(report)

    call = session.execute(
        text(
            "SELECT id FROM operations.adapter_calls "
            "WHERE job_id = :job_id AND status = 'RESERVED' "
            "ORDER BY id LIMIT 1"
        ),
        {"job_id": job_id},
    ).scalar_one_or_none()
    if call is None:
        return "AMBIGUOUS_RESULT"

    # The reservation is normally already on the ledger; a recovered job with no
    # charge records a COMMIT so the invariant still holds.
    if not budget.ensure_committed(
        session, job_id=job_id, adapter_call_id=call
    ):
        return "BUDGET_EXHAUSTED"

    revision_id = session.execute(
        _RECONCILE_COMMIT,
        {
            "source_key": report.source_key,
            "title": report.title,
            "summary": report.summary,
            "platforms": report.affected_platforms,
            "applicability": report.applicability,
            "sectors": report.sectors,
            "geography": report.geography,
            "digest": digest,
            "source_kind": SOURCE_KIND,
        },
    ).scalar_one()

    session.execute(
        text(
            "UPDATE operations.adapter_calls "
            "SET status = 'SUCCEEDED', result_revision_id = :revision_id, "
            "dedupe_key = :digest "
            "WHERE id = :call_id AND status = 'RESERVED'"
        ),
        {"revision_id": revision_id, "digest": digest, "call_id": call},
    )
    session.execute(
        text(
            "UPDATE operations.ingestion_jobs "
            "SET status = 'SUCCEEDED', result_revision_id = :revision_id, "
            "dedupe_key = :digest, error_category = NULL, finished_at = now() "
            "WHERE id = :job_id AND status = 'NEEDS_RECONCILIATION'"
        ),
        {"revision_id": revision_id, "digest": digest, "job_id": job_id},
    )
    session.execute(
        text(
            "UPDATE operations.outbox_events "
            "SET status = 'DONE', attempts = attempts + 1, "
            "last_error_category = NULL "
            "WHERE job_id = :job_id AND event_type = :event_type "
            "AND status IN ('PENDING','PROCESSING','FAILED')"
        ),
        {"job_id": job_id, "event_type": OUTBOX_EVENT_TYPE},
    )
    return None
