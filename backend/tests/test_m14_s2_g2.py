"""M14-03: S2 + G2 v2 â€” deterministic assessment, tenant ledger, egress, opt-in.

All identifiers, quotes, inventory records and ledger rows are synthetic.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudHypothesisRequest,
    HypothesisModelPort,
    canonical_body,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.harness import gates
from app.modules.harness.artifact_store import seal_stage_artifact
from app.modules.harness.contracts import (
    AdvanceArtifact,
    AdvanceRequest,
    HypothesisProposalBatch,
    HypothesisProposalV2,
    digest_body,
    seal_hypothesis_proposal_v2,
)
from app.modules.harness.contracts import (
    canonical_body as canonical_json,
)
from app.modules.harness.gates import (
    evaluate_g2,
    evaluate_g2_v2,
    evaluate_gate,
    parse_hypothesis_batch,
)
from app.modules.harness.hypothesis_evaluation import assess_proposal
from app.modules.harness.hypothesis_ledger import LedgerRow, read_novelty_ledger
from app.modules.harness.hypothesis_v2 import (
    build_hypothesis_batch_v2,
    compose_able_block,
    compose_atoms,
    compose_contrast,
    compose_discriminators,
    compose_related_techniques,
    compose_statement,
    compose_v2_proposal,
    compose_why,
    hypothesis_schema_version,
)
from app.modules.harness.orchestrator import Orchestrator
from app.modules.harness.run_service import fetch_artifacts, fetch_gate_results, get_run
from app.modules.harness.stages.intel import build_intel_brief
from app.modules.hunting.evidence_verifier import extract_verified_evidence
from app.modules.hunting.hunt_card_generator import HuntReportRevision
from app.modules.hunting.hypothesis_assessment import (
    ATTACK_CATALOG_VERSION,
    QUALITY_RULE_VERSION,
    TELEMETRY_CATALOG_VERSION,
)
from app.modules.identity.scope import apply_identity_scope
from tests import test_m11_s0_s2 as m11
from tests.m8_llm_spy import LLMSpy, detect_forbidden, socket_guard
from tests.test_m14_contracts_catalogs import _max_v2_payload

CUSTOMER_A = m11.CUSTOMER_A
CUSTOMER_B = m11.CUSTOMER_B
ANALYST_A = m11.ANALYST_A
REPORT_A = m11.REPORT_A
REPORT_B = m11.REPORT_B
REVISION_A = m11.REVISION_A
REPORT_V2 = uuid.UUID("00000000-0000-4000-8000-00000014a101")
REVISION_V2 = uuid.UUID("00000000-0000-4000-8000-00000014a102")
MATCH_V2 = uuid.UUID("00000000-0000-4000-8000-00000014a103")
INVENTORY_FULL = uuid.UUID("00000000-0000-4000-8000-00000014a104")
V2_DIGEST = "5a" * 32
INVENTORY_FULL_DIGEST = "5b" * 32
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)

V2_REPORT_BODY = (
    "SYNTHETIC_M14_REPORT Campaign overview. "
    "WINWORD.EXE spawned powershell.exe with -enc from "
    "C:\\Users\\alice\\AppData\\Temp\\dropper.bin during T1059.001 and T1053.005 execution. "
    "A second stage used -EncodedCommand with EventID=4688 from "
    "C:\\ProgramData\\svc\\payload.ps1 during T1105 transfer."
)
_CANARIES = (
    "SYNTHETIC_M14_REPORT",
    "WINWORD.EXE",
    "C:\\Users\\alice",
    "-EncodedCommand",
    "dropper.bin",
    "payload.ps1",
    "Hunt for",
    "Legitimate administrative",
)


def _context(*, full_inventory: bool = False, run_id: uuid.UUID = m11.RUN_ID) -> Any:
    context = m11._context(
        report_id=REPORT_V2,
        report_revision_id=REVISION_V2,
        report_digest=V2_DIGEST,
        run_id=run_id,
    )
    if full_inventory:
        context = context.model_copy(
            update={
                "inventoryRevisionId": INVENTORY_FULL,
                "inventoryDigest": INVENTORY_FULL_DIGEST,
            }
        )
    return context


def _report() -> HuntReportRevision:
    return m11._report(
        report_id=REPORT_V2,
        report_revision_id=REVISION_V2,
        report_digest=V2_DIGEST,
        body=V2_REPORT_BODY,
        affected_platforms=("synthetic-vpn",),
    )


def _inventory(status: str = "verified") -> dict[str, Any]:
    return {
        "log_sources": [
            {
                "name": "Windows Sysmon",
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": status,
            }
        ],
        "fields": [
            {
                "name": name,
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": status,
            }
            for name in ("Image", "CommandLine", "ParentImage", "User")
        ],
    }


def _run_row(
    *, customer_id: uuid.UUID = CUSTOMER_A, run_id: uuid.UUID = m11.RUN_ID
) -> dict[str, Any]:
    return {"id": run_id, "customer_id": customer_id, "status": "RUNNING"}


def _artifact(batch: HypothesisProposalBatch, *, run_id: uuid.UUID = m11.RUN_ID) -> dict[str, Any]:
    body = batch.model_dump(mode="json")
    return {
        "id": uuid.uuid4(),
        "revision_id": uuid.uuid4(),
        "customer_id": CUSTOMER_A,
        "run_id": run_id,
        "stage": "S2",
        "artifact_type": "HYPOTHESIS_PROPOSAL",
        "body": body,
        "digest": digest_body(body),
    }


def _g2_kwargs(
    *,
    context: Any | None = None,
    inventory_content: Mapping[str, Any] | None = None,
    ledger_rows: tuple[LedgerRow, ...] = (),
    now: datetime | None = NOW,
) -> dict[str, Any]:
    return {
        "report_text": V2_REPORT_BODY,
        "report_revision_id": REVISION_V2,
        "report_digest": V2_DIGEST,
        "report_id": REPORT_V2,
        "allowed_techniques": ("T1059.001", "T1053.005", "T1105"),
        "report_platforms": ("synthetic-vpn",),
        "context": context if context is not None else _context(full_inventory=True),
        "inventory_content": inventory_content
        if inventory_content is not None
        else _inventory(),
        "ledger_rows": ledger_rows,
        "now": now,
    }


def _batch_with(
    proposals: tuple[HypothesisProposalV2, ...],
    *,
    customer_id: uuid.UUID = CUSTOMER_A,
    run_id: uuid.UUID = m11.RUN_ID,
) -> HypothesisProposalBatch:
    return HypothesisProposalBatch(
        schemaVersion=2,
        customerId=customer_id,
        runId=run_id,
        proposals=proposals,
    )


def _composed(
    technique_id: str,
    *,
    inventory_content: Mapping[str, Any] | None = None,
    ledger_rows: tuple[LedgerRow, ...] = (),
    context: Any | None = None,
) -> HypothesisProposalV2:
    ctx = context if context is not None else _context(full_inventory=True)
    report = _report()
    brief = build_intel_brief(ctx, report)
    proposal = compose_v2_proposal(
        ctx,
        report,
        brief,
        technique_id=technique_id,
        inventory_content=inventory_content if inventory_content is not None else _inventory(),
        inventory_revision_id=ctx.inventoryRevisionId,
        inventory_digest=ctx.inventoryDigest,
        ledger_rows=ledger_rows,
        now=NOW,
    )
    assert proposal is not None
    return proposal


class _FakeModel(HypothesisModelPort):
    """In-memory model port counting calls and capturing outbound requests."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.text = "MODEL_TEXT_MUST_NOT_ENTER_V2_FIELDS"

    def complete_hypothesis(
        self,
        request: CloudHypothesisRequest,
        *,
        customer_id: uuid.UUID,
        budget: BudgetLimits,
    ) -> Any:
        from app.integrations.model_port.cloud_model_adapter import CloudModelResponseRef

        del customer_id, budget
        self.requests.append(canonical_body(request))
        return CloudModelResponseRef(
            text=self.text,
            promptTokens=20,
            completionTokens=15,
            costEstimate=0.0001,
            status="OK",
            attempts=1,
            payloadDigest="00" * 32,
        )


