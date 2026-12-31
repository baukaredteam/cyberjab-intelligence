"""Pure M14 assessment core: atoms, shapes, quality, coverage, novelty, score.

Every function maps deterministic in-contour inputs to frozen contract models.
There is no database, network, HTTP, model or LLM access in this module.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, Literal

from app.modules.harness.contracts import HypothesisProposalV2, PlanRequirementV2
from app.modules.harness.shape_lexicon import (
    _API_RE,
    _BACKTICK_RE,
    _EVENT_FIELD_RE,
    _EXACT_FIELD_NAME_RE,
    _FILE_RE,
    _FLAG_RE,
    _HOST_RE,
    _IOC_RE,
    _IPV4_RE,
    _KNOWN_EVENT_FIELDS,
    _PATH_RE,
    _PROCESS_RE,
    _REGISTRY_RE,
    _RESTATEMENT_PATTERN_RE,
    _SNAKE_FIELD_RE,
    _TECHNIQUE_ID_RE,
    _TIME_WINDOW_RE,
    ATOM_KINDS,
    BANNED_SHAPE_CODES,
    CONTRAST_CUES,
    DISCRIMINATOR_CODES,
    NEGATIONS,
    SHAPE_LEXICON,
    WHY_PLACEHOLDERS,
    AtomKind,
    DiscriminatorCode,
    ShapeLexicon,
    has_unsafe_text,
    matched_banned_shapes,
    normalize_text,
    novelty_tokens,
)
from app.modules.hunting.attack_catalog import ATTACK_CATALOG, AttackCatalog
from app.modules.hunting.attack_telemetry import (
    ATTACK_TELEMETRY,
    TelemetryTechniqueSpec,
    lookup_telemetry,
    normalize_source_token,
)
from app.modules.hunting.hypothesis_assessment import (
    ATTACK_CATALOG_VERSION,
    NOVELTY_RULE_VERSION,
    QUALITY_RULE_VERSION,
    SCORE_RULE_VERSION,
    TELEMETRY_CATALOG_VERSION,
    AbleBlock,
    DataRequirement,
    Discriminator,
    EvidenceAtom,
    HypothesisAssessment,
    Novelty,
    QualityCheck,
    QualityFailure,
    RequirementCoverage,
    ScoreComponents,
    StarterHunt,
    TelemetryCoverage,
    TenantFeasibility,
    WorkflowScore,
)

_AVAILABLE_STATUS_CODES: Final = frozenset({"source_sampled", "verified"})
_NOVELTY_WINDOW_DAYS: Final = 180
_NOVELTY_THRESHOLD: Final = 0.8

_KIND_TO_DISCRIMINATOR: Final[Mapping[AtomKind, DiscriminatorCode]] = {
    "PATH": "FILESYSTEM_CHANGE",
    "REGISTRY": "FILESYSTEM_CHANGE",
    "COMMAND_FLAG": "PROCESS_ANCESTRY",
    "PROCESS_OR_SERVICE": "PROCESS_ANCESTRY",
    "API_OPERATION": "REMOTE_SERVICE_EXECUTION",
    "HOST_OR_URL": "NETWORK_DESTINATION",
    "FILE_OR_OBJECT": "FILESYSTEM_CHANGE",
    "EVENT_FIELD": "TEMPORAL_SEQUENCE",
}

_ATOM_PATTERNS: Final[tuple[tuple[AtomKind, re.Pattern[str]], ...]] = (
    ("PATH", _PATH_RE),
    ("REGISTRY", _REGISTRY_RE),
    ("PROCESS_OR_SERVICE", _PROCESS_RE),
    ("FILE_OR_OBJECT", _FILE_RE),
    ("HOST_OR_URL", _HOST_RE),
    ("HOST_OR_URL", _IPV4_RE),
    ("API_OPERATION", _API_RE),
    ("COMMAND_FLAG", _FLAG_RE),
    ("EVENT_FIELD", _EVENT_FIELD_RE),
)


@dataclass(frozen=True)
class V2PlanSpec:
    """Pure plan requirements and feasibility derived from assessments."""

    requirements: tuple[PlanRequirementV2, ...]
    telemetryGaps: tuple[str, ...]
    feasibility: Literal["GO", "CONDITIONAL", "NO-GO"]
    conditions: tuple[str, ...]


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "model_dump"):
        dumped = value.model_dump(mode="python")
        if isinstance(dumped, Mapping):
            return dumped
    raise TypeError("expected a mapping or a Pydantic model")


def _section(draft: Mapping[str, Any]) -> Mapping[str, Any]:
    assessment = draft.get("assessment")
    return assessment if isinstance(assessment, Mapping) else {}


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _round_half_up(value: Decimal | float | int, places: int) -> float:
    quantum = Decimal(1).scaleb(-places)
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _sequence(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _norm_atom(value: str) -> str:
    return " ".join(value.casefold().split())


def _norm_id(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    return normalized or None


def _is_atom_excluded(value: str, *, lexicon: ShapeLexicon) -> bool:
    if _TECHNIQUE_ID_RE.fullmatch(value) or _TIME_WINDOW_RE.fullmatch(value):
        return True
    folded = value.casefold()
    return folded in lexicon.bare_tool_names or folded in lexicon.generic_atom_words


def _catalog_names(catalog: AttackCatalog) -> frozenset[str]:
    return frozenset(technique.name.casefold() for technique in catalog.techniques.values())


def _candidate_atoms(
    quote: str, *, lexicon: ShapeLexicon, catalog: AttackCatalog
) -> list[tuple[int, int, int, AtomKind, str]]:
    """Return ordered (start, -end, priority, kind, value) atom candidates."""
    backticks = [(m.start(), m.end()) for m in _BACKTICK_RE.finditer(quote)]
    catalog_names = _catalog_names(catalog)
    found: list[tuple[int, int, int, AtomKind, str]] = []
    for kind_priority, (kind, pattern) in enumerate(_ATOM_PATTERNS):
        for match in pattern.finditer(quote):
            value = match.group(1) if pattern.groups else match.group(0)
            if kind == "EVENT_FIELD" and not (
                _SNAKE_FIELD_RE.fullmatch(value) or value in _KNOWN_EVENT_FIELDS
            ):
                continue
            if kind == "HOST_OR_URL" and (
                _FILE_RE.search(value) or _PROCESS_RE.search(value)
            ):
                continue
            start, end = match.span(1) if pattern.groups else match.span()
            if any(start < bt_end and end > bt_start for bt_start, bt_end in backticks):
                continue
            if _is_atom_excluded(value, lexicon=lexicon):
                continue
            if value.casefold() in catalog_names:
                continue
            if has_unsafe_text(value) or len(value) > 500:
                continue
            found.append((start, -end, kind_priority, kind, value))
    found.sort(key=lambda item: (item[0], item[1], item[2]))
    return found


def extract_evidence_atoms(
    evidence: Sequence[Mapping[str, Any]] | Sequence[Any],
    *,
    attack_catalog: AttackCatalog = ATTACK_CATALOG,
    lexicon: ShapeLexicon = SHAPE_LEXICON,
) -> tuple[EvidenceAtom, ...]:
    """Extract distinct exact-substring atoms with valid quote indexes."""
    atoms: list[EvidenceAtom] = []
    seen: set[str] = set()
    for quote_index, item in enumerate(evidence):
        mapping = _as_mapping(item)
        quote = _text(mapping.get("quote"))
        accepted_spans: list[tuple[int, int]] = []
        for start, neg_end, _priority, kind, value in _candidate_atoms(
            quote, lexicon=lexicon, catalog=attack_catalog
        ):
            end = -neg_end
            if any(start < a_end and end > a_start for a_start, a_end in accepted_spans):
                continue
            key = _norm_atom(value)
            if key in seen:
                continue
            accepted_spans.append((start, end))
            seen.add(key)
            atoms.append(EvidenceAtom(kind=kind, value=value, quoteIndex=quote_index))
            if len(atoms) == 8:
                return tuple(atoms)
    return tuple(atoms)


def extract_discriminators(
    evidence: Sequence[Mapping[str, Any]] | Sequence[Any],
    atoms: Sequence[EvidenceAtom] | Sequence[Mapping[str, Any]],
    *,
    lexicon: ShapeLexicon = SHAPE_LEXICON,
) -> tuple[Discriminator, ...]:
    """Build deterministic discriminators grounded in extracted atom indexes."""
    del evidence, lexicon
    result: list[Discriminator] = []
    for index, raw_atom in enumerate(atoms[:3]):
        atom = (
            raw_atom
            if isinstance(raw_atom, EvidenceAtom)
            else EvidenceAtom.model_validate(raw_atom)
        )
        code = _KIND_TO_DISCRIMINATOR[atom.kind]
        statement = (
            f"Compare {atom.value} against the expected process and telemetry "
            "lineage to separate the reported behavior from legitimate activity."
        )[:300]
        result.append(Discriminator(code=code, statement=statement, atomIndexes=(index,)))
    return tuple(result)


def _failed(
    failures: list[QualityFailure], code: str, field: str, detail: str = ""
) -> None:
    failures.append(
        QualityFailure(
            code=code[:100],
            field=field[:200],
            detail=detail[:300] or None,
        )
    )


def _finalize_quality(failures: list[QualityFailure]) -> QualityCheck:
    ordered = sorted(
        {(item.code, item.field, item.detail or "", item) for item in failures},
        key=lambda row: (row[0], row[1], row[2]),
    )
    unique = tuple(item[3] for item in ordered[:10])
    return QualityCheck(status="FAIL" if unique else "PASS", failures=unique)


def _quality_banned_shapes(
    statement: str,
    atoms: Sequence[Any],
    signal_texts: Mapping[str, str],
    lexicon: ShapeLexicon,
    attack_catalog: AttackCatalog,
) -> dict[str, str]:
    """Structural banned shapes keyed by code with their originating signal field."""
    codes: dict[str, str] = {}
    atom_values = {_norm_atom(_text(atom.get("value"))) for atom in atoms}
    remaining = _TECHNIQUE_ID_RE.sub(" ", statement)
    catalog_names = _catalog_names(attack_catalog)
    for name in sorted(catalog_names, key=len, reverse=True):
        remaining = re.sub(re.escape(name), " ", remaining, flags=re.IGNORECASE)
    lowered = remaining.casefold()
    grounded = sum(1 for value in atom_values if value and value in lowered)
    if _RESTATEMENT_PATTERN_RE.search(normalize_text(statement)) or grounded < 2:
        codes["TECHNIQUE_RESTATEMENT"] = "statement"
    if _IOC_RE.search(statement) and grounded < 2:
        codes["IOC_ONLY"] = "statement"
    if not any(value in statement.casefold() for value in atom_values):
        advisory_phrases = lexicon.banned_shape_phrases.get("ADVISORY_SUMMARY", ())
        for field, signal_text in signal_texts.items():
            normalized_signal = normalize_text(signal_text)
            if any(phrase in normalized_signal for phrase in advisory_phrases):
                codes["ADVISORY_SUMMARY"] = field
                break
    return codes


def assess_quality(
    draft: Mapping[str, Any] | HypothesisProposalV2,
    *,
    report_text: str,
    report_revision_id: uuid.UUID | str,
    report_digest: str,
    allowed_techniques: Sequence[str],
    attack_catalog: AttackCatalog = ATTACK_CATALOG,
    lexicon: ShapeLexicon = SHAPE_LEXICON,
) -> QualityCheck:
    """Compute the code-only quality verdict and its deterministic failures."""
    payload = _as_mapping(draft)
    section = _section(payload)
    statement = _text(payload.get("statement"))
    evidence = _sequence(payload.get("evidence"))
    atoms = _sequence(section.get("evidenceAtoms"))
    discriminators = _sequence(section.get("discriminators"))
    able = section.get("able")
    able_map = able if isinstance(able, Mapping) else {}
    why = _text(section.get("why"))
    contrast = _text(section.get("legitimateContrast"))
    primary = _text(payload.get("techniqueId"))
    related = [_text(item) for item in _sequence(payload.get("relatedTechniqueIds"))]
    failures: list[QualityFailure] = []

    if not 40 <= len(statement) <= 600:
        _failed(failures, "LENGTH_BOUND", "statement", "statement must be 40..600 characters")
    if has_unsafe_text(statement):
        _failed(failures, "UNSAFE_TEXT", "statement")

    if not 1 <= len(evidence) <= 5:
        _failed(failures, "LENGTH_BOUND", "evidence", "evidence must hold 1..5 quotes")
    verified_quotes: list[str] = []
    for index, raw_item in enumerate(evidence):
        item = _as_mapping(raw_item)
        quote = _text(item.get("quote"))
        if item.get("verified") is not True or not quote.strip() or quote not in report_text:
            _failed(failures, "UNVERIFIED_EVIDENCE", f"evidence[{index}]")
        else:
            verified_quotes.append(quote)
        if (
            str(item.get("reportRevisionId")) != str(report_revision_id)
            or item.get("reportDigest") != report_digest
        ):
            _failed(failures, "REPORT_PIN_MISMATCH", f"evidence[{index}]")
    for key in ("reportRevisionId", "reportDigest"):
        expected = str(report_revision_id) if key == "reportRevisionId" else report_digest
        if key in payload and str(payload[key]) != expected:
            _failed(failures, "REPORT_PIN_MISMATCH", key)

    if len(related) > 3:
        _failed(failures, "LENGTH_BOUND", "relatedTechniqueIds", "more than 3 related IDs")
        _failed(failures, "RELATED_TECHNIQUE_UNGROUNDED", "relatedTechniqueIds", "more than 3")
    if len(set(related)) != len(related):
        _failed(failures, "RELATED_TECHNIQUE_UNGROUNDED", "relatedTechniqueIds", "duplicate ID")
    if primary in related:
        _failed(failures, "RELATED_TECHNIQUE_UNGROUNDED", "relatedTechniqueIds", "repeats primary")
    if 1 + len(set(related)) > 4:
        _failed(
            failures, "RELATED_TECHNIQUE_UNGROUNDED", "relatedTechniqueIds", "more than 4 total"
        )
    related_pairs = (("relatedTechniqueIds", r) for r in related)
    for field, technique_id in (("techniqueId", primary), *related_pairs):
        if field == "techniqueId" and technique_id not in allowed_techniques:
            _failed(failures, "TECHNIQUE_NOT_IN_BRIEF", field)
        entry = attack_catalog.lookup(technique_id)
        if entry is None:
            _failed(failures, "ATTACK_ID_UNKNOWN", field)
        elif entry.revoked or entry.deprecated:
            _failed(failures, "ATTACK_ID_INACTIVE", field)
        if field != "techniqueId" and entry is not None and not any(
            re.search(rf"\b{re.escape(technique_id)}\b", quote) for quote in verified_quotes
        ):
            _failed(failures, "RELATED_TECHNIQUE_UNGROUNDED", field, "not in a verified quote")

    if not 2 <= len(atoms) <= 8:
        _failed(failures, "LENGTH_BOUND", "evidenceAtoms", "atoms must be 2..8")
    distinct_atoms = {_norm_atom(_text(atom.get("value"))) for atom in atoms}
    if len(distinct_atoms) < 2:
        _failed(failures, "INSUFFICIENT_ATOMS", "evidenceAtoms", "fewer than 2 distinct values")
    for index, raw_atom in enumerate(atoms):
        atom = _as_mapping(raw_atom)
        value = _text(atom.get("value"))
        q_index = atom.get("quoteIndex")
        field = f"evidenceAtoms[{index}]"
        if (
            isinstance(q_index, bool)
            or not isinstance(q_index, int)
            or not 0 <= q_index < len(evidence)
            or value not in _text(_as_mapping(evidence[q_index]).get("quote"))
            or atom.get("kind") not in ATOM_KINDS
            or not 1 <= len(value) <= 500
        ):
            _failed(failures, "ATOM_NOT_IN_QUOTE", field)
        if has_unsafe_text(value):
            _failed(failures, "UNSAFE_TEXT", field)

    if not discriminators:
        _failed(failures, "MISSING_DISCRIMINATOR", "discriminators")
    if len(discriminators) > 3:
        _failed(failures, "LENGTH_BOUND", "discriminators", "more than 3 discriminators")
    grounded_disc = False
    for index, raw_disc in enumerate(discriminators):
        disc = _as_mapping(raw_disc)
        field = f"discriminators[{index}]"
        indexes = _sequence(disc.get("atomIndexes"))
        statement_text = _text(disc.get("statement"))
        if not 1 <= len(statement_text) <= 300 or len(indexes) > 10:
            _failed(failures, "LENGTH_BOUND", field)
        if has_unsafe_text(statement_text):
            _failed(failures, "UNSAFE_TEXT", field)
        valid_indexes = [
            idx
            for idx in indexes
            if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(atoms)
        ]
        if (
            disc.get("code") not in DISCRIMINATOR_CODES
            or not valid_indexes
            or len(set(valid_indexes)) != len(valid_indexes)
        ):
            _failed(failures, "WEAK_DISCRIMINATOR", field)
        else:
            grounded_disc = True
    if discriminators and not grounded_disc:
        _failed(failures, "WEAK_DISCRIMINATOR", "discriminators", "no grounded discriminator")

    able_texts: list[tuple[str, str, Mapping[str, Any]]] = []
    for key in ("actor", "behavior", "location", "evidenceToLookFor"):
        raw = able_map.get(key)
        grounded = _as_mapping(raw) if raw is not None else {}
        field = f"able.{key}"
        text_value = _text(grounded.get("text"))
        able_texts.append((field, text_value, grounded))
        if not 1 <= len(text_value) <= 500:
            _failed(failures, "LENGTH_BOUND", field)
        if has_unsafe_text(text_value):
            _failed(failures, "UNSAFE_TEXT", field)
        basis = grounded.get("basis")
        indexes = _sequence(grounded.get("quoteIndexes"))
        valid = bool(indexes) and all(
            isinstance(idx, int)
            and not isinstance(idx, bool)
            and 0 <= idx < len(evidence)
            for idx in indexes
        )
        if key in ("behavior", "evidenceToLookFor"):
            if basis != "QUOTE" or not valid:
                _failed(failures, "UNGROUNDED_ABLE", field)
        elif basis == "QUOTE":
            if not valid:
                _failed(failures, "UNGROUNDED_ABLE", field)
        elif indexes:
            _failed(failures, "UNGROUNDED_ABLE", field)

    if not 80 <= len(why) <= 420:
        _failed(failures, "WEAK_WHY", "why", "why must be 80..420 characters")
    elif any(placeholder in normalize_text(why) for placeholder in WHY_PLACEHOLDERS):
        _failed(failures, "WEAK_WHY", "why", "template placeholder")
    elif not any(value and value in why.casefold() for value in distinct_atoms):
        _failed(failures, "WEAK_WHY", "why", "no evidence atom in why")
    if has_unsafe_text(why):
        _failed(failures, "UNSAFE_TEXT", "why")

    norm_contrast = f" {normalize_text(contrast)} "
    has_cue = any(cue in norm_contrast for cue in CONTRAST_CUES)
    has_negation = any(
        (f" {negation} " in norm_contrast if len(negation) <= 3 else negation in norm_contrast)
        for negation in NEGATIONS
    )
    if not 20 <= len(contrast) <= 420 or not has_cue or not has_negation:
        _failed(failures, "MISSING_LEGITIMATE_CONTRAST", "legitimateContrast")
    if has_unsafe_text(contrast):
        _failed(failures, "UNSAFE_TEXT", "legitimateContrast")

    able_by_field = {field: text for field, text, _ in able_texts}
    signal_texts = {
        "statement": statement,
        "able.behavior": able_by_field["able.behavior"],
        "able.evidenceToLookFor": able_by_field["able.evidenceToLookFor"],
        "discriminator.statement": " ".join(
            _text(_as_mapping(item).get("statement")) for item in discriminators
        ),
    }
    shape_fields: dict[str, str] = {}
    for field, signal_text in signal_texts.items():
        for code in matched_banned_shapes(signal_text, lexicon=lexicon):
            if code != "ADVISORY_SUMMARY":
                shape_fields.setdefault(code, field)
    for code, field in _quality_banned_shapes(
        statement, atoms, signal_texts, lexicon, attack_catalog
    ).items():
        shape_fields.setdefault(code, field)
    for code in shape_fields:
        if code in BANNED_SHAPE_CODES:
            _failed(failures, f"BANNED_SHAPE_{code}", shape_fields[code])

    data_required = _sequence(section.get("dataRequired"))
    if len(data_required) > 5:
        _failed(failures, "LENGTH_BOUND", "dataRequired")
    for index, raw_req in enumerate(data_required):
        fields = _sequence(_as_mapping(raw_req).get("fields"))
        if len(fields) > 10 or any(
            not isinstance(field, str) or not _EXACT_FIELD_NAME_RE.fullmatch(field)
            for field in fields
        ):
            _failed(failures, "LENGTH_BOUND", f"dataRequired[{index}].fields")
    coverage_section = section.get("coverage")
    if isinstance(coverage_section, Mapping):
        if len(_sequence(coverage_section.get("requirements"))) > 5:
            _failed(failures, "LENGTH_BOUND", "coverage.requirements")
        if len(_sequence(coverage_section.get("gapCodes"))) > 10:
            _failed(failures, "LENGTH_BOUND", "coverage.gapCodes")
    score_section = section.get("score")
    if isinstance(score_section, Mapping) and len(_sequence(score_section.get("reasons"))) > 10:
        _failed(failures, "LENGTH_BOUND", "score.reasons")
    return _finalize_quality(failures)


def _allowed_source_tokens(
    source: str, telemetry_catalog: Mapping[str, TelemetryTechniqueSpec]
) -> set[str]:
    target = normalize_source_token(source)
    tokens = {target}
    for spec in telemetry_catalog.values():
        for requirement in spec.requirements:
            if requirement.source == target or target in requirement.aliases:
                tokens.add(requirement.source)
                tokens.update(requirement.aliases)
    return {token for token in tokens if token}


def _inventory_items(content: Mapping[str, Any], section: str) -> list[Mapping[str, Any]]:
    items = content.get(section)
    if not isinstance(items, (list, tuple)):
        return []
    return [item for item in items if isinstance(item, Mapping)]


def _source_tokens(item: Mapping[str, Any], *, with_name: bool) -> set[str]:
    candidates = [item.get("scope"), item.get("source")]
    if with_name:
        candidates.append(item.get("name"))
    return {
        token
        for candidate in candidates
        if isinstance(candidate, str)
        and (token := normalize_source_token(candidate))
    }


def assess_coverage(
    data_required: Sequence[DataRequirement] | Sequence[Mapping[str, Any]],
    inventory_content: Mapping[str, Any],
    *,
    inventory_revision_id: uuid.UUID | str,
    inventory_digest: str,
    telemetry_catalog: Mapping[str, TelemetryTechniqueSpec] = ATTACK_TELEMETRY,
) -> TelemetryCoverage:
    """Compute source-scoped coverage against the pinned approved inventory."""
    revision = (
        inventory_revision_id
        if isinstance(inventory_revision_id, uuid.UUID)
        else uuid.UUID(str(inventory_revision_id))
    )
    if not data_required:
        return TelemetryCoverage(
            status="UNKNOWN",
            inventoryRevisionId=revision,
            inventoryDigest=inventory_digest,
            requirements=(),
            requiredFieldCount=0,
            matchedFieldCount=0,
            gapCodes=("UNKNOWN_CATALOG",),
        )

    log_sources = _inventory_items(inventory_content, "log_sources")
    inv_fields = _inventory_items(inventory_content, "fields")
    gap_codes: set[str] = set()
    requirements: list[RequirementCoverage] = []
    for raw_req in data_required:
        req = (
            raw_req
            if isinstance(raw_req, DataRequirement)
            else DataRequirement.model_validate(raw_req)
        )
        allowed = _allowed_source_tokens(req.source, telemetry_catalog)
        sampled_sources = [
            item
            for item in log_sources
            if item.get("status_code") in _AVAILABLE_STATUS_CODES
            and _source_tokens(item, with_name=True) & allowed
        ]
        declared_sources = [
            item
            for item in log_sources
            if item.get("status_code") == "declared"
            and _source_tokens(item, with_name=True) & allowed
        ]
        matched_fields: list[str] = []
        first_field_source: str | None = None
        for required_field in req.fields:
            for item in inv_fields:
                if (
                    item.get("name") == required_field
                    and item.get("status_code") in _AVAILABLE_STATUS_CODES
                    and _source_tokens(item, with_name=False) & allowed
                ):
                    matched_fields.append(required_field)
                    if first_field_source is None and isinstance(item.get("source"), str):
                        first_field_source = item["source"][:200]
                    break
        missing_fields = tuple(
            field for field in req.fields if field not in set(matched_fields)
        )
        matched_names = sorted(
            {str(item["name"]) for item in sampled_sources if isinstance(item.get("name"), str)}
        )
        matched_source = matched_names[0] if matched_names else first_field_source
        if not sampled_sources and not matched_fields:
            status: TenantFeasibility = "BLOCKED"
            missing_fields = tuple(req.fields)
            gap_codes.add("MISSING_SOURCE")
            if declared_sources:
                gap_codes.add("DECLARED_ONLY")
        elif missing_fields:
            status = "PARTIAL"
            gap_codes.add("MISSING_FIELD")
        else:
            status = "READY"
        requirements.append(
            RequirementCoverage(
                source=req.source,
                matchedSource=matched_source,
                requiredFields=req.fields,
                matchedFields=tuple(matched_fields),
                missingFields=missing_fields,
                status=status,
            )
        )

    statuses = {item.status for item in requirements}
    if statuses == {"READY"}:
        aggregate: TenantFeasibility = "READY"
    elif statuses == {"BLOCKED"}:
        aggregate = "BLOCKED"
    else:
        aggregate = "PARTIAL"
    return TelemetryCoverage(
        status=aggregate,
        inventoryRevisionId=revision,
        inventoryDigest=inventory_digest,
        requirements=tuple(requirements),
        requiredFieldCount=sum(len(item.requiredFields) for item in requirements),
        matchedFieldCount=sum(len(item.matchedFields) for item in requirements),
        gapCodes=tuple(sorted(gap_codes)),
    )


def assess_novelty(
    statement: str,
    *,
    customer_id: uuid.UUID | str,
    report_id: uuid.UUID | str,
    technique_id: str,
    ledger_rows: Sequence[Any],
    now: datetime,
) -> Novelty:
    """Tenant- and technique-scoped Jaccard novelty over the 180-day ledger."""
    now_utc = _as_utc(now)
    cutoff = now_utc - timedelta(days=_NOVELTY_WINDOW_DAYS)
    current_tokens = novelty_tokens(statement)
    customer = _norm_id(customer_id)
    report = _norm_id(report_id)
    technique = _norm_id(technique_id)
    similarities: list[tuple[float, str | None]] = []
    for raw_row in ledger_rows:
        row = _as_mapping(raw_row)
        if (
            _norm_id(row.get("customer_id")) != customer
            or _norm_id(row.get("technique_id")) != technique
            or (report is not None and _norm_id(row.get("report_id")) == report)
        ):
            continue
        created_at = row.get("created_at")
        if not isinstance(created_at, datetime):
            continue
        if not cutoff <= _as_utc(created_at) <= now_utc:
            continue
        other_tokens = novelty_tokens(_text(row.get("statement")))
        union = current_tokens | other_tokens
        raw_similarity = len(current_tokens & other_tokens) / len(union) if union else 0.0
        row_id = _norm_id(row.get("id"))
        similarities.append(
            (_round_half_up(raw_similarity, 3), row_id[:128] if row_id else None)
        )
    max_similarity = max((score for score, _ in similarities), default=0.0)
    matched_ids = tuple(
        sorted(
            {
                row_id
                for score, row_id in similarities
                if row_id and score == max_similarity > 0
            }
        )[:5]
    )
    return Novelty(
        maxSimilarity=max_similarity,
        threshold=_NOVELTY_THRESHOLD,
        lowNovelty=max_similarity >= _NOVELTY_THRESHOLD,
        matchedHypothesisIds=matched_ids,
        windowDays=180,
        corpus="TENANT_HUNTING_LEDGER",
    )


def score_assessment(
    coverage: TelemetryCoverage,
    novelty: Novelty,
    *,
    relevance_score: int = 20,
    model_score_audit: int | None = None,
) -> WorkflowScore:
    """CODE-calculated queue priority: relevance 20 + coverage 55 + novelty 25."""
    if model_score_audit is not None and not (
        isinstance(model_score_audit, int)
        and not isinstance(model_score_audit, bool)
        and 0 <= model_score_audit <= 100
    ):
        raise ValueError("modelScoreAudit must be 0..100 or None")
    total_requirements = len(coverage.requirements)
    if coverage.status in ("UNKNOWN", "BLOCKED") or not total_requirements:
        coverage_component = 0.0
    else:
        matched_sources = sum(
            1 for item in coverage.requirements if item.matchedSource is not None
        )
        source_coverage = Decimal(matched_sources) / Decimal(total_requirements)
        if coverage.requiredFieldCount:
            field_coverage = Decimal(coverage.matchedFieldCount) / Decimal(
                coverage.requiredFieldCount
            )
        else:
            field_coverage = source_coverage
        coverage_component = _round_half_up(
            Decimal(55) * (Decimal("0.30") * source_coverage + Decimal("0.70") * field_coverage),
            2,
        )
    novelty_component = _round_half_up(
        Decimal(25) * (Decimal(1) - Decimal(str(novelty.maxSimilarity))), 2
    )
    relevance = float(relevance_score)
    total_decimal = (
        Decimal(str(relevance))
        + Decimal(str(coverage_component))
        + Decimal(str(novelty_component))
    )
    total = int(total_decimal.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    band: Literal["HIGH", "MEDIUM", "LOW"] = (
        "HIGH" if total >= 75 else "MEDIUM" if total >= 45 else "LOW"
    )
    reasons = [
        f"RELEVANCE_G0_MATCH={relevance_score}",
        f"COVERAGE={coverage.status}",
        f"NOVELTY_MAX_SIMILARITY={novelty.maxSimilarity:.3f}",
    ]
    if novelty.lowNovelty:
        reasons.append("LOW_NOVELTY_WARNING")
    return WorkflowScore(
        value=total,
        band=band,
        components=ScoreComponents(
            relevance=relevance,
            coverage=coverage_component,
            novelty=novelty_component,
        ),
        ruleVersion=SCORE_RULE_VERSION,
        calculatedBy="CODE",
        reasons=tuple(reasons),
    )


def assess_proposal(
    draft: Mapping[str, Any] | HypothesisProposalV2,
    *,
    report_text: str,
    report_revision_id: uuid.UUID | str,
    report_digest: str,
    allowed_techniques: Sequence[str],
    profile_revision_id: uuid.UUID | str,
    profile_digest: str,
    inventory_content: Mapping[str, Any],
    inventory_revision_id: uuid.UUID | str,
    inventory_digest: str,
    ledger_rows: Sequence[Any],
    now: datetime,
    model_score_audit: int | None = None,
) -> HypothesisAssessment:
    """Assemble a complete code-computed assessment from pure inputs."""
    payload = _as_mapping(draft)
    section = _section(payload)
    evidence = _sequence(payload.get("evidence"))
    technique_id = _text(payload.get("techniqueId"))
    atoms = (
        _sequence(section["evidenceAtoms"])
        if "evidenceAtoms" in section
        else [atom.model_dump(mode="python") for atom in extract_evidence_atoms(evidence)]
    )
    discriminators = (
        _sequence(section["discriminators"])
        if "discriminators" in section
        else [
            disc.model_dump(mode="python")
            for disc in extract_discriminators(
                evidence, tuple(EvidenceAtom.model_validate(a) for a in atoms)
            )
        ]
    )
    quality = assess_quality(
        payload,
        report_text=report_text,
        report_revision_id=report_revision_id,
        report_digest=report_digest,
        allowed_techniques=allowed_techniques,
    )
    if "dataRequired" in section:
        data_required = tuple(
            item if isinstance(item, DataRequirement) else DataRequirement.model_validate(item)
            for item in _sequence(section.get("dataRequired"))
        )
    else:
        spec = lookup_telemetry(technique_id)
        data_required = (
            tuple(
                DataRequirement(source=row.source, fields=row.fields, purpose=row.purpose)
                for row in spec.requirements
            )
            if spec is not None
            else ()
        )
    coverage = assess_coverage(
        data_required,
        inventory_content,
        inventory_revision_id=inventory_revision_id,
        inventory_digest=inventory_digest,
    )
    novelty = assess_novelty(
        _text(payload.get("statement")),
        customer_id=uuid.UUID(str(payload.get("customerId"))),
        report_id=uuid.UUID(str(payload.get("reportId"))),
        technique_id=technique_id,
        ledger_rows=ledger_rows,
        now=now,
    )
    score = score_assessment(
        coverage, novelty, model_score_audit=model_score_audit
    )
    profile = (
        profile_revision_id
        if isinstance(profile_revision_id, uuid.UUID)
        else uuid.UUID(str(profile_revision_id))
    )
    return HypothesisAssessment(
        attackCatalogVersion=ATTACK_CATALOG_VERSION,
        telemetryCatalogVersion=TELEMETRY_CATALOG_VERSION,
        profileRevisionId=profile,
        profileDigest=profile_digest,
        able=AbleBlock.model_validate(section.get("able")),
        dataRequired=data_required,
        coverage=coverage,
        novelty=novelty,
        discriminators=tuple(Discriminator.model_validate(item) for item in discriminators),
        evidenceAtoms=tuple(EvidenceAtom.model_validate(item) for item in atoms),
        why=_text(section.get("why")),
        legitimateContrast=_text(section.get("legitimateContrast")),
        quality=quality,
        tenantFeasibility=coverage.status,
        score=score,
        modelScoreAudit=model_score_audit,
        precedentDigests=(),
    )


def _legacy_available(
    inventory_content: Mapping[str, Any], component: str
) -> tuple[bool, str]:
    """Legacy source-only availability check for UNKNOWN telemetry coverage."""
    target = normalize_source_token(component)
    if not target:
        return False, "NONE"
    matches: list[tuple[str, str]] = []
    for section in ("siem", "log_sources"):
        for item in _inventory_items(inventory_content, section):
            if (
                target in _source_tokens(item, with_name=True)
                and item.get("status_code") in _AVAILABLE_STATUS_CODES
            ):
                matches.append(
                    (
                        str(item.get("source") or ""),
                        str(item.get("name") or ""),
                    )
                )
    if not matches:
        return False, "NONE"
    source = sorted(matches)[0][0]
    return True, (source or "NONE")[:200]


def plan_v2_requirements(
    proposals: Sequence[Any],
    assessments: Sequence[HypothesisAssessment],
    inventory_content: Mapping[str, Any],
) -> V2PlanSpec:
    """Derive plan requirements, gaps and GO/CONDITIONAL/NO-GO feasibility."""
    requirements: list[PlanRequirementV2] = []
    gaps: list[str] = []
    for proposal, assessment in zip(proposals, assessments, strict=True):
        payload = _as_mapping(proposal)
        log_source_type = _text(payload.get("logSourceType"))[:200] or "NONE"
        if assessment.coverage.status == "UNKNOWN":
            available, source = _legacy_available(inventory_content, log_source_type)
            requirements.append(
                PlanRequirementV2(
                    dataComponent=log_source_type,
                    source=(source or "NONE")[:200],
                    available=available,
                    fields=(),
                )
            )
            if not available:
                gaps.append(log_source_type)
            continue
        for req in assessment.coverage.requirements:
            source = (req.matchedSource or "NONE")[:200]
            fields = tuple(req.requiredFields[:20])
            available = req.status in ("READY", "PARTIAL")
            requirements.append(
                PlanRequirementV2(
                    dataComponent=req.source[:200],
                    source=source,
                    available=available,
                    fields=fields,
                )
            )
            if req.status == "PARTIAL":
                for field in req.missingFields:
                    gaps.append(f"{req.source}:{field}")
            elif req.status == "BLOCKED":
                gaps.append(req.source)
    unique_gaps = tuple(sorted(set(gaps)))
    available_count = sum(1 for req in requirements if req.available)
    if not requirements or available_count == 0:
        feasibility: Literal["GO", "CONDITIONAL", "NO-GO"] = "NO-GO"
        conditions: tuple[str, ...] = ()
    elif unique_gaps:
        feasibility = "CONDITIONAL"
        conditions = tuple(sorted({f"PROVIDE_TELEMETRY:{gap}"[:200] for gap in unique_gaps}))
    else:
        feasibility = "GO"
        conditions = ()
    return V2PlanSpec(
        requirements=tuple(requirements),
        telemetryGaps=unique_gaps,
        feasibility=feasibility,
        conditions=conditions,
    )


def compose_starter_hunt(
    technique_id: str, story_methodology: str, atoms: Sequence[EvidenceAtom]
) -> StarterHunt:
    """Compose an English starter hunt from methodology and atom values only."""
    invisible = r"[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
    clean_methodology = re.sub(r"https?://\S+|www\.\S+", "", story_methodology)
    clean_methodology = re.sub(invisible, "", clean_methodology)
    values = [re.sub(invisible, "", atom.value) for atom in atoms]
    values = [value for value in values if value and not has_unsafe_text(value)][:5]
    intro = f"Starter hunt for {technique_id}: "
    body = f"{clean_methodology.strip()} Observed values: {', '.join(values)}."
    summary = f"{intro}{body}".strip()
    if len(summary) > 800:
        trimmed = summary[:800].rsplit(" ", 1)[0].rstrip(" ,;:")
        summary = trimmed or summary[:800]
    if not summary or has_unsafe_text(summary) or "Precedent:" in summary:
        summary = f"Starter hunt for {technique_id}: review the planned telemetry."
    return StarterHunt(summary=summary)


__all__ = [
    "ATTACK_CATALOG_VERSION",
    "NOVELTY_RULE_VERSION",
    "QUALITY_RULE_VERSION",
    "SCORE_RULE_VERSION",
    "TELEMETRY_CATALOG_VERSION",
    "V2PlanSpec",
    "assess_coverage",
    "assess_novelty",
    "assess_proposal",
    "assess_quality",
    "compose_starter_hunt",
    "extract_discriminators",
    "extract_evidence_atoms",
    "plan_v2_requirements",
    "score_assessment",
]
