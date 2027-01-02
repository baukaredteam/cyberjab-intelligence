"""M15-SVC-01 scheduled sync worker: discovery -> global cache -> H1 fan-out.

One run does exactly this, in order:

1. the kill-switch is checked first, before any secret or transport, and a
   tripped switch returns a ``STOPPED`` run with zero network;
2. the free discovery feed is read (no credit);
3. the cursor yields the new/updated delta (a repeat run with no new data buys
   nothing and creates no duplicate);
4. every delta threat is bought at most once through the shared, customer-free
   global cache, each paid call wrapped by the M15-02a credit guard (account
   check, daily budget, reserve, bounded backoff) and stopping fail-closed on
   ``api_cap_reached``/``rate_limited``/``credits_required``/``budget_stop``;
5. for every client in the job context -- never from a feed field -- a
   deterministic, LLM-free hypothesis is produced from the one cached copy and
   queued to H1;
6. the run, the cursor, the credit ledger and the per-client fan-out are
   persisted and audited.

An unexpected exception (discovery/feed, fan-out or persistence) is caught and
recorded as a ``FAILED`` run with its credit audit, so a failure is never
persisted without an audit row.

The worker opens no socket itself: the discovery reader and the paid fetcher are
injected, so every path is testable under ``socket_guard()``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from app.integrations.threadlinqs_feed_port.credits import (
    THREAT_CREDIT_COST,
    CreditAuditEvent,
    CreditGuard,
    CreditStatus,
)
from app.integrations.threadlinqs_feed_port.feed_discovery import (
    DiscoveryResult,
    FeedDiscoveryItem,
)
from app.modules.feed_sync.cache import GlobalThreatCache
from app.modules.feed_sync.contracts import (
    CachedThreat,
    ClientFanout,
    ClientTarget,
    JobContext,
    SyncFeedItem,
    SyncReasonCode,
    SyncRun,
    SyncStatus,
)
from app.modules.feed_sync.cursor import compute_delta, cursor_token
from app.modules.feed_sync.fanout import HypothesisFanoutPort
from app.modules.feed_sync.store import SyncStore

MAX_THREATS_PER_RUN = 150

_STOP_REASONS: Mapping[CreditStatus, SyncReasonCode] = {
    "BUDGET_STOP": "budget_stop",
    "CREDITS_REQUIRED": "credits_required",
    "API_CAP_REACHED": "api_cap_reached",
    "RATE_LIMITED": "rate_limited",
    "ACCOUNT_UNAVAILABLE": "account_unavailable",
    "FAILED": "denied",
}


@runtime_checkable
class DiscoveryPort(Protocol):
    """The free discovery surface; ``FeedDiscovery`` satisfies it."""

    def discover(self) -> DiscoveryResult: ...


@runtime_checkable
class PaidThreatFetcher(Protocol):
    """One paid ``get_threat``; the caller owns authorization and accounting."""

    def __call__(self, external_id: str) -> CachedThreat: ...


@dataclass(frozen=True)
class SyncResult:
    run: SyncRun
    fanouts: tuple[ClientFanout, ...]


def sync_feed_item(item: FeedDiscoveryItem) -> SyncFeedItem:
    """Fold a discovery summary into the delta identity the cursor stores."""
    material = json.dumps(
        [item.externalId, item.publishedAt.isoformat(), item.locked, item.title],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return SyncFeedItem(
        externalId=item.externalId,
        publishedAt=item.publishedAt,
        locked=item.locked,
        digest=digest,
        title=item.title,
    )


def _new_ledger_events(
    before: Sequence[CreditAuditEvent], after: Sequence[CreditAuditEvent]
) -> tuple[CreditAuditEvent, ...]:
    if len(after) >= len(before) and tuple(after[: len(before)]) == tuple(before):
        return tuple(after[len(before) :])
    return tuple(after)


class SyncWorker:
    """The deterministic, LLM-free sync loop."""

    def __init__(
        self,
        *,
        discovery: DiscoveryPort,
        paid_fetcher: PaidThreatFetcher,
        cache: GlobalThreatCache,
        credit_guard: CreditGuard,
        fanout: HypothesisFanoutPort,
        store: SyncStore,
        source_key: str,
        clock: Callable[[], datetime] | None = None,
        kill_switch: bool = False,
        max_threats_per_run: int = MAX_THREATS_PER_RUN,
    ) -> None:
        if max_threats_per_run < 1:
            raise ValueError("max_threats_per_run must be positive")
        self._discovery = discovery
        self._paid_fetcher = paid_fetcher
        self._cache = cache
        self._guard = credit_guard
        self._fanout = fanout
        self._store = store
        self._source_key = source_key
        self._clock = clock or (lambda: datetime.now(UTC))
        self._kill_switch = kill_switch
        self._max_threats_per_run = max_threats_per_run

    def run(self, job: JobContext) -> SyncResult:
        started = self._clock()
        before_state = dict(self._store.load_cursor())
        cursor_before = cursor_token(before_state)
        if self._kill_switch:
            return self._finish(
                job,
                started,
                cursor_before,
                cursor_before,
                status="STOPPED",
                reason="kill_switch",
                threats=(),
                fanouts=(),
                next_state=before_state,
                ledger_before=(),
            )

        ledger_before = tuple(self._guard.budget.ledger.events)
        threats: list[CachedThreat] = []
        processed: list[SyncFeedItem] = []
        credits_spent = 0
        try:
            discovery = self._discovery.discover()
            items = tuple(sync_feed_item(item) for item in discovery.items)
            delta, _ = compute_delta(before_state, items)

            status: SyncStatus = "COMPLETED"
            reason: SyncReasonCode = "ok" if delta else "no_new_data"

            for item in delta[: self._max_threats_per_run]:
                cached = self._cache.get(self._source_key, item.externalId, item.digest)
                if cached is not None:
                    threats.append(cached)
                    processed.append(item)
                    continue
                decision = self._guard.authorize(cost=THREAT_CREDIT_COST)
                if decision.status != "ALLOW":
                    status = "STOPPED"
                    reason = _STOP_REASONS[decision.status]
                    break
                try:
                    threat = self._paid_fetcher(item.externalId)
                except Exception:
                    self._guard.rollback(
                        decision, "FAILED", f"fetch_failed:{item.externalId}"
                    )
                    status = "STOPPED"
                    reason = "denied"
                    break
                self._guard.commit(decision)
                credits_spent += THREAT_CREDIT_COST
                threat = threat.model_copy(
                    update={
                        "externalId": item.externalId,
                        "payloadDigest": item.digest,
                        "locked": False,
                    }
                )
                self._cache.put(self._source_key, threat)
                threats.append(threat)
                processed.append(item)

            fanouts = self._fan_out(job.customers, threats)
            next_state = dict(before_state)
            for item in processed:
                next_state[item.externalId] = item.digest
            ledger_after = tuple(self._guard.budget.ledger.events)
            return self._finish(
                job,
                started,
                cursor_before,
                cursor_token(next_state),
                status=status,
                reason=reason,
                threats=tuple(threats),
                fanouts=fanouts,
                next_state=next_state,
                ledger_before=ledger_before,
                ledger_after=ledger_after,
                credits_spent=credits_spent,
            )
        except Exception:
            return self._failed(
                job, started, cursor_before, threats, credits_spent, ledger_before
            )

    def _failed(
        self,
        job: JobContext,
        started: datetime,
        cursor_before: str,
        threats: Sequence[CachedThreat],
        credits_spent: int,
        ledger_before: Sequence[CreditAuditEvent],
    ) -> SyncResult:
        """Record an unexpected failure as a ``FAILED`` run plus its audit.

        The contract promises a ``FAILED`` run when a run fails unexpectedly; the
        cursor is left where it was, so the unprocessed delta is retried.
        """
        run = SyncRun(
            id=job.runId,
            startedAt=started,
            cursorBefore=cursor_before,
            cursorAfter=cursor_before,
            threatsFetched=len(threats),
            creditsSpent=credits_spent,
            status="FAILED",
            reasonCode="denied",
        )
        self._store.record_run(run)
        self._store.record_ledger(
            run.id,
            _new_ledger_events(
                ledger_before, tuple(self._guard.budget.ledger.events)
            ),
        )
        return SyncResult(run=run, fanouts=())

    def _fan_out(
        self, customers: Sequence[ClientTarget], threats: Sequence[CachedThreat]
    ) -> tuple[ClientFanout, ...]:
        fanouts: list[ClientFanout] = []
        for target in customers:
            for threat in threats:
                artifact = self._fanout.generate(target, threat)
                fanouts.append(
                    ClientFanout(
                        customerId=target.customerId,
                        reportRevisionId=artifact.reportRevisionId,
                        inventoryRevisionId=artifact.inventoryRevisionId,
                        artifactId=artifact.artifactId,
                        queueRef=artifact.queueRef,
                        verdict=artifact.verdict,
                        reasonCodes=artifact.reasonCodes,
                        score=artifact.score,
                    )
                )
        return tuple(fanouts)

    def _finish(
        self,
        job: JobContext,
        started: datetime,
        cursor_before: str,
        cursor_after: str,
        *,
        status: SyncStatus,
        reason: SyncReasonCode,
        threats: Sequence[CachedThreat],
        fanouts: Sequence[ClientFanout],
        next_state: Mapping[str, str],
        ledger_before: Sequence[CreditAuditEvent],
        ledger_after: Sequence[CreditAuditEvent] = (),
        credits_spent: int = 0,
    ) -> SyncResult:
        run = SyncRun(
            id=job.runId,
            startedAt=started,
            cursorBefore=cursor_before,
            cursorAfter=cursor_after,
            threatsFetched=len(threats),
            creditsSpent=credits_spent,
            status=status,
            reasonCode=reason,
        )
        self._store.record_run(run)
        self._store.save_cursor(next_state)
        self._store.record_fanouts(run.id, tuple(fanouts))
        self._store.record_ledger(
            run.id, _new_ledger_events(ledger_before, ledger_after)
        )
        return SyncResult(run=run, fanouts=tuple(fanouts))


__all__ = [
    "MAX_THREATS_PER_RUN",
    "DiscoveryPort",
    "PaidThreatFetcher",
    "SyncResult",
    "SyncWorker",
    "sync_feed_item",
]
