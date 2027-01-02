"""M15-05a positive control: ``hunt = selector AND discriminator``, ``control = selector``.

A hunt hypothesis is only falsifiable when the negative is *controlled*: the
narrow hunt query is run together with a broad control that is the selector
alone, on the **same** log source and the **same** time window. If the control
returns baseline rows but the hunt returns none, the negative is a real
observation; if there is no control (or the control is empty too) the data
source itself may be dark and the negative stays unverified (see ``closures``).

``HuntControlPair`` is a closed contract that carries the two AQL strings plus
the declared ``sourceId`` and ``window``; its validator parses both queries and
refuses a pair whose queries disagree on the source or the window. The pair
checker additionally proves ``control`` is exactly the selector of ``hunt`` and
that both queries pass the M15-04a static check against the approved inventory.
This module is pure: it parses strings and never opens a connection.
"""

from __future__ import annotations

import re
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.hunting.aql_parser import (
    AndPredicate,
    AqlQuery,
    AqlSyntaxError,
    FieldPredicate,
    NotPredicate,
    Predicate,
    format_window,
    parse_aql,
)
from app.modules.hunting.aql_static_check import (
    ClosedFieldSchema,
    static_check_aql_extended,
)

# The approved field that scopes a query to one log source; the builder writes
# it as ``<SOURCE_FIELD_NAME> = '<sourceId>'`` and the pair validator reads it
# back, so "the same source" is a checked invariant, not a convention.
SOURCE_FIELD_NAME: Final[str] = "logsourceid"
DEFAULT_LIMIT: Final[int] = 1000
MAX_LIMIT: Final[int] = 10_000
_SOURCE_ID = re.compile(r"^[^\s'\"\\;]{1,200}$")

HUNT_AQL_INVALID: Final[str] = "HUNT_AQL_INVALID"
CONTROL_AQL_INVALID: Final[str] = "CONTROL_AQL_INVALID"
CONTROL_NOT_SELECTOR: Final[str] = "CONTROL_NOT_SELECTOR"

CheckStatus = Literal["PASS", "FAIL"]


def _parse(query: str) -> AqlQuery:
    try:
        return parse_aql(query)
    except (AqlSyntaxError, RecursionError) as exc:
        raise ValueError(str(exc) or "AQL_DEPTH_LIMIT: recursion limit") from exc


def _collect_field_predicates(predicate: Predicate | None) -> list[FieldPredicate]:
    if predicate is None:
        return []
    if isinstance(predicate, FieldPredicate):
        return [predicate]
    if isinstance(predicate, NotPredicate):
        return _collect_field_predicates(predicate.operand)
    collected: list[FieldPredicate] = []
    for operand in predicate.operands:
        collected.extend(_collect_field_predicates(operand))
    return collected


def _source_of(query: AqlQuery) -> str:
    """The single log-source predicate of a query, or raise when it is not one."""
    matches = [
        item
        for item in _collect_field_predicates(query.predicate)
        if item.field.name.casefold() == SOURCE_FIELD_NAME
        and item.operator == "="
        and len(item.values) == 1
    ]
    if len(matches) != 1:
        raise ValueError(f"a query must scope exactly one {SOURCE_FIELD_NAME}")
    return str(matches[0].values[0])


def _operands(predicate: Predicate | None) -> tuple[Predicate, ...]:
    if predicate is None:
        return ()
    if isinstance(predicate, AndPredicate):
        return predicate.operands
    return (predicate,)


def _control_is_selector(
    hunt: tuple[Predicate, ...], control: tuple[Predicate, ...]
) -> bool:
    if len(hunt) != len(control) + 1:
        return False
    remaining = list(hunt)
    for operand in control:
        if operand not in remaining:
            return False
        remaining.remove(operand)
    return len(remaining) == 1


