"""Raw-log onboarding: bounded upload, deterministic fields, human-approved revisions.

The service is the M7-B slice. It never calls a model directly: an unknown
format is proposed by `FieldSuggestionPort` only after secrets, and optionally
IPs/usernames, have been redacted. A parser proposal and a port proposal are
both stored as `PROPOSED`; a human `REVIEWER` decides, and the accept path
appends a new ADR-007 inventory revision plus a new ADEF environment
declaration through the existing M6-R4 service. No table from 0034, no M5/M6
row and no approval service is edited.

Only the chat agent's two proposal tools exist; `approve` is never available to
it. Scope is server-derived and the runtime role reads through definer
projections that intersect `app.current_customer_ids()`.
"""

from __future__ import annotations

import base64
import binascii
import copy
import csv
import io
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic import (
    ValidationError as PydanticValidationError,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.db_errors import integrity_error
from app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.locking import lock_decision
from app.core.parsing import MAX_BYTES, BoundedParseError
from app.core.policy import require_customer_access, require_role
from app.integrations.field_suggestion_port.port import FieldSuggestionPort
from app.modules.audit.service import record as record_audit
from app.modules.customers import approval_service
from app.modules.customers.approval_service import RevisionState
from app.modules.customers.environment import (
    DeclaredField,
    DeclaredSource,
    EnvironmentDeclarationIn,
    commit_environment_declaration,
    latest_declaration,
)
from app.modules.customers.importing import (
    UNSAFE_TEXT_MARKERS,
    assert_safe_content,
    canonical_digest,
)
from app.modules.customers.inventory_service import commit_inventory
from app.modules.customers.log_parsers import (
    KNOWN_FORMATS,
    LogParseError,
    ParsedLog,
    parse_log,
)

FieldType = Literal[
    "ip", "int", "long", "keyword", "text", "boolean", "timestamp", "enum"
]
Decision = Literal["ACCEPT", "REJECT"]
MessageRole = Literal["user", "assistant", "tool"]

MAX_NAME = 120
MAX_FIELDS = 500
MAX_EXAMPLES = 3
MAX_EXAMPLE = 200
MAX_ALIASES = 20
MAX_MESSAGE = 20_000
MAX_TITLE = 200
MAX_FILENAME = 255
MAX_RATIONALE = 4000
MAX_SOURCE_DIGEST = 64
MAX_UPLOAD_BYTES = MAX_BYTES
MAX_BASE64 = 2_000_000

ALLOWED_CONTENT_TYPES = frozenset(
    {
        "text/plain",
        "text/x-log",
        "application/json",
        "application/x-ndjson",
        "application/jsonl",
        "application/octet-stream",
    }
)
ALLOWED_EXTENSIONS = frozenset(
    {".log", ".txt", ".json", ".ndjson", ".jsonl", ".cef", ".leef", ".kv"}
)

PROPOSED_ACTION = "FIELD_SUGGESTION_PROPOSED"
ACCEPTED_ACTION = "FIELD_SUGGESTION_ACCEPTED"
REJECTED_ACTION = "FIELD_SUGGESTION_REJECTED"
DENIED_ACTION = "FIELD_SUGGESTION_REVIEW_DENIED"

# The chat agent may only propose; approve/reject/decide stay human-only.
AGENT_MUTATING_TOOLS = frozenset(
    {"propose_inventory_revision", "propose_environment_declaration"}
)
HUMAN_ONLY_TOOLS = frozenset({"approve", "reject", "decide"})

_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,119}$")
_MASKED = re.compile(r"\*")

_IP_FIELDS = frozenset(
    {
        "srcip",
        "dstip",
        "source_ip",
        "destination_ip",
        "client_ip",
        "server_ip",
        "host_ip",
        "src_ip",
        "dst_ip",
        "ip",
    }
)
_INT_FIELDS = frozenset(
    {
        "srcport",
        "dstport",
        "port",
        "proto",
        "policyid",
        "severity",
        "eventid",
        "pid",
        "vlan",
    }
)
_LONG_FIELDS = frozenset(
    {
        "duration",
        "sentbyte",
        "rcvdbyte",
        "sentpkt",
        "rcvdpkt",
        "sessionid",
        "eventtime",
        "bytes",
        "packets",
        "size",
    }
)
_TIMESTAMP_FIELDS = frozenset({"timestamp", "@timestamp", "datetime", "event_time"})
_PII_FIELDS = frozenset(
    {
        "user",
        "username",
        "userid",
        "user_name",
        "srcuser",
        "dstuser",
        "src_user",
        "dst_user",
        "sourceuser",
        "source_user",
        "destinationuser",
        "destination_user",
        "login",
        "account",
        "subject",
        "email",
        "owner",
        "hostname",
        "host",
        "devid",
        "device_id",
        "srcmac",
        "dstmac",
        "mastersrcmac",
        "serial",
        "sessionid",
    }
)
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "srcip": ("source_ip", "src_ip", "client_ip"),
    "dstip": ("destination_ip", "dst_ip", "server_ip"),
    "srcport": ("source_port",),
    "dstport": ("destination_port",),
    "proto": ("protocol_number",),
    "action": ("disposition",),
    "policyid": ("policy_id",),
    "service": ("service_name",),
    "appcat": ("application_category",),
    "duration": ("duration_seconds",),
    "devname": ("device_name",),
    "devid": ("device_id",),
    "user": ("username", "user_name"),
    "srcuser": ("source_user",),
    "dstuser": ("destination_user",),
    "msg": ("message",),
    "host": ("hostname",),
    "timestamp": ("event_time",),
}