def _fake_registry() -> Any:
    class Registry:
        def organization_alias(self, customer_id: uuid.UUID) -> str:
            del customer_id
            return "synthetic-alias"

        def connected_log_source_types(self, customer_id: uuid.UUID) -> list[str]:
            del customer_id
            return ["windows_sysmon"]

        def approved_field_names(self, customer_id: uuid.UUID) -> list[str]:
            del customer_id
            return ["Image", "CommandLine", "ParentImage", "User"]

    return Registry()


def _ledger_row(
    *,
    customer_id: uuid.UUID = CUSTOMER_A,
    report_id: uuid.UUID = REPORT_A,
    technique_id: str = "T1059.001",
    statement: str = "Prior synthetic hypothesis about WINWORD.EXE and -enc.",
    created_at: datetime = NOW - timedelta(days=30),
) -> LedgerRow:
    return LedgerRow(
        id=uuid.uuid4(),
        customer_id=customer_id,
        report_id=report_id,
        technique_id=technique_id,
        statement=statement,
        created_at=created_at,
    )


# --- Pure tests: AC1..AC5, AC7..AC11, AC13 ------------------------------------


def test_hypothesis_schema_version_default_and_mapping() -> None:
    assert hypothesis_schema_version() == 1
    assert hypothesis_schema_version({}) == 1
    for value in ("0", "false", "OFF", "no", "unknown", ""):
        assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": value}) == 1
    for value in ("1", "true", "ON", "yes"):
        assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": value}) == 2


def test_ledger_row_is_frozen() -> None:
    row = _ledger_row()
    assert row.technique_id == "T1059.001"
    with pytest.raises(FrozenInstanceError):
        row.statement = "changed"  # type: ignore[misc]


def test_composers_are_deterministic_and_grounded() -> None:
    ctx = _context(full_inventory=True)
    report = _report()
    brief = build_intel_brief(ctx, report)
    quotes = extract_verified_evidence(
        report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
        technique_id="T1059.001",
        limit=3,
    )
    atoms = compose_atoms(quotes)
    assert len(atoms) >= 2
    discriminators = compose_discriminators(quotes, atoms)
    able = compose_able_block(quotes, atoms)
    statement = compose_statement(atoms, technique_id="T1059.001", log_source_type="synthetic-vpn")
    why = compose_why(atoms, technique_id="T1059.001")
    contrast = compose_contrast(atoms)
    assert able is not None and statement is not None and why is not None and contrast is not None
    assert 40 <= len(statement) <= 600 and "Precedent:" not in statement
    assert 80 <= len(why) <= 420 and 20 <= len(contrast) <= 420
    assert "legitimate" in contrast.casefold() and "does not" in contrast.casefold()
    assert able.behavior.basis == "QUOTE" and able.evidenceToLookFor.basis == "QUOTE"
    assert able.actor.basis == "TEMPLATE" and able.location.basis == "TEMPLATE"
    assert able.actor.quoteIndexes == () and able.location.quoteIndexes == ()
    assert able.behavior.text in quotes[0].quote
    assert able.evidenceToLookFor.text in quotes[0].quote
    assert any(atom.value in why for atom in atoms)
    assert 1 <= len(discriminators) <= 3
    assert all(disc.atomIndexes for disc in discriminators)
    assert compose_related_techniques(report.body, quotes, primary="T1059.001") == ("T1053.005",)
    first = compose_v2_proposal(
        ctx,
        report,
        brief,
        technique_id="T1059.001",
        inventory_content=_inventory(),
        inventory_revision_id=ctx.inventoryRevisionId,
        inventory_digest=ctx.inventoryDigest,
        ledger_rows=(),
        now=NOW,
    )
    second = compose_v2_proposal(
        ctx,
        report,
        brief,
        technique_id="T1059.001",
        inventory_content=_inventory(),
        inventory_revision_id=ctx.inventoryRevisionId,
        inventory_digest=ctx.inventoryDigest,
        ledger_rows=(),
        now=NOW,
    )
    assert first is not None and first == second
    assert first.assessment.quality.status == "PASS"
    assert first.assessment.modelScoreAudit is None
    assert first.assessment.precedentDigests == ()


