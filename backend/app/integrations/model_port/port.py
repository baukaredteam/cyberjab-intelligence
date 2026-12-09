"""Provider-neutral model port (M7-C). M7 ships the mock adapter only.

The domain passes a prompt **digest**, never raw text, and the adapter is the
only place a provider could ever be named. No live call exists in this slice:
the mock adapter is deterministic and socket-free.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from app.modules.agents.workers import BudgetLimits

MAX_COMPLETION = 2000


class ModelPortError(ValueError):
    """A bounded port refusal; the provider detail never reaches the analyst."""


@runtime_checkable
class ModelPort(Protocol):
    """Complete one bounded prompt digest under a budget."""

    def complete(self, prompt_digest: str, budget: BudgetLimits) -> str: ...


__all__ = ["MAX_COMPLETION", "ModelPort", "ModelPortError"]
