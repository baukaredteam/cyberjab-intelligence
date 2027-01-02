"""Static AQL check against the approved customer field inventory.

This module is a pure parser over one draft query string. It never opens a
connection and never runs the query. ``static_check_aql`` returns ``PASS`` only
when the query is one read-only ``SELECT * FROM events WHERE ...`` statement
whose grammar is in the closed subset below and every referenced field is an
exact member of the closed field schema built from the approved hunt log
inventory:

* boolean predicates over field comparisons
* ``=``, ``!=``, ``<>``, ``<``, ``<=``, ``>``, ``>=`` against a literal
* ``LIKE``, ``ILIKE``, ``IMATCHES`` with a string literal
* ``IN (...)`` and ``NOT IN (...)`` with a non-empty literal list
* ``BETWEEN ... AND ...``, ``IS NULL`` and ``IS NOT NULL``

Anything else (other tables, other selected columns, multiple statements,
comments, function calls, subqueries) fails with a bounded error list.

``static_check_aql_extended`` is the M15-04a checker: it parses the wider
read-only grammar in :mod:`app.modules.hunting.aql_parser` (field list, ``LAST``
or ``START``/``STOP`` window, ``GROUP BY``, ``ORDER BY``, a bounded ``LIMIT``,
``QIDNAME``/``LOGSOURCETYPENAME``/``LOGSOURCENAME``/``UTF8``/``COUNT`` and
double-quoted custom properties), requires the time window and — except for an
aggregate query (``GROUP BY`` with ``COUNT``) — the ``LIMIT``, and checks every
field against the same closed inventory. The four QRadar system fields
(``devicetype``, ``logsourceid``, ``qid``, ``payload``) are the only names
allowed outside that inventory, and only as the fixed argument of their own
system function, on either side of a predicate or in ``GROUP BY``. It is
static-only and never runs a query; the base ``static_check_aql`` above is left
unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.hunting.aql_parser import (
    MAX_AQL_DEPTH,
    MAX_AQL_TOKENS,
    AndPredicate,
    AqlQuery,
    AqlSyntaxError,
    FieldPredicate,
    FunctionCall,
    FunctionPredicate,
    NotPredicate,
    OrPredicate,
    Predicate,
    format_window,
    parse_aql,
)
from app.modules.hunting.aql_parser import Field as AqlField
from app.modules.hunting.contracts import AqlStaticCheck
from app.modules.hunting.log_onboarding import HuntLogStructureOut

AqlFieldType = Literal[
    "ip", "int", "long", "keyword", "text", "boolean", "timestamp", "enum"
]
_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,119}$")
_TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<string>'(?:[^']|'')*')"
    r"|(?P<number>-?\d+(?:\.\d+)?)"
    r"|(?P<op><=|>=|!=|<>|[=<>(),*])"
    r"|(?P<ident>[A-Za-z_][A-Za-z0-9_.-]*)"
    r")"
)
_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "SELECT",
        "FROM",
        "WHERE",
        "AND",
        "OR",
        "NOT",
        "IN",
        "LIKE",
        "ILIKE",
        "IMATCHES",
        "IS",
        "NULL",
        "BETWEEN",
        "TRUE",
        "FALSE",
    }
)
_COMPARISONS: Final[frozenset[str]] = frozenset(
    {"=", "!=", "<>", "<", "<=", ">", ">="}
)
_STRING_OPERATORS: Final[frozenset[str]] = frozenset({"LIKE", "ILIKE", "IMATCHES"})


class ClosedField(BaseModel):
    """One approved QRadar field with its inventory type."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=120, pattern=_FIELD_NAME.pattern)
    type: AqlFieldType


class ClosedFieldSchema(BaseModel):
    """The closed set of QRadar field names allowed in a draft query."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fields: tuple[ClosedField, ...] = Field(min_length=1, max_length=500)

    @field_validator("fields")
    @classmethod
    def _unique_names(cls, values: tuple[ClosedField, ...]) -> tuple[ClosedField, ...]:
        seen: set[str] = set()
        for field in values:
            folded = field.name.casefold()
            if folded in seen:
                raise ValueError("field names must be unique (case-insensitive)")
            seen.add(folded)
        return values

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(field.name for field in self.fields)


class AqlStaticCheckResult(BaseModel):
    """Static-check outcome; PASS requires no errors and no unknown fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: AqlStaticCheck
    fields: tuple[str, ...] = ()
    unknownFields: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