_SECRET_NAMES = (
    r"password|passwd|pwd|secret|token|api[_-]?key|apikey|authorization|"
    r"cookie|credential|private[_-]?key|session[_-]?key"
)
_SECRET_KV = re.compile(
    r"(?i)\b(" + _SECRET_NAMES + r")\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s,;&}]+)"
)
_SECRET_JSON = re.compile(r'(?i)("(?:' + _SECRET_NAMES + r')"\s*:\s*)"[^"]*"')
_SECRET_COLON = re.compile(
    r"(?i)(?<![\"\w])(" + _SECRET_NAMES + r")\s*:\s*"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}]+)"
)
_USER_NAMES = (
    r"user(?:name|id|[_-](?:id|name))?|"
    r"src[_-]?user|dst[_-]?user|source[_-]?user|destination[_-]?user|"
    r"account|subject|email|owner|login(?:[ _-]?name)?"
)
_USER_KV = re.compile(
    r"(?i)\b(" + _USER_NAMES + r")\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s,;&}]+)"
)
_USER_JSON = re.compile(r'(?i)("(?:' + _USER_NAMES + r')"\s*:\s*)"[^"]*"')
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV4_OCTET = r"(?:25[0-5]|2[0-4][0-9]|[01]?[0-9]?[0-9])"
_IPV4_EMBEDDED = rf"(?:{_IPV4_OCTET}\.){{3}}{_IPV4_OCTET}"
_IPV6_HEX = r"[0-9A-Fa-f]{1,4}"
_IPV6 = re.compile(
    r"(?<![0-9A-Fa-f:\w])"
    r"(?:"
    rf"(?:{_IPV6_HEX}:){{6}}{_IPV4_EMBEDDED}"
    rf"|(?:{_IPV6_HEX}:){{1,5}}:(?:(?:{_IPV6_HEX}:){{0,4}}){_IPV4_EMBEDDED}"
    rf"|::(?:(?:{_IPV6_HEX}:){{0,5}}){_IPV4_EMBEDDED}"
    rf"|(?:{_IPV6_HEX}:){{7}}{_IPV6_HEX}"
    rf"|(?:{_IPV6_HEX}:){{1,7}}:"
    rf"|(?:{_IPV6_HEX}:){{1,6}}:{_IPV6_HEX}"
    rf"|(?:{_IPV6_HEX}:){{1,5}}(?::{_IPV6_HEX}){{1,2}}"
    rf"|(?:{_IPV6_HEX}:){{1,4}}(?::{_IPV6_HEX}){{1,3}}"
    rf"|(?:{_IPV6_HEX}:){{1,3}}(?::{_IPV6_HEX}){{1,4}}"
    rf"|(?:{_IPV6_HEX}:){{1,2}}(?::{_IPV6_HEX}){{1,5}}"
    rf"|{_IPV6_HEX}:(?::{_IPV6_HEX}){{1,6}}"
    r"|:(?:(?::[0-9A-Fa-f]{1,4}){1,7}|:)"
    r")"
    r"(?![0-9A-Fa-f:.\w])"
)
_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])"
    r"(?>[A-Za-z0-9._%+-]+)@"
    r"(?>(?:[A-Za-z0-9-]+\.)+)"
    r"[A-Za-z]{2,24}\b"
)
_DOMAIN_NAMES = r"domain|fqdn|hostname|host|computer|url|uri|dns|query"
_DOMAIN_KV = re.compile(
    r"(?i)\b(" + _DOMAIN_NAMES + r")\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s,;&}]+)"
)
_DOMAIN_JSON = re.compile(r'(?i)("(?:' + _DOMAIN_NAMES + r')"\s*:\s*)"[^"]*"')
_DOMAIN_FREE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])"
    r"(?>(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+)"
    r"[A-Za-z][A-Za-z0-9-]{0,23}"
    r"(?![A-Za-z0-9_.-])"
)
_FILE_EXTENSIONS = frozenset(
    {
        "pdf", "md", "txt", "log", "json", "ndjson", "jsonl", "cef", "leef",
        "kv", "py", "pyc", "exe", "dll", "so", "yml", "yaml", "xml", "html",
        "htm", "css", "js", "ts", "tsx", "jsx", "csv", "zip", "tar", "gz",
        "tgz", "bz2", "xz", "7z", "rar", "png", "jpg", "jpeg", "gif", "svg",
        "ico", "bmp", "webp", "doc", "docx", "xls", "xlsx", "ppt", "pptx",
        "ini", "cfg", "conf", "toml", "env", "bak", "tmp", "sh", "ps1",
        "bat", "cmd", "java", "go", "rs", "c", "h", "cpp", "hpp", "rb",
        "php", "sql", "db", "sqlite", "lock", "map", "pem", "crt", "key",
        "bin", "dat", "out", "err",
    }
)
_USER_COLON = re.compile(
    r'(?i)(?<![\"\w])(' + _USER_NAMES + r')\s*:\s*'
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)
_EVENT_NAME_KEY = r"(?:event[ _:.-]?name|qidname)"
_NAMED_USER_FREE_KEYS = (
    r"user(?:name|id|[_-](?:id|name))?|"
    r"src[_-]?user|dst[_-]?user|source[_-]?user|destination[_-]?user|"
    r"account|subject|email|owner"
)
_TRIGGER_USER_FREE_KEYS = r"login(?:[ _-]?name)?|for|by|as"
_FREE_STOPWORDS = (
    r"the|a|an|this|that|these|those|each|all|any|and|or|not|is|was|are|"
    r"were|be|been|being|to|of|in|on|at|with|from|by|for|as|user|users|"
    r"account|login|success|failure|event|host|port|ssh2|invalid|"
    r"authentication|authorization|verification|validation|identification|"
    r"access|denied|refused|failed|accepted|unknown|none|id|service|services|"
    r"today|yesterday|tomorrow|successful|unsuccessful|completed"
)
_USER_FREE_NAMED = re.compile(
    r"(?i)\b(" + _NAMED_USER_FREE_KEYS + r")"
    r"(\s+\(?(?:(?:invalid\s+)?(?:user\s+)?)?)"
    r"(?!(?:" + _FREE_STOPWORDS + r")\b)"
    r"(?!(?:" + _USER_NAMES + r"|" + _EVENT_NAME_KEY + r")[ \t]*=)"
    r"(\"[^\"]*\"|'[^']*'|[A-Za-z][A-Za-z0-9._\\-]{1,63})"
    r"(?![A-Za-z0-9_.\\-])"
    r"(?:(?P<sep>[=/])(?P<pair>\"[^\"]*\"|'[^']*'|[A-Za-z][A-Za-z0-9._\\-]{0,63}))?"
)
_USER_FREE_TRIGGER = re.compile(
    r"(?i)\b(" + _TRIGGER_USER_FREE_KEYS + r")"
    r"(\s+\(?(?:(?:invalid\s+)?(?:user\s+)?)?)"
    r"(?!(?:" + _FREE_STOPWORDS + r")\b)"
    r"(?!(?:" + _USER_NAMES + r"|" + _EVENT_NAME_KEY + r")[ \t]*=)"
    r"(?![A-Za-z_][A-Za-z0-9_.-]*[ \t]*=)"
    r"(\"[^\"]*\"|'[^']*'|[A-Za-z][A-Za-z0-9._\\-]{1,63})"
    r"(?![A-Za-z0-9_.\\-])"
    r"(?:(?P<sep>/)(?P<pair>\"[^\"]*\"|'[^']*'|[A-Za-z][A-Za-z0-9._\\-]{0,63}))?"
)
_EVENT_NAME_LABEL = re.compile(r"^event-[1-9][0-9]*$")
_EVENT_KEY_BARE = re.compile(
    r"(?i)" + _EVENT_NAME_KEY + r"[ \t]*[=:][ \t]*"
)
_EVENT_KEY_QUOTED = re.compile(
    r"(?i)([\"'])" + _EVENT_NAME_KEY + r"\1[ \t]*[=:][ \t]*"
)
_ANY_ASSIGN_KEY = re.compile(
    r"(?i)(?:\"[^\"\r\n]{1,60}\"|'[^'\r\n]{1,60}'|[A-Za-z_][A-Za-z0-9_.-]*)[ \t]*="
)
_ANY_COLON_KEY = re.compile(
    r"(?i)[A-Za-z_][A-Za-z0-9_.-]*[ \t]*:(?![:/])"
)
_AMBIGUOUS_FILE_EXTENSIONS = frozenset({"md", "sh", "so", "rs"})
_FILE_BASENAMES = frozenset(
    {
        "report",
        "readme",
        "notes",
        "file",
        "doc",
        "config",
        "index",
        "license",
        "changelog",
        "summary",
        "draft",
        "plan",
        "spec",
        "app",
        "script",
        "test",
        "data",
        "result",
        "output",
        "evidence",
        "ticket",
    }
)
_FILE_CONTEXT = re.compile(
    r"(?i)(?:attached|attachment|file|filename|path|document|doc|download|"
    r"upload|saved|opened|created|edited|src|source)[ \t]*[:=]?[ \t]*$"
)
_EVENT_NAME_NORMALIZED_KEYS = frozenset({"eventname", "qidname"})
_EVENT_NAME_HEADER = re.compile(r"(?i)^(?:event[ _:.-]?name|qidname)$")
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)

_ADEF_TYPES: dict[FieldType, Literal["text", "number", "boolean", "timestamp", "enum"]] = {
    "ip": "text",
    "int": "number",
    "long": "number",
    "keyword": "text",
    "text": "text",
    "boolean": "boolean",
    "timestamp": "timestamp",
    "enum": "enum",
}

_SOURCE_HINTS: dict[str, tuple[str, str]] = {
    "windows_security": ("endpoint-security", "Microsoft Windows Security Event Log"),
    "fgt_traffic": ("firewall", "Fortinet FortiGate Security Gateway"),
    "fortigate": ("firewall", "Fortinet FortiGate Security Gateway"),
    "pa_series": ("firewall", "Palo Alto PA Series"),
    "linux_os": ("operating-system", "Linux OS"),
    "ms_dns_debug": ("dns", "Microsoft DNS Debug"),
    "postgresql_audit": ("database", "PostgreSQL Audit"),
    "scada": ("industrial-control", "SCADA"),
    "iis": ("web-server", "Microsoft IIS"),
    "exchange": ("mail-server", "Microsoft Exchange Server"),
    "squid": ("web-proxy", "Squid Web Proxy"),
    "huawei_ar": ("network-router", "Huawei AR Series Router"),
    "keriocontrol": ("firewall", "KerioControl"),
}

__all__ = [
    "ACCEPTED_ACTION",
    "AGENT_MUTATING_TOOLS",
    "ALLOWED_CONTENT_TYPES",
    "DENIED_ACTION",
    "FIELD_TYPES",
    "HUMAN_ONLY_TOOLS",
    "HUNT_ONBOARDING_PROFILE",
    "KNOWN_FORMATS",
    "LEGACY_ONBOARDING_PROFILE",
    "MAX_UPLOAD_BYTES",
    "PROPOSED_ACTION",
    "REJECTED_ACTION",
    "UNSAFE_TEXT_MARKERS",
    "ChatMessageIn",
    "FieldSuggestionOut",
    "FieldSuggestionSetIn",
    "MessageOut",
    "OnboardingDecisionOut",
    "OnboardingParseError",
    "OnboardingProposalRef",
    "RedactionProfile",
    "RevisionProposalRequest",
    "SuggestedField",
    "SuggestionPreviewOut",
    "SuggestionRequest",
    "ThreadCreateIn",
    "ThreadOut",
    "UploadIn",
    "UploadedFileOut",
    "analyze_upload",
    "append_message",
    "assert_agent_tool_allowed",
    "build_suggestion",
    "create_thread",
    "decide_suggestion",
    "decode_upload",
    "get_suggestion",
    "list_messages",
    "list_threads",
    "preview_suggestion",
    "redact_text",
    "store_upload",
    "suggest_from_text",
    "suggestion_digest",
]

