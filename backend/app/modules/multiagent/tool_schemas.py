"""The LLM-facing surface for M15 and its tenant guard (M15-02).

Every schema a model sees or returns lives here or in ``contracts``; none of
them carries ``customer_id``/``customerId``/``tenant_id``. The tenant is a
server-side fence (``app.current_customer_ids()`` plus RLS): the model cannot
choose a tenant, and :func:`assert_llm_surface_tenant_free` proves the surface
stays closed as later tickets add models.

M15-04 extends ``TOOL_NAMES`` with the concrete broker argument schemas here;
each one must stay closed (``additionalProperties: false``) and tenant-free
under the same guard.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from typing import Annotated, Any, Literal, cast, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import ForbiddenError, ValidationError
from app.modules.multiagent.contracts import (
    DIGEST_PATTERN,
    TECHNIQUE_ID_PATTERN,
    LlmAbleDraft,
    LlmCandidateDraft,
    LlmDiscriminatorDraft,
)

ToolName = Literal[
    "extract_ttps",
    "map_to_attck",
    "check_telemetry_coverage",
    "draft_aql",
    "find_chokepoints",
]
TOOL_NAMES: tuple[ToolName, ...] = (
    "extract_ttps",
    "map_to_attck",
    "check_telemetry_coverage",
    "draft_aql",
    "find_chokepoints",
)

# Names the model must never be able to set or read: the tenant is chosen by the
# server from the session/run and enforced by RLS, never by an answer.
TENANT_FIELD_NAMES = frozenset({"customer_id", "customerId", "tenant_id", "tenantId"})

# The models the model answers with. `TenantYamlSnapshot` is intentionally
# absent: it is the server-side wrapper whose `yaml` (tenant-free) is what
# reaches the prompt.
LLM_FACING_MODELS: tuple[type[BaseModel], ...] = (
    LlmCandidateDraft,
    LlmAbleDraft,
    LlmDiscriminatorDraft,
)


def _models_in(annotation: Any) -> Iterator[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
        return
    for argument in get_args(annotation):
        yield from _models_in(argument)


def iter_llm_facing_models() -> tuple[type[BaseModel], ...]:
    """Every LLM-facing model, nested models included, in a stable order."""
    seen: dict[str, type[BaseModel]] = {}
    stack: list[type[BaseModel]] = list(LLM_FACING_MODELS)
    while stack:
        model = stack.pop()
        key = f"{model.__module__}.{model.__qualname__}"
        if key in seen:
            continue
        seen[key] = model
        for field in model.model_fields.values():
            stack.extend(_models_in(field.annotation))
    return tuple(seen.values())


def llm_surface_json_schema() -> dict[str, Any]:
    """The JSON schema of the whole LLM-facing surface, for a negative scan."""
    return {
        model.__name__: model.model_json_schema()
        for model in iter_llm_facing_models()
    }


def assert_llm_surface_tenant_free() -> None:
    """Refuse an LLM-facing model that exposes a tenant field (defence in depth)."""
    for model in (*iter_llm_facing_models(), *iter_tool_argument_models()):
        for name in model.model_fields:
            if name in TENANT_FIELD_NAMES:
                raise ValidationError(
                    f"LLM-facing model {model.__name__} exposes a tenant field"
                )


# --- M15-04: the typed tool surface ------------------------------------------
#
# The broker's five tools are called by the orchestrator, and a model proposes
# their arguments, so every argument model is a closed (``extra="forbid"``)
# shape and tenant-free: the tenant travels on the server-side ``ToolCallRequest``
# only and is never something a model answer can set.

Purpose = Literal[
    "PROCESS",
    "FILE",
    "NETWORK",
    "IDENTITY",
    "AUTH",
    "DNS",
    "EMAIL",
    "CLOUD_AUDIT",
    "OTHER",
]
MAX_TOOL_TEXT = 20000
MAX_TOOL_QUERY = 4000
MAX_TOOL_TECHNIQUES = 32
MAX_TOOL_TECHNIQUE_ID = 16
MAX_TOOL_REQUIREMENTS = 5
MAX_TOOL_FIELDS = 10
MAX_TOOL_SCHEMA_DEPTH = 8

_SOURCE_TOKEN_PATTERN = r"^[a-z0-9]+(?:_[a-z0-9]+)*$"

# A technique id is bounded per element, not just per tuple: an unbounded single
# id would otherwise be echoed into the result digest (amplification), so each
# element is pinned to the M15-02 technique-id shape.
TechniqueId = Annotated[
    str,
    StringConstraints(pattern=TECHNIQUE_ID_PATTERN, max_length=MAX_TOOL_TECHNIQUE_ID),
]


class ExtractTtpsArgs(BaseModel):
    """Free text to mine for technique identifiers; never a tenant selector."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1, max_length=MAX_TOOL_TEXT)


