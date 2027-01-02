"""M8-A egress policy: destination pinning, a closed query profile and the wire.

This is the control plane only. It reuses `validate_url` from the 0039 hardening
without editing it, adds a host+path destination allowlist, a query-profile
builder over a closed taxonomy and a single-key argument shape (``query`` by
default, ``q`` for tools in ``WIRE_ARGUMENTS``).
It never builds a transport or reads a secret; a caller must pass the
kill-switch/flag gate before anything leaves the contour.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, cast
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    model_serializer,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from app.integrations.mcp_source.config import McpConfigError, validate_url

THREADLINQS_DESTINATION = "intel.threadlinqs.com/mcp"
# M15-02e: the keyless JSON Feed 1.1 discovery surface, pinned the same way as
# the paid MCP endpoint. A separate allowlist entry, so adding it never widens
# the paid ``/mcp`` destination.
THREADLINQS_FEED_DESTINATION = "intel.threadlinqs.com/feed.json"
MAX_DESTINATION_ALLOWLIST = 16
MAX_QUERY_TERMS = 32
MAX_QUERY_CHARS = 512
MAX_ID_CHARS = 1024

# Closed read-only tool set. The v9 wire argument names are explicit constants:
# ``search_threats.q`` and ``get_threat.id`` come from the published v9.0.2
# catalog; ``search_detections.q`` / ``get_detection.id`` are pinned here as the
# explicit configuration until a live catalog confirms them. Paid or mutating
# verbs (``unlock``, ``hunt``, ``confirm``, ...) are never in this set.
V9_READ_ONLY_TOOLS: Final[frozenset[str]] = frozenset(
    {"search_threats", "get_threat", "search_detections", "get_detection"}
)
ACCOUNT_TOOLS: Final[frozenset[str]] = frozenset({"account"})
LEGACY_READ_ONLY_TOOLS: Final[frozenset[str]] = frozenset(
    {"search_reports", "get_report", "list_reports"}
)
READ_ONLY_TOOLS: Final[frozenset[str]] = (
    V9_READ_ONLY_TOOLS | LEGACY_READ_ONLY_TOOLS | ACCOUNT_TOOLS
)
# Empty string means the read-only ``account`` tool takes no argument key.
WIRE_ARGUMENTS: Final[Mapping[str, str]] = {
    "search_threats": "q",
    "get_threat": "id",
    "search_detections": "q",
    "get_detection": "id",
    "account": "",
}

_TERM_RE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
# Closed identifier shape for runtime ``get_threat`` / ``get_detection`` ids;
# never applies to ``q``/``query`` terms, which stay in the taxonomy allowlist.
_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,300}$")
_DOTTED_HOST_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)

# Closed taxonomy: category / product / indicator-type. Only these generic words
# may compose the outbound query; no customer data, free text or identifiers.
QUERY_TERM_ALLOWLIST: frozenset[str] = frozenset(
    {
        # category
        "phishing",
        "ransomware",
        "malware",
        "credential-theft",
        "credential-stuffing",
        "vulnerability",
        "data-leak",
        "botnet",
        "insider-threat",
        "supply-chain",
        "supply-chain-compromise",
        "web-shell",
        "remote-code-execution",
        "privilege-escalation",
        "command-and-control",
        "command-and-control-server",
        "data-exfiltration",
        "denial-of-service",
        "distributed-denial-of-service",
        "backdoor",
        "trojan",
        "lateral-movement",
        "session-hijacking",
        "persistence-mechanism",
        "defense-evasion",
        "initial-access",
        "exfiltration-channel",
        # product / platform
        "windows",
        "linux",
        "macos",
        "kubernetes",
        "m365",
        "aws",
        "azure",
        "gcp",
        "exchange",
        "vpn",
        "firewall",
        "edr",
        "web-application-firewall",
        "identity-provider",
        "endpoint-detection",
        "endpoint-detection-response",
        "extended-detection-response",
        "network-detection-response",
        "security-information-event",
        "identity-and-access-management",
        "vulnerability-management",
        "threat-intelligence-platform",
        "incident-response-playbook",
        "data-loss-prevention",
        "zero-trust-network-access",
        "multi-factor-authentication",
        "certificate-transparency",
        "domain-generation-algorithm",
        # indicator type
        "ipv4",
        "domain",
        "url",
        "sha256",
        "md5",
        "email",
        "cve",
        "ja3",
        "mutex",
        "user-agent",
        "registry",
        "process",
        "asn",
        "cidr",
    }
)


class EgressPolicyError(McpConfigError):
    """A destination or query that the data policy refuses (422 material)."""


class EgressDisabledError(EgressPolicyError):
    """The kill-switch, the flags or an empty allowlist forbids egress."""

    code = "EGRESS_DISABLED"


def wire_argument(tool: str) -> str:
    """The MCP argument name for a tool; ``query`` stays the default."""
    return WIRE_ARGUMENTS.get(tool, "query")


def require_read_only_tool(tool: str) -> str:
    """Refuse any tool outside the closed read-only allowlist before egress."""
    if tool not in READ_ONLY_TOOLS:
        raise EgressPolicyError(f"tool {tool!r} is outside the read-only allowlist")
    return tool


class _EgressQueryArgumentFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(
        default=None, min_length=1, max_length=MAX_QUERY_CHARS
    )
    q: str | None = Field(default=None, min_length=1, max_length=MAX_QUERY_CHARS)


class EgressQueryArguments(_EgressQueryArgumentFields):
    """The only outbound argument shape: exactly one ``query`` or ``q`` key."""

    # ``id`` is the v9 read-only wire key for get_threat/get_detection. The
    # analyst OpenAPI snapshot is frozen in M15-02a, so the public JSON schema
    # stays derived from ``_EgressQueryArgumentFields`` (query/q only) while the
    # runtime wire allows the single bounded ``id`` key.
    id: str | None = Field(default=None, min_length=1, max_length=MAX_ID_CHARS)

    @model_validator(mode="after")
    def _exactly_one(self) -> EgressQueryArguments:
        if sum(value is not None for value in (self.query, self.q, self.id)) != 1:
            raise ValueError("exactly one of query, q or id is required")
        return self

    @model_serializer(mode="wrap")
    def _omit_none(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        return {key: value for key, value in data.items() if value is not None}

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # Keep the frozen analyst OpenAPI contract byte-identical (M15-02a).
        schema = TypeAdapter(_EgressQueryArgumentFields).json_schema(mode="validation")
        schema["title"] = cls.__name__
        schema["description"] = (cls.__doc__ or "").strip()
        return schema


class EgressQueryWire(BaseModel):
    """The exact application payload of one MCP ``tools/call``."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    arguments: EgressQueryArguments


