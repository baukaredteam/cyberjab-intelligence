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
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import NotFoundError
from app.integrations.mcp_source.egress_policy import (
    EgressDisabledError,
    EgressPolicy,
)
from app.integrations.mcp_source.live_adapter import (
    CapturingTransport,
    LiveMcpSourcePort,
    LiveMcpTransport,
    SecretResolver,
    TransportLike,
)
from app.integrations.mcp_source.port import McpSourceConfig
from app.integrations.threadlinqs_feed_port.live_adapter import (
    LiveThreadlinqsFeedPort,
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
) -> LiveFetchResult:
    """Run one live fetch cycle; zero sockets/calls/audit when gated off.

    ``transport_factory`` is the injection point for the read-only egress spy.
    Without it the real MCP transport is built, but it stays inert until a Vault
    resolver is supplied (gate G-3).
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
    state: dict[str, EgressAuditOut | None] = {"outcome": None}
    base: Callable[[EgressPolicy], TransportLike]
    if transport_factory is not None:
        base = transport_factory
    else:
        base = _live_factory(source, secret_resolver)

    def factory(inner: EgressPolicy) -> CapturingTransport:
        return CapturingTransport(base(inner), captured)

    def runner() -> Mapping[str, object] | None:
        captured.clear()
        outcome = egress_policy.run_egress(
            session,
            identity,
            customer_id=customer_id,
            source_id=source_id,
            terms=terms,
            transport_factory=factory,
            kill_switch=kill_switch,
            runtime=runtime,
        )
        state["outcome"] = outcome
        return captured[-1] if captured else None

    mcp = LiveMcpSourcePort(source, tool=policy.tool, runner=runner)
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
        outcome = state["outcome"]
        if outcome is None:
            return LiveFetchResult(adapter_error=True)
        return LiveFetchResult(
            queryDigest=outcome.queryDigest,
            attempts=outcome.attempts,
            auditId=str(outcome.id),
            outcome=outcome,
            adapter_error=True,
        )
    outcome = state["outcome"]
    if outcome is None:
        return LiveFetchResult()
    if sync.tlpRestricted:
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
        queryDigest=outcome.queryDigest,
        attempts=outcome.attempts,
        auditId=str(outcome.id),
        outcome=outcome,
    )


__all__ = [
    "TLP_REJECTED_REASON",
    "LiveFetchResult",
    "fetch_source_live",
]
