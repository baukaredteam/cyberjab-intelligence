"""M15-06 deterministic consolidation of promoted v2 proposals.

Consolidation is the append-only step after promotion: it deduplicates a
candidate run's promoted proposals and ranks them as a *workflow priority*
(``score.value``, never a probability) so the H1 queue order is reproducible.

Two strategies exist (``M15-multiagent-grill-spec.md`` §8):

* ``DEDUP_RANK`` -- the default. Proposals are deduplicated by
  ``(customerId, reportRevisionId, techniqueId, contentDigest)`` and ordered by
  descending ``score.value`` (ties broken by technique id and digest); the
  first occurrence of each key is selected, the rest are rejected.
* ``ROLE_MERGE`` -- the same selection, but the improvement notes contributed by
  the other roles (Detection Engineer / SOC Lead) are carried as *reason notes*,
  never as new auto-generated text.

Every consolidation is unique per ``(customer_id, candidate_run_id)``; the
in-memory :class:`ConsolidationRegistry` proves that without a database. The
module is pure: it hashes canonical JSON and opens no connection.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from app.modules.harness.contracts import HypothesisProposalV2, digest_body

ConsolidationStrategy = Literal["DEDUP_RANK", "ROLE_MERGE"]

STRATEGIES: Final[tuple[ConsolidationStrategy, ...]] = ("DEDUP_RANK", "ROLE_MERGE")
DEFAULT_STRATEGY: Final[ConsolidationStrategy] = "DEDUP_RANK"


class ConsolidationOut(BaseModel):
    """The append-only result of one candidate run's consolidation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    candidateRunId: uuid.UUID
    strategy: ConsolidationStrategy
    selected: tuple[str, ...]
    rejected: tuple[str, ...]
    reasonNotes: tuple[str, ...]
    outputDigest: str


class DuplicateConsolidation(ValueError):
    """A second consolidation was attempted for one ``(customer, run)``."""


class ConsolidationRegistry:
    """In-memory guard: exactly one consolidation per ``(customer_id, run)``."""

    def __init__(self) -> None:
        self._keys: set[tuple[uuid.UUID, uuid.UUID]] = set()

    def record(self, out: ConsolidationOut) -> None:
        key = (out.customerId, out.candidateRunId)
        if key in self._keys:
            raise DuplicateConsolidation(
                "consolidations is unique by (customer_id, candidate_run_id)"
            )
        self._keys.add(key)


def consolidation_key(proposal: HypothesisProposalV2) -> tuple[str, str, str, str]:
    """The dedup identity of one proposal."""
    return (
        str(proposal.customerId),
        str(proposal.reportRevisionId),
        proposal.techniqueId,
        proposal.contentDigest,
    )


def _rank_key(proposal: HypothesisProposalV2) -> tuple[int, str, str]:
    return (-proposal.assessment.score.value, proposal.techniqueId, proposal.contentDigest)


def consolidate(
    customer_id: uuid.UUID,
    candidate_run_id: uuid.UUID,
    proposals: Sequence[HypothesisProposalV2],
    *,
    strategy: ConsolidationStrategy = DEFAULT_STRATEGY,
    reason_notes: Sequence[str] = (),
) -> ConsolidationOut:
    """Deduplicate and rank one candidate run's promoted proposals.

    ``reason_notes`` are carried only under ``ROLE_MERGE``; ``DEDUP_RANK``
    ignores them so no role text can silently enter a default consolidation.
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown consolidation strategy: {strategy!r}")
    ranked = sorted(proposals, key=_rank_key)
    seen: set[tuple[str, str, str, str]] = set()
    selected: list[str] = []
    rejected: list[str] = []
    for proposal in ranked:
        key = consolidation_key(proposal)
        if key in seen:
            rejected.append(proposal.contentDigest)
            continue
        seen.add(key)
        selected.append(proposal.contentDigest)
    notes = (
        tuple(sorted({note for note in reason_notes if note.strip()}))
        if strategy == "ROLE_MERGE"
        else ()
    )
    payload: Mapping[str, Any] = {
        "customerId": str(customer_id),
        "candidateRunId": str(candidate_run_id),
        "strategy": strategy,
        "selected": selected,
        "rejected": rejected,
        "reasonNotes": list(notes),
    }
    return ConsolidationOut(
        customerId=customer_id,
        candidateRunId=candidate_run_id,
        strategy=strategy,
        selected=tuple(selected),
        rejected=tuple(rejected),
        reasonNotes=notes,
        outputDigest=digest_body(payload),
    )


def consolidate_once(
    registry: ConsolidationRegistry,
    customer_id: uuid.UUID,
    candidate_run_id: uuid.UUID,
    proposals: Sequence[HypothesisProposalV2],
    *,
    strategy: ConsolidationStrategy = DEFAULT_STRATEGY,
    reason_notes: Sequence[str] = (),
) -> ConsolidationOut:
    """``consolidate`` guarded by ``registry``: a second call raises."""
    out = consolidate(
        customer_id,
        candidate_run_id,
        proposals,
        strategy=strategy,
        reason_notes=reason_notes,
    )
    registry.record(out)
    return out


__all__ = [
    "DEFAULT_STRATEGY",
    "STRATEGIES",
    "ConsolidationOut",
    "ConsolidationRegistry",
    "ConsolidationStrategy",
    "DuplicateConsolidation",
    "consolidate",
    "consolidate_once",
    "consolidation_key",
]
