"""Hunt hypothesis card: code-verified quotes, Admiralty, ATT&CK, dedupe."""

from __future__ import annotations

import copy
import json
import os
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.errors import (
    ValidationError as CoreValidationError,
)
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    PROMPT_TEMPLATE,
    CloudModelAdapter,
    CloudModelResponseRef,
    InMemoryAuditSink,
    assert_outbound_safe,
    canonical_body,
    select_hypothesis_model,
)
from app.integrations.model_port.cloud_model_config import CloudModelProviderConfig
from app.modules.agents.guardrails import ROLE_TOOLS
from app.modules.agents.hypothesis_bridge import (
    HuntCardStore,
    InMemoryHuntCardStore,
    SqlAuthorizedReportRevisionReader,
    SqlHuntCardStore,
    authorize_hunt_card_generation,
    generate_hunt_card_for_report,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.hunting.contracts import (
    HuntAdmiralty,
    HuntAqlDraft,
    HuntEvidenceQuote,
    HuntHypothesisCard,
)
from app.modules.hunting.evidence_verifier import (
    MissingVerifiedEvidence,
    build_verified_quote,
    extract_verified_evidence,
    locate_sentences,
    split_sentences,
    verify_quote,
)
from app.modules.hunting.hunt_card_generator import (
    CardRefused,
    FewShotExample,
    HuntReportRevision,
    build_cloud_request,
    build_minimal_aql_draft,
    compose_statement,
    generate_hunt_card,
    resolve_log_source_type,
    resolve_technique_id,
    select_few_shot,
)
from app.modules.hunting.log_onboarding import HuntFieldOut, HuntLogStructureOut
from app.modules.hunting.relevance_gate import RelevanceGateOut
from app.modules.intel.admiralty import (
    AdmiraltyWeakest,
    weakest_admiralty,
    weakest_confidence,
)
from app.modules.intel.report_link import (
    ReportLinkError,
    ReportQueryAttachment,
    read_query_attachments,
)
from tests.m8_llm_spy import LLMSpy, detect_forbidden, socket_guard

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-0000000e0a01")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-0000000e0b01")
USER_A = uuid.UUID("00000000-0000-4000-8000-0000000e1a01")
USER_B = uuid.UUID("00000000-0000-4000-8000-0000000e1b01")
REPORT_ID = uuid.UUID("00000000-0000-4000-8000-0000000e2a01")
REVISION_ID = uuid.UUID("00000000-0000-4000-8000-0000000e3a01")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-0000000e4a01")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-0000000e4b01")
UPLOAD_ID = uuid.UUID("00000000-0000-4000-8000-0000000e5a01")
THREAD_ID = uuid.UUID("00000000-0000-4000-8000-0000000e6a01")
DIGEST = "b" * 64
SOURCE_DIGEST = "c" * 64
TECHNIQUE = "T1059.001"

REPORT_BODY = (
    "SYNTHETIC_REPORT_BODY_ The actor exploited a public-facing gateway. "
    "The loader executes PowerShell commands via technique T1059.001 on Windows "
    "hosts. Command and control traffic reached 203.0.113.7 and "
    "bad.example.org with ivan@example.com."
)
EVIDENCE_SENTENCE = (
    "The loader executes PowerShell commands via technique T1059.001 on Windows hosts."
)

BUDGET = BudgetLimits(
    maxTokens=2000, maxCost=1.0, maxToolCalls=2, maxDurationSeconds=60
)


class _Registry:
    def organization_alias(self, customer_id: uuid.UUID) -> str:
        assert customer_id == CUSTOMER_A
        return "Client A"

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]:
        return ("CommandLine", "Image", "ParentImage")

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]:
        return ("windows_sysmon", "zeek_dns")


def _identity(
    user_id: uuid.UUID, roles: Sequence[str], customers: Sequence[uuid.UUID]
) -> Identity:
    return Identity(
        user_id=user_id,
        email=f"m10-04-{user_id.hex[-8:]}@test.local",
        display_name="M10-04 synthetic analyst",
        roles=tuple(roles),
        customer_ids=tuple(customers),
    )


def _report(**overrides: Any) -> HuntReportRevision:
    values: dict[str, Any] = {
        "report_id": REPORT_ID,
        "report_revision_id": REVISION_ID,
        "revision_no": 1,
        "report_digest": DIGEST,
        "title": "Synthetic APT report",
        "body": REPORT_BODY,
        "affected_platforms": ("windows",),
        "applicability": "exhaustive",
        "sectors": ("aviation",),
        "geography": ("Kazakhstan",),
    }
    values.update(overrides)
    return HuntReportRevision(**values)


