"""Code-only evidence quotes for hunt hypothesis cards (A-3).

The model never writes a quote. A deterministic locator picks verbatim
sentences from the authorized report revision text and every candidate is
checked by exact substring membership in that same text. The scoped search
index is never consulted: it has no producer for feed revisions and ranking is
not proof. Nothing here opens a socket or touches the database.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence

from app.modules.hunting.contracts import HuntEvidenceQuote

MAX_QUOTE = 2000
DEFAULT_QUOTE_LIMIT = 3


class MissingVerifiedEvidence(ValueError):
    """No verbatim quote from the report revision could be verified."""


def _raw_sentence_spans(document: str) -> Iterator[tuple[int, int]]:
    length = len(document)
    start = 0
    index = 0
    while index < length:
        char = document[index]
        if char == "\n":
            yield start, index
            index += 1
            start = index
            continue
        if char in ".!?":
            end = index
            while end < length and document[end] in ".!?":
                end += 1
            if end == length or document[end].isspace():
                yield start, end
                index = end
                start = index
                continue
            index = end
            continue
        index += 1
    if start < length:
        yield start, length


def split_sentences(document: str) -> tuple[str, ...]:
    """Verbatim sentences in document order; whitespace only is trimmed."""
    sentences: list[str] = []
    for raw_start, raw_end in _raw_sentence_spans(document):
        start = raw_start
        end = raw_end
        while start < end and document[start].isspace():
            start += 1
        while end > start and document[end - 1].isspace():
            end -= 1
        if end > start:
            sentences.append(document[start:end])
    return tuple(sentences)


def verify_quote(document: object, quote: object) -> bool:
    """Exact substring membership only; no case folding or whitespace changes."""
    if not isinstance(document, str) or not isinstance(quote, str):
        return False
    if not quote.strip():
        return False
    if len(quote) > MAX_QUOTE:
        return False
    return quote in document


def build_verified_quote(
    document: str,
    quote: str,
    *,
    report_revision_id: uuid.UUID,
    report_digest: str,
) -> HuntEvidenceQuote | None:
    """Return a verified quote only when the exact text exists in the revision."""
    if not verify_quote(document, quote):
        return None
    return HuntEvidenceQuote(
        quote=quote,
        reportRevisionId=report_revision_id,
        reportDigest=report_digest,
        verified=True,
    )


def locate_sentences(
    document: str,
    *,
    technique_id: str,
    anchors: Sequence[str] = (),
    limit: int = DEFAULT_QUOTE_LIMIT,
) -> tuple[str, ...]:
    """Deterministic locator: verbatim sentences naming the technique or anchor."""
    needles = {technique_id.casefold()}
    base = technique_id.split(".", 1)[0].casefold()
    if base:
        needles.add(base)
    for anchor in anchors:
        cleaned = " ".join(anchor.split()).casefold()
        if cleaned:
            needles.add(cleaned)
    needles.discard("")
    if not needles or limit < 1:
        return ()
    located: list[str] = []
    seen: set[str] = set()
    for sentence in split_sentences(document):
        if len(sentence) > MAX_QUOTE:
            continue
        folded = sentence.casefold()
        if not any(needle in folded for needle in needles):
            continue
        if sentence in seen:
            continue
        seen.add(sentence)
        located.append(sentence)
        if len(located) >= limit:
            break
    return tuple(located)


def extract_verified_evidence(
    document: str,
    *,
    report_revision_id: uuid.UUID,
    report_digest: str,
    technique_id: str,
    anchors: Sequence[str] = (),
    limit: int = DEFAULT_QUOTE_LIMIT,
) -> tuple[HuntEvidenceQuote, ...]:
    """Locate sentences by code and keep only those verified verbatim."""
    quotes: list[HuntEvidenceQuote] = []
    for sentence in locate_sentences(
        document, technique_id=technique_id, anchors=anchors, limit=limit
    ):
        verified = build_verified_quote(
            document,
            sentence,
            report_revision_id=report_revision_id,
            report_digest=report_digest,
        )
        if verified is not None:
            quotes.append(verified)
    return tuple(quotes)


__all__ = [
    "DEFAULT_QUOTE_LIMIT",
    "MAX_QUOTE",
    "MissingVerifiedEvidence",
    "build_verified_quote",
    "extract_verified_evidence",
    "locate_sentences",
    "split_sentences",
    "verify_quote",
]