class AccountArguments(BaseModel):
    """Closed empty argument set for the read-only credit ``account`` tool."""

    model_config = ConfigDict(extra="forbid")


class AccountWire(BaseModel):
    """Zero-argument wire for ``account``; never carries ``confirm`` or an id."""

    model_config = ConfigDict(extra="forbid")

    name: Literal["account"] = "account"
    arguments: AccountArguments = Field(default_factory=AccountArguments)


def _pinned_entry(value: str) -> str:
    cleaned = value.strip().lower()
    if not cleaned or len(cleaned) > 300:
        raise EgressPolicyError("destination allowlist entry is empty or too long")
    if "://" in cleaned or "@" in cleaned:
        raise EgressPolicyError(
            "destination allowlist entries are host/path, not URLs"
        )
    parts = urlsplit(f"https://{cleaned}")
    if parts.query or parts.fragment:
        raise EgressPolicyError(
            "destination allowlist entries cannot carry a query or fragment"
        )
    if parts.port is not None:
        raise EgressPolicyError(
            "destination allowlist entries cannot pin an explicit port"
        )
    host = parts.hostname or ""
    if not _DOTTED_HOST_RE.fullmatch(host):
        raise EgressPolicyError("destination host must be a dotted public name")
    if not parts.path or parts.path == "/":
        raise EgressPolicyError("destination allowlist entries must pin a path")
    # Reuse the 0039 SSRF hardening unchanged (scheme, credentials, non-global).
    validate_url(f"https://{host}{parts.path}")
    return f"{host}{parts.path}"