def test_build_batch_v2_skips_unqualified_candidate_and_egress_is_four_fields() -> None:
    ctx = _context(full_inventory=True)
    report = _report()
    body = (
        "SYNTHETIC_M14_REPORT No behavioral atoms appear in this sentence T1566.001. "
        "WINWORD.EXE spawned powershell.exe with -enc from "
        "C:\\Users\\alice\\AppData\\Temp\\dropper.bin during T1059.001 execution."
    )
    report = replace(report, body=body)
    brief = build_intel_brief(ctx, report)
    fake = _FakeModel()
    usages: list[Any] = []
    with socket_guard():
        batch, collected = build_hypothesis_batch_v2(
            ctx,
            report,
            brief,
            inventory_content=_inventory(),
            inventory_revision_id=ctx.inventoryRevisionId,
            inventory_digest=ctx.inventoryDigest,
            ledger_rows=(_ledger_row(),),
            now=NOW,
            model=fake,
            metadata_registry=_fake_registry(),
            on_usage=lambda usage: usages.append(usage),
        )
    assert batch.schemaVersion == 2
    assert [p.techniqueId for p in batch.proposals] == ["T1059.001"]
    assert len(fake.requests) == 1 and len(collected) == 1 and len(usages) == 1
    sent = json.dumps(fake.requests[0])
    assert set(fake.requests[0]) == set(CLOUD_REQUEST_KEYS)
    assert detect_forbidden(sent) == {}
    for canary in _CANARIES:
        assert canary not in sent
    assert "BANNED" not in sent and "ASSESSMENT_MISMATCH" not in sent


def test_unknown_telemetry_coverage_does_not_fail_g2() -> None:
    proposal = _composed("T1105", inventory_content={})
    assert proposal.relatedTechniqueIds == ()
    assert proposal.assessment.dataRequired == ()
    assert proposal.assessment.coverage.status == "UNKNOWN"
    assert proposal.assessment.tenantFeasibility == "UNKNOWN"
    assert proposal.assessment.score.components.coverage == 0
    assert proposal.assessment.quality.status == "PASS"
    evaluation = evaluate_g2_v2(
        _run_row(),
        _artifact(_batch_with((proposal,))),
        **_g2_kwargs(inventory_content={}),
    )
    assert evaluation.outcome == "PASS" and evaluation.reason_code == "HYPOTHESIS_QUALITY_OK"
    assert evaluation.details["schemaVersion"] == 2
    versions = evaluation.details["assessmentRuleVersions"]
    assert versions["qualityRuleVersion"] == QUALITY_RULE_VERSION


def test_g2_v2_negative_quality_failures() -> None:

    good = _composed("T1059.001")
    base = good.model_dump(mode="json")
    drafts: dict[str, tuple[str, dict[str, Any]]] = {}

    banned = copy.deepcopy(base)
    banned["statement"] = (
        "First seen WINWORD.EXE spawned powershell.exe with -enc from "
        "C:\\Users\\alice\\AppData\\Temp\\dropper.bin during T1059.001 execution."
    )
    drafts["BANNED_SHAPE_FIRST_SEEN"] = ("statement", banned)

    weak_why = copy.deepcopy(base)
    weak_why["assessment"]["why"] = (
        "Explaining the reported telemetry signals in a general way without "
        "grounding on any specific quoted value from the pinned report text."
    )
    drafts["WEAK_WHY"] = ("why", weak_why)

    weak_disc = copy.deepcopy(base)
    weak_disc["assessment"]["discriminators"] = [
        {"code": "PROCESS_ANCESTRY", "statement": "No atom grounding.", "atomIndexes": [99]}
    ]
    drafts["WEAK_DISCRIMINATOR"] = ("discriminators", weak_disc)

    fabricated_atom = copy.deepcopy(base)
    fabricated_atom["assessment"]["evidenceAtoms"][0]["value"] = "C:\\Windows\\Temp\\fabricated.bin"
    drafts["ATOM_NOT_IN_QUOTE"] = ("evidenceAtoms", fabricated_atom)

    primary_not_brief = copy.deepcopy(base)
    primary_not_brief["techniqueId"] = "T1003.001"
    primary_not_brief["relatedTechniqueIds"] = []
    drafts["TECHNIQUE_NOT_IN_BRIEF"] = ("techniqueId", primary_not_brief)

    disabled_related = copy.deepcopy(base)
    disabled_related["relatedTechniqueIds"] = ["T1002"]
    drafts["ATTACK_ID_INACTIVE"] = ("relatedTechniqueIds", disabled_related)

    unknown_related = copy.deepcopy(base)
    unknown_related["relatedTechniqueIds"] = ["T9999.001"]
    drafts["ATTACK_ID_UNKNOWN"] = ("relatedTechniqueIds", unknown_related)

    ctx = _context(full_inventory=True)
    report = _report()
    brief = build_intel_brief(ctx, report)
    for expected_code, (field, draft) in drafts.items():
        recomputed = assess_proposal(
            draft,
            report_text=report.body,
            report_revision_id=report.report_revision_id,
            report_digest=report.report_digest,
            allowed_techniques=tuple(item.id for item in brief.techniques),
            profile_revision_id=ctx.profileRevisionId,
            profile_digest=ctx.profileDigest,
            inventory_content=_inventory(),
            inventory_revision_id=ctx.inventoryRevisionId,
            inventory_digest=ctx.inventoryDigest,
            ledger_rows=(),
            now=NOW,
        )
        payload = copy.deepcopy(draft)
        payload["assessment"] = recomputed.model_dump(mode="json")
        payload.pop("contentDigest", None)
        sealed = seal_hypothesis_proposal_v2(payload)
        result = evaluate_g2_v2(
            _run_row(),
            _artifact(_batch_with((sealed,))),
            **_g2_kwargs(),
        )
        assert result.outcome == "FAIL", (expected_code, field, result.details["failures"])
        assert expected_code in result.details["failures"], (
            expected_code,
            result.details["failures"],
        )
        quality_codes = [failure.code for failure in recomputed.quality.failures]
        assert expected_code in quality_codes or expected_code in (
            "TECHNIQUE_NOT_IN_BRIEF",
            "ATTACK_ID_INACTIVE",
            "ATTACK_ID_UNKNOWN",
        )


