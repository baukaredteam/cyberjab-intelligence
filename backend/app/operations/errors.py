"""Operator budget error taxonomy for terminal provider refusals.

A terminal refusal means the provider will not serve the call until its own
quota window rolls over; retrying, switching tools or re-reserving cannot help.
The codes are operator-only: they never reach the analyst contract, and the
frozen operator DTO still reports the coarse `BUDGET_EXHAUSTED` category.

`NONE` is the absence of a terminal error on a ledger row; it is not an error
code, so both helpers answer `False` for it.
"""

from __future__ import annotations

from typing import Final, Literal, TypeAlias, cast, get_args

TerminalErrorCode: TypeAlias = Literal[
    "CREDITS_REQUIRED",
    "API_CAP_REACHED",
    "FREE_MCP_LIMIT_REACHED",
    "FREE_MCP_TOOL_EXCLUDED",
]
TerminalError: TypeAlias = Literal[
    "CREDITS_REQUIRED",
    "API_CAP_REACHED",
    "FREE_MCP_LIMIT_REACHED",
    "FREE_MCP_TOOL_EXCLUDED",
    "NONE",
]

TERMINAL_ERROR_CODES: Final[frozenset[str]] = frozenset(get_args(TerminalErrorCode))
TERMINAL_ERROR_VALUES: Final[frozenset[str]] = frozenset(get_args(TerminalError))
NO_TERMINAL_ERROR: Final = "NONE"

# The 0029 CHECK closes the set; the API category mapping keeps the frozen
# operator contract (`ErrorCategory` has no terminal codes).
OPERATOR_CATEGORY: Final = "BUDGET_EXHAUSTED"
RESET_TIMEZONE: Final = "America/Toronto"


def is_terminal_error(code: str | None) -> bool:
    """True only for the four terminal codes; `None`/`NONE` are not errors."""
    return code in TERMINAL_ERROR_CODES


def is_retryable(code: str | None) -> bool:
    """A terminal refusal is never retryable; every other value is not terminal."""
    return not is_terminal_error(code)


def require_terminal_code(code: str) -> TerminalErrorCode:
    """Reject an unknown code before it reaches the closed CHECK."""
    if code not in TERMINAL_ERROR_CODES:
        raise ValueError(f"unknown terminal error code: {code!r}")
    return cast(TerminalErrorCode, code)
