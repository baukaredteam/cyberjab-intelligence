"""Provider-agnostic document source shared by the intake service.

`RawDocument` carries bytes, never a normalized report: parsing and field
allowlisting are the operator's job (`app.operations.normalization`). The port
is a protocol so the operator service cannot depend on a concrete provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class AdapterUnavailableError(Exception):
    """The provider could not return a document.

    The message is server-log material only; the operator client always sees a
    fixed, category-shaped answer.
    """


@dataclass(frozen=True)
class RawDocument:
    """One fetched source document, before normalization."""

    document_key: str
    content: bytes


class PrivateIntelligencePort(Protocol):
    """Fetches one allowlisted document by key."""

    def fetch(self, document_key: str) -> RawDocument: ...