def _gate(**overrides: Any) -> RelevanceGateOut:
    values: dict[str, Any] = {
        "customerId": CUSTOMER_A,
        "outcome": "MATCH",
        "factors": [],
        "ruleVersion": "relevance-v1",
        "decision": "GENERATE",
    }
    values.update(overrides)
    return RelevanceGateOut(**values)


def _structure(**overrides: Any) -> HuntLogStructureOut:
    values: dict[str, Any] = {
        "uploadId": UPLOAD_ID,
        "threadId": THREAD_ID,
        "customerId": CUSTOMER_A,
        "logSourceType": "windows_sysmon",
        "sourceCategory": "windows-sysmon",
        "product": "windows_sysmon",
        "detectedFormat": "kv",
        "eventNames": ["Process Create"],
        "fields": [
            HuntFieldOut(name="CommandLine", type="keyword", examples=["***"], pii=False),
            HuntFieldOut(name="Image", type="keyword", examples=["***"], pii=False),
        ],
        "sourceDigest": SOURCE_DIGEST,
        "redactionConfirmed": True,
        "status": "ACCEPTED",
    }
    values.update(overrides)
    return HuntLogStructureOut(**values)


def _config() -> CloudModelProviderConfig:
    return CloudModelProviderConfig(
        alias="openai",
        modelRef="neutral-cloud-hypothesis",
        apiKeyRef="vault://synthetic/m10-04/provider-key",
        endpointRef="https://provider.invalid/v1/hypothesis",
        allowedHosts=("provider.invalid",),
        enabled=True,
        egressEnabled=True,
        maxAttempts=1,
        timeoutMs=5000,
        ratePerMinute=10,
        maxConcurrency=1,
    )


def _cloud_model(spy: LLMSpy) -> CloudModelAdapter:
    return CloudModelAdapter(
        config=_config(),
        transport=spy,
        secret_resolver=spy,
        audit_sink=InMemoryAuditSink(),
        api_key_ref="vault://synthetic/m10-04/analyst-key",
        env={},
        sleeper=lambda seconds: None,
    )


def _spy(text: str = "Synthetic hunt hypothesis paragraph.") -> LLMSpy:
    return LLMSpy(
        response={
            "text": text,
            "usage": {"prompt_tokens": 10, "completion_tokens": 6},
        }
    )


def _generate(**overrides: Any) -> HuntHypothesisCard:
    values: dict[str, Any] = {
        "report": _report(),
        "customer_id": CUSTOMER_A,
        "gate": _gate(),
        "log_structure": _structure(),
        "registry": _Registry(),
        "model": _cloud_model(_spy()),
        "sector": "aviation",
        "clock": lambda: datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
    }
    values.update(overrides)
    return generate_hunt_card(**values)


def test_evidence_quote_must_be_verbatim_in_the_report() -> None:
    sentences = split_sentences(REPORT_BODY)
    assert EVIDENCE_SENTENCE in sentences
    assert verify_quote(REPORT_BODY, EVIDENCE_SENTENCE) is True
    assert verify_quote(REPORT_BODY, "The actor used a zero-day exploit.") is False
    assert verify_quote(REPORT_BODY, "") is False
    assert verify_quote(REPORT_BODY, "   ") is False
    assert verify_quote(REPORT_BODY, "  " + EVIDENCE_SENTENCE) is False
    assert (
        verify_quote(REPORT_BODY, EVIDENCE_SENTENCE.replace("PowerShell", "powershell"))
        is False
    )
    assert verify_quote(REPORT_BODY, EVIDENCE_SENTENCE.upper()) is False
    assert verify_quote(cast(Any, None), EVIDENCE_SENTENCE) is False
    assert verify_quote(REPORT_BODY, cast(Any, None)) is False

    assert (
        build_verified_quote(
            REPORT_BODY,
            "The actor used a zero-day exploit.",
            report_revision_id=REVISION_ID,
            report_digest=DIGEST,
        )
        is None
    )
    verified = build_verified_quote(
        REPORT_BODY,
        EVIDENCE_SENTENCE,
        report_revision_id=REVISION_ID,
        report_digest=DIGEST,
    )
    assert verified is not None
    assert verified.verified is True
    assert verified.quote == EVIDENCE_SENTENCE
    assert verified.reportRevisionId == REVISION_ID
    assert verified.reportDigest == DIGEST


def test_code_locator_extracts_only_verbatim_sentences() -> None:
    located = locate_sentences(REPORT_BODY, technique_id=TECHNIQUE)
    assert located == (EVIDENCE_SENTENCE,)
    evidence = extract_verified_evidence(
        REPORT_BODY,
        report_revision_id=REVISION_ID,
        report_digest=DIGEST,
        technique_id=TECHNIQUE,
    )
    assert [quote.quote for quote in evidence] == [EVIDENCE_SENTENCE]
    assert all(quote.verified is True for quote in evidence)
    assert all(quote.quote in REPORT_BODY for quote in evidence)


