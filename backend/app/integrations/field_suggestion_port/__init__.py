"""Provider-neutral field-suggestion port (M7-B). M7 ships the mock only.

The concrete mock lives in `mock_adapter` and imports the domain DTOs, so this
package initialiser stays free of that dependency to keep the import graph
acyclic.
"""

from __future__ import annotations

from app.integrations.field_suggestion_port.port import (
    MAX_EXCERPT,
    FieldSuggestionError,
    FieldSuggestionPort,
)

__all__ = [
    "MAX_EXCERPT",
    "FieldSuggestionError",
    "FieldSuggestionPort",
]
