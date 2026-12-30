"""M14 v2 hypothesis assessment contracts (pure Pydantic models, no I/O).

These models describe the code-computed quality, tenant coverage, novelty and
workflow-score snapshot carried by v2 proposals and card views. They only
validate shapes and internal invariants; scoring and quality rules live in the
pure assessment layer.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Final, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ATTACK_CATALOG_VERSION: Final = "attack-enterprise-20.2"
TELEMETRY_CATALOG_VERSION: Final = "attack-telemetry-v1"
QUALITY_RULE_VERSION: Final = "m14-quality-v1"
SCORE_RULE_VERSION: Final = "m14-score-v1"
NOVELTY_RULE_VERSION: Final = "m14-novelty-v1"

TENANT_FEASIBILITY = Literal["READY", "PARTIAL", "BLOCKED", "UNKNOWN"]
TenantFeasibility = TENANT_FEASIBILITY

Digest = Annotated[str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
TechniqueId = Annotated[str, Field(pattern=r"^T[0-9]{4}(\.[0-9]{3})?$")]
# Fixed points of ``normalize_source_token``: lowercase alphanumerics joined by
# single underscores, no leading/trailing underscore, at most 80 characters.
# Dots, dashes and any other punctuation normalize to ``_`` and are therefore
# not accepted as already-normalized tokens.
SourceToken = Annotated[
    str, Field(min_length=1, max_length=80, pattern=r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
]
ExactFieldName = Annotated[
    str,
    Field(min_length=1, max_length=100, pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,99}$"),
]
NonNegativeIndex = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
NonNegativeCount = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
BoundedString = Annotated[str, Field(min_length=1, max_length=200)]

_TWO_PLACES = Decimal("0.01")
_THREE_PLACES = Decimal("0.001")
_DECIMAL_ONE = Decimal("1")


def _has_at_most_decimals(value: float, quantum: Decimal) -> bool:
    number = Decimal(str(value))
    return number == number.quantize(quantum, rounding=ROUND_HALF_UP)


def _unique(values: tuple[Any, ...]) -> bool:
    return len(values) == len(set(values))


class HarnessAssessmentModel(BaseModel):
    """Frozen base for every v2 assessment contract (extra keys forbidden)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class GroundedText(HarnessAssessmentModel):
    """Bounded text with its grounding basis and quote indexes."""

    text: Annotated[str, Field(min_length=1, max_length=500)]
    quoteIndexes: tuple[NonNegativeIndex, ...] = Field(default=(), max_length=10)
    basis: Literal["QUOTE", "TENANT_CONTEXT", "TEMPLATE"]

    @field_validator("quoteIndexes")
    @classmethod
    def _unique_indexes(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not _unique(value):
            raise ValueError("quoteIndexes must be unique")
        return value

    @model_validator(mode="after")
    def _check_basis(self) -> Self:
        if self.basis == "QUOTE" and not self.quoteIndexes:
            raise ValueError("QUOTE grounding requires at least one quote index")
        if self.basis != "QUOTE" and self.quoteIndexes:
            raise ValueError("non-QUOTE grounding must not carry quote indexes")
        return self


class AbleBlock(HarnessAssessmentModel):
    """ABLE block; behavior and evidence-to-look-for must be quoted."""

    actor: GroundedText
    behavior: GroundedText
    location: GroundedText
    evidenceToLookFor: GroundedText

    @model_validator(mode="after")
    def _check_required_quotes(self) -> Self:
        if self.behavior.basis != "QUOTE":
            raise ValueError("able.behavior requires QUOTE grounding")
        if self.evidenceToLookFor.basis != "QUOTE":
            raise ValueError("able.evidenceToLookFor requires QUOTE grounding")
        return self


class DataRequirement(HarnessAssessmentModel):
    """One telemetry requirement drawn from the versioned catalog."""

    source: SourceToken
    fields: tuple[ExactFieldName, ...] = Field(default=(), max_length=10)
    purpose: Literal[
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

    @field_validator("fields")
    @classmethod
    def _unique_fields(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not _unique(value):
            raise ValueError("fields must be unique")
        return value


class RequirementCoverage(HarnessAssessmentModel):
    """Coverage of one data requirement against the pinned inventory."""

    source: SourceToken
    matchedSource: BoundedString | None = None
    requiredFields: tuple[ExactFieldName, ...] = Field(default=(), max_length=10)
    matchedFields: tuple[ExactFieldName, ...] = Field(default=(), max_length=10)
    missingFields: tuple[ExactFieldName, ...] = Field(default=(), max_length=10)
    status: TENANT_FEASIBILITY


class TelemetryCoverage(HarnessAssessmentModel):
    """Aggregate coverage snapshot computed by code."""

    status: TENANT_FEASIBILITY
    inventoryRevisionId: UUID
    inventoryDigest: Digest
    requirements: tuple[RequirementCoverage, ...] = Field(default=(), max_length=5)
    requiredFieldCount: NonNegativeCount
    matchedFieldCount: NonNegativeCount
    gapCodes: tuple[BoundedString, ...] = Field(default=(), max_length=10)

    @model_validator(mode="after")
    def _check_counts(self) -> Self:
        required = sum(len(item.requiredFields) for item in self.requirements)
        matched = sum(len(item.matchedFields) for item in self.requirements)
        if self.requiredFieldCount != required:
            raise ValueError("requiredFieldCount must equal the sum of requiredFields")
        if self.matchedFieldCount != matched:
            raise ValueError("matchedFieldCount must equal the sum of matchedFields")
        return self


class Novelty(HarnessAssessmentModel):
    """Tenant-scoped novelty snapshot over the hunting ledger."""

    maxSimilarity: Annotated[
        float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)
    ]
    threshold: Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)] = 0.8
    lowNovelty: Annotated[bool, Field(strict=True)]
    matchedHypothesisIds: tuple[
        Annotated[str, Field(min_length=1, max_length=128)], ...
    ] = Field(default=(), max_length=5)
    windowDays: Literal[180] = 180
    corpus: Literal["TENANT_HUNTING_LEDGER"] = "TENANT_HUNTING_LEDGER"

    @field_validator("matchedHypothesisIds")
    @classmethod
    def _sorted_unique_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not _unique(value):
            raise ValueError("matchedHypothesisIds must be unique")
        if list(value) != sorted(value):
            raise ValueError("matchedHypothesisIds must be lexicographically sorted")
        return value

    @model_validator(mode="after")
    def _check_novelty(self) -> Self:
        if self.threshold != 0.8:
            raise ValueError("threshold must be 0.8")
        if not _has_at_most_decimals(self.maxSimilarity, _THREE_PLACES):
            raise ValueError("maxSimilarity supports at most three decimals")
        if self.lowNovelty != (self.maxSimilarity >= self.threshold):
            raise ValueError("lowNovelty must equal maxSimilarity >= threshold")
        return self


