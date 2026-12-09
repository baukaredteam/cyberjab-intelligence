"""Admiralty credibility proposal port: a suggestion, never a decision.

The port sees only a redacted excerpt and the item digest, so the AI adapter can
never rewrite the source reliability (that value is deterministic configuration)
and never records the final rating. M7 ships the mock only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

ProposedBy = Literal["rule", "ai"]


@dataclass(frozen=True)
class AdmiraltySuggestion:
    """One bounded AI credibility suggestion with a rationale."""

    credibility: str
    rationale: str


class AdmiraltyProposalPort(Protocol):
    def propose(self, item_digest: str, redacted_excerpt: str) -> AdmiraltySuggestion: ...


__all__ = ["AdmiraltyProposalPort", "AdmiraltySuggestion", "ProposedBy"]