class MapToAttckArgs(BaseModel):
    """Technique identifiers to resolve against the pinned ATT&CK catalog."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    techniqueIds: tuple[TechniqueId, ...] = Field(
        min_length=1, max_length=MAX_TOOL_TECHNIQUES
    )


class TelemetryRequirementArg(BaseModel):
    """One source/field requirement the coverage tool assesses."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str = Field(min_length=1, max_length=80, pattern=_SOURCE_TOKEN_PATTERN)
    fields: tuple[str, ...] = Field(default=(), max_length=MAX_TOOL_FIELDS)
    purpose: Purpose


class CheckTelemetryCoverageArgs(BaseModel):
    """The data requirements to assess against the pinned inventory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dataRequired: tuple[TelemetryRequirementArg, ...] = Field(
        default=(), max_length=MAX_TOOL_REQUIREMENTS
    )


class DraftAqlArgs(BaseModel):
    """A read-only AQL candidate; the broker only ever static-checks it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str = Field(min_length=1, max_length=MAX_TOOL_QUERY)


class FindChokepointsArgs(BaseModel):
    """No caller input: the pinned chokepoint catalog is the whole answer."""

    model_config = ConfigDict(extra="forbid", frozen=True)


TOOL_ARGUMENT_MODELS: Mapping[ToolName, type[BaseModel]] = {
    "extract_ttps": ExtractTtpsArgs,
    "map_to_attck": MapToAttckArgs,
    "check_telemetry_coverage": CheckTelemetryCoverageArgs,
    "draft_aql": DraftAqlArgs,
    "find_chokepoints": FindChokepointsArgs,
}

# Least privilege per role_specialty: a specialty can only call its own tools.
ROLE_SPECIALTY_TOOLS: Mapping[str, frozenset[str]] = {
    "cti_analyst": frozenset({"extract_ttps", "map_to_attck", "find_chokepoints"}),
    "threat_hunter": frozenset(
        {"extract_ttps", "map_to_attck", "check_telemetry_coverage", "find_chokepoints"}
    ),
    "detection_engineer": frozenset(
        {"map_to_attck", "check_telemetry_coverage", "draft_aql"}
    ),
    "soc_lead": frozenset(TOOL_NAMES),
}


class ToolCallRequest(BaseModel):
    """A server-built tool call. The tenant is set here, never by the model."""

    model_config = ConfigDict(extra="forbid")

    tool: ToolName
    args: Mapping[str, Any]
    customerId: uuid.UUID
    expectedResultDigest: str | None = Field(default=None, pattern=DIGEST_PATTERN)


