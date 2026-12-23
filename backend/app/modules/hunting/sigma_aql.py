"""Deterministic Sigma/Splunk-to-AQL draft transpiler.

Known Sigma constructs and known field aliases are translated by code; the
ambiguous field names are the only case where an injected metadata-only model
may propose a QRadar field. That proposal is built from the frozen four-field
``CloudHypothesisRequest`` (organization alias, log source types, approved
field names, technique id), is accepted only when it names an approved field
from the closed schema, and is recorded with ``source=LLM_PROPOSED``.

Every draft is checked statically by ``aql_static_check`` against the closed
customer field schema. A query is never sent to QRadar and never run here.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from pydantic import ValidationError as PydanticValidationError

from app.core.parsing import BoundedParseError, load_bounded_yaml
from app.integrations.mcp_source.config import KNOWN_SIGMA_TO_QRADAR_MAPPINGS
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudHypothesisRequest,
    HypothesisModelPort,
    OutboundPayloadDenied,
    assert_outbound_safe,
    canonical_body,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.hunting.aql_static_check import (
    AqlStaticCheckResult,
    ClosedFieldSchema,
    closed_schema,
    static_check_aql,
)
from app.modules.hunting.contracts import AqlMappingSource, HuntAqlDraft, HuntFieldMapping
from app.modules.hunting.log_onboarding import HuntLogStructureOut

DEFAULT_MAPPING_BUDGET: Final[BudgetLimits] = BudgetLimits(
    maxTokens=2000, maxCost=1.0, maxToolCalls=2, maxDurationSeconds=60
)
SKELETON_QUERY: Final[str] = "SELECT * FROM events"
MAX_NOTE = 4000
MAX_REASON = 300
MAX_CONDITION_TOKENS: Final[int] = 512
MAX_CONDITION_DEPTH: Final[int] = 32

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,119}$")
_TECHNIQUE = re.compile(r"^T\d{4}(?:\.\d{3})?$")
_KNOWN_BY_FOLD: Final[dict[str, str]] = {
    key.casefold(): value for key, value in KNOWN_SIGMA_TO_QRADAR_MAPPINGS.items()
}
_SIGMA_OPERATORS: Final[dict[str, _Operator]] = {
    "equals": "eq",
    "contains": "contains",
    "startswith": "startswith",
    "endswith": "endswith",
}

_Operator = Literal["eq", "ne", "contains", "startswith", "endswith", "like"]
_Reason = Literal[
    "known Sigma-to-QRadar mapping",
    "exact inventory field",
    "case-insensitive inventory field",
    "LLM proposal accepted from allowlisted metadata request",
    "deterministic fallback; unresolved ambiguous mapping",
]


class SigmaAqlError(ValueError):
    """Base error for the Sigma-to-AQL draft module."""


class UnsupportedSigmaConstruct(SigmaAqlError):
    """The fragment is outside the closed deterministic translation subset."""


class MappingRefused(ValueError):
    """A metadata-only mapping request would leave the four-field contract."""


@dataclass(frozen=True)
class MappingContext:
    """Metadata allowed to leave the contour for an ambiguous field mapping."""

    customer_id: uuid.UUID
    organization_alias: str
    log_source_types: tuple[str, ...]
    technique_id: str


@dataclass(frozen=True)
class _FieldTerm:
    field: str
    operator: _Operator
    values: tuple[str, ...]
    all_values: bool = False


@dataclass(frozen=True)
class _ResolvedMapping:
    row: HuntFieldMapping
    reason: _Reason


@dataclass(frozen=True)
class _BlockNode:
    name: str


@dataclass(frozen=True)
class _TermNode:
    term: _FieldTerm


@dataclass(frozen=True)
class _NotNode:
    child: _Node


@dataclass(frozen=True)
class _AndNode:
    children: tuple[_Node, ...]


@dataclass(frozen=True)
class _OrNode:
    children: tuple[_Node, ...]


_Node = _BlockNode | _TermNode | _NotNode | _AndNode | _OrNode


def build_mapping_request(
    *,
    organization_alias: str,
    log_source_types: Sequence[str],
    field_names: Sequence[str],
    technique_id: str,
) -> CloudHypothesisRequest:
    """Build the frozen four-field request; refuse anything else."""
    if not technique_id or not _TECHNIQUE.fullmatch(technique_id):
        raise MappingRefused("techniqueId is not an ATT&CK id")
    if not field_names:
        raise MappingRefused("approved field names are empty")
    if not log_source_types:
        raise MappingRefused("log source types are empty")
    try:
        request = CloudHypothesisRequest(
            organizationName=organization_alias,
            logSourceTypes=list(log_source_types),
            fieldNames=list(field_names),
            techniqueId=technique_id,
        )
        body = assert_outbound_safe(request)
    except (PydanticValidationError, OutboundPayloadDenied) as exc:
        raise MappingRefused("mapping request is outside the four-field allowlist") from exc
    if set(body) != set(CLOUD_REQUEST_KEYS):
        raise MappingRefused("mapping request left the four-field allowlist")
    if set(canonical_body(request)) != set(CLOUD_REQUEST_KEYS):
        raise MappingRefused("mapping request left the four-field allowlist")
    return request


def aql_draft_digest(draft: HuntAqlDraft) -> str:
    """Stable sha256 of the canonical draft JSON for reproducibility checks."""
    payload = draft.model_dump(mode="json")
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_sigma_rule(sigma: str | Mapping[str, Any]) -> dict[str, Any]:
    """Parse a bounded Sigma YAML document or accept an already parsed mapping."""
    if isinstance(sigma, str):
        if not sigma.strip():
            raise UnsupportedSigmaConstruct("Sigma rule is empty")
        try:
            return load_bounded_yaml(sigma.encode("utf-8"))
        except BoundedParseError as exc:
            raise UnsupportedSigmaConstruct("invalid Sigma YAML") from exc
    if isinstance(sigma, Mapping):
        result: dict[str, Any] = {}
        for key, value in sigma.items():
            if not isinstance(key, str):
                raise UnsupportedSigmaConstruct("Sigma mapping keys must be strings")
            result[key] = value
        return result
    raise UnsupportedSigmaConstruct("Sigma rule must be YAML text or a mapping")


def _select_inventory_field(text: str, schema: ClosedFieldSchema) -> str | None:
    best: tuple[int, int, str] | None = None
    for name in schema.names:
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_.-]){re.escape(name)}(?![A-Za-z0-9_.-])",
            re.IGNORECASE,
        )
        match = pattern.search(text)
        if match is None:
            continue
        candidate = (match.start(), -len(name), name)
        if best is None or candidate < best:
            best = candidate
    return None if best is None else best[2]


class _MappingResolver:
    def __init__(
        self,
        schema: ClosedFieldSchema,
        model: HypothesisModelPort | None,
        context: MappingContext | None,
        budget: BudgetLimits | None,
    ) -> None:
        self.schema = schema
        self._names = frozenset(schema.names)
        self._by_fold = {name.casefold(): name for name in schema.names}
        self._model = model
        self._context = context
        self._budget = budget or DEFAULT_MAPPING_BUDGET
        self._resolved: dict[str, _ResolvedMapping] = {}

    def entries(self) -> list[_ResolvedMapping]:
        return list(self._resolved.values())

    def resolve(self, sigma_field: str) -> str:
        existing = self._resolved.get(sigma_field)
        if existing is not None:
            return existing.row.qradarField
        entry = self._resolve_uncached(sigma_field)
        self._resolved[sigma_field] = entry
        return entry.row.qradarField

    def _entry(
        self, sigma_field: str, qradar_field: str, source: AqlMappingSource, reason: _Reason
    ) -> _ResolvedMapping:
        return _ResolvedMapping(
            row=HuntFieldMapping(
                sigmaField=sigma_field, qradarField=qradar_field, source=source
            ),
            reason=reason,
        )

    def _resolve_uncached(self, sigma_field: str) -> _ResolvedMapping:
        known = _KNOWN_BY_FOLD.get(sigma_field.casefold())
        if known is not None:
            canonical = known if known in self._names else self._by_fold.get(known.casefold())
            target = canonical if canonical is not None else known
            return self._entry(
                sigma_field, target, "DETERMINISTIC", "known Sigma-to-QRadar mapping"
            )
        if sigma_field in self._names:
            return self._entry(
                sigma_field, sigma_field, "DETERMINISTIC", "exact inventory field"
            )
        folded = self._by_fold.get(sigma_field.casefold())
        if folded is not None:
            return self._entry(
                sigma_field, folded, "DETERMINISTIC", "case-insensitive inventory field"
            )
        return self._propose(sigma_field)

    def _propose(self, sigma_field: str) -> _ResolvedMapping:
        proposed = self._ask_model()
        if proposed is not None:
            return self._entry(
                sigma_field,
                proposed,
                "LLM_PROPOSED",
                "LLM proposal accepted from allowlisted metadata request",
            )
        return self._entry(
            sigma_field,
            sigma_field,
            "DETERMINISTIC",
            "deterministic fallback; unresolved ambiguous mapping",
        )

    def _ask_model(self) -> str | None:
        if self._model is None or self._context is None:
            return None
        try:
            request = build_mapping_request(
                organization_alias=self._context.organization_alias,
                log_source_types=self._context.log_source_types,
                field_names=self.schema.names,
                technique_id=self._context.technique_id,
            )
            response = self._model.complete_hypothesis(
                request,
                customer_id=self._context.customer_id,
                budget=self._budget,
            )
            proposed = _select_inventory_field(response.text, self.schema)
        except Exception:
            return None
        if proposed is None:
            return None
        return proposed


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _like_literal(value: str, operator: _Operator) -> str:
    if operator == "contains":
        return _quote_literal(f"%{value}%")
    if operator == "startswith":
        return _quote_literal(f"{value}%")
    if operator == "endswith":
        return _quote_literal(f"%{value}")
    return _quote_literal(value)


def _clause(field: str, operator: _Operator, value: str) -> str:
    if operator == "eq":
        return f"{field} = {_quote_literal(value)}"
    if operator == "ne":
        return f"{field} != {_quote_literal(value)}"
    return f"{field} LIKE {_like_literal(value, operator)}"


def _render_term(term: _FieldTerm, resolver: _MappingResolver) -> str:
    qradar = resolver.resolve(term.field)
    values = tuple(sorted(set(term.values)))
    if term.operator == "eq" and len(values) > 1 and not term.all_values:
        listed = ", ".join(_quote_literal(value) for value in values)
        return f"{qradar} IN ({listed})"
    clauses = [_clause(qradar, term.operator, value) for value in values]
    if len(clauses) == 1:
        return clauses[0]
    joiner = " AND " if term.all_values or term.operator == "ne" else " OR "
    return f"({joiner.join(clauses)})"


def _render_block(
    terms: tuple[_FieldTerm, ...], resolver: _MappingResolver
) -> str:
    ordered = sorted(
        terms,
        key=lambda term: (
            term.field,
            term.operator,
            tuple(sorted(set(term.values))),
            term.all_values,
        ),
    )
    parts = [_render_term(term, resolver) for term in ordered]
    if len(parts) == 1:
        return parts[0]
    return f"({' AND '.join(parts)})"


def _render_node(
    node: _Node,
    resolver: _MappingResolver,
    blocks: Mapping[str, tuple[_FieldTerm, ...]],
) -> str:
    if isinstance(node, _BlockNode):
        return _render_block(blocks[node.name], resolver)
    if isinstance(node, _TermNode):
        return _render_term(node.term, resolver)
    if isinstance(node, _NotNode):
        rendered = _render_node(node.child, resolver, blocks)
        if isinstance(node.child, (_AndNode, _OrNode)):
            return f"NOT ({rendered})"
        return f"NOT {rendered}"
    if isinstance(node, _AndNode):
        parts = []
        for child in node.children:
            rendered = _render_node(child, resolver, blocks)
            if isinstance(child, _OrNode):
                rendered = f"({rendered})"
            parts.append(rendered)
        return " AND ".join(parts)
    parts = [_render_node(child, resolver, blocks) for child in node.children]
    return " OR ".join(parts)


def _scalar_text(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        if not value:
            raise UnsupportedSigmaConstruct("empty Sigma field value is not supported")
        return value
    raise UnsupportedSigmaConstruct("unsupported Sigma field value type")


def _sigma_values(raw: object) -> tuple[str, ...]:
    if isinstance(raw, list):
        if not raw:
            raise UnsupportedSigmaConstruct("empty Sigma value list is not supported")
        return tuple(_scalar_text(item) for item in raw)
    return (_scalar_text(raw),)


def _parse_sigma_selection(name: str, raw: object) -> tuple[_FieldTerm, ...]:
    if isinstance(raw, list):
        raise UnsupportedSigmaConstruct(
            f"keywords-style selection {name!r} is not supported"
        )
    if not isinstance(raw, Mapping) or not raw:
        raise UnsupportedSigmaConstruct(f"selection {name!r} is not a field mapping")
    terms: list[_FieldTerm] = []
    for field_spec, value in raw.items():
        if not isinstance(field_spec, str):
            raise UnsupportedSigmaConstruct(f"selection {name!r} has a non-string field")
        parts = field_spec.split("|")
        base = parts[0].strip()
        if not _IDENTIFIER.fullmatch(base):
            raise UnsupportedSigmaConstruct(
                f"selection {name!r} has an unsupported field name"
            )
        operator: _Operator | None = None
        all_values = False
        for modifier in parts[1:]:
            lowered = modifier.strip().lower()
            mapped = _SIGMA_OPERATORS.get(lowered)
            if mapped is not None:
                if operator is not None:
                    raise UnsupportedSigmaConstruct(
                        f"selection {name!r} combines two value operators"
                    )
                operator = mapped
            elif lowered == "all":
                all_values = True
            else:
                raise UnsupportedSigmaConstruct(
                    f"Sigma modifier {modifier!r} is not supported"
                )
        terms.append(
            _FieldTerm(
                field=base,
                operator=operator or "eq",
                values=_sigma_values(value),
                all_values=all_values,
            )
        )
    if not terms:
        raise UnsupportedSigmaConstruct(f"selection {name!r} is empty")
    return tuple(terms)


_CONDITION_TOKEN = re.compile(r"\s*(?:(?P<lparen>\()|(?P<rparen>\))|(?P<word>[A-Za-z0-9_]+\*?))")


def _tokenize_condition(condition: str) -> list[str]:
    tokens: list[str] = []
    position = 0
    while position < len(condition):
        match = _CONDITION_TOKEN.match(condition, position)
        if match is None:
            if not condition[position:].strip():
                break
            raise UnsupportedSigmaConstruct("unsupported Sigma condition syntax")
        token = match.group("lparen") or match.group("rparen") or match.group("word")
        tokens.append(token)
        if len(tokens) > MAX_CONDITION_TOKENS:
            raise UnsupportedSigmaConstruct(
                f"SIGMA_TOKEN_LIMIT: condition exceeds {MAX_CONDITION_TOKENS} tokens"
            )
        position = match.end()
    if not tokens:
        raise UnsupportedSigmaConstruct("Sigma condition is empty")
    return tokens


class _ConditionParser:
    def __init__(self, tokens: list[str], block_names: Sequence[str]) -> None:
        self._tokens = tokens
        self._index = 0
        self._blocks = list(block_names)
        self._fold = {name.casefold(): name for name in block_names}
        self._depth = 0

    def _enter(self) -> None:
        self._depth += 1
        if self._depth > MAX_CONDITION_DEPTH:
            raise UnsupportedSigmaConstruct(
                f"SIGMA_DEPTH_LIMIT: condition nesting exceeds {MAX_CONDITION_DEPTH}"
            )

    def _leave(self) -> None:
        self._depth -= 1

    def _peek(self) -> str | None:
        if self._index >= len(self._tokens):
            return None
        return self._tokens[self._index]

    def _advance(self) -> str:
        token = self._peek()
        if token is None:
            raise UnsupportedSigmaConstruct("unexpected end of Sigma condition")
        self._index += 1
        return token

    def parse(self) -> _Node:
        node = self._parse_or()
        if self._peek() is not None:
            raise UnsupportedSigmaConstruct("unexpected token in Sigma condition")
        return node

    def _parse_or(self) -> _Node:
        nodes = [self._parse_and()]
        while (token := self._peek()) is not None and token.lower() == "or":
            self._advance()
            nodes.append(self._parse_and())
        if len(nodes) == 1:
            return nodes[0]
        return _OrNode(tuple(nodes))

    def _parse_and(self) -> _Node:
        nodes = [self._parse_not()]
        while (token := self._peek()) is not None and token.lower() == "and":
            self._advance()
            nodes.append(self._parse_not())
        if len(nodes) == 1:
            return nodes[0]
        return _AndNode(tuple(nodes))

    def _parse_not(self) -> _Node:
        token = self._peek()
        if token is not None and token.lower() == "not":
            self._advance()
            self._enter()
            try:
                child = self._parse_not()
            finally:
                self._leave()
            return _NotNode(child)
        return self._parse_factor()

    def _parse_factor(self) -> _Node:
        token = self._advance()
        if token == "(":
            self._enter()
            try:
                node = self._parse_or()
                closing = self._advance()
            finally:
                self._leave()
            if closing != ")":
                raise UnsupportedSigmaConstruct("unbalanced Sigma condition parentheses")
            return node
        if token == ")":
            raise UnsupportedSigmaConstruct("unbalanced Sigma condition parentheses")
        lowered = token.lower()
        if lowered in ("1", "all"):
            following = self._peek()
            if following is None or following.lower() != "of":
                raise UnsupportedSigmaConstruct("quantifier must be followed by 'of'")
            self._advance()
            target = self._advance()
            names = self._expand_target(target)
            if lowered == "1":
                if len(names) == 1:
                    return _BlockNode(names[0])
                return _OrNode(tuple(_BlockNode(name) for name in names))
            if len(names) == 1:
                return _BlockNode(names[0])
            return _AndNode(tuple(_BlockNode(name) for name in names))
        if token.endswith("*"):
            raise UnsupportedSigmaConstruct("wildcard selection needs a quantifier")
        canonical = self._fold.get(lowered)
        if canonical is None:
            raise UnsupportedSigmaConstruct(f"unknown Sigma selection {token!r}")
        return _BlockNode(canonical)

    def _expand_target(self, target: str) -> list[str]:
        lowered = target.lower()
        if lowered == "them":
            names = sorted(self._blocks)
        elif target.endswith("*"):
            prefix = lowered[:-1]
            names = sorted(
                name for name in self._blocks if name.lower().startswith(prefix)
            )
        else:
            canonical = self._fold.get(lowered)
            names = [] if canonical is None else [canonical]
        if not names:
            raise UnsupportedSigmaConstruct(f"unknown Sigma selection {target!r}")
        return names


def _parse_sigma(
    sigma: str | Mapping[str, Any],
) -> tuple[dict[str, tuple[_FieldTerm, ...]], _Node]:
    data = parse_sigma_rule(sigma)
    detection = data.get("detection")
    if not isinstance(detection, Mapping):
        raise UnsupportedSigmaConstruct("Sigma rule has no detection mapping")
    if "timeframe" in detection:
        raise UnsupportedSigmaConstruct("Sigma timeframe is not supported")
    condition = detection.get("condition")
    if not isinstance(condition, str) or not condition.strip():
        raise UnsupportedSigmaConstruct("Sigma condition is missing")
    blocks: dict[str, tuple[_FieldTerm, ...]] = {}
    for key, value in detection.items():
        if not isinstance(key, str):
            raise UnsupportedSigmaConstruct("Sigma detection keys must be strings")
        if key == "condition":
            continue
        if key == "timeframe":
            continue
        blocks[key] = _parse_sigma_selection(key, value)
    if not blocks:
        raise UnsupportedSigmaConstruct("Sigma detection has no selection blocks")
    node = _ConditionParser(_tokenize_condition(condition), sorted(blocks)).parse()
    return blocks, node


def _referenced_blocks(node: _Node, found: set[str]) -> None:
    if isinstance(node, _BlockNode):
        found.add(node.name)
    elif isinstance(node, _NotNode):
        _referenced_blocks(node.child, found)
    elif isinstance(node, (_AndNode, _OrNode)):
        for child in node.children:
            _referenced_blocks(child, found)


@dataclass(frozen=True)
class _SplToken:
    kind: Literal["lp", "rp", "kw", "term"]
    value: str
    term: _FieldTerm | None = None


_SPL_TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<term>[A-Za-z_][A-Za-z0-9_.-]*)(?P<neg>!=|=)"
    r"(?P<value>\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|[^\s()]+)"
    r"|(?P<keyword>AND|OR|NOT)\b"
    r"|(?P<lparen>\()"
    r"|(?P<rparen>\))"
    r")"
)


def _spl_value(raw: str) -> str:
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        inner = raw[1:-1]
        inner = inner.replace('\\"', '"').replace("\\\\", "\\")
    elif raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        inner = raw[1:-1].replace("''", "'")
    else:
        inner = raw
    if not inner:
        raise UnsupportedSigmaConstruct("empty Splunk field value is not supported")
    return inner


_SPL_INDEX_TERM = re.compile(
    r"(?i)(?<![\w.-])index=(?:\"[^\"]*\"|'[^']*'|[^\s()]+)"
)


def _strip_splunk_index(splunk: str) -> str:
    cleaned = _SPL_INDEX_TERM.sub(" ", splunk).strip()
    cleaned = re.sub(r"(?i)^AND\s+", "", cleaned)
    cleaned = re.sub(r"(?i)\s+AND$", "", cleaned)
    return cleaned


def _tokenize_splunk(splunk: str) -> list[_SplToken]:
    tokens: list[_SplToken] = []
    position = 0
    splunk = _strip_splunk_index(splunk)
    while position < len(splunk):
        match = _SPL_TOKEN.match(splunk, position)
        if match is None:
            if not splunk[position:].strip():
                break
            raise UnsupportedSigmaConstruct("unsupported Splunk syntax")
        if match.group("term") is not None:
            field = match.group("term")
            negated = match.group("neg") == "!="
            value = _spl_value(match.group("value"))
            if field.casefold() != "index":
                if value == "*":
                    raise UnsupportedSigmaConstruct(
                        "wildcard-only Splunk value is not supported"
                    )
                if "*" in value:
                    operator: _Operator = "like"
                    value = value.replace("*", "%")
                else:
                    operator = "ne" if negated else "eq"
                tokens.append(
                    _SplToken(
                        "term",
                        field,
                        _FieldTerm(field=field, operator=operator, values=(value,)),
                    )
                )
        elif match.group("keyword") is not None:
            tokens.append(_SplToken("kw", match.group("keyword").upper()))
        elif match.group("lparen") is not None:
            tokens.append(_SplToken("lp", "("))
        else:
            tokens.append(_SplToken("rp", ")"))
        if len(tokens) > MAX_CONDITION_TOKENS:
            raise UnsupportedSigmaConstruct(
                f"SPLUNK_TOKEN_LIMIT: fragment exceeds {MAX_CONDITION_TOKENS} tokens"
            )
        position = match.end()
    if not tokens:
        raise UnsupportedSigmaConstruct("Splunk fragment is empty")
    return tokens


class _SplunkParser:
    def __init__(self, tokens: list[_SplToken]) -> None:
        self._tokens = tokens
        self._index = 0
        self._depth = 0

    def _enter(self) -> None:
        self._depth += 1
        if self._depth > MAX_CONDITION_DEPTH:
            raise UnsupportedSigmaConstruct(
                f"SPLUNK_DEPTH_LIMIT: fragment nesting exceeds {MAX_CONDITION_DEPTH}"
            )

    def _leave(self) -> None:
        self._depth -= 1

    def _peek(self) -> _SplToken | None:
        if self._index >= len(self._tokens):
            return None
        return self._tokens[self._index]

    def _advance(self) -> _SplToken:
        token = self._peek()
        if token is None:
            raise UnsupportedSigmaConstruct("unexpected end of Splunk fragment")
        self._index += 1
        return token

    def _match_keyword(self, keyword: str) -> bool:
        token = self._peek()
        if token is not None and token.kind == "kw" and token.value == keyword:
            self._index += 1
            return True
        return False

    def parse(self) -> _Node:
        node = self._parse_or()
        if self._peek() is not None:
            raise UnsupportedSigmaConstruct("unexpected token in Splunk fragment")
        return node

    def _parse_or(self) -> _Node:
        nodes = [self._parse_and()]
        while self._match_keyword("OR"):
            nodes.append(self._parse_and())
        if len(nodes) == 1:
            return nodes[0]
        return _OrNode(tuple(nodes))

    def _parse_and(self) -> _Node:
        nodes = [self._parse_not()]
        while True:
            if self._match_keyword("AND"):
                nodes.append(self._parse_not())
                continue
            token = self._peek()
            if token is None or token.kind in ("rp",) or (
                token.kind == "kw" and token.value == "OR"
            ):
                break
            nodes.append(self._parse_not())
        if len(nodes) == 1:
            return nodes[0]
        return _AndNode(tuple(nodes))

    def _parse_not(self) -> _Node:
        if self._match_keyword("NOT"):
            self._enter()
            try:
                child = self._parse_not()
            finally:
                self._leave()
            return _NotNode(child)
        token = self._advance()
        if token.kind == "lp":
            self._enter()
            try:
                node = self._parse_or()
                closing = self._advance()
            finally:
                self._leave()
            if closing.kind != "rp":
                raise UnsupportedSigmaConstruct("unbalanced Splunk parentheses")
            return node
        if token.kind == "term" and token.term is not None:
            return _TermNode(token.term)
        raise UnsupportedSigmaConstruct("unsupported Splunk fragment structure")


def _collect_terms(node: _Node, found: list[_FieldTerm]) -> None:
    if isinstance(node, _TermNode):
        found.append(node.term)
    elif isinstance(node, _BlockNode):
        return
    elif isinstance(node, _NotNode):
        _collect_terms(node.child, found)
    elif isinstance(node, (_AndNode, _OrNode)):
        for child in node.children:
            _collect_terms(child, found)


def _compose_note(
    resolver: _MappingResolver,
    check: AqlStaticCheckResult,
    unsupported: str | None,
) -> str:
    lines: list[str] = []
    if unsupported is not None:
        lines.append(f"Unsupported construct: {unsupported[:MAX_REASON]}")
    if check.status == "PASS":
        lines.append("Static check: PASS; all AQL fields are in the approved inventory.")
    else:
        detail = "; ".join(check.errors) or "failed"
        unknown = ", ".join(check.unknownFields)
        suffix = f"; unknown fields: {unknown}" if unknown else ""
        lines.append(f"Static check: FAIL: {detail}{suffix}")
    lines.append("No query was executed; this is a draft for analyst review only.")
    entries = resolver.entries()
    if entries:
        lines.append("Mapping (field -> QRadar field, source):")
        ordered = sorted(
            entries,
            key=lambda entry: (
                entry.row.sigmaField,
                entry.row.qradarField,
                entry.row.source,
            ),
        )
        for entry in ordered:
            lines.append(
                f"- {entry.row.sigmaField} -> {entry.row.qradarField} "
                f"({entry.row.source}: {entry.reason})"
            )
    else:
        lines.append("Mapping: none")
    return "\n".join(lines)[:MAX_NOTE]


def _finalize(
    query: str,
    resolver: _MappingResolver,
    *,
    unsupported: str | None = None,
) -> HuntAqlDraft:
    check = static_check_aql(query, resolver.schema)
    if unsupported is not None:
        errors = check.errors or (f"unsupported construct: {unsupported[:MAX_REASON]}",)
        check = AqlStaticCheckResult(
            status="FAIL",
            fields=check.fields,
            unknownFields=check.unknownFields,
            errors=errors,
        )
    note = _compose_note(resolver, check, unsupported)
    return HuntAqlDraft(
        query=query,
        mapping=[entry.row for entry in resolver.entries()],
        staticCheck=check.status,
        note=note,
    )


def _unsupported_draft(schema: ClosedFieldSchema, reason: str) -> HuntAqlDraft:
    resolver = _MappingResolver(schema, None, None, None)
    return _finalize(SKELETON_QUERY, resolver, unsupported=reason)


def transpile_sigma_to_aql(
    sigma: str | Mapping[str, Any],
    *,
    structure: HuntLogStructureOut,
    schema: ClosedFieldSchema | None = None,
    context: MappingContext | None = None,
    model: HypothesisModelPort | None = None,
    budget: BudgetLimits | None = None,
) -> HuntAqlDraft:
    """Translate known Sigma constructs into a statically checked AQL draft."""
    resolved_schema = schema or closed_schema(structure)
    resolver = _MappingResolver(resolved_schema, model, context, budget)
    try:
        blocks, node = _parse_sigma(sigma)
        referenced: set[str] = set()
        _referenced_blocks(node, referenced)
        fields = sorted(
            {term.field for name in referenced for term in blocks[name]}
        )
        for field in fields:
            resolver.resolve(field)
        query = f"{SKELETON_QUERY} WHERE {_render_node(node, resolver, blocks)}"
    except (UnsupportedSigmaConstruct, RecursionError) as exc:
        return _unsupported_draft(
            resolved_schema, str(exc) or "SIGMA_DEPTH_LIMIT: recursion limit"
        )
    return _finalize(query, resolver)


def transpile_splunk_to_aql(
    splunk: str,
    *,
    structure: HuntLogStructureOut,
    schema: ClosedFieldSchema | None = None,
    context: MappingContext | None = None,
    model: HypothesisModelPort | None = None,
    budget: BudgetLimits | None = None,
) -> HuntAqlDraft:
    """Translate the simple Splunk key=value subset into a checked AQL draft."""
    resolved_schema = schema or closed_schema(structure)
    resolver = _MappingResolver(resolved_schema, model, context, budget)
    try:
        if not isinstance(splunk, str) or not splunk.strip():
            raise UnsupportedSigmaConstruct("Splunk fragment is empty")
        node = _SplunkParser(_tokenize_splunk(splunk)).parse()
        terms: list[_FieldTerm] = []
        _collect_terms(node, terms)
        if not terms:
            raise UnsupportedSigmaConstruct("Splunk fragment has no field predicates")
        for field in sorted({term.field for term in terms}):
            resolver.resolve(field)
        query = f"{SKELETON_QUERY} WHERE {_render_node(node, resolver, {})}"
    except (UnsupportedSigmaConstruct, RecursionError) as exc:
        return _unsupported_draft(
            resolved_schema, str(exc) or "SPLUNK_DEPTH_LIMIT: recursion limit"
        )
    return _finalize(query, resolver)


__all__ = [
    "DEFAULT_MAPPING_BUDGET",
    "SKELETON_QUERY",
    "MappingContext",
    "MappingRefused",
    "SigmaAqlError",
    "UnsupportedSigmaConstruct",
    "aql_draft_digest",
    "build_mapping_request",
    "parse_sigma_rule",
    "transpile_sigma_to_aql",
    "transpile_splunk_to_aql",
]
