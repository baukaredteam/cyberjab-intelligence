"""M15-06 MVP demo: deterministic promotion on mock/synthetic inputs (OQ-16).

This is a dev-CLI, not a product surface: it runs the M15 service layer on a
synthetic report and prints a JSON summary of the whole promotion pipeline --
LLM candidates -> PASS/FAIL + ``reason_codes`` -> sealed ``HypothesisProposalV2``
-> ``HypothesisProposalBatch`` v2 -> ``evaluate_g2_v2`` -> consolidation. It is
in-memory/fixtures only (no database, no HTTP, no UI, no socket): the in-contour
``MockLlmGateway`` renders a deterministic candidate set and the synthetic
fixture adds a grounded PASS candidate plus adversarial FAIL candidates.

Usage::

    uv run --directory backend python ../scripts/m15_mvp_demo.py
    uv run --directory backend python ../scripts/m15_mvp_demo.py --out summary.json

Exit code ``0`` on success.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.modules.agents.workers import BudgetLimits  # noqa: E402
from app.modules.harness.contracts import (  # noqa: E402
    STAGE_SET_VERSION,
    RunContext,
    TriggerRef,
    digest_body,
    trigger_digest,
)
from app.modules.harness.gates import evaluate_g2_v2  # noqa: E402
from app.modules.hunting.hunt_card_generator import HuntReportRevision  # noqa: E402
from app.modules.multiagent.candidate_promotion import (  # noqa: E402
    PromotionContext,
    promote_candidates,
)
from app.modules.multiagent.consolidation import consolidate  # noqa: E402
from app.modules.multiagent.contracts import TenantYamlSnapshot  # noqa: E402
from app.modules.multiagent.model_gateway import MockLlmGateway  # noqa: E402

SCENARIO_PATH = (
    REPO_ROOT / "backend" / "tests" / "fixtures" / "multiagent"
    / "m15_promotion_scenario.json"
)
PIR_REVISION_ID = uuid.UUID("00000000-0000-4000-8000-00000016a007")
ANALYST_ID = uuid.UUID("00000000-0000-4000-8000-00000016a008")
MOCK_COUNT = 3


def _scenario(path: Path | None = None) -> dict[str, Any]:
    return json.loads((path or SCENARIO_PATH).read_text(encoding="utf-8"))


def _report(scenario: dict[str, Any]) -> HuntReportRevision:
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


def _run_context(scenario: dict[str, Any]) -> RunContext:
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


def _context(scenario: dict[str, Any]) -> PromotionContext:
    return PromotionContext(
        run_context=_run_context(scenario),
        candidate_run_id=uuid.UUID(str(scenario["candidateRunId"])),
        report=_report(scenario),
        allowed_techniques=tuple(scenario["allowedTechniques"]),
        inventory_content=scenario["inventory"],
        now=datetime.fromisoformat(str(scenario["now"])),
    )


def _mock_candidates(
    scenario: dict[str, Any], context: PromotionContext
) -> list[tuple[str, Any]]:
    gateway = MockLlmGateway(
        analyst_id=ANALYST_ID,
        candidate_run_id=context.candidate_run_id,
        env={},
    )
    snapshot = TenantYamlSnapshot(
        yaml="inventory: synthetic\n",
        digest=str(scenario["inventoryDigest"]),
        customerId=context.customer_id,
        reportRevisionId=context.report.report_revision_id,
        inventoryRevisionId=context.run_context.inventoryRevisionId,
        pirRevisionId=PIR_REVISION_ID,
    )
    rendered = gateway.complete_candidates(
        context=snapshot,
        report_quotes=tuple(scenario["reportBody"].split(". ")),
        specialty="threat_hunter",
        count=MOCK_COUNT,
        budget=BudgetLimits(
            maxTokens=4096, maxCost=1.0, maxToolCalls=8, maxDurationSeconds=60
        ),
        customer_id=context.customer_id,
        api_key_ref="vault://cyberjab/synthetic/key",
    )
    return [(f"mock-{index}", candidate) for index, candidate in enumerate(rendered)]


def run_demo(scenario_path: Path | None = None) -> dict[str, Any]:
    scenario = _scenario(scenario_path)
    context = _context(scenario)
    labeled: list[tuple[str, str, Any]] = [
        (str(entry["id"]), "synthetic", entry["candidate"])
        for entry in scenario["candidates"]
    ]
    labeled.extend(
        (label, "mock", candidate)
        for label, candidate in _mock_candidates(scenario, context)
    )
    result = promote_candidates(context, [candidate for _, _, candidate in labeled])
    by_digest = {proposal.contentDigest: proposal for proposal in result.batch.proposals}

    candidate_rows: list[dict[str, Any]] = []
    for (label, source, _), outcome in zip(labeled, result.outcomes, strict=True):
        proposal = (
            by_digest.get(outcome.promotedProposalDigest)
            if outcome.promotedProposalDigest
            else None
        )
        candidate_rows.append(
            {
                "id": label,
                "source": source,
                "status": outcome.status,
                "reasonCodes": list(outcome.reasonCodes),
                "score": (
                    {
                        "value": proposal.assessment.score.value,
                        "band": proposal.assessment.score.band,
                    }
                    if proposal is not None
                    else None
                ),
                "assessmentDigest": outcome.assessmentDigest,
                "promotedProposalDigest": outcome.promotedProposalDigest,
            }
        )

    run_row = {
        "id": context.run_id,
        "customer_id": context.customer_id,
        "status": "RUNNING",
    }
    artifact = {
        "id": result.artifact_id,
        "revision_id": uuid.uuid4(),
        "customer_id": context.customer_id,
        "run_id": context.run_id,
        "stage": "S2",
        "artifact_type": "HYPOTHESIS_PROPOSAL",
        "body": result.batch.model_dump(mode="json"),
        "digest": digest_body(result.batch),
    }
    g2 = evaluate_g2_v2(
        run_row,
        artifact,
        report_text=context.report.body,
        report_revision_id=context.report.report_revision_id,
        report_digest=context.report.report_digest,
        report_id=context.report.report_id,
        allowed_techniques=context.allowed_techniques,
        report_platforms=context.report.affected_platforms,
        context=context.run_context,
        inventory_content=context.inventory_content,
        ledger_rows=(),
        now=context.now,
    )
    consolidation = consolidate(
        context.customer_id,
        context.candidate_run_id,
        result.batch.proposals,
    )
    promoted = [row for row in candidate_rows if row["status"] == "PROMOTED"]
    return {
        "schemaVersion": 1,
        "mode": "in-memory/fixtures (MockLlmGateway + synthetic)",
        "customerId": str(context.customer_id),
        "candidateRunId": str(context.candidate_run_id),
        "reportRevisionId": str(context.report.report_revision_id),
        "promotedArtifactId": str(result.artifact_id),
        "batch": {
            "schemaVersion": result.batch.schemaVersion,
            "proposalCount": len(result.batch.proposals),
            "digest": digest_body(result.batch),
        },
        "candidates": candidate_rows,
        "g2": {
            "outcome": g2.outcome,
            "reasonCode": g2.reason_code,
            "failures": list(g2.details.get("failures", [])),
        },
        "consolidation": {
            "strategy": consolidation.strategy,
            "selected": list(consolidation.selected),
            "rejected": list(consolidation.rejected),
            "reasonNotes": list(consolidation.reasonNotes),
            "outputDigest": consolidation.outputDigest,
        },
        "totals": {
            "candidates": len(candidate_rows),
            "promoted": len(promoted),
            "failed": len(candidate_rows) - len(promoted),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M15-06 MVP promotion demo")
    parser.add_argument("--out", type=Path, default=None, help="write the JSON summary here")
    parser.add_argument("--scenario", type=Path, default=None, help="scenario fixture path")
    args = parser.parse_args(argv)
    summary = run_demo(args.scenario)
    rendered = json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True)
    if args.out is not None:
        args.out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