def test_missing_quote_prevents_card_creation() -> None:
    report_without_evidence = _report(body="A narrative without the technique id.")
    with pytest.raises(MissingVerifiedEvidence):
        _generate(report=report_without_evidence, technique_id="T1566")

    assert (
        extract_verified_evidence(
            "A narrative without the technique id.",
            report_revision_id=REVISION_ID,
            report_digest=DIGEST,
            technique_id=TECHNIQUE,
        )
        == ()
    )


def test_evidence_is_verified_without_the_search_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.search import service as search_service

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("evidence verification must not use the search index")

    monkeypatch.setattr(search_service, "search", _boom)
    card = _generate()
    assert card.evidence
    assert all(quote.quote in REPORT_BODY for quote in card.evidence)

    for name in ("evidence_verifier.py", "hunt_card_generator.py"):
        source = (BACKEND_DIR / "app" / "modules" / "hunting" / name).read_text(
            encoding="utf-8"
        )
        assert "modules.search" not in source
        assert "search_documents" not in source


@pytest.mark.parametrize(
    ("reliability", "credibility", "expected"),
    [
        ("A", "1", "HIGH"),
        ("B", "2", "HIGH"),
        ("C", "2", "MODERATE"),
        ("A", "3", "MODERATE"),
        ("A", "4", "LOW"),
        ("D", "1", "LOW"),
        ("B", "5", "LOW"),
        ("F", "1", "LOW"),
        ("B", "3", "MODERATE"),
    ],
)
def test_confidence_is_the_weakest_evidence_code(
    reliability: str, credibility: str, expected: str
) -> None:
    assert (
        weakest_confidence(
            cast(Any, reliability), cast(Any, credibility)
        )
        == expected
    )


def test_admiralty_never_exposes_a_numeric_score_or_average() -> None:
    weakest = weakest_admiralty("A", "4")
    assert weakest == AdmiraltyWeakest(
        source_reliability="A",
        information_credibility="4",
        confidence="LOW",
    )
    with pytest.raises(ValueError):
        weakest_admiralty(cast(Any, "Z"), "1")
    with pytest.raises(ValueError):
        weakest_admiralty("A", cast(Any, "9"))

    card = _generate()
    admiralty = card.admiralty
    assert isinstance(admiralty, HuntAdmiralty)
    assert set(admiralty.model_dump()) == {
        "sourceReliability",
        "informationCredibility",
        "confidence",
    }
    assert admiralty.confidence in {"LOW", "MODERATE", "HIGH"}
    # No canonical rating means honest nulls, never fabricated B/2|3 codes.
    assert admiralty.sourceReliability is None
    assert admiralty.informationCredibility is None
    assert admiralty.confidence == "LOW"

    explicit = _generate(admiralty_codes=("A", "4"))
    assert explicit.admiralty.sourceReliability == "A"
    assert explicit.admiralty.informationCredibility == "4"
    assert explicit.admiralty.confidence == "LOW"

    with pytest.raises(CardRefused):
        _generate(admiralty_codes=(cast(Any, "Z"), "1"))

    generator_source = (
        BACKEND_DIR / "app" / "modules" / "hunting" / "hunt_card_generator.py"
    ).read_text(encoding="utf-8")
    assert "DEFAULT_SOURCE_RELIABILITY" not in generator_source


def test_cloud_payload_has_only_four_allowlisted_fields() -> None:
    spy = _spy()
    model = _cloud_model(spy)
    with socket_guard():
        card = _generate(model=model)
    assert card.status == "PROPOSED"
    assert spy.attempts == 1
    captured = spy.captured[0]
    assert set(captured.body) == {
        "organizationName",
        "logSourceTypes",
        "fieldNames",
        "techniqueId",
    }
    assert captured.body["organizationName"] == "Client A"
    assert captured.body["logSourceTypes"] == ["windows_sysmon", "zeek_dns"]
    assert captured.body["fieldNames"] == ["CommandLine", "Image", "ParentImage"]
    assert captured.body["techniqueId"] == TECHNIQUE
    assert detect_forbidden(spy.sent_text()) == {}
    assert detect_forbidden(captured.body_bytes.decode("utf-8")) == {}
    for marker in (
        "SYNTHETIC_REPORT_BODY_",
        "203.0.113.7",
        "bad.example.org",
        "ivan@example.com",
        "The loader executes PowerShell",
    ):
        assert marker not in spy.sent_text()