def test_g2_v2_assessment_mismatch_and_fail_closed_inputs() -> None:
    good = _composed("T1059.001")
    artifact = _artifact(_batch_with((good,)))
    kwargs = _g2_kwargs()

    mutations: list[tuple[str, Any]] = [
        (
            "quality",
            {
                "status": "FAIL",
                "ruleVersion": QUALITY_RULE_VERSION,
                "failures": [{"code": "WEAK_WHY", "field": "why"}],
            },
        ),
        ("tenantFeasibility", "BLOCKED"),
        ("modelScoreAudit", 42),
        ("attackCatalogVersion", "attack-enterprise-99.9"),
        ("telemetryCatalogVersion", "attack-telemetry-99"),
        ("profileRevisionId", str(uuid.uuid4())),
        ("profileDigest", "99" * 32),
    ]
    for field, value in mutations:
        tampered = copy.deepcopy(good.model_dump(mode="json"))
        if field == "quality":
            tampered["assessment"]["quality"] = value
        elif field == "tenantFeasibility":
            tampered["assessment"]["tenantFeasibility"] = value
            tampered["assessment"]["coverage"]["status"] = value
        else:
            tampered["assessment"][field] = value

        sealed = seal_hypothesis_proposal_v2(tampered)
        result = evaluate_g2_v2(
            _run_row(), _artifact(_batch_with((sealed,))), **kwargs
        )
        assert result.outcome == "FAIL" and result.reason_code == "ASSESSMENT_MISMATCH", field

    for field in ("coverage", "novelty", "score"):
        tampered = copy.deepcopy(good.model_dump(mode="json"))
        if field == "coverage":
            tampered["assessment"]["coverage"]["inventoryDigest"] = "99" * 32
        elif field == "novelty":
            tampered["assessment"]["novelty"]["maxSimilarity"] = 0.999
            tampered["assessment"]["novelty"]["lowNovelty"] = True
        else:
            tampered["assessment"]["score"]["reasons"] = ["TAMPERED_REASON"]

        sealed = seal_hypothesis_proposal_v2(tampered)
        result = evaluate_g2_v2(
            _run_row(), _artifact(_batch_with((sealed,))), **kwargs
        )
        assert result.outcome == "FAIL" and result.reason_code == "ASSESSMENT_MISMATCH", field

    for missing in ("context", "inventory_content", "now"):
        partial = dict(kwargs)
        partial[missing] = None
        result = evaluate_g2_v2(_run_row(), artifact, **partial)
        assert result.outcome == "FAIL" and result.reason_code == "ASSESSMENT_MISMATCH", missing

    v1_body = m11._proposal().model_dump(mode="json")
    v1_artifact = {
        "id": uuid.uuid4(),
        "revision_id": uuid.uuid4(),
        "customer_id": CUSTOMER_A,
        "run_id": m11.RUN_ID,
        "stage": "S2",
        "artifact_type": "HYPOTHESIS_PROPOSAL",
        "body": HypothesisProposalBatch(
            schemaVersion=1, customerId=CUSTOMER_A, runId=m11.RUN_ID, proposals=[]
        ).model_dump(mode="json"),
        "digest": digest_body(
            HypothesisProposalBatch(
                schemaVersion=1, customerId=CUSTOMER_A, runId=m11.RUN_ID, proposals=[]
            ).model_dump(mode="json")
        ),
    }
    del v1_body
    result = evaluate_g2_v2(_run_row(), v1_artifact, **kwargs)
    assert result.outcome == "FAIL" and result.reason_code == "ASSESSMENT_MISMATCH"


