"""Provider-agnostic intelligence port: documents, composite calls, vocabulary.

`RawDocument` carries bytes, never a normalized report: parsing and field
allowlisting are the operator's job (`app.operations.normalization`). The port
is a protocol so the operator service cannot depend on a concrete provider.

M4-D adds three provider facts the budget needs:

* `TerminalProviderError` — a refusal no retry or tool change can fix. The
  caller defers the job to the provider's Toronto reset window and must not
  reserve again. The message is server-log material only.
* `CompositeRequest`/`CompositeResponse` — one billed call covers at most
  `MAX_COMPOSITE_IDS` ids (threat batch, bulk CVE, one hunt aggregate). The
  caller records exactly one ledger row for the whole batch.
* `VocabularyCatalog` — a filter value must be validated against the provider's
  catalog *before* the call; an empty result from an unvalidated filter is not
  evidence of "no data".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from app.operations.errors import TerminalErrorCode

MAX_COMPOSITE_IDS = 20


class AdapterUnavailableError(Exception):
    """The provider could not return a document.

    The message is server-log material only; the operator client always sees a
    fixed, category-shaped answer.
    """


class TerminalProviderError(Exception):
    """A quota/entitlement refusal that retrying cannot resolve.

    `code` is one of the operator-only terminal codes; the raw provider text
    stays in `detail` for the server log and is never returned to a client.
    """

    def __init__(self, code: TerminalErrorCode, detail: str | None = None) -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail or code)


class ConfirmationRequiredError(Exception):
    """The provider wants a human `confirm` flag; never set it automatically."""

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail
        super().__init__(detail or "provider confirmation required")


class UnknownVocabularyValue(ValueError):
    """A filter value that is not in the provider catalog; the call was not made."""


class UnverifiedEmptyResult(ValueError):
    """An empty result whose vocabulary was never checked; it is not "no data"."""


@dataclass(frozen=True)
class RawDocument:
    """One fetched source document, before normalization."""

    document_key: str
    content: bytes


@dataclass(frozen=True)
class CompositeRequest:
    """One billed batch call; the whole batch counts as a single unit."""

    tool_family: str
    item_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not 1 <= len(self.item_ids) <= MAX_COMPOSITE_IDS:
            raise ValueError(
                f"{self.tool_family} takes 1..{MAX_COMPOSITE_IDS} ids, "
                f"got {len(self.item_ids)}"
            )
        if any(not item for item in self.item_ids):
            raise ValueError("composite ids must be non-empty")


@dataclass(frozen=True)
class CompositeResponse:
    """The aggregate answer of one composite call."""

    tool_family: str
    item_count: int
    content: bytes
    composite: bool = True


@dataclass(frozen=True)
class VocabularyCatalog:
    """The provider's closed value sets, one per filter dimension."""

    dimensions: Mapping[str, frozenset[str]]

    def validate(self, filters: Mapping[str, str]) -> None:
        """Reject unknown dimensions/values before any filtering happens."""
        unknown_dimensions = sorted(set(filters) - set(self.dimensions))
        if unknown_dimensions:
            raise UnknownVocabularyValue(
                f"unknown vocabulary dimensions: {', '.join(unknown_dimensions)}"
            )
        rejected = {
            dimension: value
            for dimension, value in filters.items()
            if value not in self.dimensions[dimension]
        }
        if rejected:
            rendered = ", ".join(
                f"{dimension}={value!r}" for dimension, value in sorted(rejected.items())
            )
            raise UnknownVocabularyValue(f"values outside the catalog: {rendered}")


def require_verified_empty(count: int, *, catalog_checked: bool) -> None:
    """An empty answer only means "no data" when the vocabulary was validated."""
    if count == 0 and not catalog_checked:
        raise UnverifiedEmptyResult(
            "an empty result was not proven against the provider vocabulary"
        )


class PrivateIntelligencePort(Protocol):
    """Fetches allowlisted documents and counts composite calls as one unit."""

    def fetch(self, document_key: str) -> RawDocument: ...

    def catalog(self) -> VocabularyCatalog: ...

    def search(self, filters: Mapping[str, str]) -> Sequence[str]: ...

    def get_threat(self, indicator_ids: Sequence[str]) -> CompositeResponse: ...

    def bulk_get_cves(self, cve_ids: Sequence[str]) -> CompositeResponse: ...

    def hunt(self, query: str) -> CompositeResponse: ...


__all__ = [
    "MAX_COMPOSITE_IDS",
    "AdapterUnavailableError",
    "CompositeRequest",
    "CompositeResponse",
    "ConfirmationRequiredError",
    "PrivateIntelligencePort",
    "RawDocument",
    "TerminalProviderError",
    "UnknownVocabularyValue",
    "UnverifiedEmptyResult",
    "VocabularyCatalog",
    "require_verified_empty",
]
