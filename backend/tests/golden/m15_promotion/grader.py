"""M15-06 golden set grader (AC8, OQ-16).

The grader fixes 5-8 reviewable promotion cases and checks, for each one, that:

* the promotion verdict (``PROMOTED``/``FAIL`` + ``reason_codes``) matches the
  recorded expectation;
* every promoted ``evidence`` quote is a verbatim substring of the pinned report
  (quote accuracy);
* the promoted ``techniqueId`` is the recorded one and is active in the pinned
  ATT&CK catalog (ATT&CK correctness);
* every promoted proposal carries the pinned ``customer_id`` and no foreign
  tenant id leaks into the batch (tenant isolation);
* the recorded ``huntControl`` pair is a valid ``hunt = selector AND
  discriminator`` / ``control = selector`` pair over the approved inventory
  (AQL pair);
* the human ``analystBaseline`` decision is recorded verbatim -- the code never
  fabricates or overrides the analyst's ACCEPT/REJECT choice.

It is pure: no database, no sockets (every call runs under ``socket_guard()``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.modules.harness.contracts import HypothesisProposalV2
from app.modules.hunting.aql_static_check import ClosedField, ClosedFieldSchema
from app.modules.hunting.attack_catalog import ATTACK_CATALOG
from app.modules.hunting.evidence_verifier import verify_quote
from app.modules.multiagent.candidate_promotion import (
    PromotionContext,
    promote_candidates,
)
from app.modules.multiagent.hunt_control import (
    build_hunt_control_pair,
    check_hunt_control_pair,
)
from tests.m8_llm_spy import socket_guard
from tests.test_m15_promotion import _load_scenario, _promotion_context

CASES_DIR = Path(__file__).parent / "cases"
APPROVED_FIELDS = ("logsourceid", "Image", "CommandLine", "ParentImage", "User")


def load_cases() -> list[dict[str, Any]]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(CASES_DIR.glob("*.json"))
    ]


def _field_schema() -> ClosedFieldSchema:
    return ClosedFieldSchema(
        fields=tuple(ClosedField(name=name, type="keyword") for name in APPROVED_FIELDS)
    )


def _promoted_proposals(result: Any) -> tuple[HypothesisProposalV2, ...]:
    return tuple(
        proposal
        for proposal in result.batch.proposals
        if isinstance(proposal, HypothesisProposalV2)
    )


def _grade_quote(
    case: Mapping[str, Any], context: PromotionContext, result: Any
) -> bool:
    proposals = _promoted_proposals(result)
    if case["expectedStatus"] != "PROMOTED":
        return not proposals
    return all(
        verify_quote(context.report.body, quote.quote)
        for proposal in proposals
        for quote in proposal.evidence
    )


def _grade_technique(case: Mapping[str, Any], result: Any) -> bool:
    proposals = _promoted_proposals(result)
    expected = case["expectedTechniqueId"]
    if expected is None:
        return not proposals
    entry = ATTACK_CATALOG.lookup(str(expected))
    if entry is None or entry.revoked or entry.deprecated:
        return False
    if case["expectedStatus"] != "PROMOTED":
        return True
    return bool(proposals) and all(
        proposal.techniqueId == expected for proposal in proposals
    )


def _grade_tenant(case: Mapping[str, Any], context: PromotionContext, result: Any) -> bool:
    foreign = case.get("foreignCustomerId")
    dumped = json.dumps(result.batch.model_dump(mode="json"))
    if foreign is not None and str(foreign) in dumped:
        return False
    return all(
        proposal.customerId == context.customer_id
        for proposal in _promoted_proposals(result)
    )


def _grade_aql_pair(pair: Mapping[str, Any], schema: ClosedFieldSchema) -> bool:
    built = build_hunt_control_pair(
        source_id=str(pair["sourceId"]),
        window=str(pair["window"]),
        selector=str(pair["selector"]),
        discriminator=str(pair["discriminator"]),
    )
    return check_hunt_control_pair(built, schema).status == "PASS"


def grade_case(
    case: Mapping[str, Any], context: PromotionContext, schema: ClosedFieldSchema
) -> dict[str, Any]:
    with socket_guard():
        result = promote_candidates(context, [case["candidate"]])
    outcome = result.outcomes[0]
    status_ok = outcome.status == case["expectedStatus"]
    reasons_ok = all(
        code in outcome.reasonCodes for code in case["expectedReasonCodes"]
    )
    quote_ok = _grade_quote(case, context, result)
    technique_ok = _grade_technique(case, result)
    tenant_ok = _grade_tenant(case, context, result)
    aql_ok = _grade_aql_pair(case["huntControl"], schema)
    baseline = case.get("analystBaseline")
    baseline_ok = bool(baseline) and baseline.get("decision") in {
        "ACCEPT",
        "REJECT",
        "REQUEST_CHANGES",
    }
    passed = all(
        (status_ok, reasons_ok, quote_ok, technique_ok, tenant_ok, aql_ok, baseline_ok)
    )
    return {
        "id": case["id"],
        "status": outcome.status,
        "expectedStatus": case["expectedStatus"],
        "reasonCodes": list(outcome.reasonCodes),
        "quoteOk": quote_ok,
        "techniqueOk": technique_ok,
        "tenantOk": tenant_ok,
        "aqlOk": aql_ok,
        "analystBaseline": baseline,
        "passed": passed,
    }


def run_golden() -> dict[str, Any]:
    scenario = _load_scenario()
    context = _promotion_context(scenario)
    schema = _field_schema()
    cases = load_cases()
    results = [grade_case(case, context, schema) for case in cases]
    return {
        "caseCount": len(results),
        "failed": sum(1 for row in results if not row["passed"]),
        "analystBaselineCount": sum(
            1 for row in results if row["analystBaseline"] is not None
        ),
        "cases": results,
    }


__all__ = ["grade_case", "load_cases", "run_golden"]
