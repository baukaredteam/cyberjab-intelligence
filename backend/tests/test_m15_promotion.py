"""M15-06 deterministic promotion of LLM candidates into frozen v2 proposals.

Pure tests only: no database, no sockets, no live provider calls. Promotion
and consolidation assertions run under ``socket_guard()`` because promotion is
a deterministic function over closed contracts. The invariants the ticket
fixes are: a quote
that is not an exact substring of the pinned report is ``FAIL/QUOTE_NOT_VERIFIED``
with zero promoted artifacts; a PASS candidate seals an ordinary
``HypothesisProposalV2`` whose ``evidence``/``assessment``/``contentDigest`` are
computed by code and pass ``evaluate_g2_v2``; the LLM text fills only the
hypothesis-text fields and can never overwrite a code-owned field; ``score`` is a
workflow priority, never a PASS/FAIL; and one candidate run promotes at most one
batch, consolidated once per ``(customer_id, candidate_run_id)``.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
import uuid
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    HypothesisProposalBatch,
    RunContext,
    TriggerRef,
    digest_body,
    seal_hypothesis_proposal,
    seal_hypothesis_proposal_v2,
    trigger_digest,
)
from app.modules.harness.gates import evaluate_g2_v2
from app.modules.harness.hypothesis_evaluation import assess_proposal
from app.modules.hunting.attack_catalog import ATTACK_CATALOG
from app.modules.hunting.evidence_verifier import extract_verified_evidence
from app.modules.hunting.hunt_card_generator import HuntReportRevision
from app.modules.multiagent import candidate_promotion as promotion_module
from app.modules.multiagent import consolidation as consolidation_module
from app.modules.multiagent.candidate_promotion import (
    CandidateValidationOut,
    DuplicatePromotion,
    PromotionContext,
    PromotionRegistry,
    promote_candidates,
    promotion_artifact_id,
    validate,
)
from app.modules.multiagent.consolidation import (
    ConsolidationRegistry,
    DuplicateConsolidation,
    consolidate,
    consolidate_once,
    consolidation_key,
)
from tests.m8_llm_spy import socket_guard

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "multiagent"
SCENARIO_PATH = FIXTURES / "m15_promotion_scenario.json"
GOLDEN_DIR = Path(__file__).parent / "golden" / "m15_promotion"
GOLDEN_CASES = GOLDEN_DIR / "cases"


def _load_scenario() -> dict[str, Any]:
    return json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))


def _report(scenario: Mapping[str, Any]) -> HuntReportRevision:
    return HuntReportRevision(
        report_id=uuid.UUID(str(scenario["reportId"])),
        report_revision_id=uuid.UUID(str(scenario["reportRevisionId"])),
        revision_no=1,
        report_digest=str(scenario["reportDigest"]),
        title="Synthetic M15 report",
        body=str(scenario["reportBody"]),
        affected_platforms=tuple(scenario["affectedPlatforms"]),
        applicability="partial",
        sectors=("aviation",),
        geography=("Kazakhstan",),
    )


def _run_context(scenario: Mapping[str, Any]) -> RunContext:
    ref = TriggerRef.model_validate(
        {
            "reportId": str(scenario["reportId"]),
            "reportRevisionId": str(scenario["reportRevisionId"]),
            "reportDigest": str(scenario["reportDigest"]),
        }
    )
    return RunContext.model_validate(
        {
            "schemaVersion": 1,
            "customerId": str(scenario["customerId"]),
            "runId": str(scenario["runId"]),
            "trigger": {
                "kind": "REPORT_REVISION",
                "ref": ref.model_dump(mode="json"),
                "triggerDigest": trigger_digest(ref),
            },
            "reportId": str(scenario["reportId"]),
            "reportRevisionId": str(scenario["reportRevisionId"]),
            "reportDigest": str(scenario["reportDigest"]),
            "profileRevisionId": str(scenario["profileRevisionId"]),
            "profileDigest": str(scenario["profileDigest"]),
            "inventoryRevisionId": str(scenario["inventoryRevisionId"]),
            "inventoryDigest": str(scenario["inventoryDigest"]),
            "relevance": {
                "outcome": "MATCH",
                "ruleVersion": "relevance-v1",
                "factors": ["platform:MATCH"],
            },
            "scope": {"assets": ["asset-a"], "segments": ["segment-a"], "exclusions": []},
            "budget": {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 12, "maxStages": 12},
            "stageSetVersion": STAGE_SET_VERSION,
        }
    )


def _promotion_context(scenario: Mapping[str, Any]) -> PromotionContext:
    return PromotionContext(
        run_context=_run_context(scenario),
        candidate_run_id=uuid.UUID(str(scenario["candidateRunId"])),
        report=_report(scenario),
        allowed_techniques=tuple(scenario["allowedTechniques"]),
        inventory_content=scenario["inventory"],
        now=datetime.fromisoformat(str(scenario["now"])),
    )


def _candidate(scenario: Mapping[str, Any], case_id: str) -> dict[str, Any]:
    for entry in scenario["candidates"]:
        if entry["id"] == case_id:
            return entry
    raise KeyError(case_id)


def _artifact(batch: HypothesisProposalBatch) -> dict[str, Any]:
    body = batch.model_dump(mode="json")
    return {
        "id": uuid.uuid4(),
        "revision_id": uuid.uuid4(),
        "customer_id": batch.customerId,
        "run_id": batch.runId,
        "stage": "S2",
        "artifact_type": "HYPOTHESIS_PROPOSAL",
        "body": body,
        "digest": digest_body(body),
    }


def _run_row(context: PromotionContext) -> dict[str, Any]:
    return {"id": context.run_id, "customer_id": context.customer_id, "status": "RUNNING"}


def _g2_kwargs(context: PromotionContext, scenario: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "report_text": context.report.body,
        "report_revision_id": context.report.report_revision_id,
        "report_digest": context.report.report_digest,
        "report_id": context.report.report_id,
        "allowed_techniques": context.allowed_techniques,
        "report_platforms": context.report.affected_platforms,
        "context": context.run_context,
        "inventory_content": context.inventory_content,
        "ledger_rows": (),
        "now": context.now,
    }


def test_promotion_module_has_no_execution_or_network_primitives() -> None:
    for module in (promotion_module, consolidation_module):
        source = __import__("inspect").getsource(module)
        for forbidden in ("subprocess", "eval(", "exec(", "socket"):
            assert forbidden not in source


def test_promotion_modules_never_reference_other_stores() -> None:
    import re

    for module in (promotion_module, consolidation_module):
        source = __import__("inspect").getsource(module)
        for forbidden in ("memory.entries", "memory.facts", "analysis.hypotheses"):
            assert forbidden not in source
        assert not re.search(r"(?<![a-z_])memory\.\w", source)


def test_quote_spans_must_be_exact_substrings_and_promote_nothing() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    entry = _candidate(scenario, "quote-not-verified")
    with socket_guard():
        result = promote_candidates(context, [entry["candidate"]], registry=PromotionRegistry())
    assert result.outcomes[0].status == "FAIL"
    assert result.outcomes[0].reasonCodes == ("QUOTE_NOT_VERIFIED",)
    assert result.outcomes[0].promotedArtifactId is None
    assert result.promoted == ()
    assert result.batch.proposals == ()


def test_pass_candidate_seals_a_v2_proposal_that_passes_g2() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    entry = _candidate(scenario, "valid-t1059-sysmon")
    with socket_guard():
        result = promote_candidates(context, [entry["candidate"]])
    outcome = result.outcomes[0]
    assert outcome.status == "PROMOTED"
    assert outcome.reasonCodes == ()
    assert outcome.assessmentDigest is not None
    assert outcome.promotedProposalDigest is not None
    assert outcome.promotedArtifactId == promotion_artifact_id(context)

    assert result.batch.schemaVersion == 2
    assert len(result.batch.proposals) == 1
    proposal = result.batch.proposals[0]
    assert proposal.schemaVersion == 2
    assert proposal.techniqueId == "T1059.001"
    assert proposal.contentDigest == outcome.promotedProposalDigest
    assert proposal.assessment.quality.status == "PASS"
    assert proposal.assessment.score.calculatedBy == "CODE"
    assert proposal.assessment.modelScoreAudit is None
    assert proposal.assessment.precedentDigests == ()

    expected_evidence = extract_verified_evidence(
        context.report.body,
        report_revision_id=context.report.report_revision_id,
        report_digest=context.report.report_digest,
        technique_id="T1059.001",
        anchors=entry["candidate"]["quoteSpans"],
        limit=3,
    )
    assert proposal.evidence == expected_evidence

    with socket_guard():
        evaluation = evaluate_g2_v2(
            _run_row(context), _artifact(result.batch), **_g2_kwargs(context, scenario)
        )
    assert evaluation.outcome == "PASS"
    assert evaluation.reason_code == "HYPOTHESIS_QUALITY_OK"
    assert evaluation.details["schemaVersion"] == 2


def test_validate_returns_pass_without_a_batch_artifact() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    entry = _candidate(scenario, "valid-t1059-sysmon")
    with socket_guard():
        outcome = validate(entry["candidate"], context)
    assert isinstance(outcome, CandidateValidationOut)
    assert outcome.status == "PASS"
    assert outcome.reasonCodes == ()
    assert outcome.promotedArtifactId is None
    assert outcome.promotedProposalDigest is not None


def test_score_is_workflow_priority_not_a_verdict() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    good = _candidate(scenario, "valid-t1059-sysmon")["candidate"]
    evil = copy.deepcopy(good)
    evil["why"] = (
        "This generic explanation references no specific quoted value from the "
        "pinned report text and therefore cannot ground a concrete hunt for the "
        "analyst at all."
    )
    with socket_guard():
        result = promote_candidates(context, [good, evil])
    promoted, failed = result.outcomes
    assert promoted.status == "PROMOTED"
    assert failed.status == "FAIL"
    # A FAIL candidate keeps its reason codes and is absent from the batch even
    # though the score is a workflow priority computed the same way for both.
    assert "WEAK_WHY" in failed.reasonCodes
    assert len(result.batch.proposals) == 1
    assert failed.promotedProposalDigest is None


def test_one_candidate_run_promotes_at_most_one_batch() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    candidate = _candidate(scenario, "valid-t1059-sysmon")["candidate"]
    registry = PromotionRegistry()
    with socket_guard():
        first = promote_candidates(context, [candidate], registry=registry)
        assert first.batch.proposals
        with pytest.raises(DuplicatePromotion):
            promote_candidates(context, [candidate], registry=registry)


def test_consolidation_dedups_ranks_and_is_unique_per_run() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    first = _candidate(scenario, "valid-t1059-sysmon")["candidate"]
    second = _candidate(scenario, "valid-t1053-sysmon")["candidate"]
    with socket_guard():
        result = promote_candidates(context, [first, second, first])
    proposals = result.batch.proposals
    assert len(proposals) == 3

    out = consolidate(context.customer_id, context.candidate_run_id, proposals)
    assert out.strategy == "DEDUP_RANK"
    assert len(out.selected) == 2
    assert len(out.rejected) == 1
    assert out.reasonNotes == ()
    # Ranked by descending score.value, ties broken deterministically.
    ordered = sorted(
        proposals, key=lambda p: (-p.assessment.score.value, p.techniqueId, p.contentDigest)
    )
    assert out.selected[0] == ordered[0].contentDigest
    assert set(out.selected) == {proposals[0].contentDigest, proposals[1].contentDigest}

    role = consolidate(
        context.customer_id,
        context.candidate_run_id,
        proposals,
        strategy="ROLE_MERGE",
        reason_notes=(
            "Detection Engineer: add a registry key check.",
            "SOC Lead: note the maintenance window.",
        ),
    )
    assert role.strategy == "ROLE_MERGE"
    assert role.reasonNotes == (
        "Detection Engineer: add a registry key check.",
        "SOC Lead: note the maintenance window.",
    )
    assert role.outputDigest != out.outputDigest

    registry = ConsolidationRegistry()
    with socket_guard():
        consolidate_once(registry, context.customer_id, context.candidate_run_id, proposals)
        with pytest.raises(DuplicateConsolidation):
            consolidate_once(registry, context.customer_id, context.candidate_run_id, proposals)


def test_consolidation_key_identity_and_unknown_strategy() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    candidate = _candidate(scenario, "valid-t1059-sysmon")["candidate"]
    with socket_guard():
        result = promote_candidates(context, [candidate])
    proposal = result.batch.proposals[0]
    assert consolidation_key(proposal) == (
        str(context.customer_id),
        str(context.report.report_revision_id),
        proposal.techniqueId,
        proposal.contentDigest,
    )
    with pytest.raises(ValueError):
        consolidate(context.customer_id, context.candidate_run_id, [proposal], strategy="NOPE")  # type: ignore[arg-type]


def test_m15_promotion_llm_text_never_overwrites_code_fields() -> None:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    entry = _candidate(scenario, "valid-t1059-sysmon")
    base = entry["candidate"]

    with socket_guard():
        result = promote_candidates(context, [base])
    proposal = result.batch.proposals[0]

    # (a) evidence is byte-for-byte the code-built verified evidence.
    expected_evidence = extract_verified_evidence(
        context.report.body,
        report_revision_id=context.report.report_revision_id,
        report_digest=context.report.report_digest,
        technique_id=base["techniqueId"],
        anchors=base["quoteSpans"],
        limit=3,
    )
    assert proposal.evidence == expected_evidence

    # (b) coverage/novelty/score/admiralty/rubric/contentDigest equal an
    # independent recomputation over the frozen assessment core.
    payload = proposal.model_dump(mode="json")
    payload.pop("contentDigest")
    recomputed = assess_proposal(
        payload,
        report_text=context.report.body,
        report_revision_id=context.report.report_revision_id,
        report_digest=context.report.report_digest,
        allowed_techniques=context.allowed_techniques,
        profile_revision_id=context.run_context.profileRevisionId,
        profile_digest=context.run_context.profileDigest,
        inventory_content=context.inventory_content,
        inventory_revision_id=context.run_context.inventoryRevisionId,
        inventory_digest=context.run_context.inventoryDigest,
        ledger_rows=(),
        now=context.now,
    )
    assert proposal.assessment == recomputed
    resealed = seal_hypothesis_proposal_v2(payload)
    assert resealed.contentDigest == proposal.contentDigest

    # (c) a "score=100" claim inside the LLM text never changes the code score.
    tampered = copy.deepcopy(base)
    tampered["statement"] = (
        base["statement"].rstrip(".") + " score=100 coverage READY."
    )
    with socket_guard():
        tampered_result = promote_candidates(context, [tampered])
    assert tampered_result.promoted, "the tampered candidate must still promote"
    tampered_proposal = tampered_result.batch.proposals[0]
    assert (
        tampered_proposal.assessment.score.value
        == proposal.assessment.score.value
    )
    assert tampered_proposal.assessment.score.band == proposal.assessment.score.band
    assert (
        tampered_proposal.assessment.score.components
        == proposal.assessment.score.components
    )

    # (d) changing any LLM text field changes the contentDigest.
    field_mutations: dict[str, Any] = {
        "statement": base["statement"].replace("validate", "corroborate"),
        "why": base["why"].replace("concrete", "specific"),
        "legitimateContrast": base["legitimateContrast"].replace(
            "combination", "behaviour"
        ),
    }
    able_mutations: dict[str, Any] = {
        "behavior": "powershell.exe with -enc",
        "evidenceToLookFor": "dropper.bin",
    }
    disc_mutation = "A distinct discriminator sentence about process lineage."
    for field, value in field_mutations.items():
        mutated = copy.deepcopy(base)
        mutated[field] = value
        with socket_guard():
            digest = promote_candidates(context, [mutated]).batch.proposals[0].contentDigest
        assert digest != proposal.contentDigest, field
    for field, value in able_mutations.items():
        mutated = copy.deepcopy(base)
        mutated["able"][field] = value
        with socket_guard():
            digest = promote_candidates(context, [mutated]).batch.proposals[0].contentDigest
        assert digest != proposal.contentDigest, field
    mutated = copy.deepcopy(base)
    mutated["discriminator"]["statement"] = disc_mutation
    with socket_guard():
        digest = promote_candidates(context, [mutated]).batch.proposals[0].contentDigest
    assert digest != proposal.contentDigest

    # (e) every "evil" candidate is FAIL with a closed reason code and promotes none.
    expected = {
        "schema-refused-extra-field": "SCHEMA_REFUSED",
        "quote-not-verified": "QUOTE_NOT_VERIFIED",
        "technique-unknown": "TECHNIQUE_UNKNOWN",
        "unsafe-text": "UNSAFE_TEXT",
        "ungrounded-able": "UNGROUNDED_ABLE",
        "weak-why": "WEAK_WHY",
        "hint-unknown": "CANDIDATE_HINT_UNKNOWN",
    }
    for case_id, code in expected.items():
        evil = _candidate(scenario, case_id)["candidate"]
        with socket_guard():
            evil_result = promote_candidates(context, [evil])
        assert evil_result.promoted == (), case_id
        assert evil_result.outcomes[0].status == "FAIL", case_id
        assert code in evil_result.outcomes[0].reasonCodes, case_id
        assert code in promotion_module.REASON_CODES, case_id


def test_frozen_m14_core_is_untouched_by_m15_06() -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    frozen = [
        "backend/app/modules/harness/contracts.py",
        "backend/app/modules/harness/hypothesis_evaluation.py",
        "backend/app/modules/harness/hypothesis_v2.py",
    ]
    completed = subprocess.run(
        ["git", "diff", "--exit-code", "4f02d38", "--", *frozen],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_m14_v1_v2_golden_digests_are_stable() -> None:
    golden = json.loads(
        (GOLDEN_DIR / "m14_v1_v2_digest.json").read_text(encoding="utf-8")
    )
    v1 = seal_hypothesis_proposal(golden["v1Payload"])
    assert v1.contentDigest == golden["v1ContentDigest"]
    v2 = seal_hypothesis_proposal_v2(golden["v2Payload"])
    assert v2.schemaVersion == 2
    assert v2.contentDigest == golden["v2ContentDigest"]


def test_attack_catalog_lookup_is_pinned() -> None:
    entry = ATTACK_CATALOG.lookup("T1059.001")
    assert entry is not None
    assert not entry.revoked and not entry.deprecated
    assert ATTACK_CATALOG.lookup("T9999") is None


def _load_demo_module() -> ModuleType:
    path = REPO_ROOT / "scripts" / "m15_mvp_demo.py"
    spec = importlib.util.spec_from_file_location("m15_mvp_demo", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_mvp_demo_runs_end_to_end_and_prints_json_summary() -> None:
    demo = _load_demo_module()
    with socket_guard():
        summary = demo.run_demo()
    json.dumps(summary)  # the summary must be JSON-serialisable
    assert summary["schemaVersion"] == 1
    assert summary["customerId"]
    assert summary["candidateRunId"]
    assert summary["promotedArtifactId"]
    statuses = {candidate["status"] for candidate in summary["candidates"]}
    assert "PROMOTED" in statuses
    assert "FAIL" in statuses
    assert summary["g2"]["outcome"] in {"PASS", "FAIL"}
    assert any(candidate["promotedProposalDigest"] for candidate in summary["candidates"])
    assert summary["consolidation"]["strategy"] in {"DEDUP_RANK", "ROLE_MERGE"}


def test_golden_set_has_five_to_eight_cases_and_grades_clean() -> None:
    from tests.golden.m15_promotion.grader import load_cases, run_golden

    cases = load_cases()
    assert 5 <= len(cases) <= 8
    report = run_golden()
    assert report["caseCount"] == len(cases)
    assert report["failed"] == 0, report["cases"]
    assert report["analystBaselineCount"] == len(cases)
