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
    canonical_request_terms,
    pinned_destination,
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
    CreditStatus,
    classify_provider_marker,
)
from app.integrations.threadlinqs_feed_port.live_adapter import (
    FlightResult,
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
    request_digest = ""
    # Pinned host+path: shared CTI cache, never a per-customer source id.
    source_key = pinned_destination(source.url)
    if global_cache is not None or credit_guard is not None:
        request_digest = V9GlobalCache.request_digest(
            build_wire(policy.tool, canonical_request_terms(policy.tool, terms))
        )

    flight_timeout = max(
        30.0, min(180.0, policy.maxAttempts * policy.timeoutMs / 1000.0 + 5.0)
    )
    if global_cache is not None:
        is_leader, shared = global_cache.start_flight(
            source_key, request_digest, timeout=flight_timeout
        )
    else:
        is_leader, shared = True, FlightResult()
    response = shared.response
    cache_hit = response is not None
    if is_leader:
        credit_decision = None
        effective_guard = None
        settled = False
        committed = False
        stop_status: str = "ACCOUNT_UNAVAILABLE"
        stop_reason = "leader_unsettled"
        try:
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
                    stop_status, stop_reason = (
                        credit_decision.status,
                        credit_decision.reason,
                    )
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
            if paid_outcome is None or paid_outcome.status != "OK":
                status: CreditStatus = (
                    "ACCOUNT_UNAVAILABLE" if paid_outcome is None else "FAILED"
                )
                reason = (
                    "egress_failed"
                    if paid_outcome is None
                    else (paid_outcome.failureReason or "egress_failed")
                )
                stop_status, stop_reason = status, reason
                if paid_outcome is None:
                    return LiveFetchResult(
                        creditStatus=status, creditReason=reason
                    )
                return LiveFetchResult(
                    queryDigest=paid_outcome.queryDigest,
                    attempts=paid_outcome.attempts,
                    auditId=str(paid_outcome.id),
                    outcome=paid_outcome,
                    creditStatus=status,
                    creditReason=reason,
                )
            outcome = paid_outcome
            response = captured[-1] if captured else None
            marker = (
                classify_provider_marker(response)
                if response is not None
                else "ACCOUNT_UNAVAILABLE"
            )
            if marker is not None:
                reason = f"{marker.lower()}:paid_call"
                stop_status, stop_reason = marker, reason
                return LiveFetchResult(
                    queryDigest=outcome.queryDigest,
                    attempts=outcome.attempts,
                    auditId=str(outcome.id),
                    outcome=outcome,
                    creditStatus=marker,
                    creditReason=reason,
                    spent=(
                        effective_guard.budget.ledger.spent_today
                        if effective_guard is not None
                        else 0
                    ),
                )
            if credit_decision is not None and effective_guard is not None:
                effective_guard.commit(credit_decision)
                committed = True
            if global_cache is not None:
                flight_result = (
                    FlightResult(response=response)
                    if response is not None
                    else FlightResult(
                        status="ACCOUNT_UNAVAILABLE", reason="empty_response"
                    )
                )
                global_cache.finish_flight(source_key, request_digest, flight_result)
                if flight_result.response is None:
                    stop_status = flight_result.status or "ACCOUNT_UNAVAILABLE"
                    stop_reason = flight_result.reason or "empty_response"
                    return LiveFetchResult(
                        creditStatus=stop_status,
                        creditReason=stop_reason,
                        spent=(
                            effective_guard.budget.ledger.spent_today
                            if effective_guard is not None
                            else 0
                        ),
                    )
            settled = True
        except BaseException as exc:
            stop_status = "ACCOUNT_UNAVAILABLE"
            stop_reason = f"leader_exception:{type(exc).__name__}"
            raise
        finally:
            if not settled:
                if (
                    credit_decision is not None
                    and credit_decision.status == "ALLOW"
                    and effective_guard is not None
                    and not committed
                ):
                    effective_guard.rollback(credit_decision, "FAILED", stop_reason)
                if global_cache is not None:
                    global_cache.finish_flight(
                        source_key,
                        request_digest,
                        FlightResult(status=stop_status, reason=stop_reason),
                    )
    elif response is None:
        return LiveFetchResult(
            creditStatus=shared.status,
            creditReason=shared.reason,
            cacheHit=True,
            spent=credit_guard.budget.ledger.spent_today if credit_guard is not None else 0,
        )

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
