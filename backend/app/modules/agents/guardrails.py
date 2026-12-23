"""Bounded agent guardrails: tools, prompts, closed schemas and digests.

The agent domain never holds a provider SDK, a socket or a database handle. A
plan carries digests only, so untrusted feed text, field proposals and skill
bodies are data: they can influence a digest, never a tool call or an
instruction. A tool outside the allowlist, or a human-only action, is refused
with 403 before anything is executed.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.errors import ForbiddenError, ValidationError

MAX_NAME = 120
MAX_MODEL = 120
MAX_SYSTEM_PROMPT = 8000
MAX_TOOLS = 32
MAX_SKILLS = 32
MAX_GUARDRAILS_BYTES = 8000
MAX_SCHEMA_BYTES = 8000
MAX_SCHEMA_DEPTH = 8
MAX_TOOL_NAME = 64

# Provider-neutral tool names. A provider-specific adapter lives outside the
# domain, so the domain only knows what an agent is allowed to do.
ALLOWED_TOOLS = frozenset(
    {
        "read_feed_item",
        "read_field_proposal",
        "propose_hypothesis",
        "propose_field_suggestion",
        "propose_environment_declaration",
        # M9-03: the report reader and the two raw-log roles. Each one is
        # further narrowed by ROLE_TOOLS below; they never become role-free.
        "authorized_latest_report",
        "read_raw_log",
        "propose_field_mapping",
    }
)
# Least privilege over the allowlist: a role can only hold its own tools. The
# four M7-C roles keep every tool their frozen fixture already binds, while the
# report tool stays exclusive to the hypothesis generator and the raw-log roles
# never reach a report.
ROLE_TOOLS: dict[str, frozenset[str]] = {
    "intel_ingest_triager": frozenset({"read_feed_item", "propose_hypothesis"}),
    "field_onboarding": frozenset(
        {
            "read_field_proposal",
            "propose_field_suggestion",
            "propose_environment_declaration",
        }
    ),
    "hypothesis_generator": frozenset(
        {
            "read_feed_item",
            "read_field_proposal",
            "propose_hypothesis",
            "authorized_latest_report",
        }
    ),
    "hunt_planner": frozenset(
        {"read_feed_item", "propose_hypothesis", "propose_environment_declaration"}
    ),
    "log_parser": frozenset({"read_raw_log"}),
    "field_mapper": frozenset({"propose_field_mapping"}),
}
# An agent proposes; only a human decides. These names are never bindable.
HUMAN_ONLY_TOOLS = frozenset(
    {
        "approve",
        "reject",
        "decide",
        "approve_definition",
        "approve_skill",
        "approve_hypothesis",
        "write_inventory",
        "insert",
        "update",
        "delete",
    }
)
FORBIDDEN_KEYS = frozenset(
    {
        "provider",
        "providerName",
        "provider_name",
        "protocol",
        "spend",
        "rawError",
        "raw_error",
        "credential",
        "credentials",
        "password",
        "secret",
        "apiKey",
        "api_key",
        "token",
    }
)

_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_MODEL_NAME = re.compile(r"^[a-z][a-z0-9._-]{1,119}$")


def digest_text(value: str) -> str:
    """A stable SHA-256 hex digest for bounded input; never the input itself."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def prompt_digest(system_prompt: str) -> str:
    return digest_text(system_prompt)


def validate_name(value: str) -> str:
    if not 1 <= len(value) <= MAX_NAME:
        raise ValidationError("name is out of bounds")
    return value


def validate_system_prompt(value: str) -> str:
    if not 1 <= len(value) <= MAX_SYSTEM_PROMPT:
        raise ValidationError("systemPrompt is out of bounds")
    return value


def validate_model(value: str) -> str:
    """A neutral model label; the concrete adapter is chosen outside the domain."""
    if not _MODEL_NAME.fullmatch(value):
        raise ValidationError("model must be a neutral label")
    return value


