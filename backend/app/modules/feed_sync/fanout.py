"""M15-SVC-01 per-client deterministic hypothesis fan-out (0 LLM / 0 cloud).

One cached threat plus one client's approved inventory produce a deterministic
hypothesis verdict: the code intersects the threat's techniques with the client
inventory, computes a bounded score and a closed reason-code list, and mints the
artifact/queue reference for the existing H1 queue. No model, no socket and no
clock-dependent value is on this route, so the same inputs always give the same
artifact.

The seam is ``HypothesisFanoutPort``: the default implementation is the
deterministic core above; an adapter can delegate to the DB-backed harness H1
path without the worker changing.
"""

from __future__ import annotations

import uuid
from typing import Protocol, runtime_checkable

from app.modules.feed_sync.contracts import (
    CachedThreat,
    ClientTarget,
    HypothesisArtifact,
    HypothesisVerdict,
)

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


class HarnessHypothesisFanout:
    """RED stub: accepts the real wiring inputs but publishes nothing to H1."""

    def __init__(self, **kwargs: object) -> None:
        self._kwargs = kwargs

    def generate(
        self, target: ClientTarget, threat: CachedThreat
    ) -> HypothesisArtifact:
        return HypothesisArtifact(
            reportRevisionId=target.reportRevisionId,
            inventoryRevisionId=target.inventoryRevisionId,
            artifactId=deterministic_artifact_id(target, threat),
            queueRef=deterministic_queue_ref(target, threat),
            verdict="FAIL",
            reasonCodes=("stub",),
            score=0,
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
