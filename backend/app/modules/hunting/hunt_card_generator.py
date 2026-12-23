"""Hunt hypothesis card generation from an authorized report revision.

The card is built in-contour from a relevance-approved report revision and the
customer's approved log structure. The model only ever sees the frozen
four-field ``CloudHypothesisRequest`` (no report text, no few-shot); evidence
quotes are located and verified by code against the report body. A card is
only produced when at least one verbatim quote verifies, and its status is
always ``PROPOSED`` for the human review queue.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Protocol

from app.core.errors import ValidationError
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudHypothesisRequest,
    CloudModelResponseRef,
    HypothesisModelPort,
    assert_outbound_safe,
    canonical_body,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.hunting.contracts import (
    AdmiraltyCred,
    AdmiraltyRel,
    HuntAdmiralty,
    HuntAqlDraft,
    HuntEvidenceQuote,
    HuntHypothesisCard,
)
from app.modules.hunting.evidence_verifier import (
    MissingVerifiedEvidence,
    extract_verified_evidence,
)
from app.modules.hunting.log_onboarding import HuntLogStructureOut
from app.modules.hunting.relevance_gate import RelevanceGateOut
from app.modules.hunting.sigma_aql import (
    transpile_sigma_to_aql,
    transpile_splunk_to_aql,
)
from app.modules.intel.admiralty import weakest_admiralty
from app.modules.intel.report_link import ReportQueryAttachment

TECHNIQUE_PATTERN = re.compile(r"^T[0-9]{4}([.][0-9]{3})?$")
_TECHNIQUE_IN_TEXT = re.compile(r"\bT[0-9]{4}(?:[.][0-9]{3})?\b")
_DIGEST_PATTERN = re.compile(r"^[0-9a-f]{64}$")
IN_CONTOUR_MARKER = "in-contour-metadata-only:"
MAX_STATEMENT = 2000
MAX_PRECEDENT = 600
# P3-04 / M-5 decision (b): the HTTP generation path never asks a model to
# map ambiguous Sigma/Splunk fields. See docs/evidence/M11-P3-mapping.md.
LLM_MAPPING_ENABLED_IN_HTTP: Final[bool] = False
DEFAULT_BUDGET = BudgetLimits(
    maxTokens=2000, maxCost=1.0, maxToolCalls=2, maxDurationSeconds=60
)


class CardRefused(ValidationError):
    """The inputs do not authorize a card (gate, structure, ids, technique)."""


@dataclass(frozen=True)
class HuntReportRevision:
    """One authorized report revision read through the definer projection."""

    report_id: uuid.UUID
    report_revision_id: uuid.UUID
    revision_no: int
    report_digest: str
    title: str
    body: str
    affected_platforms: tuple[str, ...] = ()
    applicability: str = "partial"
    sectors: tuple[str, ...] = ()
    geography: tuple[str, ...] = ()


@dataclass(frozen=True)
class FewShotExample:
    """An accepted in-contour precedent for one sector and technique."""

    sector: str
    technique_id: str
    statement: str


class MetadataSource(Protocol):
    def organization_alias(self, customer_id: uuid.UUID) -> str: ...

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]: ...

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]: ...


def _normalize_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def resolve_technique_id(
    report: HuntReportRevision, explicit: str | None
) -> str:
    """Use the explicit ATT&CK id or the first one named in the report body."""
    if explicit is not None:
        if not TECHNIQUE_PATTERN.fullmatch(explicit):
            raise CardRefused("techniqueId is not an ATT&CK id")
        return explicit
    match = _TECHNIQUE_IN_TEXT.search(report.body)
    if match is None:
        raise CardRefused("the report revision names no ATT&CK technique")
    return match.group(0)


def resolve_log_source_type(
    report: HuntReportRevision, log_structure: HuntLogStructureOut
) -> str:
    """Require the report's affected platform to be covered by the customer log."""
    source = " ".join(log_structure.logSourceType.split())
    if not source:
        raise CardRefused("logSourceType must not be blank")
    platforms = [
        token
        for platform in report.affected_platforms
        if (token := _normalize_token(platform))
    ]
    if not platforms:
        return source
    source_normalized = _normalize_token(source)
    source_tokens = set(source_normalized.split("_"))
    for platform in platforms:
        if platform == source_normalized or platform in source_tokens:
            return source
        if platform in source_normalized:
            return source
    raise CardRefused("report log source is not available for the customer")


