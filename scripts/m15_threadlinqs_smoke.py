"""M15-02a one-command live smoke for the read-only Threadlinqs v9 feed.

Usage (only after Purple credentials and an explicit live GO):

    THREADLINQS_LIVE_ENABLED=1 THREADLINQS_API_KEY=... \
        python scripts/m15_threadlinqs_smoke.py --term phishing

Runs exactly one read-only ``account`` check and one read-only paid call
(``search_threats`` or ``get_threat``) inside the configured daily budget, then
prints the result, spend and remaining credits. Without the explicit flag and a
credential it refuses honestly (exit 2): no socket, no spend, no simulation, no
``unlock``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.integrations.mcp_source.egress_policy import (  # noqa: E402
    THREADLINQS_DESTINATION,
    EgressPolicy,
    build_wire,
    canonical_query_digest,
)
from app.integrations.mcp_source.live_adapter import LiveMcpTransport  # noqa: E402
from app.integrations.threadlinqs_feed_port.credits import (  # noqa: E402
    THREAT_CREDIT_COST,
    CreditBudget,
    CreditGuard,
    CreditLedger,
    classify_provider_marker,
    parse_account_response,
)

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
DEFAULT_TERM = "phishing"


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


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--term", default=DEFAULT_TERM, help="allowlisted query term")
    parser.add_argument("--id", dest="threat_id", help="get_threat external id")
    parser.add_argument(
        "--url", default=f"https://{THREADLINQS_DESTINATION}", help="pinned MCP endpoint"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    enabled = os.environ.get("THREADLINQS_LIVE_ENABLED", "").strip().lower() in TRUE_VALUES
    api_key = os.environ.get("THREADLINQS_API_KEY", "").strip()
    if not enabled or not api_key:
        return _refuse(
            "live flag or credential missing; set THREADLINQS_LIVE_ENABLED=1 and "
            "THREADLINQS_API_KEY; no account or paid call was made"
        )
    try:
        tool = "get_threat" if args.threat_id else "search_threats"
        value = args.threat_id if args.threat_id else args.term
        wire = build_wire(tool, [value])
        policy = EgressPolicy(
            enabled=True,
            egress_enabled=True,
            destination_allowlist=(THREADLINQS_DESTINATION,),
            query_profile_ref="m15-02a/smoke",
            tool=tool,
            max_attempts=1,
            timeout_ms=10000,
            rate_per_minute=1,
            max_concurrency=1,
            destination_url=args.url,
        )
        policy.authorize([value])
        account_wire = policy.authorize_account()
    except Exception as exc:
        return _refuse(f"egress policy refused the call: {type(exc).__name__}")

    transport = LiveMcpTransport(
        destination_url=args.url,
        auth_mode="token_header",
        auth_secret_ref="vault://threadlinqs/smoke",
        secret_resolver=lambda _ref: api_key,
    )
    ledger = CreditLedger()
    budget = CreditBudget(ledger=ledger)
    guard: CreditGuard | None = None

    def read_account() -> dict[str, Any]:
        transport.connect(10000)
        try:
            result = transport.call_tool(account_wire, 10000)
        finally:
            transport.close()
        return dict(result)

    def call_once() -> dict[str, Any]:
        decision = guard.authorize(cost=THREAT_CREDIT_COST) if guard else None
        if decision is not None and decision.status != "ALLOW":
            return {
                "status": "STOP",
                "reason": decision.reason,
                "code": decision.status,
                "dayWindow": decision.day_window,
                "spent": ledger.spent_today,
                "remaining": budget.remaining_credits,
            }
        transport.connect(10000)
        try:
            result = transport.call_tool(wire, 10000)
        finally:
            transport.close()
        marker = classify_provider_marker(result)
        if marker is not None:
            if guard is not None:
                guard.record_stop(marker)
            return {
                "status": "STOP",
                "reason": f"{marker.lower()}:paid_call",
                "code": marker,
                "dayWindow": budget.day_window,
                "spent": ledger.spent_today,
                "remaining": budget.remaining_credits,
            }
        if decision is not None:
            ledger.record(decision)
        rows = [
            row
            for key in ("threats", "items", "reports", "results")
            if isinstance(result.get(key), list)
            for row in result[key]  # type: ignore[union-attr]
        ]
        ids = [
            str(row.get("id") or row.get("external_id"))
            for row in rows
            if isinstance(row, dict)
        ][:10]
        return {
            "status": "OK",
            "tool": wire.name,
            "queryDigest": canonical_query_digest([value]),
            "threats": len(rows),
            "externalIds": ids,
            "spent": ledger.spent_today,
            "remaining": budget.remaining_credits,
            "dayWindow": budget.day_window,
        }

    try:
        first_account = read_account()
        marker = classify_provider_marker(first_account)
        if marker is not None:
            return _refuse(f"account returned {marker.lower()}; no paid call was made")
        snapshot = parse_account_response(first_account, daily_cap=budget.daily_cap)
        guard = CreditGuard(budget=budget, account_reader=read_account)
        outcome = call_once()
        print(
            json.dumps(
                {
                    **outcome,
                    "account": {
                        "remaining": snapshot.remaining,
                        "spent": snapshot.spent,
                        "dailyLimit": snapshot.daily_limit,
                        "resetAt": snapshot.reset_at,
                    },
                    "creditsSpent": ledger.spent_today,
                    "budgetRemaining": budget.remaining_credits,
                    "audit": [
                        {"status": e.status, "reason": e.reason, "dayWindow": e.day_window}
                        for e in ledger.events
                    ],
                },
                ensure_ascii=True,
            )
        )
        return 0 if outcome["status"] == "OK" else 3
    except Exception as exc:
        return _refuse(f"live transport failed ({type(exc).__name__}); no spend simulated")


if __name__ == "__main__":
    raise SystemExit(main())