def validate_tool_allowlist(
    values: Sequence[str], role: str | None = None
) -> tuple[str, ...]:
    """Validate a definition's tools, optionally against its role (403).

    `role` is optional so the frozen M7-C callers keep their exact contract;
    a definition always passes its role, so a tool outside `ROLE_TOOLS` is
    refused before a row is written.
    """
    if not 1 <= len(values) <= MAX_TOOLS:
        raise ValidationError("toolAllowlist is out of bounds")
    unique = tuple(dict.fromkeys(values))
    if len(unique) != len(values):
        raise ValidationError("toolAllowlist must be unique")
    for tool in unique:
        if not _TOOL_NAME.fullmatch(tool):
            raise ValidationError("a tool name is not a neutral identifier")
        if tool in HUMAN_ONLY_TOOLS:
            raise ForbiddenError("An agent cannot hold a human-only tool")
        if tool not in ALLOWED_TOOLS:
            raise ValidationError("an unknown tool cannot be allowlisted")
    if role is not None:
        permitted = ROLE_TOOLS.get(role)
        if permitted is None:
            raise ForbiddenError("The role is not a known agent role")
        for tool in unique:
            if tool not in permitted:
                raise ForbiddenError("The tool is outside the role's allowlist")
    return unique


def require_tool(allowlist: Sequence[str], tool: str) -> None:
    """Refuse a tool call that is outside the allowlist or human-only (403)."""
    if tool in HUMAN_ONLY_TOOLS or tool not in allowlist:
        raise ForbiddenError("The tool is outside the agent allowlist")


def _forbidden_key(key: str) -> bool:
    return key in FORBIDDEN_KEYS or key.lower() in {
        item.lower() for item in FORBIDDEN_KEYS
    }


def _walk_keys(value: object) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValidationError("guardrails keys must be strings")
            if _forbidden_key(key):
                raise ValidationError("guardrails cannot carry provider or secret keys")
            _walk_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _walk_keys(item)
    elif isinstance(value, (str, int, float, bool)) or value is None:
        return
    else:
        raise ValidationError("guardrails must be JSON values")


def validate_guardrails(value: Mapping[str, Any]) -> dict[str, Any]:
    encoded = json.dumps(dict(value), sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_GUARDRAILS_BYTES:
        raise ValidationError("guardrails are too large")
    _walk_keys(value)
    return dict(value)


def _walk_schema(schema: Mapping[str, Any], depth: int) -> None:
    if depth > MAX_SCHEMA_DEPTH:
        raise ValidationError("outputSchema is nested too deeply")
    kind = schema.get("type")
    if kind == "object":
        if schema.get("additionalProperties") is not False:
            raise ValidationError("outputSchema objects must be closed")
        properties = schema.get("properties", {})
        if not isinstance(properties, Mapping):
            raise ValidationError("outputSchema properties must be an object")
        for child in properties.values():
            if isinstance(child, Mapping):
                _walk_schema(child, depth + 1)
            else:
                raise ValidationError("outputSchema properties must be schemas")
    if kind == "array":
        items = schema.get("items")
        if not isinstance(items, Mapping):
            raise ValidationError("outputSchema arrays need an items schema")
        _walk_schema(items, depth + 1)


def validate_closed_schema(value: Mapping[str, Any]) -> dict[str, Any]:
    """A bounded, closed JSON Schema: extra model output is never accepted."""
    encoded = json.dumps(dict(value), sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_SCHEMA_BYTES:
        raise ValidationError("outputSchema is too large")
    if value.get("type") != "object":
        raise ValidationError("outputSchema must describe an object")
    _walk_schema(value, 0)
    return dict(value)


__all__ = [
    "ALLOWED_TOOLS",
    "FORBIDDEN_KEYS",
    "HUMAN_ONLY_TOOLS",
    "MAX_GUARDRAILS_BYTES",
    "MAX_MODEL",
    "MAX_NAME",
    "MAX_SCHEMA_BYTES",
    "MAX_SKILLS",
    "MAX_SYSTEM_PROMPT",
    "MAX_TOOLS",
    "ROLE_TOOLS",
    "digest_text",
    "prompt_digest",
    "require_tool",
    "validate_closed_schema",
    "validate_guardrails",
    "validate_model",
    "validate_name",
    "validate_system_prompt",
    "validate_tool_allowlist",
]