def select_few_shot(
    examples: Sequence[FewShotExample],
    *,
    sector: str,
    technique_id: str,
    limit: int = 3,
) -> tuple[FewShotExample, ...]:
    """In-contour few-shot filtered strictly by (sector, techniqueId)."""
    wanted_sector = sector.strip().casefold()
    selected: list[FewShotExample] = []
    seen: set[str] = set()
    for example in examples:
        if not wanted_sector or example.sector.strip().casefold() != wanted_sector:
            continue
        if example.technique_id != technique_id:
            continue
        statement = " ".join(example.statement.split())
        if not statement or statement in seen:
            continue
        seen.add(statement)
        selected.append(
            FewShotExample(
                sector=example.sector, technique_id=example.technique_id, statement=statement
            )
        )
        if len(selected) >= limit:
            break
    return tuple(selected)


def build_cloud_request(
    *,
    registry: MetadataSource,
    customer_id: uuid.UUID,
    technique_id: str,
) -> CloudHypothesisRequest:
    """The frozen four-field outbound object; extraction is never added here."""
    if not TECHNIQUE_PATTERN.fullmatch(technique_id):
        raise CardRefused("techniqueId is not an ATT&CK id")
    request = CloudHypothesisRequest(
        organizationName=registry.organization_alias(customer_id),
        logSourceTypes=list(registry.connected_log_source_types(customer_id)),
        fieldNames=list(registry.approved_field_names(customer_id)),
        techniqueId=technique_id,
    )
    body = assert_outbound_safe(request)
    if set(body) != set(CLOUD_REQUEST_KEYS):
        raise CardRefused("outbound payload left the four-field allowlist")
    return request


def compose_statement(
    *,
    model_text: str,
    technique_id: str,
    log_source_type: str,
    evidence: Sequence[HuntEvidenceQuote],
    few_shot: Sequence[FewShotExample],
) -> str:
    """Compose the card statement; few-shot precedence stays in-contour only."""
    text = " ".join(model_text.split())[:MAX_STATEMENT]
    if not text or text.startswith(IN_CONTOUR_MARKER):
        quote = evidence[0].quote if evidence else technique_id
        text = f"Hunt technique {technique_id} in {log_source_type}: {quote}"
    if few_shot:
        precedent = " ".join(few_shot[0].statement.split())[:MAX_PRECEDENT]
        if precedent:
            text = f"{text} Precedent: {precedent}"
    bounded = text.strip()[:MAX_STATEMENT]
    if not bounded:
        raise CardRefused("statement must not be blank")
    return bounded


def build_minimal_aql_draft(
    *,
    technique_id: str,
    log_source_type: str,
    attachments: ReportQueryAttachment | None = None,
) -> HuntAqlDraft:
    """Minimal placeholder draft; the Sigma/Splunk translator is not applied here."""
    source = re.sub(r"[^A-Za-z0-9_ ./()+-]", "", log_source_type)[:200]
    query = (
        "SELECT * FROM events WHERE technique = "
        f"'{technique_id}' AND logsource = '{source.strip()}'"
    )
    sigma_count = len(attachments.sigma) if attachments is not None else 0
    splunk_count = len(attachments.splunk) if attachments is not None else 0
    note = (
        "Placeholder draft: the deterministic Sigma-to-AQL transpiler is "
        f"delivered in M10-05. Attached queries present: sigma={sigma_count}, "
        f"splunk={splunk_count}."
    )
    return HuntAqlDraft(
        query=query[:20000],
        mapping=[],
        staticCheck="FAIL",
        note=note[:4000],
    )


