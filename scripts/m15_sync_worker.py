"""M15-SVC-01 scheduled sync worker entrypoint (cron / Windows Task Scheduler).

Usage (only after an explicit live GO; the flag is off by default):

    THREADLINQS_SYNC_LIVE_ENABLED=1 THREADLINQS_API_KEY=... \\
        python scripts/m15_sync_worker.py --job job.json

    # Kill-switch: stops before any secret or transport, always exits 0.
    THREADLINQS_SYNC_KILL_SWITCH=1 python scripts/m15_sync_worker.py --job job.json

``job.json`` is a ``JobContext``: ``{"runId": "<uuid>", "customers": [
{"customerId": ..., "reportRevisionId": ..., "inventoryRevisionId": ...,
"inventoryDigest": "<64 hex>", "approvedTechniques": ["T1059.001"]}]}``. The
client list lives only here; the worker never reads a tenant from feed data.
The ``runId`` in the file is ignored: a fresh run id is minted on every
invocation, so the schedule above can reuse one static ``job.json``.

Schedule (documented, reproducible without the M15-07/08 UI/API):

* Linux/macOS cron -- every 15 minutes::

      */15 * * * * cd /srv/cyberjab && \\
        THREADLINQS_SYNC_LIVE_ENABLED=1 THREADLINQS_API_KEY=... \\
        uv run --directory backend python ../scripts/m15_sync_worker.py \\
        --job /srv/cyberjab/jobs/sync.json >> /var/log/m15-sync.log 2>&1

* Windows Task Scheduler::

      schtasks /Create /SC MINUTE /MO 15 /TN CyberJabM15Sync \\
        /TR "uv run --directory backend python ..\\scripts\\m15_sync_worker.py --job C:\\cyberjab\\jobs\\sync.json"

Without the live flag and without the kill-switch the run refuses honestly
(exit 2): no socket, no spend, no simulation. Exit codes: ``0`` completed or
kill-switch, ``1`` the run failed unexpectedly (a ``FAILED`` run and its audit
are persisted), ``2`` refused, ``3`` stopped fail-closed at a provider/budget
boundary.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.integrations.mcp_source.egress_policy import (  # noqa: E402
    THREADLINQS_DESTINATION,
    EgressPolicy,
    build_wire,
)
from app.integrations.mcp_source.live_adapter import LiveMcpTransport  # noqa: E402
from app.integrations.threadlinqs_feed_port.credits import (  # noqa: E402
    THREAT_CREDIT_COST,
    CreditBudget,
    CreditGuard,
    CreditLedger,
    parse_account_response,
)
from app.integrations.threadlinqs_feed_port.feed_discovery import (  # noqa: E402
    FEED_JSON_URL,
    MAX_FEED_BYTES,
    FeedDiscovery,
)
from app.integrations.threadlinqs_feed_port.live_adapter import (  # noqa: E402
    V9GlobalCache,
    build_v9_row_adapter,
)
from app.modules.feed_sync.cache import GlobalThreatCache  # noqa: E402
from app.modules.feed_sync.contracts import (  # noqa: E402
    CachedThreat,
    JobContext,
)
from app.modules.feed_sync.fanout import (  # noqa: E402
    DeterministicHypothesisFanout,
)
from app.modules.feed_sync.store import InMemorySyncStore, SqlSyncStore  # noqa: E402
from app.modules.feed_sync.worker import SyncResult, SyncWorker  # noqa: E402

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
SOURCE_KEY = THREADLINQS_DESTINATION
_GET_THREAT_TIMEOUT_MS = 10000


def _refuse(reason: str) -> int:
    print(
        json.dumps(
            {
                "status": "REFUSED",
                "reason": reason,
                "networkCalls": 0,
                "creditsSpent": 0,
                "simulated": False,
            },
            ensure_ascii=True,
        )
    )
    return 2


class _RefusingDiscovery:
    """A discovery surface that must never be reached (kill-switch path)."""

    def discover(self) -> Any:
        raise AssertionError("discovery must not run while the kill-switch is set")


class _RefusingFetcher:
    """A paid fetcher that must never be reached (kill-switch path)."""

    def __call__(self, external_id: str) -> CachedThreat:
        raise AssertionError("the paid path must not run while the kill-switch is set")


class _RefusingAccountReader:
    """An account reader that must never be reached (kill-switch path)."""

    def __call__(self) -> dict[str, Any]:
        raise AssertionError("the account check must not run while the kill-switch is set")


def _summary(result: SyncResult) -> dict[str, Any]:
    run = result.run
    return {
        "status": run.status,
        "reasonCode": run.reasonCode,
        "runId": str(run.id),
        "startedAt": run.startedAt.isoformat(),
        "cursorBefore": run.cursorBefore,
        "cursorAfter": run.cursorAfter,
        "threatsFetched": run.threatsFetched,
        "creditsSpent": run.creditsSpent,
        "fanouts": len(result.fanouts),
        "verdicts": [
            {
                "customerId": str(fanout.customerId),
                "verdict": fanout.verdict,
                "score": fanout.score,
                "reasonCodes": list(fanout.reasonCodes),
                "queueRef": fanout.queueRef,
            }
            for fanout in result.fanouts
        ],
    }


def _load_job(path: str) -> JobContext:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return JobContext.model_validate(payload)


def _mint_run_id(job: JobContext) -> JobContext:
    """Return the job with a fresh run id so a static cron job file is safe."""
    return job.model_copy(update={"runId": uuid.uuid4()})


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="M15-SVC-01 sync worker")
    parser.add_argument("--job", required=False, help="path to a JobContext JSON file")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="runtime database URL (live mode only)",
    )
    return parser.parse_args(argv)


def _fetch_feed_json() -> object:
    """Bounded HTTPS GET of the pinned keyless discovery feed (live mode only)."""
    request = Request(  # noqa: S310 - pinned destination, live flag required
        FEED_JSON_URL, headers={"Accept": "application/json"}
    )
    with urlopen(request, timeout=15) as response:  # noqa: S310
        raw = response.read(MAX_FEED_BYTES + 1)
    if len(raw) > MAX_FEED_BYTES:
        raise ValueError("the discovery feed exceeds the bounded size")
    return json.loads(raw.decode("utf-8"))


def _v9_techniques(payload: Any) -> tuple[str, ...]:
    value = payload.get("techniques") if isinstance(payload, dict) else None
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)[:64]


def _build_live_worker(
    session: Any, *, api_key: str, url: str
) -> tuple[SyncWorker, CreditGuard]:
    policy = EgressPolicy(
        enabled=True,
        egress_enabled=True,
        destination_allowlist=(THREADLINQS_DESTINATION,),
        query_profile_ref="m15-svc-01/worker",
        tool="get_threat",
        max_attempts=1,
        timeout_ms=_GET_THREAT_TIMEOUT_MS,
        rate_per_minute=6,
        max_concurrency=1,
        destination_url=url,
    )
    transport = LiveMcpTransport(
        destination_url=url,
        auth_mode="token_header",
        auth_secret_ref="vault://threadlinqs/sync-worker",
        secret_resolver=lambda _ref: api_key,
    )
    ledger = CreditLedger()
    budget = CreditBudget(ledger=ledger)

    def read_account() -> dict[str, Any]:
        transport.connect(_GET_THREAT_TIMEOUT_MS)
        try:
            result = dict(transport.call_tool(policy.authorize_account(), _GET_THREAT_TIMEOUT_MS))
        finally:
            transport.close()
        try:
            parse_account_response(result, daily_cap=budget.daily_cap)
        except ValueError:
            return {"error": {"code": "ACCOUNT_UNAVAILABLE"}}
        return result

    guard = CreditGuard(budget=budget, account_reader=read_account)

    def fetch_threat(external_id: str) -> CachedThreat:
        wire = build_wire("get_threat", [external_id])
        transport.connect(_GET_THREAT_TIMEOUT_MS)
        try:
            result = dict(transport.call_tool(wire, _GET_THREAT_TIMEOUT_MS))
        finally:
            transport.close()
        rows = result.get("threats") if isinstance(result.get("threats"), list) else []
        row = rows[0] if rows else result
        normalized = build_v9_row_adapter(row)
        payload = normalized["payload"]
        return CachedThreat(
            externalId=str(normalized["external_id"]),
            payloadDigest=V9GlobalCache.request_digest(wire),
            publishedAt=datetime.fromisoformat(
                str(normalized["published_at"]).replace("Z", "+00:00")
            ),
            title=str(payload.get("title", "")) if isinstance(payload, dict) else "",
            techniques=_v9_techniques(payload),
            locked=False,
            source="threadlinqs-v9",
        )

    worker = SyncWorker(
        discovery=FeedDiscovery(_fetch_feed_json),
        paid_fetcher=fetch_threat,
        cache=GlobalThreatCache(),
        credit_guard=guard,
        fanout=DeterministicHypothesisFanout(),
        store=SqlSyncStore(session),
        source_key=SOURCE_KEY,
        kill_switch=False,
    )
    return worker, guard


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    kill_switch = (
        os.environ.get("THREADLINQS_SYNC_KILL_SWITCH", "").strip().lower() in TRUE_VALUES
    )
    live = (
        os.environ.get("THREADLINQS_SYNC_LIVE_ENABLED", "").strip().lower() in TRUE_VALUES
    )
    if not live and not kill_switch:
        return _refuse(
            "live flag missing; set THREADLINQS_SYNC_LIVE_ENABLED=1 or "
            "THREADLINQS_SYNC_KILL_SWITCH=1; no feed read, no spend"
        )
    if not args.job:
        return _refuse("no job context supplied; pass --job PATH")
    try:
        job = _load_job(args.job)
    except Exception as exc:  # noqa: BLE001 - refuse honestly on a bad job file
        return _refuse(f"the job context is unreadable ({type(exc).__name__})")

    job = _mint_run_id(job)

    if kill_switch:
        worker = SyncWorker(
            discovery=_RefusingDiscovery(),
            paid_fetcher=_RefusingFetcher(),
            cache=GlobalThreatCache(),
            credit_guard=CreditGuard(
                budget=CreditBudget(ledger=CreditLedger()),
                account_reader=_RefusingAccountReader(),
            ),
            fanout=DeterministicHypothesisFanout(),
            store=InMemorySyncStore(),
            source_key=SOURCE_KEY,
            kill_switch=True,
        )
        print(json.dumps(_summary(worker.run(job)), ensure_ascii=True))
        return 0

    api_key = os.environ.get("THREADLINQS_API_KEY", "").strip()
    if not api_key:
        return _refuse("live flag is set but THREADLINQS_API_KEY is missing")
    if not args.database_url:
        return _refuse("live mode needs DATABASE_URL")

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    engine = create_engine(args.database_url)
    try:
        with Session(engine) as session, session.begin():
            worker, guard = _build_live_worker(
                session,
                api_key=api_key,
                url=f"https://{THREADLINQS_DESTINATION}",
            )
            result = worker.run(job)
            summary = {
                **_summary(result),
                "creditsSpent": guard.budget.ledger.spent_today,
                "budgetRemaining": guard.budget.remaining_credits,
                "audit": [
                    {"status": event.status, "reason": event.reason}
                    for event in guard.budget.ledger.events
                ],
            }
    finally:
        engine.dispose()
    print(json.dumps(summary, ensure_ascii=True))
    if result.run.status == "COMPLETED":
        return 0
    if result.run.status == "FAILED":
        return 1
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
