"""Typed Tool Broker and the pinned chokepoints catalog (M15-04).

The broker is the only way an orchestrator runs one of the five deterministic
tools. It is pure and fail-closed:

* a human-only or external-execute tool name -- as the requested tool or
  anywhere inside ``args`` -- is refused with ``403`` and a denial audit that
  carries the argument *digest*, never the arguments;
* ``role_specialty`` narrows the tool set (least privilege);
* every tool's arguments are parsed against a closed (``extra="forbid"``)
  schema, and the input/output digests are canonical SHA-256 values;
* ``draft_aql`` returns a static-check verdict only and never runs a query;
* ``find_chokepoints`` reads the pinned ``chokepoints_v1.json`` and nothing else;
* ``check_telemetry_coverage`` delegates to ``hypothesis_evaluation
  .assess_coverage`` with the pinned inventory for the calling tenant only;
* a skill binding is accepted only for an ``APPROVED`` version.

There is no process spawn, no dynamic code evaluation and no raw network
primitive in this module; every handler maps bounded input to a bounded dict.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from pydantic import (
    ValidationError as PydanticValidationError,
)

from app.core.errors import ForbiddenError, ValidationError
from app.modules.harness.hypothesis_evaluation import assess_coverage
from app.modules.harness.policy_gate import (
    EXTERNAL_EXECUTE_TOOLS_V1,
    HUMAN_ONLY_TOOLS_V1,
    digest_tool_arguments,
)
from app.modules.hunting.attack_catalog import ATTACK_CATALOG
from app.modules.multiagent.tool_schemas import (
    TOOL_ARGUMENT_MODELS,
    CheckTelemetryCoverageArgs,
    DraftAqlArgs,
    ExtractTtpsArgs,
    FindChokepointsArgs,
    MapToAttckArgs,
    ToolCallRequest,
    ToolCallResult,
    assert_role_can_call,
    validate_tool_arguments,
)

CHOKEPOINTS_CATALOG_VERSION: Final = "chokepoints-v1"
CHOKEPOINT_COUNT: Final = 17
MAX_BOUND_SKILLS: Final = 32
MAX_SKILL_CONTENT: Final = 20000
MAX_VARIATIONS: Final = 10

DEFAULT_CHOKEPOINTS_PATH: Final = (
    Path(__file__).resolve().parent / "data" / "chokepoints_v1.json"
)

ReviewState = Literal["PENDING", "APPROVED"]

# The names a broker call may never reach: the model cannot approve a decision
# or run a SIEM query through any of the five tools.
_FORBIDDEN_TOOL_NAMES: Final = frozenset(HUMAN_ONLY_TOOLS_V1 | EXTERNAL_EXECUTE_TOOLS_V1)
_TECHNIQUE_ID_RE = re.compile(r"\bT\d{4}(?:\.\d{3})?\b")
_AQL_WRITE_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT|REVOKE|MERGE"
    r"|CALL|EXECUTE|EXEC|SET|COPY|VACUUM|REPLACE|UPSERT)\b",
    re.IGNORECASE,
)
_AQL_SELECT_RE = re.compile(r"^select\b", re.IGNORECASE)


# --- the pinned chokepoints catalog -----------------------------------------


class Chokepoint(BaseModel):
    """One pinned hunt chokepoint: an objective, its variations and the invariant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=64)
    objective: str = Field(min_length=1, max_length=300)
    variations: tuple[str, ...] = Field(min_length=1, max_length=MAX_VARIATIONS)
    invariantPoint: str = Field(min_length=1, max_length=300)


@dataclass(frozen=True)
class ChokepointCatalog:
    """The validated, immutable ``chokepoints_v1`` document."""

    catalogVersion: str
    source: str
    chokepoints: Mapping[str, Chokepoint]

    def __len__(self) -> int:
        return len(self.chokepoints)


