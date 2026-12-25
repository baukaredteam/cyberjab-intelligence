"""S0-S2 harness tests: RunContext, IntelBrief, HypothesisProposal[], card.

Pure tests pin the deterministic S1/S2 stage contracts, G1/G2 gate refusals,
tenant-scoped in-contour few-shot, the four-field cloud egress and the
`HuntHypothesisCard` composition. Database/HTTP tests prove the vertical slice
S0 -> S1 -> S2 over the harness definers on the disposable test database:
repair <= 2 then NO_GO, UNKNOWN parks without a model call, token/cost budget,
egress spy and unified advance/PolicyGate lock order. All data is synthetic.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ForbiddenError
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudHypothesisRequest,
    CloudModelAdapter,
    CloudModelResponseRef,
    InContourHypothesisModel,
    InMemoryAuditSink,
    canonical_body,
)
from app.integrations.model_port.cloud_model_config import CloudModelProviderConfig
from app.main import create_app
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    AdvanceArtifact,
    AdvanceRequest,
    HarnessAdvanceBlocked,
    HarnessSelfReviewDenied,
    HypothesisProposalBatch,
    IntelBrief,
    RunContext,
    RunCreateRequest,
    TriggerRef,
    digest_body,
    seal_hypothesis_proposal,
    trigger_digest,
)
from app.modules.harness.gates import (
    StageArtifactInvalid,
    evaluate_g1,
    evaluate_g2,
    parse_hypothesis_batch,
    parse_intel_brief,
)
from app.modules.harness.orchestrator import Orchestrator
from app.modules.harness.policy_gate import PolicyGate, ToolRequest
from app.modules.harness.run_service import create_run, get_run
from app.modules.harness.stages.card_composition import (
    assert_not_self_review,
    compose_hunt_card,
)
from app.modules.harness.stages.hypothesis import (
    ModelUsage,
    StageBudgetStopped,
    build_hypothesis_batch,
)
from app.modules.harness.stages.intel import build_intel_brief
from app.modules.hunting.contracts import (
    HuntAdmiralty,
    HuntEvidenceQuote,
    HuntHypothesisCard,
)
from app.modules.hunting.evidence_verifier import verify_quote
from app.modules.hunting.few_shot import FewShotExample, InMemoryFewShotFeedback
from app.modules.hunting.hunt_card_generator import HuntReportRevision
from app.modules.identity.scope import apply_identity_scope
from tests.conftest import build_settings
from tests.m8_llm_spy import LLMSpy, detect_forbidden, socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0046"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000115a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000115b00")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-000000115a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000115a02")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-000000115b01")
REVIEWER_B = uuid.UUID("00000000-0000-4000-8000-000000115b02")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000115a11")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-000000115a12")
REPORT_A_UNKNOWN = uuid.UUID("00000000-0000-4000-8000-000000115a13")
REVISION_A_UNKNOWN = uuid.UUID("00000000-0000-4000-8000-000000115a14")
REPORT_A_NOTECH = uuid.UUID("00000000-0000-4000-8000-000000115a17")
REVISION_A_NOTECH = uuid.UUID("00000000-0000-4000-8000-000000115a18")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000115b11")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-000000115b12")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000115a21")
MATCH_A_UNKNOWN = uuid.UUID("00000000-0000-4000-8000-000000115a22")
MATCH_A_NOTECH = uuid.UUID("00000000-0000-4000-8000-000000115a23")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000115b21")
PROFILE_A = uuid.UUID("00000000-0000-4000-8000-000000115a31")
PROFILE_B = uuid.UUID("00000000-0000-4000-8000-000000115b31")
INVENTORY_A = uuid.UUID("00000000-0000-4000-8000-000000115a41")
INVENTORY_B = uuid.UUID("00000000-0000-4000-8000-000000115b41")

DIGEST_A = "a1" * 32
DIGEST_A_UNKNOWN = "a2" * 32
DIGEST_A_NOTECH = "a4" * 32
DIGEST_B = "b1" * 32
PROFILE_DIGEST_A = "c1" * 32
PROFILE_DIGEST_B = "c2" * 32
INVENTORY_DIGEST_A = "d1" * 32
INVENTORY_DIGEST_B = "d2" * 32
RUN_ID = uuid.UUID("00000000-0000-4000-8000-000000115f01")
REPORT_ID = uuid.UUID("00000000-0000-4000-8000-000000115f11")
REVISION_ID = uuid.UUID("00000000-0000-4000-8000-000000115f12")
REPORT_DIGEST = "ab" * 32

TECHNIQUE = "T1059.001"
TECHNIQUE_SECOND = "T1053.005"
TECHNIQUE_EXTRA = "T1059.003"
REPORT_BODY = (
    "SYNTHETIC_REPORT_BODY_ The actor exploited a public-facing gateway. "
    "The loader executes PowerShell commands via technique T1059.001 on Windows hosts. "
    "Persistence uses a scheduled task via technique T1053.005 on Windows hosts."
)
EVIDENCE_SENTENCE = (
    "The loader executes PowerShell commands via technique T1059.001 on Windows hosts."
)
EVIDENCE_SENTENCE_SECOND = (
    "Persistence uses a scheduled task via technique T1053.005 on Windows hosts."
)
BUDGET = {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 12, "maxStages": 12}
REPORT_REF = {
    "reportId": str(REPORT_A),
    "reportRevisionId": str(REVISION_A),
    "reportDigest": DIGEST_A,
}
REPORT_REF_UNKNOWN = {
    "reportId": str(REPORT_A_UNKNOWN),
    "reportRevisionId": str(REVISION_A_UNKNOWN),
    "reportDigest": DIGEST_A_UNKNOWN,
}
REPORT_REF_NOTECH = {
    "reportId": str(REPORT_A_NOTECH),
    "reportRevisionId": str(REVISION_A_NOTECH),
    "reportDigest": DIGEST_A_NOTECH,
}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _report(**overrides: Any) -> HuntReportRevision:
    values: dict[str, Any] = {
        "report_id": REPORT_ID,
        "report_revision_id": REVISION_ID,
        "revision_no": 1,
        "report_digest": REPORT_DIGEST,
        "title": "Synthetic M11 report",
        "body": REPORT_BODY,
        "affected_platforms": ("windows_sysmon",),
        "applicability": "partial",
        "sectors": ("aviation",),
        "geography": ("Kazakhstan",),
    }
    values.update(overrides)
    return HuntReportRevision(**values)


def _context(
    *,
    customer_id: uuid.UUID = CUSTOMER_A,
    run_id: uuid.UUID = RUN_ID,
    report_id: uuid.UUID = REPORT_ID,
    report_revision_id: uuid.UUID = REVISION_ID,
    report_digest: str = REPORT_DIGEST,
) -> RunContext:
    ref = TriggerRef.model_validate(
        {
            "reportId": str(report_id),
            "reportRevisionId": str(report_revision_id),
            "reportDigest": report_digest,
        }
    )
    return RunContext.model_validate(
        {
            "schemaVersion": 1,
            "customerId": str(customer_id),
            "runId": str(run_id),
            "trigger": {
                "kind": "REPORT_REVISION",
                "ref": ref.model_dump(mode="json"),
                "triggerDigest": trigger_digest(ref),
            },
            "reportId": str(report_id),
            "reportRevisionId": str(report_revision_id),
            "reportDigest": report_digest,
            "profileRevisionId": str(PROFILE_A),
            "profileDigest": PROFILE_DIGEST_A,
            "inventoryRevisionId": str(INVENTORY_A),
            "inventoryDigest": INVENTORY_DIGEST_A,
            "relevance": {
                "outcome": "MATCH",
                "ruleVersion": "relevance-v1",
                "factors": [
                    "geography:MATCH",
                    "platform:MATCH",
                    "sector:MATCH",
                    "siem_inventory:UNKNOWN",
                ],
            },
            "scope": {"assets": ["asset-a"], "segments": ["segment-a"], "exclusions": []},
            "budget": dict(BUDGET),
            "stageSetVersion": STAGE_SET_VERSION,
        }
    )


def _quote(sentence: str = EVIDENCE_SENTENCE, **overrides: Any) -> HuntEvidenceQuote:
    values: dict[str, Any] = {
        "quote": sentence,
        "reportRevisionId": REVISION_ID,
        "reportDigest": REPORT_DIGEST,
        "verified": True,
    }
    values.update(overrides)
    return HuntEvidenceQuote.model_validate(values)


def _proposal(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(RUN_ID),
        "reportId": str(REPORT_ID),
        "reportRevisionId": str(REVISION_ID),
        "reportDigest": REPORT_DIGEST,
        "statement": (
            "Detect PowerShell execution consistent with T1059.001 in approved telemetry."
        ),
        "techniqueId": TECHNIQUE,
        "logSourceType": "windows_sysmon",
        "evidence": [_quote().model_dump(mode="json")],
        "alternatives": ["Benign administrative scripting."],
        "expectedMalicious": "Encoded PowerShell spawned by an office process.",
        "expectedBenign": "Approved IT automation running PowerShell.",
        "disproofCriterion": "No matching process events during the confirmed window.",
        "admiraltyProposal": {
            "sourceReliability": "B",
            "informationCredibility": "2",
            "confidence": "HIGH",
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
            "reasons": ["Deterministic workflow rubric; not a probability."],
            "convention": "WORKFLOW_NOT_PROBABILITY",
        },
    }
    values.update(overrides)
    return seal_hypothesis_proposal(values)


def _batch(*proposals: Any) -> HypothesisProposalBatch:
    return HypothesisProposalBatch.model_validate(
        {
            "schemaVersion": 1,
            "customerId": str(CUSTOMER_A),
            "runId": str(RUN_ID),
            "proposals": [p.model_dump(mode="json") for p in proposals],
        }
    )


def _artifact(
    artifact_type: str,
    stage: str,
    body: Any,
    *,
    artifact_id: uuid.UUID | None = None,
    customer_id: uuid.UUID = CUSTOMER_A,
    run_id: uuid.UUID = RUN_ID,
) -> dict[str, Any]:
    dumped = body.model_dump(mode="json") if hasattr(body, "model_dump") else dict(body)
    return {
        "id": artifact_id or uuid.uuid4(),
        "customer_id": customer_id,
        "run_id": run_id,
        "artifact_type": artifact_type,
        "stage": stage,
        "body": dumped,
        "digest": digest_body(dumped),
    }


def _run(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {"id": RUN_ID, "customer_id": CUSTOMER_A}
    values.update(overrides)
    return values


class _Registry:
    def organization_alias(self, customer_id: uuid.UUID) -> str:
        assert customer_id == CUSTOMER_A
        return "Client A"

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]:
        return ("CommandLine", "Image", "ParentImage")

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]:
        return ("windows_sysmon",)


def _config() -> CloudModelProviderConfig:
    return CloudModelProviderConfig(
        alias="openai",
        modelRef="neutral-cloud-hypothesis",
        apiKeyRef="vault://synthetic/m11-04/provider-key",
        endpointRef="https://provider.invalid/v1/hypothesis",
        allowedHosts=("provider.invalid",),
        enabled=True,
        egressEnabled=True,
        maxAttempts=1,
        timeoutMs=5000,
        ratePerMinute=10,
        maxConcurrency=1,
    )


def _spy(text: str = "Synthetic hunt hypothesis paragraph.") -> LLMSpy:
    return LLMSpy(
        response={
            "text": text,
            "usage": {"prompt_tokens": 20, "completion_tokens": 15},
        }
    )


def _cloud_model(spy: LLMSpy) -> CloudModelAdapter:
    return CloudModelAdapter(
        config=_config(),
        transport=spy,
        secret_resolver=spy,
        audit_sink=InMemoryAuditSink(),
        api_key_ref="vault://synthetic/m11-04/analyst-key",
        env={},
        sleeper=lambda seconds: None,
    )


class _TenantFewShot:
    """Tenant-keyed fake: stages must only ever ask for their own customer."""

    def __init__(self, examples: Mapping[uuid.UUID, Sequence[FewShotExample]]) -> None:
        self._examples = examples
        self.asked_customer_ids: list[uuid.UUID] = []

    def examples_for(
        self,
        *,
        customer_id: uuid.UUID,
        sector: str,
        technique_id: str,
        limit: int = 3,
    ) -> tuple[FewShotExample, ...]:
        self.asked_customer_ids.append(customer_id)
        selected = tuple(
            example
            for example in self._examples.get(customer_id, ())
            if example.sector.casefold() == sector.casefold()
            and example.techniqueId == technique_id
        )
        return selected[:limit]


class _CountingModel:
    model_ref = "counting-stub"

    def __init__(self) -> None:
        self.calls = 0

    def complete_hypothesis(
        self,
        request: CloudHypothesisRequest,
        *,
        customer_id: uuid.UUID,
        budget: Any,
    ) -> CloudModelResponseRef:
        self.calls += 1
        raise AssertionError("model must not be called")


def test_intel_brief_is_deterministic_verified_and_frozen() -> None:
    context = _context()
    report = _report()
    brief = build_intel_brief(context, report)
    assert brief == build_intel_brief(context, report)
    assert brief.customerId == CUSTOMER_A and brief.runId == RUN_ID
    assert len(brief.judgments) == 2
    assert len(brief.techniques) == 2
    for judgment in brief.judgments:
        assert judgment.quotes
        assert judgment.alternatives
        assert judgment.whatWouldChangeIt
        for quote in judgment.quotes:
            assert verify_quote(report.body, quote) is True
    assert all(technique.mode == "OBSERVED" for technique in brief.techniques)
    assert brief.iocs == ()
    with pytest.raises(PydanticValidationError):
        brief.intelQuestion = "mutated"  # type: ignore[misc]
    with pytest.raises(PydanticValidationError):
        IntelBrief.model_validate({**brief.model_dump(mode="json"), "extra": True})


def test_g1_passes_deterministic_brief_and_rejects_non_substring_quote() -> None:
    run = _run()
    report = _report()
    brief = build_intel_brief(_context(), report)
    artifact = _artifact(
        "INTEL_BRIEF", "S1", brief, artifact_id=uuid.UUID("00000000-0000-4000-8000-000000115f21")
    )
    passed = evaluate_g1(
        run,
        artifact,
        report_text=report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
    )
    assert (passed.gate, passed.outcome) == ("G1", "PASS")

    body = brief.model_dump(mode="json")
    body["judgments"][0]["quotes"] = ["An invented sentence absent from the report."]
    tampered = _artifact("INTEL_BRIEF", "S1", body)
    rejected = evaluate_g1(
        run,
        tampered,
        report_text=report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
    )
    assert (rejected.outcome, rejected.reason_code) == ("FAIL", "QUOTE_NOT_SUBSTRING")
    assert parse_intel_brief(tampered).judgments[0].quotes == (
        "An invented sentence absent from the report.",
    )

    with pytest.raises(StageArtifactInvalid):
        parse_intel_brief({**artifact, "digest": "0" * 64})


def test_g1_rejects_integrity_defects_and_unclear_provenance() -> None:
    run = _run()
    report = _report()
    brief = build_intel_brief(_context(), report)
    body = brief.model_dump(mode="json")
    body["judgments"][0]["text"] = "The client is compromised according to the external report."
    defect = evaluate_g1(
        run,
        _artifact("INTEL_BRIEF", "S1", body),
        report_text=report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
    )
    assert (defect.outcome, defect.reason_code) == ("FAIL", "INTEGRITY_DEFECT")

    body = brief.model_dump(mode="json")
    body["judgments"][0]["alternatives"] = []
    missing = evaluate_g1(
        run,
        _artifact("INTEL_BRIEF", "S1", body),
        report_text=report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
    )
    assert (missing.outcome, missing.reason_code) == ("FAIL", "MISSING_ALTERNATIVE")

    body = brief.model_dump(mode="json")
    body["judgments"] = []
    unclear = evaluate_g1(
        run,
        _artifact("INTEL_BRIEF", "S1", body),
        report_text=report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
    )
    assert (unclear.outcome, unclear.reason_code) == ("FAIL", "UNCLEAR_PROVENANCE")

    body = brief.model_dump(mode="json")
    body["iocs"] = [{"value": "", "type": "ip", "label": "REPORTED", "seedOnly": True}]
    with pytest.raises(StageArtifactInvalid):
        parse_intel_brief(_artifact("INTEL_BRIEF", "S1", body))


def _g2(artifact: Mapping[str, Any], **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "report_text": REPORT_BODY,
        "report_revision_id": REVISION_ID,
        "report_digest": REPORT_DIGEST,
        "report_platforms": ("windows_sysmon",),
        "existing_keys": (),
    }
    values.update(overrides)
    return evaluate_g2(_run(), artifact, **values)


def test_g2_passes_valid_batch_and_keeps_m10_card_contract_unchanged() -> None:
    proposal = _proposal()
    batch = _batch(proposal)
    evaluated = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", batch))
    assert (evaluated.gate, evaluated.outcome) == ("G2", "PASS")
    assert parse_hypothesis_batch(_artifact("HYPOTHESIS_PROPOSAL", "S2", batch)) == batch

    context = _context()
    card = compose_hunt_card(
        proposal,
        context=context,
        created_at=datetime(2026, 12, 23, 9, 0, tzinfo=UTC),
    )
    assert isinstance(card, HuntHypothesisCard)
    assert set(HuntHypothesisCard.model_fields) == {
        "id",
        "customerId",
        "reportId",
        "reportDigest",
        "techniqueId",
        "logSourceType",
        "statement",
        "evidence",
        "admiralty",
        "aqlDraft",
        "status",
        "note",
        "linkedCustomerId",
        "linkedAsset",
        "contentDigest",
        "createdAt",
    }
    assert card.status == "PROPOSED"
    assert card.customerId == CUSTOMER_A
    assert card.admiralty == proposal.admiraltyProposal
    assert card.evidence and all(verify_quote(REPORT_BODY, q.quote) for q in card.evidence)
    assert len(card.contentDigest) == 64
    assert card.aqlDraft.staticCheck == "FAIL"


def test_g2_rejects_rubric_below_ten_and_dimension_one() -> None:
    base_dims = {
        "Specificity": 2,
        "Testability": 3,
        "Falsifiability": 3,
        "Relevance": 2,
        "PyramidLevel": 2,
    }
    below = _proposal(
        rubric={
            "score": 9,
            "dimensions": base_dims,
            "reasons": ["synthetic"],
            "convention": "WORKFLOW_NOT_PROBABILITY",
        }
    )
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(below)))
    assert (result.outcome, result.reason_code) == ("FAIL", "RUBRIC_BELOW_THRESHOLD")

    one = _proposal(
        rubric={
            "score": 11,
            "dimensions": {**base_dims, "Specificity": 1},
            "reasons": ["synthetic"],
            "convention": "WORKFLOW_NOT_PROBABILITY",
        }
    )
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(one)))
    assert (result.outcome, result.reason_code) == ("FAIL", "RUBRIC_DIMENSION_ONE")

    with pytest.raises(PydanticValidationError):
        _proposal(
            rubric={
                "score": 12,
                "dimensions": {**base_dims, "Specificity": 4},
                "convention": "WORKFLOW_NOT_PROBABILITY",
            }
        )


def test_g2_rejects_more_than_three_and_duplicates() -> None:
    proposals = [
        _proposal(statement=f"Synthetic hypothesis {index}", techniqueId=TECHNIQUE)
        for index in range(4)
    ]
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(*proposals)))
    assert (result.outcome, result.reason_code) == ("FAIL", "TOO_MANY_HYPOTHESES")

    duplicate = _proposal()
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(duplicate, duplicate)))
    assert (result.outcome, result.reason_code) == ("FAIL", "DUPLICATE_HYPOTHESIS")

    key = (
        str(CUSTOMER_A),
        str(REPORT_ID),
        duplicate.techniqueId,
        duplicate.contentDigest,
    )
    result = _g2(
        _artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(duplicate)),
        existing_keys=(key,),
    )
    assert (result.outcome, result.reason_code) == ("FAIL", "DUPLICATE_HYPOTHESIS")


def test_g2_rejects_unverified_evidence_and_missing_disproof_benign() -> None:
    invented = _proposal(
        evidence=[
            _quote("A sentence the report never contained.").model_dump(mode="json")
        ]
    )
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(invented)))
    assert (result.outcome, result.reason_code) == ("FAIL", "UNVERIFIED_EVIDENCE")

    wrong_revision = _proposal(
        evidence=[
            _quote(reportRevisionId=uuid.uuid4()).model_dump(mode="json")
        ]
    )
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(wrong_revision)))
    assert (result.outcome, result.reason_code) == ("FAIL", "UNVERIFIED_EVIDENCE")

    no_evidence = _proposal(evidence=[])
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(no_evidence)))
    assert (result.outcome, result.reason_code) == ("FAIL", "UNVERIFIED_EVIDENCE")

    no_alt = _proposal(alternatives=[])
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(no_alt)))
    assert (result.outcome, result.reason_code) == ("FAIL", "MISSING_ALTERNATIVE")

    no_benign = _proposal(expectedBenign="")
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(no_benign)))
    assert (result.outcome, result.reason_code) == ("FAIL", "MISSING_DISPROOF")

    no_disproof = _proposal(disproofCriterion="")
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(no_disproof)))
    assert (result.outcome, result.reason_code) == ("FAIL", "MISSING_DISPROOF")


def test_g2_rejects_admiralty_above_weakest_and_foreign_log_source() -> None:
    strong = _proposal(
        admiraltyProposal={
            "sourceReliability": "D",
            "informationCredibility": "4",
            "confidence": "HIGH",
        }
    )
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(strong)))
    assert (result.outcome, result.reason_code) == (
        "FAIL",
        "ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST",
    )

    source = _proposal(logSourceType="linux_auditd")
    result = _g2(_artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(source)))
    assert (result.outcome, result.reason_code) == ("FAIL", "INVALID_LOG_SOURCE")


def test_g2_rejects_proposal_outside_pinned_report_and_brief() -> None:
    foreign_report = _proposal(reportId=str(uuid.uuid4()))
    result = _g2(
        _artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(foreign_report)),
        report_id=REPORT_ID,
        allowed_techniques=(TECHNIQUE, TECHNIQUE_SECOND),
    )
    assert (result.outcome, result.reason_code) == ("FAIL", "REPORT_PIN_MISMATCH")

    foreign_revision = _proposal(reportRevisionId=str(uuid.uuid4()))
    result = _g2(
        _artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(foreign_revision)),
        report_id=REPORT_ID,
        allowed_techniques=(TECHNIQUE, TECHNIQUE_SECOND),
    )
    assert (result.outcome, result.reason_code) == ("FAIL", "REPORT_PIN_MISMATCH")

    outside_brief = _proposal(techniqueId=TECHNIQUE_EXTRA)
    result = _g2(
        _artifact("HYPOTHESIS_PROPOSAL", "S2", _batch(outside_brief)),
        report_id=REPORT_ID,
        allowed_techniques=(TECHNIQUE, TECHNIQUE_SECOND),
    )
    assert (result.outcome, result.reason_code) == ("FAIL", "TECHNIQUE_NOT_IN_BRIEF")


def test_g1_rejects_admiralty_above_accepted_weakest() -> None:
    report = _report()
    brief = build_intel_brief(_context(), report)
    forged = brief.model_copy(
        update={
            "admiraltyProposal": HuntAdmiralty(
                sourceReliability="A",
                informationCredibility="1",
                confidence="HIGH",
            )
        }
    )
    result = evaluate_g1(
        _run(),
        _artifact("INTEL_BRIEF", "S1", forged),
        report_text=report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
        accepted_admiralty=HuntAdmiralty(
            sourceReliability="D",
            informationCredibility="4",
            confidence="LOW",
        ),
    )
    assert (result.outcome, result.reason_code) == (
        "FAIL",
        "ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST",
    )


def test_self_review_guard_is_forbidden() -> None:
    with pytest.raises(HarnessSelfReviewDenied) as exc:
        assert_not_self_review(reviewer_id=ANALYST_A, author_id=ANALYST_A)
    assert isinstance(exc.value, ForbiddenError)
    assert_not_self_review(reviewer_id=REVIEWER_A, author_id=ANALYST_A)
    assert_not_self_review(reviewer_id=REVIEWER_A, author_id=None)


def test_hypothesis_stage_verifies_before_model_uses_tenant_few_shot_and_composes_card() -> None:
    context = _context()
    report = _report()
    question_canary = "SYNTHETIC_ANALYST_QUESTION_CANARY free text stays in contour"
    brief = build_intel_brief(context, report).model_copy(
        update={"intelQuestion": question_canary}
    )
    spy = _spy()
    model = _cloud_model(spy)
    assert model.api_key_ref == "vault://synthetic/m11-04/analyst-key"
    tenant_few_shot = _TenantFewShot(
        {
            CUSTOMER_A: (
                FewShotExample(
                    sector="aviation",
                    techniqueId=TECHNIQUE,
                    statement="Accepted precedent for tenant A only.",
                ),
            ),
            CUSTOMER_B: (
                FewShotExample(
                    sector="aviation",
                    techniqueId=TECHNIQUE,
                    statement="FOREIGN_TENANT_PRECEDENT_MUST_NOT_APPEAR",
                ),
            ),
        }
    )
    authorizations: list[tuple[str, dict[str, Any]]] = []
    usages: list[ModelUsage] = []

    def authorize(tool: str, arguments: Mapping[str, Any]) -> None:
        authorizations.append((tool, dict(arguments)))

    with socket_guard():
        batch, stage_usages = build_hypothesis_batch(
            context,
            report,
            brief,
            model=model,
            few_shot_source=tenant_few_shot,
            metadata_registry=_Registry(),
            sector="aviation",
            authorize=authorize,
            on_usage=usages.append,
        )

    assert set(tenant_few_shot.asked_customer_ids) == {CUSTOMER_A}
    assert CUSTOMER_B not in tenant_few_shot.asked_customer_ids
    assert [tool for tool, _ in authorizations] == [
        "read_few_shot",
        "complete_hypothesis",
        "read_few_shot",
        "complete_hypothesis",
        "propose_hypothesis",
    ]
    assert spy.attempts == len(batch.proposals) == 2
    assert len(stage_usages) == len(usages) == 2
    assert all(usage.tokens == 35 for usage in stage_usages)
    sent = spy.sent_text()
    assert detect_forbidden(sent) == {}
    assert "SYNTHETIC_REPORT_BODY_" not in sent
    assert "FOREIGN_TENANT_PRECEDENT_MUST_NOT_APPEAR" not in sent
    assert "Accepted precedent for tenant A only." not in sent
    assert question_canary not in sent
    assert "SYNTHETIC_ANALYST_QUESTION_CANARY" not in sent
    for call in spy.captured:
        assert set(call.body) == set(CLOUD_REQUEST_KEYS)
        assert call.body["techniqueId"] in {TECHNIQUE, TECHNIQUE_SECOND}
        assert call.headers["Authorization"] == "<MASKED>"
        assert detect_forbidden(call.body_bytes.decode("utf-8")) == {}

    first = batch.proposals[0]
    assert [technique_id for technique_id in (p.techniqueId for p in batch.proposals)] == [
        TECHNIQUE,
        TECHNIQUE_SECOND,
    ]
    assert first.evidence
    assert all(verify_quote(REPORT_BODY, q.quote) for q in first.evidence)
    assert first.rubric.score >= 10
    assert all(
        value >= 2 for value in first.rubric.dimensions.model_dump().values()
    )
    assert first.alternatives and first.expectedMalicious
    assert first.expectedBenign and first.disproofCriterion
    assert first.admiraltyProposal.confidence == "LOW"

    card = compose_hunt_card(
        first,
        context=context,
        created_at=datetime(2026, 12, 23, 9, 0, tzinfo=UTC),
    )
    assert card.status == "PROPOSED"
    assert "Accepted precedent for tenant A only." in card.statement
    assert all(verify_quote(REPORT_BODY, q.quote) for q in card.evidence)
    assert card.evidence[0].verified is True


def test_hypothesis_stage_in_contour_model_is_deterministic_and_socket_free() -> None:
    context = _context()
    report = _report()
    brief = build_intel_brief(context, report)
    model = InContourHypothesisModel()
    with socket_guard():
        first, first_usage = build_hypothesis_batch(
            context,
            report,
            brief,
            model=model,
            few_shot_source=InMemoryFewShotFeedback(),
            metadata_registry=_Registry(),
            sector="aviation",
        )
        second, _ = build_hypothesis_batch(
            context,
            report,
            brief,
            model=model,
            few_shot_source=InMemoryFewShotFeedback(),
            metadata_registry=_Registry(),
            sector="aviation",
        )
    assert first == second
    assert all(usage.tokens == 0 for usage in first_usage)
    assert "in-contour-metadata-only:" not in first.proposals[0].statement
    assert first.proposals[0].evidence


def test_hypothesis_stage_never_calls_model_when_policy_stops_or_no_evidence() -> None:
    context = _context()
    report = _report()
    brief = build_intel_brief(context, report)
    spy = _spy()

    def deny_generate(tool: str, arguments: Mapping[str, Any]) -> None:
        if tool == "complete_hypothesis":
            raise StageBudgetStopped()

    with pytest.raises(StageBudgetStopped):
        build_hypothesis_batch(
            context,
            report,
            brief,
            model=_cloud_model(spy),
            few_shot_source=InMemoryFewShotFeedback(),
            metadata_registry=_Registry(),
            sector="aviation",
            authorize=deny_generate,
        )
    assert spy.attempts == 0

    technique_free = build_intel_brief(
        context,
        _report(body="SYNTHETIC_REPORT_BODY_ No ATT&CK identifier appears here."),
    )
    batch, usages = build_hypothesis_batch(
        context,
        report,
        technique_free,
        model=_cloud_model(spy),
        few_shot_source=InMemoryFewShotFeedback(),
        metadata_registry=_Registry(),
        sector="aviation",
    )
    assert batch.proposals == ()
    assert usages == ()
    assert spy.attempts == 0


def test_hypothesis_stage_refuses_to_call_model_without_verified_quote() -> None:
    context = _context()
    # A technique named only in a sentence longer than MAX_QUOTE is not verifiable.
    overlong = "T1059.001 " + ("A" * 2100) + "."
    long_report = _report(body=f"SYNTHETIC_REPORT_BODY_ {overlong}")
    long_brief = build_intel_brief(context, long_report)
    assert long_brief.techniques == ()
    spy = _spy()
    batch, usages = build_hypothesis_batch(
        context,
        long_report,
        long_brief,
        model=_cloud_model(spy),
        few_shot_source=InMemoryFewShotFeedback(),
        metadata_registry=_Registry(),
        sector="aviation",
    )
    assert batch.proposals == () and usages == ()
    assert spy.attempts == 0


def _alembic_upgrade() -> None:
    import subprocess

    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    result = subprocess.run(
        ["uv", "run", "alembic", "upgrade", "head"],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    if _version(migrator) != HEAD_REVISION:
        _alembic_upgrade()
    assert _version(migrator) == HEAD_REVISION
    yield migrator
    migrator.dispose()


@pytest.fixture(scope="module")
def runtime_engine() -> Iterator[Engine]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    yield runtime
    runtime.dispose()


def _user_email(user_id: uuid.UUID) -> str:
    return f"h04-{user_id.hex[-8:]}@test.local"


def _disable(engine: Engine, table: str) -> None:
    with engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))


def _enable(engine: Engine, table: str) -> None:
    with engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'Client A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'Client B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user_id, roles, customer in (
            (ANALYST_A, ("ANALYST",), CUSTOMER_A),
            (REVIEWER_A, ("REVIEWER",), CUSTOMER_A),
            (ANALYST_B, ("ANALYST",), CUSTOMER_B),
            (REVIEWER_B, ("REVIEWER",), CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true) ON CONFLICT DO NOTHING"
                ),
                {"id": user_id, "email": _user_email(user_id), "name": str(user_id)[-8:]},
            )
            for role in roles:
                connection.execute(
                    text(
                        "INSERT INTO identity.user_roles (user_id, role_name) "
                        "VALUES (:id, :role) ON CONFLICT DO NOTHING"
                    ),
                    {"id": user_id, "role": role},
                )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) "
                    "VALUES (:id, :customer, 'write') ON CONFLICT DO NOTHING"
                ),
                {"id": user_id, "customer": customer},
            )
        for profile, customer, digest, content in (
            (
                PROFILE_A,
                CUSTOMER_A,
                PROFILE_DIGEST_A,
                {
                    "sector": "aviation",
                    "geo": ["Kazakhstan"],
                    "platforms": ["synthetic-vpn"],
                    "technologies": ["synthetic-vpn"],
                },
            ),
            (
                PROFILE_B,
                CUSTOMER_B,
                PROFILE_DIGEST_B,
                {
                    "sector": "aviation",
                    "geo": ["Kazakhstan"],
                    "platforms": ["synthetic-vpn"],
                    "technologies": ["synthetic-vpn"],
                },
            ),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.profile_revisions "
                    "(id, customer_id, revision_no, content, content_digest) "
                    "VALUES (:id, :c, 1, CAST(:content AS jsonb), :digest) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": profile,
                    "c": customer,
                    "content": json.dumps(content),
                    "digest": digest,
                },
            )
        for inventory, customer, digest, creator in (
            (INVENTORY_A, CUSTOMER_A, INVENTORY_DIGEST_A, ANALYST_A),
            (INVENTORY_B, CUSTOMER_B, INVENTORY_DIGEST_B, ANALYST_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.inventory_revisions "
                    "(id, customer_id, revision_no, content, content_digest, "
                    "schema_marker, created_by) VALUES "
                    "(:id, :c, 1, CAST(:content AS jsonb), :digest, 'h04-v1', :by) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": inventory,
                    "c": customer,
                    "content": json.dumps({"fields": []}),
                    "digest": digest,
                    "by": creator,
                },
            )
            for field_name in ("CommandLine", "Image", "ParentImage"):
                connection.execute(
                    text(
                        "INSERT INTO customers.field_catalog_entries "
                        "(id, customer_id, inventory_revision_id, name, scope, "
                        "source, status_code) VALUES "
                        "(:id, :c, :rev, :name, 'customers', 'windows_sysmon', 'verified') "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "c": customer,
                        "rev": inventory,
                        "name": field_name,
                    },
                )
        for customer, entity_type, revision_id, digest, approver in (
            (CUSTOMER_A, "profile", PROFILE_A, PROFILE_DIGEST_A, REVIEWER_A),
            (CUSTOMER_A, "inventory", INVENTORY_A, INVENTORY_DIGEST_A, REVIEWER_A),
            (CUSTOMER_B, "profile", PROFILE_B, PROFILE_DIGEST_B, REVIEWER_B),
            (CUSTOMER_B, "inventory", INVENTORY_B, INVENTORY_DIGEST_B, REVIEWER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.revision_approvals ("
                    "id, customer_id, entity_type, revision_id, revision_no, "
                    "content_digest, decision, approver_id, rationale, correlation_id"
                    ") VALUES (:id, :c, :kind, :rev, 1, :digest, 'APPROVED', :approver, "
                    "'h04 synthetic approval', 'h04-seed') ON CONFLICT DO NOTHING"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": customer,
                    "kind": entity_type,
                    "rev": revision_id,
                    "digest": digest,
                    "approver": approver,
                },
            )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:h04-report-a'), "
                "(:u, 'feed:h04-report-a-unknown'), "
                "(:n, 'feed:h04-report-a-notech'), "
                "(:b, 'feed:h04-report-b') ON CONFLICT DO NOTHING"
            ),
            {"a": REPORT_A, "u": REPORT_A_UNKNOWN, "n": REPORT_A_NOTECH, "b": REPORT_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:ra, :a, 1, 'h04 report A', :body_a, "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :da), "
                "(:ru, :u, 1, 'h04 report A unknown', 'Synthetic report A unknown.', "
                "ARRAY['macos'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :du), "
                "(:rn, :n, 1, 'h04 report A notech', "
                "'SYNTHETIC_REPORT_BODY_ No ATT&CK identifier appears in this report.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :dn), "
                "(:rb, :b, 1, 'h04 report B', 'Synthetic report B body.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :db) ON CONFLICT DO NOTHING"
            ),
            {
                "ra": REVISION_A,
                "ru": REVISION_A_UNKNOWN,
                "rn": REVISION_A_NOTECH,
                "rb": REVISION_B,
                "a": REPORT_A,
                "u": REPORT_A_UNKNOWN,
                "n": REPORT_A_NOTECH,
                "b": REPORT_B,
                "body_a": REPORT_BODY,
                "da": DIGEST_A,
                "du": DIGEST_A_UNKNOWN,
                "dn": DIGEST_A_NOTECH,
                "db": DIGEST_B,
            },
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches "
                "(id, customer_id, report_id, current_revision_id) VALUES "
                "(:ma, :ca, :ra, NULL), "
                "(:mu, :ca, :ru, NULL), "
                "(:mn, :ca, :rn, NULL), "
                "(:mb, :cb, :rb, NULL) ON CONFLICT DO NOTHING"
            ),
            {
                "ma": MATCH_A,
                "mu": MATCH_A_UNKNOWN,
                "mn": MATCH_A_NOTECH,
                "mb": MATCH_B,
                "ca": CUSTOMER_A,
                "cb": CUSTOMER_B,
                "ra": REPORT_A,
                "ru": REPORT_A_UNKNOWN,
                "rn": REPORT_A_NOTECH,
                "rb": REPORT_B,
            },
        )


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        for table in (
            "harness.runs",
            "harness.artifacts",
            "harness.run_events",
            "harness.gate_results",
        ):
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "ALTER TABLE governance.audit_events DISABLE TRIGGER "
                "trg_governance_audit_events_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b) "
                "OR actor_id IN (:u1, :u2, :u3, :u4)"
            ),
            {
                "a": CUSTOMER_A,
                "b": CUSTOMER_B,
                "u1": ANALYST_A,
                "u2": REVIEWER_A,
                "u3": ANALYST_B,
                "u4": REVIEWER_B,
            },
        )
        connection.execute(
            text(
                "ALTER TABLE governance.audit_events ENABLE TRIGGER "
                "trg_governance_audit_events_immutable"
            )
        )
        for table in (
            "harness.gate_results",
            "harness.run_events",
            "harness.artifacts",
            "harness.runs",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        for table in (
            "harness.runs",
            "harness.artifacts",
            "harness.run_events",
            "harness.gate_results",
        ):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM relevance.matches WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE id IN "
                "(:ra, :ru, :rn, :rb)"
            ),
            {
                "ra": REVISION_A,
                "ru": REVISION_A_UNKNOWN,
                "rn": REVISION_A_NOTECH,
                "rb": REVISION_B,
            },
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.reports WHERE id IN (:a, :u, :n, :b)"
            ),
            {"a": REPORT_A, "u": REPORT_A_UNKNOWN, "n": REPORT_A_NOTECH, "b": REPORT_B},
        )
        for table in (
            "customers.revision_approvals",
            "customers.profile_revisions",
            "customers.inventory_revisions",
            "customers.field_catalog_entries",
        ):
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "DELETE FROM customers.revision_approvals WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM customers.field_catalog_entries "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM customers.profile_revisions WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM customers.inventory_revisions WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for table in (
            "customers.revision_approvals",
            "customers.profile_revisions",
            "customers.inventory_revisions",
            "customers.field_catalog_entries",
        ):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles WHERE user_id IN (:u1, :u2, :u3, :u4)"
            ),
            {"u1": ANALYST_A, "u2": REVIEWER_A, "u3": ANALYST_B, "u4": REVIEWER_B},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:u1, :u2, :u3, :u4)"),
            {"u1": ANALYST_A, "u2": REVIEWER_A, "u3": ANALYST_B, "u4": REVIEWER_B},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


@pytest.fixture
def seeded(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _reset(migrator_engine)
    _seed(migrator_engine)
    try:
        yield migrator_engine, runtime
    finally:
        _reset(migrator_engine)
        runtime.dispose()


def _client() -> TestClient:
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    return TestClient(app)


def _headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User": _user_email(user_id)}


def _runs_url(customer: uuid.UUID = CUSTOMER_A) -> str:
    return f"/api/analyst/v1/customers/{customer}/harness/runs"


_FACTORS_BY_OUTCOME: dict[str, tuple[str, ...]] = {
    "MATCH": (
        "geography:MATCH",
        "platform:MATCH",
        "sector:MATCH",
        "siem_inventory:UNKNOWN",
    ),
    "UNKNOWN": (
        "geography:MATCH",
        "platform:UNKNOWN",
        "sector:MATCH",
        "siem_inventory:UNKNOWN",
    ),
}


def _context_body(
    run: Mapping[str, Any],
    *,
    outcome: str = "MATCH",
    report_ref: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ref_values: Mapping[str, Any] = report_ref or dict(run["triggerRef"])
    ref = TriggerRef.model_validate(ref_values)
    customer = str(run["customerId"])
    is_a = customer == str(CUSTOMER_A)
    return {
        "schemaVersion": 1,
        "customerId": customer,
        "runId": str(run["id"]),
        "trigger": {
            "kind": "REPORT_REVISION",
            "ref": dict(ref_values),
            "triggerDigest": trigger_digest(ref),
        },
        "reportId": str(ref.reportId),
        "reportRevisionId": str(ref.reportRevisionId),
        "reportDigest": str(ref.reportDigest),
        "profileRevisionId": str(PROFILE_A if is_a else PROFILE_B),
        "profileDigest": PROFILE_DIGEST_A if is_a else PROFILE_DIGEST_B,
        "inventoryRevisionId": str(INVENTORY_A if is_a else INVENTORY_B),
        "inventoryDigest": INVENTORY_DIGEST_A if is_a else INVENTORY_DIGEST_B,
        "relevance": {
            "outcome": outcome,
            "ruleVersion": "relevance-v1",
            "factors": list(_FACTORS_BY_OUTCOME[outcome]),
        },
        "scope": {"assets": ["asset-a"], "segments": ["segment-a"], "exclusions": []},
        "budget": dict(run["budgetLimits"]),
        "stageSetVersion": STAGE_SET_VERSION,
    }


def _create(
    client: TestClient,
    headers: Mapping[str, str],
    *,
    trigger_kind: str = "REPORT_REVISION",
    trigger_ref: Mapping[str, Any] | None = None,
    budget: Mapping[str, Any] | None = None,
) -> Any:
    return client.post(
        _runs_url(),
        headers=dict(headers),
        json={
            "triggerKind": trigger_kind,
            "triggerRef": dict(trigger_ref or REPORT_REF),
            "budgetLimits": dict(budget or BUDGET),
        },
    )


def _advance(
    client: TestClient,
    headers: Mapping[str, str],
    run: Mapping[str, Any],
    *,
    body: Mapping[str, Any] | None = None,
    key: str,
    expected_revision: str | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "expectedRevisionId": expected_revision or str(run["revisionId"]),
        "idempotencyKey": key,
    }
    if body is not None:
        payload["artifact"] = {
            "stage": "S0",
            "artifactType": "RUN_CONTEXT",
            "schemaVersion": 1,
            "body": dict(body),
        }
    return client.post(
        f"{_runs_url()}/{run['id']}/advance",
        headers=dict(headers),
        json=payload,
    )


def _timeline(client: TestClient, headers: Mapping[str, str], run_id: str) -> dict[str, Any]:
    response = client.get(f"{_runs_url()}/{run_id}/timeline", headers=dict(headers))
    assert response.status_code == 200, response.text
    return response.json()


def _audits(
    migrator: Engine,
    *,
    run_id: str | uuid.UUID,
    action: str | None = None,
) -> list[Mapping[str, Any]]:
    clauses = ["correlation_id = :corr"]
    params: dict[str, Any] = {"corr": str(run_id)}
    if action is not None:
        clauses.append("action = :action")
        params["action"] = action
    with migrator.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT action, payload FROM governance.audit_events "
                    f"WHERE {' AND '.join(clauses)} ORDER BY occurred_at, id"
                ),
                params,
            ).mappings()
        )


def _analyst_identity() -> Identity:
    return Identity(
        user_id=ANALYST_A,
        email=_user_email(ANALYST_A),
        display_name="h04 analyst A",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )


def _service_run(
    runtime: Engine,
    identity: Identity,
    *,
    trigger_ref: Mapping[str, Any] = REPORT_REF,
    budget: Mapping[str, Any] = BUDGET,
) -> Any:
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        created = create_run(
            session,
            identity,
            customer_id=CUSTOMER_A,
            request=RunCreateRequest.model_validate(
                {
                    "triggerKind": "REPORT_REVISION",
                    "triggerRef": dict(trigger_ref),
                    "budgetLimits": dict(budget),
                }
            ),
        )
        return created.run


@db
def test_db_s0_s1_s2_vertical_slice_collects_artifacts_gates_and_composes_card(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        created = _create(client, analyst)
        assert created.status_code == 201, created.text
        run = created.json()

        s0 = _advance(client, analyst, run, body=_context_body(run), key="s0-1")
        assert s0.status_code == 200, s0.text
        run = s0.json()["run"]
        assert (run["status"], run["currentStage"]) == ("RUNNING", "S1")

        s1 = _advance(client, analyst, run, key="s1-1")
        assert s1.status_code == 200, s1.text
        s1_body = s1.json()
        assert (s1_body["run"]["status"], s1_body["run"]["currentStage"]) == (
            "RUNNING",
            "S2",
        )
        assert s1_body["artifact"]["artifactType"] == "INTEL_BRIEF"
        assert s1_body["artifact"]["stage"] == "S1"
        assert s1_body["gateResult"]["gate"] == "G1"
        assert s1_body["gateResult"]["outcome"] == "PASS"
        run = s1_body["run"]

        s2 = _advance(client, analyst, run, key="s2-1")
        assert s2.status_code == 200, s2.text
        s2_body = s2.json()
        assert (s2_body["run"]["status"], s2_body["run"]["currentStage"]) == (
            "RUNNING",
            "S3",
        )
        assert s2_body["artifact"]["artifactType"] == "HYPOTHESIS_PROPOSAL"
        assert s2_body["artifact"]["stage"] == "S2"
        assert s2_body["gateResult"]["gate"] == "G2"
        assert s2_body["gateResult"]["outcome"] == "PASS"
        run = s2_body["run"]

        replay = _advance(
            client,
            analyst,
            run,
            key="s2-1",
            expected_revision=s1_body["run"]["revisionId"],
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["replayed"] is True

        timeline = _timeline(client, analyst, run["id"])
        artifacts = {a["artifactType"]: a for a in timeline["artifacts"]}
        assert set(artifacts) == {"RUN_CONTEXT", "INTEL_BRIEF", "HYPOTHESIS_PROPOSAL"}
        assert len(timeline["artifacts"]) == 3
        gates = [(g["gate"], g["outcome"]) for g in timeline["gateResults"]]
        assert gates == [("G0", "PASS"), ("G1", "PASS"), ("G2", "PASS")]

        brief_artifact = artifacts["INTEL_BRIEF"]
        brief = parse_intel_brief(brief_artifact)
        assert len(brief.judgments) == 2
        for judgment in brief.judgments:
            for quote in judgment.quotes:
                assert verify_quote(REPORT_BODY, quote) is True
                assert quote in REPORT_BODY
        assert brief_artifact["reportId"] == str(REPORT_A)
        assert brief_artifact["reportRevisionId"] == str(REVISION_A)
        assert brief_artifact["reportDigest"] == DIGEST_A

        batch_artifact = artifacts["HYPOTHESIS_PROPOSAL"]
        batch = parse_hypothesis_batch(batch_artifact)
        assert len(batch.proposals) == 2
        assert {p.techniqueId for p in batch.proposals} == {TECHNIQUE, TECHNIQUE_SECOND}
        for proposal in batch.proposals:
            assert proposal.evidence
            assert all(verify_quote(REPORT_BODY, q.quote) for q in proposal.evidence)
            assert proposal.rubric.score >= 10
            assert all(
                value >= 2 for value in proposal.rubric.dimensions.model_dump().values()
            )
            assert proposal.alternatives
            assert proposal.expectedBenign and proposal.disproofCriterion
        assert batch_artifact["reportId"] == str(REPORT_A)
        assert batch_artifact["createdBy"] == str(ANALYST_A)

        context = RunContext.model_validate(artifacts["RUN_CONTEXT"]["body"])
        card = compose_hunt_card(
            batch.proposals[0],
            context=context,
            created_at=datetime(2026, 12, 23, 9, 0, tzinfo=UTC),
        )
        assert card.status == "PROPOSED"
        assert card.reportDigest == DIGEST_A
        assert card.evidence and all(
            verify_quote(REPORT_BODY, quote.quote) for quote in card.evidence
        )

        tool_events = [
            event
            for event in timeline["events"]
            if event["eventType"] == "TOOL_DECISION"
            and event["payload"].get("verdict") == "ALLOW"
        ]
        tools = [(e["payload"]["role"], e["payload"]["tool"]) for e in tool_events]
        assert tools == [
            ("INTEL", "read_authorized_report"),
            ("INTEL", "propose_intel_brief"),
            ("HYPOTHESIS", "read_artifact"),
            ("HYPOTHESIS", "read_few_shot"),
            ("HYPOTHESIS", "complete_hypothesis"),
            ("HYPOTHESIS", "read_few_shot"),
            ("HYPOTHESIS", "complete_hypothesis"),
            ("HYPOTHESIS", "propose_hypothesis"),
        ]
        usage_events = [
            event
            for event in timeline["events"]
            if event["eventType"] == "TOOL_DECISION"
            and event["payload"].get("verdict") == "USAGE"
        ]
        assert len(usage_events) == 2
        assert all(event["payload"]["tokens"] == 0 for event in usage_events)
        assert run["budgetSpent"]["maxStages"] == 3
        assert run["budgetSpent"]["maxToolCalls"] == 8
        assert run["budgetSpent"]["maxTokens"] == 0
        audit_actions = [row["action"] for row in _audits(migrator, run_id=run["id"])]
        assert audit_actions.count("HARNESS_GATE_RESULT") == 3
        assert audit_actions.count("HARNESS_TOOL_DECISION") == 8
        assert any(a["payload"].get("gate") == "G2" for a in _audits(
            migrator, run_id=run["id"], action="HARNESS_GATE_RESULT"
        ))


@db
def test_db_cross_run_duplicate_hypothesis_is_deduplicated(
    seeded: tuple[Engine, Engine],
) -> None:
    _migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run1 = _create(client, analyst).json()
        run1 = _advance(client, analyst, run1, body=_context_body(run1), key="r1-s0").json()["run"]
        run1 = _advance(client, analyst, run1, key="r1-s1").json()["run"]
        first_gate = _advance(client, analyst, run1, key="r1-s2").json()
        assert first_gate["gateResult"]["outcome"] == "PASS"

        question_ref = {"analystQuestionDigest": "e1" * 32}
        created2 = _create(
            client,
            analyst,
            trigger_kind="ANALYST_QUESTION",
            trigger_ref=question_ref,
        )
        assert created2.status_code == 201, created2.text
        run2 = created2.json()
        ref = TriggerRef.model_validate(question_ref)
        body2 = {
            "schemaVersion": 1,
            "customerId": str(CUSTOMER_A),
            "runId": str(run2["id"]),
            "trigger": {
                "kind": "ANALYST_QUESTION",
                "ref": question_ref,
                "triggerDigest": trigger_digest(ref),
            },
            "reportId": str(REPORT_A),
            "reportRevisionId": str(REVISION_A),
            "reportDigest": DIGEST_A,
            "profileRevisionId": str(PROFILE_A),
            "profileDigest": PROFILE_DIGEST_A,
            "inventoryRevisionId": str(INVENTORY_A),
            "inventoryDigest": INVENTORY_DIGEST_A,
            "relevance": {
                "outcome": "MATCH",
                "ruleVersion": "relevance-v1",
                "factors": list(_FACTORS_BY_OUTCOME["MATCH"]),
            },
            "scope": {"assets": ["asset-a"], "segments": ["segment-a"], "exclusions": []},
            "budget": dict(run2["budgetLimits"]),
            "stageSetVersion": STAGE_SET_VERSION,
        }
        run2 = _advance(client, analyst, run2, body=body2, key="r2-s0").json()["run"]
        run2 = _advance(client, analyst, run2, key="r2-s1").json()["run"]
        second = _advance(client, analyst, run2, key="r2-s2")
        assert second.status_code == 200, second.text
        body = second.json()
        assert (body["gateResult"]["outcome"], body["gateResult"]["reasonCode"]) == (
            "FAIL",
            "EMPTY_HYPOTHESES",
        )
        assert (body["run"]["status"], body["run"]["currentStage"]) == (
            "RUNNING",
            "S2",
        )
        artifacts = _timeline(client, analyst, run2["id"])["artifacts"]
        proposal_artifacts = [
            a for a in artifacts if a["artifactType"] == "HYPOTHESIS_PROPOSAL"
        ]
        assert proposal_artifacts
        assert proposal_artifacts[0]["body"]["proposals"] == []


@db
def test_db_g0_unknown_parks_without_model_call(
    seeded: tuple[Engine, Engine],
) -> None:
    _, runtime = seeded
    identity = _analyst_identity()
    run = _service_run(runtime, identity, trigger_ref=REPORT_REF_UNKNOWN)
    model = _CountingModel()
    with Session(runtime) as session, session.begin():
        out = Orchestrator(session, model=model).advance(
            identity,
            customer_id=CUSTOMER_A,
            run_id=run.id,
            request=AdvanceRequest.model_validate(
                {
                    "expectedRevisionId": str(run.revisionId),
                    "idempotencyKey": "unknown-1",
                    "artifact": {
                        "stage": "S0",
                        "artifactType": "RUN_CONTEXT",
                        "body": _context_body(
                            {
                                "id": str(run.id),
                                "customerId": str(CUSTOMER_A),
                                "triggerRef": REPORT_REF_UNKNOWN,
                                "budgetLimits": BUDGET,
                            },
                            outcome="UNKNOWN",
                            report_ref=REPORT_REF_UNKNOWN,
                        ),
                    },
                }
            ),
        )
    assert out.run.status == "WAITING_HUMAN"
    assert out.run.currentStage == "S0"
    assert out.gateResult is not None
    assert (out.gateResult.outcome, out.gateResult.reasonCode) == (
        "NEEDS_CONTEXT",
        "RELEVANCE_UNKNOWN",
    )
    assert model.calls == 0


@db
def test_db_g1_fail_repairs_twice_then_no_go(
    seeded: tuple[Engine, Engine],
) -> None:
    _migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        created = _create(client, analyst, trigger_ref=REPORT_REF_NOTECH)
        assert created.status_code == 201, created.text
        run = created.json()
        s0 = _advance(client, analyst, run, body=_context_body(run), key="s0")
        assert s0.status_code == 200, s0.text
        run = s0.json()["run"]
        assert run["currentStage"] == "S1"

        for round_no in (1, 2):
            response = _advance(client, analyst, run, key=f"s1-repair-{round_no}")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["gateResult"]["gate"] == "G1"
            gate_result = body["gateResult"]
            assert (
                gate_result["outcome"],
                gate_result["details"]["repairRound"],
            ) == ("FAIL", round_no)
            assert (body["run"]["status"], body["run"]["currentStage"]) == (
                "RUNNING",
                "S1",
            )
            assert body["run"]["revisionId"] != run["revisionId"]
            run = body["run"]

        final = _advance(client, analyst, run, key="s1-repair-final")
        assert final.status_code == 200, final.text
        final_body = final.json()
        assert final_body["gateResult"]["outcome"] == "FAIL"
        assert (final_body["run"]["status"], final_body["run"]["currentStage"]) == (
            "NO_GO",
            "DONE",
        )
        timeline = _timeline(client, analyst, final_body["run"]["id"])
        g1_failures = [
            g for g in timeline["gateResults"] if g["gate"] == "G1" and g["outcome"] == "FAIL"
        ]
        assert len(g1_failures) == 3
        failed_events = [
            e for e in timeline["events"] if e["eventType"] == "STAGE_FAILED"
        ]
        assert [e["payload"]["repairRound"] for e in failed_events] == [1, 2]
        assert any(e["eventType"] == "RUN_FINISHED" for e in timeline["events"])


@db
def test_db_g2_fail_repairs_twice_then_no_go(
    seeded: tuple[Engine, Engine],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.modules.harness.orchestrator as orchestrator_module

    def fake_build(
        context: RunContext, report: Any, brief: Any, **kwargs: Any
    ) -> tuple[HypothesisProposalBatch, tuple[ModelUsage, ...]]:
        bad = _proposal(
            customerId=str(context.customerId),
            runId=str(context.runId),
            reportId=str(report.report_id),
            reportRevisionId=str(report.report_revision_id),
            reportDigest=report.report_digest,
            evidence=[
                _quote(
                    reportRevisionId=report.report_revision_id,
                    reportDigest=report.report_digest,
                ).model_dump(mode="json")
            ],
            rubric={
                "score": 9,
                "dimensions": {
                    "Specificity": 2,
                    "Testability": 3,
                    "Falsifiability": 3,
                    "Relevance": 2,
                    "PyramidLevel": 2,
                },
                "reasons": ["synthetic below threshold"],
                "convention": "WORKFLOW_NOT_PROBABILITY",
            },
        )
        return (
            HypothesisProposalBatch.model_validate(
                {
                    "schemaVersion": 1,
                    "customerId": str(context.customerId),
                    "runId": str(context.runId),
                    "proposals": [bad.model_dump(mode="json")],
                }
            ),
            (),
        )

    monkeypatch.setattr(orchestrator_module, "build_hypothesis_batch", fake_build)
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _create(client, analyst).json()
        run = _advance(client, analyst, run, body=_context_body(run), key="s0").json()["run"]
        run = _advance(client, analyst, run, key="s1").json()["run"]
        assert run["currentStage"] == "S2"

        for round_no in (1, 2):
            response = _advance(client, analyst, run, key=f"s2-repair-{round_no}")
            assert response.status_code == 200, response.text
            body = response.json()
            assert (body["gateResult"]["outcome"], body["gateResult"]["reasonCode"]) == (
                "FAIL",
                "RUBRIC_BELOW_THRESHOLD",
            )
            assert body["gateResult"]["details"]["repairRound"] == round_no
            assert (body["run"]["status"], body["run"]["currentStage"]) == (
                "RUNNING",
                "S2",
            )
            run = body["run"]

        final = _advance(client, analyst, run, key="s2-repair-final").json()
        assert final["gateResult"]["outcome"] == "FAIL"
        assert (final["run"]["status"], final["run"]["currentStage"]) == ("NO_GO", "DONE")
        timeline = _timeline(client, analyst, final["run"]["id"])
        assert len(
            [g for g in timeline["gateResults"] if g["gate"] == "G2" and g["outcome"] == "FAIL"]
        ) == 3
        batch_artifacts = [
            a
            for a in timeline["artifacts"]
            if a["artifactType"] == "HYPOTHESIS_PROPOSAL"
        ]
        assert len(batch_artifacts) == 1


@db
def test_db_egress_spy_only_four_fields_and_zero_forbidden_or_sockets(
    seeded: tuple[Engine, Engine],
) -> None:
    _, runtime = seeded
    identity = _analyst_identity()
    run = _service_run(runtime, identity)
    spy = _spy()
    model = _cloud_model(spy)

    def advance(
        session: Session,
        *,
        expected: uuid.UUID,
        key: str,
        body: Mapping[str, Any] | None = None,
    ) -> Any:
        artifact = None
        if body is not None:
            artifact = AdvanceArtifact.model_validate(
                {
                    "stage": "S0",
                    "artifactType": "RUN_CONTEXT",
                    "body": dict(body),
                }
            )
        return Orchestrator(session, model=model).advance(
            identity,
            customer_id=CUSTOMER_A,
            run_id=run.id,
            request=AdvanceRequest(
                expectedRevisionId=expected,
                idempotencyKey=key,
                artifact=artifact,
            ),
        )

    with Session(runtime) as session, session.begin():
        out = advance(
            session,
            expected=run.revisionId,
            key="s0",
            body=_context_body(
                {
                    "id": str(run.id),
                    "customerId": str(CUSTOMER_A),
                    "triggerRef": REPORT_REF,
                    "budgetLimits": BUDGET,
                }
            ),
        )
    with Session(runtime) as session, session.begin():
        out = advance(session, expected=out.run.revisionId, key="s1")
    with Session(runtime) as session, session.begin():
        out = advance(session, expected=out.run.revisionId, key="s2")

    assert out.run.currentStage == "S3"
    assert spy.attempts == 2
    sent = spy.sent_text()
    assert detect_forbidden(sent) == {}
    assert "SYNTHETIC_REPORT_BODY_" not in sent
    assert "T1059.001" in sent and "T1053.005" in sent
    for call in spy.captured:
        assert set(call.body) == set(CLOUD_REQUEST_KEYS)
        assert set(canonical_body(CloudHypothesisRequest.model_validate(call.body))) == set(
            CLOUD_REQUEST_KEYS
        )
        assert "SYNTHETIC_REPORT_BODY_" not in call.body_bytes.decode("utf-8")
        assert detect_forbidden(call.body_bytes.decode("utf-8")) == {}
        assert call.headers["Authorization"] == "<MASKED>"
    assert spy.resolves == 2
    assert model.api_key_ref == "vault://synthetic/m11-04/analyst-key"
    with Session(runtime) as session:
        view = get_run(session, identity, customer_id=CUSTOMER_A, run_id=run.id)
    assert view.budgetSpent.maxTokens == 70
    assert view.budgetSpent.maxCost == pytest.approx(70 * 0.000002, abs=1e-9)


@db
def test_db_token_cost_budget_stops_run_right_after_first_model_call(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    identity = _analyst_identity()
    run = _service_run(
        runtime,
        identity,
        budget={"maxTokens": 30, "maxCost": 1, "maxToolCalls": 12, "maxStages": 12},
    )
    spy = _spy()
    model = _cloud_model(spy)

    def advance(
        session: Session,
        *,
        expected: uuid.UUID,
        key: str,
        body: Mapping[str, Any] | None = None,
    ) -> Any:
        artifact = None
        if body is not None:
            artifact = AdvanceArtifact.model_validate(
                {
                    "stage": "S0",
                    "artifactType": "RUN_CONTEXT",
                    "body": dict(body),
                }
            )
        return Orchestrator(session, model=model).advance(
            identity,
            customer_id=CUSTOMER_A,
            run_id=run.id,
            request=AdvanceRequest(
                expectedRevisionId=expected, idempotencyKey=key, artifact=artifact
            ),
        )

    with Session(runtime) as session, session.begin():
        out = advance(
            session,
            expected=run.revisionId,
            key="s0",
            body=_context_body(
                {
                    "id": str(run.id),
                    "customerId": str(CUSTOMER_A),
                    "triggerRef": REPORT_REF,
                    "budgetLimits": {
                        "maxTokens": 30,
                        "maxCost": 1,
                        "maxToolCalls": 12,
                        "maxStages": 12,
                    },
                }
            ),
        )
    with Session(runtime) as session, session.begin():
        out = advance(session, expected=out.run.revisionId, key="s1")
    with Session(runtime) as session, session.begin():
        out = advance(session, expected=out.run.revisionId, key="s2")

    assert out.run.status == "FAILED"
    assert out.run.currentStage == "S2"
    assert spy.attempts == 1
    assert out.run.budgetSpent.maxTokens == 35
    audits = _audits(migrator, run_id=run.id, action="HARNESS_RUN_BUDGET_STOPPED")
    assert audits and audits[-1]["payload"]["reason"] == "budget_stopped"


@db
def test_db_five_mixed_advance_and_authorize_rounds_never_deadlock(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    identity = _analyst_identity()
    run = _service_run(
        runtime,
        identity,
        budget={"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 40, "maxStages": 12},
    )
    policy_request = ToolRequest(
        customer_id=CUSTOMER_A,
        run_id=run.id,
        role="ORCHESTRATOR",
        client="harness.orchestrator",
        tool="read_artifact",
        actor_id=ANALYST_A,
        actor_kind="AGENT",
        arg_digest="f" * 64,
        stage="ORCHESTRATOR",
    )
    advance_results: list[str] = []
    policy_verdicts: list[tuple[str, str]] = []
    errors: list[str] = []
    guard = threading.Lock()

    for round_no in range(5):
        with Session(runtime) as session:
            view = get_run(session, identity, customer_id=CUSTOMER_A, run_id=run.id)
        barrier = threading.Barrier(2)

        def do_advance(
            current_revision: uuid.UUID = view.revisionId,
            round_index: int = round_no,
            barrier: threading.Barrier = barrier,
        ) -> None:
            try:
                with Session(runtime) as session, session.begin():
                    apply_identity_scope(session, identity)
                    barrier.wait(timeout=15)
                    artifact = None
                    if round_index == 0:
                        artifact = AdvanceArtifact.model_validate(
                            {
                                "stage": "S0",
                                "artifactType": "RUN_CONTEXT",
                                "body": _context_body(
                                    {
                                        "id": str(run.id),
                                        "customerId": str(CUSTOMER_A),
                                        "triggerRef": REPORT_REF,
                                        "budgetLimits": {
                                            "maxTokens": 2000,
                                            "maxCost": 1,
                                            "maxToolCalls": 40,
                                            "maxStages": 12,
                                        },
                                    }
                                ),
                            }
                        )
                    out = Orchestrator(session).advance(
                        identity,
                        customer_id=CUSTOMER_A,
                        run_id=run.id,
                        request=AdvanceRequest(
                            expectedRevisionId=current_revision,
                            idempotencyKey=f"mixed-{round_index}",
                            artifact=artifact,
                        ),
                    )
                    with guard:
                        advance_results.append(f"{out.run.status}:{out.run.currentStage}")
            except HarnessAdvanceBlocked as exc:
                with guard:
                    advance_results.append(f"BLOCKED:{exc.reason_code}")
            except Exception as exc:  # pragma: no cover - failure path
                with guard:
                    errors.append(f"advance:{type(exc).__name__}:{exc}")

        def do_authorize(barrier: threading.Barrier = barrier) -> None:
            try:
                with Session(runtime) as session, session.begin():
                    apply_identity_scope(session, identity)
                    barrier.wait(timeout=15)
                    decision = PolicyGate(session).authorize(
                        policy_request, allowed_customer_ids=(CUSTOMER_A,)
                    )
                    with guard:
                        policy_verdicts.append((decision.verdict, decision.reason_code))
            except Exception as exc:  # pragma: no cover - failure path
                with guard:
                    errors.append(f"authorize:{type(exc).__name__}:{exc}")

        threads = [
            threading.Thread(target=do_advance, daemon=True),
            threading.Thread(target=do_authorize, daemon=True),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert not any(thread.is_alive() for thread in threads), f"deadlock in round {round_no}"
        assert errors == [], errors

    assert policy_verdicts and all(v == ("ALLOW", "ALLOWED") for v in policy_verdicts)
    assert advance_results[:3] == ["RUNNING:S1", "RUNNING:S2", "RUNNING:S3"]
    # The seed inventory has no matching log source, so G3 is an honest NO-GO
    # -> S7; S7 builds the Visibility Gap draft and parks at H3.
    assert advance_results[3:] == ["RUNNING:S7", "WAITING_HUMAN:H3"]
    assert not any("40P01" in item or "deadlock" in item for item in errors)
    with migrator.connect() as connection:
        advisory = connection.execute(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
        ).scalar_one()
        persisted = connection.execute(
            text(
                "SELECT status, current_stage FROM harness.runs WHERE id = :r"
            ),
            {"r": run.id},
        ).mappings().one()
        event_count = connection.execute(
            text("SELECT count(*) FROM harness.run_events WHERE run_id = :r"),
            {"r": run.id},
        ).scalar_one()
    assert advisory == 0
    assert (persisted["status"], persisted["current_stage"]) == ("WAITING_HUMAN", "H3")
    assert event_count >= 10


def _pinned_question_body(
    run: Mapping[str, Any], question_digest: str
) -> dict[str, Any]:
    ref_values = {"analystQuestionDigest": question_digest}
    ref = TriggerRef.model_validate(ref_values)
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(run["id"]),
        "trigger": {
            "kind": "ANALYST_QUESTION",
            "ref": ref_values,
            "triggerDigest": trigger_digest(ref),
        },
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
        "profileRevisionId": str(PROFILE_A),
        "profileDigest": PROFILE_DIGEST_A,
        "inventoryRevisionId": str(INVENTORY_A),
        "inventoryDigest": INVENTORY_DIGEST_A,
        "relevance": {
            "outcome": "MATCH",
            "ruleVersion": "relevance-v1",
            "factors": list(_FACTORS_BY_OUTCOME["MATCH"]),
        },
        "scope": {"assets": ["asset-a"], "segments": ["segment-a"], "exclusions": []},
        "budget": dict(run["budgetLimits"]),
        "stageSetVersion": STAGE_SET_VERSION,
    }


@db
def test_db_policy_stop_at_stage_entry_fails_run_cleanly_over_http(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    cases = (
        (
            {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 0, "maxStages": 12},
            "S1",
            0,
        ),
        (
            {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 2, "maxStages": 12},
            "S2",
            1,
        ),
        (
            {"maxTokens": 0, "maxCost": 1, "maxToolCalls": 12, "maxStages": 12},
            "S2",
            2,
        ),
        (
            {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 1, "maxStages": 12},
            "S1",
            3,
        ),
    )
    with _client() as client:
        analyst = _headers(ANALYST_A)
        for budget, stop_stage, index in cases:
            question_digest = f"{index + 5:x}" * 64
            created = _create(
                client,
                analyst,
                trigger_kind="ANALYST_QUESTION",
                trigger_ref={"analystQuestionDigest": question_digest},
                budget=budget,
            )
            assert created.status_code == 201, created.text
            run = created.json()
            s0 = _advance(
                client,
                analyst,
                run,
                body=_pinned_question_body(run, question_digest),
                key=f"budget-{index}-s0",
            )
            assert s0.status_code == 200, s0.text
            run = s0.json()["run"]
            assert (run["status"], run["currentStage"]) == ("RUNNING", "S1")

            if stop_stage == "S2":
                s1 = _advance(client, analyst, run, key=f"budget-{index}-s1")
                assert s1.status_code == 200, s1.text
                run = s1.json()["run"]
                assert (run["status"], run["currentStage"]) == ("RUNNING", "S2")

            stopped = _advance(
                client, analyst, run, key=f"budget-{index}-{stop_stage.lower()}"
            )
            assert stopped.status_code == 200, stopped.text
            stopped_run = stopped.json()["run"]
            assert stopped_run["status"] == "FAILED"
            assert stopped_run["currentStage"] == stop_stage
            timeline = _timeline(client, analyst, run["id"])
            stage_failed = [
                event
                for event in timeline["events"]
                if event["eventType"] == "STAGE_FAILED"
                and event["payload"].get("reasonCode") == "budget_stopped"
            ]
            assert stage_failed, timeline["events"]
            if index == 3:
                tool_stops = [
                    event
                    for event in timeline["events"]
                    if event["eventType"] == "TOOL_DECISION"
                    and event["payload"].get("verdict") == "STOP"
                ]
                assert tool_stops, timeline["events"]
            audits = _audits(
                migrator, run_id=run["id"], action="HARNESS_RUN_BUDGET_STOPPED"
            )
            assert audits and audits[-1]["payload"]["reason"] == "budget_stopped"
            again = _advance(
                client, analyst, stopped_run, key=f"budget-{index}-again"
            )
            assert again.status_code == 409, again.text


@db
def test_db_parallel_s2_on_two_runs_dedups_with_report_lock_and_no_deadlock(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    identity = _analyst_identity()
    with _client() as client:
        analyst = _headers(ANALYST_A)
        first = _create(client, analyst).json()
        first = _advance(
            client, analyst, first, body=_context_body(first), key="par-r1-s0"
        ).json()["run"]
        first = _advance(client, analyst, first, key="par-r1-s1").json()["run"]

        question_digest = "e7" * 32
        second = _create(
            client,
            analyst,
            trigger_kind="ANALYST_QUESTION",
            trigger_ref={"analystQuestionDigest": question_digest},
            budget={
                "maxTokens": 2000,
                "maxCost": 1,
                "maxToolCalls": 40,
                "maxStages": 12,
            },
        ).json()
        second = _advance(
            client,
            analyst,
            second,
            body=_pinned_question_body(second, question_digest),
            key="par-r2-s0",
        ).json()["run"]
        second = _advance(client, analyst, second, key="par-r2-s1").json()["run"]

    run_ids = (uuid.UUID(first["id"]), uuid.UUID(second["id"]))
    revisions: dict[uuid.UUID, uuid.UUID] = {}
    for run_id in run_ids:
        with Session(runtime) as session:
            view = get_run(
                session, identity, customer_id=CUSTOMER_A, run_id=run_id
            )
            revisions[run_id] = view.revisionId

    barrier = threading.Barrier(2)
    results: list[tuple[uuid.UUID, str, str, str, str]] = []
    errors: list[str] = []
    guard = threading.Lock()

    def run_s2(run_id: uuid.UUID) -> None:
        try:
            with Session(runtime) as session, session.begin():
                apply_identity_scope(session, identity)
                barrier.wait(timeout=15)
                out = Orchestrator(session).advance(
                    identity,
                    customer_id=CUSTOMER_A,
                    run_id=run_id,
                    request=AdvanceRequest(
                        expectedRevisionId=revisions[run_id],
                        idempotencyKey=f"parallel-s2-{run_id}",
                    ),
                )
                gate = out.gateResult
                with guard:
                    results.append(
                        (
                            run_id,
                            out.run.status,
                            out.run.currentStage,
                            gate.outcome if gate is not None else "NONE",
                            gate.reasonCode if gate is not None and gate.reasonCode else "",
                        )
                    )
        except Exception as exc:  # pragma: no cover - failure path
            with guard:
                errors.append(f"{type(exc).__name__}:{exc}")

    threads = [threading.Thread(target=run_s2, args=(run_id,), daemon=True) for run_id in run_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads), "deadlock in parallel S2"
    assert errors == [], errors
    assert len(results) == 2
    passed = [row for row in results if row[3] == "PASS"]
    failed = [row for row in results if row[3] == "FAIL"]
    assert len(passed) == 1, results
    assert passed[0][1:3] == ("RUNNING", "S3")
    assert len(failed) == 1, results
    assert failed[0][1:3] == ("RUNNING", "S2")
    assert failed[0][4] in {"EMPTY_HYPOTHESES", "DUPLICATE_HYPOTHESIS"}

    with migrator.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT run_id, body FROM harness.artifacts "
                "WHERE customer_id = :c AND artifact_type = 'HYPOTHESIS_PROPOSAL'"
            ),
            {"c": CUSTOMER_A},
        ).mappings().all()
        proposal_keys: list[tuple[str, str]] = []
        for row in rows:
            for proposal in row["body"].get("proposals", []):
                proposal_keys.append(
                    (proposal["techniqueId"], proposal["contentDigest"])
                )
        g2_passes = connection.execute(
            text(
                "SELECT count(*) FROM harness.gate_results "
                "WHERE customer_id = :c AND gate = 'G2' AND outcome = 'PASS'"
            ),
            {"c": CUSTOMER_A},
        ).scalar_one()
        advisory = connection.execute(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'")
        ).scalar_one()
    assert proposal_keys, rows
    assert len(proposal_keys) == len(set(proposal_keys)), proposal_keys
    assert g2_passes == 1
    assert advisory == 0

    loser = failed[0][0]
    with Session(runtime) as session:
        view = get_run(session, identity, customer_id=CUSTOMER_A, run_id=loser)
        revision = view.revisionId
    for round_no in (2, 3):
        try:
            with Session(runtime) as session, session.begin():
                apply_identity_scope(session, identity)
                out = Orchestrator(session).advance(
                    identity,
                    customer_id=CUSTOMER_A,
                    run_id=loser,
                    request=AdvanceRequest(
                        expectedRevisionId=revision,
                        idempotencyKey=f"parallel-s2-repair-{round_no}",
                    ),
                )
                revision = out.run.revisionId
                gate_outcome = (
                    out.gateResult.outcome if out.gateResult is not None else None
                )
                info = (out.run.status, out.run.currentStage, gate_outcome)
        except HarnessAdvanceBlocked as exc:
            with Session(runtime) as session:
                current = get_run(
                    session, identity, customer_id=CUSTOMER_A, run_id=loser
                )
            raise AssertionError(
                (
                    round_no,
                    exc.reason_code,
                    current.status,
                    current.currentStage,
                    revision,
                    current.revisionId,
                )
            ) from exc
        assert info[0] in ("RUNNING", "NO_GO")
    with Session(runtime) as session:
        view = get_run(session, identity, customer_id=CUSTOMER_A, run_id=loser)
    assert (view.status, view.currentStage) == ("NO_GO", "DONE")


@db
def test_db_replay_s0_without_artifact_is_rejected(
    seeded: tuple[Engine, Engine],
) -> None:
    _migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _create(client, analyst).json()
        first = _advance(client, analyst, run, body=_context_body(run), key="replay-s0")
        assert first.status_code == 200, first.text
        replay = _advance(client, analyst, run, body=None, key="replay-s0")
        assert replay.status_code == 409, replay.text
        replayed = _advance(
            client, analyst, run, body=_context_body(run), key="replay-s0"
        )
        assert replayed.status_code == 200, replayed.text
        assert replayed.json()["replayed"] is True
