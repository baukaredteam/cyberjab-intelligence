"""S1 Intel Brief: deterministic, template-built from the pinned report.

No LLM, no network, no free-text analyst question is ever sent anywhere. Every
quote is located and verified verbatim against the exact pinned report revision
by code before it enters the IntelBrief. IOC lists stay empty (nothing is
fabricated); gaps are marked explicitly.
"""

from __future__ import annotations

import re

from app.modules.harness.contracts import (
    IntelBrief,
    IntelJudgment,
    IntelSource,
    IntelTechnique,
    RunContext,
)
from app.modules.harness.stages.common import AuthorizeFn
from app.modules.hunting.contracts import AdmiraltyCred, AdmiraltyRel, HuntAdmiralty
from app.modules.hunting.evidence_verifier import extract_verified_evidence
from app.modules.hunting.hunt_card_generator import HuntReportRevision
from app.modules.intel.admiralty import weakest_admiralty

_TECHNIQUE_IN_TEXT = re.compile(r"\bT[0-9]{4}(?:[.][0-9]{3})?\b")
INTEL_QUESTION = (
    "What behavior described in the pinned report should be hunted in the "
    "customer telemetry?"
)


def technique_ids_in_report(text: str) -> tuple[str, ...]:
    """Unique ATT&CK technique ids named in the report body, in document order."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _TECHNIQUE_IN_TEXT.finditer(text):
        value = match.group(0)
        if value not in seen:
            seen.add(value)
            found.append(value)
    return tuple(found)


def admiralty_from_codes(
    codes: tuple[AdmiraltyRel, AdmiraltyCred] | None,
) -> HuntAdmiralty:
    """Weakest evidence label from accepted codes; absent codes stay unknown."""
    if codes is None:
        return HuntAdmiralty(
            sourceReliability=None, informationCredibility=None, confidence="LOW"
        )
    weakest = weakest_admiralty(codes[0], codes[1])
    return HuntAdmiralty(
        sourceReliability=weakest.source_reliability,
        informationCredibility=weakest.information_credibility,
        confidence=weakest.confidence,
    )


def build_intel_brief(
    context: RunContext,
    report: HuntReportRevision,
    *,
    admiralty_proposal: HuntAdmiralty | None = None,
    authorize: AuthorizeFn | None = None,
) -> IntelBrief:
    """Template-only brief; quotes are code-verified against report.body."""
    if authorize is not None:
        authorize(
            "propose_intel_brief",
            {
                "runId": str(context.runId),
                "reportRevisionId": str(report.report_revision_id),
            },
        )
    admiralty = admiralty_proposal or admiralty_from_codes(None)
    judgments: list[IntelJudgment] = []
    techniques: list[IntelTechnique] = []
    behaviors: list[str] = []
    for technique in technique_ids_in_report(report.body)[:3]:
        quotes = extract_verified_evidence(
            report.body,
            report_revision_id=report.report_revision_id,
            report_digest=report.report_digest,
            technique_id=technique,
            limit=2,
        )
        if not quotes:
            continue
        quote_texts = tuple(quote.quote for quote in quotes)
        judgments.append(
            IntelJudgment(
                text=(
                    "Source report describes activity consistent with "
                    f"{technique} in the affected environment."
                ),
                confidence=admiralty.confidence,
                quotes=quote_texts,
                alternatives=(
                    f"Benign administrative or dual-use activity matching {technique}.",
                    "Reporting inaccuracy or misattribution in the external source.",
                ),
                whatWouldChangeIt=(
                    "Local telemetry from the pinned inventory showing no matching "
                    "behavior during the hunting window."
                ),
            )
        )
        techniques.append(
            IntelTechnique(id=technique, mode="OBSERVED", quotes=quote_texts)
        )
        behaviors.append(f"Telemetry consistent with {technique}")
    gaps: tuple[str, ...] = () if techniques else ("NO_VERIFIED_TECHNIQUE_QUOTE",)
    return IntelBrief(
        schemaVersion=1,
        customerId=context.customerId,
        runId=context.runId,
        intelQuestion=INTEL_QUESTION,
        sources=(
            IntelSource(
                reportRevisionId=report.report_revision_id,
                reportDigest=report.report_digest,
            ),
        ),
        judgments=tuple(judgments),
        techniques=tuple(techniques),
        behaviors=tuple(behaviors),
        observables=(),
        iocs=(),
        admiraltyProposal=admiralty,
        gaps=gaps,
    )


__all__ = [
    "INTEL_QUESTION",
    "admiralty_from_codes",
    "build_intel_brief",
    "technique_ids_in_report",
]