def load_chokepoint_catalog(path: str | Path) -> ChokepointCatalog:
    """Load and validate the pinned catalog from a local file (fail-closed)."""
    try:
        raw_text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValidationError(f"cannot read the chokepoint catalog: {exc}") from exc
    try:
        raw: Any = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValidationError("the chokepoint catalog is not valid JSON") from exc
    if not isinstance(raw, Mapping):
        raise ValidationError("the chokepoint catalog root must be an object")
    if set(raw.keys()) != {"catalogVersion", "source", "chokepoints"}:
        raise ValidationError("the chokepoint catalog header does not match the contract")
    if raw["catalogVersion"] != CHOKEPOINTS_CATALOG_VERSION:
        raise ValidationError("unexpected chokepoint catalogVersion")
    if not isinstance(raw["source"], str) or not raw["source"].strip():
        raise ValidationError("the chokepoint catalog source must be a non-empty string")
    entries = raw["chokepoints"]
    if not isinstance(entries, list) or len(entries) != CHOKEPOINT_COUNT:
        raise ValidationError(
            f"the chokepoint catalog must hold exactly {CHOKEPOINT_COUNT} entries"
        )
    chokepoints: dict[str, Chokepoint] = {}
    for item in entries:
        if not isinstance(item, Mapping):
            raise ValidationError("a chokepoint entry must be an object")
        try:
            entry = Chokepoint.model_validate(item)
        except PydanticValidationError as exc:
            raise ValidationError("a chokepoint entry failed validation") from exc
        if entry.id in chokepoints:
            raise ValidationError(f"duplicate chokepoint id {entry.id}")
        if len(set(entry.variations)) != len(entry.variations):
            raise ValidationError("chokepoint variations must be unique")
        chokepoints[entry.id] = entry
    return ChokepointCatalog(
        catalogVersion=raw["catalogVersion"],
        source=raw["source"],
        chokepoints=MappingProxyType(chokepoints),
    )


CHOKEPOINTS: Final = load_chokepoint_catalog(DEFAULT_CHOKEPOINTS_PATH)


# --- the APPROVED-only skill gate -------------------------------------------


class SkillRef(BaseModel):
    """A frozen pointer to one exact skill version, server-resolved."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    skillId: uuid.UUID
    version: int = Field(ge=1, le=10000)


class SeedSkill(BaseModel):
    """One pinned seed skill version; only ``APPROVED`` (by a REVIEWER) binds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    skillId: uuid.UUID
    version: int = Field(ge=1, le=10000)
    name: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=MAX_SKILL_CONTENT)
    reviewState: ReviewState
    approvedBy: str | None = Field(default=None, max_length=120)


SEED_SKILLS: Final[tuple[SeedSkill, ...]] = (
    SeedSkill(
        skillId=uuid.UUID("00000000-0000-4000-8000-0000000c5001"),
        version=1,
        name="ttp-extraction",
        content=(
            "Extract only technique identifiers that appear verbatim in the "
            "pinned report text. Do not invent identifiers and do not infer a "
            "technique from a keyword alone."
        ),
        reviewState="APPROVED",
        approvedBy="REVIEWER",
    ),
    SeedSkill(
        skillId=uuid.UUID("00000000-0000-4000-8000-0000000c5002"),
        version=1,
        name="attck-mapping",
        content=(
            "Map an extracted identifier to the pinned ATT&CK catalog. Treat a "
            "revoked or deprecated identifier as inactive and cite its successor "
            "instead of the withdrawn entry."
        ),
        reviewState="APPROVED",
        approvedBy="REVIEWER",
    ),
    SeedSkill(
        skillId=uuid.UUID("00000000-0000-4000-8000-0000000c5003"),
        version=1,
        name="telemetry-coverage",
        content=(
            "Assess coverage against the pinned inventory only. A requirement "
            "whose source is declared but not sampled is PARTIAL; a requirement "
            "with no sampled source is BLOCKED."
        ),
        reviewState="APPROVED",
        approvedBy="REVIEWER",
    ),
    SeedSkill(
        skillId=uuid.UUID("00000000-0000-4000-8000-0000000c5004"),
        version=1,
        name="aql-drafting",
        content=(
            "Draft one read-only SELECT against the closed field schema. Never "
            "emit a write verb, a second statement or a comment; the draft is "
            "static-checked and never executed by the broker."
        ),
        reviewState="APPROVED",
        approvedBy="REVIEWER",
    ),
    SeedSkill(
        skillId=uuid.UUID("00000000-0000-4000-8000-0000000c5005"),
        version=1,
        name="chokepoint-selection",
        content=(
            "Choose a chokepoint from the pinned catalog by its objective and "
            "state the invariant point the hunt must hold. Do not add a "
            "chokepoint that is not in the pinned catalog."
        ),
        reviewState="APPROVED",
        approvedBy="REVIEWER",
    ),
    SeedSkill(
        skillId=uuid.UUID("00000000-0000-4000-8000-0000000c5006"),
        version=1,
        name="hunt-handoff",
        content=(
            "Hand a hunt to the next role with the technique identifier, the "
            "covered telemetry and the open gaps. Carry digests and summaries "
            "only, never raw log lines or tenant identifiers."
        ),
        reviewState="APPROVED",
        approvedBy="REVIEWER",
    ),
)


