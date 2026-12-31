"""M8-B live fetch orchestration over the frozen M8-A control plane.

One call runs exactly one gated fetch cycle:

1. read the server policy through the A definer projections;
2. return zeros without any transport when either flag is off or the allowlist
   is empty (the mock path stays the default);
3. let ``feed_ingestion.fetch_source`` drive one ``LiveThreadlinqsFeedPort``
   page, whose single tool call is executed by A's ``run_egress`` (flags,
   allowlist, retry, timeout, rate limit and the cycle audit row);
4. reuse the existing digest/dedup/TLP gate in ``fetch_source``; a restricted
   TLP item is counted, never inserted, and gets an append-only ``REJECTED``
   audit row because the cycle row itself is immutable.

No provider error, token or report body is logged or returned.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError
from app.integrations.mcp_source.egress_policy import (
    EgressDisabledError,
    EgressPolicy,
    build_wire,
    canonical_terms,
    destination_host,
)
from app.integrations.mcp_source.live_adapter import (
    CapturingTransport,
    LiveMcpSourcePort,
    LiveMcpTransport,
    SecretResolver,
    TransportLike,
)
from app.integrations.mcp_source.port import McpSourceConfig
from app.integrations.threadlinqs_feed_port.credits import (
    THREAT_CREDIT_COST,
    CreditGuard,
    classify_provider_marker,
)
from app.integrations.threadlinqs_feed_port.live_adapter import (
    LiveThreadlinqsFeedPort,
    V9GlobalCache,
)
from app.integrations.threadlinqs_feed_port.port import FeedAdapterUnavailableError
from app.modules.intel import egress_policy, feed_ingestion
from app.modules.intel.egress_policy import (
    EgressAuditOut,
    RuntimeLimits,
    TransportFactory,
    kill_switch_active,
)
from app.modules.intel.feed_ingestion import scope_key

TLP_REJECTED_REASON = "tlp_restricted"


@dataclass(frozen=True)
class LiveFetchResult:
    """Outcome of one live cycle; ``outcome`` carries the A audit material."""

    stored: int = 0
    duplicates: int = 0
    rejectedTlp: int = 0
    queryDigest: str = ""
    attempts: int = 0
    auditId: str | None = None
    outcome: EgressAuditOut | None = None
    adapter_error: bool = False
    cacheHit: bool = False
    creditStatus: str | None = None
    creditReason: str | None = None
    spent: int = 0


def _live_factory(
    source: McpSourceConfig, secret_resolver: SecretResolver | None
) -> Callable[[EgressPolicy], LiveMcpTransport]:
    def factory(policy: EgressPolicy) -> LiveMcpTransport:
        return LiveMcpTransport(
            destination_url=policy.destination_url,
            auth_mode=source.auth_mode,
            auth_secret_ref=source.auth_secret_ref,
            secret_resolver=secret_resolver,
        )

    return factory


def _source_config(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
) -> McpSourceConfig | None:
    for item in feed_ingestion.list_sources(
        session, identity, customer_id=customer_id
    ):
        if item.id == source_id:
            return McpSourceConfig(
                config_id=item.id,
                customer_id=item.customerId,
                url=item.url,
                auth_mode=item.authMode,
                auth_secret_ref=item.authSecretRef,
                tool_allowlist=tuple(item.toolAllowlist),
                sync_schedule=item.syncSchedule,
                enabled=item.enabled,
                source_reliability=item.sourceReliability,
            )
    return None


def _record_tlp_rejection(
    session: Session,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    outcome: EgressAuditOut,
) -> None:
    """Append the TLP decision to the immutable audit; the cycle row is UNKNOWN."""
    session.execute(
        text(
            "INSERT INTO intel.mcp_egress_audit ("
            "id, customer_id, scope_key, source_id, tool, query_digest, "
            "destination_host, status, bytes_out, bytes_in, attempts, "
            "tlp_decision, failure_reason) VALUES ("
            ":id, :customer_id, :scope_key, :source_id, :tool, :query_digest, "
            ":destination_host, :status, :bytes_out, :bytes_in, :attempts, "
            "'REJECTED', :failure_reason)"
        ),
        {
            "id": uuid.uuid4(),
            "customer_id": customer_id,
            "scope_key": scope_key(customer_id),
            "source_id": source_id,
            "tool": outcome.tool,
            "query_digest": outcome.queryDigest,
            "destination_host": outcome.destinationHost,
            "status": outcome.status,
            "bytes_out": outcome.bytesOut,
            "bytes_in": outcome.bytesIn,
            "attempts": outcome.attempts,
            "failure_reason": TLP_REJECTED_REASON,
        },
    )


def fetch_source_live(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    source_id: uuid.UUID,
    terms: Sequence[str],
    transport_factory: TransportFactory | None = None,
    kill_switch: bool = False,
    runtime: RuntimeLimits | None = None,
    secret_resolver: SecretResolver | None = None,
    global_cache: V9GlobalCache | None = None,
    credit_guard: CreditGuard | None = None,
) -> LiveFetchResult:
    """Run one live fetch cycle; zero sockets/calls/audit when gated off.

    ``transport_factory`` is the injection point for the read-only egress spy.
    Without it the real MCP transport is built, but it stays inert until a Vault
    resolver is supplied (gate G-3). ``global_cache`` and ``credit_guard`` are
    opt-in service-wide CTI controls (M15-02a): a global cache hit makes zero
    network calls and zero paid charges while every row still flows through
    ``feed_ingestion.fetch_source`` for digest/dedup/TLP enforcement.
    """
    if transport_factory is None and secret_resolver is None:
        raise EgressDisabledError("no live transport or Vault resolver is configured")
    if kill_switch_active(kill_switch):
        raise EgressDisabledError("egress kill switch is set")
    policy = egress_policy.egress_status(
        session, identity, customer_id=customer_id, source_id=source_id
    )
    if (
        not policy.enabled
        or not policy.egressEnabled
        or not policy.destinationAllowlist
    ):
        return LiveFetchResult()
    source = _source_config(
        session, identity, customer_id=customer_id, source_id=source_id
    )
    if source is None:
        raise NotFoundError("Feed source not found")

    captured: list[Mapping[str, object]] = []
    base: Callable[[EgressPolicy], TransportLike]
    if transport_factory is not None:
        base = transport_factory
    else:
        base = _live_factory(source, secret_resolver)

    def factory(inner: EgressPolicy) -> TransportLike:
        return CapturingTransport(base(inner), captured)

    response: Mapping[str, object] | None = None
    outcome: EgressAuditOut | None = None
    wire = None
    request_digest = ""
    source_key = destination_host(source.url)
    if global_cache is not None or credit_guard is not None:
        wire = build_wire(policy.tool, canonical_terms(terms))
        request_digest = V9GlobalCache.request_digest(wire)

    cached: Mapping[str, object] | None = None
    cache_hit = False
    if global_cache is not None:
        cached = global_cache.get_response(source_key, request_digest)
    if cached is not None:
        response = cached
        cache_hit = True
        outcome = None
    else:
        credit_decision = None
        if credit_guard is not None:
            account_policy = EgressPolicy(
                enabled=True,
                egress_enabled=True,
                destination_allowlist=tuple(policy.destinationAllowlist),
                query_profile_ref=policy.queryProfileRef,
                tool="account",
                max_attempts=policy.maxAttempts,
                timeout_ms=policy.timeoutMs,
                rate_per_minute=policy.ratePerMinute,
                max_concurrency=policy.maxConcurrency,
                destination_url=source.url,
            )
            account_wire = account_policy.authorize_account()

            def read_account() -> Mapping[str, object]:
                transport = base(account_policy)
                try:
                    transport.connect(account_policy.timeout_ms)
                    return transport.call_tool(account_wire, account_policy.timeout_ms)
                finally:
                    transport.close()

            effective_guard = replace(credit_guard, account_reader=read_account)
            credit_decision = effective_guard.authorize(cost=THREAT_CREDIT_COST)
            if credit_decision.status != "ALLOW":
                return LiveFetchResult(
                    creditStatus=credit_decision.status,
                    creditReason=credit_decision.reason,
                    spent=credit_guard.budget.ledger.spent_today,
                )

        paid_outcome = egress_policy.run_egress(
            session,
            identity,
            customer_id=customer_id,
            source_id=source_id,
            terms=terms,
            transport_factory=factory,
            kill_switch=kill_switch,
            runtime=runtime,
        )
        if paid_outcome is None:
            return LiveFetchResult()
        if paid_outcome.status != "OK":
            return LiveFetchResult(
                queryDigest=paid_outcome.queryDigest,
                attempts=paid_outcome.attempts,
                auditId=str(paid_outcome.id),
                outcome=paid_outcome,
            )
        outcome = paid_outcome
        response = captured[-1] if captured else None
        if credit_guard is not None and credit_decision is not None:
            marker = (
                classify_provider_marker(response)
                if response is not None
                else "ACCOUNT_UNAVAILABLE"
            )
            if marker is not None:
                effective_guard.record_stop(marker)
                return LiveFetchResult(
                    queryDigest=outcome.queryDigest,
                    attempts=outcome.attempts,
                    auditId=str(outcome.id),
                    outcome=outcome,
                    creditStatus=marker,
                    creditReason=f"{marker.lower()}:paid_call",
                    spent=effective_guard.budget.ledger.spent_today,
                )
            effective_guard.record_spend(THREAT_CREDIT_COST, credit_decision)
        if global_cache is not None and response is not None:
            global_cache.put_response(source_key, request_digest, response)


    def replay() -> Mapping[str, object] | None:
        return response

    mcp = LiveMcpSourcePort(source, tool=policy.tool, runner=replay)
    feed = LiveThreadlinqsFeedPort(mcp, source, tool=policy.tool)
    try:
        sync = feed_ingestion.fetch_source(
            session,
            identity,
            customer_id=customer_id,
            source_id=source_id,
            feed_port=feed,
        )
    except FeedAdapterUnavailableError:
        return LiveFetchResult(
            queryDigest=outcome.queryDigest if outcome is not None else "",
            attempts=outcome.attempts if outcome is not None else 0,
            auditId=str(outcome.id) if outcome is not None else None,
            outcome=outcome,
            adapter_error=True,
        )
    if sync.tlpRestricted and outcome is not None:
        _record_tlp_rejection(
            session,
            customer_id=customer_id,
            source_id=source_id,
            outcome=outcome,
        )
    return LiveFetchResult(
        stored=sync.stored,
        duplicates=sync.duplicates,
        rejectedTlp=sync.tlpRestricted,
        queryDigest=outcome.queryDigest if outcome is not None else "",
        attempts=outcome.attempts if outcome is not None else 0,
        auditId=str(outcome.id) if outcome is not None else None,
        outcome=outcome,
        cacheHit=cache_hit,
        spent=credit_guard.budget.ledger.spent_today if credit_guard is not None else 0,
    )


__all__ = [
    "TLP_REJECTED_REASON",
    "LiveFetchResult",
    "fetch_source_live",
]