def test_frozen_cloud_contract_is_not_extended() -> None:
    assert frozenset(
        {"organizationName", "logSourceTypes", "fieldNames", "techniqueId"}
    ) == CLOUD_REQUEST_KEYS
    assert "few-shot" not in PROMPT_TEMPLATE.lower()
    assert "few_shot" not in PROMPT_TEMPLATE.lower()
    request = build_cloud_request(
        registry=_Registry(), customer_id=CUSTOMER_A, technique_id=TECHNIQUE
    )
    assert set(canonical_body(request)) == set(CLOUD_REQUEST_KEYS)
    assert assert_outbound_safe(request) == canonical_body(request)


def test_authorization_refuses_foreign_customer_role_tool_and_disabled() -> None:
    analyst = _identity(USER_A, ("ANALYST",), (CUSTOMER_A,))
    with pytest.raises(NotFoundError):
        authorize_hunt_card_generation(
            _identity(USER_A, ("ANALYST",), (CUSTOMER_B,)), CUSTOMER_A
        )
    with pytest.raises(ForbiddenError):
        authorize_hunt_card_generation(
            _identity(USER_A, (), (CUSTOMER_A,)), CUSTOMER_A
        )
    with pytest.raises(ForbiddenError):
        authorize_hunt_card_generation(
            analyst, CUSTOMER_A, agent_role="log_parser"
        )
    with pytest.raises(ForbiddenError):
        authorize_hunt_card_generation(
            analyst, CUSTOMER_A, agent_role="field_mapper"
        )
    with pytest.raises(ForbiddenError):
        authorize_hunt_card_generation(
            analyst,
            CUSTOMER_A,
            agent_role="log_parser",
            tool_allowlist=("read_raw_log",),
        )
    with pytest.raises(ForbiddenError):
        authorize_hunt_card_generation(
            analyst,
            CUSTOMER_A,
            tool_allowlist=("read_feed_item",),
        )
    with pytest.raises(ForbiddenError):
        authorize_hunt_card_generation(analyst, CUSTOMER_A, agent_enabled=False)

    authorize_hunt_card_generation(analyst, CUSTOMER_A)
    assert "authorized_latest_report" not in ROLE_TOOLS["log_parser"]
    assert "authorized_latest_report" not in ROLE_TOOLS["field_mapper"]
    assert "authorized_latest_report" in ROLE_TOOLS["hypothesis_generator"]


class _BoomSession:
    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a denied caller must not reach the database")


def test_log_parser_never_reaches_the_report_reader_or_the_model() -> None:
    spy = _spy()
    for role in ("log_parser", "field_mapper"):
        with pytest.raises(ForbiddenError):
            generate_hunt_card_for_report(
                cast(Session, _BoomSession()),
                _identity(USER_A, ("ANALYST",), (CUSTOMER_A,)),
                customer_id=CUSTOMER_A,
                report_id=REPORT_ID,
                expected_report_digest=DIGEST,
                gate=_gate(),
                log_structure=_structure(),
                model=_cloud_model(spy),
                sector="aviation",
                agent_role=role,
            )
    assert spy.attempts == 0

    with pytest.raises(ForbiddenError):
        generate_hunt_card_for_report(
            cast(Session, _BoomSession()),
            _identity(USER_A, ("ANALYST",), (CUSTOMER_A,)),
            customer_id=CUSTOMER_A,
            report_id=REPORT_ID,
            expected_report_digest=DIGEST,
            gate=_gate(),
            log_structure=_structure(),
            model=_cloud_model(spy),
            sector="aviation",
            agent_enabled=False,
        )
    assert spy.attempts == 0


def test_gate_must_be_generate_and_card_is_proposed_only() -> None:
    spy = _spy()
    for decision, outcome in (("SKIP", "NO_MATCH"), ("NEEDS_CONTEXT", "UNKNOWN")):
        with pytest.raises(CardRefused):
            _generate(
                gate=_gate(decision=decision, outcome=outcome),
                model=_cloud_model(spy),
            )
    assert spy.attempts == 0

    with pytest.raises(CardRefused):
        _generate(log_structure=_structure(redactionConfirmed=False))
    with pytest.raises(CardRefused):
        _generate(log_structure=_structure(customerId=CUSTOMER_B))

    card = _generate()
    assert card.status == "PROPOSED"
    assert card.note is None
    assert card.linkedCustomerId is None
    assert card.linkedAsset is None
    assert card.techniqueId == TECHNIQUE
    assert card.logSourceType == "windows_sysmon"
    assert card.reportDigest == DIGEST
    assert len(card.contentDigest) == 64
    assert all(quote.verified is True for quote in card.evidence)
    assert isinstance(card.aqlDraft, HuntAqlDraft)


