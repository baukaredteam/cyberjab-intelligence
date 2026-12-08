"""Deterministic development adapter over the checked-in report fixtures.

There is no network call and no configuration: the adapter maps a fixed
allowlist of document keys to files in `fixtures/reports`. `with-unknown-keys`
is R1 plus extra top-level fields, so the normalizer's field allowlist and the
digest are exercised without inventing a second corpus.

M4-D adds synthetic, socket-free fixtures for the operator budget:

* terminal keys raise `TerminalProviderError` with one of the closed codes;
* composite tools return the same aggregate for any 1..20 ids and are billed
  as one call by `app.operations.budget.reserve_composite`;
* `catalog()`/`search()` validate a filter against the closed vocabulary before
  any filtering, so an empty result is never mistaken for "no data";
* `confirmation_gated()` refuses unless the caller passes an explicit
  `confirm=True`; nothing here flips that flag on its own.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from app.integrations.intelligence_port.port import (
    MAX_COMPOSITE_IDS,
    AdapterUnavailableError,
    CompositeRequest,
    CompositeResponse,
    ConfirmationRequiredError,
    RawDocument,
    TerminalProviderError,
    VocabularyCatalog,
)
from app.operations.errors import TerminalErrorCode

FIXTURES_ROOT = Path(__file__).resolve().parents[4] / "fixtures" / "reports"

_FIXTURE_BY_KEY = {
    "R1": "R1.yaml",
    "R2": "R2.yaml",
    "with-unknown-keys": "R1.yaml",
}

# Synthetic refusals; no document is ever read for these keys.
_TERMINAL_BY_KEY: dict[str, TerminalErrorCode] = {
    "terminal-credits-required": "CREDITS_REQUIRED",
    "terminal-api-cap-reached": "API_CAP_REACHED",
    "terminal-free-mcp-limit": "FREE_MCP_LIMIT_REACHED",
    "terminal-free-mcp-excluded": "FREE_MCP_TOOL_EXCLUDED",
}

# Unknown keys are deliberately valid YAML attached to an allowlisted report;
# only the seven normalized fields may survive.
_UNKNOWN_KEYS = b"""
provider_hint: synthetic-adapter
provider_metadata:
  region: test
  retention_days: 90
"""

_SYNTHETIC_CATALOG = VocabularyCatalog(
    dimensions={
        "category": frozenset({"malware", "phishing", "infrastructure"}),
        "severity": frozenset({"low", "medium", "high"}),
        "status": frozenset({"active", "inactive"}),
        "type": frozenset({"ip", "domain", "hash"}),
        "engine": frozenset({"core"}),
    }
)

# A tiny closed corpus so a valid filter can still legitimately return nothing.
_SYNTHETIC_RECORDS: tuple[Mapping[str, str], ...] = (
    {
        "id": "synthetic-1",
        "category": "malware",
        "severity": "high",
        "status": "active",
        "type": "hash",
        "engine": "core",
    },
    {
        "id": "synthetic-2",
        "category": "infrastructure",
        "severity": "low",
        "status": "active",
        "type": "ip",
        "engine": "core",
    },
)


class MockIntelligenceAdapter:
    """Reads an allowlisted fixture; every failure is a provider-shaped error."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root or FIXTURES_ROOT

    def fetch(self, document_key: str) -> RawDocument:
        terminal = _TERMINAL_BY_KEY.get(document_key)
        if terminal is not None:
            # The detail stays in the server log; the code is the only durable
            # fact the caller records.
            raise TerminalProviderError(
                terminal, f"synthetic terminal refusal for {document_key!r}"
            )
        fixture = _FIXTURE_BY_KEY.get(document_key)
        if fixture is None:
            raise AdapterUnavailableError(
                f"document {document_key!r} is not in the mock allowlist"
            )
        path = self._root / fixture
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise AdapterUnavailableError(f"cannot read {path.name}: {exc}") from exc
        if document_key == "with-unknown-keys":
            content = content + _UNKNOWN_KEYS
        return RawDocument(document_key=document_key, content=content)

    def catalog(self) -> VocabularyCatalog:
        return _SYNTHETIC_CATALOG

    def search(self, filters: Mapping[str, str]) -> Sequence[str]:
        """Validate first, then filter; an unknown value never returns empty."""
        self.catalog().validate(filters)
        matches = [
            str(record["id"])
            for record in _SYNTHETIC_RECORDS
            if all(record.get(key) == value for key, value in filters.items())
        ]
        return matches

    def get_threat(self, indicator_ids: Sequence[str]) -> CompositeResponse:
        return self._composite("get_threat", indicator_ids)

    def bulk_get_cves(self, cve_ids: Sequence[str]) -> CompositeResponse:
        return self._composite("bulk_get_cves", cve_ids)

    def hunt(self, query: str) -> CompositeResponse:
        if not query.strip():
            raise ValueError("hunt needs a non-empty query")
        return self._composite("hunt", (query,))

    def confirmation_gated(self, *, confirm: bool = False) -> bytes:
        """A provider operation that needs an explicit human confirmation."""
        if not confirm:
            raise ConfirmationRequiredError("a human must set confirm=true")
        return b'{"confirmed": true}'

    @staticmethod
    def _composite(
        tool_family: str, item_ids: Sequence[str]
    ) -> CompositeResponse:
        request = CompositeRequest(tool_family, tuple(item_ids))
        content = json.dumps(
            {
                "tool_family": request.tool_family,
                "items": list(request.item_ids[:MAX_COMPOSITE_IDS]),
                "composite": True,
            },
            sort_keys=True,
        ).encode()
        return CompositeResponse(
            tool_family=request.tool_family,
            item_count=len(request.item_ids),
            content=content,
        )
