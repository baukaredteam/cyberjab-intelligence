"""M14-01: v2 contracts, v2 digest, pinned ATT&CK v20.2 catalog and telemetry catalog.

Pure tests only: no database, no HTTP, no network. All identifiers and texts are
synthetic. v1 golden digests below were captured on base commit f896be9.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.modules.harness.contracts import (
    HuntCardView,
    HuntCardViewV2,
    HuntPlan,
    HuntPlanV2,
    HypothesisProposal,
    HypothesisProposalBatch,
    HypothesisProposalV2,
    PlanRequirementV2,
    canonical_body,
    digest_body,
    seal_hypothesis_proposal,
    seal_hypothesis_proposal_v2,
)
from app.modules.harness.gates import parse_hypothesis_batch
from app.modules.hunting.attack_catalog import (
    ATTACK_CATALOG,
    AttackCatalog,
    AttackCatalogIntegrityError,
    AttackTechnique,
    load_attack_catalog,
)
from app.modules.hunting.attack_telemetry import (
    ATTACK_TELEMETRY,
    ATTACK_TELEMETRY_VERSION,
    TelemetryCatalogIntegrityError,
    TelemetryField,
    TelemetrySourceSpec,
    TelemetryTechniqueSpec,
    lookup_telemetry,
    normalize_source_token,
    validate_telemetry_catalog,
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
    ExactFieldName,
    GroundedText,
    HypothesisAssessment,
    Novelty,
    QualityCheck,
    QualityFailure,
    RequirementCoverage,
    ScoreComponents,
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
PROPOSAL_ARTIFACT_ID = _uid(7)
PLAN_ARTIFACT_ID = _uid(8)
QUERY_ARTIFACT_ID = _uid(9)
CARD_ID = _uid(10)
REPORT_DIGEST = "ab" * 32
PROFILE_DIGEST = "cd" * 32
INVENTORY_DIGEST = "ef" * 32
CARD_DIGEST = "11" * 32

# Captured by running the v1 contracts on base commit f896be9.
V1_PROPOSAL_CONTENT_DIGEST = (
    "66fa564b6e16eb73af7c78ecf9413943a879989f5ed7ca0410bb24d7e70b3585"
)
V1_PROPOSAL_DIGEST = "b2e31dfd4015137be5a3ca7f4a316c77c996818c7a96660152c993c1454f4312"
V1_BATCH_DIGEST = "e9160f754ac9793f8c43ea1f23bd2b7dbcd378f33688902bb993bce0ae344f7d"
V1_PLAN_DIGEST = "f5cddc0515cf60dc39ac751c80a559dde016cdf7741c80fef2e02b2762750249"
V1_VIEW_DIGEST = "09d020403212c81c27812d46ccf634847e267dd3e14c77f48c9a4d78ee568f38"

QUOTE = "The attachment spawned powershell.exe with -enc from WINWORD.EXE."
STATEMENT = (
    "Monitor process ancestry where WINWORD.EXE spawns powershell.exe "
    "with an encoded command from a mail attachment."
)
WHY = (
    "WINWORD.EXE spawning powershell.exe with encoded commands gives analysts "
    "a concrete process ancestry signal for triage."
)
CONTRAST = (
    "Signed administrative automation does not spawn an encoded interpreter "
    "from a mail client."
)

V1_KEYS_NOT_IN_V2 = {
    "assessment",
    "starterHunt",
    "relatedTechniqueIds",
    "tenantFeasibility",
}


def _v1_proposal_payload(*, run_id: str = RUN_ID) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": CUSTOMER_ID,
        "runId": run_id,
        "reportId": REPORT_ID,
        "reportRevisionId": REPORT_REVISION_ID,
        "reportDigest": REPORT_DIGEST,
        "statement": (
            "Monitor Windows process ancestry for WINWORD.EXE spawning PowerShell "
            "with encoded commands from phishing attachments."
        ),
        "techniqueId": "T1566.001",
        "logSourceType": "windows_sysmon",
        "evidence": [
            {
                "quote": QUOTE,
                "reportRevisionId": REPORT_REVISION_ID,
                "reportDigest": REPORT_DIGEST,
                "verified": True,
            }
        ],
        "alternatives": [
            "A legitimate macro-enabled document may spawn the same interpreter."
        ],
        "expectedMalicious": "WINWORD.EXE spawning powershell.exe with an encoded command.",
        "expectedBenign": (
            "A signed office automation script spawning a known administration binary."
        ),
        "disproofCriterion": "No such process ancestry appears in the pinned telemetry window.",
        "admiraltyProposal": {
            "sourceReliability": "B",
            "informationCredibility": "2",
            "confidence": "MODERATE",
        },
        "rubric": {
            "score": 12,
            "dimensions": {
                "Specificity": 2,
                "Testability": 3,
                "Falsifiability": 3,
                "Relevance": 2,
                "PyramidLevel": 2,
            },
            "reasons": ["Synthetic fixture"],
            "convention": "WORKFLOW_NOT_PROBABILITY",
        },
    }


def _card_payload(*, report_id: str = REPORT_ID) -> dict[str, Any]:
    return {
        "id": CARD_ID,
        "customerId": CUSTOMER_ID,
        "reportId": report_id,
        "reportDigest": REPORT_DIGEST,
        "techniqueId": "T1566.001",
        "logSourceType": "windows_sysmon",
        "statement": (
            "Monitor Windows process ancestry for WINWORD.EXE spawning PowerShell "
            "with encoded commands from phishing attachments."
        ),
        "evidence": [
            {
                "quote": QUOTE,
                "reportRevisionId": REPORT_REVISION_ID,
                "reportDigest": REPORT_DIGEST,
                "verified": True,
            }
        ],
        "admiralty": {
            "sourceReliability": "B",
            "informationCredibility": "2",
            "confidence": "MODERATE",
        },
        "aqlDraft": {
            "query": "SELECT * FROM events WHERE Image = 'powershell.exe'",
            "mapping": [
                {
                    "sigmaField": "Image",
                    "qradarField": "Image",
                    "source": "DETERMINISTIC",
                }
            ],
            "staticCheck": "PASS",
            "note": "Synthetic draft.",
        },
        "status": "PROPOSED",
        "note": None,
        "linkedCustomerId": None,
        "linkedAsset": None,
        "contentDigest": CARD_DIGEST,
        "createdAt": "2026-12-30T10:00:00Z",
    }


def _v1_batch_payload() -> dict[str, Any]:
    sealed = seal_hypothesis_proposal(_v1_proposal_payload())
    return {
        "schemaVersion": 1,
        "customerId": CUSTOMER_ID,
        "runId": RUN_ID,
        "proposals": [sealed.model_dump(mode="json")],
        "reworkRound": 0,
        "reviewNote": None,
    }


def _v1_plan_payload() -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": CUSTOMER_ID,
        "runId": RUN_ID,
        "hypothesisRef": {
            "artifactId": PROPOSAL_ARTIFACT_ID,
            "digest": V1_BATCH_DIGEST,
        },
        "inventoryRevisionId": INVENTORY_REVISION_ID,
        "scope": {"assets": ["asset-a"], "segments": [], "exclusions": []},
        "window": {
            "start": "2026-12-23T10:00:00Z",
            "end": "2026-12-30T10:00:00Z",
            "retentionBound": "2026-09-23T10:00:00Z",
        },
        "requirements": [
            {
                "dataComponent": "windows_sysmon",
                "available": True,
                "source": "windows_sysmon",
            }
        ],
        "telemetryGaps": [],
        "feasibility": "GO",
        "conditions": [],
        "stories": [
            {
                "id": "story-1",
                "techniqueId": "T1566.001",
                "proposalContentDigest": V1_PROPOSAL_CONTENT_DIGEST,
                "methodology": "Review process ancestry in the pinned window.",
                "expectedMalicious": "Office parent spawning an encoded interpreter.",
                "expectedBenign": "Signed administrative automation.",
            }
        ],
        "validationPlan": "Inspect process creation events for the pinned week.",
        "intelQuestion": (
            "Does the report describe a phishing attachment leading to encoded PowerShell?"
        ),
        "reworkRound": 0,
        "reviewNote": None,
    }


def _v1_view_payload() -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": CUSTOMER_ID,
        "runId": RUN_ID,
        "card": _card_payload(),
        "planRef": {"artifactId": PLAN_ARTIFACT_ID, "digest": V1_PLAN_DIGEST},
        "queryRef": {"artifactId": QUERY_ARTIFACT_ID, "digest": CARD_DIGEST},
        "reworkRound": 0,
        "reviewNote": None,
    }


_BASE_ASSESSMENT: dict[str, Any] = {
    "attackCatalogVersion": ATTACK_CATALOG_VERSION,
    "telemetryCatalogVersion": TELEMETRY_CATALOG_VERSION,
    "profileRevisionId": PROFILE_REVISION_ID,
    "profileDigest": PROFILE_DIGEST,
    "able": {
        "actor": {
            "text": "An unattributed mail sender",
            "quoteIndexes": [],
            "basis": "TEMPLATE",
        },
        "behavior": {
            "text": "WINWORD.EXE spawns powershell.exe with an encoded command.",
            "quoteIndexes": [0],
            "basis": "QUOTE",
        },
        "location": {
            "text": "Windows endpoint process creation events",
            "quoteIndexes": [],
            "basis": "TENANT_CONTEXT",
        },
        "evidenceToLookFor": {
            "text": "Process creation where the parent image is WINWORD.EXE.",
            "quoteIndexes": [0],
            "basis": "QUOTE",
        },
    },
    "dataRequired": [
        {
            "source": "windows_sysmon",
            "fields": ["ParentImage", "Image", "CommandLine"],
            "purpose": "PROCESS",
        }
    ],
    "coverage": {
        "status": "READY",
        "inventoryRevisionId": INVENTORY_REVISION_ID,
        "inventoryDigest": INVENTORY_DIGEST,
        "requirements": [
            {
                "source": "windows_sysmon",
                "matchedSource": "windows_sysmon",
                "requiredFields": ["ParentImage", "Image", "CommandLine"],
                "matchedFields": ["ParentImage", "Image", "CommandLine"],
                "missingFields": [],
                "status": "READY",
            }
        ],
        "requiredFieldCount": 3,
        "matchedFieldCount": 3,
        "gapCodes": [],
    },
    "novelty": {
        "maxSimilarity": 0.0,
        "threshold": 0.8,
        "lowNovelty": False,
        "matchedHypothesisIds": [],
        "windowDays": 180,
        "corpus": "TENANT_HUNTING_LEDGER",
    },
    "discriminators": [
        {
            "code": "PROCESS_ANCESTRY",
            "statement": "Office parent spawns an encoded interpreter within seconds.",
            "atomIndexes": [0],
        }
    ],
    "evidenceAtoms": [
        {"kind": "PROCESS_OR_SERVICE", "value": "WINWORD.EXE", "quoteIndex": 0},
        {"kind": "PATH", "value": "powershell.exe", "quoteIndex": 0},
    ],
    "why": WHY,
    "legitimateContrast": CONTRAST,
    "quality": {
        "status": "PASS",
        "ruleVersion": QUALITY_RULE_VERSION,
        "failures": [],
    },
    "tenantFeasibility": "READY",
    "score": {
        "value": 100,
        "band": "HIGH",
        "components": {"relevance": 20.0, "coverage": 55.0, "novelty": 25.0},
        "ruleVersion": SCORE_RULE_VERSION,
        "calculatedBy": "CODE",
        "reasons": [
            "RELEVANCE_G0_MATCH=20",
            "COVERAGE=READY",
            "NOVELTY_MAX_SIMILARITY=0.000",
        ],
    },
    "modelScoreAudit": None,
    "precedentDigests": [],
}


def _assessment_payload() -> dict[str, Any]:
    return copy.deepcopy(_BASE_ASSESSMENT)


def _v2_payload(*, assessment: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "schemaVersion": 2,
        "customerId": CUSTOMER_ID,
        "runId": RUN_ID,
        "reportId": REPORT_ID,
        "reportRevisionId": REPORT_REVISION_ID,
        "reportDigest": REPORT_DIGEST,
        "statement": STATEMENT,
        "techniqueId": "T1566.001",
        "logSourceType": "windows_sysmon",
        "evidence": [
            {
                "quote": QUOTE,
                "reportRevisionId": REPORT_REVISION_ID,
                "reportDigest": REPORT_DIGEST,
                "verified": True,
            }
        ],
        "alternatives": ["A signed office macro may spawn the same interpreter."],
        "expectedMalicious": "WINWORD.EXE spawning powershell.exe with an encoded command.",
        "expectedBenign": "A signed office automation script spawning a known admin binary.",
        "disproofCriterion": "No matching process ancestry in the pinned telemetry window.",
        "admiraltyProposal": {
            "sourceReliability": "B",
            "informationCredibility": "2",
            "confidence": "MODERATE",
        },
        "rubric": {
            "score": 12,
            "dimensions": {
                "Specificity": 2,
                "Testability": 3,
                "Falsifiability": 3,
                "Relevance": 2,
                "PyramidLevel": 2,
            },
            "reasons": ["Synthetic fixture"],
            "convention": "WORKFLOW_NOT_PROBABILITY",
        },
        "relatedTechniqueIds": [],
        "assessment": _assessment_payload() if assessment is None else assessment,
    }


def _v2_sealed() -> HypothesisProposalV2:
    return seal_hypothesis_proposal_v2(_v2_payload())


def _minimal_assessment_payload() -> dict[str, Any]:
    """Schema-valid assessment omitting every field that carries a default."""
    payload = _assessment_payload()
    payload.pop("modelScoreAudit")
    payload.pop("precedentDigests")
    for field in ("actor", "location"):
        payload["able"][field].pop("quoteIndexes")
    payload["dataRequired"][0].pop("fields")
    coverage = payload["coverage"]
    coverage.pop("gapCodes")
    coverage["requirements"][0].pop("matchedSource")
    coverage["requirements"][0].pop("missingFields")
    novelty = payload["novelty"]
    for field in ("threshold", "matchedHypothesisIds", "windowDays", "corpus"):
        novelty.pop(field)
    for field in ("ruleVersion", "failures"):
        payload["quality"].pop(field)
    for field in ("ruleVersion", "calculatedBy", "reasons"):
        payload["score"].pop(field)
    return payload


def _minimal_v2_payload() -> dict[str, Any]:
    """Schema-valid v2 proposal omitting every field that carries a default."""
    payload = _v2_payload(assessment=_minimal_assessment_payload())
    for field in (
        "schemaVersion",
        "relatedTechniqueIds",
        "alternatives",
        "expectedMalicious",
        "expectedBenign",
        "disproofCriterion",
    ):
        payload.pop(field)
    return payload


def _fill(prefix: str, length: int) -> str:
    return (prefix + "x" * length)[:length]


def _max_v2_payload() -> dict[str, Any]:
    """Largest schema-valid v2 proposal under the tightened contract bounds."""
    payload = _v2_payload()
    payload["statement"] = "s" * 600
    payload["logSourceType"] = "l" * 200
    payload["alternatives"] = ["a" * 500] * 10
    payload["expectedMalicious"] = "m" * 2000
    payload["expectedBenign"] = "b" * 2000
    payload["disproofCriterion"] = "d" * 2000
    payload["evidence"] = [
        {
            "quote": "q" * 2000,
            "reportRevisionId": REPORT_REVISION_ID,
            "reportDigest": REPORT_DIGEST,
            "verified": True,
        }
        for _ in range(5)
    ]
    payload["relatedTechniqueIds"] = ["T1059.001", "T1053.005", "T1071.001"]
    payload["rubric"]["reasons"] = [_fill(f"RR{i}_", 200) for i in range(20)]
    assessment = payload["assessment"]
    assessment["attackCatalogVersion"] = "A" * 100
    assessment["telemetryCatalogVersion"] = "t" * 100
    assessment["why"] = "w" * 420
    assessment["legitimateContrast"] = "c" * 420
    assessment["able"] = {
        field: {
            "text": "t" * 500,
            "quoteIndexes": list(range(10)),
            "basis": "QUOTE",
        }
        for field in ("actor", "behavior", "location", "evidenceToLookFor")
    }
    assessment["dataRequired"] = [
        {
            "source": _fill(f"source{i}_", 80),
            "fields": [_fill(f"R{i}F{j}_", 100) for j in range(10)],
            "purpose": "PROCESS",
        }
        for i in range(5)
    ]
    assessment["coverage"]["requirements"] = [
        {
            "source": _fill(f"covsrc{i}_", 80),
            "matchedSource": "m" * 200,
            "requiredFields": [_fill(f"C{i}R{j}_", 100) for j in range(10)],
            "matchedFields": [_fill(f"C{i}M{j}_", 100) for j in range(10)],
            "missingFields": [_fill(f"C{i}X{j}_", 100) for j in range(10)],
            "status": "PARTIAL",
        }
        for i in range(5)
    ]
    assessment["coverage"]["status"] = "PARTIAL"
    assessment["tenantFeasibility"] = "PARTIAL"
    assessment["coverage"]["requiredFieldCount"] = 50
    assessment["coverage"]["matchedFieldCount"] = 50
    assessment["coverage"]["gapCodes"] = [_fill(f"GAP{i}_", 200) for i in range(10)]
    assessment["evidenceAtoms"] = [
        {"kind": "EVENT_FIELD", "value": _fill(f"ATOM{i}_", 500), "quoteIndex": 0}
        for i in range(8)
    ]
    assessment["discriminators"] = [
        {
            "code": "PROCESS_ANCESTRY",
            "statement": "d" * 300,
            "atomIndexes": list(range(10)),
        }
        for _ in range(3)
    ]
    assessment["quality"] = {
        "status": "FAIL",
        "ruleVersion": "m14-quality-v1",
        "failures": [
            {"code": "C" * 100, "field": "F" * 200, "detail": "D" * 300}
            for _ in range(10)
        ],
    }
    assessment["score"]["reasons"] = ["R" * 200 for _ in range(10)]
    assessment["modelScoreAudit"] = 100
    assessment["novelty"]["matchedHypothesisIds"] = [
        _fill(f"H{i}_", 128) for i in range(5)
    ]
    assessment["precedentDigests"] = ["ab" * 32, "cd" * 32, "ef" * 32]
    return payload


def _assert_invalid(model: Any, payload: Any) -> None:
    with pytest.raises(PydanticValidationError):
        model.model_validate(payload)


def _deep_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(key)
            keys |= _deep_keys(item)
    elif isinstance(value, list):
        for item in value:
            keys |= _deep_keys(item)
    return keys


def test_v1_proposal_batch_plan_card_view_roundtrip_and_golden_digests() -> None:
    sealed = seal_hypothesis_proposal(_v1_proposal_payload())
    assert sealed.schemaVersion == 1
    assert sealed.contentDigest == V1_PROPOSAL_CONTENT_DIGEST
    assert digest_body(sealed) == V1_PROPOSAL_DIGEST
    assert (
        hashlib.sha256(canonical_body(sealed).encode("utf-8")).hexdigest()
        == V1_PROPOSAL_DIGEST
    )
    assert HypothesisProposal.model_validate(sealed.model_dump(mode="json")) == sealed
    assert not (_deep_keys(sealed.model_dump(mode="json")) & V1_KEYS_NOT_IN_V2)

    batch = HypothesisProposalBatch.model_validate(_v1_batch_payload())
    assert batch.schemaVersion == 1
    assert len(batch.proposals) == 1
    assert type(batch.proposals[0]) is HypothesisProposal
    assert digest_body(batch) == V1_BATCH_DIGEST
    assert HypothesisProposalBatch.model_validate(batch.model_dump(mode="json")) == batch
    assert not (_deep_keys(batch.model_dump(mode="json")) & V1_KEYS_NOT_IN_V2)

    plan = HuntPlan.model_validate(_v1_plan_payload())
    assert plan.schemaVersion == 1
    assert digest_body(plan) == V1_PLAN_DIGEST
    assert HuntPlan.model_validate(plan.model_dump(mode="json")) == plan
    assert not (_deep_keys(plan.model_dump(mode="json")) & {"fields"})

    view = HuntCardView.model_validate(_v1_view_payload())
    assert view.schemaVersion == 1
    assert digest_body(view) == V1_VIEW_DIGEST
    assert HuntCardView.model_validate(view.model_dump(mode="json")) == view
    assert not (_deep_keys(view.model_dump(mode="json")) & V1_KEYS_NOT_IN_V2)

    # v1 batch keeps schemaVersion=1 as its default when omitted.
    raw_batch = _v1_batch_payload()
    raw_batch.pop("schemaVersion")
    defaulted = HypothesisProposalBatch.model_validate(raw_batch)
    assert defaulted.schemaVersion == 1
    assert digest_body(defaulted) == V1_BATCH_DIGEST


def test_v1_batch_proposals_parse_through_existing_parse_hypothesis_batch() -> None:
    batch = HypothesisProposalBatch.model_validate(_v1_batch_payload())
    artifact = {
        "body": batch.model_dump(mode="json"),
        "digest": digest_body(batch),
    }
    parsed = parse_hypothesis_batch(artifact)
    assert parsed == batch
    assert type(parsed.proposals[0]) is HypothesisProposal

    v2_batch = HypothesisProposalBatch.model_validate(
        {
            "schemaVersion": 2,
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [_v2_sealed().model_dump(mode="json")],
        }
    )
    parsed_v2 = parse_hypothesis_batch(
        {"body": v2_batch.model_dump(mode="json"), "digest": digest_body(v2_batch)}
    )
    assert parsed_v2 == v2_batch
    assert parsed_v2.schemaVersion == 2
    assert type(parsed_v2.proposals[0]) is HypothesisProposalV2


def test_v2_seal_roundtrip_is_deterministic_and_run_id_independent() -> None:
    payload = _v2_payload()
    sealed = seal_hypothesis_proposal_v2(payload)
    assert isinstance(sealed, HypothesisProposalV2)
    assert sealed.schemaVersion == 2
    assert sealed.relatedTechniqueIds == ()
    assert isinstance(sealed.assessment, HypothesisAssessment)

    dumped = sealed.model_dump(mode="json")
    assert HypothesisProposalV2.model_validate(dumped) == sealed
    assert (
        HypothesisProposalV2.model_validate_json(sealed.model_dump_json()) == sealed
    )
    digest_base = {
        key: value for key, value in dumped.items() if key not in {"contentDigest", "runId"}
    }
    assert sealed.contentDigest == digest_body(digest_base)
    assert sealed.model_dump(mode="json")["contentDigest"] == sealed.contentDigest

    resealed = seal_hypothesis_proposal_v2(dumped)
    assert resealed == sealed
    assert resealed.contentDigest == sealed.contentDigest
    assert seal_hypothesis_proposal_v2(payload).contentDigest == sealed.contentDigest

    # A stale/forged contentDigest input is ignored and recomputed.
    forged = {**payload, "contentDigest": "0" * 64}
    assert seal_hypothesis_proposal_v2(forged).contentDigest == sealed.contentDigest

    # Another run id does not change the content digest...
    other_run = seal_hypothesis_proposal_v2({**payload, "runId": _uid(999)})
    assert other_run.contentDigest == sealed.contentDigest
    assert other_run.runId == uuid.UUID(_uid(999))
    assert digest_body(other_run) != digest_body(sealed)

    # ...while content fields do.
    other_statement = seal_hypothesis_proposal_v2(
        {**payload, "statement": STATEMENT + " Extra."}
    )
    assert other_statement.contentDigest != sealed.contentDigest

    # schemaVersion defaults to 2 and is present in the dump.
    no_version = {key: value for key, value in payload.items() if key != "schemaVersion"}
    defaulted = seal_hypothesis_proposal_v2(no_version)
    assert defaulted.schemaVersion == 2
    assert defaulted.model_dump(mode="json")["schemaVersion"] == 2


def test_v2_seal_populates_defaults_before_digest_and_is_stable() -> None:
    minimal = _minimal_v2_payload()
    sealed = seal_hypothesis_proposal_v2(minimal)
    assert sealed.schemaVersion == 2
    assert sealed.relatedTechniqueIds == ()
    assert sealed.alternatives == ()
    assert sealed.expectedMalicious == ""
    assert sealed.expectedBenign == ""
    assert sealed.disproofCriterion == ""

    assessment = sealed.assessment
    assert assessment.modelScoreAudit is None
    assert assessment.precedentDigests == ()
    assert assessment.able.actor.quoteIndexes == ()
    assert assessment.able.location.quoteIndexes == ()
    assert assessment.dataRequired[0].fields == ()
    assert assessment.coverage.requirements[0].matchedSource is None
    assert assessment.coverage.requirements[0].missingFields == ()
    assert assessment.coverage.gapCodes == ()
    assert assessment.novelty.threshold == 0.8
    assert assessment.novelty.windowDays == 180
    assert assessment.novelty.corpus == "TENANT_HUNTING_LEDGER"
    assert assessment.novelty.matchedHypothesisIds == ()
    assert assessment.quality.ruleVersion == QUALITY_RULE_VERSION
    assert assessment.quality.failures == ()
    assert assessment.score.ruleVersion == SCORE_RULE_VERSION
    assert assessment.score.calculatedBy == "CODE"
    assert assessment.score.reasons == ()

    body = sealed.model_dump(mode="json")
    assert sealed.contentDigest == digest_body(
        {key: value for key, value in body.items() if key not in {"contentDigest", "runId"}}
    )
    assert HypothesisProposalV2.model_validate(body) == sealed
    assert HypothesisProposalV2.model_validate_json(sealed.model_dump_json()) == sealed

    # Repeated seal is deterministic and re-sealing the dump is idempotent.
    assert seal_hypothesis_proposal_v2(minimal) == sealed
    assert seal_hypothesis_proposal_v2(body) == sealed
    assert seal_hypothesis_proposal_v2(body).contentDigest == sealed.contentDigest

    # Spelling out the defaults produces the same bytes and digest.
    explicit = copy.deepcopy(minimal)
    explicit.update(
        {
            "schemaVersion": 2,
            "relatedTechniqueIds": [],
            "alternatives": [],
            "expectedMalicious": "",
            "expectedBenign": "",
            "disproofCriterion": "",
        }
    )
    explicit_assessment = explicit["assessment"]
    explicit_assessment["modelScoreAudit"] = None
    explicit_assessment["precedentDigests"] = []
    explicit_assessment["able"]["actor"]["quoteIndexes"] = []
    explicit_assessment["able"]["location"]["quoteIndexes"] = []
    explicit_assessment["dataRequired"][0]["fields"] = []
    explicit_assessment["coverage"]["gapCodes"] = []
    explicit_assessment["coverage"]["requirements"][0]["matchedSource"] = None
    explicit_assessment["coverage"]["requirements"][0]["missingFields"] = []
    explicit_assessment["novelty"].update(
        {
            "threshold": 0.8,
            "windowDays": 180,
            "corpus": "TENANT_HUNTING_LEDGER",
            "matchedHypothesisIds": [],
        }
    )
    explicit_assessment["quality"].update(
        {"ruleVersion": QUALITY_RULE_VERSION, "failures": []}
    )
    explicit_assessment["score"].update(
        {"ruleVersion": SCORE_RULE_VERSION, "calculatedBy": "CODE", "reasons": []}
    )
    explicit_sealed = seal_hypothesis_proposal_v2(explicit)
    assert explicit_sealed == sealed
    assert explicit_sealed.contentDigest == sealed.contentDigest
    assert explicit_sealed.model_dump(mode="json") == body

    # Each independently omittable defaulted field may be omitted on its own
    # and still seals (25 paths from this fixture; coverage defaults coupled to
    # count invariants, and QUOTE forces behavior/evidenceToLookFor indexes).
    optional_paths: tuple[tuple[Any, ...], ...] = (
        ("schemaVersion",),
        ("relatedTechniqueIds",),
        ("alternatives",),
        ("expectedMalicious",),
        ("expectedBenign",),
        ("disproofCriterion",),
        ("rubric", "reasons"),
        ("rubric", "convention"),
        ("assessment", "modelScoreAudit"),
        ("assessment", "precedentDigests"),
        ("assessment", "quality", "ruleVersion"),
        ("assessment", "quality", "failures"),
        ("assessment", "score", "ruleVersion"),
        ("assessment", "score", "calculatedBy"),
        ("assessment", "score", "reasons"),
        ("assessment", "coverage", "gapCodes"),
        ("assessment", "coverage", "requirements", 0, "matchedSource"),
        ("assessment", "coverage", "requirements", 0, "missingFields"),
        ("assessment", "able", "actor", "quoteIndexes"),
        ("assessment", "able", "location", "quoteIndexes"),
        ("assessment", "dataRequired", 0, "fields"),
        ("assessment", "novelty", "matchedHypothesisIds"),
        ("assessment", "novelty", "threshold"),
        ("assessment", "novelty", "windowDays"),
        ("assessment", "novelty", "corpus"),
    )
    for path in optional_paths:
        candidate = copy.deepcopy(_v2_payload())
        target: Any = candidate
        for key in path[:-1]:
            target = target[key]
        target.pop(path[-1])
        omitted = seal_hypothesis_proposal_v2(candidate)
        assert seal_hypothesis_proposal_v2(candidate).contentDigest == omitted.contentDigest
        assert seal_hypothesis_proposal_v2(omitted.model_dump(mode="json")) == omitted

    # A different runId still leaves the content digest untouched.
    other_run = seal_hypothesis_proposal_v2({**minimal, "runId": _uid(999)})
    assert other_run.contentDigest == sealed.contentDigest
    assert other_run.runId == uuid.UUID(_uid(999))

    # Missing required fields and invariant violations still fail closed.
    missing_run = copy.deepcopy(minimal)
    missing_run.pop("runId")
    with pytest.raises(PydanticValidationError):
        seal_hypothesis_proposal_v2(missing_run)
    bad_counts = copy.deepcopy(minimal)
    bad_counts["assessment"]["coverage"]["requiredFieldCount"] = 99
    with pytest.raises(PydanticValidationError):
        seal_hypothesis_proposal_v2(bad_counts)


def test_v2_digest_covers_assessment_pins_rules_and_all_fields() -> None:
    sealed = _v2_sealed()
    base = sealed.model_dump(mode="json")

    mutations: list[tuple[str, Any]] = []

    def mutated(path: tuple[str, ...], value: Any) -> tuple[str, dict[str, Any]]:
        candidate = copy.deepcopy(base)
        target: Any = candidate
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        return ".".join(path), candidate

    mutations.append(mutated(("statement",), STATEMENT + " Updated."))
    mutations.append(mutated(("assessment", "why"), WHY + " Updated."))
    mutations.append(
        mutated(("assessment", "attackCatalogVersion"), "attack-enterprise-20.1")
    )
    mutations.append(
        mutated(("assessment", "telemetryCatalogVersion"), "attack-telemetry-v0")
    )
    mutations.append(
        mutated(("assessment", "profileRevisionId"), _uid(501))
    )
    mutations.append(mutated(("assessment", "profileDigest"), "12" * 32))
    mutations.append(
        mutated(("assessment", "coverage", "inventoryRevisionId"), _uid(502))
    )
    mutations.append(
        mutated(("assessment", "coverage", "inventoryDigest"), "34" * 32)
    )
    mutations.append(
        mutated(
            ("assessment", "score", "reasons"),
            ["RELEVANCE_G0_MATCH=20", "COVERAGE=READY", "NOVELTY_MAX_SIMILARITY=0.000", "X"],
        )
    )
    mutations.append(mutated(("assessment", "novelty", "maxSimilarity"), 0.25))
    mutations.append(mutated(("relatedTechniqueIds",), ["T1059.001"]))
    mutations.append(mutated(("assessment", "able", "behavior", "text"), "Changed text."))
    atom_mutation = copy.deepcopy(base)
    atom_mutation["assessment"]["evidenceAtoms"][0]["value"] = "WINWORD.EXE "
    mutations.append(("assessment.evidenceAtoms.0.value", atom_mutation))
    mutations.append(
        mutated(
            ("assessment", "evidenceAtoms"),
            base["assessment"]["evidenceAtoms"][:1],
        )
    )
    mutations.append(mutated(("assessment", "quality", "ruleVersion"), "m14-quality-v2"))
    mutations.append(mutated(("assessment", "score", "ruleVersion"), "m14-score-v2"))
    mutations.append(mutated(("assessment", "score", "calculatedBy"), "MODEL"))
    mutations.append(mutated(("assessment", "score", "value"), 99))

    assert len(mutations) == 18
    for _label, candidate in mutations:
        with pytest.raises(PydanticValidationError):
            HypothesisProposalV2.model_validate(candidate)
    assert sealed.contentDigest == digest_body(
        {k: v for k, v in base.items() if k not in {"contentDigest", "runId"}}
    )


def test_batch_homogeneity_and_size_limits() -> None:
    v1_proposal = seal_hypothesis_proposal(_v1_proposal_payload())
    v2_proposal = _v2_sealed()

    v2_batch = HypothesisProposalBatch.model_validate(
        {
            "schemaVersion": 2,
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [v2_proposal.model_dump(mode="json")],
        }
    )
    assert v2_batch.schemaVersion == 2
    assert type(v2_batch.proposals[0]) is HypothesisProposalV2

    # Empty v2 and v1 batches are valid.
    for version in (1, 2):
        empty = HypothesisProposalBatch.model_validate(
            {
                "schemaVersion": version,
                "customerId": CUSTOMER_ID,
                "runId": RUN_ID,
                "proposals": [],
            }
        )
        assert empty.proposals == ()
        assert empty.schemaVersion == version

    # v1 batch rejects a v2 proposal (explicit and defaulted schemaVersion).
    for raw in (
        {
            "schemaVersion": 1,
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [v2_proposal.model_dump(mode="json")],
        },
        {
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [v2_proposal.model_dump(mode="json")],
        },
        {
            "schemaVersion": 2,
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [v1_proposal.model_dump(mode="json")],
        },
    ):
        _assert_invalid(HypothesisProposalBatch, raw)

    # schemaVersion outside {1, 2} is rejected.
    _assert_invalid(
        HypothesisProposalBatch,
        {
            "schemaVersion": 3,
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [],
        },
    )

    # max_length=10 is preserved for both versions; 10 is valid, 11 is not.
    for version, proposal in ((1, v1_proposal), (2, v2_proposal)):
        ten = HypothesisProposalBatch.model_validate(
            {
                "schemaVersion": version,
                "customerId": CUSTOMER_ID,
                "runId": RUN_ID,
                "proposals": [proposal.model_dump(mode="json")] * 10,
            }
        )
        assert len(ten.proposals) == 10
        _assert_invalid(
            HypothesisProposalBatch,
            {
                "schemaVersion": version,
                "customerId": CUSTOMER_ID,
                "runId": RUN_ID,
                "proposals": [proposal.model_dump(mode="json")] * 11,
            },
        )

    # Binding: proposal customer/run must match the batch.
    _assert_invalid(
        HypothesisProposalBatch,
        {
            "schemaVersion": 2,
            "customerId": _uid(900),
            "runId": RUN_ID,
            "proposals": [v2_proposal.model_dump(mode="json")],
        },
    )
    _assert_invalid(
        HypothesisProposalBatch,
        {
            "schemaVersion": 2,
            "customerId": CUSTOMER_ID,
            "runId": _uid(901),
            "proposals": [v2_proposal.model_dump(mode="json")],
        },
    )

    # A v1 proposal carrying v2 fields is rejected (extra=forbid).
    v1_with_v2 = _v1_proposal_payload()
    v1_with_v2["assessment"] = _assessment_payload()
    _assert_invalid(HypothesisProposal, v1_with_v2)
    v2_with_extra = _v2_payload()
    v2_with_extra["unknownField"] = True
    _assert_invalid(HypothesisProposalV2, v2_with_extra)
    v2_with_v1_only = {key: value for key, value in _v2_payload().items() if key != "assessment"}
    _assert_invalid(HypothesisProposalV2, v2_with_v1_only)


def test_v2_max_three_proposal_batch_fits_artifact_body_budget() -> None:
    migration = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0045_harness_schema.py"
    )
    match = re.search(
        r"octet_length\(body::text\) <= (\d+)",
        migration.read_text(encoding="utf-8"),
    )
    assert match is not None
    budget = int(match.group(1))
    assert budget == 262_144

    maximal = _max_v2_payload()
    sealed = seal_hypothesis_proposal_v2(maximal)
    # The fixture really is at the tightened upper bounds.
    assert len(sealed.statement) == 600
    assert len(sealed.evidence) == 5
    assert len(sealed.relatedTechniqueIds) == 3
    assert len(sealed.alternatives) == 10
    assert len(sealed.assessment.dataRequired) == 5
    assert len(sealed.assessment.dataRequired[0].fields) == 10
    assert len(sealed.assessment.coverage.requirements) == 5
    assert len(sealed.assessment.coverage.gapCodes) == 10
    assert len(sealed.assessment.evidenceAtoms) == 8
    assert len(sealed.assessment.discriminators) == 3
    assert len(sealed.assessment.quality.failures) == 10
    assert len(sealed.assessment.score.reasons) == 10
    assert len(sealed.assessment.novelty.matchedHypothesisIds) == 5
    assert len(sealed.assessment.precedentDigests) == 3
    assert len(sealed.assessment.attackCatalogVersion) == 100
    assert len(sealed.assessment.telemetryCatalogVersion) == 100
    assert sealed.assessment.modelScoreAudit == 100

    single_bytes = len(canonical_body(sealed).encode("utf-8"))
    assert single_bytes <= 80_000

    proposal_body = sealed.model_dump(mode="json")
    batch = HypothesisProposalBatch.model_validate(
        {
            "schemaVersion": 2,
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [proposal_body, proposal_body, proposal_body],
        }
    )
    assert len(batch.proposals) == 3
    assert type(batch.proposals[0]) is HypothesisProposalV2
    canonical = canonical_body(batch)
    canonical_bytes = len(canonical.encode("utf-8"))
    assert canonical_bytes <= 240_000
    assert canonical_bytes < budget
    # jsonb renders one space after each ':' and ',' separator.
    assert canonical_bytes + canonical.count(":") + canonical.count(",") < budget


def test_assessment_models_are_frozen_strict_and_export_contract_constants() -> None:
    assert ATTACK_CATALOG_VERSION == "attack-enterprise-20.2"
    assert TELEMETRY_CATALOG_VERSION == "attack-telemetry-v1"
    assert QUALITY_RULE_VERSION == "m14-quality-v1"
    assert SCORE_RULE_VERSION == "m14-score-v1"
    assert NOVELTY_RULE_VERSION == "m14-novelty-v1"

    assessment = HypothesisAssessment.model_validate(_assessment_payload())
    assert assessment.tenantFeasibility == "READY"
    assert assessment.coverage.status == "READY"
    assert assessment == HypothesisAssessment.model_validate(
        assessment.model_dump(mode="json")
    )
    with pytest.raises(PydanticValidationError):
        assessment.why = "changed"  # type: ignore[misc]
    with pytest.raises(PydanticValidationError):
        assessment.tenantFeasibility = "BLOCKED"  # type: ignore[misc]

    extra = _assessment_payload()
    extra["unknown"] = 1
    _assert_invalid(HypothesisAssessment, extra)

    # Every nested model also forbids extra keys.
    nested_cases = [
        (GroundedText, {"text": "x", "quoteIndexes": [0], "basis": "QUOTE", "extra": 1}),
        (
            AbleBlock,
            {**_assessment_payload()["able"], "extra": 1},
        ),
        (
            DataRequirement,
            {"source": "proxy", "fields": [], "purpose": "NETWORK", "extra": 1},
        ),
        (RequirementCoverage, {**_assessment_payload()["coverage"]["requirements"][0], "extra": 1}),
        (TelemetryCoverage, {**_assessment_payload()["coverage"], "extra": 1}),
        (Novelty, {**_assessment_payload()["novelty"], "extra": 1}),
        (Discriminator, {**_assessment_payload()["discriminators"][0], "extra": 1}),
        (EvidenceAtom, {**_assessment_payload()["evidenceAtoms"][0], "extra": 1}),
        (QualityFailure, {"code": "WEAK_WHY", "field": "why", "extra": 1}),
        (QualityCheck, {**_assessment_payload()["quality"], "extra": 1}),
        (ScoreComponents, {"relevance": 20.0, "coverage": 55.0, "novelty": 25.0, "extra": 1}),
        (WorkflowScore, {**_assessment_payload()["score"], "extra": 1}),
        (StarterHunt, {"summary": "hunt", "extra": 1}),
    ]
    for model, payload in nested_cases:
        _assert_invalid(model, payload)


def test_assessment_invariants_reject_inconsistent_state() -> None:
    # tenantFeasibility must equal coverage.status.
    payload = _assessment_payload()
    payload["tenantFeasibility"] = "PARTIAL"
    _assert_invalid(HypothesisAssessment, payload)

    # Coverage counts must equal the sums of requirement field lengths.
    for key, value in (
        ("requiredFieldCount", 4),
        ("matchedFieldCount", 2),
        ("requiredFieldCount", -1),
        ("matchedFieldCount", -1),
    ):
        payload = _assessment_payload()
        payload["coverage"][key] = value
        _assert_invalid(HypothesisAssessment, payload)

    payload = _assessment_payload()
    payload["coverage"]["requirements"][0]["requiredFields"] = ["A", "B"]
    payload["coverage"]["requiredFieldCount"] = 2
    payload["coverage"]["matchedFieldCount"] = 2
    payload["coverage"]["requirements"][0]["matchedFields"] = ["A", "B"]
    HypothesisAssessment.model_validate(payload)

    # Two requirements: counts sum across all requirements.
    payload = _assessment_payload()
    second = copy.deepcopy(payload["coverage"]["requirements"][0])
    second["requiredFields"] = ["User"]
    second["matchedFields"] = ["User"]
    payload["coverage"]["requirements"].append(second)
    payload["coverage"]["requiredFieldCount"] = 4
    payload["coverage"]["matchedFieldCount"] = 4
    HypothesisAssessment.model_validate(payload)
    payload["coverage"]["requiredFieldCount"] = 3
    _assert_invalid(HypothesisAssessment, payload)

    # dataRequired is 0..5; empty dataRequired requires UNKNOWN coverage.
    payload = _assessment_payload()
    payload["dataRequired"] = []
    payload["coverage"] = {
        "status": "UNKNOWN",
        "inventoryRevisionId": INVENTORY_REVISION_ID,
        "inventoryDigest": INVENTORY_DIGEST,
        "requirements": [],
        "requiredFieldCount": 0,
        "matchedFieldCount": 0,
        "gapCodes": ["UNKNOWN_CATALOG"],
    }
    payload["tenantFeasibility"] = "UNKNOWN"
    payload["score"] = {
        "value": 45,
        "band": "MEDIUM",
        "components": {"relevance": 20.0, "coverage": 0.0, "novelty": 25.0},
        "ruleVersion": SCORE_RULE_VERSION,
        "calculatedBy": "CODE",
        "reasons": ["RELEVANCE_G0_MATCH=20", "COVERAGE=UNKNOWN", "NOVELTY_MAX_SIMILARITY=0.000"],
    }
    unknown = HypothesisAssessment.model_validate(payload)
    assert unknown.coverage.requiredFieldCount == 0

    payload = _assessment_payload()
    payload["dataRequired"] = []
    _assert_invalid(HypothesisAssessment, payload)

    payload = _assessment_payload()
    payload["dataRequired"] = copy.deepcopy(payload["dataRequired"] * 5)
    assert len(HypothesisAssessment.model_validate(payload).dataRequired) == 5
    payload["dataRequired"] = copy.deepcopy(payload["dataRequired"] * 6)
    _assert_invalid(HypothesisAssessment, payload)

    # Quality status is PASS iff failures is empty; rule version is fixed.
    payload = _assessment_payload()
    payload["quality"] = {
        "status": "PASS",
        "ruleVersion": QUALITY_RULE_VERSION,
        "failures": [{"code": "WEAK_WHY", "field": "why"}],
    }
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["quality"] = {"status": "FAIL", "ruleVersion": QUALITY_RULE_VERSION, "failures": []}
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["quality"] = {
        "status": "FAIL",
        "ruleVersion": QUALITY_RULE_VERSION,
        "failures": [{"code": "WEAK_WHY", "field": "why"}],
    }
    failed = HypothesisAssessment.model_validate(payload)
    assert failed.quality.status == "FAIL"
    payload = _assessment_payload()
    payload["quality"]["ruleVersion"] = "m14-quality-v2"
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["quality"]["status"] = "MAYBE"
    _assert_invalid(HypothesisAssessment, payload)

    # Score: rule version, calculatedBy, value formula (HALF_UP), band thresholds.
    payload = _assessment_payload()
    payload["score"]["calculatedBy"] = "MODEL"
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["score"]["ruleVersion"] = "m14-score-v2"
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["score"]["value"] = 99
    _assert_invalid(HypothesisAssessment, payload)

    payload = _assessment_payload()
    payload["score"]["components"] = {"relevance": 20.0, "coverage": 54.25, "novelty": 24.25}
    payload["score"]["value"] = 99
    rounded = HypothesisAssessment.model_validate(payload)
    assert rounded.score.value == 99
    assert rounded.score.band == "HIGH"

    payload = _assessment_payload()
    payload["score"]["components"] = {"relevance": 20.0, "coverage": 54.25, "novelty": 24.25}
    payload["score"]["value"] = 98
    _assert_invalid(HypothesisAssessment, payload)

    payload = _assessment_payload()
    payload["score"]["components"] = {"relevance": 20.0, "coverage": 54.255, "novelty": 24.245}
    payload["score"]["value"] = 99
    _assert_invalid(HypothesisAssessment, payload)

    for value, components, good_band, bad_band in (
        (75, (20.0, 30.0, 25.0), "HIGH", "MEDIUM"),
        (74, (20.0, 30.0, 24.0), "MEDIUM", "HIGH"),
        (45, (20.0, 0.0, 25.0), "MEDIUM", "LOW"),
        (44, (20.0, 0.0, 24.0), "LOW", "MEDIUM"),
    ):
        payload = _assessment_payload()
        payload["score"] = {
            "value": value,
            "band": good_band,
            "components": {
                "relevance": components[0],
                "coverage": components[1],
                "novelty": components[2],
            },
            "ruleVersion": SCORE_RULE_VERSION,
            "calculatedBy": "CODE",
            "reasons": ["X"],
        }
        HypothesisAssessment.model_validate(payload)
        payload["score"]["band"] = bad_band
        _assert_invalid(HypothesisAssessment, payload)

    payload = _assessment_payload()
    payload["score"]["components"]["relevance"] = 20.01
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["score"]["components"]["coverage"] = 55.01
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["score"]["components"]["novelty"] = 25.01
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["score"]["components"]["coverage"] = 54.125
    _assert_invalid(HypothesisAssessment, payload)

    # Novelty invariants.
    payload = _assessment_payload()
    payload["novelty"]["maxSimilarity"] = 0.8
    payload["novelty"]["lowNovelty"] = True
    assert HypothesisAssessment.model_validate(payload).novelty.lowNovelty is True
    payload["novelty"]["lowNovelty"] = False
    _assert_invalid(HypothesisAssessment, payload)

    payload = _assessment_payload()
    payload["novelty"]["maxSimilarity"] = 0.799
    HypothesisAssessment.model_validate(payload)
    payload["novelty"]["lowNovelty"] = True
    _assert_invalid(HypothesisAssessment, payload)

    for novelty_patch in (
        {"maxSimilarity": 0.1234},
        {"maxSimilarity": -0.01},
        {"maxSimilarity": 1.01},
        {"threshold": 0.81},
        {"windowDays": 181},
        {"corpus": "MEMORY"},
        {"matchedHypothesisIds": ["b", "a"]},
        {"matchedHypothesisIds": ["a", "a"]},
        {"matchedHypothesisIds": ["a", "b", "c", "d", "e", "f"]},
    ):
        payload = _assessment_payload()
        payload["novelty"].update(novelty_patch)
        if "maxSimilarity" in novelty_patch and 0 <= novelty_patch["maxSimilarity"] <= 1:
            payload["novelty"]["lowNovelty"] = novelty_patch["maxSimilarity"] >= 0.8
        _assert_invalid(HypothesisAssessment, payload)

    payload = _assessment_payload()
    payload["novelty"]["maxSimilarity"] = 1.0
    payload["novelty"]["lowNovelty"] = True
    payload["novelty"]["matchedHypothesisIds"] = ["a", "b", "c", "d", "e"]
    assert len(HypothesisAssessment.model_validate(payload).novelty.matchedHypothesisIds) == 5

    # modelScoreAudit is optionally 0..100; precedentDigests is 0..3 digests.
    for audit in (None, 0, 100):
        payload = _assessment_payload()
        payload["modelScoreAudit"] = audit
        assert HypothesisAssessment.model_validate(payload).modelScoreAudit == audit
    for audit in (-1, 101, 1.5, True, "50"):
        payload = _assessment_payload()
        payload["modelScoreAudit"] = audit
        _assert_invalid(HypothesisAssessment, payload)

    for digests in ([], [PROFILE_DIGEST], [PROFILE_DIGEST] * 3):
        payload = _assessment_payload()
        payload["precedentDigests"] = digests
        HypothesisAssessment.model_validate(payload)
    for digests in (
        [PROFILE_DIGEST] * 4,
        ["not-a-digest"],
        ["A" * 64],
    ):
        payload = _assessment_payload()
        payload["precedentDigests"] = digests
        _assert_invalid(HypothesisAssessment, payload)

    # Pins and versions must be well-formed.
    for key, bad in (
        ("attackCatalogVersion", ""),
        ("telemetryCatalogVersion", ""),
        ("profileRevisionId", "not-a-uuid"),
        ("profileDigest", "zz" * 32),
    ):
        payload = _assessment_payload()
        payload[key] = bad
        _assert_invalid(HypothesisAssessment, payload)

    # Closed lists for atom kinds and discriminator codes.
    for kind in (
        "PATH",
        "REGISTRY",
        "COMMAND_FLAG",
        "PROCESS_OR_SERVICE",
        "API_OPERATION",
        "HOST_OR_URL",
        "FILE_OR_OBJECT",
        "EVENT_FIELD",
    ):
        payload = _assessment_payload()
        payload["evidenceAtoms"][0]["kind"] = kind
        HypothesisAssessment.model_validate(payload)
    payload = _assessment_payload()
    payload["evidenceAtoms"][0]["kind"] = "IOC"
    _assert_invalid(HypothesisAssessment, payload)

    for code in (
        "DELIVERY_LINEAGE",
        "PROCESS_ANCESTRY",
        "FLEET_OUTLIER",
        "CREDENTIAL_ACCESS_PATH",
        "CHILD_PROCESS_FROM_SERVICE",
        "REMOTE_SERVICE_EXECUTION",
        "FILESYSTEM_CHANGE",
        "NETWORK_DESTINATION",
        "TEMPORAL_SEQUENCE",
    ):
        payload = _assessment_payload()
        payload["discriminators"][0]["code"] = code
        HypothesisAssessment.model_validate(payload)
    payload = _assessment_payload()
    payload["discriminators"][0]["code"] = "VIBES"
    _assert_invalid(HypothesisAssessment, payload)

    # Discriminator needs at least one atom index; atoms need a non-negative index.
    payload = _assessment_payload()
    payload["discriminators"][0]["atomIndexes"] = []
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["discriminators"][0]["atomIndexes"] = [0, 0]
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["discriminators"][0]["atomIndexes"] = [-1]
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["discriminators"][0]["atomIndexes"] = [100]
    HypothesisAssessment.model_validate(payload)
    payload = _assessment_payload()
    payload["evidenceAtoms"][0]["quoteIndex"] = -1
    _assert_invalid(HypothesisAssessment, payload)

    # DataRequirement fields: unique exact telemetry field names, 0..10,
    # max 100 chars (same pattern as TelemetryField / ExactFieldName).
    for purpose in (
        "PROCESS",
        "FILE",
        "NETWORK",
        "IDENTITY",
        "AUTH",
        "DNS",
        "EMAIL",
        "CLOUD_AUDIT",
        "OTHER",
    ):
        payload = _assessment_payload()
        payload["dataRequired"][0]["purpose"] = purpose
        HypothesisAssessment.model_validate(payload)
    payload = _assessment_payload()
    payload["dataRequired"][0]["purpose"] = "HTTP"
    _assert_invalid(HypothesisAssessment, payload)
    for bad_field in ("bad field", "1abc", "field!", "a" * 101):
        payload = _assessment_payload()
        payload["dataRequired"][0]["fields"] = [bad_field]
        _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["dataRequired"][0]["fields"] = [""]
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["dataRequired"][0]["fields"] = ["x" * 100]
    HypothesisAssessment.model_validate(payload)
    payload = _assessment_payload()
    payload["dataRequired"][0]["fields"] = ["x" * 101]
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["dataRequired"][0]["fields"] = ["Image", "Image"]
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["dataRequired"][0]["fields"] = [f"Field{i}" for i in range(10)]
    HypothesisAssessment.model_validate(payload)
    payload["dataRequired"][0]["fields"] = [f"Field{i}" for i in range(11)]
    _assert_invalid(HypothesisAssessment, payload)

    # Quality failures: 0..10, detail max 300 chars.
    payload = _assessment_payload()
    payload["quality"] = {
        "status": "FAIL",
        "ruleVersion": QUALITY_RULE_VERSION,
        "failures": [
            {"code": "WEAK_WHY", "field": "why", "detail": "D" * 300}
            for _ in range(10)
        ],
    }
    assert len(HypothesisAssessment.model_validate(payload).quality.failures) == 10
    payload["quality"]["failures"] = payload["quality"]["failures"] * 2
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["quality"] = {
        "status": "FAIL",
        "ruleVersion": QUALITY_RULE_VERSION,
        "failures": [{"code": "WEAK_WHY", "field": "why", "detail": "D" * 301}],
    }
    _assert_invalid(HypothesisAssessment, payload)

    # Score reasons: 0..10.
    payload = _assessment_payload()
    payload["score"]["reasons"] = [f"REASON_{i}" for i in range(10)]
    assert len(HypothesisAssessment.model_validate(payload).score.reasons) == 10
    payload["score"]["reasons"] = [f"REASON_{i}" for i in range(11)]
    _assert_invalid(HypothesisAssessment, payload)

    # Coverage requirements: 0..5; gapCodes: 0..10.
    payload = _assessment_payload()
    requirement = payload["coverage"]["requirements"][0]
    payload["coverage"]["requirements"] = [copy.deepcopy(requirement) for _ in range(5)]
    payload["coverage"]["requiredFieldCount"] = 15
    payload["coverage"]["matchedFieldCount"] = 15
    assert len(HypothesisAssessment.model_validate(payload).coverage.requirements) == 5
    payload["coverage"]["requirements"] = [
        copy.deepcopy(requirement) for _ in range(6)
    ]
    payload["coverage"]["requiredFieldCount"] = 18
    payload["coverage"]["matchedFieldCount"] = 18
    _assert_invalid(HypothesisAssessment, payload)
    payload = _assessment_payload()
    payload["coverage"]["gapCodes"] = [f"GAP_{i}" for i in range(10)]
    assert len(HypothesisAssessment.model_validate(payload).coverage.gapCodes) == 10
    payload["coverage"]["gapCodes"] = [f"GAP_{i}" for i in range(11)]
    _assert_invalid(HypothesisAssessment, payload)

    # Discriminator atom indexes: 1..10.
    payload = _assessment_payload()
    payload["discriminators"][0]["atomIndexes"] = list(range(10))
    HypothesisAssessment.model_validate(payload)
    payload["discriminators"][0]["atomIndexes"] = list(range(11))
    _assert_invalid(HypothesisAssessment, payload)

    # Coverage status/tenant feasibility share the same closed literal.
    payload = _assessment_payload()
    payload["coverage"]["status"] = "DONE"
    payload["tenantFeasibility"] = "DONE"
    _assert_invalid(HypothesisAssessment, payload)


def test_able_and_grounded_text_contract() -> None:
    text = {"text": "Some grounded text", "quoteIndexes": [0], "basis": "QUOTE"}
    assert GroundedText.model_validate(text).basis == "QUOTE"
    for basis in ("TENANT_CONTEXT", "TEMPLATE"):
        assert (
            GroundedText.model_validate(
                {"text": "Some text", "quoteIndexes": [], "basis": basis}
            ).basis
            == basis
        )
        _assert_invalid(GroundedText, {"text": "Some text", "quoteIndexes": [0], "basis": basis})
    _assert_invalid(GroundedText, {"text": "", "quoteIndexes": [0], "basis": "QUOTE"})
    _assert_invalid(GroundedText, {"text": "x" * 501, "quoteIndexes": [0], "basis": "QUOTE"})
    _assert_invalid(GroundedText, {"text": "x", "quoteIndexes": [], "basis": "QUOTE"})
    _assert_invalid(GroundedText, {"text": "x", "quoteIndexes": [-1], "basis": "QUOTE"})
    _assert_invalid(GroundedText, {"text": "x", "quoteIndexes": [0, 0], "basis": "QUOTE"})
    _assert_invalid(GroundedText, {"text": "x", "quoteIndexes": [0, 1], "basis": "TENANT_CONTEXT"})
    _assert_invalid(GroundedText, {"text": "x", "quoteIndexes": [0], "basis": "GUESS"})
    assert GroundedText.model_validate({"text": "x", "quoteIndexes": [0, 9], "basis": "QUOTE"})

    able = _assessment_payload()["able"]
    # actor/location may use any basis, including QUOTE with valid index.
    for field in ("actor", "location"):
        payload = copy.deepcopy(able)
        payload[field] = {"text": "Quoted actor or location", "quoteIndexes": [0], "basis": "QUOTE"}
        AbleBlock.model_validate(payload)
    # behavior and evidenceToLookFor require basis=QUOTE.
    for field in ("behavior", "evidenceToLookFor"):
        for bad_basis, indexes in (("TEMPLATE", []), ("TENANT_CONTEXT", []), ("QUOTE", [])):
            payload = copy.deepcopy(able)
            payload[field] = {"text": "Some text", "quoteIndexes": indexes, "basis": bad_basis}
            _assert_invalid(AbleBlock, payload)


def test_score_and_novelty_reject_numeric_and_bool_coercion() -> None:
    base_score = _assessment_payload()["score"]
    # WorkflowScore.value is a strict int: strings, floats and bools fail.
    for bad_value in ("100", 100.0, True):
        payload = copy.deepcopy(base_score)
        payload["value"] = bad_value
        _assert_invalid(WorkflowScore, payload)
    _assert_invalid(
        WorkflowScore,
        {
            "value": True,
            "band": "LOW",
            "components": {"relevance": 1.0, "coverage": 0.0, "novelty": 0.0},
        },
    )
    assert WorkflowScore.model_validate(
        {
            "value": 1,
            "band": "LOW",
            "components": {"relevance": 1.0, "coverage": 0.0, "novelty": 0.0},
        }
    ).value == 1

    # ScoreComponents reject numeric strings and bools; ints convert losslessly.
    for key in ("relevance", "coverage", "novelty"):
        for bad_value in ("20.0", True, False, [20.0]):
            components = {"relevance": 20.0, "coverage": 55.0, "novelty": 25.0}
            components[key] = bad_value
            _assert_invalid(ScoreComponents, components)
    int_components = ScoreComponents.model_validate(
        {"relevance": 20, "coverage": 55, "novelty": 25}
    )
    assert (
        int_components.relevance,
        int_components.coverage,
        int_components.novelty,
    ) == (20.0, 55.0, 25.0)
    assert isinstance(int_components.relevance, float)

    # Novelty floats, bool and window literal are strict.
    base_novelty = _assessment_payload()["novelty"]
    for key, bad_value in (
        ("maxSimilarity", "0.5"),
        ("maxSimilarity", True),
        ("maxSimilarity", False),
        ("threshold", "0.8"),
        ("threshold", True),
        ("lowNovelty", 0),
        ("lowNovelty", 1),
        ("lowNovelty", "false"),
        ("windowDays", "180"),
        ("windowDays", True),
    ):
        payload = copy.deepcopy(base_novelty)
        payload[key] = bad_value
        _assert_invalid(Novelty, payload)
    assert Novelty.model_validate(base_novelty).windowDays == 180


def test_source_tokens_are_fixed_points_of_normalize_source_token() -> None:
    for token in ("windows_sysmon", "proxy", "a", "a" * 80, "microsoft_sysmon", "a_b_c"):
        requirement = DataRequirement.model_validate(
            {"source": token, "fields": [], "purpose": "PROCESS"}
        )
        assert requirement.source == normalize_source_token(token) == token
        coverage = RequirementCoverage.model_validate({"source": token, "status": "READY"})
        assert coverage.source == normalize_source_token(token) == token

    for bad_token in (
        "",
        "_",
        "__windows_sysmon__",
        "windows__sysmon",
        "windows_",
        "_windows",
        "a..b",
        "windows.sysmon-v1",
        "windows.sysmon",
        "a-b",
        "Windows Sysmon",
        "windows sysmon",
        "x" * 81,
    ):
        if bad_token:
            assert normalize_source_token(bad_token) != bad_token
        with pytest.raises(PydanticValidationError):
            DataRequirement.model_validate(
                {"source": bad_token, "fields": [], "purpose": "PROCESS"}
            )
        with pytest.raises(PydanticValidationError):
            RequirementCoverage.model_validate({"source": bad_token, "status": "READY"})

    # normalize_source_token strips leading/trailing underscores beyond the
    # literal ticket steps; this is the documented canonical token shape.
    assert normalize_source_token("__Sysmon__") == "sysmon"
    assert normalize_source_token("___---!!!") == ""


def test_seal_and_validate_accept_native_uuid_values() -> None:
    from_uuids = _v2_payload()
    for key in ("customerId", "runId", "reportId", "reportRevisionId"):
        from_uuids[key] = uuid.UUID(from_uuids[key])
    from_uuids["assessment"]["profileRevisionId"] = uuid.UUID(PROFILE_REVISION_ID)
    from_uuids["assessment"]["coverage"]["inventoryRevisionId"] = uuid.UUID(
        INVENTORY_REVISION_ID
    )
    sealed = seal_hypothesis_proposal_v2(from_uuids)
    assert sealed == _v2_sealed()
    assert sealed.contentDigest == _v2_sealed().contentDigest

    # model_validate on the JSON dump with native UUID objects stays consistent.
    dumped = sealed.model_dump(mode="json")
    native_dump = {**dumped, "customerId": uuid.UUID(dumped["customerId"])}
    assert HypothesisProposalV2.model_validate(native_dump) == sealed

    # The v1 seal helper gets the same UUID normalization.
    v1_payload = _v1_proposal_payload()
    for key in ("customerId", "runId", "reportId", "reportRevisionId"):
        v1_payload[key] = uuid.UUID(v1_payload[key])
    v1_sealed = seal_hypothesis_proposal(v1_payload)
    assert v1_sealed.contentDigest == V1_PROPOSAL_CONTENT_DIGEST
    assert digest_body(v1_sealed) == V1_PROPOSAL_DIGEST


def test_v2_inheritance_hazard_is_documented_for_m14_03_and_m14_05() -> None:
    # gates.py and card_composition.py are frozen for M14-01. They currently
    # branch on isinstance(..., HypothesisProposal), which cannot tell v2 apart.
    # M14-03 must branch G2 on schemaVersion (and add a regression that a v2
    # batch cannot receive a v1-only PASS); M14-05 must do the same for the
    # card/plan consumers.
    sealed = _v2_sealed()
    assert isinstance(sealed, HypothesisProposal)
    # Instance pass-through is the hazard; the JSON path still rejects v2.
    assert HypothesisProposal.model_validate(sealed) is sealed
    with pytest.raises(PydanticValidationError):
        HypothesisProposal.model_validate(sealed.model_dump(mode="json"))
    batch = HypothesisProposalBatch.model_validate(
        {
            "schemaVersion": 2,
            "customerId": CUSTOMER_ID,
            "runId": RUN_ID,
            "proposals": [sealed.model_dump(mode="json")],
        }
    )
    parsed = parse_hypothesis_batch(
        {"body": batch.model_dump(mode="json"), "digest": digest_body(batch)}
    )
    assert type(parsed.proposals[0]) is HypothesisProposalV2
    assert parsed.schemaVersion == 2


def test_v2_proposal_boundaries_related_ids_and_evidence() -> None:
    # Statement 40..600; why 80..420; contrast 20..420.
    for length in (40, 600):
        payload = _v2_payload()
        payload["statement"] = "s" * length
        assert len(seal_hypothesis_proposal_v2(payload).statement) == length
    for length in (39, 601):
        payload = _v2_payload()
        payload["statement"] = "s" * length
        with pytest.raises(PydanticValidationError):
            seal_hypothesis_proposal_v2(payload)

    for key, good, bad in (
        ("why", (80, 420), (79, 421)),
        ("legitimateContrast", (20, 420), (19, 421)),
    ):
        for length in good:
            payload = _v2_payload()
            payload["assessment"][key] = "w" * length
            HypothesisAssessment.model_validate(payload["assessment"])
        for length in bad:
            payload = _v2_payload()
            payload["assessment"][key] = "w" * length
            _assert_invalid(HypothesisAssessment, payload["assessment"])

    # evidenceAtoms 2..8 (HypothesisAssessment) and discriminators 1..3.
    def atoms(n: int) -> list[dict[str, Any]]:
        return [{"kind": "PATH", "value": f"atom-{i}", "quoteIndex": 0} for i in range(n)]

    for count in (2, 8):
        payload = _assessment_payload()
        payload["evidenceAtoms"] = atoms(count)
        HypothesisAssessment.model_validate(payload)
    for count in (1, 9):
        payload = _assessment_payload()
        payload["evidenceAtoms"] = atoms(count)
        _assert_invalid(HypothesisAssessment, payload)

    # EvidenceAtom.value 1..500.
    for length in (1, 500):
        payload = _assessment_payload()
        payload["evidenceAtoms"][0]["value"] = "v" * length
        HypothesisAssessment.model_validate(payload)
    for length in (0, 501):
        payload = _assessment_payload()
        payload["evidenceAtoms"][0]["value"] = "v" * length
        _assert_invalid(HypothesisAssessment, payload)

    def discriminators(n: int) -> list[dict[str, Any]]:
        return [
            {"code": "TEMPORAL_SEQUENCE", "statement": f"step {i}", "atomIndexes": [0]}
            for i in range(n)
        ]

    for count in (1, 3):
        payload = _assessment_payload()
        payload["discriminators"] = discriminators(count)
        HypothesisAssessment.model_validate(payload)
    for count in (0, 4):
        payload = _assessment_payload()
        payload["discriminators"] = discriminators(count)
        _assert_invalid(HypothesisAssessment, payload)

    # dataRequired 5 upper bound.
    payload = _assessment_payload()
    payload["dataRequired"] = [
        {"source": "windows_sysmon", "fields": ["Image"], "purpose": "PROCESS"}
        for _ in range(5)
    ]
    HypothesisAssessment.model_validate(payload)
    payload["dataRequired"].append(
        {"source": "windows_sysmon", "fields": ["Image"], "purpose": "PROCESS"}
    )
    _assert_invalid(HypothesisAssessment, payload)

    # evidence 1..5.
    for count in (1, 5):
        payload = _v2_payload()
        payload["evidence"] = [
            {
                "quote": QUOTE,
                "reportRevisionId": REPORT_REVISION_ID,
                "reportDigest": REPORT_DIGEST,
                "verified": True,
            }
        ] * count
        assert len(seal_hypothesis_proposal_v2(payload).evidence) == count
    empty_evidence = _v2_payload()
    empty_evidence["evidence"] = []
    with pytest.raises(PydanticValidationError):
        seal_hypothesis_proposal_v2(empty_evidence)
    too_much_evidence = _v2_payload()
    too_much_evidence["evidence"] = [
        {
            "quote": QUOTE,
            "reportRevisionId": REPORT_REVISION_ID,
            "reportDigest": REPORT_DIGEST,
            "verified": True,
        }
    ] * 6
    with pytest.raises(PydanticValidationError):
        seal_hypothesis_proposal_v2(too_much_evidence)

    # relatedTechniqueIds: 0..3, unique, valid ids, never the primary.
    for related in ([], ["T1059.001"], ["T1059.001", "T1053.005", "T1071.001"]):
        payload = _v2_payload()
        payload["relatedTechniqueIds"] = related
        assert list(seal_hypothesis_proposal_v2(payload).relatedTechniqueIds) == related
    for related in (
        ["T1059.001", "T1059.001"],
        ["T1566.001"],
        ["T1059.001", "T1053.005", "T1071.001", "T1003.001"],
        ["t1059.001"],
        ["T1566.001.1"],
    ):
        payload = _v2_payload()
        payload["relatedTechniqueIds"] = related
        with pytest.raises(PydanticValidationError):
            seal_hypothesis_proposal_v2(payload)

    # Catalog activity is a quality-layer check, not a syntax check: any
    # syntactically valid non-primary ID seals at the contract layer.
    payload = _v2_payload()
    payload["relatedTechniqueIds"] = ["T1566", "T9999"]
    assert seal_hypothesis_proposal_v2(payload).relatedTechniqueIds == (
        "T1566",
        "T9999",
    )

    # Primary technique id pattern is enforced (root IDs such as T1566 are valid).
    for bad_primary in ("T1566.01", "T156", "t1566.001"):
        payload = _v2_payload()
        payload["techniqueId"] = bad_primary
        with pytest.raises(PydanticValidationError):
            seal_hypothesis_proposal_v2(payload)
    root_primary = _v2_payload()
    root_primary["techniqueId"] = "T1566"
    assert seal_hypothesis_proposal_v2(root_primary).techniqueId == "T1566"


def test_starter_hunt_boundaries() -> None:
    for length in (1, 800):
        starter = StarterHunt.model_validate({"summary": "s" * length})
        assert len(starter.summary) == length
    for length in (0, 801):
        _assert_invalid(StarterHunt, {"summary": "s" * length})


def test_plan_requirement_v2_and_hunt_plan_v2_roundtrip() -> None:
    base_requirement = {
        "dataComponent": "windows_sysmon",
        "source": "windows_sysmon",
        "available": True,
        "fields": ["ParentImage", "Image", "CommandLine"],
    }
    req = PlanRequirementV2.model_validate(base_requirement)
    assert req.fields == ("ParentImage", "Image", "CommandLine")
    assert PlanRequirementV2.model_validate(req.model_dump(mode="json")) == req
    _assert_invalid(PlanRequirementV2, {**base_requirement, "dataComponent": ""})
    _assert_invalid(PlanRequirementV2, {**base_requirement, "dataComponent": "x" * 201})
    _assert_invalid(PlanRequirementV2, {**base_requirement, "source": ""})
    _assert_invalid(PlanRequirementV2, {**base_requirement, "source": "x" * 201})
    _assert_invalid(PlanRequirementV2, {**base_requirement, "fields": [f"F{i}" for i in range(21)]})
    _assert_invalid(PlanRequirementV2, {**base_requirement, "fields": [""]})
    _assert_invalid(PlanRequirementV2, {**base_requirement, "fields": ["x" * 201]})
    _assert_invalid(PlanRequirementV2, {**base_requirement, "extra": 1})
    assert PlanRequirementV2.model_validate({**base_requirement, "fields": []}).fields == ()
    assert (
        len(
            PlanRequirementV2.model_validate(
                {**base_requirement, "fields": [f"Field{i}" for i in range(20)]}
            ).fields
        )
        == 20
    )

    plan_payload = _v1_plan_payload()
    plan_payload["schemaVersion"] = 2
    plan_payload["requirements"] = [
        {
            "dataComponent": "windows_sysmon",
            "source": "windows_sysmon",
            "available": True,
            "fields": ["ParentImage", "Image", "CommandLine"],
        }
    ]
    plan = HuntPlanV2.model_validate(plan_payload)
    assert plan.schemaVersion == 2
    assert isinstance(plan.requirements[0], PlanRequirementV2)
    dumped = plan.model_dump(mode="json")
    assert dumped["requirements"][0]["fields"] == ["ParentImage", "Image", "CommandLine"]
    assert HuntPlanV2.model_validate(dumped) == plan
    assert HuntPlanV2.model_validate_json(plan.model_dump_json()) == plan

    # schemaVersion defaults to 2 on HuntPlanV2 and must be 2 when explicit.
    no_version = {k: v for k, v in plan_payload.items() if k != "schemaVersion"}
    assert HuntPlanV2.model_validate(no_version).schemaVersion == 2
    wrong_version = {**plan_payload, "schemaVersion": 1}
    _assert_invalid(HuntPlanV2, wrong_version)

    # v1 HuntPlan stays v1: rejects v2 schemaVersion and fields on requirements.
    _assert_invalid(HuntPlan, plan_payload)
    v1_with_fields = _v1_plan_payload()
    v1_with_fields["requirements"][0]["fields"] = ["Image"]
    _assert_invalid(HuntPlan, v1_with_fields)
    v1_plan = HuntPlan.model_validate(_v1_plan_payload())
    assert "fields" not in v1_plan.model_dump(mode="json")["requirements"][0]

    # PlanRequirementV2 requires `fields`, so the v1 requirement shape is rejected.
    v1_requirement_payload = _v1_plan_payload()
    v1_requirement_payload["schemaVersion"] = 2
    _assert_invalid(HuntPlanV2, v1_requirement_payload)


def test_hunt_card_view_v2_roundtrip_and_v1_rejection() -> None:
    view_payload = {
        "schemaVersion": 2,
        "customerId": CUSTOMER_ID,
        "runId": RUN_ID,
        "card": _card_payload(),
        "assessment": _assessment_payload(),
        "starterHunt": {
            "summary": (
                "Review process creation where WINWORD.EXE spawns powershell.exe "
                "with an encoded command in the pinned window."
            )
        },
        "planRef": {"artifactId": PLAN_ARTIFACT_ID, "digest": V1_PLAN_DIGEST},
        "queryRef": {"artifactId": QUERY_ARTIFACT_ID, "digest": CARD_DIGEST},
        "reworkRound": 0,
        "reviewNote": None,
    }
    view = HuntCardViewV2.model_validate(view_payload)
    assert view.schemaVersion == 2
    assert isinstance(view.assessment, HypothesisAssessment)
    assert isinstance(view.starterHunt, StarterHunt)
    assert view.reworkRound == 0
    assert view.reviewNote is None
    dumped = view.model_dump(mode="json")
    assert dumped["schemaVersion"] == 2
    assert "assessment" in dumped
    assert "starterHunt" in dumped
    assert HuntCardViewV2.model_validate(dumped) == view
    assert HuntCardViewV2.model_validate_json(view.model_dump_json()) == view

    # schemaVersion defaults to 2 and must be 2 when explicit.
    no_version = {k: v for k, v in view_payload.items() if k != "schemaVersion"}
    assert HuntCardViewV2.model_validate(no_version).schemaVersion == 2
    _assert_invalid(HuntCardViewV2, {**view_payload, "schemaVersion": 1})

    # assessment and starterHunt are required and must be non-empty.
    for required in ("assessment", "starterHunt", "card", "planRef", "queryRef"):
        payload = copy.deepcopy(view_payload)
        payload.pop(required)
        _assert_invalid(HuntCardViewV2, payload)
    payload = copy.deepcopy(view_payload)
    payload["assessment"] = None
    _assert_invalid(HuntCardViewV2, payload)
    payload = copy.deepcopy(view_payload)
    payload["starterHunt"] = {"summary": ""}
    _assert_invalid(HuntCardViewV2, payload)
    payload = copy.deepcopy(view_payload)
    payload["starterHunt"]["summary"] = "s" * 801
    _assert_invalid(HuntCardViewV2, payload)
    payload = copy.deepcopy(view_payload)
    payload["starterHunt"]["summary"] = "s"
    HuntCardViewV2.model_validate(payload)
    payload = copy.deepcopy(view_payload)
    payload["starterHunt"]["summary"] = "s" * 800
    HuntCardViewV2.model_validate(payload)
    payload = copy.deepcopy(view_payload)
    payload["starterHunt"]["extra"] = 1
    _assert_invalid(HuntCardViewV2, payload)

    # Tenant binding card.customerId == customerId.
    payload = copy.deepcopy(view_payload)
    payload["card"]["customerId"] = _uid(901)
    _assert_invalid(HuntCardViewV2, payload)
    payload = copy.deepcopy(view_payload)
    payload["customerId"] = _uid(901)
    _assert_invalid(HuntCardViewV2, payload)

    # card.reportId compatibility is not over-constrained by the view.
    payload = copy.deepcopy(view_payload)
    payload["card"]["reportId"] = _uid(902)
    assert HuntCardViewV2.model_validate(payload).card.reportId == uuid.UUID(_uid(902))

    with pytest.raises(PydanticValidationError):
        view.reviewNote = "changed"  # type: ignore[misc]

    # v1 HuntCardView rejects v2 fields and schemaVersion=2; v1 stays clean.
    v1_payload = _v1_view_payload()
    assert HuntCardView.model_validate(v1_payload).schemaVersion == 1
    for key, value in (
        ("assessment", _assessment_payload()),
        ("starterHunt", {"summary": "hunt"}),
        ("schemaVersion", 2),
    ):
        payload = copy.deepcopy(v1_payload)
        payload[key] = value
        _assert_invalid(HuntCardView, payload)
    v1_dump = HuntCardView.model_validate(v1_payload).model_dump(mode="json")
    assert "assessment" not in v1_dump
    assert "starterHunt" not in v1_dump


ATTACK_SOURCE_SHA256 = "82ad877c34aa191782b1792af212b0efdd01c6bbe3d11fb570ad6765138bec49"
ATTACK_DATA_FILE = (
    Path(load_attack_catalog.__code__.co_filename).resolve().parent
    / "data"
    / "attack_enterprise_v20_2.json"
)


def test_attack_catalog_pinned_snapshot_and_lookup() -> None:
    catalog = ATTACK_CATALOG
    assert isinstance(catalog, AttackCatalog)
    assert catalog.catalogVersion == "attack-enterprise-20.2"
    assert catalog.catalogVersion == ATTACK_CATALOG_VERSION
    assert catalog.sourceRelease == "ATT&CK-v20.2"
    assert catalog.sourceSha256 == ATTACK_SOURCE_SHA256
    assert catalog.sourceUrl == (
        "https://github.com/mitre/cti/releases/download/ATT%26CK-v20.2/enterprise-attack.json"
    )
    catalog.validate()
    assert len(catalog.techniques) == 867

    loaded = load_attack_catalog(ATTACK_DATA_FILE)
    assert loaded == catalog
    assert hashlib.sha256(ATTACK_DATA_FILE.read_bytes()).hexdigest() == (
        "0ecbb136b7d07c3cff4d9a7c3c3a6005144709d83e415c87dfcc841907208f1b"
    )
    raw = json.loads(ATTACK_DATA_FILE.read_text(encoding="utf-8"))
    assert raw["catalogVersion"] == "attack-enterprise-20.2"
    assert raw["sourceRelease"] == "ATT&CK-v20.2"
    assert raw["sourceSha256"] == ATTACK_SOURCE_SHA256
    assert raw["sourceUrl"] == catalog.sourceUrl
    assert len(raw["techniques"]) == 867
    assert len({row["id"] for row in raw["techniques"]}) == 867

    for tid, name, sub, tactics in (
        ("T1566.001", "Spearphishing Attachment", True, ("initial-access",)),
        ("T1059.001", "PowerShell", True, ("execution",)),
        (
            "T1053.005",
            "Scheduled Task",
            True,
            ("execution", "persistence", "privilege-escalation"),
        ),
        ("T1071.001", "Web Protocols", True, ("command-and-control",)),
        ("T1003.001", "LSASS Memory", True, ("credential-access",)),
        ("T1566", "Phishing", False, ("initial-access",)),
    ):
        entry = catalog.lookup(tid)
        assert isinstance(entry, AttackTechnique)
        assert entry.name == name
        assert entry.isSubTechnique is sub
        assert entry.tactics == tactics
        assert not entry.revoked
        assert not entry.deprecated
        assert entry.successors == ()

    # Revoked record keeps flags and successor; deprecated record is flagged.
    revoked = catalog.lookup("T1099")
    assert revoked is not None
    assert revoked.revoked is True
    assert revoked.deprecated is False
    assert revoked.successors == ("T1070.006",)
    assert catalog.lookup("T1070.006") is not None
    assert catalog.lookup("T1070.006").revoked is False  # type: ignore[union-attr]
    deprecated = catalog.lookup("T1153")
    assert deprecated is not None
    assert deprecated.deprecated is True
    assert deprecated.revoked is False
    assert deprecated.successors == ()
    assert sum(1 for t in catalog.techniques.values() if t.revoked) == 149
    assert sum(1 for t in catalog.techniques.values() if t.deprecated) == 12
    assert sum(1 for t in catalog.techniques.values() if t.isSubTechnique) == 497
    assert sum(1 for t in catalog.techniques.values() if t.successors) == 149

    # Exact ID lookup only; unknown and malformed IDs are None.
    for tid in ("T9999", "T1566.999", "t1566.001", " T1566.001", "T1566.001 ", "", "T156"):
        assert catalog.lookup(tid) is None


def _write_catalog(tmp_path: Path, raw: Any, name: str = "catalog.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path


def _minimal_catalog() -> dict[str, Any]:
    return {
        "catalogVersion": "attack-enterprise-20.2",
        "sourceUrl": "https://example.invalid/source.json",
        "sourceRelease": "ATT&CK-v20.2",
        "sourceSha256": "0" * 64,
        "techniques": [
            {
                "id": "T1000",
                "name": "Synthetic Parent",
                "tactics": ["execution"],
                "isSubTechnique": False,
                "revoked": False,
                "deprecated": False,
                "successors": [],
            },
            {
                "id": "T1000.001",
                "name": "Synthetic Child",
                "tactics": ["execution"],
                "isSubTechnique": True,
                "revoked": False,
                "deprecated": False,
                "successors": ["T1001"],
            },
            {
                "id": "T1001",
                "name": "Synthetic Successor",
                "tactics": ["execution"],
                "isSubTechnique": False,
                "revoked": False,
                "deprecated": False,
                "successors": [],
            },
        ],
    }


def test_load_attack_catalog_accepts_valid_file_and_fails_closed(
    tmp_path: Path,
) -> None:
    raw = _minimal_catalog()
    ok = load_attack_catalog(_write_catalog(tmp_path, raw))
    assert ok.catalogVersion == "attack-enterprise-20.2"
    assert len(ok.techniques) == 3
    assert ok.lookup("T1000.001").successors == ("T1001",)  # type: ignore[union-attr]
    assert ok.lookup("T1002") is None

    broken_cases: list[tuple[str, Any]] = []

    dup = _minimal_catalog()
    dup["techniques"].append(copy.deepcopy(dup["techniques"][0]))
    broken_cases.append(("duplicate id", dup))

    orphan = _minimal_catalog()
    orphan["techniques"][2]["successors"] = ["T9999"]
    broken_cases.append(("orphan successor", orphan))

    empty_tactics = _minimal_catalog()
    empty_tactics["techniques"][0]["tactics"] = []
    broken_cases.append(("empty tactics", empty_tactics))

    wrong_sub = _minimal_catalog()
    wrong_sub["techniques"][0]["isSubTechnique"] = True
    broken_cases.append(("parent flagged sub", wrong_sub))

    wrong_sub2 = _minimal_catalog()
    wrong_sub2["techniques"][1]["isSubTechnique"] = False
    broken_cases.append(("child flagged parent", wrong_sub2))

    bad_id = _minimal_catalog()
    bad_id["techniques"][0]["id"] = "T12"
    broken_cases.append(("bad id", bad_id))

    bad_tactic = _minimal_catalog()
    bad_tactic["techniques"][0]["tactics"] = [""]
    broken_cases.append(("bad tactic", bad_tactic))

    dup_tactic = _minimal_catalog()
    dup_tactic["techniques"][0]["tactics"] = ["execution", "execution"]
    broken_cases.append(("duplicate tactic", dup_tactic))

    dup_successor = _minimal_catalog()
    dup_successor["techniques"][1]["successors"] = ["T1001", "T1001"]
    broken_cases.append(("duplicate successor", dup_successor))

    bad_version = _minimal_catalog()
    bad_version["catalogVersion"] = "attack-enterprise-20.1"
    broken_cases.append(("wrong catalog version", bad_version))

    bad_sha = _minimal_catalog()
    bad_sha["sourceSha256"] = "xyz"
    broken_cases.append(("bad source sha", bad_sha))

    bad_url = _minimal_catalog()
    bad_url["sourceUrl"] = ""
    broken_cases.append(("empty source url", bad_url))

    bad_release = _minimal_catalog()
    bad_release["sourceRelease"] = ""
    broken_cases.append(("empty source release", bad_release))

    missing_header = _minimal_catalog()
    missing_header.pop("sourceRelease")
    broken_cases.append(("missing header", missing_header))

    extra_header = _minimal_catalog()
    extra_header["extra"] = "nope"
    broken_cases.append(("extra header", extra_header))

    missing_field = _minimal_catalog()
    missing_field["techniques"][0].pop("revoked")
    broken_cases.append(("missing technique field", missing_field))

    extra_field = _minimal_catalog()
    extra_field["techniques"][0]["extra"] = 1
    broken_cases.append(("extra technique field", extra_field))

    empty_catalog = _minimal_catalog()
    empty_catalog["techniques"] = []
    broken_cases.append(("empty catalog", empty_catalog))

    not_list = _minimal_catalog()
    not_list["techniques"] = {}
    broken_cases.append(("techniques not a list", not_list))

    not_object = ["not", "an", "object"]
    broken_cases.append(("root not object", not_object))

    for label, bad in broken_cases:
        path = _write_catalog(tmp_path, bad, f"bad-{abs(hash(label))}.json")
        with pytest.raises(AttackCatalogIntegrityError):
            load_attack_catalog(path)

    malformed = tmp_path / "malformed.json"
    malformed.write_text('{"catalogVersion": ', encoding="utf-8")
    with pytest.raises(AttackCatalogIntegrityError):
        load_attack_catalog(malformed)
    with pytest.raises(AttackCatalogIntegrityError):
        load_attack_catalog(tmp_path / "missing.json")
    utf16 = tmp_path / "bad-encoding.json"
    utf16.write_bytes(b"\xff\xfe\x00\x00")
    with pytest.raises(AttackCatalogIntegrityError):
        load_attack_catalog(utf16)


def test_attack_catalog_validate_rechecks_direct_instances() -> None:
    base = load_attack_catalog(ATTACK_DATA_FILE)
    base.validate()
    # Replace one entry with a version that has an orphan successor.
    bad_entry = AttackTechnique.model_validate(
        {
            "id": "T1566.001",
            "name": "Spearphishing Attachment",
            "tactics": ["initial-access"],
            "isSubTechnique": True,
            "revoked": False,
            "deprecated": False,
            "successors": ["T9999"],
        }
    )
    techniques = dict(base.techniques)
    techniques["T1566.001"] = bad_entry
    bad = AttackCatalog(
        catalogVersion=base.catalogVersion,
        sourceUrl=base.sourceUrl,
        sourceRelease=base.sourceRelease,
        sourceSha256=base.sourceSha256,
        techniques=techniques,
    )
    with pytest.raises(AttackCatalogIntegrityError):
        bad.validate()


EXPECTED_TELEMETRY: dict[str, tuple[str, tuple[str, ...], str, tuple[str, ...]]] = {
    "T1566.001": (
        "windows_sysmon",
        ("sysmon", "microsoft_sysmon"),
        "PROCESS",
        ("ParentImage", "Image", "CommandLine"),
    ),
    "T1059.001": (
        "windows_sysmon",
        ("sysmon", "microsoft_sysmon"),
        "PROCESS",
        ("Image", "CommandLine", "ParentImage", "User"),
    ),
    "T1053.005": (
        "windows_sysmon",
        ("sysmon", "microsoft_sysmon"),
        "PROCESS",
        ("Image", "CommandLine", "ParentImage", "User"),
    ),
    "T1071.001": (
        "proxy",
        ("web_proxy", "squid"),
        "NETWORK",
        ("src_ip", "url", "method", "bytes_out", "user_agent"),
    ),
    "T1003.001": (
        "windows_sysmon",
        ("sysmon", "microsoft_sysmon"),
        "PROCESS",
        ("Image", "CommandLine", "ParentImage", "TargetImage"),
    ),
}


def test_attack_telemetry_starting_set_and_lookup() -> None:
    assert ATTACK_TELEMETRY_VERSION == "attack-telemetry-v1"
    assert TELEMETRY_CATALOG_VERSION == ATTACK_TELEMETRY_VERSION
    assert set(ATTACK_TELEMETRY) == set(EXPECTED_TELEMETRY)
    assert len(ATTACK_TELEMETRY) == 5

    for tid, (source, aliases, purpose, fields) in EXPECTED_TELEMETRY.items():
        spec = ATTACK_TELEMETRY[tid]
        assert isinstance(spec, TelemetryTechniqueSpec)
        assert spec.version == "attack-telemetry-v1"
        assert spec.techniqueId == tid
        assert len(spec.requirements) == 1
        req = spec.requirements[0]
        assert isinstance(req, TelemetrySourceSpec)
        assert req.source == source
        assert req.aliases == aliases
        assert req.purpose == purpose
        assert req.fields == fields
        assert normalize_source_token(req.source) == req.source
        for alias in req.aliases:
            assert normalize_source_token(alias) == alias
            assert alias != req.source
        assert len(set(req.fields)) == len(req.fields)
        entry = ATTACK_CATALOG.lookup(tid)
        assert entry is not None
        assert not entry.revoked
        assert not entry.deprecated
        assert lookup_telemetry(tid) is spec

    assert lookup_telemetry("T1099.999") is None
    assert lookup_telemetry("T9999") is None
    assert lookup_telemetry("T1099") is None  # revoked in ATT&CK
    assert lookup_telemetry("T1566") is None  # active, but not in the starting set
    assert lookup_telemetry("t1566.001") is None


def test_normalize_source_token() -> None:
    assert normalize_source_token("  Microsoft Sysmon  ") == "microsoft_sysmon"
    assert normalize_source_token("WEB-PROXY / Squid!!") == "web_proxy_squid"
    assert normalize_source_token("CrowdStrike Falcon (EDR)") == "crowdstrike_falcon_edr"
    assert normalize_source_token("A__B---C") == "a_b_c"
    assert normalize_source_token("Sysmon\nEDR") == "sysmon_edr"
    assert normalize_source_token("a" * 120) == "a" * 80
    truncated = normalize_source_token("Web Proxy " * 20)
    assert truncated == "web_proxy_" * 7 + "web_proxy"
    assert len(truncated) == 79
    assert normalize_source_token(truncated) == truncated
    assert normalize_source_token("") == ""
    assert normalize_source_token("   ") == ""
    assert normalize_source_token("___---!!!") == ""
    # Documented deviation: leading/trailing underscores are stripped too.
    assert normalize_source_token("__Sysmon__") == "sysmon"
    assert normalize_source_token("a..b") == "a_b"
    assert normalize_source_token("windows.sysmon-v1") == "windows_sysmon_v1"


def test_normalize_source_token_is_idempotent_and_valid_at_boundaries() -> None:
    valid_token = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
    raw_inputs = (
        "a" * 79 + "_" + "b" * 10,  # truncation originally left a trailing "_"
        "a" * 79 + "_" + "b",
        "a" * 80,
        "a" * 81,
        "A" * 79 + "-" + "B" * 10,
        "_" + "a" * 79 + "_" + "b" * 10,
        "a" * 80 + "_",
        "a_b" * 40,
        "a_b" * 41,
        "",
        "   ",
        "___---!!!",
        "__Sysmon__",
        "A__B---C",
    )
    for raw in raw_inputs:
        normalized = normalize_source_token(raw)
        assert len(normalized) <= 80
        assert normalized == normalize_source_token(normalized)
        if normalized:
            assert valid_token.fullmatch(normalized) is not None
            assert DataRequirement.model_validate(
                {"source": normalized, "fields": [], "purpose": "PROCESS"}
            ).source == normalized
            assert RequirementCoverage.model_validate(
                {"source": normalized, "status": "READY"}
            ).source == normalized
        else:
            # Explicitly empty only when the input has no alphanumeric content;
            # an empty token is rejected by every SourceToken consumer.
            assert not re.search(r"[a-z0-9]", raw.casefold())
            with pytest.raises(PydanticValidationError):
                DataRequirement.model_validate(
                    {"source": normalized, "fields": [], "purpose": "PROCESS"}
                )
            with pytest.raises(PydanticValidationError):
                RequirementCoverage.model_validate(
                    {"source": normalized, "status": "READY"}
                )
            with pytest.raises(PydanticValidationError):
                TelemetrySourceSpec.model_validate(
                    {"source": normalized, "purpose": "PROCESS"}
                )

    assert normalize_source_token("a" * 79 + "_" + "b" * 10) == "a" * 79
    assert normalize_source_token("a" * 80) == "a" * 80
    assert normalize_source_token("a" * 81) == "a" * 80
    assert normalize_source_token("_" + "a" * 79 + "_" + "b" * 10) == "a" * 79
    assert normalize_source_token("a" * 80 + "_") == "a" * 80
    assert normalize_source_token("___---!!!") == ""


def _telemetry_row(
    technique_id: str = "T1566.001",
    *,
    source: str = "windows_sysmon",
    aliases: tuple[str, ...] = ("sysmon",),
    purpose: str = "PROCESS",
    fields: tuple[str, ...] = ("Image",),
) -> TelemetryTechniqueSpec:
    return TelemetryTechniqueSpec.model_validate(
        {
            "version": "attack-telemetry-v1",
            "techniqueId": technique_id,
            "requirements": [
                {
                    "source": source,
                    "aliases": list(aliases),
                    "purpose": purpose,
                    "fields": list(fields),
                }
            ],
        }
    )


def test_telemetry_spec_validators_reject_bad_shapes() -> None:
    good = {
        "version": "attack-telemetry-v1",
        "techniqueId": "T1566.001",
        "requirements": [
            {
                "source": "windows_sysmon",
                "aliases": ["sysmon"],
                "purpose": "PROCESS",
                "fields": ["Image", "CommandLine"],
            }
        ],
    }
    assert TelemetryTechniqueSpec.model_validate(good).techniqueId == "T1566.001"
    # version defaults to attack-telemetry-v1.
    no_version = {k: v for k, v in good.items() if k != "version"}
    assert TelemetryTechniqueSpec.model_validate(no_version).version == "attack-telemetry-v1"

    bad_specs: list[tuple[str, dict[str, Any]]] = []
    for version in ("attack-telemetry-v2", "", 2):
        bad = copy.deepcopy(good)
        bad["version"] = version
        bad_specs.append((f"version {version}", bad))
    for tid in ("T9999", "T1099", "T1153", "t1566.001", "", "T1566.001.1"):
        bad = copy.deepcopy(good)
        bad["techniqueId"] = tid
        bad_specs.append((f"techniqueId {tid}", bad))
    bad = copy.deepcopy(good)
    bad["requirements"] = []
    bad_specs.append(("no requirements", bad))
    bad = copy.deepcopy(good)
    bad["requirements"] = copy.deepcopy(bad["requirements"] * 4)
    bad_specs.append(("too many requirements", bad))
    bad = copy.deepcopy(good)
    bad["requirements"].append(copy.deepcopy(bad["requirements"][0]))
    bad_specs.append(("duplicate requirement source", bad))
    bad = copy.deepcopy(good)
    bad["extra"] = 1
    bad_specs.append(("extra", bad))

    for alias in (
        "Sysmon",
        "microsoft sysmon",
        "sysmon!",
        "x" * 81,
        "windows_sysmon",
        "",
    ):
        bad = copy.deepcopy(good)
        bad["requirements"][0]["aliases"] = [alias]
        bad_specs.append((f"bad alias {alias!r}", bad))
    for source in (
        "Windows Sysmon",
        "Sysmon",
        "windows sysmon",
        "x" * 81,
        "",
        "_sysmon",
        "sysmon_",
        "a..b",
        "a__b",
    ):
        bad = copy.deepcopy(good)
        bad["requirements"][0]["source"] = source
        bad_specs.append((f"bad source {source!r}", bad))
    bad = copy.deepcopy(good)
    bad["requirements"][0]["aliases"] = ["sysmon", "sysmon"]
    bad_specs.append(("duplicate alias", bad))
    bad = copy.deepcopy(good)
    bad["requirements"][0]["purpose"] = "HTTP"
    bad_specs.append(("bad purpose", bad))
    for field in (
        "",
        "1abc",
        "bad field",
        "a" * 101,
        "a" * 121,
        "field!",
        "field\n",
    ):
        bad = copy.deepcopy(good)
        bad["requirements"][0]["fields"] = [field]
        bad_specs.append((f"bad field {field!r}", bad))
    bad = copy.deepcopy(good)
    bad["requirements"][0]["fields"] = ["Image", "Image"]
    bad_specs.append(("duplicate field", bad))
    bad = copy.deepcopy(good)
    bad["requirements"][0]["fields"] = [f"Field{i}" for i in range(11)]
    bad_specs.append(("11 fields", bad))
    bad = copy.deepcopy(good)
    bad["requirements"][0]["fields"] = [f"Field{i}" for i in range(21)]
    bad_specs.append(("too many fields", bad))
    bad = copy.deepcopy(good)
    bad["requirements"][0]["extra"] = 1
    bad_specs.append(("extra requirement key", bad))

    for _label, payload in bad_specs:
        with pytest.raises(PydanticValidationError):
            TelemetryTechniqueSpec.model_validate(payload)

    # Empty aliases/fields, the exact 10/100 bounds, and a root technique work.
    assert _telemetry_row(aliases=(), fields=()).requirements[0].fields == ()
    maxed = _telemetry_row(
        fields=(("x" * 100), *(f"Field{i}" for i in range(9)))
    )
    assert len(maxed.requirements[0].fields) == 10
    assert all(len(field) <= 100 for field in maxed.requirements[0].fields)
    assert _telemetry_row("T1566").techniqueId == "T1566"

    row = _telemetry_row()
    with pytest.raises(PydanticValidationError):
        row.techniqueId = "T1059.001"  # type: ignore[misc]


def test_telemetry_catalog_rows_fit_assessment_and_catalog_rejects_wide_rows() -> None:
    assert TelemetryField is ExactFieldName
    for spec in ATTACK_TELEMETRY.values():
        for requirement in spec.requirements:
            data = DataRequirement.model_validate(
                {
                    "source": requirement.source,
                    "fields": list(requirement.fields),
                    "purpose": requirement.purpose,
                }
            )
            assert data.source == requirement.source
            assert data.fields == requirement.fields
            coverage = RequirementCoverage.model_validate(
                {
                    "source": requirement.source,
                    "matchedSource": requirement.source,
                    "requiredFields": list(requirement.fields),
                    "matchedFields": list(requirement.fields),
                    "missingFields": [],
                    "status": "READY",
                }
            )
            assert coverage.source == requirement.source
            assert coverage.requiredFields == requirement.fields
            assert coverage.matchedFields == requirement.fields

    # The catalog validator rejects constructed rows outside assessment bounds:
    # 11 fields or a 101-character field name.
    base = ATTACK_TELEMETRY["T1566.001"].requirements[0]
    bad_field_sets = (
        tuple(f"Field{i}" for i in range(11)),
        ("x" * 101,),
    )
    for fields in bad_field_sets:
        bad_row = TelemetryTechniqueSpec.model_construct(
            version="attack-telemetry-v1",
            techniqueId="T1566.001",
            requirements=(
                TelemetrySourceSpec.model_construct(
                    source=base.source,
                    aliases=base.aliases,
                    purpose=base.purpose,
                    fields=fields,
                ),
            ),
        )
        with pytest.raises(TelemetryCatalogIntegrityError):
            validate_telemetry_catalog({"T1566.001": bad_row})


def test_validate_telemetry_catalog_rejects_tampered_copies() -> None:
    current = dict(ATTACK_TELEMETRY)
    validated = validate_telemetry_catalog(current)
    assert dict(validated) == current

    # Unknown technique id (row mutated without re-validation).
    unknown = dict(current)
    unknown["T9999"] = current["T1566.001"].model_copy(
        update={"techniqueId": "T9999"}
    )
    with pytest.raises(ValueError):
        validate_telemetry_catalog(unknown)

    # Revoked and deprecated techniques are not active.
    for inactive in ("T1099", "T1153"):
        bad = dict(current)
        bad[inactive] = current["T1566.001"].model_copy(
            update={"techniqueId": inactive}
        )
        with pytest.raises(ValueError):
            validate_telemetry_catalog(bad)

    # The spec validator itself also rejects unknown and inactive techniques.
    for inactive in ("T9999", "T1099", "T1153"):
        bad_row = current["T1566.001"].model_copy(
            update={"techniqueId": inactive}
        )
        with pytest.raises(PydanticValidationError):
            TelemetryTechniqueSpec.model_validate(bad_row.model_dump(mode="python"))

    # Duplicate technique rows (sequence form makes duplicates expressible).
    with pytest.raises(ValueError):
        validate_telemetry_catalog([current["T1566.001"], current["T1566.001"]])

    # Mapping key must match the row's techniqueId.
    with pytest.raises(ValueError):
        validate_telemetry_catalog({"T1566.001": current["T1059.001"]})

    # Invalid field injected via model_construct bypasses the constructor and
    # must still be rejected by the catalog validator's re-validation.
    bad_row = TelemetryTechniqueSpec.model_construct(
        version="attack-telemetry-v1",
        techniqueId="T1566.001",
        requirements=(
            TelemetrySourceSpec.model_construct(
                source="windows_sysmon",
                aliases=("sysmon",),
                purpose="PROCESS",
                fields=("Image", "bad field"),
            ),
        ),
    )
    with pytest.raises(ValueError):
        validate_telemetry_catalog({"T1566.001": bad_row})

    # Inactive technique injected via model_construct is also rejected.
    inactive_row = TelemetryTechniqueSpec.model_construct(
        version="attack-telemetry-v1",
        techniqueId="T1099",
        requirements=(
            TelemetrySourceSpec(
                source="windows_sysmon",
                aliases=("sysmon",),
                purpose="PROCESS",
                fields=("Image",),
            ),
        ),
    )
    with pytest.raises(ValueError):
        validate_telemetry_catalog({"T1099": inactive_row})

    # An empty mapping or row sequence is rejected.
    for empty in ({}, []):
        with pytest.raises(TelemetryCatalogIntegrityError):
            validate_telemetry_catalog(empty)

    # An injected attack catalog can only narrow the accepted rows.
    validate_telemetry_catalog(current, attack_catalog=ATTACK_CATALOG)
    missing_technique = dict(ATTACK_CATALOG.techniques)
    missing_technique.pop("T1566.001")
    narrowed = AttackCatalog(
        catalogVersion=ATTACK_CATALOG.catalogVersion,
        sourceUrl=ATTACK_CATALOG.sourceUrl,
        sourceRelease=ATTACK_CATALOG.sourceRelease,
        sourceSha256=ATTACK_CATALOG.sourceSha256,
        techniques=missing_technique,
    )
    with pytest.raises(TelemetryCatalogIntegrityError):
        validate_telemetry_catalog(current, attack_catalog=narrowed)
    revoked_techniques = dict(ATTACK_CATALOG.techniques)
    revoked_techniques["T1566.001"] = ATTACK_CATALOG.techniques[
        "T1566.001"
    ].model_copy(update={"revoked": True})
    narrowed = AttackCatalog(
        catalogVersion=ATTACK_CATALOG.catalogVersion,
        sourceUrl=ATTACK_CATALOG.sourceUrl,
        sourceRelease=ATTACK_CATALOG.sourceRelease,
        sourceSha256=ATTACK_CATALOG.sourceSha256,
        techniques=revoked_techniques,
    )
    with pytest.raises(TelemetryCatalogIntegrityError):
        validate_telemetry_catalog(current, attack_catalog=narrowed)


def _new_module_paths() -> list[Path]:
    import app.modules.hunting.attack_catalog as attack_catalog_module
    import app.modules.hunting.attack_telemetry as attack_telemetry_module
    import app.modules.hunting.hypothesis_assessment as assessment_module

    return [
        Path(assessment_module.__file__).resolve(),
        Path(attack_catalog_module.__file__).resolve(),
        Path(attack_telemetry_module.__file__).resolve(),
    ]


def test_new_modules_have_no_network_db_tokens_and_do_not_import_legacy_requirements() -> None:
    forbidden = re.compile(r"httpx|requests|urllib|aiohttp|socket|psycopg|sqlalchemy")
    paths = _new_module_paths()
    assert len(paths) == 3
    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert forbidden.findall(source) == [], path
        assert "technique_requirements" not in source, path
        assert "app.integrations" not in source, path
        assert "app.modules.memory" not in source, path
        assert "cloud_model_adapter" not in source, path


def test_import_and_validation_run_without_any_socket() -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    script = (
        "from tests.m8_llm_spy import socket_guard\n"
        "with socket_guard():\n"
        "    import app.modules.hunting.hypothesis_assessment as ha\n"
        "    import app.modules.hunting.attack_catalog as ac\n"
        "    import app.modules.hunting.attack_telemetry as at\n"
        "    assert ac.ATTACK_CATALOG.lookup('T1566.001') is not None\n"
        "    assert at.lookup_telemetry('T1566.001') is not None\n"
        "    assert at.ATTACK_TELEMETRY_VERSION == 'attack-telemetry-v1'\n"
        "print('M14-01 IMPORT OK')\n"
    )
    env = {**os.environ, "PYTHONPATH": str(backend_dir)}
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert "M14-01 IMPORT OK" in proc.stdout

    with socket_guard():
        assessment = HypothesisAssessment.model_validate(_assessment_payload())
        assert assessment.tenantFeasibility == "READY"
        sealed = seal_hypothesis_proposal_v2(_v2_payload())
        assert HypothesisProposalV2.model_validate(sealed.model_dump(mode="json")) == sealed
        catalog = load_attack_catalog(ATTACK_DATA_FILE)
        assert catalog.lookup("T1566.001") is not None
        telemetry = validate_telemetry_catalog(dict(ATTACK_TELEMETRY))
        assert telemetry["T1071.001"].requirements[0].source == "proxy"
