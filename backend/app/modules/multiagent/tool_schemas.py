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

from collections.abc import Iterator
from typing import Any, Literal, get_args

from pydantic import BaseModel

from app.core.errors import ValidationError
from app.modules.multiagent.contracts import (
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
    """Yield every Pydantic model reachable from a field annotation."""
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
    for model in iter_llm_facing_models():
        for name in model.model_fields:
            if name in TENANT_FIELD_NAMES:
                raise ValidationError(
                    f"LLM-facing model {model.__name__} exposes a tenant field"
                )


__all__ = [
    "LLM_FACING_MODELS",
    "TENANT_FIELD_NAMES",
    "TOOL_NAMES",
    "ToolName",
    "assert_llm_surface_tenant_free",
    "iter_llm_facing_models",
    "llm_surface_json_schema",
]