def validate_destination_allowlist(values: Sequence[str]) -> tuple[str, ...]:
    """Normalize host/path entries; an empty list stays empty (zero egress)."""
    if len(values) > MAX_DESTINATION_ALLOWLIST:
        raise EgressPolicyError("destination allowlist is too long")
    cleaned: list[str] = []
    for value in values:
        entry = _pinned_entry(value)
        if entry in cleaned:
            raise EgressPolicyError("destination allowlist entries must be unique")
        cleaned.append(entry)
    return tuple(cleaned)


def pinned_destination(url: str) -> str:
    """Return ``host/path`` for a configured destination after SSRF hardening."""
    cleaned = validate_url(url)
    parts = urlsplit(cleaned)
    if parts.query or parts.fragment:
        raise EgressPolicyError("destination must not carry a query or fragment")
    if parts.port is not None:
        raise EgressPolicyError("destination must not pin an explicit port")
    host = (parts.hostname or "").lower()
    if not _DOTTED_HOST_RE.fullmatch(host):
        raise EgressPolicyError("destination host must be a dotted public name")
    if not parts.path or parts.path == "/":
        raise EgressPolicyError("destination must pin a path")
    return f"{host}{parts.path}"


def destination_host(url: str) -> str:
    """The host part for the audit row; still validated by the SSRF rules."""
    pinned = pinned_destination(url)
    return pinned.split("/", 1)[0]


def build_query(terms: Sequence[str]) -> str:
    """Compose the bounded, sorted, deduplicated query from allowlisted terms."""
    cleaned: list[str] = []
    for term in terms:
        value = term.strip().lower()
        if not _TERM_RE.fullmatch(value) or value not in QUERY_TERM_ALLOWLIST:
            raise EgressPolicyError(
                "query term is outside the closed taxonomy allowlist"
            )
        if value not in cleaned:
            cleaned.append(value)
    if not cleaned:
        raise EgressPolicyError("query profile produced no terms")
    unique = sorted(cleaned)
    if len(unique) > MAX_QUERY_TERMS:
        raise EgressPolicyError("query profile exceeds 32 terms")
    query = " ".join(unique)
    if len(query) > MAX_QUERY_CHARS:
        raise EgressPolicyError("query profile exceeds 512 characters")
    return query


def canonical_terms(terms: Sequence[str]) -> tuple[str, ...]:
    """Validate, sort and deduplicate before either the query or the digest."""
    build_query(terms)  # raises the same 422 material for bad input
    return tuple(sorted({term.strip().lower() for term in terms}))


def canonical_identifier(terms: Sequence[str]) -> str:
    if len(terms) != 1 or not isinstance(terms[0], str):
        raise EgressPolicyError("exactly one identifier is required")
    identifier = terms[0].strip()
    if not _ID_RE.fullmatch(identifier):
        raise EgressPolicyError("identifier is outside the closed id shape")
    return identifier


def canonical_request_terms(tool: str, terms: Sequence[str]) -> tuple[str, ...]:
    """Canonicalize one request: an id for ``id``-tools, taxonomy terms otherwise."""
    require_read_only_tool(tool)
    if wire_argument(tool) == "id":
        return (canonical_identifier(terms),)
    return canonical_terms(terms)