class HuntControlPair(BaseModel):
    """The two AQL strings of one hunt, their source and their shared window."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    huntAql: str = Field(min_length=1, max_length=20_000)
    controlAql: str = Field(min_length=1, max_length=20_000)
    sourceId: str = Field(min_length=1, max_length=200)
    window: str = Field(min_length=1, max_length=120)

    @field_validator("sourceId")
    @classmethod
    def _safe_source_id(cls, value: str) -> str:
        if not _SOURCE_ID.fullmatch(value):
            raise ValueError("sourceId must not carry quotes or separators")
        return value

    @model_validator(mode="after")
    def _same_source_and_window(self) -> Self:
        hunt = _parse(self.huntAql)
        control = _parse(self.controlAql)
        hunt_window = format_window(hunt.window)
        if hunt_window != format_window(control.window):
            raise ValueError("hunt and control must use the same window")
        if hunt_window != self.window:
            raise ValueError("declared window does not match the queries")
        if _source_of(hunt) != self.sourceId or _source_of(control) != self.sourceId:
            raise ValueError("hunt and control must scope the same source")
        return self


class HuntControlCheckResult(BaseModel):
    """The pair checker's outcome; ``PASS`` requires a valid selector/discriminator pair."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: CheckStatus
    sourceId: str
    window: str
    discriminatorFields: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


def build_hunt_control_pair(
    *,
    source_id: str,
    window: str,
    selector: str,
    discriminator: str,
    limit: int = DEFAULT_LIMIT,
) -> HuntControlPair:
    """Build ``hunt = selector AND discriminator`` and ``control = selector``.

    Both queries are scoped to ``source_id`` and use ``window``; the selector and
    the discriminator are grouped so their internal ``AND``/``OR`` structure is
    preserved in the parsed AST.
    """
    if not selector.strip() or not discriminator.strip():
        raise ValueError("selector and discriminator are required")
    if limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    source = f"{SOURCE_FIELD_NAME} = '{source_id}'"
    control = (
        f"SELECT * FROM events WHERE {source} AND ({selector}) {window} LIMIT {limit}"
    )
    hunt = (
        f"SELECT * FROM events WHERE {source} AND ({selector}) "
        f"AND ({discriminator}) {window} LIMIT {limit}"
    )
    return HuntControlPair(
        huntAql=hunt, controlAql=control, sourceId=source_id, window=window
    )


def check_hunt_control_pair(
    pair: HuntControlPair, schema: ClosedFieldSchema
) -> HuntControlCheckResult:
    """Prove ``control`` is the selector of ``hunt`` and both pass the static check."""
    errors: list[str] = []

    hunt_check = static_check_aql_extended(pair.huntAql, schema)
    control_check = static_check_aql_extended(pair.controlAql, schema)
    if hunt_check.status != "PASS":
        errors.append(HUNT_AQL_INVALID)
        errors.extend(hunt_check.errors)
    if control_check.status != "PASS":
        errors.append(CONTROL_AQL_INVALID)
        errors.extend(control_check.errors)

    hunt_operands = _operands(_parse(pair.huntAql).predicate)
    control_operands = _operands(_parse(pair.controlAql).predicate)
    if not _control_is_selector(hunt_operands, control_operands):
        errors.append(CONTROL_NOT_SELECTOR)

    discriminator_fields: list[str] = []
    remaining = list(hunt_operands)
    for operand in control_operands:
        if operand in remaining:
            remaining.remove(operand)
    if len(remaining) == 1:
        for item in _collect_field_predicates(remaining[0]):
            if item.field.name not in discriminator_fields:
                discriminator_fields.append(item.field.name)

    return HuntControlCheckResult(
        status="FAIL" if errors else "PASS",
        sourceId=pair.sourceId,
        window=pair.window,
        discriminatorFields=tuple(discriminator_fields),
        errors=tuple(errors),
    )


__all__ = [
    "CONTROL_AQL_INVALID",
    "CONTROL_NOT_SELECTOR",
    "DEFAULT_LIMIT",
    "HUNT_AQL_INVALID",
    "MAX_LIMIT",
    "SOURCE_FIELD_NAME",
    "CheckStatus",
    "HuntControlCheckResult",
    "HuntControlPair",
    "build_hunt_control_pair",
    "check_hunt_control_pair",
]