FIELD_TYPES = (
    "ip",
    "int",
    "long",
    "keyword",
    "text",
    "boolean",
    "timestamp",
    "enum",
)


class OnboardingParseError(BoundedParseError):
    """A bounded onboarding refusal with a stable, non-provider code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class StewardRoleRequired(ForbiddenError):
    """A proposal that can become an inventory revision needs a steward."""

    message = "Only a CUSTOMER_STEWARD can propose a field suggestion"


class UploadPayloadCleared(AppError):
    """A retention purge cleared the stored payload; only metadata remains.

    Migration 0051 makes `onboarding.uploaded_files.payload` nullable and keeps
    the row, digest and audit trail. A reader that needs the bytes must fail as
    a domain error, never as a TypeError that surfaces as a 500.
    """

    status_code = 410
    code = "UPLOAD_PAYLOAD_CLEARED"
    message = "The stored upload payload was cleared by retention"


class SuggestedField(BaseModel):
    """One proposed field; examples are already redacted."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME, pattern=_FIELD_NAME.pattern)
    type: FieldType
    examples: list[str] = Field(default_factory=list, max_length=MAX_EXAMPLES)
    aliases: list[str] = Field(default_factory=list, max_length=MAX_ALIASES)
    pii: bool = False

    @field_validator("examples")
    @classmethod
    def _bounded_examples(cls, values: list[str]) -> list[str]:
        if any(not value or len(value) > MAX_EXAMPLE for value in values):
            raise ValueError("an example is empty or longer than the bound")
        return values

    @field_validator("aliases")
    @classmethod
    def _bounded_aliases(cls, values: list[str]) -> list[str]:
        if any(not value or len(value) > MAX_NAME for value in values):
            raise ValueError("an alias is empty or longer than the bound")
        if len(values) != len(set(values)):
            raise ValueError("aliases must be unique")
        return values


class FieldSuggestionSetIn(BaseModel):
    """The frozen proposal shape published to M7-C."""

    model_config = ConfigDict(extra="forbid")

    sourceCategory: str = Field(min_length=1, max_length=MAX_NAME)
    product: str = Field(min_length=1, max_length=MAX_NAME)
    fields: list[SuggestedField] = Field(min_length=1, max_length=MAX_FIELDS)

    @model_validator(mode="after")
    def _unique_fields(self) -> FieldSuggestionSetIn:
        names = [field.name for field in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("field names must be unique within a proposal")
        return self


class FieldSuggestionOut(FieldSuggestionSetIn):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    status: Literal["PROPOSED"] = "PROPOSED"
    sourceDigest: str = Field(min_length=MAX_SOURCE_DIGEST, max_length=MAX_SOURCE_DIGEST)
    reviewerId: uuid.UUID | None = None
    rationale: str | None = Field(default=None, max_length=MAX_RATIONALE)
    createdAt: datetime


class OnboardingProposalRef(BaseModel):
    """The frozen pointer M7-C consumes; carries no raw log content."""

    model_config = ConfigDict(extra="forbid")

    suggestionId: uuid.UUID
    sourceDigest: str = Field(min_length=MAX_SOURCE_DIGEST, max_length=MAX_SOURCE_DIGEST)
    fieldNames: list[str] = Field(min_length=1, max_length=MAX_FIELDS)


class ThreadCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_TITLE)


class ThreadOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    title: str
    createdAt: datetime


class ChatMessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threadId: uuid.UUID
    role: MessageRole
    content: str = Field(min_length=1, max_length=MAX_MESSAGE)


class MessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    threadId: uuid.UUID
    role: MessageRole
    content: str
    createdAt: datetime