def test_g2_v2_coverage_gaps_do_not_fail() -> None:
    blocked = _composed("T1059.001", inventory_content={})
    assert blocked.assessment.coverage.status == "BLOCKED"
    assert blocked.assessment.score.components.coverage == 0
    result = evaluate_g2_v2(
        _run_row(),
        _artifact(_batch_with((blocked,))),
        **_g2_kwargs(inventory_content={}),
    )
    assert result.outcome == "PASS" and result.reason_code == "HYPOTHESIS_QUALITY_OK"

    partial_inv = _inventory()
    partial_inv["fields"] = partial_inv["fields"][:2]
    partial = _composed("T1059.001", inventory_content=partial_inv)
    assert partial.assessment.coverage.status == "PARTIAL"
    result = evaluate_g2_v2(
        _run_row(),
        _artifact(_batch_with((partial,))),
        **_g2_kwargs(inventory_content=partial_inv),
    )
    assert result.outcome == "PASS" and result.reason_code == "HYPOTHESIS_QUALITY_OK"


def test_evaluate_gate_branches_by_schema_version_and_no_v1_only_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v1_batch = HypothesisProposalBatch(
        schemaVersion=1,
        customerId=CUSTOMER_A,
        runId=m11.RUN_ID,
        proposals=(m11._proposal(),),
    )
    v1_body = v1_batch.model_dump(mode="json")
    v1_artifact = {
        "id": uuid.uuid4(),
        "revision_id": uuid.uuid4(),
        "customer_id": CUSTOMER_A,
        "run_id": m11.RUN_ID,
        "stage": "S2",
        "artifact_type": "HYPOTHESIS_PROPOSAL",
        "body": v1_body,
        "digest": digest_body(v1_body),
    }
    v2_proposal = _composed("T1059.001")
    v2_artifact = _artifact(_batch_with((v2_proposal,)))
    calls: list[str] = []

    def spy_v1(*args: Any, **kwargs: Any) -> Any:
        calls.append("v1")
        return evaluate_g2(*args, **kwargs)

    def spy_v2(*args: Any, **kwargs: Any) -> Any:
        calls.append("v2")
        return evaluate_g2_v2(*args, **kwargs)

    monkeypatch.setattr(gates, "evaluate_g2", spy_v1)
    monkeypatch.setattr(gates, "evaluate_g2_v2", spy_v2)
    out = evaluate_gate(
        "G2",
        _run_row(),
        v1_artifact,
        report_text=m11.REPORT_BODY,
        report_revision_id=m11.REVISION_ID,
        report_digest=m11.REPORT_DIGEST,
        report_platforms=("windows_sysmon",),
    )
    assert out.outcome == "PASS" and calls == ["v1"]
    calls.clear()
    out = evaluate_gate("G2", _run_row(), v2_artifact, **_g2_kwargs())
    assert out.outcome == "PASS" and calls == ["v2"]

    # Contract-valid v2 batch with a v2-only quality violation must never get
    # a v1-only PASS, even with v1 inputs omitted.
    banned = copy.deepcopy(v2_proposal.model_dump(mode="json"))
    banned["statement"] = (
        "First seen WINWORD.EXE spawned powershell.exe with -enc from "
        "C:\\Users\\alice\\AppData\\Temp\\dropper.bin during T1059.001 execution."
    )

    recomputed = assess_proposal(
        banned,
        report_text=V2_REPORT_BODY,
        report_revision_id=REVISION_V2,
        report_digest=V2_DIGEST,
        allowed_techniques=("T1059.001", "T1053.005", "T1105"),
        profile_revision_id=m11.PROFILE_A,
        profile_digest=m11.PROFILE_DIGEST_A,
        inventory_content=_inventory(),
        inventory_revision_id=INVENTORY_FULL,
        inventory_digest=INVENTORY_FULL_DIGEST,
        ledger_rows=(),
        now=NOW,
    )
    banned["assessment"] = recomputed.model_dump(mode="json")
    sealed = seal_hypothesis_proposal_v2(banned)
    calls.clear()
    out = evaluate_gate(
        "G2", _run_row(), _artifact(_batch_with((sealed,))), **_g2_kwargs()
    )
    assert out.outcome == "FAIL" and calls == ["v2"]
    assert "BANNED_SHAPE_FIRST_SEEN" in out.details["failures"]
    assert not (out.outcome == "PASS" and out.reason_code == "HYPOTHESIS_QUALITY_OK")


def test_v2_digest_dedup_inventory_and_ledger_sensitivity() -> None:
    ctx = _context(full_inventory=True)
    report = _report()
    brief = build_intel_brief(ctx, report)
    fake = _FakeModel()
    dup_brief = brief.model_copy(update={"techniques": (brief.techniques[0],) * 2})
    batch, usages = build_hypothesis_batch_v2(
        ctx,
        report,
        dup_brief,
        inventory_content=_inventory(),
        inventory_revision_id=ctx.inventoryRevisionId,
        inventory_digest=ctx.inventoryDigest,
        ledger_rows=(),
        now=NOW,
        model=fake,
        metadata_registry=_fake_registry(),
    )
    assert len(batch.proposals) == 1 and len(usages) == 1 and len(fake.requests) == 1

    original = _composed("T1059.001")
    same = _composed("T1059.001", context=_context(full_inventory=True, run_id=uuid.uuid4()))
    assert same.contentDigest == original.contentDigest
    other_inventory = _composed(
        "T1059.001",
        inventory_content=_inventory(status="source_sampled"),
        context=_context(full_inventory=True).model_copy(
            update={"inventoryDigest": "cc" * 32}
        ),
    )
    assert other_inventory.contentDigest != original.contentDigest
    ledger_proposal = _composed("T1059.001", ledger_rows=(_ledger_row(),))
    assert ledger_proposal.assessment.novelty.maxSimilarity > 0
    assert ledger_proposal.contentDigest != original.contentDigest
    assert parse_hypothesis_batch(_artifact(_batch_with((original,)))) == _batch_with((original,))

    existing_v1_key = (
        str(original.customerId),
        str(original.reportId),
        original.techniqueId,
        "11" * 32,
    )
    g2_kwargs = _g2_kwargs()
    g2_kwargs["existing_keys"] = [existing_v1_key]
    assert evaluate_g2_v2(
        _run_row(), _artifact(_batch_with((original,))), **g2_kwargs
    ).outcome == "PASS"
    duplicate_kwargs = _g2_kwargs()
    duplicate_kwargs["existing_keys"] = [
        (
            str(original.customerId),
            str(original.reportId),
            original.techniqueId,
            original.contentDigest,
        )
    ]
    assert evaluate_g2_v2(
        _run_row(), _artifact(_batch_with((original,))), **duplicate_kwargs
    ).reason_code == "DUPLICATE_HYPOTHESIS"