class Discriminator(HarnessAssessmentModel):
    """One closed-list discriminator backed by at least one evidence atom."""

    code: Literal[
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
    statement: Annotated[str, Field(min_length=1, max_length=300)]
    atomIndexes: tuple[NonNegativeIndex, ...] = Field(min_length=1, max_length=10)

    @field_validator("atomIndexes")
    @classmethod
    def _unique_atom_indexes(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not _unique(value):
            raise ValueError("atomIndexes must be unique")
        return value


class EvidenceAtom(HarnessAssessmentModel):
    """Exact substring evidence atom with its closed kind and quote index."""

    kind: Literal[
        "PATH",
        "REGISTRY",
        "COMMAND_FLAG",
        "PROCESS_OR_SERVICE",
        "API_OPERATION",
        "HOST_OR_URL",
        "FILE_OR_OBJECT",
        "EVENT_FIELD",
    ]
    value: Annotated[str, Field(min_length=1, max_length=500)]
    quoteIndex: NonNegativeIndex


class QualityFailure(HarnessAssessmentModel):
    """One code-computed quality failure."""

    code: Annotated[str, Field(min_length=1, max_length=100)]
    field: Annotated[str, Field(min_length=1, max_length=200)]
    detail: Annotated[str, Field(max_length=300)] | None = None


class QualityCheck(HarnessAssessmentModel):
    """Quality verdict; PASS only when there are no failures."""

    status: Literal["PASS", "FAIL"]
    ruleVersion: Literal["m14-quality-v1"] = "m14-quality-v1"
    failures: tuple[QualityFailure, ...] = Field(default=(), max_length=10)

    @model_validator(mode="after")
    def _check_failures(self) -> Self:
        if (self.status == "PASS") != (len(self.failures) == 0):
            raise ValueError("status PASS requires an empty failures list")
        return self


class ScoreComponents(HarnessAssessmentModel):
    """Workflow score components stored with two decimal places."""

    relevance: Annotated[float, Field(strict=True, ge=0, le=20, allow_inf_nan=False)]
    coverage: Annotated[float, Field(strict=True, ge=0, le=55, allow_inf_nan=False)]
    novelty: Annotated[float, Field(strict=True, ge=0, le=25, allow_inf_nan=False)]

    @field_validator("relevance", "coverage", "novelty")
    @classmethod
    def _two_decimals(cls, value: float) -> float:
        if not _has_at_most_decimals(value, _TWO_PLACES):
            raise ValueError("score components support at most two decimals")
        return value


class WorkflowScore(HarnessAssessmentModel):
    """CODE-calculated queue priority (workflow priority, not probability)."""

    value: Annotated[int, Field(strict=True, ge=0, le=100)]
    band: Literal["HIGH", "MEDIUM", "LOW"]
    components: ScoreComponents
    ruleVersion: Literal["m14-score-v1"] = "m14-score-v1"
    calculatedBy: Literal["CODE"] = "CODE"
    reasons: tuple[BoundedString, ...] = Field(default=(), max_length=10)

    @model_validator(mode="after")
    def _check_formula(self) -> Self:
        total = (
            Decimal(str(self.components.relevance))
            + Decimal(str(self.components.coverage))
            + Decimal(str(self.components.novelty))
        )
        expected = int(total.quantize(_DECIMAL_ONE, rounding=ROUND_HALF_UP))
        if self.value != expected:
            raise ValueError("value must equal ROUND_HALF_UP(sum of components)")
        expected_band = (
            "HIGH" if self.value >= 75 else "MEDIUM" if self.value >= 45 else "LOW"
        )
        if self.band != expected_band:
            raise ValueError("band does not match value thresholds")
        return self


class HypothesisAssessment(HarnessAssessmentModel):
    """Code-computed assessment embedded in v2 proposals and card views."""

    attackCatalogVersion: Annotated[
        str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    ]
    telemetryCatalogVersion: Annotated[
        str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
    ]
    profileRevisionId: UUID
    profileDigest: Digest
    able: AbleBlock
    dataRequired: tuple[DataRequirement, ...] = Field(max_length=5)
    coverage: TelemetryCoverage
    novelty: Novelty
    discriminators: tuple[Discriminator, ...] = Field(min_length=1, max_length=3)
    evidenceAtoms: tuple[EvidenceAtom, ...] = Field(min_length=2, max_length=8)
    why: Annotated[str, Field(min_length=80, max_length=420)]
    legitimateContrast: Annotated[str, Field(min_length=20, max_length=420)]
    quality: QualityCheck
    tenantFeasibility: TENANT_FEASIBILITY
    score: WorkflowScore
    modelScoreAudit: Annotated[int, Field(strict=True, ge=0, le=100)] | None = None
    precedentDigests: tuple[Digest, ...] = Field(default=(), max_length=3)

    @model_validator(mode="after")
    def _check_feasibility(self) -> Self:
        if self.tenantFeasibility != self.coverage.status:
            raise ValueError("tenantFeasibility must equal coverage.status")
        if not self.dataRequired and self.coverage.status != "UNKNOWN":
            raise ValueError("empty dataRequired is only valid for UNKNOWN coverage")
        return self


class StarterHunt(HarnessAssessmentModel):
    """Code-templated starter hunt summary (no new facts, no links)."""

    summary: Annotated[str, Field(min_length=1, max_length=800)]


__all__ = [
    "ATTACK_CATALOG_VERSION",
    "NOVELTY_RULE_VERSION",
    "QUALITY_RULE_VERSION",
    "SCORE_RULE_VERSION",
    "TELEMETRY_CATALOG_VERSION",
    "TENANT_FEASIBILITY",
    "AbleBlock",
    "DataRequirement",
    "Discriminator",
    "EvidenceAtom",
    "ExactFieldName",
    "GroundedText",
    "HarnessAssessmentModel",
    "HypothesisAssessment",
    "Novelty",
    "QualityCheck",
    "QualityFailure",
    "RequirementCoverage",
    "ScoreComponents",
    "StarterHunt",
    "TelemetryCoverage",
    "TenantFeasibility",
    "WorkflowScore",
]