def assert_seed_skills_reviewed(skills: Sequence[SeedSkill] | None = None) -> None:
    """Every seed skill must be ``APPROVED`` by a ``REVIEWER`` (fail-closed)."""
    resolved = SEED_SKILLS if skills is None else skills
    seen: set[uuid.UUID] = set()
    for skill in resolved:
        if skill.reviewState != "APPROVED" or skill.approvedBy != "REVIEWER":
            raise ValidationError("a seed skill is not APPROVED by the REVIEWER")
        if skill.skillId in seen:
            raise ValidationError("seed skill ids must be unique")
        seen.add(skill.skillId)
    if len(resolved) != 6:
        raise ValidationError("the pinned seed catalog must hold six skills")


assert_seed_skills_reviewed()


class SkillRegistry(Protocol):
    """The server-side skill lookup; a PENDING or unknown version is not bindable."""

    def resolve(self, *, customer_id: uuid.UUID, ref: SkillRef) -> SeedSkill | None: ...


class PinnedSkillRegistry:
    """A registry over the pinned seed skills (the M15-04 seed catalog)."""

    def __init__(self, skills: Sequence[SeedSkill] = SEED_SKILLS) -> None:
        self._by_key = {(skill.skillId, skill.version): skill for skill in skills}

    def resolve(self, *, customer_id: uuid.UUID, ref: SkillRef) -> SeedSkill | None:
        del customer_id
        return self._by_key.get((ref.skillId, ref.version))


DEFAULT_SKILL_REGISTRY: Final = PinnedSkillRegistry()


# --- the pinned inventory the coverage tool reads ---------------------------


@dataclass(frozen=True)
class PinnedInventory:
    """One pinned inventory revision, tenant-free content and its digest."""

    revisionId: uuid.UUID
    digest: str
    content: Mapping[str, Any]


# The synthetic pinned inventory: deterministic, in-repository, no tenant data.
DEFAULT_PINNED_INVENTORY: Final = PinnedInventory(
    revisionId=uuid.UUID("00000000-0000-4000-8000-0000000c1001"),
    digest="d" * 64,
    content=MappingProxyType(
        {
            "siem": [],
            "log_sources": [
                {
                    "source": "process_creation",
                    "scope": "process_creation",
                    "name": "windows-security",
                    "status_code": "verified",
                },
                {
                    "source": "network_connection",
                    "scope": "network_connection",
                    "name": "zeek-conn",
                    "status_code": "source_sampled",
                },
            ],
            "fields": [
                {
                    "name": "CommandLine",
                    "source": "process_creation",
                    "scope": "process_creation",
                    "status_code": "verified",
                },
            ],
        }
    ),
)


class InventoryProvider(Protocol):
    """The server-side pinned-inventory lookup, scoped to the calling tenant."""

    def load(self, *, customer_id: uuid.UUID) -> PinnedInventory: ...


class StaticInventoryProvider:
    """Return one fixed pinned inventory; the tenant never changes the content."""

    def __init__(self, inventory: PinnedInventory = DEFAULT_PINNED_INVENTORY) -> None:
        self._inventory = inventory

    def load(self, *, customer_id: uuid.UUID) -> PinnedInventory:
        del customer_id
        return self._inventory


DEFAULT_INVENTORY_PROVIDER: Final = StaticInventoryProvider()


class ToolDenialAuditSink(Protocol):
    """The denial-audit port: it receives the digest, never the raw arguments."""

    def append(self, *, customer_id: uuid.UUID, payload: Mapping[str, Any]) -> None: ...


# --- digests ----------------------------------------------------------------


def _canonical_digest(value: object) -> str:
    canonical = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _safe_args_digest(args: Mapping[str, Any]) -> str:
    """The canonical argument digest, or a bounded fallback for non-JSON args."""
    try:
        return digest_tool_arguments(dict(args))
    except (TypeError, ValueError):
        return hashlib.sha256(repr(args)[:4096].encode("utf-8", "replace")).hexdigest()


