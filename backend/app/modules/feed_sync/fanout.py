"""M15-SVC-01 per-client deterministic hypothesis fan-out (0 LLM / 0 cloud).

One cached threat plus one client's approved inventory produce a deterministic
hypothesis verdict: the code intersects the threat's techniques with the client
inventory, computes a bounded score and a closed reason-code list, and mints the
artifact/queue reference for the existing H1 queue. No model, no socket and no
clock-dependent value is on this route, so the same inputs always give the same
artifact.

The seam is ``HypothesisFanoutPort``. ``DeterministicHypothesisFanout`` is the
code-only core; ``HarnessHypothesisFanout`` (M15-SVC-01c) is the real wiring that
runs the *existing* deterministic v2 generator (``build_hypothesis_batch_v2``)
and publishes its sealed S2 batch to the existing H1 queue, without the worker
changing and without a second generator.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from app.modules.agents.workers import BudgetLimits
from app.modules.feed_sync.contracts import (
    CachedThreat,
    ClientTarget,
    HypothesisArtifact,
    HypothesisVerdict,
)
from app.modules.harness.artifact_store import ValidatedArtifact, seal_stage_artifact
from app.modules.harness.contracts import RunContext
from app.modules.harness.hypothesis_ledger import LedgerRow
from app.modules.harness.hypothesis_v2 import build_hypothesis_batch_v2
from app.modules.harness.stages.common import AuthorizeFn
from app.modules.harness.stages.hypothesis import ModelUsage
from app.modules.harness.stages.intel import build_intel_brief
from app.modules.hunting.hunt_card_generator import HuntReportRevision, MetadataSource

_ARTIFACT_NAMESPACE = uuid.UUID("6d1f5a2c-0b7e-4a3d-9c11-7f0a2b6d4e91")

PASS_SCORE_PER_TECHNIQUE = 25
MAX_SCORE = 100


@runtime_checkable
class HypothesisFanoutPort(Protocol):
    """Turns one cached threat into one client's deterministic artifact."""

    def generate(
        self, target: ClientTarget, threat: CachedThreat
    ) -> HypothesisArtifact: ...


def deterministic_artifact_id(
    target: ClientTarget, threat: CachedThreat
) -> uuid.UUID:
    """A stable artifact id for the ``(client, revisions, threat)`` tuple."""
    material = (
        f"m15-svc-01:{target.customerId}:{target.reportRevisionId}:"
        f"{target.inventoryRevisionId}:{threat.externalId}:{threat.payloadDigest}"
    )
    return uuid.uuid5(_ARTIFACT_NAMESPACE, material)


def deterministic_queue_ref(target: ClientTarget, threat: CachedThreat) -> str:
    """The H1 queue reference; deterministic and tenant-scoped by construction."""
    return f"h1:{target.customerId}:{threat.externalId}"


class DeterministicHypothesisFanout:
    """The code-only generator: inventory intersection, score and reasons."""

    def generate(
        self, target: ClientTarget, threat: CachedThreat
    ) -> HypothesisArtifact:
        approved = {item for item in target.approvedTechniques}
        matched = tuple(
            technique for technique in threat.techniques if technique in approved
        )
        reasons: list[str] = []
        if not threat.techniques:
            reasons.append("no_technique")
        if not matched:
            reasons.append("no_approved_technique")
        verdict: HypothesisVerdict = "PASS" if matched else "FAIL"
        score = min(MAX_SCORE, PASS_SCORE_PER_TECHNIQUE * len(matched))
        return HypothesisArtifact(
            reportRevisionId=target.reportRevisionId,
            inventoryRevisionId=target.inventoryRevisionId,
            artifactId=deterministic_artifact_id(target, threat),
            queueRef=deterministic_queue_ref(target, threat),
            verdict=verdict,
            reasonCodes=tuple(reasons),
            score=score,
        )


@runtime_checkable
class _HypothesisModelPort(Protocol):
    """Structural view of the injected model port (no provider import here).

    ``feed_sync`` stays free of provider, network and database imports, so the
    injected model is typed structurally against the existing port's shape
    rather than importing the provider module.
    """

    def complete_hypothesis(
        self, request: Any, *, customer_id: uuid.UUID, budget: BudgetLimits
    ) -> Any: ...