def test_technique_and_log_source_are_checked_against_report_and_customer() -> None:
    report = _report()
    assert resolve_technique_id(report, None) == TECHNIQUE
    assert resolve_technique_id(report, "T1059.001") == "T1059.001"
    with pytest.raises(CardRefused):
        resolve_technique_id(report, "T123")
    with pytest.raises(CardRefused):
        resolve_technique_id(_report(body="no technique here"), None)

    assert resolve_log_source_type(report, _structure()) == "windows_sysmon"
    with pytest.raises(CardRefused):
        resolve_log_source_type(
            _report(affected_platforms=("mainframe",)), _structure()
        )
    assert (
        resolve_log_source_type(
            _report(affected_platforms=()), _structure()
        )
        == "windows_sysmon"
    )


def test_in_memory_store_is_idempotent_by_content_key() -> None:
    store: HuntCardStore = InMemoryHuntCardStore()
    first = _generate()
    second = _generate(card_id=uuid.uuid4())
    assert first.contentDigest == second.contentDigest
    saved_first = store.save(first)
    saved_second = store.save(second)
    assert saved_first.id == saved_second.id
    assert len(cast(InMemoryHuntCardStore, store).rows) == 1


def test_few_shot_is_in_contour_and_selected_by_sector_and_technique() -> None:
    matched = FewShotExample(
        sector="aviation",
        technique_id=TECHNIQUE,
        statement="Accepted precedent statement for aviation T1059.001.",
    )
    other_sector = FewShotExample(
        sector="energy",
        technique_id=TECHNIQUE,
        statement="Accepted precedent for energy only.",
    )
    other_technique = FewShotExample(
        sector="aviation",
        technique_id="T1566",
        statement="Accepted precedent for another technique.",
    )
    selected = select_few_shot(
        [other_sector, other_technique, matched],
        sector="aviation",
        technique_id=TECHNIQUE,
    )
    assert selected == (matched,)

    spy = _spy()
    card = _generate(
        model=_cloud_model(spy),
        few_shot=[other_sector, other_technique, matched],
    )
    assert "Accepted precedent statement for aviation T1059.001." in card.statement
    assert "energy only" not in card.statement
    assert "another technique" not in card.statement
    assert spy.attempts == 1
    assert "Accepted precedent" not in spy.sent_text()
    assert set(spy.captured[0].body) == set(CLOUD_REQUEST_KEYS)

    no_match = select_few_shot(
        [other_sector, other_technique],
        sector="aviation",
        technique_id=TECHNIQUE,
    )
    assert no_match == ()
    statement = compose_statement(
        model_text="Base statement.",
        technique_id=TECHNIQUE,
        log_source_type="windows_sysmon",
        evidence=list(_generate().evidence),
        few_shot=selected,
    )
    assert statement.startswith("Base statement.")
    assert matched.statement in statement


def test_sigma_splunk_adapter_is_read_only_and_bounded() -> None:
    payload: dict[str, Any] = {
        "title": "Synthetic report",
        "sigma": "title: PowerShell\nlogsource:\n  product: windows",
        "splunk": ["index=main EventCode=4688", "| stats count by Image"],
    }
    snapshot = copy.deepcopy(payload)
    with socket_guard():
        attachment = read_query_attachments(payload)
    assert isinstance(attachment, ReportQueryAttachment)
    assert attachment.sigma == (
        "title: PowerShell\nlogsource:\n  product: windows",
    )
    assert attachment.splunk == (
        "index=main EventCode=4688",
        "| stats count by Image",
    )
    assert payload == snapshot
    assert read_query_attachments({}) == ReportQueryAttachment()

    with pytest.raises(ReportLinkError):
        read_query_attachments({"sigma": 7})
    with pytest.raises(ReportLinkError):
        read_query_attachments({"splunk": ["ok", 7]})
    with pytest.raises(ReportLinkError):
        read_query_attachments({"sigma": ["x" * 20001]})
    with pytest.raises(ReportLinkError):
        read_query_attachments({"splunk": ["q"] * 21})

    draft = build_minimal_aql_draft(
        technique_id=TECHNIQUE,
        log_source_type="windows_sysmon",
        attachments=attachment,
    )
    assert draft.staticCheck == "FAIL"
    assert draft.mapping == []
    assert "M10-05" in draft.note
    assert draft.query


def test_egress_spy_reports_zero_forbidden_fields_or_values() -> None:
    spy = _spy()
    with socket_guard():
        card = _generate(model=_cloud_model(spy))
    assert card.evidence
    captured = spy.captured[0]
    forbidden_keys = set(captured.body) - set(CLOUD_REQUEST_KEYS)
    forbidden_values = detect_forbidden(spy.sent_text())
    assert forbidden_keys == set()
    assert forbidden_values == {}


