"""Closed M15 domain contracts (M15-02).

Every model is ``extra="forbid"`` and frozen: an unknown field is refused before
it can influence a digest, a tool call or a row. The LLM-facing surface is
deliberately narrow -- ``LlmCandidateDraft`` carries candidate *text* and quote
*selectors* only. Evidence, coverage, novelty, score, quality, admiralty,
rubric, digests and every tenant id are computed by code and can never be set
from a model answer (OQ-11): an answer carrying any of them is refused with
``SCHEMA_REFUSED``.

Tenant scope is a server-side fence. ``TenantYamlSnapshot`` carries the
``customerId`` for the runtime only; the YAML it wraps and every schema that
reaches the model are tenant-free (see ``tool_schemas``).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
)
from pydantic import (
    ValidationError as PydanticValidationError,
)

from app.core.errors import ValidationError
from app.modules.agents.guardrails import FORBIDDEN_KEYS

AgentSpecialty = Literal[
    "cti_analyst",
    "threat_hunter",
    "detection_engineer",
    "soc_lead",
]
ProviderAlias = Literal[
    "in_contour",
    "opencode",
    "openrouter",
    "openai",
    "anthropic",
]
CandidateClass = Literal["FLAMES", "EMBERS", "ALCHEMY"]
ValidationStatus = Literal["PENDING", "PASS", "FAIL", "PROMOTED", "REJECTED"]
DiscriminatorCode = Literal[
    "DELIVERY_LINEAGE",
    "PROCESS_ANCESTRY",
    "FLEET_OUTLIER",
    "CREDENTIAL_ACCESS_PATH",
    "CHILD_PROCESS_FROM_SERVICE",
    "REMOTE_SERVICE_EXECUTION",
    "FILESYSTEM_CHANGE",
    "NETWORK_DESTINATION",
    "TEMPORAL_SEQUENCE",
]

SCHEMA_REFUSED = "SCHEMA_REFUSED"
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
TECHNIQUE_ID_PATTERN = r"^T\d{4}(?:\.\d{3})?$"
MIN_KEY_LENGTH = 8
MAX_KEY_LENGTH = 512

# The fields a model answer may never carry: each one is evidence, an assessment
# or provenance that only code computes from the pinned revisions (OQ-11).
FORBIDDEN_LLM_FIELDS = frozenset(
    {
        "assessment",
        "evidence",
        "evidenceAtoms",
        "coverage",
        "novelty",
        "score",
        "quality",
        "admiraltyProposal",
        "rubric",
        "contentDigest",
        "reportDigest",
        "customerId",
        "runId",
        "profileRevisionId",
        "modelScoreAudit",
    }
)

_FORBIDDEN_POLICY_KEYS = frozenset(key.lower() for key in FORBIDDEN_KEYS)


class LlmSchemaRefused(ValidationError):
    """A model answer outside the closed schema; never a candidate (422)."""

    code = SCHEMA_REFUSED
    reason_code = SCHEMA_REFUSED
    message = "LLM answer is outside the closed schema"


class LlmAbleDraft(BaseModel):
    """ABLE candidate text; actor/location stay code-only (see the M15 spec)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    behavior: str = Field(min_length=1, max_length=500)
    evidenceToLookFor: str = Field(min_length=1, max_length=500)


class LlmDiscriminatorDraft(BaseModel):
    """A closed-list code plus text; atom binding is recomputed by code."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: DiscriminatorCode
    statement: str = Field(min_length=1, max_length=300)
    quoteIndexes: tuple[int, ...] = Field(min_length=1, max_length=10)

    @field_validator("quoteIndexes")
    @classmethod
    def _unique_non_negative(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(index < 0 for index in value):
            raise ValueError("quoteIndexes must be non-negative")
        if len(set(value)) != len(value):
            raise ValueError("quoteIndexes must be unique")
        return value


class LlmCandidateDraft(BaseModel):
    """The closed model answer: candidate text and quote selectors only.

    There is no ``evidence``/``coverage``/``novelty``/``score``/``quality``/
    ``contentDigest`` and no tenant field; ``extra="forbid"`` refuses any answer
    that carries one.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    techniqueId: str = Field(pattern=TECHNIQUE_ID_PATTERN)
    hypothesisClass: CandidateClass
    statement: str = Field(min_length=40, max_length=600)
    quoteSpans: tuple[str, ...] = Field(min_length=1, max_length=5)
    requiredLogSourceTypes: tuple[str, ...] = Field(max_length=8)
    requiredFieldNames: tuple[str, ...] = Field(max_length=32)
    able: LlmAbleDraft
    why: str = Field(min_length=80, max_length=420)
    discriminator: LlmDiscriminatorDraft
    legitimateContrast: str = Field(min_length=20, max_length=420)
    discriminatorIsQuoteGrounded: bool = False