def build_transpiled_aql_draft(
    *,
    log_structure: HuntLogStructureOut,
    attachments: ReportQueryAttachment | None,
    allow_llm_mapping: bool = LLM_MAPPING_ENABLED_IN_HTTP,
) -> HuntAqlDraft:
    """Deterministic Sigma/Splunk-to-AQL draft for the report's attachments.

    The first attachment that passes the inventory static check wins; when none
    passes, the first honest FAIL draft is kept. No attachment yields an
    explicit FAIL draft. ``allow_llm_mapping`` is pinned off in HTTP
    (``LLM_MAPPING_ENABLED_IN_HTTP is False``): ambiguous fields keep the
    deterministic fallback and fail the static check, and no query is ever
    executed.
    """
    if allow_llm_mapping and not LLM_MAPPING_ENABLED_IN_HTTP:
        raise CardRefused("LLM field mapping is disabled in the HTTP generation path")
    candidates: list[tuple[str, str]] = []
    if attachments is not None:
        candidates.extend(("sigma", query) for query in attachments.sigma)
        candidates.extend(("splunk", query) for query in attachments.splunk)
    if not candidates:
        return HuntAqlDraft(
            query="SELECT * FROM events",
            mapping=[],
            staticCheck="FAIL",
            note=(
                "No Sigma or Splunk query is attached to the authorized report; "
                "nothing was transpiled. No query was executed."
            ),
        )
    first: HuntAqlDraft | None = None
    for kind, query in candidates:
        draft = (
            transpile_sigma_to_aql(
                query, structure=log_structure, model=None, context=None
            )
            if kind == "sigma"
            else transpile_splunk_to_aql(
                query, structure=log_structure, model=None, context=None
            )
        )
        if first is None:
            first = draft
        if draft.staticCheck == "PASS":
            return draft
    assert first is not None
    return first


def _resolve_admiralty(
    admiralty_codes: tuple[AdmiraltyRel, AdmiraltyCred] | None,
) -> HuntAdmiralty:
    """Weakest evidence from canonical codes; absent codes stay unknown."""
    if admiralty_codes is None:
        return HuntAdmiralty(
            sourceReliability=None,
            informationCredibility=None,
            confidence="LOW",
        )
    reliability, information = admiralty_codes
    try:
        weakest = weakest_admiralty(reliability, information)
    except ValueError as exc:
        raise CardRefused("admiralty codes are not valid") from exc
    return HuntAdmiralty(
        sourceReliability=weakest.source_reliability,
        informationCredibility=weakest.information_credibility,
        confidence=weakest.confidence,
    )


