"""Synthetic, socket-free intelligence port for hypothesis generation (M6-R4-C).

The port keeps the form the generator needs (`get_threat`, `search_threats`) and
returns only three checked-in synthetic snippets. There is no network call, no
credential and no provider-specific name here: the neutral module name and the
synthetic corpus keep provider details out of the analyst modules.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

MAX_ID = 64
MAX_QUERY = 120
MAX_SUMMARY = 400


@dataclass(frozen=True)
class ThreatSnippet:
    """One bounded synthetic technique snippet; never a live provider record."""

    id: str
    tacticTechnique: str
    summary: str


class IntelPort(Protocol):
    """The generator's only view of technique context."""

    def get_threat(self, threat_id: str) -> ThreatSnippet: ...

    def search_threats(self, query: str) -> Sequence[ThreatSnippet]: ...


_SYNTHETIC_THREATS: tuple[ThreatSnippet, ...] = (
    ThreatSnippet(
        id="synthetic-ttp-1",
        tacticTechnique="T1059",
        summary="PowerShell child process started from an office document",
    ),
    ThreatSnippet(
        id="synthetic-ttp-2",
        tacticTechnique="T1059",
        summary="Encoded command appears in a process command line",
    ),
    ThreatSnippet(
        id="synthetic-ttp-3",
        tacticTechnique="T1078",
        summary="User authenticated from an unusual autonomous system",
    ),
)


class MockIntelPort:
    """Deterministic lookups over the synthetic corpus; never opens a socket."""

    def get_threat(self, threat_id: str) -> ThreatSnippet:
        if not threat_id or len(threat_id) > MAX_ID:
            raise KeyError(threat_id)
        for snippet in _SYNTHETIC_THREATS:
            if snippet.id == threat_id:
                return snippet
        raise KeyError(threat_id)

    def search_threats(self, query: str) -> Sequence[ThreatSnippet]:
        normalized = " ".join(query.split()).casefold()
        if not normalized:
            raise ValueError("threat search needs a non-empty query")
        if len(query) > MAX_QUERY:
            raise ValueError("threat search query exceeds the bounded length")
        technique = normalized.upper()
        matches = [
            snippet
            for snippet in _SYNTHETIC_THREATS
            if snippet.tacticTechnique.upper() == technique
            or normalized in snippet.summary.casefold()
            or normalized in snippet.id.casefold()
        ]
        return tuple(sorted(matches, key=lambda snippet: snippet.id))


__all__ = ["IntelPort", "MockIntelPort", "ThreatSnippet"]