def test_v2_body_budget_three_proposals_and_new_module_purity() -> None:
    migration = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0045_harness_schema.py"
    )
    match = re.search(r"octet_length\(body::text\) <= (\d+)", migration.read_text(encoding="utf-8"))
    assert match is not None
    budget = int(match.group(1))
    assert budget == 262_144
    sealed = _max_v2_payload()

    proposal = seal_hypothesis_proposal_v2(sealed)
    batch = _batch_with(
        (proposal, proposal, proposal),
        customer_id=proposal.customerId,
        run_id=proposal.runId,
    )
    canonical = canonical_json(batch)
    assert len(canonical.encode("utf-8")) <= budget
    assert seal_stage_artifact("HYPOTHESIS_PROPOSAL", "S2", batch) is not None
    four = _batch_with(
        (proposal,) * 4, customer_id=proposal.customerId, run_id=proposal.runId
    )
    assert evaluate_g2_v2(
        _run_row(customer_id=proposal.customerId, run_id=proposal.runId),
        {
            "id": uuid.uuid4(),
            "revision_id": uuid.uuid4(),
            "customer_id": proposal.customerId,
            "run_id": proposal.runId,
            "stage": "S2",
            "artifact_type": "HYPOTHESIS_PROPOSAL",
            "body": four.model_dump(mode="json"),
            "digest": digest_body(four),
        },
        **_g2_kwargs(),
    ).reason_code == "TOO_MANY_HYPOTHESES"
    ten = _batch_with(
        (proposal,) * 10, customer_id=proposal.customerId, run_id=proposal.runId
    )
    assert len(ten.proposals) == 10

    root = Path(__file__).resolve().parents[1] / "app" / "modules" / "harness"
    for name in ("hypothesis_v2.py", "hypothesis_ledger.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "memory." not in source
        assert "FROM hunting.hunt_hypotheses" not in source
        assert not re.search(r"\b(httpx|requests|urllib|aiohttp|socket)\b", source)


# --- DB tests: AC1, AC2, AC6, AC8, AC9, AC12 ---------------------------------


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert m11.MIGRATOR_URL and m11.RUNTIME_URL
    migrator = create_engine(m11.MIGRATOR_URL)
    if m11._version(migrator) != m11.HEAD_REVISION:
        m11._alembic_upgrade()
    assert m11._version(migrator) == m11.HEAD_REVISION
    yield migrator
    migrator.dispose()


@pytest.fixture
def v2_seeded(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    runtime = create_engine(m11.RUNTIME_URL)
    m11._reset(migrator_engine)
    m11._seed(migrator_engine)
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) "
                "VALUES (:id, 'feed:m14-03-v2') ON CONFLICT DO NOTHING"
            ),
            {"id": REPORT_V2},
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
                "(:id, :report, 1, 'm14-03 v2 report', :body, "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :digest) ON CONFLICT DO NOTHING"
            ),
            {"id": REVISION_V2, "report": REPORT_V2, "body": V2_REPORT_BODY, "digest": V2_DIGEST},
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
                "(:id, :customer, :report, NULL) ON CONFLICT DO NOTHING"
            ),
            {"id": MATCH_V2, "customer": CUSTOMER_A, "report": REPORT_V2},
        )
        for table in (
            "customers.revision_approvals",
            "customers.inventory_revisions",
            "customers.field_catalog_entries",
        ):
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "INSERT INTO customers.inventory_revisions "
                "(id, customer_id, revision_no, content, content_digest, "
                "schema_marker, created_by) VALUES "
                "(:id, :c, 2, CAST(:content AS jsonb), :digest, 'h04-v1', :by) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": INVENTORY_FULL,
                "c": CUSTOMER_A,
                "content": json.dumps(_inventory()),
                "digest": INVENTORY_FULL_DIGEST,
                "by": ANALYST_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO customers.revision_approvals ("
                "id, customer_id, entity_type, revision_id, revision_no, "
                "content_digest, decision, approver_id, rationale, correlation_id"
                ") VALUES (:id, :c, 'inventory', :rev, 2, :digest, 'APPROVED', "
                ":approver, 'm14-03 synthetic approval', 'm14-03-seed') "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": uuid.uuid4(),
                "c": CUSTOMER_A,
                "rev": INVENTORY_FULL,
                "digest": INVENTORY_FULL_DIGEST,
                "approver": m11.REVIEWER_A,
            },
        )
        for field_name in ("Image", "CommandLine", "ParentImage", "User"):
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
                    "c": CUSTOMER_A,
                    "rev": INVENTORY_FULL,
                    "name": field_name,
                },
            )
        for table in (
            "customers.revision_approvals",
            "customers.inventory_revisions",
            "customers.field_catalog_entries",
        ):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
    try:
        yield migrator_engine, runtime
    finally:
        with migrator_engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE hunting.hunt_hypotheses DISABLE TRIGGER USER")
            )
            connection.execute(
                text("DELETE FROM hunting.hunt_hypotheses WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text("ALTER TABLE hunting.hunt_hypotheses ENABLE TRIGGER USER")
            )
        m11._reset(migrator_engine)
        with migrator_engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                    "trg_intelligence_report_revisions_immutable"
                )
            )
            connection.execute(
                text("DELETE FROM intelligence.report_revisions WHERE id = :id"),
                {"id": REVISION_V2},
            )
            connection.execute(
                text(
                    "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                    "trg_intelligence_report_revisions_immutable"
                )
            )
            connection.execute(
                text("DELETE FROM intelligence.reports WHERE id = :id"), {"id": REPORT_V2}
            )
        runtime.dispose()