def test_internal_usecase_is_not_mounted_as_an_http_route() -> None:
    interface_dir = BACKEND_DIR / "app" / "interfaces" / "analyst_api"
    for path in sorted(interface_dir.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert "generate_hunt_card_for_report" not in source
        # The M15-07 routes import the read-only ``HuntReportRevision`` type,
        # never the generator's usecase entrypoints; no handler may mount one.
        assert "generate_hunt_card(" not in source
        assert "hunt_card_generator.generate" not in source
    generator_source = (
        BACKEND_DIR / "app" / "modules" / "hunting" / "hunt_card_generator.py"
    ).read_text(encoding="utf-8")
    assert 'status="PROPOSED"' in generator_source
    for forbidden in ("ACCEPTED", "REJECTED", "IN_REVIEW"):
        assert f'status="{forbidden}"' not in generator_source


db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

HUNT_TABLES = (
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypothesis_feedback",
)


def _disable_triggers(connection: Any, tables: tuple[str, ...]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))


def _enable_triggers(connection: Any, tables: tuple[str, ...]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _purge(engine: Engine) -> None:
    with engine.begin() as connection:
        _disable_triggers(connection, HUNT_TABLES)
        connection.execute(
            text(
                "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM hunting.hunt_hypothesis_evidence "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM hunting.hunt_hypothesis_feedback "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM hunting.hunt_hypotheses "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        _enable_triggers(connection, HUNT_TABLES)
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
            text("DELETE FROM intelligence.report_revisions WHERE id = :r"),
            {"r": REVISION_ID},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id = :r"),
            {"r": REPORT_ID},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:a, :b)"),
            {"a": USER_A, "b": USER_B},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M10-04 org A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['windows'], 'qradar'), "
                "(:b, 'M10-04 org B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['windows'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                "VALUES (:a, 'm10-04-a@example.test', 'M10-04 analyst A', true), "
                "(:b, 'm10-04-b@example.test', 'M10-04 analyst B', true)"
            ),
            {"a": USER_A, "b": USER_B},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) "
                "VALUES (:r, 'feed:m10-04-synthetic-report')"
            ),
            {"r": REPORT_ID},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:rev, :report, 1, 'M10-04 report', :body, ARRAY['windows'], "
                "'exhaustive', ARRAY['aviation'], ARRAY['Kazakhstan'], :digest)"
            ),
            {
                "rev": REVISION_ID,
                "report": REPORT_ID,
                "body": REPORT_BODY,
                "digest": DIGEST,
            },
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches "
                "(id, customer_id, report_id, current_revision_id) "
                "VALUES (:match, :customer, :report, NULL)"
            ),
            {"match": MATCH_A, "customer": CUSTOMER_A, "report": REPORT_ID},
        )


@pytest.fixture(scope="module")
def dbs() -> Any:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    yield migrator, runtime
    _purge(migrator)
    runtime.dispose()
    migrator.dispose()


def _runtime_session(runtime: Engine, customer: uuid.UUID, user: uuid.UUID) -> Session:
    session = Session(runtime)
    session.begin()
    session.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )
    session.execute(
        text("SELECT set_config('app.user_id', :uid, true)"),
        {"uid": str(user)},
    )
    return session


def _count(engine: Engine, statement: str, **params: Any) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(statement), params).scalar_one())