class TenantYamlSnapshot(BaseModel):
    """The pinned context for one run. The tenant id stays server-side."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    yaml: str = Field(min_length=1)
    digest: str = Field(pattern=DIGEST_PATTERN)
    customerId: uuid.UUID
    reportRevisionId: uuid.UUID
    inventoryRevisionId: uuid.UUID
    pirRevisionId: uuid.UUID


class ProviderKeyIn(BaseModel):
    """The one narrow key ingress; ``SecretStr`` keeps the value out of dumps."""

    model_config = ConfigDict(extra="forbid")

    providerAlias: ProviderAlias
    apiKey: SecretStr = Field(min_length=MIN_KEY_LENGTH, max_length=MAX_KEY_LENGTH)

    @field_validator("apiKey")
    @classmethod
    def _no_control_characters(cls, value: SecretStr) -> SecretStr:
        if any(character in value.get_secret_value() for character in "\r\n\t\0"):
            raise ValueError("provider key contains control characters")
        return value


class ProviderKeyOut(BaseModel):
    """The answer to a write: the reference and the opaque mask, nothing else."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    apiKeyRef: str = Field(min_length=1, max_length=200)
    keyMask: str = Field(min_length=1, max_length=32)


class AgentProfileIn(BaseModel):
    """A profile proposal; its two policies reject guardrail-forbidden keys."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    definitionId: uuid.UUID
    definitionVersion: int = Field(ge=1)
    roleSpecialty: AgentSpecialty
    providerAlias: ProviderAlias
    routingPolicy: Mapping[str, Any]
    memoryPolicy: Mapping[str, Any]

    @field_validator("routingPolicy", "memoryPolicy")
    @classmethod
    def _no_forbidden_keys(cls, value: Mapping[str, Any]) -> Mapping[str, Any]:
        _reject_forbidden_keys(value)
        return value


def _reject_forbidden_keys(value: object) -> None:
    """Refuse any key from ``guardrails.FORBIDDEN_KEYS`` at any depth."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("policy keys must be strings")
            if key.lower() in _FORBIDDEN_POLICY_KEYS:
                raise ValueError("policy cannot carry provider or secret keys")
            _reject_forbidden_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_forbidden_keys(item)
    elif isinstance(value, (str, int, float, bool)) or value is None:
        return
    else:
        raise ValueError("policy must be JSON values")


def parse_llm_candidate(raw: object) -> LlmCandidateDraft:
    """Parse a model answer; any extra or forbidden field is ``SCHEMA_REFUSED``."""
    try:
        return LlmCandidateDraft.model_validate(raw)
    except PydanticValidationError as exc:
        raise LlmSchemaRefused("LLM answer is outside the closed schema") from exc


__all__ = [
    "DIGEST_PATTERN",
    "FORBIDDEN_LLM_FIELDS",
    "MAX_KEY_LENGTH",
    "MIN_KEY_LENGTH",
    "SCHEMA_REFUSED",
    "TECHNIQUE_ID_PATTERN",
    "AgentProfileIn",
    "AgentSpecialty",
    "CandidateClass",
    "DiscriminatorCode",
    "LlmAbleDraft",
    "LlmCandidateDraft",
    "LlmDiscriminatorDraft",
    "LlmSchemaRefused",
    "ProviderAlias",
    "ProviderKeyIn",
    "ProviderKeyOut",
    "TenantYamlSnapshot",
    "ValidationStatus",
    "parse_llm_candidate",
]