def _terms_digest(terms: Sequence[str]) -> str:
    material = json.dumps(list(terms), separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def canonical_query_digest(terms: Sequence[str]) -> str:
    """Stable sha256 over the sorted, deduplicated terms; key order never matters."""
    return _terms_digest(canonical_terms(terms))


def canonical_request_digest(tool: str, terms: Sequence[str]) -> str:
    return _terms_digest(canonical_request_terms(tool, terms))


def build_account_wire() -> EgressQueryWire:
    """Return the closed zero-argument wire for the read-only ``account`` tool."""
    require_read_only_tool("account")
    # ``AccountWire`` shares the two-field transport shape with ``EgressQueryWire``
    # while keeping its arguments closed and empty; the public preview schema is
    # untouched, so the frozen OpenAPI snapshot stays byte-identical.
    return cast(EgressQueryWire, AccountWire())


def build_wire(tool: str, query_terms: Sequence[str]) -> EgressQueryWire:
    """Build the exact wire from a read-only tool and allowlisted terms/id."""
    require_read_only_tool(tool)
    key = wire_argument(tool)
    if key == "id":
        arguments = EgressQueryArguments(id=canonical_identifier(query_terms))
    elif key == "q":
        arguments = EgressQueryArguments(q=build_query(query_terms))
    else:
        arguments = EgressQueryArguments(query=build_query(query_terms))
    return EgressQueryWire(name=tool, arguments=arguments)


@dataclass(frozen=True)
class EgressPolicy:
    """Frozen per-source policy consumed by the live adapter (M8-B)."""

    enabled: bool
    egress_enabled: bool
    destination_allowlist: tuple[str, ...]
    query_profile_ref: str
    tool: str
    max_attempts: int
    timeout_ms: int
    rate_per_minute: int
    max_concurrency: int
    destination_url: str = ""
    kill_switch: bool = False

    def require_destination(self) -> str:
        pinned = pinned_destination(self.destination_url)
        if pinned not in self.destination_allowlist:
            raise EgressPolicyError("destination is outside the allowlist")
        return pinned

    def _preview(self, query_terms: Sequence[str]) -> EgressQueryWire:
        """Build the wire without the live flags; never use it as the send path."""
        return build_wire(self.tool, query_terms)

    def _require_egress(self) -> None:
        if self.kill_switch:
            raise EgressDisabledError("egress kill switch is set")
        if not self.enabled or not self.egress_enabled:
            raise EgressDisabledError("egress is not enabled for this source")
        if not self.destination_allowlist:
            raise EgressDisabledError("destination allowlist is empty")
        self.require_destination()

    def authorize(self, query_terms: Sequence[str]) -> EgressQueryWire:
        """Fail closed, then return the exact wire; nothing else may leave."""
        self._require_egress()
        return self._preview(query_terms)

    def authorize_account(self) -> EgressQueryWire:
        """Fail-closed preflight for the read-only credit ``account`` tool."""
        self._require_egress()
        return build_account_wire()


def select_tool(tool_allowlist: Sequence[str]) -> str:
    """Pick a read-only configured tool, preferring a closed ``search_*`` verb."""
    allowed = [tool for tool in tool_allowlist if tool in READ_ONLY_TOOLS]
    for tool in allowed:
        if tool.startswith("search_"):
            return tool
    for tool in allowed:
        return tool
    raise EgressPolicyError("source has no read-only tool")


__all__ = [
    "ACCOUNT_TOOLS",
    "LEGACY_READ_ONLY_TOOLS",
    "MAX_DESTINATION_ALLOWLIST",
    "MAX_ID_CHARS",
    "MAX_QUERY_CHARS",
    "MAX_QUERY_TERMS",
    "QUERY_TERM_ALLOWLIST",
    "READ_ONLY_TOOLS",
    "THREADLINQS_DESTINATION",
    "THREADLINQS_FEED_DESTINATION",
    "V9_READ_ONLY_TOOLS",
    "WIRE_ARGUMENTS",
    "AccountArguments",
    "AccountWire",
    "EgressDisabledError",
    "EgressPolicy",
    "EgressPolicyError",
    "EgressQueryArguments",
    "EgressQueryWire",
    "build_account_wire",
    "build_query",
    "build_wire",
    "canonical_identifier",
    "canonical_query_digest",
    "canonical_request_digest",
    "canonical_request_terms",
    "canonical_terms",
    "destination_host",
    "pinned_destination",
    "require_read_only_tool",
    "select_tool",
    "validate_destination_allowlist",
    "wire_argument",
]