def _v2_context_body(run: Mapping[str, Any]) -> dict[str, Any]:
    body = m11._context_body(
        run.model_dump(mode="json"),
        report_ref={
            "reportId": str(REPORT_V2),
            "reportRevisionId": str(REVISION_V2),
            "reportDigest": V2_DIGEST,
        },
    )
    body["inventoryRevisionId"] = str(INVENTORY_FULL)
    body["inventoryDigest"] = INVENTORY_FULL_DIGEST
    return body


def _advance_service(
    session: Session,
    *,
    identity: Any,
    run_id: uuid.UUID,
    expected: uuid.UUID,
    key: str,
    env: Mapping[str, str] | None = None,
    model: HypothesisModelPort | None = None,
    body: Mapping[str, Any] | None = None,
) -> Any:
    artifact = None
    if body is not None:
        artifact = AdvanceArtifact.model_validate(
            {"stage": "S0", "artifactType": "RUN_CONTEXT", "body": dict(body)}
        )
    return Orchestrator(session, env=env, model=model).advance(
        identity,
        customer_id=CUSTOMER_A,
        run_id=run_id,
        request=AdvanceRequest(
            expectedRevisionId=expected, idempotencyKey=key, artifact=artifact
        ),
    )


@m11.db
@pytest.mark.parametrize(
    ("flag", "expected_version"),
    (
        (None, 1),
        ("0", 1),
        ("false", 1),
        ("unknown", 1),
        ("1", 2),
        ("on", 2),
    ),
)
def test_db_default_env_is_v1_and_opt_in_produces_v2_batch_and_g2_pass(
    v2_seeded: tuple[Engine, Engine],
    *,
    flag: str | None,
    expected_version: int,
) -> None:
    _, runtime = v2_seeded
    identity = m11._analyst_identity()
    env = None if flag is None else {"HARNESS_HYPOTHESIS_V2": flag}
    run = m11._service_run(
        runtime,
        identity,
        trigger_ref={
            "reportId": str(REPORT_V2),
            "reportRevisionId": str(REVISION_V2),
            "reportDigest": V2_DIGEST,
        },
    )
    with Session(runtime) as session, session.begin():
        out = _advance_service(
            session,
            identity=identity,
            run_id=run.id,
            expected=run.revisionId,
            key="s0",
            env=env,
            body=_v2_context_body(run),
        )
    with Session(runtime) as session, session.begin():
        out = _advance_service(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key="s1",
            env=env,
        )
    with Session(runtime) as session, session.begin():
        out = _advance_service(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key="s2",
            env=env,
        )
    assert out.gateResult.outcome == "PASS"
    assert out.run.currentStage == "S3"
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
        gates_rows = fetch_gate_results(session, CUSTOMER_A, run.id)
    s2 = [row for row in artifacts if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"][-1]
    s2_g2 = [row for row in gates_rows if row["gate"] == "G2"][-1]
    body = s2["body"]
    assert body["schemaVersion"] == expected_version
    assert len(body["proposals"]) <= 3
    assert s2["digest"] == digest_body(body)
    assert s2_g2["details"]["proposalCount"] == len(body["proposals"])
    if expected_version == 2:
        assert body["proposals"]
        for proposal in body["proposals"]:
            assert proposal["schemaVersion"] == 2
            assert proposal["assessment"]["attackCatalogVersion"] == ATTACK_CATALOG_VERSION
            assert proposal["assessment"]["telemetryCatalogVersion"] == TELEMETRY_CATALOG_VERSION
            assert proposal["assessment"]["profileRevisionId"] == str(m11.PROFILE_A)
            assert proposal["assessment"]["profileDigest"] == m11.PROFILE_DIGEST_A
            assert proposal["assessment"]["coverage"]["inventoryRevisionId"] == str(
                INVENTORY_FULL
            )
            assert proposal["assessment"]["coverage"]["inventoryDigest"] == INVENTORY_FULL_DIGEST
        assert s2_g2["details"]["schemaVersion"] == 2
        assert any(p["techniqueId"] == "T1105" for p in body["proposals"])
        for proposal in body["proposals"]:
            assert proposal["assessment"]["modelScoreAudit"] is None
            assert proposal["assessment"]["precedentDigests"] == []
            assert "Precedent:" not in proposal["statement"]
            assert 40 <= len(proposal["statement"]) <= 600


@m11.db
def test_db_v2_egress_spy_four_fields_budget_and_zero_sockets(
    v2_seeded: tuple[Engine, Engine],
) -> None:
    _, runtime = v2_seeded
    identity = m11._analyst_identity()
    spy: LLMSpy = m11._spy()
    model = m11._cloud_model(spy)
    run = m11._service_run(
        runtime,
        identity,
        trigger_ref={
            "reportId": str(REPORT_V2),
            "reportRevisionId": str(REVISION_V2),
            "reportDigest": V2_DIGEST,
        },
    )
    env = {"HARNESS_HYPOTHESIS_V2": "1"}
    with socket_guard():
        with Session(runtime) as session, session.begin():
            out = _advance_service(
                session,
                identity=identity,
                run_id=run.id,
                expected=run.revisionId,
                key="s0",
                env=env,
                body=_v2_context_body(run),
            )
        with Session(runtime) as session, session.begin():
            out = _advance_service(
                session,
                identity=identity,
                run_id=run.id,
                expected=out.run.revisionId,
                key="s1",
                env=env,
                model=model,
            )
        with Session(runtime) as session, session.begin():
            out = _advance_service(
                session,
                identity=identity,
                run_id=run.id,
                expected=out.run.revisionId,
                key="s2",
                env=env,
                model=model,
            )
    assert out.gateResult.outcome == "PASS"
    assert spy.attempts == 3
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        s2 = [
            row
            for row in fetch_artifacts(session, CUSTOMER_A, run.id)
            if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"
        ][-1]
    assert s2["body"]["schemaVersion"] == 2
    assert len(s2["body"]["proposals"]) == 3
    for call in spy.captured:
        assert set(call.body) == set(CLOUD_REQUEST_KEYS)
        assert set(canonical_body(CloudHypothesisRequest.model_validate(call.body))) == set(
            CLOUD_REQUEST_KEYS
        )
        sent = call.body_bytes.decode("utf-8")
        assert detect_forbidden(sent) == {}
        for canary in _CANARIES:
            assert canary not in sent
    with Session(runtime) as session:
        view = get_run(session, identity, customer_id=CUSTOMER_A, run_id=run.id)
    assert view.budgetSpent.maxTokens == 105
    assert view.budgetSpent.maxCost == pytest.approx(105 * 0.000002, abs=1e-9)


@m11.db
def test_db_ledger_tenant_scope_window_and_sql_projection(
    v2_seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = v2_seeded
    older = NOW - timedelta(days=181)
    newer = NOW + timedelta(days=1)
    rows = [
        (CUSTOMER_A, REPORT_A, m11.DIGEST_A, NOW - timedelta(days=10)),
        (CUSTOMER_A, REPORT_A, m11.DIGEST_A, NOW - timedelta(days=180)),
        (CUSTOMER_A, REPORT_A, m11.DIGEST_A, older),
        (CUSTOMER_A, REPORT_A, m11.DIGEST_A, newer),
        (CUSTOMER_B, REPORT_B, m11.DIGEST_B, NOW - timedelta(days=10)),
    ]
    expected_ids: list[uuid.UUID] = []
    with migrator.begin() as connection:
        for customer, report_id, digest, created_at in rows:
            row_id = uuid.uuid4()
            if customer == CUSTOMER_A and created_at == NOW - timedelta(days=10):
                expected_ids.append(row_id)
            if customer == CUSTOMER_A and created_at == NOW - timedelta(days=180):
                expected_ids.append(row_id)
            connection.execute(
                text(
                    "INSERT INTO hunting.hunt_hypotheses ("
                    "id, customer_id, report_id, report_digest, technique_id, "
                    "log_source_type, statement, admiralty, aql, content_digest, "
                    "created_at, updated_at) VALUES ("
                    ":id, :customer, :report, :digest, 'T1059.001', "
                    "'windows_sysmon', :statement, "
                    "CAST(:admiralty AS jsonb), CAST(:aql AS jsonb), "
                    ":content_digest, :created_at, :created_at)"
                ),
                {
                    "id": row_id,
                    "customer": customer,
                    "report": report_id,
                    "digest": digest,
                    "statement": "Tenant-scoped synthetic novelty statement.",
                    "admiralty": json.dumps(
                        {
                            "sourceReliability": None,
                            "informationCredibility": None,
                            "confidence": "LOW",
                        }
                    ),
                    "aql": json.dumps(
                        {"query": "", "mapping": [], "staticCheck": "PASS"}
                    ),
                    "content_digest": hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                    "created_at": created_at,
                },
            )
    statements: list[str] = []

    def capture(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
    ) -> None:
        del conn, cursor, parameters, context, executemany
        statements.append(statement)

    event.listen(runtime, "before_cursor_execute", capture)
    try:
        identity = m11._analyst_identity()
        with Session(runtime) as session, session.begin():
            apply_identity_scope(session, identity)
            result = read_novelty_ledger(session, CUSTOMER_A, now=NOW)
    finally:
        event.remove(runtime, "before_cursor_execute", capture)
    assert {row.id for row in result} == set(expected_ids)
    assert len(result) == 2
    assert all(row.customer_id == CUSTOMER_A for row in result)
    assert statements
    assert any(
        "authorized_hunt_hypotheses(CAST(" in s and "ids" in s and "uuid[]" in s
        for s in statements
    )
    assert not any("FROM hunting.hunt_hypotheses" in s for s in statements)
    assert not any("memory." in s for s in statements)


@m11.db
def test_db_evaluate_gate_v2_fail_closed_without_context(v2_seeded: tuple[Engine, Engine]) -> None:
    del v2_seeded
    proposal = _composed("T1059.001")
    result = evaluate_gate(
        "G2",
        _run_row(),
        _artifact(_batch_with((proposal,))),
        report_text=V2_REPORT_BODY,
        report_revision_id=REVISION_V2,
        report_digest=V2_DIGEST,
        report_platforms=("synthetic-vpn",),
        now=NOW,
    )
    assert result.outcome == "FAIL" and result.reason_code == "ASSESSMENT_MISMATCH"
