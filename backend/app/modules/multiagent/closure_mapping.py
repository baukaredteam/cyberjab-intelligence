"""M15-06a: QRadar closure tokens mapped onto the M15-05a five closure codes.

A QRadar hunt result export carries its own closure/status vocabulary. This
module is the single, closed translation table from that vocabulary onto the
five canonical :data:`app.modules.multiagent.closures.ClosureCode` values and,
through them, onto the frozen legacy :data:`HuntVerdict`
(``SUPPORTED``/``REFUTED``/``INCONCLUSIVE``). It imports the M15-05a codes and
mapping as-is and changes nothing in them.

The table is *closed*: a token that is not listed is refused with
:class:`UnknownClosureCode` rather than guessed, so an unfamiliar QRadar status
can never silently become a covered verdict. The module is pure: it reads a
string and returns an enum member; it opens no connection and stores nothing.
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict

from app.modules.harness.contracts import HuntVerdict
from app.modules.multiagent.closures import (
    CLOSURE_CODES,
    ClosureCode,
    legacy_verdict,
)

# Raw QRadar closure/status token -> canonical closure code. Every canonical
# code is reachable (see ``reachable_closure_codes``); several QRadar spellings
# collapse onto the same code, which is what makes the mapping total and
# deterministic instead of case-by-case.
QRADAR_CLOSURE_CODES: Final[dict[str, ClosureCode]] = {
    "FINDINGS": "closed_findings",
    "TRUE_POSITIVE": "closed_findings",
    "FALSE_POSITIVE": "closed_negative",
    "NON_ISSUE": "closed_negative",
    "NO_TELEMETRY": "blocked_telemetry",
    "TELEMETRY_GAP": "blocked_telemetry",
    "NO_FINDINGS": "negative_unverified",
    "UNCONTROLLED": "negative_unverified",
    "NOT_RUN": "unfeasible",
    "UNSUPPORTED": "unfeasible",
}


class UnknownClosureCode(ValueError):
    """A QRadar closure token outside the closed mapping table."""


class ClosureMappingOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rawCode: str
    closureCode: ClosureCode
    legacyVerdict: HuntVerdict


def normalize_closure_token(raw: str) -> str:
    """Fold a raw QRadar token to its canonical lookup form (trim + upper)."""
    return raw.strip().upper()


def is_known_closure_token(raw: str) -> bool:
    return normalize_closure_token(raw) in QRADAR_CLOSURE_CODES


def map_closure_code(raw: str) -> ClosureCode:
    token = normalize_closure_token(raw)
    try:
        return QRADAR_CLOSURE_CODES[token]
    except KeyError:
        raise UnknownClosureCode(f"unknown QRadar closure code: {raw!r}") from None


def map_to_legacy_verdict(raw: str) -> HuntVerdict:
    return legacy_verdict(map_closure_code(raw))


def map_closure(raw: str) -> ClosureMappingOut:
    """Bind a raw token to its canonical code and legacy verdict, deterministically."""
    code = map_closure_code(raw)
    return ClosureMappingOut(
        rawCode=normalize_closure_token(raw),
        closureCode=code,
        legacyVerdict=legacy_verdict(code),
    )


def reachable_closure_codes() -> frozenset[ClosureCode]:
    """The canonical codes the table can produce; equals all five by construction."""
    return frozenset(QRADAR_CLOSURE_CODES.values())


__all__ = [
    "CLOSURE_CODES",
    "QRADAR_CLOSURE_CODES",
    "ClosureMappingOut",
    "UnknownClosureCode",
    "is_known_closure_token",
    "map_closure",
    "map_closure_code",
    "map_to_legacy_verdict",
    "normalize_closure_token",
    "reachable_closure_codes",
]