class ToolCallResult(BaseModel):
    """A frozen, digest-addressed tool answer; nothing else leaves the broker."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: ToolName
    argsDigest: str = Field(pattern=DIGEST_PATTERN)
    resultDigest: str = Field(pattern=DIGEST_PATTERN)
    payload: Mapping[str, Any]


def iter_tool_argument_models() -> tuple[type[BaseModel], ...]:
    """Every broker argument model, nested models included, in a stable order."""
    seen: dict[str, type[BaseModel]] = {}
    stack: list[type[BaseModel]] = list(TOOL_ARGUMENT_MODELS.values())
    while stack:
        model = stack.pop()
        key = f"{model.__module__}.{model.__qualname__}"
        if key in seen:
            continue
        seen[key] = model
        for field in model.model_fields.values():
            stack.extend(_models_in(field.annotation))
    return tuple(seen.values())


def assert_closed_tool_schema(
    schema: Mapping[str, Any], *, _defs: Mapping[str, Any] | None = None, _depth: int = 0
) -> None:
    """Refuse a tool argument schema that is not closed at every level (AC5)."""
    if _depth > MAX_TOOL_SCHEMA_DEPTH:
        raise ValidationError("a tool argument schema is nested too deeply")
    defs = _defs if _defs is not None else schema.get("$defs", {})
    ref = schema.get("$ref")
    if isinstance(ref, str):
        target = defs.get(ref.rsplit("/", 1)[-1]) if isinstance(defs, Mapping) else None
        if not isinstance(target, Mapping):
            raise ValidationError("a tool argument schema has an unresolved reference")
        assert_closed_tool_schema(target, _defs=defs, _depth=_depth + 1)
        return
    kind = schema.get("type")
    if kind == "object":
        if schema.get("additionalProperties") is not False:
            raise ValidationError("tool argument schemas must be closed")
        properties = schema.get("properties", {})
        if not isinstance(properties, Mapping):
            raise ValidationError("tool argument schema properties must be an object")
        for child in properties.values():
            if not isinstance(child, Mapping):
                raise ValidationError("tool argument schema properties must be schemas")
            assert_closed_tool_schema(child, _defs=defs, _depth=_depth + 1)
    if kind == "array":
        items = schema.get("items")
        if not isinstance(items, Mapping):
            raise ValidationError("tool argument schema arrays need an items schema")
        assert_closed_tool_schema(items, _defs=defs, _depth=_depth + 1)


def tool_argument_schema(tool: str) -> dict[str, Any]:
    """The closed JSON schema of one tool's arguments (AC5)."""
    model = TOOL_ARGUMENT_MODELS.get(cast("ToolName", tool))
    if model is None:
        raise ValidationError("an unknown tool has no argument schema")
    schema: dict[str, Any] = model.model_json_schema()
    assert_closed_tool_schema(schema)
    return schema


TOOL_ARGUMENT_SCHEMAS: Mapping[str, dict[str, Any]] = {
    name: tool_argument_schema(name) for name in TOOL_NAMES
}


def validate_tool_arguments(tool: str, args: Mapping[str, Any]) -> BaseModel:
    """Parse one tool's arguments against its closed schema (AC5)."""
    model = TOOL_ARGUMENT_MODELS.get(cast("ToolName", tool))
    if model is None:
        raise ValidationError("an unknown tool cannot be called")
    try:
        parsed: BaseModel = model.model_validate(dict(args))
    except PydanticValidationError as exc:
        raise ValidationError("tool arguments are outside the closed schema") from exc
    return parsed


def tools_for_specialty(role_specialty: str) -> frozenset[str]:
    """The tools one ``role_specialty`` may call; an unknown role is refused."""
    permitted = ROLE_SPECIALTY_TOOLS.get(role_specialty)
    if permitted is None:
        raise ForbiddenError("The role_specialty is not a known multi-agent role")
    return permitted


def assert_role_can_call(role_specialty: str, tool: str) -> None:
    """Refuse a tool outside the role's allowlist (403)."""
    if tool not in tools_for_specialty(role_specialty):
        raise ForbiddenError("The tool is outside the role_specialty allowlist")


__all__ = [
    "LLM_FACING_MODELS",
    "ROLE_SPECIALTY_TOOLS",
    "TENANT_FIELD_NAMES",
    "TOOL_ARGUMENT_MODELS",
    "TOOL_ARGUMENT_SCHEMAS",
    "TOOL_NAMES",
    "CheckTelemetryCoverageArgs",
    "DraftAqlArgs",
    "ExtractTtpsArgs",
    "FindChokepointsArgs",
    "MapToAttckArgs",
    "Purpose",
    "TelemetryRequirementArg",
    "ToolCallRequest",
    "ToolCallResult",
    "ToolName",
    "assert_closed_tool_schema",
    "assert_llm_surface_tenant_free",
    "assert_role_can_call",
    "iter_llm_facing_models",
    "iter_tool_argument_models",
    "llm_surface_json_schema",
    "tool_argument_schema",
    "tools_for_specialty",
    "validate_tool_arguments",
]
