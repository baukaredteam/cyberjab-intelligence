"""Deterministic, socket-free model adapter used by the M7-C runner.

It records the digest and budget of each call so a test can prove the domain
passed data, not instructions, and it never imports a provider SDK or opens a
connection.
"""

from __future__ import annotations

from app.integrations.model_port.port import MAX_COMPLETION
from app.modules.agents.workers import BudgetLimits


class MockModelPort:
    """A local mock: the completion is a pure function of the digest."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def complete(self, prompt_digest: str, budget: BudgetLimits) -> str:
        self.calls.append((prompt_digest, budget.maxTokens))
        if budget.maxTokens < 1:
            return ""
        return f"mock-completion:{prompt_digest[:16]}"[:MAX_COMPLETION]


__all__ = ["MockModelPort"]