def _find_forbidden_tool(value: object) -> str | None:
    """Return the first human-only/external-execute name anywhere in ``value``."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(key, str) and key in _FORBIDDEN_TOOL_NAMES:
                return key
            found = _find_forbidden_tool(item)
            if found is not None:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = _find_forbidden_tool(item)
            if found is not None:
                return found
    elif isinstance(value, str) and value in _FORBIDDEN_TOOL_NAMES:
        return value
    return None


def _denial_reason(tool: str) -> str:
    if tool in HUMAN_ONLY_TOOLS_V1:
        return "HUMAN_ONLY_TOOL"
    return "EXTERNAL_EXECUTE_TOOL"


# --- handlers ---------------------------------------------------------------


def _extract_ttps(args: ExtractTtpsArgs) -> dict[str, Any]:
    technique_ids = sorted(set(_TECHNIQUE_ID_RE.findall(args.text)))
    return {"techniqueIds": technique_ids, "count": len(technique_ids)}


def _map_to_attck(args: MapToAttckArgs) -> dict[str, Any]:
    mappings: list[dict[str, Any]] = []
    for technique_id in dict.fromkeys(args.techniqueIds):
        entry = ATTACK_CATALOG.lookup(technique_id)
        mappings.append(
            {
                "techniqueId": technique_id,
                "known": entry is not None,
                "name": entry.name if entry is not None else None,
                "tactics": list(entry.tactics) if entry is not None else [],
                "isSubTechnique": entry.isSubTechnique if entry is not None else False,
                "revoked": entry.revoked if entry is not None else False,
                "deprecated": entry.deprecated if entry is not None else False,
                "successors": list(entry.successors) if entry is not None else [],
            }
        )
    return {"catalogVersion": ATTACK_CATALOG.catalogVersion, "mappings": mappings}


def _aql_static_reasons(query: str) -> list[str]:
    """The static-only reasons a query fails the read-only check (never runs it)."""
    stripped = query.strip()
    reasons: list[str] = []
    if "--" in stripped or "/*" in stripped or "*/" in stripped:
        reasons.append("COMMENT_NOT_ALLOWED")
    if ";" in stripped:
        reasons.append("MULTIPLE_STATEMENTS")
    if not _AQL_SELECT_RE.match(stripped):
        reasons.append("NOT_SELECT")
    if _AQL_WRITE_RE.search(stripped):
        reasons.append("WRITE_OPERATION")
    if stripped.count("(") != stripped.count(")"):
        reasons.append("UNBALANCED_PARENTHESES")
    return reasons


def _draft_aql(args: DraftAqlArgs) -> dict[str, Any]:
    reasons = _aql_static_reasons(args.query)
    return {
        "staticCheck": "FAIL" if reasons else "PASS",
        "reasonCodes": reasons,
        "queryDigest": hashlib.sha256(args.query.encode("utf-8")).hexdigest(),
    }


def _find_chokepoints() -> dict[str, Any]:
    return {
        "catalogVersion": CHOKEPOINTS.catalogVersion,
        "count": len(CHOKEPOINTS.chokepoints),
        "chokepoints": [
            {
                "id": entry.id,
                "objective": entry.objective,
                "variations": list(entry.variations),
                "invariantPoint": entry.invariantPoint,
            }
            for entry in CHOKEPOINTS.chokepoints.values()
        ],
    }


# --- the broker -------------------------------------------------------------


class ToolBroker:
    """Dispatches the five typed tools under the tenant, role and skill fences."""

    def __init__(
        self,
        *,
        inventory_provider: InventoryProvider | None = None,
        skill_registry: SkillRegistry | None = None,
        denial_audit: ToolDenialAuditSink | None = None,
    ) -> None:
        self._inventory = inventory_provider or DEFAULT_INVENTORY_PROVIDER
        self._skills = skill_registry or DEFAULT_SKILL_REGISTRY
        self._denial = denial_audit

    def execute(
        self,
        request: ToolCallRequest,
        *,
        role_specialty: str,
        skills: Sequence[SkillRef] = (),
    ) -> ToolCallResult:
        """Run one tool call, or refuse it with the reason the fence fired."""
        args_digest = _safe_args_digest(request.args)
        tool = request.tool
        forbidden = (
            tool if tool in _FORBIDDEN_TOOL_NAMES else _find_forbidden_tool(request.args)
        )
        if forbidden is not None:
            self._deny(
                customer_id=request.customerId,
                role_specialty=role_specialty,
                tool=forbidden,
                reason=_denial_reason(forbidden),
                args_digest=args_digest,
            )
            raise ForbiddenError("A human-only or external-execute tool cannot be brokered")
        if tool not in TOOL_ARGUMENT_MODELS:
            raise ValidationError("an unknown tool cannot be called")
        try:
            assert_role_can_call(role_specialty, tool)
        except ForbiddenError:
            self._deny(
                customer_id=request.customerId,
                role_specialty=role_specialty,
                tool=tool,
                reason="TOOL_NOT_ALLOWED_FOR_ROLE",
                args_digest=args_digest,
            )
            raise
        parsed = validate_tool_arguments(tool, request.args)
        self._require_approved_skills(request.customerId, skills)
        payload = self._dispatch(parsed, customer_id=request.customerId)
        result_digest = _canonical_digest(payload)
        if (
            request.expectedResultDigest is not None
            and request.expectedResultDigest != result_digest
        ):
            raise ValidationError(
                "the tool result digest does not match expectedResultDigest"
            )
        return ToolCallResult(
            tool=tool,
            argsDigest=args_digest,
            resultDigest=result_digest,
            payload=payload,
        )

    def _deny(
        self,
        *,
        customer_id: uuid.UUID,
        role_specialty: str,
        tool: str,
        reason: str,
        args_digest: str,
    ) -> None:
        if self._denial is None:
            return
        self._denial.append(
            customer_id=customer_id,
            payload={
                "verdict": "DENIED",
                "reasonCode": reason,
                "tool": tool,
                "roleSpecialty": role_specialty,
                "argsDigest": args_digest,
            },
        )

    def _require_approved_skills(
        self, customer_id: uuid.UUID, skills: Sequence[SkillRef]
    ) -> None:
        if len(skills) > MAX_BOUND_SKILLS:
            raise ValidationError("too many skills are bound to one tool call")
        for ref in skills:
            skill = self._skills.resolve(customer_id=customer_id, ref=ref)
            if skill is None:
                raise ValidationError("a referenced skill version does not exist")
            if skill.reviewState != "APPROVED":
                raise ForbiddenError("A skill without review-state cannot be bound")

    def _dispatch(self, parsed: BaseModel, *, customer_id: uuid.UUID) -> dict[str, Any]:
        if isinstance(parsed, ExtractTtpsArgs):
            return _extract_ttps(parsed)
        if isinstance(parsed, MapToAttckArgs):
            return _map_to_attck(parsed)
        if isinstance(parsed, CheckTelemetryCoverageArgs):
            return self._check_telemetry_coverage(parsed, customer_id=customer_id)
        if isinstance(parsed, DraftAqlArgs):
            return _draft_aql(parsed)
        if isinstance(parsed, FindChokepointsArgs):
            return _find_chokepoints()
        raise ValidationError("an unknown tool cannot be called")

    def _check_telemetry_coverage(
        self, args: CheckTelemetryCoverageArgs, *, customer_id: uuid.UUID
    ) -> dict[str, Any]:
        inventory = self._inventory.load(customer_id=customer_id)
        coverage = assess_coverage(
            [requirement.model_dump(mode="python") for requirement in args.dataRequired],
            inventory.content,
            inventory_revision_id=inventory.revisionId,
            inventory_digest=inventory.digest,
        )
        return coverage.model_dump(mode="json")


DEFAULT_BROKER: Final = ToolBroker()


def execute_tool(
    request: ToolCallRequest,
    *,
    role_specialty: str,
    skills: Sequence[SkillRef] = (),
    broker: ToolBroker | None = None,
) -> ToolCallResult:
    """Run one tool call through the given broker (or the module default)."""
    return (broker or DEFAULT_BROKER).execute(
        request, role_specialty=role_specialty, skills=skills
    )


__all__ = [
    "CHOKEPOINTS",
    "CHOKEPOINTS_CATALOG_VERSION",
    "CHOKEPOINT_COUNT",
    "DEFAULT_BROKER",
    "DEFAULT_CHOKEPOINTS_PATH",
    "DEFAULT_INVENTORY_PROVIDER",
    "DEFAULT_PINNED_INVENTORY",
    "DEFAULT_SKILL_REGISTRY",
    "SEED_SKILLS",
    "Chokepoint",
    "ChokepointCatalog",
    "InventoryProvider",
    "PinnedInventory",
    "PinnedSkillRegistry",
    "ReviewState",
    "SeedSkill",
    "SkillRef",
    "SkillRegistry",
    "StaticInventoryProvider",
    "ToolBroker",
    "ToolDenialAuditSink",
    "assert_seed_skills_reviewed",
    "execute_tool",
    "load_chokepoint_catalog",
]
