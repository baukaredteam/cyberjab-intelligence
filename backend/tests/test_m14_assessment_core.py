"""M14-02: pure assessment core (atoms/shapes, quality, coverage, novelty, score).

Pure tests only: no database, no HTTP, no network, no LLM. All identifiers,
quotes, inventory records and ledger rows are synthetic.
"""

from __future__ import annotations

import copy
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.modules.harness.contracts import HypothesisProposalV2
from app.modules.harness.hypothesis_evaluation import (
    V2PlanSpec,
    assess_coverage,
    assess_novelty,
    assess_proposal,
    assess_quality,
    compose_starter_hunt,
    extract_discriminators,
    extract_evidence_atoms,
    plan_v2_requirements,
    score_assessment,
)
from app.modules.harness.shape_lexicon import (
    ATOM_KINDS,
    BANNED_SHAPE_CODES,
    CONTRAST_CUES,
    DISCRIMINATOR_CODES,
    NEGATIONS,
    NOVELTY_STOPWORDS,
    SHAPE_LEXICON_VERSION,
    WHY_PLACEHOLDERS,
    has_unsafe_text,
    matched_banned_shapes,
    normalize_text,
)
from app.modules.hunting.attack_catalog import ATTACK_CATALOG
from app.modules.hunting.attack_telemetry import lookup_telemetry
from app.modules.hunting.hypothesis_assessment import (
    ATTACK_CATALOG_VERSION,
    NOVELTY_RULE_VERSION,
    QUALITY_RULE_VERSION,
    SCORE_RULE_VERSION,
    TELEMETRY_CATALOG_VERSION,
    DataRequirement,
    EvidenceAtom,
    HypothesisAssessment,
    Novelty,
    RequirementCoverage,
    StarterHunt,
    TelemetryCoverage,
    WorkflowScore,
)
from tests.m8_llm_spy import socket_guard


def _uid(n: int) -> str:
    return str(uuid.UUID(f"00000000-0000-4000-8000-{n:012d}"))


CUSTOMER_ID = _uid(1)
RUN_ID = _uid(2)
REPORT_ID = _uid(3)
REPORT_REVISION_ID = _uid(4)
PROFILE_REVISION_ID = _uid(5)
INVENTORY_REVISION_ID = _uid(6)
REPORT_DIGEST = "ab" * 32
PROFILE_DIGEST = "cd" * 32
INVENTORY_DIGEST = "ef" * 32
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)

QUOTE = (
    "WINWORD.EXE spawned powershell.exe with -enc from "
    "C:\\Users\\alice\\AppData\\Temp\\dropper.bin and contacted cdn.example.net."
)
REGISTRY_QUOTE = (
    "The loader wrote HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run\\Updater "
    "and called CreateProcess with EventID=4688."
)
STATEMENT = (
    "Hunt for WINWORD.EXE spawning powershell.exe with -enc from "
    "C:\\Users\\alice\\AppData\\Temp\\dropper.bin and contacting cdn.example.net."
)
ATOM_FREE_STATEMENT = (
    "Investigate the reported behavior across the available telemetry "
    "using the quoted context and the documented escalation path."
)
HEX_CUSTOMER_ID = "aabbccdd-eeff-4000-8000-000000000001"
HEX_REPORT_ID = "aabbccdd-eeff-4000-8000-000000000002"
WHY = (
    "WINWORD.EXE spawning powershell.exe with -enc from an attachment gives "
    "analysts a concrete process ancestry signal for triage."
)
CONTRAST = (
    "Legitimate administrative automation does not spawn an encoded interpreter "
    "from a mail client."
)
ALLOWED = ("T1566.001", "T1059.001")


