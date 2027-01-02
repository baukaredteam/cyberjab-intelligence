"""M15-SVC-01 durable state: cursor, sync run, credit ledger and per-client queue.

Two implementations share one ``SyncStore`` protocol. ``InMemorySyncStore`` is
the pure-test double. ``SqlSyncStore`` writes the ``0050`` tables: the global,
customer-free cursor/run/ledger rows go straight in, and the tenant-scoped
fan-out rows are written after the session's ``app.customer_ids`` is set to the
client, so row-level security can only ever accept the client's own row.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.threadlinqs_feed_port.credits import CreditAuditEvent
from app.modules.feed_sync.contracts import ClientFanout, SyncRun

_LEDGER_COLUMNS = (
    "id, sync_run_id, day_window, status, cost, spent, remaining, reason, created_at"
)


@runtime_checkable
class SyncStore(Protocol):
    def load_cursor(self) -> Mapping[str, str]: ...

    def save_cursor(self, state: Mapping[str, str]) -> None: ...

    def record_run(self, run: SyncRun) -> None: ...

    def record_ledger(
        self, run_id: uuid.UUID, events: Sequence[CreditAuditEvent]
    ) -> None: ...

    def record_fanouts(
        self, run_id: uuid.UUID, fanouts: Sequence[ClientFanout]
    ) -> None: ...


class InMemorySyncStore:
    """A process-local store for pure tests; never persists anything."""

    def __init__(self, cursor: Mapping[str, str] | None = None) -> None:
        self._cursor: dict[str, str] = dict(cursor or {})
        self.runs: list[SyncRun] = []
        self.ledger: list[tuple[uuid.UUID, CreditAuditEvent]] = []
        self.fanouts: list[tuple[uuid.UUID, ClientFanout]] = []

    def load_cursor(self) -> Mapping[str, str]:
        return dict(self._cursor)

    def save_cursor(self, state: Mapping[str, str]) -> None:
        self._cursor = dict(state)

    def record_run(self, run: SyncRun) -> None:
        self.runs.append(run)

    def record_ledger(
        self, run_id: uuid.UUID, events: Sequence[CreditAuditEvent]
    ) -> None:
        self.ledger.extend((run_id, event) for event in events)

    def record_fanouts(
        self, run_id: uuid.UUID, fanouts: Sequence[ClientFanout]
    ) -> None:
        self.fanouts.extend((run_id, fanout) for fanout in fanouts)


class SqlSyncStore:
    """The ``0050``-backed store used by the scheduled worker."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load_cursor(self) -> Mapping[str, str]:
        rows = self._session.execute(
            text(
                "SELECT DISTINCT ON (external_id) external_id, payload_digest "
                "FROM multiagent.authorized_sync_cursor() "
                "ORDER BY external_id, seen_at DESC, id DESC"
            )
        ).all()
        return {str(row[0]): str(row[1]) for row in rows}

    def save_cursor(self, state: Mapping[str, str]) -> None:
        # Append-only: a changed or reverted digest appends a fresh row, and the
        # newest row by ``seen_at`` is the cursor, so a revert never collides.
        known = self.load_cursor()
        for external_id in sorted(state):
            digest = state[external_id]
            if known.get(external_id) == digest:
                continue
            self._session.execute(
                text(
                    "INSERT INTO multiagent.sync_cursor "
                    "(external_id, payload_digest) VALUES (:external_id, :digest)"
                ),
                {"external_id": external_id, "digest": digest},
            )

    def record_run(self, run: SyncRun) -> None:
        self._session.execute(
            text(
                "INSERT INTO multiagent.sync_runs ("
                "id, started_at, cursor_before, cursor_after, threats_fetched, "
                "credits_spent, status, reason_code) VALUES ("
                ":id, :started_at, :cursor_before, :cursor_after, :threats_fetched, "
                ":credits_spent, :status, :reason_code)"
            ),
            {
                "id": run.id,
                "started_at": run.startedAt,
                "cursor_before": run.cursorBefore,
                "cursor_after": run.cursorAfter,
                "threats_fetched": run.threatsFetched,
                "credits_spent": run.creditsSpent,
                "status": run.status,
                "reason_code": run.reasonCode,
            },
        )

    def record_ledger(
        self, run_id: uuid.UUID, events: Sequence[CreditAuditEvent]
    ) -> None:
        for event in events:
            self._session.execute(
                text(
                    f"INSERT INTO multiagent.sync_credit_ledger ({_LEDGER_COLUMNS}) "
                    "VALUES (:id, :run_id, :day_window, :status, :cost, :spent, "
                    ":remaining, :reason, :created_at)"
                ),
                {
                    "id": uuid.uuid4(),
                    "run_id": run_id,
                    "day_window": event.day_window,
                    "status": event.status,
                    "cost": event.cost,
                    "spent": event.spent,
                    "remaining": event.remaining,
                    "reason": event.reason[:128],
                    "created_at": event.at,
                },
            )

    def record_fanouts(
        self, run_id: uuid.UUID, fanouts: Sequence[ClientFanout]
    ) -> None:
        for fanout in fanouts:
            self._session.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(fanout.customerId)},
            )
            self._session.execute(
                text(
                    "INSERT INTO multiagent.sync_client_fanouts ("
                    "id, customer_id, sync_run_id, report_revision_id, "
                    "inventory_revision_id, artifact_id, queue_ref, "
                    "hypothesis_status, reason_codes, score) VALUES ("
                    ":id, :customer_id, :run_id, :report_revision_id, "
                    ":inventory_revision_id, :artifact_id, :queue_ref, "
                    ":status, :reason_codes, :score)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer_id": fanout.customerId,
                    "run_id": run_id,
                    "report_revision_id": fanout.reportRevisionId,
                    "inventory_revision_id": fanout.inventoryRevisionId,
                    "artifact_id": fanout.artifactId,
                    "queue_ref": fanout.queueRef,
                    "status": fanout.verdict,
                    "reason_codes": list(fanout.reasonCodes),
                    "score": fanout.score,
                },
            )


def store_metadata() -> Mapping[str, Any]:
    return {"kind": "feed_sync", "schema": "multiagent", "revision": "0050"}


__all__ = [
    "InMemorySyncStore",
    "SqlSyncStore",
    "SyncStore",
    "store_metadata",
]