def closed_schema(structure: HuntLogStructureOut) -> ClosedFieldSchema:
    """Build the closed field schema from one approved hunt log structure."""
    return ClosedFieldSchema(
        fields=tuple(
            ClosedField(name=field.name, type=field.type) for field in structure.fields
        )
    )


class _Token:
    __slots__ = ("kind", "value")

    def __init__(self, kind: str, value: str) -> None:
        self.kind = kind
        self.value = value


def _tokenize(query: str) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    length = len(query)
    while position < length:
        match = _TOKEN.match(query, position)
        if match is None:
            if not query[position:].strip():
                break
            raise AqlSyntaxError(f"unexpected character at offset {position}")
        kind = match.lastgroup
        assert kind is not None
        tokens.append(_Token(kind, match.group(kind)))
        if len(tokens) > MAX_AQL_TOKENS:
            raise AqlSyntaxError(
                f"AQL_TOKEN_LIMIT: query exceeds {MAX_AQL_TOKENS} tokens"
            )
        position = match.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token], schema_names: frozenset[str]) -> None:
        self._tokens = tokens
        self._index = 0
        self._schema = schema_names
        self.fields: list[str] = []
        self.unknown: list[str] = []
        self._depth = 0

    def _enter(self) -> None:
        self._depth += 1
        if self._depth > MAX_AQL_DEPTH:
            raise AqlSyntaxError(
                f"AQL_DEPTH_LIMIT: query nesting exceeds {MAX_AQL_DEPTH}"
            )

    def _leave(self) -> None:
        self._depth -= 1

    def _peek(self) -> _Token | None:
        if self._index >= len(self._tokens):
            return None
        return self._tokens[self._index]

    def _advance(self) -> _Token:
        token = self._peek()
        if token is None:
            raise AqlSyntaxError("unexpected end of query")
        self._index += 1
        return token

    def _match_op(self, value: str) -> bool:
        token = self._peek()
        if token is not None and token.kind == "op" and token.value == value:
            self._index += 1
            return True
        return False

    def _expect_op(self, value: str) -> None:
        if not self._match_op(value):
            raise AqlSyntaxError(f"expected {value!r}")

    def _match_kw(self, keyword: str) -> bool:
        token = self._peek()
        if (
            token is not None
            and token.kind == "ident"
            and token.value.upper() == keyword
        ):
            self._index += 1
            return True
        return False

    def _expect_kw(self, keyword: str) -> None:
        if not self._match_kw(keyword):
            raise AqlSyntaxError(f"expected {keyword}")

    def parse(self) -> None:
        self._expect_kw("SELECT")
        self._expect_op("*")
        self._expect_kw("FROM")
        table = self._advance()
        if table.kind != "ident" or table.value.lower() != "events":
            raise AqlSyntaxError("only FROM events is allowed")
        self._expect_kw("WHERE")
        if self._peek() is None:
            raise AqlSyntaxError("WHERE predicate is required")
        self._parse_or()
        remaining = self._peek()
        if remaining is not None:
            raise AqlSyntaxError(f"unexpected token {remaining.value!r}")

    def _parse_or(self) -> None:
        self._parse_and()
        while self._match_kw("OR"):
            self._parse_and()

    def _parse_and(self) -> None:
        self._parse_not()
        while self._match_kw("AND"):
            self._parse_not()

    def _parse_not(self) -> None:
        if self._match_kw("NOT"):
            self._enter()
            try:
                self._parse_not()
            finally:
                self._leave()
            return
        self._parse_primary()

    def _parse_primary(self) -> None:
        if self._match_op("("):
            self._enter()
            try:
                self._parse_or()
                self._expect_op(")")
            finally:
                self._leave()
            return
        token = self._peek()
        if token is None or token.kind != "ident":
            raise AqlSyntaxError("expected a field predicate")
        if token.value.upper() in _KEYWORDS:
            raise AqlSyntaxError(f"keyword {token.value!r} cannot be a field name")
        self._index += 1
        self._record_field(token.value)
        self._parse_field_predicate(token.value)

    def _record_field(self, name: str) -> None:
        if name not in self.fields:
            self.fields.append(name)
        if name not in self._schema and name not in self.unknown:
            self.unknown.append(name)

    def _parse_field_predicate(self, field: str) -> None:
        token = self._peek()
        if token is None:
            raise AqlSyntaxError(f"field {field!r} has no predicate operator")
        if token.kind == "op" and token.value in _COMPARISONS:
            self._index += 1
            self._parse_literal()
            return
        if token.kind != "ident":
            raise AqlSyntaxError(f"unsupported operator after field {field!r}")
        keyword = token.value.upper()
        if keyword in _STRING_OPERATORS:
            self._index += 1
            self._parse_string_literal()
            return
        if keyword == "IN":
            self._index += 1
            self._parse_in_list()
            return
        if keyword == "NOT":
            self._index += 1
            operator = self._peek()
            if operator is None or operator.kind != "ident":
                raise AqlSyntaxError("NOT must be followed by IN or LIKE")
            operator_keyword = operator.value.upper()
            if operator_keyword == "IN":
                self._index += 1
                self._parse_in_list()
                return
            if operator_keyword in _STRING_OPERATORS:
                self._index += 1
                self._parse_string_literal()
                return
            raise AqlSyntaxError("NOT must be followed by IN or LIKE")
        if keyword == "IS":
            self._index += 1
            self._match_kw("NOT")
            self._expect_kw("NULL")
            return
        if keyword == "BETWEEN":
            self._index += 1
            self._parse_literal()
            self._expect_kw("AND")
            self._parse_literal()
            return
        raise AqlSyntaxError(f"unsupported operator after field {field!r}")

    def _parse_in_list(self) -> None:
        self._expect_op("(")
        self._parse_literal()
        while self._match_op(","):
            self._parse_literal()
        self._expect_op(")")

    def _parse_string_literal(self) -> None:
        token = self._advance()
        if token.kind != "string":
            raise AqlSyntaxError("a string literal is required")

    def _parse_literal(self) -> None:
        token = self._peek()
        if token is None:
            raise AqlSyntaxError("a literal is required")
        if token.kind in ("string", "number"):
            self._index += 1
            return
        if token.kind == "ident" and token.value.upper() in ("TRUE", "FALSE"):
            self._index += 1
            return
        raise AqlSyntaxError("a literal is required")