class HarnessHypothesisFanout:
    """The real ``HypothesisFanoutPort``: existing v2 generator -> H1 publish.

    For every client in the job context the adapter builds the S1 brief from the
    pinned report, runs the *existing* deterministic ``build_hypothesis_batch_v2``
    under a run context bound to that client's tenant, seals the resulting batch
    as the existing ``HYPOTHESIS_PROPOSAL`` S2 artifact and hands it to the
    injected H1 publish seam. The tenant is read only from ``target.customerId``
    (the job context); the report, the brief and the threat carry no tenant, and
    the adapter computes no hypothesis of its own -- no second generator and no
    gate is bypassed.

    The model, the metadata registry and the H1 publish are injected, so the
    route stays free of provider, socket and database imports; the production
    wiring passes the deterministic in-contour model and the test injects an
    in-memory one.
    """

    def __init__(
        self,
        *,
        context: RunContext,
        report: HuntReportRevision,
        inventory_content: Mapping[str, Any],
        metadata_registry: MetadataSource,
        enqueue: Callable[[ValidatedArtifact], str],
        model: _HypothesisModelPort,
        ledger_rows: Sequence[LedgerRow] = (),
        clock: Callable[[], datetime] | None = None,
        authorize: AuthorizeFn | None = None,
        on_usage: Callable[[ModelUsage], None] | None = None,
    ) -> None:
        self._context = context
        self._report = report
        self._inventory_content = inventory_content
        self._metadata_registry = metadata_registry
        self._enqueue = enqueue
        self._model = model
        self._ledger_rows = ledger_rows
        self._clock = clock or (lambda: datetime.now(UTC))
        self._authorize = authorize
        self._on_usage = on_usage

    def _client_context(self, target: ClientTarget) -> RunContext:
        """Bind the tenant and the inventory pins to this client's job entry."""
        return self._context.model_copy(
            update={
                "customerId": target.customerId,
                "inventoryRevisionId": target.inventoryRevisionId,
                "inventoryDigest": target.inventoryDigest,
            }
        )

    def generate(
        self, target: ClientTarget, threat: CachedThreat
    ) -> HypothesisArtifact:
        client_context = self._client_context(target)
        brief = build_intel_brief(
            client_context, self._report, authorize=self._authorize
        )
        batch, _ = build_hypothesis_batch_v2(
            client_context,
            self._report,
            brief,
            inventory_content=self._inventory_content,
            inventory_revision_id=target.inventoryRevisionId,
            inventory_digest=target.inventoryDigest,
            ledger_rows=self._ledger_rows,
            now=self._clock(),
            model=self._model,
            metadata_registry=self._metadata_registry,
            authorize=self._authorize,
            on_usage=self._on_usage,
        )
        sealed = seal_stage_artifact(
            "HYPOTHESIS_PROPOSAL",
            "S2",
            batch,
            report_id=client_context.reportId,
            report_revision_id=client_context.reportRevisionId,
            report_digest=client_context.reportDigest,
            profile_revision_id=client_context.profileRevisionId,
            inventory_revision_id=target.inventoryRevisionId,
        )
        queue_ref = self._enqueue(sealed)
        proposals = batch.proposals
        verdict: HypothesisVerdict = "PASS" if proposals else "FAIL"
        return HypothesisArtifact(
            reportRevisionId=target.reportRevisionId,
            inventoryRevisionId=target.inventoryRevisionId,
            artifactId=deterministic_artifact_id(target, threat),
            queueRef=queue_ref,
            verdict=verdict,
            reasonCodes=() if proposals else ("no_hypothesis",),
            score=min(MAX_SCORE, PASS_SCORE_PER_TECHNIQUE * len(proposals)),
        )


__all__ = [
    "MAX_SCORE",
    "PASS_SCORE_PER_TECHNIQUE",
    "DeterministicHypothesisFanout",
    "HarnessHypothesisFanout",
    "HypothesisFanoutPort",
    "deterministic_artifact_id",
    "deterministic_queue_ref",
]
