"""Deterministic mock credibility proposer over a redacted excerpt."""

from __future__ import annotations

from app.integrations.admiralty_proposal_port.port import AdmiraltySuggestion


class MockAdmiraltyProposalPort:
    """Says 2 when the excerpt names indicators/TTPs, otherwise 4.

    It deliberately differs from the deterministic rule on reference-only
    reports, so tests can prove that the human decision, not the suggestion, is
    the stored final rating.
    """

    def __init__(self, credibility: str = "2") -> None:
        self._credibility = credibility
        self.calls: list[tuple[str, str]] = []

    def propose(self, item_digest: str, redacted_excerpt: str) -> AdmiraltySuggestion:
        self.calls.append((item_digest, redacted_excerpt))
        lowered = redacted_excerpt.lower()
        credibility = self._credibility if any(
            marker in lowered for marker in ("indicator", "ttp", "ioc", "observable")
        ) else "4"
        return AdmiraltySuggestion(
            credibility=credibility,
            rationale=(
                "Synthetic AI suggestion over a redacted excerpt; "
                f"item digest prefix {item_digest[:12]}."
            ),
        )


__all__ = ["MockAdmiraltyProposalPort"]
