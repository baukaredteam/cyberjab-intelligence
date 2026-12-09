"""Field-suggestion port: the only outbound edge of raw-log onboarding.

The interface is provider-neutral and socket-free in M7. A proposal is produced
from a **redacted** excerpt only; the caller redacts secrets, IPs and usernames
before calling `propose`. The M7 adapter is a deterministic mock backed by
synthetic fixtures, so no live model call exists in this slice.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from app.modules.customers.field_onboarding import FieldSuggestionSetIn

MAX_EXCERPT = 4000


class FieldSuggestionError(ValueError):
    """A bounded port refusal; the raw text stays out of the client envelope."""


@runtime_checkable
class FieldSuggestionPort(Protocol):
    """Proposes a bounded field set from a redacted excerpt."""

    def propose(
        self, redacted_excerpt: str, detected_format: str
    ) -> FieldSuggestionSetIn: ...


__all__ = [
    "MAX_EXCERPT",
    "FieldSuggestionError",
    "FieldSuggestionPort",
]