def _card_content_digest(
    *,
    customer_id: uuid.UUID,
    report: HuntReportRevision,
    technique_id: str,
    log_source_type: str,
    statement: str,
    evidence: Sequence[HuntEvidenceQuote],
    admiralty: HuntAdmiralty,
    aql: HuntAqlDraft,
) -> str:
    payload = {
        "customerId": str(customer_id),
        "reportId": str(report.report_id),
        "reportDigest": report.report_digest,
        "techniqueId": technique_id,
        "logSourceType": log_source_type,
        "statement": statement,
        "evidence": [
            {
                "quote": quote.quote,
                "reportRevisionId": str(quote.reportRevisionId),
                "reportDigest": quote.reportDigest,
                "verified": quote.verified,
            }
            for quote in sorted(
                evidence,
                key=lambda item: (
                    item.reportDigest,
                    str(item.reportRevisionId),
                    item.quote,
                ),
            )
        ],
        "admiralty": admiralty.model_dump(mode="json"),
        "aqlDraft": aql.model_dump(mode="json"),
    }
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def generate_hunt_card(
    report: HuntReportRevision,
    *,
    customer_id: uuid.UUID,
    gate: RelevanceGateOut,
    log_structure: HuntLogStructureOut,
    registry: MetadataSource,
    model: HypothesisModelPort,
    sector: str,
    technique_id: str | None = None,
    few_shot: Sequence[FewShotExample] = (),
    admiralty_codes: tuple[AdmiraltyRel, AdmiraltyCred] | None = None,
    attachments: ReportQueryAttachment | None = None,
    budget: BudgetLimits | None = None,
    clock: Callable[[], datetime] | None = None,
    card_id: uuid.UUID | None = None,
    require_passing_aql: bool = False,
    allow_llm_mapping: bool = LLM_MAPPING_ENABLED_IN_HTTP,
) -> HuntHypothesisCard:
    """Build one PROPOSED card; raises without writing when evidence is absent."""
    if not _DIGEST_PATTERN.fullmatch(report.report_digest):
        raise CardRefused("reportDigest must be a sha256 hex digest")
    if gate.customerId != customer_id or gate.decision != "GENERATE":
        raise CardRefused("the relevance gate did not approve generation")
    if log_structure.customerId != customer_id:
        raise CardRefused("the hunt log structure belongs to another customer")
    if not log_structure.redactionConfirmed:
        raise CardRefused("the hunt log redaction is not confirmed")

    technique = resolve_technique_id(report, technique_id)
    log_source_type = resolve_log_source_type(report, log_structure)

    # A-3: quotes are located and verified by code before any model call.
    evidence = extract_verified_evidence(
        report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
        technique_id=technique,
    )
    if not evidence:
        raise MissingVerifiedEvidence(
            "no verbatim quote from the report revision could be verified"
        )

    aql = build_transpiled_aql_draft(
        log_structure=log_structure,
        attachments=attachments,
        allow_llm_mapping=allow_llm_mapping,
    )
    if require_passing_aql and aql.staticCheck != "PASS":
        raise CardRefused(
            "AQL static check did not pass; the draft was not attached to a card"
        )
    request = build_cloud_request(
        registry=registry, customer_id=customer_id, technique_id=technique
    )
    response = model.complete_hypothesis(
        request,
        customer_id=customer_id,
        budget=budget or DEFAULT_BUDGET,
    )
    if not isinstance(response, CloudModelResponseRef):
        raise CardRefused("the model returned an unexpected object")
    if set(canonical_body(request)) != set(CLOUD_REQUEST_KEYS):
        raise CardRefused("outbound payload left the four-field allowlist")

    selected = select_few_shot(
        few_shot, sector=sector, technique_id=technique
    )
    statement = compose_statement(
        model_text=response.text,
        technique_id=technique,
        log_source_type=log_source_type,
        evidence=evidence,
        few_shot=selected,
    )

    admiralty = _resolve_admiralty(admiralty_codes)
    digest = _card_content_digest(
        customer_id=customer_id,
        report=report,
        technique_id=technique,
        log_source_type=log_source_type,
        statement=statement,
        evidence=evidence,
        admiralty=admiralty,
        aql=aql,
    )
    now = (clock or (lambda: datetime.now(UTC)))()
    return HuntHypothesisCard(
        id=card_id or uuid.uuid4(),
        customerId=customer_id,
        reportId=report.report_id,
        reportDigest=report.report_digest,
        techniqueId=technique,
        logSourceType=log_source_type,
        statement=statement,
        evidence=list(evidence),
        admiralty=admiralty,
        aqlDraft=aql,
        status="PROPOSED",
        note=None,
        linkedCustomerId=None,
        linkedAsset=None,
        contentDigest=digest,
        createdAt=now,
    )


__all__ = [
    "DEFAULT_BUDGET",
    "IN_CONTOUR_MARKER",
    "LLM_MAPPING_ENABLED_IN_HTTP",
    "MAX_STATEMENT",
    "TECHNIQUE_PATTERN",
    "CardRefused",
    "FewShotExample",
    "HuntReportRevision",
    "MetadataSource",
    "build_cloud_request",
    "build_minimal_aql_draft",
    "build_transpiled_aql_draft",
    "compose_statement",
    "generate_hunt_card",
    "resolve_log_source_type",
    "resolve_technique_id",
    "select_few_shot",
]
