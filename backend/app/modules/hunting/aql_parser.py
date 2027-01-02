"""Recursive-descent parser for the M15-04a extended read-only AQL subset.

The parser is pure: it reads one query string and builds an immutable AST. It
never opens a connection, resolves a field or runs the query. The static check
in :mod:`app.modules.hunting.aql_static_check` turns the AST into a PASS/FAIL
decision against the approved field inventory.

The grammar is exactly one read-only statement::

    SELECT <select_list> FROM events
    [WHERE <predicate>]
    [LAST <n> <unit> | START '<ts>' STOP '<ts>']
    [GROUP BY <field> (, <field>)*]
    [ORDER BY <field> [ASC|DESC] (, ...)*]
    LIMIT <n>

The time window and the bounded ``LIMIT`` are mandatory. ``QIDNAME(qid)`` and
``LOGSOURCETYPENAME(logsourceid)`` are the only function calls allowed to name
the two QRadar system fields; ``COUNT(*)`` / ``COUNT(<field>)`` count rows.
Anything else (``UNION``, subqueries, unknown functions, extra statements,
comments) fails with a bounded error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, TypeAlias

MAX_AQL_TOKENS: Final[int] = 1024
MAX_AQL_DEPTH: Final[int] = 32
MAX_AQL_LIMIT: Final[int] = 10_000

# A double-quoted identifier is a QRadar custom property. No quote, backslash
# or control character may appear inside, so quoting can never smuggle syntax.
_QUOTED_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\- /]{0,119}$")
_WINDOW_UNITS: Final[frozenset[str]] = frozenset(
    {"MINUTE", "MINUTES", "HOUR", "HOURS", "DAY", "DAYS", "WEEK", "WEEKS"}
)
_STRING_OPERATORS: Final[frozenset[str]] = frozenset({"LIKE", "ILIKE", "IMATCHES"})
_COMPARISONS: Final[frozenset[str]] = frozenset({"=", "!=", "<>", "<", "<=", ">", ">="})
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
        "GROUP",
        "BY",
        "ORDER",
        "ASC",
        "DESC",
        "LIMIT",
        "LAST",
        "START",
        "STOP",
        "AS",
    }
)

_TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<string>'(?:[^']|'')*')"
    r'|(?P<quoted>"[^"\\]{1,120}")'
    r"|(?P<number>-?\d+(?:\.\d+)?)"
    r"|(?P<op><=|>=|!=|<>|[=<>(),*.])"
    r"|(?P<ident>[A-Za-z_][A-Za-z0-9_.-]*)"
    r")"
)


class AqlSyntaxError(ValueError):
    """The draft is outside the closed static-check grammar."""


@dataclass(frozen=True, slots=True)
class Field:
    """A field reference; ``quoted`` marks a double-quoted custom property."""

    name: str
    quoted: bool = False


@dataclass(frozen=True, slots=True)
class Star:
    """The ``*`` select-all marker or ``COUNT(*)`` argument."""


@dataclass(frozen=True, slots=True)
class FunctionCall:
    """An allowed aggregate/normalizer call such as ``COUNT(*)``."""

    name: str
    arguments: tuple[Field | Star, ...]


Expr: TypeAlias = Field | Star | FunctionCall


@dataclass(frozen=True, slots=True)
class SelectItem:
    """One select-list entry with its optional alias."""

    expr: Expr
    alias: str | None


@dataclass(frozen=True, slots=True)
class FieldPredicate:
    """One ``field <op> literal(s)`` leaf."""

    field: Field
    operator: str
    values: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class NotPredicate:
    operand: Predicate


@dataclass(frozen=True, slots=True)
class AndPredicate:
    operands: tuple[Predicate, ...]


@dataclass(frozen=True, slots=True)
class OrPredicate:
    operands: tuple[Predicate, ...]


Predicate: TypeAlias = FieldPredicate | NotPredicate | AndPredicate | OrPredicate


@dataclass(frozen=True, slots=True)
class LastWindow:
    """A ``LAST <n> <unit>`` relative time window."""

    amount: int
    unit: str


@dataclass(frozen=True, slots=True)
class RangeWindow:
    """A ``START '<ts>' STOP '<ts>'`` absolute time window."""

    start: str
    stop: str


Window: TypeAlias = LastWindow | RangeWindow


@dataclass(frozen=True, slots=True)
class OrderTerm:
    field: Field
    descending: bool


@dataclass(frozen=True, slots=True)
class AqlQuery:
    """The parsed single read-only query."""

    select: tuple[SelectItem, ...]
    predicate: Predicate | None
    window: Window
    group_by: tuple[Field, ...]
    order_by: tuple[OrderTerm, ...]
    limit: int


def format_window(window: Window) -> str:
    """Render a window back to its canonical text form."""
    if isinstance(window, LastWindow):
        return f"LAST {window.amount} {window.unit}"
    return f"START '{window.start}' STOP '{window.stop}'"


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
            raise AqlSyntaxError(f"AQL_TOKEN_LIMIT: query exceeds {MAX_AQL_TOKENS} tokens")
        position = match.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._index = 0
        self._depth = 0

    # -- token helpers ----------------------------------------------------- #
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
        if token is not None and token.kind == "ident" and token.value.upper() == keyword:
            self._index += 1
            return True
        return False

    def _expect_kw(self, keyword: str) -> None:
        if not self._match_kw(keyword):
            raise AqlSyntaxError(f"expected {keyword}")

    def _peek_kw(self, keyword: str) -> bool:
        token = self._peek()
        return token is not None and token.kind == "ident" and token.value.upper() == keyword

    def _enter(self) -> None:
        self._depth += 1
        if self._depth > MAX_AQL_DEPTH:
            raise AqlSyntaxError(f"AQL_DEPTH_LIMIT: query nesting exceeds {MAX_AQL_DEPTH}")

    def _leave(self) -> None:
        self._depth -= 1

    # -- field helpers ----------------------------------------------------- #
    def _parse_field(self) -> Field:
        token = self._peek()
        if token is None:
            raise AqlSyntaxError("a field name is required")
        if token.kind == "quoted":
            self._index += 1
            inner = token.value[1:-1]
            if not _QUOTED_NAME.fullmatch(inner):
                raise AqlSyntaxError(f"invalid quoted field name {inner!r}")
            return Field(name=inner, quoted=True)
        if token.kind != "ident":
            raise AqlSyntaxError("a field name is required")
        if token.value.upper() in _KEYWORDS:
            raise AqlSyntaxError(f"keyword {token.value!r} cannot be a field name")
        self._index += 1
        return Field(name=token.value)

    def _parse_string(self) -> str:
        token = self._advance()
        if token.kind != "string":
            raise AqlSyntaxError("a string literal is required")
        return token.value[1:-1].replace("''", "'")

    def _parse_int(self, label: str) -> int:
        token = self._advance()
        if token.kind != "number" or not re.fullmatch(r"-?\d+", token.value):
            raise AqlSyntaxError(f"{label} must be an integer")
        return int(token.value)

    def _parse_literal(self) -> object:
        token = self._peek()
        if token is None:
            raise AqlSyntaxError("a literal is required")
        if token.kind == "string":
            self._index += 1
            return token.value[1:-1].replace("''", "'")
        if token.kind == "number":
            self._index += 1
            return float(token.value) if "." in token.value else int(token.value)
        if token.kind == "ident" and token.value.upper() in ("TRUE", "FALSE"):
            self._index += 1
            return token.value.upper() == "TRUE"
        raise AqlSyntaxError("a literal is required")

    # -- top level --------------------------------------------------------- #
    def parse(self) -> AqlQuery:
        self._expect_kw("SELECT")
        select = self._parse_select_list()
        self._expect_kw("FROM")
        table = self._advance()
        if table.kind != "ident" or table.value.lower() != "events":
            raise AqlSyntaxError("only FROM events is allowed")

        predicate: Predicate | None = None
        window: Window | None = None
        group_by: tuple[Field, ...] = ()
        order_by: tuple[OrderTerm, ...] = ()
        limit: int | None = None
        while True:
            if predicate is None and self._match_kw("WHERE"):
                predicate = self._parse_or()
            elif window is None and (self._peek_kw("LAST") or self._peek_kw("START")):
                window = self._parse_window()
            elif not group_by and self._match_kw("GROUP"):
                self._expect_kw("BY")
                group_by = self._parse_field_list()
            elif not order_by and self._match_kw("ORDER"):
                self._expect_kw("BY")
                order_by = self._parse_order_list()
            elif limit is None and self._match_kw("LIMIT"):
                limit = self._parse_int("LIMIT")
                if limit < 1 or limit > MAX_AQL_LIMIT:
                    raise AqlSyntaxError(f"LIMIT must be between 1 and {MAX_AQL_LIMIT}")
            else:
                break

        if window is None:
            raise AqlSyntaxError("a time window (LAST ... or START ... STOP ...) is required")
        if limit is None:
            raise AqlSyntaxError("a bounded LIMIT is required")
        remaining = self._peek()
        if remaining is not None:
            raise AqlSyntaxError(f"unexpected token {remaining.value!r}")

        return AqlQuery(
            select=select,
            predicate=predicate,
            window=window,
            group_by=group_by,
            order_by=order_by,
            limit=limit,
        )

    def _parse_select_list(self) -> tuple[SelectItem, ...]:
        items = [self._parse_select_item()]
        while self._match_op(","):
            items.append(self._parse_select_item())
        return tuple(items)

    def _parse_select_item(self) -> SelectItem:
        if self._match_op("*"):
            expr: Expr = Star()
        else:
            token = self._peek()
            if token is None:
                raise AqlSyntaxError("a select expression is required")
            if token.kind == "ident" and self._peek_op_at(1, "("):
                expr = self._parse_function_call()
            else:
                expr = self._parse_field()
        alias: str | None = None
        if self._match_kw("AS"):
            alias_token = self._peek()
            if alias_token is None:
                raise AqlSyntaxError("an alias is required after AS")
            if alias_token.kind == "string":
                alias = self._parse_string()
            elif alias_token.kind == "ident" and alias_token.value.upper() not in _KEYWORDS:
                alias = self._advance().value
            else:
                raise AqlSyntaxError("an alias is required after AS")
        return SelectItem(expr=expr, alias=alias)

    def _peek_op_at(self, offset: int, value: str) -> bool:
        index = self._index + offset
        if index >= len(self._tokens):
            return False
        token = self._tokens[index]
        return token.kind == "op" and token.value == value

    def _parse_function_call(self) -> FunctionCall:
        name = self._advance().value
        if name.upper() in _KEYWORDS:
            raise AqlSyntaxError(f"keyword {name!r} cannot be a function name")
        self._expect_op("(")
        self._enter()
        try:
            arguments: list[Field | Star] = []
            if self._match_op("*"):
                arguments.append(Star())
            else:
                arguments.append(self._parse_field())
                while self._match_op(","):
                    arguments.append(self._parse_field())
            self._expect_op(")")
        finally:
            self._leave()
        return FunctionCall(name=name, arguments=tuple(arguments))

    def _parse_field_list(self) -> tuple[Field, ...]:
        fields = [self._parse_field()]
        while self._match_op(","):
            fields.append(self._parse_field())
        return tuple(fields)

    def _parse_order_list(self) -> tuple[OrderTerm, ...]:
        terms = [self._parse_order_term()]
        while self._match_op(","):
            terms.append(self._parse_order_term())
        return tuple(terms)

    def _parse_order_term(self) -> OrderTerm:
        field = self._parse_field()
        descending = False
        if self._match_kw("DESC"):
            descending = True
        else:
            self._match_kw("ASC")
        return OrderTerm(field=field, descending=descending)

    def _parse_window(self) -> Window:
        if self._match_kw("LAST"):
            amount = self._parse_int("LAST")
            if amount < 1:
                raise AqlSyntaxError("LAST must be at least 1")
            unit_token = self._advance()
            if unit_token.kind != "ident" or unit_token.value.upper() not in _WINDOW_UNITS:
                raise AqlSyntaxError("LAST requires a time unit")
            return LastWindow(amount=amount, unit=unit_token.value.upper())
        if self._match_kw("START"):
            start = self._parse_string()
            self._expect_kw("STOP")
            stop = self._parse_string()
            return RangeWindow(start=start, stop=stop)
        raise AqlSyntaxError("a time window (LAST ... or START ... STOP ...) is required")

    # -- predicate --------------------------------------------------------- #
    def _parse_or(self) -> Predicate:
        operands = [self._parse_and()]
        while self._match_kw("OR"):
            operands.append(self._parse_and())
        if len(operands) == 1:
            return operands[0]
        return OrPredicate(operands=tuple(operands))

    def _parse_and(self) -> Predicate:
        operands = [self._parse_not()]
        while self._match_kw("AND"):
            operands.append(self._parse_not())
        if len(operands) == 1:
            return operands[0]
        return AndPredicate(operands=tuple(operands))

    def _parse_not(self) -> Predicate:
        if self._match_kw("NOT"):
            self._enter()
            try:
                operand = self._parse_not()
            finally:
                self._leave()
            return NotPredicate(operand=operand)
        return self._parse_primary()

    def _parse_primary(self) -> Predicate:
        if self._match_op("("):
            self._enter()
            try:
                predicate = self._parse_or()
                self._expect_op(")")
            finally:
                self._leave()
            return predicate
        return self._parse_field_predicate()

    def _parse_field_predicate(self) -> FieldPredicate:
        field = self._parse_field()
        token = self._peek()
        if token is None:
            raise AqlSyntaxError(f"field {field.name!r} has no predicate operator")
        if token.kind == "op" and token.value in _COMPARISONS:
            self._index += 1
            return FieldPredicate(
                field=field, operator=token.value, values=(self._parse_literal(),)
            )
        if token.kind != "ident":
            raise AqlSyntaxError(f"unsupported operator after field {field.name!r}")
        keyword = token.value.upper()
        if keyword in _STRING_OPERATORS:
            self._index += 1
            return FieldPredicate(field=field, operator=keyword, values=(self._parse_string(),))
        if keyword == "IN":
            self._index += 1
            return FieldPredicate(field=field, operator="IN", values=self._parse_in_list())
        if keyword == "NOT":
            self._index += 1
            operator = self._peek()
            if operator is None or operator.kind != "ident":
                raise AqlSyntaxError("NOT must be followed by IN or LIKE")
            operator_keyword = operator.value.upper()
            if operator_keyword == "IN":
                self._index += 1
                return FieldPredicate(
                    field=field, operator="NOT IN", values=self._parse_in_list()
                )
            if operator_keyword in _STRING_OPERATORS:
                self._index += 1
                return FieldPredicate(
                    field=field, operator=f"NOT {operator_keyword}", values=(self._parse_string(),)
                )
            raise AqlSyntaxError("NOT must be followed by IN or LIKE")
        if keyword == "IS":
            self._index += 1
            negated = self._match_kw("NOT")
            self._expect_kw("NULL")
            return FieldPredicate(
                field=field, operator="IS NOT NULL" if negated else "IS NULL", values=()
            )
        if keyword == "BETWEEN":
            self._index += 1
            low = self._parse_literal()
            self._expect_kw("AND")
            high = self._parse_literal()
            return FieldPredicate(field=field, operator="BETWEEN", values=(low, high))
        raise AqlSyntaxError(f"unsupported operator after field {field.name!r}")

    def _parse_in_list(self) -> tuple[object, ...]:
        self._expect_op("(")
        values = [self._parse_literal()]
        while self._match_op(","):
            values.append(self._parse_literal())
        self._expect_op(")")
        return tuple(values)


def parse_aql(query: str) -> AqlQuery:
    """Parse one extended read-only query or raise :class:`AqlSyntaxError`."""
    return _Parser(_tokenize(query)).parse()


__all__ = [
    "MAX_AQL_DEPTH",
    "MAX_AQL_LIMIT",
    "MAX_AQL_TOKENS",
    "AndPredicate",
    "AqlQuery",
    "AqlSyntaxError",
    "Expr",
    "Field",
    "FieldPredicate",
    "FunctionCall",
    "LastWindow",
    "NotPredicate",
    "OrPredicate",
    "OrderTerm",
    "Predicate",
    "RangeWindow",
    "SelectItem",
    "Star",
    "Window",
    "format_window",
    "parse_aql",
]