def _evidence(quotes: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    return [
        {
            "quote": quote,
            "reportRevisionId": REPORT_REVISION_ID,
            "reportDigest": REPORT_DIGEST,
            "verified": True,
        }
        for quote in quotes
    ]


def _grounded(
    text: str, basis: str = "QUOTE", indexes: tuple[int, ...] | None = None
) -> dict[str, Any]:
    if indexes is None:
        indexes = (0,) if basis == "QUOTE" else ()
    return {"text": text, "basis": basis, "quoteIndexes": list(indexes)}


def _draft(
    *,
    statement: str = STATEMENT,
    why: str = WHY,
    contrast: str = CONTRAST,
    quotes: tuple[str, ...] | list[str] = (QUOTE,),
    atoms: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None,
    discriminators: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None,
    able: dict[str, Any] | None = None,
    data_required: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None,
    related: tuple[str, ...] = (),
    technique_id: str = "T1566.001",
    extra_assessment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    evidence = _evidence(quotes)
    computed_atoms = [
        {"kind": atom.kind, "value": atom.value, "quoteIndex": atom.quoteIndex}
        for atom in extract_evidence_atoms(evidence)
    ]
    if atoms is None:
        atoms = computed_atoms
    if discriminators is None:
        discriminators = [
            {
                "code": disc.code,
                "statement": disc.statement,
                "atomIndexes": list(disc.atomIndexes),
            }
            for disc in extract_discriminators(evidence, tuple(computed_atoms))
        ]
    if able is None:
        able = {
            "actor": _grounded("WINWORD.EXE", "QUOTE", (0,)),
            "behavior": _grounded("WINWORD.EXE spawned powershell.exe with -enc", "QUOTE", (0,)),
            "location": _grounded("C:\\Users\\alice\\AppData\\Temp", "TEMPLATE"),
            "evidenceToLookFor": _grounded("powershell.exe with -enc", "QUOTE", (0,)),
        }
    assessment: dict[str, Any] = {
        "able": able,
        "why": why,
        "legitimateContrast": contrast,
        "evidenceAtoms": list(atoms),
        "discriminators": list(discriminators),
        "dataRequired": list(data_required) if data_required is not None else [],
    }
    if extra_assessment:
        assessment.update(extra_assessment)
    return {
        "schemaVersion": 2,
        "customerId": CUSTOMER_ID,
        "runId": RUN_ID,
        "reportId": REPORT_ID,
        "reportRevisionId": REPORT_REVISION_ID,
        "reportDigest": REPORT_DIGEST,
        "statement": statement,
        "techniqueId": technique_id,
        "logSourceType": "windows_sysmon",
        "evidence": evidence,
        "relatedTechniqueIds": list(related),
        "assessment": assessment,
    }


def _inventory(
    *,
    fields: tuple[tuple[str, str, str], ...] = (
        ("Image", "windows_sysmon", "verified"),
        ("CommandLine", "windows_sysmon", "verified"),
        ("ParentImage", "windows_sysmon", "verified"),
    ),
    log_sources: tuple[tuple[str, str, str], ...] = (
        ("Windows Sysmon", "windows_sysmon", "verified"),
    ),
) -> dict[str, Any]:
    return {
        "siem": [],
        "log_sources": [
            {
                "name": name,
                "scope": "customer",
                "source": source,
                "status_code": status,
            }
            for name, source, status in log_sources
        ],
        "fields": [
            {
                "name": name,
                "scope": "customer",
                "source": source,
                "status_code": status,
                "gap_reason": None,
            }
            for name, source, status in fields
        ],
    }


def _data_required(
    source: str = "windows_sysmon",
    fields: tuple[str, ...] = ("Image", "CommandLine", "ParentImage"),
) -> tuple[DataRequirement, ...]:
    return (DataRequirement(source=source, fields=fields, purpose="PROCESS"),)


def _coverage(
    status: str = "READY",
    *,
    requirements: tuple[Any, ...] | None = None,
    required_field_count: int = 3,
    matched_field_count: int = 3,
) -> TelemetryCoverage:
    if requirements is None:
        requirements = (
            RequirementCoverage(
                source="windows_sysmon",
                matchedSource="Windows Sysmon",
                requiredFields=("Image", "CommandLine", "ParentImage"),
                matchedFields=("Image", "CommandLine", "ParentImage")
                if matched_field_count == 3
                else ("Image", "CommandLine"),
                missingFields=() if matched_field_count == 3 else ("ParentImage",),
                status=status,
            ),
        )
    return TelemetryCoverage(
        status=status,
        inventoryRevisionId=uuid.UUID(INVENTORY_REVISION_ID),
        inventoryDigest=INVENTORY_DIGEST,
        requirements=requirements,
        requiredFieldCount=required_field_count,
        matchedFieldCount=matched_field_count,
        gapCodes=() if status == "READY" else ("MISSING_FIELD",),
    )


def _assessment(
    coverage: TelemetryCoverage | None = None,
    novelty: Novelty | None = None,
    data_required: tuple[DataRequirement, ...] | None = None,
) -> HypothesisAssessment:
    draft = _draft()
    section = draft["assessment"]
    cov = coverage or _coverage()
    nov = novelty or _novelty()
    return HypothesisAssessment(
        attackCatalogVersion=ATTACK_CATALOG_VERSION,
        telemetryCatalogVersion=TELEMETRY_CATALOG_VERSION,
        profileRevisionId=uuid.UUID(PROFILE_REVISION_ID),
        profileDigest=PROFILE_DIGEST,
        able=section["able"],
        dataRequired=data_required if data_required is not None else _data_required(),
        coverage=cov,
        novelty=nov,
        discriminators=section["discriminators"],
        evidenceAtoms=section["evidenceAtoms"],
        why=section["why"],
        legitimateContrast=section["legitimateContrast"],
        quality=assess_quality(
            draft,
            report_text=QUOTE,
            report_revision_id=REPORT_REVISION_ID,
            report_digest=REPORT_DIGEST,
            allowed_techniques=ALLOWED,
        ),
        tenantFeasibility=cov.status,
        score=score_assessment(cov, nov),
    )


def _novelty(similarity: float = 0.0, *, ids: tuple[str, ...] = ()) -> Novelty:
    return Novelty(
        maxSimilarity=similarity,
        lowNovelty=similarity >= 0.8,
        matchedHypothesisIds=ids,
    )


def _ledger_row(
    n: int,
    statement: str,
    *,
    customer_id: str = CUSTOMER_ID,
    report_id: str = _uid(900),
    technique_id: str = "T1566.001",
    created_at: datetime = NOW - timedelta(days=1),
) -> dict[str, Any]:
    return {
        "id": _uid(n),
        "customer_id": customer_id,
        "report_id": report_id,
        "technique_id": technique_id,
        "statement": statement,
        "created_at": created_at,
    }


def _failures(check: Any) -> set[str]:
    return {item.code for item in check.failures}


def _quality(
    draft: dict[str, Any], *, allowed_techniques: tuple[str, ...] = ALLOWED
) -> Any:
    return assess_quality(
        draft,
        report_text=" ".join(item["quote"] for item in draft["evidence"]),
        report_revision_id=REPORT_REVISION_ID,
        report_digest=REPORT_DIGEST,
        allowed_techniques=allowed_techniques,
    )


def _proposal_args(**overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "report_text": QUOTE,
        "report_revision_id": REPORT_REVISION_ID,
        "report_digest": REPORT_DIGEST,
        "allowed_techniques": ALLOWED,
        "profile_revision_id": uuid.UUID(PROFILE_REVISION_ID),
        "profile_digest": PROFILE_DIGEST,
        "inventory_content": _inventory(),
        "inventory_revision_id": uuid.UUID(INVENTORY_REVISION_ID),
        "inventory_digest": INVENTORY_DIGEST,
        "ledger_rows": [],
        "now": NOW,
    }
    args.update(overrides)
    return args


@pytest.mark.parametrize(
    ("quote", "expected_kind", "expected_value"),
    [
        (
            "Payload at C:\\Windows\\Temp\\agent.exe was created",
            "PATH",
            "C:\\Windows\\Temp\\agent.exe",
        ),
        (
            "Registry key HKLM\\SOFTWARE\\Run\\Updater was written",
            "REGISTRY",
            "HKLM\\SOFTWARE\\Run\\Updater",
        ),
        ("Launcher invoked with -enc and -nop flags", "COMMAND_FLAG", "-enc"),
        (
            "The dropper started powershell.exe from a macro",
            "PROCESS_OR_SERVICE",
            "powershell.exe",
        ),
        (
            "Module called CreateRemoteThread on a remote process",
            "API_OPERATION",
            "CreateRemoteThread",
        ),
        ("Beacon posted to updates.example.org over TLS", "HOST_OR_URL", "updates.example.org"),
        ("Attachment named invoice_final.pdf was opened", "FILE_OR_OBJECT", "invoice_final.pdf"),
        ("Telemetry showed CommandLine=whoami.exe /all", "EVENT_FIELD", "CommandLine"),
    ],
)
def test_atom_kinds_are_exact_substrings(
    quote: str, expected_kind: str, expected_value: str
) -> None:
    evidence = _evidence((quote,))
    atoms = extract_evidence_atoms(evidence)
    assert (expected_kind, expected_value) in {(a.kind, a.value) for a in atoms}
    assert all(0 <= a.quoteIndex < len(evidence) for a in atoms)
    assert all(a.value in evidence[a.quoteIndex]["quote"] for a in atoms)
    assert all(a.kind in ATOM_KINDS for a in atoms)


def test_atom_exclusions_and_deduplication() -> None:
    quote = (
        "T1566.001 suspicious login activity within 7 days and 24h; "
        "powershell cmd winword executed `hidden` with no observable value."
    )
    evidence = _evidence((quote,))
    values = {atom.value.casefold() for atom in extract_evidence_atoms(evidence)}
    for banned in (
        "t1566.001",
        "powershell",
        "cmd",
        "winword",
        "suspicious",
        "login",
        "activity",
        "7 days",
        "24h",
        "`hidden`",
    ):
        assert banned not in values
    repeated = _evidence(("powershell.exe and powershell.exe and PowerShell.EXE",))
    atoms = extract_evidence_atoms(repeated)
    assert len(atoms) == len({a.value.casefold().strip() for a in atoms}) == 1
    assert all(atom.value in repeated[atom.quoteIndex]["quote"] for atom in atoms)


def test_atoms_keep_valid_quote_index_across_multiple_quotes() -> None:
    evidence = _evidence(
        (
            "First quote mentioned CreateProcess.",
            "Second quote wrote HKLM\\SOFTWARE\\Run\\Updater.",
        )
    )
    atoms = extract_evidence_atoms(evidence)
    assert {a.quoteIndex for a in atoms} == {0, 1}
    assert all(a.value in evidence[a.quoteIndex]["quote"] for a in atoms)


def test_quality_positive_baseline() -> None:
    check = _quality(_draft())
    assert check.status == "PASS"
    assert check.failures == ()
    assert check.ruleVersion == QUALITY_RULE_VERSION


def test_quality_fabricated_atom_and_bad_quote_index() -> None:
    draft = _draft(
        atoms=[
            {"kind": "PATH", "value": "C:\\Windows\\System32\\evil.exe", "quoteIndex": 0},
            {"kind": "COMMAND_FLAG", "value": "-enc", "quoteIndex": 0},
        ]
    )
    assert "ATOM_NOT_IN_QUOTE" in _failures(_quality(draft))
    bad_index = _draft(
        atoms=[
            {"kind": "COMMAND_FLAG", "value": "-enc", "quoteIndex": 42},
            {"kind": "PROCESS_OR_SERVICE", "value": "powershell.exe", "quoteIndex": 0},
        ]
    )
    assert "ATOM_NOT_IN_QUOTE" in _failures(_quality(bad_index))


def test_quality_insufficient_distinct_atoms() -> None:
    draft = _draft(
        atoms=[
            {"kind": "COMMAND_FLAG", "value": "-enc", "quoteIndex": 0},
            {"kind": "COMMAND_FLAG", "value": "-enc", "quoteIndex": 0},
        ]
    )
    assert "INSUFFICIENT_ATOMS" in _failures(_quality(draft))
    with pytest.raises(PydanticValidationError):
        HypothesisAssessment.model_validate(
            {**_draft()["assessment"], "quality": _quality(draft), "coverage": _coverage(),
             "novelty": _novelty(), "score": score_assessment(_coverage(), _novelty())}
        )


def test_quality_discriminator_bounds_and_grounding() -> None:
    no_disc = _draft(discriminators=[])
    assert "MISSING_DISCRIMINATOR" in _failures(_quality(no_disc))
    weak = _draft(
        discriminators=[
            {"code": "PROCESS_ANCESTRY", "statement": "Ungrounded", "atomIndexes": [99]}
        ]
    )
    assert "WEAK_DISCRIMINATOR" in _failures(_quality(weak))
    too_many = _draft(
        discriminators=[
            {"code": "PROCESS_ANCESTRY", "statement": f"Signal {i}", "atomIndexes": [0]}
            for i in range(4)
        ]
    )
    assert "LENGTH_BOUND" in _failures(_quality(too_many))
    with pytest.raises(PydanticValidationError):
        HypothesisProposalV2.model_validate({**_draft(), "contentDigest": "a" * 64})


def test_quality_deterministic_failure_order() -> None:
    draft = _draft(
        statement="short",
        why="tiny",
        contrast="no cue here",
        atoms=[],
        discriminators=[],
        related=("T9999.001",),
    )
    check = _quality(draft)
    codes = [item.code for item in check.failures]
    assert codes == sorted(codes)
    assert [(item.code, item.field) for item in check.failures] == sorted(
        (item.code, item.field) for item in check.failures
    )
    assert _quality(draft) == check


BANNED_PHRASES: dict[str, tuple[str, str]] = {
    "FIRST_SEEN": ("first seen", "впервые увиден"),
    "NEW_INSTALL": ("newly installed", "недавно установлен"),
    "AUTHORIZED_TOOL": ("is this tool authorized", "разрешён ли инструмент"),
    "APPROVED_ROLLOUT": ("approved rollout", "исключить согласованный rollout"),
    "GENERIC_SUSPICIOUS_LOGIN": ("watch for suspicious logins", "подозрительные входы"),
    "IOC_ONLY": ("ioc only", "только индикаторы"),
    "TECHNIQUE_RESTATEMENT": ("check logs for T1566.001", "проверить логи на T1566.001"),
    "ADVISORY_SUMMARY": ("researchers found", "исследователи обнаружили"),
}


@pytest.mark.parametrize("code", BANNED_SHAPE_CODES)
@pytest.mark.parametrize(
    "field", ("statement", "able.behavior", "able.evidenceToLookFor", "discriminator.statement")
)
@pytest.mark.parametrize("language", ("en", "ru"))
def test_banned_shapes_trigger_on_signal_fields(
    code: str, field: str, language: str
) -> None:
    phrase = BANNED_PHRASES[code][0 if language == "en" else 1]
    draft = _draft(
        statement=ATOM_FREE_STATEMENT if code == "ADVISORY_SUMMARY" else STATEMENT
    )
    if field == "statement":
        base = ATOM_FREE_STATEMENT if code == "ADVISORY_SUMMARY" else STATEMENT
        draft["statement"] = f"{base} Observed: {phrase}."
    elif field == "able.behavior":
        draft["assessment"]["able"]["behavior"]["text"] = phrase
    elif field == "able.evidenceToLookFor":
        draft["assessment"]["able"]["evidenceToLookFor"]["text"] = phrase
    else:
        draft["assessment"]["discriminators"][0]["statement"] = phrase
    assert f"BANNED_SHAPE_{code}" in _failures(_quality(draft)), (code, field, language)


@pytest.mark.parametrize("code", BANNED_SHAPE_CODES)
@pytest.mark.parametrize("field", ("why", "legitimateContrast"))
def test_banned_shapes_do_not_trigger_on_why_or_contrast(code: str, field: str) -> None:
    phrase = BANNED_PHRASES[code][0]
    draft = _draft()
    if field == "why":
        draft["assessment"]["why"] = f"{WHY} Note: {phrase} in explanatory context."
    else:
        draft["assessment"]["legitimateContrast"] = (
            f"{CONTRAST} Even when {phrase} is discussed, the behavior differs."
        )
    assert not any(
        failure.startswith("BANNED_SHAPE_") for failure in _failures(_quality(draft))
    ), (code, field)


@pytest.mark.parametrize(
    "unsafe",
    (
        "http://evil.example/payload", "https://evil.example", "www.evil.example",
        "\u200b", "\u202e", "\ufeff",
    ),
)
def test_unsafe_text_codes(unsafe: str) -> None:
    draft = _draft(statement=f"{STATEMENT} Reference {unsafe}")
    assert "UNSAFE_TEXT" in _failures(_quality(draft))


def test_structural_banned_shapes() -> None:
    ioc = _draft(
        statement=(
            "Hunt only for hash "
            "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08."
        )
    )
    assert "BANNED_SHAPE_IOC_ONLY" in _failures(_quality(ioc))
    restatement = _draft(
        statement="Check logs for T1566.001 to investigate spearphishing attachment."
    )
    assert "BANNED_SHAPE_TECHNIQUE_RESTATEMENT" in _failures(_quality(restatement))
    advisory = _draft(
        statement="Researchers found a new advisory describing a campaign affecting enterprises."
    )
    assert "BANNED_SHAPE_ADVISORY_SUMMARY" in _failures(_quality(advisory))


def test_lexicon_contracts() -> None:
    assert SHAPE_LEXICON_VERSION == "shape-lexicon-v1"
    assert len(BANNED_SHAPE_CODES) == 8
    assert len(set(BANNED_SHAPE_CODES)) == 8
    assert len(ATOM_KINDS) == 8
    assert len(DISCRIMINATOR_CODES) == 9
    assert NOVELTY_STOPWORDS
    assert WHY_PLACEHOLDERS
    assert CONTRAST_CUES and NEGATIONS


@pytest.mark.parametrize("why", ("x" * 79, "x" * 421, "why this matters because " + WHY[26:]))
def test_weak_why(why: str) -> None:
    assert "WEAK_WHY" in _failures(_quality(_draft(why=why)))


def test_why_without_atom_is_weak() -> None:
    why = (
        "Analysts should review the surrounding process telemetry carefully "
        "because the reported behavior is considered relevant."
    )
    assert len(why) >= 80
    assert "WEAK_WHY" in _failures(_quality(_draft(why=why)))


@pytest.mark.parametrize(
    "why",
    (
        WHY[:80],
        f"{WHY}{'x' * (420 - len(WHY))}",
        WHY,
    ),
)
def test_why_boundaries_pass(why: str) -> None:
    assert 80 <= len(why) <= 420
    assert "WEAK_WHY" not in _failures(_quality(_draft(why=why)))


@pytest.mark.parametrize(
    "contrast",
    ("x" * 19, "y" * 421, "Legitimate administrative automation spawns this interpreter.",
     "Administrative automation does not spawn this interpreter."),
)
def test_missing_legitimate_contrast(contrast: str) -> None:
    assert "MISSING_LEGITIMATE_CONTRAST" in _failures(_quality(_draft(contrast=contrast)))


def _contrast_of_length(length: int) -> str:
    prefix = "Legitimate automation does not perform this action"
    return f"{prefix} {'x' * (length - len(prefix) - 1)}"[:length]


@pytest.mark.parametrize(
    "contrast", ("Legitimate not here!", _contrast_of_length(420), CONTRAST)
)
def test_contrast_boundaries_pass(contrast: str) -> None:
    assert 20 <= len(contrast) <= 420
    assert "MISSING_LEGITIMATE_CONTRAST" not in _failures(_quality(_draft(contrast=contrast)))


def test_attack_primary_and_related_rules() -> None:
    not_in_brief = _draft(technique_id="T1053.005")
    assert "TECHNIQUE_NOT_IN_BRIEF" in _failures(_quality(not_in_brief))
    unknown = _draft(technique_id="T9999.001")
    assert "ATTACK_ID_UNKNOWN" in _failures(_quality(unknown))
    inactive = _draft(technique_id="T1099")
    assert "ATTACK_ID_INACTIVE" in _failures(_quality(inactive, allowed_techniques=("T1099",)))
    assert "ATTACK_ID_UNKNOWN" in _failures(_quality(_draft(related=("T9999.001",))))
    assert "RELATED_TECHNIQUE_UNGROUNDED" in _failures(_quality(_draft(related=("T1059.001",))))
    assert "RELATED_TECHNIQUE_UNGROUNDED" in _failures(_quality(_draft(related=("T1566.001",))))
    assert "RELATED_TECHNIQUE_UNGROUNDED" in _failures(
        _quality(_draft(related=("T1059.001", "T1059.001")))
    )
    assert "RELATED_TECHNIQUE_UNGROUNDED" in _failures(
        _quality(_draft(related=("T1059.001",) * 4))
    )


def test_related_grounded_in_verified_quote_passes() -> None:
    quote = f"{QUOTE} Related technique T1059.001 appears here too."
    draft = _draft(quotes=(quote,), related=("T1059.001",))
    assert not _failures(_quality(draft))
    assert ATTACK_CATALOG.lookup("T1059.001") is not None
    assert lookup_telemetry("T1566.001") is not None


@pytest.mark.parametrize("field", ("behavior", "evidenceToLookFor"))
def test_able_quote_fields_require_quote_basis(field: str) -> None:
    able = _draft()["assessment"]["able"]
    able[field] = _grounded("non quoted behavior", "TEMPLATE")
    assert "UNGROUNDED_ABLE" in _failures(_quality(_draft(able=able)))
    able[field] = _grounded("non quoted behavior", "QUOTE", (99,))
    assert "UNGROUNDED_ABLE" in _failures(_quality(_draft(able=able)))


@pytest.mark.parametrize("field", ("actor", "location"))
def test_able_context_fields_allow_non_quote_basis(field: str) -> None:
    able = _draft()["assessment"]["able"]
    able[field] = _grounded("tenant-context value", "TENANT_CONTEXT")
    assert "UNGROUNDED_ABLE" not in _failures(_quality(_draft(able=able)))
    able[field] = _grounded("WINWORD.EXE", "QUOTE", (0,))
    assert "UNGROUNDED_ABLE" not in _failures(_quality(_draft(able=able)))


def test_able_text_length_bound() -> None:
    able = _draft()["assessment"]["able"]
    able["behavior"]["text"] = "x" * 501
    assert "LENGTH_BOUND" in _failures(_quality(_draft(able=able)))


def test_quality_pin_and_verification_codes() -> None:
    draft = _draft()
    draft["evidence"][0]["verified"] = False
    draft["evidence"][0]["reportDigest"] = "00" * 32
    draft["evidence"][0]["reportRevisionId"] = _uid(999)
    assert {"UNVERIFIED_EVIDENCE", "REPORT_PIN_MISMATCH"} <= _failures(_quality(draft))


def test_coverage_full_ready() -> None:
    data_required = _data_required()
    before = copy.deepcopy(data_required)
    coverage = assess_coverage(
        data_required,
        _inventory(),
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert coverage.status == "READY"
    assert coverage.requiredFieldCount == 3
    assert coverage.matchedFieldCount == 3
    assert coverage.gapCodes == ()
    req = coverage.requirements[0]
    assert req.matchedSource == "Windows Sysmon"
    assert req.matchedFields == ("Image", "CommandLine", "ParentImage")
    assert req.missingFields == ()
    assert data_required == before


def test_coverage_missing_field_is_partial() -> None:
    inventory = _inventory(fields=(("Image", "windows_sysmon", "verified"),
                                   ("CommandLine", "windows_sysmon", "verified")))
    coverage = assess_coverage(
        _data_required(),
        inventory,
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert coverage.status == "PARTIAL"
    assert coverage.gapCodes == ("MISSING_FIELD",)
    assert coverage.requirements[0].missingFields == ("ParentImage",)
    assert coverage.matchedFieldCount == 2


def test_coverage_declared_only_is_blocked() -> None:
    inventory = _inventory(
        fields=tuple((name, "windows_sysmon", "declared")
                     for name in ("Image", "CommandLine", "ParentImage")),
        log_sources=(("Windows Sysmon", "windows_sysmon", "declared"),),
    )
    coverage = assess_coverage(
        _data_required(),
        inventory,
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert coverage.status == "BLOCKED"
    assert "DECLARED_ONLY" in coverage.gapCodes
    assert coverage.requirements[0].matchedSource is None
    assert coverage.requirements[0].matchedFields == ()
    assert coverage.requirements[0].missingFields == ("Image", "CommandLine", "ParentImage")


def test_coverage_same_field_name_in_other_source_does_not_match() -> None:
    inventory = _inventory(
        fields=(("Image", "other_source", "verified"),),
        log_sources=(("Windows Sysmon", "windows_sysmon", "verified"),),
    )
    coverage = assess_coverage(
        _data_required("windows_sysmon", ("Image",)),
        inventory,
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert coverage.status == "PARTIAL"
    assert coverage.gapCodes == ("MISSING_FIELD",)
    assert coverage.requirements[0].missingFields == ("Image",)


def test_coverage_alias_and_scope_normalization() -> None:
    inventory = _inventory(
        fields=(("Image", "MICROSOFT_SYSMON", "source_sampled"),),
        log_sources=(("Sysmon", "Sysmon", "source_sampled"),),
    )
    coverage = assess_coverage(
        _data_required("windows_sysmon", ("Image",)),
        inventory,
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert coverage.status == "READY"
    assert coverage.requirements[0].matchedSource == "Sysmon"
    assert coverage.requirements[0].matchedFields == ("Image",)


def test_coverage_empty_fields_and_empty_inventory() -> None:
    empty_fields_req = _data_required("windows_sysmon", ())
    ready = assess_coverage(
        empty_fields_req,
        _inventory(),
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert ready.status == "READY"
    assert ready.requiredFieldCount == 0
    blocked = assess_coverage(
        _data_required(),
        {"siem": [], "log_sources": [], "fields": []},
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert blocked.status == "BLOCKED"
    assert "MISSING_SOURCE" in blocked.gapCodes


def test_coverage_unknown_for_empty_data_required() -> None:
    coverage = assess_coverage(
        (),
        _inventory(),
        inventory_revision_id=uuid.UUID(INVENTORY_REVISION_ID),
        inventory_digest=INVENTORY_DIGEST,
    )
    assert coverage.status == "UNKNOWN"
    assert coverage.gapCodes == ("UNKNOWN_CATALOG",)
    assert coverage.requirements == ()
    assert coverage.requiredFieldCount == coverage.matchedFieldCount == 0


def test_novelty_exact_jaccard_and_half_up() -> None:
    statement = "alpha bravo charlie delta"
    rows = [
        _ledger_row(1, "alpha bravo charlie echo"),  # 3/5 = 0.600
        _ledger_row(2, "alpha bravo charlie delta epsilon foxtrot golf hotel"),  # 4/8 = 0.500
    ]
    result = assess_novelty(
        statement,
        customer_id=CUSTOMER_ID,
        report_id=REPORT_ID,
        technique_id="T1566.001",
        ledger_rows=rows,
        now=NOW,
    )
    assert result.maxSimilarity == 0.6
    assert result.matchedHypothesisIds == (_uid(1),)
    assert result.lowNovelty is False
    assert result.corpus == "TENANT_HUNTING_LEDGER"
    assert result.windowDays == 180
    assert result.threshold == 0.8
    assert NOVELTY_RULE_VERSION == "m14-novelty-v1"

    long_row = " ".join([f"k{i:03d}" for i in range(13)] + ["alpha", "bravo", "charlie"])
    rounded = assess_novelty(
        "alpha bravo charlie",
        customer_id=CUSTOMER_ID,
        report_id=REPORT_ID,
        technique_id="T1566.001",
        ledger_rows=[_ledger_row(3, long_row)],
        now=NOW,
    )
    assert rounded.maxSimilarity == 0.188  # 3/16 = 0.1875 HALF_UP


def test_novelty_filters_tenant_technique_report_and_window() -> None:
    statement = "alpha bravo charlie delta"
    exact_match = statement
    rows = [
        _ledger_row(1, exact_match, customer_id=_uid(77)),
        _ledger_row(2, exact_match, technique_id="T1059.001"),
        _ledger_row(3, exact_match, report_id=REPORT_ID),
        _ledger_row(4, exact_match, created_at=NOW - timedelta(days=181)),
        _ledger_row(5, exact_match, created_at=NOW + timedelta(days=1)),
        _ledger_row(6, exact_match, created_at=NOW - timedelta(days=180)),
        _ledger_row(7, exact_match, created_at=NOW),
    ]
    result = assess_novelty(
        statement,
        customer_id=CUSTOMER_ID,
        report_id=REPORT_ID,
        technique_id="T1566.001",
        ledger_rows=rows,
        now=NOW,
    )
    assert result.maxSimilarity == 1.0
    assert result.lowNovelty is True
    assert result.matchedHypothesisIds == (_uid(6), _uid(7))


def test_novelty_threshold_boundaries_and_top_five() -> None:
    statement = " ".join(f"t{i:02d}" for i in range(4))
    at_boundary = [_ledger_row(1, "t00 t01 t02 t03 extra")]
    assert assess_novelty(
        statement, customer_id=CUSTOMER_ID, report_id=REPORT_ID,
        technique_id="T1566.001", ledger_rows=at_boundary, now=NOW,
    ).lowNovelty is True
    many = " ".join(f"t{i:02d}" for i in range(15))
    below = [_ledger_row(10 + i, f"{many} x0{i} x1{i} x2{i} x3{i}") for i in range(6)]
    result = assess_novelty(
        many, customer_id=CUSTOMER_ID, report_id=REPORT_ID,
        technique_id="T1566.001", ledger_rows=below, now=NOW,
    )
    assert result.maxSimilarity == 0.789  # 15/19
    assert result.lowNovelty is False

    same = [_ledger_row(30 + i, statement) for i in range(6)]
    top = assess_novelty(
        statement, customer_id=CUSTOMER_ID, report_id=REPORT_ID,
        technique_id="T1566.001", ledger_rows=same, now=NOW,
    )
    assert top.matchedHypothesisIds == tuple(sorted(_uid(30 + i) for i in range(5)))
    empty = assess_novelty(
        statement, customer_id=CUSTOMER_ID, report_id=REPORT_ID,
        technique_id="T1566.001", ledger_rows=[], now=NOW,
    )
    assert empty.maxSimilarity == 0.0
    assert empty.matchedHypothesisIds == ()


def test_score_table() -> None:
    ready = _coverage("READY")
    assert score_assessment(ready, _novelty(0.0)) == WorkflowScore(
        value=100, band="HIGH",
        components={"relevance": 20.0, "coverage": 55.0, "novelty": 25.0},
        reasons=("RELEVANCE_G0_MATCH=20", "COVERAGE=READY", "NOVELTY_MAX_SIMILARITY=0.000"),
    )
    assert score_assessment(ready, _novelty(0.2)).value == 95
    assert score_assessment(ready, _novelty(0.8)).value == 80
    assert score_assessment(ready, _novelty(0.8)).reasons[-1] == "LOW_NOVELTY_WARNING"
    assert score_assessment(ready, _novelty(1.0)).value == 75
    assert score_assessment(ready, _novelty(1.0)).band == "HIGH"
    assert score_assessment(_coverage("BLOCKED"), _novelty(0.0)).components.coverage == 0.0
    assert score_assessment(_coverage("UNKNOWN"), _novelty(0.0)).components.coverage == 0.0
    assert score_assessment(_coverage("BLOCKED"), _novelty(0.0)).value == 45
    assert score_assessment(_coverage("BLOCKED"), _novelty(0.0)).band == "MEDIUM"


def test_score_partial_half_up_and_boundaries() -> None:
    reqs = (
        RequirementCoverage(
            source="windows_sysmon", matchedSource="Windows Sysmon",
            requiredFields=("Image", "CommandLine", "ParentImage", "User"),
            matchedFields=("Image", "CommandLine"),
            missingFields=("ParentImage", "User"), status="PARTIAL",
        ),
        RequirementCoverage(
            source="proxy", matchedSource="Proxy",
            requiredFields=("src_ip", "url"),
            matchedFields=(),
            missingFields=("src_ip", "url"), status="PARTIAL",
        ),
    )
    partial = _coverage("PARTIAL", requirements=reqs, required_field_count=6, matched_field_count=2)
    # sourceCoverage=1, fieldCoverage=2/6=1/3, coverage=55*(0.3+0.7/3)=29.33, novelty=25
    score = score_assessment(partial, _novelty(0.0))
    assert score.components.coverage == 29.33
    assert score.value == 74  # 20 + 29.33 + 25 = 74.33 -> 74 MEDIUM
    assert score.band == "MEDIUM"

    half_up = score_assessment(partial, _novelty(0.090))
    # 20 + 29.33 + 22.75 = 72.08 -> 72
    assert half_up.value == 72

    req_half = (
        RequirementCoverage(
            source="windows_sysmon", matchedSource="Windows Sysmon",
            requiredFields=("Image", "CommandLine", "ParentImage", "User"),
            matchedFields=("Image", "CommandLine"),
            missingFields=("ParentImage", "User"), status="PARTIAL",
        ),
    )
    cov_half = _coverage("PARTIAL", requirements=req_half,
                         required_field_count=4, matched_field_count=2)
    exact_half = score_assessment(cov_half, _novelty(0.090))
    # coverage=55*(0.3+0.35)=35.75, novelty=25*(1-0.09)=22.75 -> 78.5 HALF_UP=79
    assert exact_half.components.coverage == 35.75
    assert exact_half.components.novelty == 22.75
    assert exact_half.value == 79
    below_75 = score_assessment(cov_half, _novelty(0.251))
    # 20 + 35.75 + 18.73 = 74.48 -> 74 MEDIUM
    assert below_75.value == 74
    assert below_75.band == "MEDIUM"
    below_45 = score_assessment(_coverage("BLOCKED"), _novelty(0.021))
    assert below_45.value == 44
    assert below_45.band == "LOW"
    assert score_assessment(cov_half, _novelty(0.090), model_score_audit=0) == exact_half
    assert score_assessment(cov_half, _novelty(0.090), model_score_audit=100) == exact_half
    with pytest.raises(ValueError):
        score_assessment(cov_half, _novelty(0.0), model_score_audit=101)
    assert SCORE_RULE_VERSION == "m14-score-v1"


def test_assess_proposal_full_and_deterministic() -> None:
    draft = _draft(
        data_required=tuple(
            {"source": spec.source, "fields": list(spec.fields), "purpose": spec.purpose}
            for spec in lookup_telemetry("T1566.001").requirements
        )
    )
    args = _proposal_args(model_score_audit=100)
    with socket_guard():
        first = assess_proposal(draft, **args)
        second = assess_proposal(draft, **args)
    assert first == second
    assert first.attackCatalogVersion == ATTACK_CATALOG_VERSION
    assert first.telemetryCatalogVersion == TELEMETRY_CATALOG_VERSION
    assert str(first.profileRevisionId) == PROFILE_REVISION_ID
    assert first.profileDigest == PROFILE_DIGEST
    assert first.tenantFeasibility == first.coverage.status == "READY"
    assert first.quality.status == "PASS"
    assert first.score.calculatedBy == "CODE"
    assert first.score.value == 100
    assert first.modelScoreAudit == 100
    assert first.precedentDigests == ()
    assert len(first.evidenceAtoms) >= 2
    assert len(first.discriminators) >= 1


def test_assess_proposal_unknown_technique_and_no_atoms_fail_closed() -> None:
    args = _proposal_args(allowed_techniques=("T1105",))
    draft = _draft(technique_id="T1105")
    result = assess_proposal(draft, **args)
    assert result.dataRequired == ()
    assert result.coverage.status == result.tenantFeasibility == "UNKNOWN"
    assert result.score.components.coverage == 0.0
    assert result.quality.status == "PASS"

    bad = _draft(atoms=[])
    with pytest.raises(PydanticValidationError):
        assess_proposal(bad, **args)


def test_extract_discriminators_are_grounded() -> None:
    evidence = _evidence((QUOTE, REGISTRY_QUOTE))
    atoms = extract_evidence_atoms(evidence)
    discs = extract_discriminators(evidence, atoms)
    assert 1 <= len(discs) <= 3
    assert all(d.code in DISCRIMINATOR_CODES for d in discs)
    assert all(1 <= len(d.atomIndexes) <= 10 for d in discs)
    assert all(max(d.atomIndexes) < len(atoms) for d in discs)
    assert all(d.statement for d in discs)
    assert extract_discriminators(evidence, ()) == ()


def test_plan_spec_ready_partial_blocked_unknown() -> None:
    proposal = {
        "techniqueId": "T1566.001",
        "logSourceType": "windows_sysmon",
    }
    ready_req = RequirementCoverage(
        source="windows_sysmon", matchedSource="Windows Sysmon",
        requiredFields=("Image",), matchedFields=("Image",), missingFields=(), status="READY",
    )
    partial_req = RequirementCoverage(
        source="proxy", matchedSource="Proxy",
        requiredFields=("src_ip", "url"), matchedFields=("src_ip",),
        missingFields=("url",), status="PARTIAL",
    )
    blocked_req = RequirementCoverage(
        source="windows_sysmon", matchedSource=None,
        requiredFields=("Image",), matchedFields=(), missingFields=("Image",), status="BLOCKED",
    )
    ready_assessment = _assessment(
        _coverage("READY", requirements=(ready_req,), required_field_count=1, matched_field_count=1)
    )
    partial_assessment = _assessment(
        _coverage(
            "PARTIAL", requirements=(partial_req,), required_field_count=2, matched_field_count=1
        )
    )
    spec = plan_v2_requirements(
        [proposal, proposal],
        [ready_assessment, partial_assessment],
        _inventory(),
    )
    assert isinstance(spec, V2PlanSpec)
    assert spec.feasibility == "CONDITIONAL"
    assert spec.telemetryGaps == ("proxy:url",)
    assert spec.conditions == ("PROVIDE_TELEMETRY:proxy:url",)
    assert len(spec.requirements) == 2
    assert spec.requirements[0].fields == ("Image",)
    assert spec.requirements[1].fields == ("src_ip", "url")
    assert all(req.available for req in spec.requirements)

    blocked_cov = _coverage(
        "BLOCKED", requirements=(blocked_req,), required_field_count=1, matched_field_count=0
    )
    blocked = plan_v2_requirements(
        [proposal], [_assessment(blocked_cov)], _inventory()
    )
    assert blocked.feasibility == "NO-GO"
    assert blocked.telemetryGaps == ("windows_sysmon",)
    assert blocked.conditions == ()
    assert not blocked.requirements[0].available

    empty = plan_v2_requirements([], [], _inventory())
    assert empty.feasibility == "NO-GO"
    assert empty.requirements == ()

    unknown_cov = _coverage(
        "UNKNOWN", requirements=(), required_field_count=0, matched_field_count=0
    )
    unknown = plan_v2_requirements(
        [proposal], [_assessment(unknown_cov, data_required=())], _inventory()
    )
    assert unknown.feasibility == "GO"
    assert unknown.telemetryGaps == ()
    assert len(unknown.requirements) == 1
    assert unknown.requirements[0].fields == ()
    assert unknown.requirements[0].available is True
    unknown_absent = plan_v2_requirements(
        [{**proposal, "logSourceType": "missing_log_source"}],
        [_assessment(unknown_cov, data_required=())],
        _inventory(),
    )
    assert unknown_absent.feasibility == "NO-GO"
    assert unknown_absent.telemetryGaps == ("missing_log_source",)
    assert unknown_absent.conditions == ()


def test_compose_starter_hunt() -> None:
    atoms = extract_evidence_atoms(_evidence((QUOTE,)))
    methodology = "Review process ancestry for WINWORD.EXE spawning powershell.exe."
    hunt = compose_starter_hunt("T1566.001", methodology, atoms)
    assert isinstance(hunt, StarterHunt)
    assert 1 <= len(hunt.summary) <= 800
    assert methodology in hunt.summary
    assert "T1566.001" in hunt.summary
    assert any(atom.value in hunt.summary for atom in atoms)
    assert "http://" not in hunt.summary
    assert "https://" not in hunt.summary
    assert "www." not in hunt.summary
    assert "Precedent:" not in hunt.summary

    long_hunt = compose_starter_hunt("T1566.001", "word " * 600, atoms)
    assert len(long_hunt.summary) <= 800
    assert not long_hunt.summary.endswith(" ")


def test_length_bound_on_optional_assessment_sections() -> None:
    draft = _draft(
        extra_assessment={
            "dataRequired": [
                {"source": "windows_sysmon", "fields": ["Image"], "purpose": "PROCESS"}
            ] * 6,
            "coverage": {"requirements": [{}] * 6, "gapCodes": [f"G{i}" for i in range(11)]},
            "score": {"reasons": [f"R{i}" for i in range(11)]},
        }
    )
    assert "LENGTH_BOUND" in _failures(_quality(draft))
    too_long_field = _draft(
        data_required=(
            {"source": "windows_sysmon", "fields": ["1InvalidField"], "purpose": "PROCESS"},
        )
    )
    assert "LENGTH_BOUND" in _failures(_quality(too_long_field))


def test_plan_spec_gap_sorting_uniqueness_and_condition_prefix() -> None:
    reqs = (
        RequirementCoverage(
            source="proxy", matchedSource="Proxy",
            requiredFields=("url", "method"), matchedFields=("url",),
            missingFields=("method",), status="PARTIAL",
        ),
        RequirementCoverage(
            source="windows_sysmon", matchedSource=None,
            requiredFields=("Image",), matchedFields=(),
            missingFields=("Image",), status="BLOCKED",
        ),
    )
    coverage = _coverage(
        "PARTIAL", requirements=reqs, required_field_count=3, matched_field_count=1
    )
    spec = plan_v2_requirements(
        [{"logSourceType": "windows_sysmon"}], [_assessment(coverage)], _inventory()
    )
    assert spec.feasibility == "CONDITIONAL"
    assert spec.telemetryGaps == ("proxy:method", "windows_sysmon")
    assert spec.conditions == (
        "PROVIDE_TELEMETRY:proxy:method",
        "PROVIDE_TELEMETRY:windows_sysmon",
    )
    assert [req.fields for req in spec.requirements] == [("url", "method"), ("Image",)]


def test_new_modules_are_pure() -> None:
    root = Path(__file__).resolve().parents[1] / "app" / "modules" / "harness"
    forbidden = (
        "sqlalchemy", "httpx", "requests", "urllib", "aiohttp", "socket",
        "psycopg", "cloud_model_adapter", "memory.",
    )
    for name in ("shape_lexicon.py", "hypothesis_evaluation.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert not any(token in text for token in forbidden), name
    with socket_guard():
        from app.modules.harness import hypothesis_evaluation, shape_lexicon

        assert shape_lexicon.SHAPE_LEXICON_VERSION == "shape-lexicon-v1"
        assert callable(hypothesis_evaluation.assess_proposal)


def _quality_with_report_text(
    draft: dict[str, Any], report_text: str, *, allowed_techniques: tuple[str, ...] = ALLOWED
) -> Any:
    return assess_quality(
        draft,
        report_text=report_text,
        report_revision_id=REPORT_REVISION_ID,
        report_digest=REPORT_DIGEST,
        allowed_techniques=allowed_techniques,
    )


@pytest.mark.parametrize("report_text", ("", "   "))
def test_quality_empty_report_text_fails_unverified_evidence(report_text: str) -> None:
    check = _quality_with_report_text(_draft(), report_text)
    assert "UNVERIFIED_EVIDENCE" in _failures(check)
    assert check.status == "FAIL"


@pytest.mark.parametrize("quote", ("", "   "))
def test_quality_blank_quote_fails_unverified_evidence(quote: str) -> None:
    draft = _draft()
    draft["evidence"][0]["quote"] = quote
    assert "UNVERIFIED_EVIDENCE" in _failures(_quality(draft))


@pytest.mark.parametrize(
    "phrase",
    ("researchers found", "new campaign", "advisory",
     "исследователи обнаружили", "новая кампания"),
)
def test_advisory_phrase_with_grounded_atoms_is_not_banned(phrase: str) -> None:
    draft = _draft(statement=f"{STATEMENT} Related context: {phrase} from the report.")
    assert _quality(draft).status == "PASS"


@pytest.mark.parametrize(
    "phrase",
    ("researchers found", "new campaign", "advisory",
     "исследователи обнаружили", "новая кампания"),
)
def test_advisory_summary_without_atoms_is_banned(phrase: str) -> None:
    draft = _draft(
        statement=f"{ATOM_FREE_STATEMENT} Summary: {phrase} affecting enterprise environments."
    )
    assert "BANNED_SHAPE_ADVISORY_SUMMARY" in _failures(_quality(draft))


@pytest.mark.parametrize(
    ("obfuscated", "normalized", "code"),
    (
        ("first\u2011seen", "first-seen", "FIRST_SEEN"),
        ("first\u2013seen", "first-seen", "FIRST_SEEN"),
        ("first\u2212seen", "first-seen", "FIRST_SEEN"),
        ("\uff46\uff49\uff52\uff53\uff54 \uff53\uff45\uff45\uff4e", "first seen", "FIRST_SEEN"),
        ("authoriz\u0301ed here", "authorized here", "AUTHORIZED_TOOL"),
    ),
)
def test_banned_shapes_survive_unicode_obfuscation(
    obfuscated: str, normalized: str, code: str
) -> None:
    assert normalize_text(obfuscated) == normalized
    assert has_unsafe_text(obfuscated) is False
    assert code in matched_banned_shapes(obfuscated)
    draft = _draft()
    draft["assessment"]["able"]["behavior"]["text"] = obfuscated
    assert f"BANNED_SHAPE_{code}" in _failures(_quality(draft))


@pytest.mark.parametrize(
    "field",
    ("statement", "able.behavior", "able.evidenceToLookFor", "discriminator.statement"),
)
def test_banned_shape_failure_field_matches_signal_source(field: str) -> None:
    draft = _draft()
    if field == "statement":
        draft["statement"] = f"{STATEMENT} First seen in the report."
    elif field == "able.behavior":
        draft["assessment"]["able"]["behavior"]["text"] = "first seen"
    elif field == "able.evidenceToLookFor":
        draft["assessment"]["able"]["evidenceToLookFor"]["text"] = "first seen"
    else:
        draft["assessment"]["discriminators"][0]["statement"] = "first seen"
    failures = [item for item in _quality(draft).failures if item.code == "BANNED_SHAPE_FIRST_SEEN"]
    assert [item.field for item in failures] == [field]


def test_novelty_normalizes_uuid_case_and_ignores_missing_ids() -> None:
    statement = "alpha bravo charlie delta"
    row = _ledger_row(
        11, statement, customer_id=HEX_CUSTOMER_ID.upper(), report_id=_uid(900).upper()
    )
    result = assess_novelty(
        statement,
        customer_id=uuid.UUID(HEX_CUSTOMER_ID),
        report_id=uuid.UUID(REPORT_ID),
        technique_id="t1566.001",
        ledger_rows=[row],
        now=NOW,
    )
    assert result.maxSimilarity == 1.0
    assert result.matchedHypothesisIds == (_uid(11),)

    same_report = _ledger_row(12, statement, report_id=HEX_REPORT_ID.upper())
    excluded = assess_novelty(
        statement,
        customer_id=uuid.UUID(HEX_CUSTOMER_ID),
        report_id=uuid.UUID(HEX_REPORT_ID),
        technique_id="T1566.001",
        ledger_rows=[same_report],
        now=NOW,
    )
    assert excluded.maxSimilarity == 0.0
    assert excluded.matchedHypothesisIds == ()

    no_id = _ledger_row(13, statement)
    no_id["id"] = None
    without_id = assess_novelty(
        statement,
        customer_id=CUSTOMER_ID,
        report_id=REPORT_ID,
        technique_id="T1566.001",
        ledger_rows=[no_id],
        now=NOW,
    )
    assert without_id.maxSimilarity == 1.0
    assert without_id.matchedHypothesisIds == ()


def test_related_deprecated_technique_is_inactive() -> None:
    assert ATTACK_CATALOG.lookup("T1026") is not None
    check = _quality(_draft(related=("T1026",)))
    assert "ATTACK_ID_INACTIVE" in _failures(check)
    assert any(
        item.code == "ATTACK_ID_INACTIVE" and item.field == "relatedTechniqueIds"
        for item in check.failures
    )


def test_compose_starter_hunt_strips_link_and_precedent_injection() -> None:
    atoms = extract_evidence_atoms(_evidence((QUOTE,)))
    methodology = (
        "Review process ancestry for WINWORD.EXE; see https://evil.example/payload "
        "or www.evil.example and Precedent: prior case with \u200b invisible text."
    )
    hunt = compose_starter_hunt("T1566.001", methodology, atoms)
    assert 1 <= len(hunt.summary) <= 800
    assert "https://" not in hunt.summary
    assert "www." not in hunt.summary
    assert "Precedent:" not in hunt.summary
    assert "\u200b" not in hunt.summary

    injected = (
        EvidenceAtom(kind="PATH", value="https://evil.example/payload", quoteIndex=0),
        EvidenceAtom(kind="PROCESS_OR_SERVICE", value="Precedent: prior case", quoteIndex=0),
    )
    clean = compose_starter_hunt("T1566.001", "Review process ancestry.", injected)
    assert "https://" not in clean.summary
    assert "Precedent:" not in clean.summary


def test_plan_spec_conditions_truncate_to_200() -> None:
    long_field = "F" * 100
    req = RequirementCoverage.model_construct(
        source="s" * 150,
        matchedSource="Proxy",
        requiredFields=(long_field,),
        matchedFields=(),
        missingFields=(long_field,),
        status="PARTIAL",
    )
    coverage = TelemetryCoverage.model_construct(
        status="PARTIAL",
        inventoryRevisionId=uuid.UUID(INVENTORY_REVISION_ID),
        inventoryDigest=INVENTORY_DIGEST,
        requirements=(req,),
        requiredFieldCount=100,
        matchedFieldCount=0,
        gapCodes=("MISSING_FIELD",),
    )
    assessment = HypothesisAssessment.model_construct(coverage=coverage)
    spec = plan_v2_requirements(
        [{"logSourceType": "windows_sysmon"}], [assessment], _inventory()
    )
    assert spec.feasibility == "CONDITIONAL"
    assert len(spec.conditions) == 1
    assert len(spec.conditions[0]) == 200
    assert spec.conditions[0].startswith("PROVIDE_TELEMETRY:")