class UploadIn(BaseModel):
    """One base64 file per message; the decoded size is bounded server-side."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=MAX_FILENAME)
    contentType: str = Field(min_length=1, max_length=100)
    contentBase64: str = Field(min_length=1, max_length=MAX_BASE64)


class UploadedFileOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    digest: str = Field(min_length=64, max_length=64)
    sizeBytes: int = Field(ge=1, le=MAX_UPLOAD_BYTES)
    contentType: str


class SuggestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    maskIps: bool = False
    maskUsernames: bool = False
    sourceCategory: str | None = Field(default=None, max_length=MAX_NAME)
    product: str | None = Field(default=None, max_length=MAX_NAME)


class RevisionProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestionId: uuid.UUID
    expectedRevisionId: uuid.UUID
    decision: Decision
    reviewerId: uuid.UUID | None = None
    rationale: str = Field(default="", max_length=MAX_RATIONALE)


class PreviewEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    op: Literal["added", "changed", "unchanged"]
    before: str | None
    after: str | None


class SuggestionPreviewOut(BaseModel):
    """Preview-diff a human reads before deciding."""

    model_config = ConfigDict(extra="forbid")

    suggestionId: uuid.UUID
    sourceDigest: str
    inventoryRevisionId: uuid.UUID | None = None
    inventoryRevisionNo: int | None = None
    entries: list[PreviewEntry]


class OnboardingDecisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestionId: uuid.UUID
    decision: Decision
    status: Literal["ACCEPTED", "REJECTED"]
    reviewerId: uuid.UUID
    rationale: str
    inventoryRevisionId: uuid.UUID | None = None
    inventoryDigest: str | None = None
    declarationRevisionId: uuid.UUID | None = None
    declarationDigest: str | None = None
    auditId: uuid.UUID
    decidedAt: datetime


@dataclass(frozen=True)
class UploadRow:
    id: uuid.UUID
    customer_id: uuid.UUID
    thread_id: uuid.UUID
    message_id: uuid.UUID
    filename: str
    digest: str
    payload: bytes


@dataclass(frozen=True)
class RedactionProfile:
    """Identifier families one redaction pass masks; secrets are always masked."""

    mask_ips: bool = False
    mask_usernames: bool = False
    mask_domains: bool = False
    mask_uuids: bool = False
    mask_event_names: bool = False


# The legacy onboarding path keeps its historical defaults; hunt uploads mask identifiers.
LEGACY_ONBOARDING_PROFILE = RedactionProfile()
HUNT_ONBOARDING_PROFILE = RedactionProfile(
    mask_ips=True,
    mask_usernames=True,
    mask_domains=True,
    mask_uuids=True,
    mask_event_names=True,
)


def _unquoted(raw_value: str) -> str:
    if (
        len(raw_value) >= 2
        and raw_value[0] == raw_value[-1]
        and raw_value[0] in "\"'"
    ):
        return raw_value[1:-1]
    return raw_value


def _event_name_raw(raw_token: str) -> str:
    if (
        len(raw_token) >= 2
        and raw_token[0] == raw_token[-1]
        and raw_token[0] in "\"'"
    ):
        inner = raw_token[1:-1]
        if raw_token[0] == '"':
            try:
                decoded = json.loads(raw_token)
            except ValueError:
                return inner.strip()
            if isinstance(decoded, str):
                return decoded.strip()
        return inner.replace("\\'", "'").strip()
    return raw_token.strip()


def _quoted_end(text: str, start: int) -> int:
    quote = text[start]
    index = start + 1
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == quote:
            return index + 1
        if char in "\r\n":
            return -1
        index += 1
    return -1


def _unquoted_event_end(text: str, start: int) -> int:
    length = len(text)
    index = start
    while index < length:
        char = text[index]
        if char in "\r\n,;&}\"'":
            break
        if char in " \t":
            next_index = index
            while next_index < length and text[next_index] in " \t":
                next_index += 1
            if (
                _ANY_ASSIGN_KEY.match(text, next_index) is not None
                or _ANY_COLON_KEY.match(text, next_index) is not None
            ):
                break
            index = next_index
            continue
        index += 1
    end = index
    while end > start and text[end - 1] in " \t":
        end -= 1
    return end


def _is_event_name_key(key: str) -> bool:
    return re.sub(r"[^a-z0-9]+", "", key.lower()) in _EVENT_NAME_NORMALIZED_KEYS


def _event_name_labels(raw_values: set[str]) -> dict[str, str]:
    return {
        raw: f"event-{index}"
        for index, raw in enumerate(
            sorted(
                raw
                for raw in raw_values
                if raw and not _is_masked(raw) and not _EVENT_NAME_LABEL.fullmatch(raw)
            ),
            start=1,
        )
    }


def _json_event_values(
    value: Any, raw_values: set[str], *, in_event: bool = False
) -> None:
    if isinstance(value, str):
        if in_event:
            raw = value.strip()
            if raw and not _is_masked(raw) and not _EVENT_NAME_LABEL.fullmatch(raw):
                raw_values.add(raw)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _json_event_values(
                item,
                raw_values,
                in_event=in_event or _is_event_name_key(str(key)),
            )
        return
    if isinstance(value, list):
        for item in value:
            _json_event_values(item, raw_values, in_event=in_event)


def _json_apply_event_labels(
    value: Any,
    labels: Mapping[str, str],
    *,
    in_event: bool = False,
) -> Any:
    if isinstance(value, str):
        if not in_event:
            return value
        label = labels.get(value.strip())
        return label if label is not None else value
    if isinstance(value, dict):
        return {
            key: _json_apply_event_labels(
                item,
                labels,
                in_event=in_event or _is_event_name_key(str(key)),
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _json_apply_event_labels(item, labels, in_event=in_event)
            for item in value
        ]
    return value


_JSON_SKIP_LINE = object()


def _redact_json_event_names(text: str) -> str | None:
    if not text.strip():
        return None
    try:
        whole = json.loads(text)
    except ValueError:
        pass
    else:
        raw_values: set[str] = set()
        _json_event_values(whole, raw_values)
        labels = _event_name_labels(raw_values)
        if not labels:
            return text
        return json.dumps(
            _json_apply_event_labels(whole, labels), ensure_ascii=False
        )
    parsed_lines: list[tuple[str, str, object]] = []
    found_json = False
    for line in text.splitlines(keepends=True):
        if line.endswith("\r\n"):
            body, ending = line[:-2], "\r\n"
        elif line.endswith("\n"):
            body, ending = line[:-1], "\n"
        elif line.endswith("\r"):
            body, ending = line[:-1], "\r"
        else:
            body, ending = line, ""
        if not body.strip():
            parsed_lines.append((body, ending, _JSON_SKIP_LINE))
            continue
        try:
            parsed = json.loads(body)
        except ValueError:
            return None
        parsed_lines.append((body, ending, parsed))
        found_json = True
    if not found_json:
        return None
    raw_values = set()
    for _, _, parsed in parsed_lines:
        if parsed is not _JSON_SKIP_LINE:
            _json_event_values(parsed, raw_values)
    labels = _event_name_labels(raw_values)
    if not labels:
        return text
    output: list[str] = []
    for body, ending, parsed in parsed_lines:
        if parsed is _JSON_SKIP_LINE:
            output.append(body + ending)
        else:
            output.append(
                json.dumps(
                    _json_apply_event_labels(parsed, labels), ensure_ascii=False
                )
                + ending
            )
    return "".join(output)


def _event_name_spans(text: str) -> list[tuple[int, int, str, str]]:
    spans: list[tuple[int, int, str, str]] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in "\"'":
            quoted_key = _EVENT_KEY_QUOTED.match(text, index)
            if quoted_key is not None:
                value_start = quoted_key.end()
            elif index == 0 or not text[index - 1].isalnum():
                end = _quoted_end(text, index)
                if end != -1:
                    index = end
                    continue
                index += 1
                continue
            else:
                index += 1
                continue
        else:
            quoted_key = None
            value_start = index
            if index > 0 and (text[index - 1].isalnum() or text[index - 1] == "_"):
                index += 1
                continue
            bare_key = _EVENT_KEY_BARE.match(text, index)
            if bare_key is None:
                index += 1
                continue
            value_start = bare_key.end()
        if value_start >= length or text[value_start] in "\r\n,;&}":
            index = max(index + 1, value_start)
            continue
        if text[value_start] in "\"'":
            end = _quoted_end(text, value_start)
            if end != -1:
                token = text[value_start:end]
                raw = _event_name_raw(token)
                if raw:
                    spans.append((value_start, end, raw, token))
                index = end
                continue
        else:
            end = _unquoted_event_end(text, value_start)
            if end > value_start:
                token = text[value_start:end]
                raw = token.strip()
                if raw:
                    spans.append((value_start, end, raw, token))
                index = end
                continue
        index = max(index + 1, value_start)
    return spans


def _csv_event_cells(text: str) -> list[tuple[int, int, str]]:
    cells: list[tuple[int, int, str]] = []
    columns: list[int] = []
    for line_no, line in enumerate(text.splitlines()):
        if not line.strip():
            columns = []
            continue
        try:
            header = next(csv.reader([line]))
        except csv.Error:
            continue
        header_columns = [
            index
            for index, cell in enumerate(header)
            if _EVENT_NAME_HEADER.fullmatch(cell.strip())
        ]
        if header_columns:
            columns = header_columns
            continue
        if not columns:
            continue
        try:
            row = next(csv.reader([line]))
        except csv.Error:
            continue
        for column in columns:
            if column < len(row):
                raw = row[column].strip()
                if raw:
                    cells.append((line_no, column, raw))
    return cells


def _redact_csv_event_names(
    text: str,
    cells: list[tuple[int, int, str]],
    labels: Mapping[str, str],
) -> str:
    if not cells:
        return text
    lines = text.splitlines(keepends=True)
    for line_no, column, _ in cells:
        line = lines[line_no]
        if line.endswith("\r\n"):
            ending = "\r\n"
        elif line.endswith("\n"):
            ending = "\n"
        else:
            ending = ""
        body = line[: -len(ending)] if ending else line
        try:
            row = next(csv.reader([body]))
        except csv.Error:
            continue
        if column >= len(row):
            continue
        label = labels.get(row[column].strip())
        if label is None:
            continue
        row[column] = label
        buffer = io.StringIO()
        csv.writer(buffer, lineterminator="").writerow(row)
        lines[line_no] = buffer.getvalue() + ending
    return "".join(lines)


def _redact_event_names(text: str) -> str:
    """Replace each distinct EVENT NAME value with an opaque ``event-N`` label."""
    structured = _redact_json_event_names(text)
    if structured is not None:
        return structured
    spans = _event_name_spans(text)
    csv_cells = _csv_event_cells(text)
    raw_values = {raw for _, _, raw, _ in spans}
    raw_values.update(raw for _, _, raw in csv_cells)
    labels = _event_name_labels(raw_values)
    if not labels:
        return text

    pieces: list[str] = []
    cursor = 0
    for start, end, raw, token in spans:
        label = labels.get(raw)
        if label is None:
            continue
        pieces.append(text[cursor:start])
        quote = token[0] if token[0] in "\"'" else ""
        pieces.append(f"{quote}{label}{quote}")
        cursor = end
    pieces.append(text[cursor:])
    replaced = "".join(pieces)
    return _redact_csv_event_names(replaced, csv_cells, labels)


def _redact_free_domain(match: re.Match[str]) -> str:
    token = match.group(0)
    after = match.string[match.end() : match.end() + 8].lstrip(" \t")
    if after.startswith("="):
        return token
    extension = token.rsplit(".", 1)[-1].lower()
    if extension not in _FILE_EXTENSIONS:
        return "***"
    if extension in _AMBIGUOUS_FILE_EXTENSIONS:
        basename = token.rsplit(".", 1)[0]
        before = match.string[max(0, match.start() - 32) : match.start()]
        if (
            basename.isupper()
            or basename[:1].isupper()
            or basename.lower() in _FILE_BASENAMES
            or _FILE_CONTEXT.search(before) is not None
        ):
            return token
        return "***"
    return token


def _redact_user_free_match(match: re.Match[str]) -> str:
    replacement = match.group(1) + match.group(2) + "***"
    separator = match.group("sep")
    if separator is not None:
        replacement += separator + "***"
    return replacement


def _redact_trigger_user_free_match(match: re.Match[str]) -> str:
    replacement = match.group(1) + match.group(2) + "***"
    if match.group("sep") is not None:
        replacement += "/***"
    return replacement


def redact_text(
    text: str,
    *,
    mask_ips: bool = False,
    mask_usernames: bool = False,
    mask_domains: bool = False,
    mask_uuids: bool = False,
    mask_event_names: bool = False,
) -> str:
    """Mask secrets always; identifiers only when configured.

    Secrets are removed before storage and before any port call. Identifier
    masking stays configurable so legacy onboarding keeps its defaults while
    the hunt profile can mask IPs (v4/v6), usernames (key/value and free text),
    emails, domains, UUIDs and EVENT NAME values before storage.
    """
    value = _SECRET_JSON.sub(r'\1"***"', text)
    value = _SECRET_KV.sub(r"\1=***", value)
    value = _SECRET_COLON.sub(r"\1: ***", value)
    if mask_event_names:
        value = _redact_event_names(value)
    if mask_ips:
        value = _IPV6.sub("***", value)
        value = _IPV4.sub("***", value)
    if mask_uuids:
        value = _UUID.sub("***", value)
    if mask_usernames or mask_domains:
        value = _EMAIL.sub("***", value)
    if mask_domains:
        value = _DOMAIN_JSON.sub(r'\1"***"', value)
        value = _DOMAIN_KV.sub(r"\1=***", value)
        value = _DOMAIN_FREE.sub(_redact_free_domain, value)
    if mask_usernames:
        value = _USER_JSON.sub(r'\1"***"', value)
        value = _USER_KV.sub(r"\1=***", value)
        value = _USER_COLON.sub(r"\1: ***", value)
        value = _USER_FREE_NAMED.sub(_redact_user_free_match, value)
        value = _USER_FREE_TRIGGER.sub(_redact_trigger_user_free_match, value)
    return value


def _is_masked(value: str) -> bool:
    return bool(_MASKED.search(value))


def _infer_type(name: str, values: Sequence[str]) -> FieldType:
    lowered = name.lower()
    if lowered in _IP_FIELDS or lowered.endswith("_ip"):
        return "ip"
    if lowered in _INT_FIELDS:
        return "int"
    if lowered in _LONG_FIELDS:
        return "long"
    if lowered in _TIMESTAMP_FIELDS:
        return "timestamp"
    cleaned = [value for value in values if value]
    if cleaned:
        if all(value.lower() in {"true", "false"} for value in cleaned):
            return "boolean"
        if all(re.fullmatch(r"-?\d+", value) for value in cleaned):
            largest = max(abs(int(value)) for value in cleaned)
            return "long" if largest > 2_147_483_647 else "int"
        if all(_looks_like_timestamp(value) for value in cleaned):
            return "timestamp"
        if all(
            len(value) <= 64 and not any(ch.isspace() for ch in value)
            for value in cleaned
        ):
            return "keyword"
    return "text"


def _looks_like_timestamp(value: str) -> bool:
    return bool(
        re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?",
            value,
        )
    )


def _distinct(values: Sequence[object], *, limit: int = MAX_EXAMPLES) -> list[str]:
    seen: list[str] = []
    for value in values:
        text_value = str(value)[:MAX_EXAMPLE]
        if text_value and text_value not in seen:
            seen.append(text_value)
        if len(seen) >= limit:
            break
    return seen


def _source_from_filename(filename: str) -> tuple[str, str]:
    stem = filename.rsplit(".", 1)[0].strip().lower()
    for key, hint in _SOURCE_HINTS.items():
        if key in stem:
            return hint
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", stem).strip("-")[:MAX_NAME]
    return "unclassified", cleaned or "unknown-source"


def build_suggestion(
    parsed: ParsedLog,
    *,
    source_category: str,
    product: str,
    mask_ips: bool = False,
    mask_usernames: bool = False,
) -> FieldSuggestionSetIn:
    """Turn parsed records into bounded fields; no raw row is ever returned."""
    assert_safe_content({"records": list(parsed.records)})
    names = parsed.field_names()
    if len(names) > MAX_FIELDS:
        raise OnboardingParseError(
            "FIELD_LIMIT",
            f"the log has {len(names)} fields; at most {MAX_FIELDS} are allowed",
        )
    examples_by_name: dict[str, list[str]] = {}
    for name in names:
        examples_by_name[name] = _distinct(
            [record.get(name) for record in parsed.records if record.get(name) is not None]
        )
    fields: list[SuggestedField] = []
    for name in sorted(examples_by_name):
        if not _FIELD_NAME.fullmatch(name):
            continue
        examples = examples_by_name[name]
        masked = any(_is_masked(value) for value in examples)
        if masked:
            examples = ["***"]
        fields.append(
            SuggestedField(
                name=name,
                type=_infer_type(name, examples_by_name[name]),
                examples=examples,
                aliases=list(_FIELD_ALIASES.get(name.lower(), ())),
                pii=masked or name.lower() in _PII_FIELDS,
            )
        )
    if not fields:
        raise OnboardingParseError("NO_FIELDS", "no bounded fields were detected")
    return FieldSuggestionSetIn(
        sourceCategory=source_category or "unclassified",
        product=product or "unknown-source",
        fields=fields,
    )


def _validate_filename(filename: str) -> None:
    lowered = filename.strip().lower()
    if not lowered or "." not in lowered:
        raise OnboardingParseError("TYPE_LIMIT", "the file must carry an extension")
    extension = "." + lowered.rsplit(".", 1)[1]
    if extension not in ALLOWED_EXTENSIONS:
        raise OnboardingParseError("TYPE_LIMIT", "the file extension is not allowed")


def decode_upload(body: UploadIn) -> bytes:
    """Decode and bound one upload before anything is stored or parsed."""
    _validate_filename(body.filename)
    if body.contentType.lower() not in ALLOWED_CONTENT_TYPES:
        raise OnboardingParseError("TYPE_LIMIT", "the content type is not allowed")
    if len(body.contentBase64) > MAX_BASE64:
        raise OnboardingParseError("SIZE_LIMIT", "the encoded upload is too large")
    try:
        data = base64.b64decode(body.contentBase64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise OnboardingParseError(
            "ENCODING", "the upload is not valid base64"
        ) from exc
    if not data:
        raise OnboardingParseError("EMPTY_DOCUMENT", "the upload is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise OnboardingParseError("SIZE_LIMIT", "the upload exceeds the bounded size")
    return data


def assert_agent_tool_allowed(tool: str) -> None:
    """The chat agent proposes; it can never approve, reject or decide."""
    if tool in HUMAN_ONLY_TOOLS or tool not in AGENT_MUTATING_TOOLS:
        raise ForbiddenError("The chat agent may only propose revisions")


def _require_customer(identity: Identity, customer_id: uuid.UUID) -> None:
    require_customer_access(identity, customer_id)


# --- projections ------------------------------------------------------------


def _thread_rows(
    session: Session, customer_ids: Sequence[uuid.UUID]
) -> list[Mapping[str, Any]]:
    result = session.execute(
        text(
            "SELECT id, customer_id, title, created_at "
            "FROM onboarding.authorized_threads(CAST(:ids AS uuid[])) "
            "ORDER BY created_at, id"
        ),
        {"ids": [str(item) for item in customer_ids]},
    )
    return [cast(Mapping[str, Any], row) for row in result.mappings().all()]


def _thread_row(
    session: Session, customer_ids: Sequence[uuid.UUID], thread_id: uuid.UUID
) -> Mapping[str, Any] | None:
    row = session.execute(
        text(
            "SELECT id, customer_id, title, created_at "
            "FROM onboarding.authorized_threads(CAST(:ids AS uuid[])) "
            "WHERE id = :thread"
        ),
        {"ids": [str(item) for item in customer_ids], "thread": thread_id},
    ).mappings().one_or_none()
    return cast(Mapping[str, Any], row) if row is not None else None


def _message_rows(
    session: Session, customer_ids: Sequence[uuid.UUID], thread_id: uuid.UUID
) -> list[Mapping[str, Any]]:
    result = session.execute(
        text(
            "SELECT id, customer_id, thread_id, role, content, created_at "
            "FROM onboarding.authorized_messages("
            "CAST(:ids AS uuid[]), CAST(:thread AS uuid)) "
            "ORDER BY created_at, id"
        ),
        {"ids": [str(item) for item in customer_ids], "thread": thread_id},
    )
    return [cast(Mapping[str, Any], row) for row in result.mappings().all()]


def _upload_rows(
    session: Session,
    customer_ids: Sequence[uuid.UUID],
    thread_id: uuid.UUID,
    *,
    message_id: uuid.UUID | None = None,
) -> list[Mapping[str, Any]]:
    """Metadata only: the stored payload never leaves the database for a lookup."""
    result = session.execute(
        text(
            "SELECT id, customer_id, thread_id, message_id, filename, "
            "content_type, size_bytes, digest, storage_ref, created_at "
            "FROM onboarding.authorized_upload_meta("
            "CAST(:ids AS uuid[]), CAST(:thread AS uuid), CAST(:message AS uuid)) "
            "ORDER BY created_at, id"
        ),
        {
            "ids": [str(item) for item in customer_ids],
            "thread": thread_id,
            "message": message_id,
        },
    )
    return [cast(Mapping[str, Any], row) for row in result.mappings().all()]


def _suggestion_rows(
    session: Session, customer_ids: Sequence[uuid.UUID], thread_id: uuid.UUID | None
) -> list[Mapping[str, Any]]:
    result = session.execute(
        text(
            "SELECT id, customer_id, thread_id, upload_id, source_category, "
            "product, detected_format, source_digest, suggestion, proposed_by, "
            "status, rationale, created_at "
            "FROM onboarding.authorized_suggestions("
            "CAST(:ids AS uuid[]), CAST(:thread AS uuid)) "
            "ORDER BY created_at, id"
        ),
        {"ids": [str(item) for item in customer_ids], "thread": thread_id},
    )
    return [cast(Mapping[str, Any], row) for row in result.mappings().all()]


def _suggestion_row(
    session: Session, customer_ids: Sequence[uuid.UUID], suggestion_id: uuid.UUID
) -> Mapping[str, Any] | None:
    row = session.execute(
        text(
            "SELECT id, customer_id, thread_id, upload_id, source_category, "
            "product, detected_format, source_digest, suggestion, proposed_by, "
            "status, rationale, created_at "
            "FROM onboarding.authorized_suggestion("
            "CAST(:ids AS uuid[]), CAST(:suggestion AS uuid))"
        ),
        {
            "ids": [str(item) for item in customer_ids],
            "suggestion": suggestion_id,
        },
    ).mappings().one_or_none()
    return cast(Mapping[str, Any], row) if row is not None else None


# --- chat and uploads -------------------------------------------------------


def create_thread(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, body: ThreadCreateIn
) -> ThreadOut:
    _require_customer(identity, customer_id)
    thread_id = uuid.uuid4()
    title = " ".join(body.title.split())
    try:
        session.execute(
            text(
                "INSERT INTO onboarding.chat_threads "
                "(id, customer_id, title, scope_key, created_by) VALUES "
                "(:id, :customer, :title, :scope, :created_by)"
            ),
            {
                "id": thread_id,
                "customer": customer_id,
                "title": title,
                "scope": f"customer:{customer_id}",
                "created_by": identity.user_id,
            },
        )
    except IntegrityError as exc:
        raise ConflictError("The chat thread could not be created") from exc
    row = _thread_row(session, identity.customer_ids, thread_id)
    if row is None:
        raise RuntimeError("the chat thread was not readable after insert")
    return ThreadOut(
        id=thread_id,
        customerId=customer_id,
        title=title,
        createdAt=cast(datetime, row["created_at"]),
    )


def list_threads(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> list[ThreadOut]:
    _require_customer(identity, customer_id)
    return [
        ThreadOut(
            id=cast(uuid.UUID, row["id"]),
            customerId=cast(uuid.UUID, row["customer_id"]),
            title=str(row["title"]),
            createdAt=cast(datetime, row["created_at"]),
        )
        for row in _thread_rows(session, [customer_id])
    ]


def append_message(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
    body: ChatMessageIn,
) -> MessageOut:
    _require_customer(identity, customer_id)
    if body.threadId != thread_id:
        raise ValidationError("threadId does not match the path")
    if _thread_row(session, identity.customer_ids, thread_id) is None:
        raise NotFoundError("Chat thread not found")
    assert_safe_content({"content": body.content})
    message_id = uuid.uuid4()
    try:
        session.execute(
            text(
                "INSERT INTO onboarding.chat_messages "
                "(id, customer_id, thread_id, role, content, created_by) VALUES "
                "(:id, :customer, :thread, :role, :content, :created_by)"
            ),
            {
                "id": message_id,
                "customer": customer_id,
                "thread": thread_id,
                "role": body.role,
                "content": body.content,
                "created_by": identity.user_id,
            },
        )
    except IntegrityError as exc:
        raise integrity_error(
            exc, conflict="The chat message could not be created",
            missing="Chat thread not found",
        ) from exc
    for row in _message_rows(session, [customer_id], thread_id):
        if cast(uuid.UUID, row["id"]) == message_id:
            return MessageOut(
                id=message_id,
                threadId=thread_id,
                role=cast(MessageRole, row["role"]),
                content=str(row["content"]),
                createdAt=cast(datetime, row["created_at"]),
            )
    raise RuntimeError("the chat message was not readable after insert")


def list_messages(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
) -> list[MessageOut]:
    _require_customer(identity, customer_id)
    if _thread_row(session, identity.customer_ids, thread_id) is None:
        raise NotFoundError("Chat thread not found")
    return [
        MessageOut(
            id=cast(uuid.UUID, row["id"]),
            threadId=cast(uuid.UUID, row["thread_id"]),
            role=cast(MessageRole, row["role"]),
            content=str(row["content"]),
            createdAt=cast(datetime, row["created_at"]),
        )
        for row in _message_rows(session, [customer_id], thread_id)
    ]


def store_upload(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
    message_id: uuid.UUID,
    body: UploadIn,
    profile: RedactionProfile = LEGACY_ONBOARDING_PROFILE,
) -> UploadedFileOut:
    """Store one redacted, bounded file; one file per chat message."""
    _require_customer(identity, customer_id)
    if _thread_row(session, identity.customer_ids, thread_id) is None:
        raise NotFoundError("Chat thread not found")
    if not any(
        cast(uuid.UUID, row["id"]) == message_id
        for row in _message_rows(session, [customer_id], thread_id)
    ):
        raise NotFoundError("Chat message not found")
    if _upload_rows(
        session, [customer_id], thread_id, message_id=message_id
    ):
        raise ConflictError("This message already has a file")
    data = decode_upload(body)
    try:
        raw = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OnboardingParseError(
            "ENCODING", "the uploaded log must be UTF-8 text"
        ) from exc
    # Secrets are masked before storage; identifier masking follows the profile.
    redacted = redact_text(
        raw,
        mask_ips=profile.mask_ips,
        mask_usernames=profile.mask_usernames,
        mask_domains=profile.mask_domains,
        mask_uuids=profile.mask_uuids,
        mask_event_names=profile.mask_event_names,
    )
    try:
        assert_safe_content({"payload": redacted})
    except BoundedParseError as exc:
        raise OnboardingParseError("UNSAFE_TEXT", str(exc)) from exc
    stored = redacted.encode("utf-8")
    digest = canonical_digest({"payload": redacted}, allow_nan=False)
    upload_id = uuid.uuid4()
    try:
        session.execute(
            text(
                "INSERT INTO onboarding.uploaded_files ("
                "id, customer_id, thread_id, message_id, filename, content_type, "
                "size_bytes, digest, storage_ref, payload, created_by) VALUES ("
                ":id, :customer, :thread, :message, :filename, :content_type, "
                ":size, :digest, :storage_ref, :payload, :created_by)"
            ),
            {
                "id": upload_id,
                "customer": customer_id,
                "thread": thread_id,
                "message": message_id,
                "filename": body.filename,
                "content_type": body.contentType.lower(),
                "size": len(stored),
                "digest": digest,
                "storage_ref": f"onboarding://{customer_id}/{digest}",
                "payload": stored,
                "created_by": identity.user_id,
            },
        )
    except IntegrityError as exc:
        raise ConflictError("This message already has a file") from exc
    return UploadedFileOut(
        id=upload_id,
        customerId=customer_id,
        digest=digest,
        sizeBytes=len(stored),
        contentType=body.contentType.lower(),
    )


# --- proposals --------------------------------------------------------------


def _upload_row(
    session: Session, customer_ids: Sequence[uuid.UUID], upload_id: uuid.UUID
) -> UploadRow | None:
    """Fetch one upload for a payload reader.

    A row whose payload was cleared by retention (migration 0051) raises
    `UploadPayloadCleared` here: its bytes are gone and every reader — this
    module, the hunt onboarding service and the copilot tool — must return a
    domain error instead of a TypeError that would surface as a 500.
    """
    row = session.execute(
        text(
            "SELECT id, customer_id, thread_id, message_id, filename, digest, "
            "payload FROM onboarding.authorized_upload("
            "CAST(:ids AS uuid[]), CAST(:upload AS uuid))"
        ),
        {"ids": [str(item) for item in customer_ids], "upload": upload_id},
    ).mappings().one_or_none()
    if row is None:
        return None
    stored_payload = row["payload"]
    if stored_payload is None:
        raise UploadPayloadCleared(
            f"the payload of upload {upload_id} was cleared by retention"
        )
    return UploadRow(
        id=cast(uuid.UUID, row["id"]),
        customer_id=cast(uuid.UUID, row["customer_id"]),
        thread_id=cast(uuid.UUID, row["thread_id"]),
        message_id=cast(uuid.UUID, row["message_id"]),
        filename=str(row["filename"]),
        digest=str(row["digest"]),
        payload=bytes(cast(bytes, stored_payload)),
    )


def suggest_from_text(
    text: str,
    *,
    source_category: str,
    product: str,
    mask_ips: bool,
    mask_usernames: bool,
    port: FieldSuggestionPort,
) -> tuple[FieldSuggestionSetIn, str, str]:
    """Redact, parse, and propose; the port sees only a redacted excerpt.

    Returns the proposal, the detected format and `parser`/`model` provenance.
    A deterministic format never calls the port.
    """
    redacted = redact_text(text, mask_ips=mask_ips, mask_usernames=mask_usernames)
    try:
        assert_safe_content({"payload": redacted})
    except BoundedParseError as exc:
        raise OnboardingParseError("UNSAFE_TEXT", str(exc)) from exc
    try:
        parsed = parse_log(redacted)
    except LogParseError as exc:
        raise OnboardingParseError(exc.code, str(exc)) from exc
    if parsed.format == "unknown":
        proposal = port.propose(redacted[:4000], "unknown")
        return proposal, parsed.format, "model"
    try:
        proposal = build_suggestion(
            parsed,
            source_category=source_category,
            product=product,
            mask_ips=mask_ips,
            mask_usernames=mask_usernames,
        )
    except OnboardingParseError as exc:
        if exc.code == "FIELD_LIMIT":
            raise ValidationError(str(exc)) from exc
        raise
    except PydanticValidationError as exc:
        raise ValidationError("the field proposal exceeds the bounded schema") from exc
    except BoundedParseError as exc:
        raise OnboardingParseError("UNSAFE_TEXT", str(exc)) from exc
    return proposal, parsed.format, "parser"


def analyze_upload(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    thread_id: uuid.UUID,
    upload_id: uuid.UUID,
    request: SuggestionRequest,
    port: FieldSuggestionPort | None = None,
) -> FieldSuggestionOut:
    """Parse a stored upload; call the port only for an unknown format, post-redaction."""
    _require_customer(identity, customer_id)
    if "CUSTOMER_STEWARD" not in identity.roles:
        raise StewardRoleRequired(
            "accepting a field suggestion appends an inventory revision under "
            "the proposer's authority"
        )
    upload = _upload_row(session, identity.customer_ids, upload_id)
    if (
        upload is None
        or upload.customer_id != customer_id
        or upload.thread_id != thread_id
    ):
        raise NotFoundError("Uploaded file not found")
    try:
        raw = upload.payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OnboardingParseError("ENCODING", "the stored log is not UTF-8") from exc
    source_category, product = _source_from_filename(upload.filename)
    if request.sourceCategory:
        source_category = request.sourceCategory
    if request.product:
        product = request.product
    if port is None:
        from app.integrations.field_suggestion_port.mock_adapter import (
            MockFieldSuggestionPort,
        )

        port = MockFieldSuggestionPort()
    proposal, detected_format, proposed_by = suggest_from_text(
        raw,
        source_category=source_category,
        product=product,
        mask_ips=request.maskIps,
        mask_usernames=request.maskUsernames,
        port=port,
    )
    normalized = _canonical_suggestion(proposal)
    source_digest = suggestion_digest(
        upload_digest=upload.digest,
        detected_format=detected_format,
        proposal=proposal,
        mask_ips=request.maskIps,
        mask_usernames=request.maskUsernames,
    )
    for existing_row in _suggestion_rows(session, [customer_id], thread_id):
        if (
            cast(uuid.UUID, existing_row["upload_id"]) == upload_id
            and str(existing_row["source_digest"]) == source_digest
        ):
            return _suggestion_out(session, customer_id, existing_row)
    suggestion_id = uuid.uuid4()
    try:
        session.execute(
            text(
                "INSERT INTO onboarding.field_suggestions ("
                "id, customer_id, thread_id, upload_id, source_category, product, "
                "detected_format, source_digest, suggestion, proposed_by, status, "
                "rationale, created_by) VALUES ("
                ":id, :customer, :thread, :upload, :source_category, :product, "
                ":format, :digest, CAST(:suggestion AS jsonb), :proposed_by, "
                "'PROPOSED', :rationale, :created_by)"
            ),
            {
                "id": suggestion_id,
                "customer": customer_id,
                "thread": thread_id,
                "upload": upload_id,
                "source_category": proposal.sourceCategory,
                "product": proposal.product,
                "format": detected_format,
                "digest": source_digest,
                "suggestion": json.dumps(normalized, sort_keys=True),
                "proposed_by": proposed_by,
                "rationale": (
                    "deterministic parser"
                    if proposed_by == "parser"
                    else "mock field-suggestion port after redaction"
                ),
                "created_by": identity.user_id,
            },
        )
    except IntegrityError as exc:
        raise integrity_error(
            exc,
            conflict="This upload already has a field suggestion",
            missing="Uploaded file not found",
        ) from exc
    record_audit(
        session,
        actor_id=identity.user_id,
        action=PROPOSED_ACTION,
        object_type="field_suggestion",
        object_id=suggestion_id,
        customer_id=customer_id,
        payload={
            "sourceDigest": source_digest,
            "format": detected_format,
            "proposedBy": proposed_by,
            "sourceCategory": proposal.sourceCategory,
            "product": proposal.product,
            "fieldNames": [field.name for field in proposal.fields],
            "maskIps": request.maskIps,
            "maskUsernames": request.maskUsernames,
        },
    )
    row = _suggestion_row(session, identity.customer_ids, suggestion_id)
    if row is None:
        raise RuntimeError("the field suggestion was not readable after insert")
    return _suggestion_out(session, customer_id, row)


def _canonical_suggestion(proposal: FieldSuggestionSetIn) -> dict[str, Any]:
    return {
        "sourceCategory": proposal.sourceCategory,
        "product": proposal.product,
        "fields": [
            {
                "name": field.name,
                "type": field.type,
                "examples": list(field.examples),
                "aliases": sorted(set(field.aliases)),
                "pii": field.pii,
            }
            for field in sorted(proposal.fields, key=lambda item: item.name)
        ],
    }


def suggestion_digest(
    *,
    upload_digest: str,
    detected_format: str,
    proposal: FieldSuggestionSetIn,
    mask_ips: bool,
    mask_usernames: bool,
) -> str:
    """Stable source digest: key order and field/alias order never matter."""
    return canonical_digest(
        {
            "upload": upload_digest,
            "format": detected_format,
            "suggestion": _canonical_suggestion(proposal),
            "maskIps": mask_ips,
            "maskUsernames": mask_usernames,
        },
        allow_nan=False,
    )


def _suggestion_out(
    session: Session, customer_id: uuid.UUID, row: Mapping[str, Any]
) -> FieldSuggestionOut:
    payload = row["suggestion"]
    if not isinstance(payload, Mapping):
        raise RuntimeError("the stored field suggestion is not an object")
    proposal = FieldSuggestionSetIn.model_validate(payload)
    decision = _latest_decision(
        session, customer_id, cast(uuid.UUID, row["id"])
    )
    reviewer: uuid.UUID | None = None
    rationale: str | None = None
    if decision is not None:
        reviewer = cast(uuid.UUID | None, decision["actor_id"])
        payload_rationale = decision["payload"]
        if isinstance(payload_rationale, Mapping):
            candidate = payload_rationale.get("rationale")
            if isinstance(candidate, str):
                rationale = candidate
    return FieldSuggestionOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        sourceCategory=proposal.sourceCategory,
        product=proposal.product,
        fields=proposal.fields,
        status="PROPOSED",
        sourceDigest=str(row["source_digest"]),
        reviewerId=reviewer,
        rationale=rationale,
        createdAt=cast(datetime, row["created_at"]),
    )


def _latest_decision(
    session: Session, customer_id: uuid.UUID, suggestion_id: uuid.UUID
) -> Mapping[str, Any] | None:
    result = session.execute(
        text(
            "SELECT action, actor_id, payload, occurred_at "
            "FROM governance.audit_events "
            "WHERE customer_id = :customer AND object_type = 'field_suggestion' "
            "AND object_id = :suggestion "
            "AND action IN (:accepted, :rejected) "
            "ORDER BY occurred_at DESC, id DESC LIMIT 1"
        ),
        {
            "customer": customer_id,
            "suggestion": suggestion_id,
            "accepted": ACCEPTED_ACTION,
            "rejected": REJECTED_ACTION,
        },
    )
    row = result.mappings().first()
    return cast(Mapping[str, Any], row) if row is not None else None


# --- preview and decisions --------------------------------------------------


def _inventory_state(
    session: Session, identity: Identity, customer_id: uuid.UUID
) -> RevisionState | None:
    states = approval_service.list_revisions(
        session, identity, customer_id, "inventory"
    )
    return states[0] if states else None


def get_suggestion(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
) -> FieldSuggestionOut:
    _require_customer(identity, customer_id)
    row = _suggestion_row(session, identity.customer_ids, suggestion_id)
    if row is None:
        raise NotFoundError("Field suggestion not found")
    return _suggestion_out(session, customer_id, row)


def preview_suggestion(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
) -> SuggestionPreviewOut:
    _require_customer(identity, customer_id)
    row = _suggestion_row(session, identity.customer_ids, suggestion_id)
    if row is None:
        raise NotFoundError("Field suggestion not found")
    suggestion = _suggestion_out(session, customer_id, row)
    state = _inventory_state(session, identity, customer_id)
    existing: dict[tuple[str, str], Mapping[str, Any]] = {}
    if state is not None:
        content = state.revision.content
        for item in cast(Sequence[Mapping[str, Any]], content["fields"]):
            existing[(str(item["name"]), str(item["scope"]))] = item
    entries: list[PreviewEntry] = []
    for field in sorted(suggestion.fields, key=lambda item: item.name):
        before = existing.get((field.name, suggestion.sourceCategory))
        after = field.model_dump_json()
        if before is None:
            entries.append(
                PreviewEntry(field=field.name, op="added", before=None, after=after)
            )
        else:
            before_json = json.dumps(before, sort_keys=True, default=str)
            entries.append(
                PreviewEntry(
                    field=field.name,
                    op="unchanged" if before.get("source") == suggestion.product else "changed",
                    before=before_json,
                    after=after,
                )
            )
    return SuggestionPreviewOut(
        suggestionId=suggestion.id,
        sourceDigest=suggestion.sourceDigest,
        inventoryRevisionId=state.revision.id if state is not None else None,
        inventoryRevisionNo=state.revision.revision_no if state is not None else None,
        entries=entries,
    )


def _proposer_identity(
    session: Session, author_id: uuid.UUID, customer_id: uuid.UUID
) -> Identity:
    row = session.execute(
        text(
            "SELECT u.id, u.email, u.display_name FROM identity.users u "
            "WHERE u.id = :id"
        ),
        {"id": author_id},
    ).mappings().first()
    if row is None:
        raise ForbiddenError("The proposal author is unknown")
    roles = [
        str(item[0])
        for item in session.execute(
            text("SELECT role_name FROM identity.user_roles WHERE user_id = :id"),
            {"id": author_id},
        ).all()
    ]
    access = [
        cast(uuid.UUID, item[0])
        for item in session.execute(
            text(
                "SELECT customer_id FROM identity.authorized_customer_access(:id)"
            ),
            {"id": author_id},
        ).all()
    ]
    # The author's own access row is invisible under the reviewer's RLS scope.
    # The definer projection above resolves that row without widening scope;
    # a revoked author is refused instead of being granted the customer.
    if customer_id not in access:
        raise ForbiddenError(
            "The proposal author no longer has access to this customer"
        )
    return Identity(
        user_id=cast(uuid.UUID, row["id"]),
        email=str(row["email"]),
        display_name=str(row["display_name"]),
        roles=tuple(roles),
        customer_ids=tuple(access),
    )


def _proposal_author(
    session: Session, customer_id: uuid.UUID, suggestion_id: uuid.UUID
) -> uuid.UUID | None:
    return cast(
        uuid.UUID | None,
        session.execute(
            text(
                "SELECT actor_id FROM governance.audit_events "
                "WHERE customer_id = :customer AND object_type = 'field_suggestion' "
                "AND object_id = :suggestion AND action = :action "
                "ORDER BY occurred_at, id LIMIT 1"
            ),
            {
                "customer": customer_id,
                "suggestion": suggestion_id,
                "action": PROPOSED_ACTION,
            },
        ).scalar_one_or_none(),
    )


def _inventory_content(
    base: Mapping[str, Any] | None, suggestion: FieldSuggestionOut
) -> dict[str, Any]:
    content: dict[str, Any] = (
        copy.deepcopy(dict(base))
        if base is not None
        else {"siem": [], "log_sources": [], "fields": []}
    )
    fields = list(cast(Sequence[Mapping[str, Any]], content.get("fields", [])))
    indexed: dict[tuple[str, str], int] = {
        (str(item["name"]), str(item["scope"])): index
        for index, item in enumerate(fields)
    }
    for field in suggestion.fields:
        entry = {
            "name": field.name,
            "scope": suggestion.sourceCategory,
            "source": suggestion.product,
            "status_code": "source_sampled",
            "gap_reason": None,
            "last_validated_at": None,
        }
        key = (field.name, suggestion.sourceCategory)
        if key in indexed:
            fields[indexed[key]] = entry
        else:
            indexed[key] = len(fields)
            fields.append(entry)
    content["fields"] = fields
    content.setdefault("siem", [])
    content.setdefault("log_sources", [])
    return content


def _declaration(suggestion: FieldSuggestionOut) -> EnvironmentDeclarationIn:
    declared = [
        DeclaredField(
            name=field.name,
            type=_ADEF_TYPES[field.type],
            aliases=list(field.aliases),
            values=[],
        )
        for field in suggestion.fields
    ]
    return EnvironmentDeclarationIn(
        version=1,
        sources=[
            DeclaredSource(
                name=suggestion.product,
                scope=suggestion.sourceCategory,
                fields=[field.name for field in declared],
            )
        ],
        fields=declared,
        provenance="declared",
    )


def decide_suggestion(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    request: RevisionProposalRequest,
) -> OnboardingDecisionOut:
    """Append the human decision; ACCEPT also appends the two revisions."""
    _require_customer(identity, customer_id)
    require_role(identity, "REVIEWER")
    if request.suggestionId != suggestion_id:
        raise ValidationError("suggestionId does not match the path")
    if request.reviewerId is not None and request.reviewerId != identity.user_id:
        raise ForbiddenError("Reviewer identity does not match the caller")
    lock_decision(
        session,
        customer_id=customer_id,
        kind="field_suggestion",
        object_id=suggestion_id,
    )
    row = _suggestion_row(session, identity.customer_ids, suggestion_id)
    if row is None:
        raise NotFoundError("Field suggestion not found")
    if request.expectedRevisionId != suggestion_id:
        raise ConflictError("Stale field suggestion revision")
    author = _proposal_author(session, customer_id, suggestion_id)
    if author is None:
        raise ForbiddenError("The proposal author is unknown; review is denied")
    if author == identity.user_id:
        raise _SelfReviewDenied()
    if _latest_decision(session, customer_id, suggestion_id) is not None:
        raise ConflictError("This suggestion already has a decision")

    suggestion = _suggestion_out(session, customer_id, row)
    rationale = " ".join(request.rationale.split())[:MAX_RATIONALE]
    inventory_id: uuid.UUID | None = None
    inventory_digest: str | None = None
    declaration_id: uuid.UUID | None = None
    declaration_digest: str | None = None
    if request.decision == "ACCEPT":
        proposer = _proposer_identity(session, author, customer_id)
        require_role(proposer, "CUSTOMER_STEWARD")
        state = _inventory_state(session, proposer, customer_id)
        content = _inventory_content(
            state.revision.content if state is not None else None, suggestion
        )
        outcome = commit_inventory(
            session,
            proposer,
            customer_id=customer_id,
            content=content,
            expected_revision=state.revision.revision_no if state is not None else 0,
        )
        revision = outcome.revision
        inventory_id = revision.id
        inventory_digest = revision.content_digest
        approval_state = approval_service.revision_state(
            session, identity, customer_id, "inventory", revision.id
        )
        if approval_state.approval is None:
            approval_service.approve(
                session,
                identity,
                customer_id=customer_id,
                entity_type="inventory",
                revision_id=revision.id,
                rationale=rationale or "Raw-log onboarding accepted",
            )
        elif not (
            approval_state.approval.decision == "APPROVED"
            and approval_state.active
        ):
            raise ConflictError("The inventory revision already has a decision")
        head = latest_declaration(
            session,
            customer_id=customer_id,
            allowed_customer_ids=list(identity.customer_ids),
        )
        declaration_outcome = commit_environment_declaration(
            session,
            customer_id=customer_id,
            allowed_customer_ids=list(identity.customer_ids),
            declaration=_declaration(suggestion),
            expected_revision=head.revisionNo if head is not None else 0,
        )
        declaration_id = declaration_outcome.summary.id
        declaration_digest = declaration_outcome.summary.declarationDigest

    action = ACCEPTED_ACTION if request.decision == "ACCEPT" else REJECTED_ACTION
    event = record_audit(
        session,
        actor_id=identity.user_id,
        action=action,
        object_type="field_suggestion",
        object_id=suggestion_id,
        customer_id=customer_id,
        payload={
            "decision": request.decision,
            "expectedRevisionId": str(request.expectedRevisionId),
            "rationale": rationale,
            "authorId": str(author),
            "sourceDigest": suggestion.sourceDigest,
            "inventoryRevisionId": str(inventory_id) if inventory_id else None,
            "inventoryDigest": inventory_digest,
            "declarationRevisionId": str(declaration_id) if declaration_id else None,
            "declarationDigest": declaration_digest,
        },
    )
    decided_at = session.execute(
        text("SELECT occurred_at FROM governance.audit_events WHERE id = :id"),
        {"id": event.id},
    ).scalar_one()
    return OnboardingDecisionOut(
        suggestionId=suggestion_id,
        decision=request.decision,
        status="ACCEPTED" if request.decision == "ACCEPT" else "REJECTED",
        reviewerId=identity.user_id,
        rationale=rationale,
        inventoryRevisionId=inventory_id,
        inventoryDigest=inventory_digest,
        declarationRevisionId=declaration_id,
        declarationDigest=declaration_digest,
        auditId=event.id,
        decidedAt=cast(datetime, decided_at),
    )


class _SelfReviewDenied(ForbiddenError):
    message = "The author cannot review their own field suggestion"


# Public alias for the route's denial audit.
SelfReviewDenied = _SelfReviewDenied