@db
def test_usecase_reads_definer_report_verifies_digest_persists_and_dedupes(
    dbs: tuple[Engine, Engine],
) -> None:
    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    identity = _identity(USER_A, ("ANALYST",), (CUSTOMER_A,))
    try:
        spy = _spy()
        model = _cloud_model(spy)
        session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            with socket_guard():
                first = generate_hunt_card_for_report(
                    session,
                    identity,
                    customer_id=CUSTOMER_A,
                    report_id=REPORT_ID,
                    expected_report_digest=DIGEST,
                    gate=_gate(),
                    log_structure=_structure(),
                    model=model,
                    sector="aviation",
                    registry=_Registry(),
                    clock=lambda: datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
                )
            session.commit()
        finally:
            session.close()

        assert first.status == "PROPOSED"
        assert first.customerId == CUSTOMER_A
        assert first.reportId == REPORT_ID
        assert first.reportDigest == DIGEST
        assert first.evidence
        assert all(q.verified is True and q.quote in REPORT_BODY for q in first.evidence)
        assert all(q.reportRevisionId == REVISION_ID for q in first.evidence)
        assert first.admiralty.sourceReliability is None
        assert first.admiralty.informationCredibility is None
        assert first.admiralty.confidence == "LOW"
        assert spy.attempts == 1
        assert set(spy.captured[0].body) == set(CLOUD_REQUEST_KEYS)
        assert detect_forbidden(spy.sent_text()) == {}

        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c",
                c=CUSTOMER_A,
            )
            == 1
        )
        evidence_count = _count(
            migrator,
            "SELECT count(*) FROM hunting.hunt_hypothesis_evidence "
            "WHERE customer_id = :c AND hypothesis_id = :h AND verified",
            c=CUSTOMER_A,
            h=first.id,
        )
        assert evidence_count == len(first.evidence)

        session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            second = generate_hunt_card_for_report(
                session,
                identity,
                customer_id=CUSTOMER_A,
                report_id=REPORT_ID,
                expected_report_digest=DIGEST,
                gate=_gate(),
                log_structure=_structure(),
                model=model,
                sector="aviation",
                registry=_Registry(),
                clock=lambda: datetime(2026, 12, 17, 8, 5, tzinfo=UTC),
            )
            session.commit()
        finally:
            session.close()
        assert second.id == first.id
        assert second.contentDigest == first.contentDigest
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c",
                c=CUSTOMER_A,
            )
            == 1
        )
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypothesis_evidence "
                "WHERE customer_id = :c AND hypothesis_id = :h",
                c=CUSTOMER_A,
                h=first.id,
            )
            == evidence_count
        )

        # Foreign tenant: 404 before any model call, zero visible rows.
        spy_foreign = _spy()
        foreign_identity = _identity(USER_B, ("ANALYST",), (CUSTOMER_B,))
        session = _runtime_session(runtime, CUSTOMER_B, USER_B)
        try:
            with pytest.raises(NotFoundError):
                generate_hunt_card_for_report(
                    session,
                    foreign_identity,
                    customer_id=CUSTOMER_B,
                    report_id=REPORT_ID,
                    expected_report_digest=DIGEST,
                    gate=_gate(customerId=CUSTOMER_B),
                    log_structure=_structure(customerId=CUSTOMER_B),
                    model=_cloud_model(spy_foreign),
                    sector="aviation",
                    registry=_Registry(),
                )
            session.rollback()
        finally:
            session.close()
        assert spy_foreign.attempts == 0

        # Digest mismatch: conflict before the model is called.
        spy_stale = _spy()
        session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            with pytest.raises(ConflictError):
                generate_hunt_card_for_report(
                    session,
                    identity,
                    customer_id=CUSTOMER_A,
                    report_id=REPORT_ID,
                    expected_report_digest="a" * 64,
                    gate=_gate(),
                    log_structure=_structure(),
                    model=_cloud_model(spy_stale),
                    sector="aviation",
                    registry=_Registry(),
                )
            session.rollback()
        finally:
            session.close()
        assert spy_stale.attempts == 0

        # The definer reader itself checks the digest too.
        reader_session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            reader = SqlAuthorizedReportRevisionReader(reader_session)
            revision = reader.read_authorized_report(
                customer_id=CUSTOMER_A,
                report_id=REPORT_ID,
                expected_digest=DIGEST,
            )
            assert revision.body == REPORT_BODY
            assert revision.report_revision_id == REVISION_ID
            with pytest.raises(ConflictError):
                reader.read_authorized_report(
                    customer_id=CUSTOMER_A,
                    report_id=REPORT_ID,
                    expected_digest="f" * 64,
                )
            reader_session.rollback()
        finally:
            reader_session.close()
    finally:
        _purge(migrator)


@db
def test_accepted_feedback_becomes_in_contour_few_shot(
    dbs: tuple[Engine, Engine],
) -> None:
    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    identity = _identity(USER_A, ("ANALYST",), (CUSTOMER_A,))
    precedent = "Accepted precedent for aviation T1059.001."
    try:
        spy = _spy()
        model = _cloud_model(spy)
        session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            first = generate_hunt_card_for_report(
                session,
                identity,
                customer_id=CUSTOMER_A,
                report_id=REPORT_ID,
                expected_report_digest=DIGEST,
                gate=_gate(),
                log_structure=_structure(),
                model=model,
                sector="aviation",
                registry=_Registry(),
            )
            session.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_feedback("
                    "CAST(:id AS uuid), CAST(:customer AS uuid), "
                    "CAST(:hypothesis AS uuid), 'ACCEPT', 'aviation', "
                    ":technique, :statement, CAST(:reviewer AS uuid))"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "hypothesis": first.id,
                    "technique": TECHNIQUE,
                    "statement": precedent,
                    "reviewer": USER_A,
                },
            )
            session.commit()
        finally:
            session.close()

        spy_next = _spy()
        session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            second = generate_hunt_card_for_report(
                session,
                identity,
                customer_id=CUSTOMER_A,
                report_id=REPORT_ID,
                expected_report_digest=DIGEST,
                gate=_gate(),
                log_structure=_structure(),
                model=_cloud_model(spy_next),
                sector="aviation",
                registry=_Registry(),
            )
            session.commit()
        finally:
            session.close()
        assert precedent in second.statement
        assert "Accepted precedent" not in spy_next.sent_text()
        assert set(spy_next.captured[0].body) == set(CLOUD_REQUEST_KEYS)
    finally:
        _purge(migrator)


