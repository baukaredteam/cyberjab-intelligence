"""Deterministic development adapter over the checked-in report fixtures.

There is no network call and no configuration: the adapter maps a fixed
allowlist of document keys to files in `fixtures/reports`. `with-unknown-keys`
is R1 plus extra top-level fields, so the normalizer's field allowlist and the
digest are exercised without inventing a second corpus.
"""

from __future__ import annotations

from pathlib import Path

from app.integrations.intelligence_port.port import (
    AdapterUnavailableError,
    RawDocument,
)

FIXTURES_ROOT = Path(__file__).resolve().parents[4] / "fixtures" / "reports"

ALLOWED_DOCUMENT_KEYS = ("R1", "R2", "with-unknown-keys")

_FIXTURE_BY_KEY = {
    "R1": "R1.yaml",
    "R2": "R2.yaml",
    "with-unknown-keys": "R1.yaml",
}

# Unknown keys are deliberately valid YAML attached to an allowlisted report;
# only the seven normalized fields may survive.
_UNKNOWN_KEYS = b"""
provider_hint: synthetic-adapter
provider_metadata:
  region: test
  retention_days: 90
"""


class MockIntelligenceAdapter:
    """Reads an allowlisted fixture; every failure is a provider-unavailable."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root or FIXTURES_ROOT

    def fetch(self, document_key: str) -> RawDocument:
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