def static_check_aql(query: str, schema: ClosedFieldSchema) -> AqlStaticCheckResult:
    """Check one draft query against the closed schema without running it."""
    if not isinstance(query, str) or not query.strip():
        return AqlStaticCheckResult(
            status="FAIL", errors=("query is empty",)
        )
    try:
        tokens = _tokenize(query)
        parser = _Parser(tokens, frozenset(schema.names))
        parser.parse()
    except (AqlSyntaxError, RecursionError) as exc:
        return AqlStaticCheckResult(
            status="FAIL", errors=(str(exc) or "AQL_DEPTH_LIMIT: recursion limit",)
        )
    errors = tuple(
        f"field not in inventory: {name}" for name in parser.unknown
    )
    status: AqlStaticCheck = "FAIL" if errors else "PASS"
    return AqlStaticCheckResult(
        status=status,
        fields=tuple(parser.fields),
        unknownFields=tuple(parser.unknown),
        errors=errors,
    )


class AqlExtendedCheckResult(BaseModel):
    """M15-04a static-check outcome for the wider read-only grammar.

    ``PASS`` requires a parsed query with a window, a bounded ``LIMIT`` unless
    the query is an aggregate (``GROUP BY`` with ``COUNT``) and no field outside
    the inventory. ``window`` and ``limit`` are set whenever the query parsed,
    even if a field was unknown.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: AqlStaticCheck
    fields: tuple[str, ...] = ()
    unknownFields: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    window: str | None = None
    limit: int | None = None


_ALLOWED_FUNCTIONS: Final[frozenset[str]] = frozenset(
    {"QIDNAME", "LOGSOURCETYPENAME", "LOGSOURCENAME", "UTF8", "COUNT"}
)
# The only names allowed to sit outside the approved inventory: the four QRadar
# system fields, each named by exactly its own function. They are never read as
# tenant fields, so they cannot widen the cross-tenant surface.
_SYSTEM_FUNCTION_FIELD: Final[dict[str, str]] = {
    "QIDNAME": "qid",
    "LOGSOURCETYPENAME": "devicetype",
    "LOGSOURCENAME": "logsourceid",
    "UTF8": "payload",
}


def _check_function(
    call: FunctionCall, errors: list[str], record: Callable[[str], None]
) -> None:
    name = call.name.upper()
    if name not in _ALLOWED_FUNCTIONS:
        errors.append(f"function not allowed: {call.name}")
        return
    if name == "COUNT":
        if len(call.arguments) != 1:
            errors.append("COUNT takes exactly one argument")
            return
        argument = call.arguments[0]
        if isinstance(argument, AqlField):
            record(argument.name)
        return
    required = _SYSTEM_FUNCTION_FIELD[name]
    if len(call.arguments) != 1 or not isinstance(call.arguments[0], AqlField):
        errors.append(f"{name} requires the {required} system field")
        return
    if call.arguments[0].name.casefold() != required:
        errors.append(f"{name} requires the {required} system field")


def _collect_predicate_fields(
    predicate: Predicate | None, errors: list[str], record: Callable[[str], None]
) -> None:
    if predicate is None:
        return
    if isinstance(predicate, FieldPredicate):
        record(predicate.field.name)
    elif isinstance(predicate, FunctionPredicate):
        _check_function(predicate.call, errors, record)
    elif isinstance(predicate, NotPredicate):
        _collect_predicate_fields(predicate.operand, errors, record)
    elif isinstance(predicate, (AndPredicate, OrPredicate)):
        for operand in predicate.operands:
            _collect_predicate_fields(operand, errors, record)


def _collect_query_fields(
    query: AqlQuery, errors: list[str], record: Callable[[str], None]
) -> None:
    for item in query.select:
        if isinstance(item.expr, AqlField):
            record(item.expr.name)
        elif isinstance(item.expr, FunctionCall):
            _check_function(item.expr, errors, record)
    _collect_predicate_fields(query.predicate, errors, record)
    for group_item in query.group_by:
        if isinstance(group_item, AqlField):
            record(group_item.name)
        elif isinstance(group_item, FunctionCall):
            _check_function(group_item, errors, record)
    aliases = frozenset(item.alias for item in query.select if item.alias)
    for term in query.order_by:
        if not term.field.quoted and term.field.name in aliases:
            continue
        record(term.field.name)


def static_check_aql_extended(
    query: str, schema: ClosedFieldSchema
) -> AqlExtendedCheckResult:
    """Check one extended read-only query against the closed inventory."""
    if not isinstance(query, str) or not query.strip():
        return AqlExtendedCheckResult(status="FAIL", errors=("query is empty",))
    try:
        parsed = parse_aql(query)
    except (AqlSyntaxError, RecursionError) as exc:
        return AqlExtendedCheckResult(
            status="FAIL", errors=(str(exc) or "AQL_DEPTH_LIMIT: recursion limit",)
        )

    schema_names = frozenset(schema.names)
    errors: list[str] = []
    fields: list[str] = []
    unknown: list[str] = []

    def _record(name: str) -> None:
        if name not in fields:
            fields.append(name)
        if name not in schema_names and name not in unknown:
            unknown.append(name)

    _collect_query_fields(parsed, errors, _record)
    errors.extend(f"field not in inventory: {name}" for name in unknown)

    return AqlExtendedCheckResult(
        status="FAIL" if errors else "PASS",
        fields=tuple(fields),
        unknownFields=tuple(unknown),
        errors=tuple(errors),
        window=format_window(parsed.window),
        limit=parsed.limit,
    )


__all__ = [
    "AqlExtendedCheckResult",
    "AqlFieldType",
    "AqlStaticCheckResult",
    "AqlSyntaxError",
    "ClosedField",
    "ClosedFieldSchema",
    "closed_schema",
    "static_check_aql",
    "static_check_aql_extended",
]