@db
def test_unverifiable_report_creates_no_card_in_database(
    dbs: tuple[Engine, Engine],
) -> None:
    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    try:
        session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            with pytest.raises(MissingVerifiedEvidence):
                generate_hunt_card_for_report(
                    session,
                    _identity(USER_A, ("ANALYST",), (CUSTOMER_A,)),
                    customer_id=CUSTOMER_A,
                    report_id=REPORT_ID,
                    expected_report_digest=DIGEST,
                    gate=_gate(),
                    log_structure=_structure(),
                    model=_cloud_model(_spy()),
                    sector="aviation",
                    technique_id="T1566",
                    registry=_Registry(),
                )
            session.rollback()
        finally:
            session.close()
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c",
                c=CUSTOMER_A,
            )
            == 0
        )
    finally:
        _purge(migrator)


@db
def test_sql_store_refuses_verified_evidence_without_exact_substring(
    dbs: tuple[Engine, Engine],
) -> None:
    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    try:
        card = _generate()
        assert [quote.quote for quote in card.evidence] == [EVIDENCE_SENTENCE]
        forged_quotes = (
            HuntEvidenceQuote(
                quote="A fabricated sentence with T1059.001 absent from the revision.",
                reportRevisionId=REVISION_ID,
                reportDigest=DIGEST,
                verified=True,
            ),
            HuntEvidenceQuote(
                quote=EVIDENCE_SENTENCE.replace("PowerShell", "powershell"),
                reportRevisionId=REVISION_ID,
                reportDigest=DIGEST,
                verified=True,
            ),
            HuntEvidenceQuote(
                quote=EVIDENCE_SENTENCE,
                reportRevisionId=uuid.uuid4(),
                reportDigest=DIGEST,
                verified=True,
            ),
        )
        for forged_quote in forged_quotes:
            forged = card.model_copy(update={"evidence": [forged_quote]})
            session = _runtime_session(runtime, CUSTOMER_A, USER_A)
            try:
                with pytest.raises(CoreValidationError):
                    SqlHuntCardStore(session).save(forged)
                session.rollback()
            finally:
                session.close()
            assert (
                _count(
                    migrator,
                    "SELECT count(*) FROM hunting.hunt_hypotheses "
                    "WHERE customer_id = :c",
                    c=CUSTOMER_A,
                )
                == 0
            )
            assert (
                _count(
                    migrator,
                    "SELECT count(*) FROM hunting.hunt_hypothesis_evidence "
                    "WHERE customer_id = :c",
                    c=CUSTOMER_A,
                )
                == 0
            )

        session = _runtime_session(runtime, CUSTOMER_A, USER_A)
        try:
            saved = SqlHuntCardStore(session).save(card)
            session.commit()
        finally:
            session.close()
        assert saved.id == card.id
        assert [quote.quote for quote in saved.evidence] == [EVIDENCE_SENTENCE]
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypothesis_evidence "
                "WHERE customer_id = :c AND hypothesis_id = :h AND verified",
                c=CUSTOMER_A,
                h=card.id,
            )
            == 1
        )
    finally:
        _purge(migrator)


@db
def test_sql_store_rejects_uncontrolled_direct_table_access(
    dbs: tuple[Engine, Engine],
) -> None:
    from sqlalchemy.exc import DBAPIError

    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    try:
        with pytest.raises(DBAPIError), runtime.begin() as connection:
            connection.execute(text("SELECT * FROM hunting.hunt_hypotheses LIMIT 1"))
    finally:
        _purge(migrator)


def test_select_hypothesis_model_stays_in_contour_without_cloud_config() -> None:
    spy = LLMSpy()
    with socket_guard():
        model = select_hypothesis_model(
            None,
            audit_sink=InMemoryAuditSink(),
            transport=spy,
            secret_resolver=spy,
            env={},
        )
        card = _generate(model=model)
    assert spy.attempts == 0
    assert card.status == "PROPOSED"
    assert card.statement
    assert card.evidence
    response_type = CloudModelResponseRef
    assert response_type is not None


def test_contract_card_round_trip_has_no_extra_fields() -> None:
    card = _generate()
    dumped = card.model_dump(mode="json")
    assert set(dumped) == {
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
    again = HuntHypothesisCard.model_validate(dumped)
    assert again.model_dump(mode="json") == dumped
    with pytest.raises(ValidationError):
        HuntEvidenceQuote(
            quote=EVIDENCE_SENTENCE,
            reportRevisionId=REVISION_ID,
            reportDigest=DIGEST,
            verified=False,  # type: ignore[arg-type]
        )
    assert json.dumps(dumped)
