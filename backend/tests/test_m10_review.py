"""M10-06: hunt-hypothesis review queue, human gate and in-contour few-shot.

Pure cases need no database and open no socket. Database cases run against the
real test database at head 0044 and are skipped when the URLs are unset.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudModelAdapter,
    InMemoryAuditSink,
)
from app.integrations.model_port.cloud_model_config import CloudModelProviderConfig
from app.main import create_app
from app.modules.agents.workers import BudgetLimits
from app.modules.hunting.contracts import (
    HuntAdmiralty,
    HuntAqlDraft,
    HuntEvidenceQuote,
    HuntHypothesisCard,
)
from app.modules.hunting.few_shot import (
    FewShotExample,
    InMemoryFewShotFeedback,
    SqlFewShotFeedback,
    as_generator_examples,
    build_few_shot_example,
)
from app.modules.hunting.hunt_card_generator import (
    FewShotExample as GeneratorFewShotExample,
)
from app.modules.hunting.hunt_card_generator import (
    HuntReportRevision,
    generate_hunt_card,
)
from app.modules.hunting.log_onboarding import HuntFieldOut, HuntLogStructureOut
from app.modules.hunting.relevance_gate import RelevanceGateOut
from app.modules.hunting.review_service import (
    ACTION_ACCEPTED,
    ACTION_PROPOSED,
    ACTION_REJECTED,
    ACTION_REVIEW_DENIED,
    HUNT_REVIEW_OBJECT_TYPE,
    HuntDecisionRequest,
    InMemoryHuntReviewStore,
    SqlHuntReviewStore,
    decide_hunt_hypothesis,
    get_hunt_hypothesis,
    queue_hypotheses,
    record_hypothesis_author,
)
from tests.conftest import build_settings
from tests.m8_llm_spy import LLMSpy, detect_forbidden, socket_guard

BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-0000000f0a01")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-0000000f0b01")
AUTHOR_A = uuid.UUID("00000000-0000-4000-8000-0000000f1a01")
USER_B = uuid.UUID("00000000-0000-4000-8000-0000000f1b01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-0000000f1c01")
REPORT_ID = uuid.UUID("00000000-0000-4000-8000-0000000f2a01")
REVISION_ID = uuid.UUID("00000000-0000-4000-8000-0000000f3a01")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-0000000f4a01")
HYPOTHESIS_ID = uuid.UUID("00000000-0000-4000-8000-0000000f5a01")
UPLOAD_ID = uuid.UUID("00000000-0000-4000-8000-0000000f6a01")
THREAD_ID = uuid.UUID("00000000-0000-4000-8000-0000000f7a01")
DIGEST = "d" * 64
SOURCE_DIGEST = "e" * 64
CONTENT_DIGEST = "f" * 64
TECHNIQUE = "T1059.001"
STATEMENT = "Hunt technique T1059.001 in windows_sysmon: PowerShell execution."
EVIDENCE_SENTENCE = (
    "The loader executes PowerShell commands via technique T1059.001 on Windows hosts."
)
REPORT_BODY = (
    "SYNTHETIC_REPORT_BODY_ The actor exploited a public-facing gateway. "
    f"{EVIDENCE_SENTENCE} Command and control traffic reached 203.0.113.7 and "
    "bad.example.org with ivan@example.com."
)
BUDGET = BudgetLimits(
    maxTokens=2000, maxCost=1.0, maxToolCalls=2, maxDurationSeconds=60
)


def _identity(
    user_id: uuid.UUID,
    roles: Sequence[str],
    customers: Sequence[uuid.UUID] = (CUSTOMER_A,),
) -> Identity:
    return Identity(
        user_id=user_id,
        email=f"m10-06-{user_id.hex[-8:]}@test.local",
        display_name="M10-06 synthetic reviewer",
        roles=tuple(roles),
        customer_ids=tuple(customers),
    )


def _card(**overrides: Any) -> HuntHypothesisCard:
    values: dict[str, Any] = {
        "id": HYPOTHESIS_ID,
        "customerId": CUSTOMER_A,
        "reportId": REPORT_ID,
        "reportDigest": DIGEST,
        "techniqueId": TECHNIQUE,
        "logSourceType": "windows_sysmon",
        "statement": STATEMENT,
        "evidence": [
            HuntEvidenceQuote(
                quote=EVIDENCE_SENTENCE,
                reportRevisionId=REVISION_ID,
                reportDigest=DIGEST,
                verified=True,
            )
        ],
        "admiralty": HuntAdmiralty(
            sourceReliability="B", informationCredibility="3", confidence="LOW"
        ),
        "aqlDraft": HuntAqlDraft(
            query="SELECT * FROM events WHERE technique = 'T1059.001'",
            mapping=[],
            staticCheck="FAIL",
            note="Draft for analyst review only; no query was executed.",
        ),
        "status": "PROPOSED",
        "note": None,
        "linkedCustomerId": None,
        "linkedAsset": None,
        "contentDigest": CONTENT_DIGEST,
        "createdAt": datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
    }
    values.update(overrides)
    return HuntHypothesisCard(**values)


def _request(**overrides: Any) -> HuntDecisionRequest:
    values: dict[str, Any] = {
        "expectedRevisionId": uuid.UUID("00000000-0000-4000-8000-0000000f9a01"),
        "decision": "ACCEPT",
        "note": "Confirmed against the QRadar inventory.",
        "linkedCustomerId": CUSTOMER_A,
        "linkedAsset": {"name": "dc-01", "scope": "corp.example"},
    }
    values.update(overrides)
    return HuntDecisionRequest(**values)


class _Registry:
    def organization_alias(self, customer_id: uuid.UUID) -> str:
        assert customer_id == CUSTOMER_A
        return "Client A"

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]:
        return ("CommandLine", "Image", "ParentImage")

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]:
        return ("windows_sysmon", "zeek_dns")


def _report() -> HuntReportRevision:
    return HuntReportRevision(
        report_id=REPORT_ID,
        report_revision_id=REVISION_ID,
        revision_no=1,
        report_digest=DIGEST,
        title="Synthetic APT report",
        body=REPORT_BODY,
        affected_platforms=("windows",),
        applicability="exhaustive",
        sectors=("aviation",),
        geography=("Kazakhstan",),
    )


def _gate() -> RelevanceGateOut:
    return RelevanceGateOut(
        customerId=CUSTOMER_A,
        outcome="MATCH",
        factors=[],
        ruleVersion="relevance-v1",
        decision="GENERATE",
    )


def _structure() -> HuntLogStructureOut:
    return HuntLogStructureOut(
        uploadId=UPLOAD_ID,
        threadId=THREAD_ID,
        customerId=CUSTOMER_A,
        logSourceType="windows_sysmon",
        sourceCategory="windows-sysmon",
        product="windows_sysmon",
        detectedFormat="kv",
        eventNames=["Process Create"],
        fields=[
            HuntFieldOut(name="CommandLine", type="keyword", examples=["***"], pii=False),
            HuntFieldOut(name="Image", type="keyword", examples=["***"], pii=False),
        ],
        sourceDigest=SOURCE_DIGEST,
        redactionConfirmed=True,
        status="ACCEPTED",
    )


def _spy(text: str = "Synthetic hunt hypothesis paragraph.") -> LLMSpy:
    return LLMSpy(
        response={
            "text": text,
            "usage": {"prompt_tokens": 10, "completion_tokens": 6},
        }
    )


def _cloud_model(spy: LLMSpy) -> CloudModelAdapter:
    return CloudModelAdapter(
        config=CloudModelProviderConfig(
            alias="openai",
            modelRef="neutral-cloud-hypothesis",
            apiKeyRef="vault://synthetic/m10-06/provider-key",
            endpointRef="https://provider.invalid/v1/hypothesis",
            allowedHosts=("provider.invalid",),
            enabled=True,
            egressEnabled=True,
            maxAttempts=1,
            timeoutMs=5000,
            ratePerMinute=10,
            maxConcurrency=1,
        ),
        transport=spy,
        secret_resolver=spy,
        audit_sink=InMemoryAuditSink(),
        api_key_ref="vault://synthetic/m10-06/analyst-key",
        env={},
        sleeper=lambda seconds: None,
    )


def _store_with_card(**overrides: Any) -> tuple[InMemoryHuntReviewStore, uuid.UUID]:
    store = InMemoryHuntReviewStore()
    revision = uuid.UUID("00000000-0000-4000-8000-0000000f9a01")
    store.add(
        _card(**overrides),
        revision_id=revision,
        author_id=AUTHOR_A,
    )
    return store, revision


def _decide(
    store: InMemoryHuntReviewStore,
    revision: uuid.UUID,
    *,
    reviewer: Identity | None = None,
    **request_overrides: Any,
) -> Any:
    return decide_hunt_hypothesis(
        reviewer or _identity(REVIEWER_A, ("REVIEWER",)),
        customer_id=CUSTOMER_A,
        hypothesis_id=HYPOTHESIS_ID,
        request=_request(expectedRevisionId=revision, **request_overrides),
        store=store,
        sector="aviation",
        clock=lambda: datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
    )


# --- pure: human gate, self-review, CAS, audit, feedback, few-shot ---------


def test_author_cannot_review_own_hypothesis_and_denial_is_audited() -> None:
    store, revision = _store_with_card()
    author = _identity(AUTHOR_A, ("REVIEWER",))
    with pytest.raises(ForbiddenError):
        _decide(store, revision, reviewer=author)
    assert store.feedback == []
    assert [row["action"] for row in store.audit] == [ACTION_REVIEW_DENIED]
    assert store.rows[(CUSTOMER_A, HYPOTHESIS_ID)].card.status == "PROPOSED"
    assert store.rows[(CUSTOMER_A, HYPOTHESIS_ID)].revision_id == revision


def test_unknown_author_fails_closed() -> None:
    store = InMemoryHuntReviewStore()
    revision = uuid.uuid4()
    store.add(_card(), revision_id=revision, author_id=None)
    with pytest.raises(ForbiddenError):
        _decide(store, revision)
    assert store.feedback == []


def test_reviewer_role_is_required() -> None:
    store, revision = _store_with_card()
    analyst = _identity(REVIEWER_A, ("ANALYST",))
    with pytest.raises(ForbiddenError):
        _decide(store, revision, reviewer=analyst)
    assert store.feedback == []
    assert store.audit == []


def test_stale_expected_revision_is_a_conflict() -> None:
    store, revision = _store_with_card()
    stale = uuid.uuid4()
    with pytest.raises(ConflictError):
        _decide(store, stale)
    assert store.feedback == []
    assert store.audit == []
    assert store.rows[(CUSTOMER_A, HYPOTHESIS_ID)].revision_id == revision


def test_accept_records_note_linkage_feedback_and_audit() -> None:
    store, revision = _store_with_card()
    out = _decide(store, revision)
    assert out.status == "ACCEPTED"
    assert out.decision == "ACCEPT"
    assert out.card.status == "ACCEPTED"
    assert out.card.note == "Confirmed against the QRadar inventory."
    assert out.card.linkedCustomerId == CUSTOMER_A
    assert out.card.linkedAsset is not None
    assert out.card.linkedAsset.name == "dc-01"
    assert out.card.linkedAsset.scope == "corp.example"
    assert out.revisionId != revision
    assert out.feedbackId == store.feedback[0].id
    assert store.feedback[0].kind == "ACCEPT"
    assert store.feedback[0].sector == "aviation"
    assert store.feedback[0].technique_id == TECHNIQUE
    assert store.feedback[0].accepted_statement == STATEMENT
    assert store.feedback[0].reviewer_id == REVIEWER_A
    audit = store.audit[-1]
    assert audit["id"] == out.auditId
    assert audit["action"] == ACTION_ACCEPTED
    assert audit["object_type"] == HUNT_REVIEW_OBJECT_TYPE
    assert audit["object_id"] == HYPOTHESIS_ID
    assert audit["actor_id"] == REVIEWER_A
    payload = audit["payload"]
    assert payload["decision"] == "ACCEPT"
    assert payload["note"] == "Confirmed against the QRadar inventory."
    assert payload["linkedCustomerId"] == str(CUSTOMER_A)
    assert payload["linkedAsset"] == {"name": "dc-01", "scope": "corp.example"}
    assert payload["feedbackId"] == str(out.feedbackId)
    assert payload["expectedRevisionId"] == str(revision)
    assert out.fewShotExample == FewShotExample(
        sector="aviation", techniqueId=TECHNIQUE, statement=STATEMENT
    )


def test_reject_records_feedback_without_accepted_statement_or_few_shot() -> None:
    store, revision = _store_with_card()
    out = _decide(
        store,
        revision,
        decision="REJECT",
        note="Out of scope for this client.",
        linkedCustomerId=None,
        linkedAsset=None,
    )
    assert out.status == "REJECTED"
    assert out.card.status == "REJECTED"
    assert out.fewShotExample is None
    assert store.feedback[0].kind == "REJECT"
    assert store.feedback[0].accepted_statement is None
    assert store.audit[-1]["action"] == ACTION_REJECTED
    assert store.audit[-1]["payload"]["decision"] == "REJECT"


def test_decided_hypothesis_cannot_be_reviewed_again() -> None:
    store, revision = _store_with_card()
    out = _decide(store, revision)
    with pytest.raises(ConflictError):
        _decide(store, out.revisionId, decision="REJECT")
    assert len(store.feedback) == 1


def test_queue_lists_only_proposed_and_in_review() -> None:
    store = InMemoryHuntReviewStore()
    for status in ("PROPOSED", "IN_REVIEW", "ACCEPTED", "REJECTED"):
        card = _card(
            id=uuid.uuid5(uuid.NAMESPACE_URL, f"m10-06-{status}"),
            status=status,
        )
        store.add(card, revision_id=uuid.uuid4(), author_id=AUTHOR_A)
    queue = queue_hypotheses(
        _identity(REVIEWER_A, ("REVIEWER",)), customer_id=CUSTOMER_A, store=store
    )
    assert {card.status for card in queue} == {"PROPOSED", "IN_REVIEW"}
    assert len(queue) == 2


def test_foreign_customer_and_linked_customer_are_refused() -> None:
    store, revision = _store_with_card()
    foreign = _identity(REVIEWER_A, ("REVIEWER",), (CUSTOMER_B,))
    with pytest.raises(NotFoundError):
        _decide(store, revision, reviewer=foreign)
    with pytest.raises(NotFoundError):
        get_hunt_hypothesis(
            foreign,
            customer_id=CUSTOMER_A,
            hypothesis_id=HYPOTHESIS_ID,
            store=store,
        )
    with pytest.raises(NotFoundError):
        _decide(store, revision, linkedCustomerId=CUSTOMER_B)


def test_secret_material_or_vault_ref_is_never_written_to_audit() -> None:
    store, revision = _store_with_card()
    for bad_note in (
        "key at vault://synthetic/m10-06/analyst-key",
        "use sk-m10CANARY0123456789abcdef directly",
        "api_key=supersecretvalue",
    ):
        with pytest.raises(ValidationError):
            _decide(store, revision, note=bad_note)
    assert store.feedback == []
    assert store.audit == []
    out = _decide(store, revision)
    serialized = repr(store.audit[-1])
    assert "vault://" not in serialized
    assert "sk-" not in serialized
    assert out.auditId == store.audit[-1]["id"]


def test_decision_request_is_strict_and_cannot_override_reviewer() -> None:
    with pytest.raises(PydanticValidationError):
        HuntDecisionRequest(
            expectedRevisionId=uuid.uuid4(),
            decision="ACCEPT",
            reviewerId=REVIEWER_A,  # type: ignore[call-arg]
        )
    with pytest.raises(PydanticValidationError):
        HuntDecisionRequest(
            expectedRevisionId=uuid.uuid4(),
            decision="MAYBE",  # type: ignore[arg-type]
        )


def test_accepted_few_shot_applies_to_next_generation_of_same_sector_and_technique() -> None:
    store, revision = _store_with_card()
    out = _decide(store, revision)
    assert out.fewShotExample is not None

    feedback = InMemoryFewShotFeedback()
    feedback.add(out.fewShotExample)
    examples = feedback.examples_for(
        customer_id=CUSTOMER_A, sector="aviation", technique_id=TECHNIQUE
    )
    assert examples == (out.fewShotExample,)
    assert feedback.examples_for(
        customer_id=CUSTOMER_A, sector="finance", technique_id=TECHNIQUE
    ) == ()
    assert feedback.examples_for(
        customer_id=CUSTOMER_A, sector="aviation", technique_id="T1566"
    ) == ()

    spy = _spy()
    with socket_guard():
        next_card = generate_hunt_card(
            _report(),
            customer_id=CUSTOMER_A,
            gate=_gate(),
            log_structure=_structure(),
            registry=_Registry(),
            model=_cloud_model(spy),
            sector="aviation",
            few_shot=as_generator_examples(examples),
            clock=lambda: datetime(2026, 12, 17, 9, 5, tzinfo=UTC),
        )
    assert f"Precedent: {STATEMENT}" in next_card.statement
    assert set(spy.captured[0].body) == set(CLOUD_REQUEST_KEYS)
    assert STATEMENT not in spy.sent_text()
    assert detect_forbidden(spy.sent_text()) == {}

    # A different sector never inherits the precedent for the same technique.
    other = generate_hunt_card(
        _report(),
        customer_id=CUSTOMER_A,
        gate=_gate(),
        log_structure=_structure(),
        registry=_Registry(),
        model=_cloud_model(_spy()),
        sector="finance",
        few_shot=as_generator_examples(
            feedback.examples_for(
                customer_id=CUSTOMER_A, sector="finance", technique_id=TECHNIQUE
            )
        ),
    )
    assert "Precedent:" not in other.statement

    # The module contract converts cleanly to the existing generator dataclass.
    converted = as_generator_examples((out.fewShotExample,))
    assert converted == (
        GeneratorFewShotExample(
            sector="aviation", technique_id=TECHNIQUE, statement=STATEMENT
        ),
    )


def test_few_shot_builder_bounds_and_normalizes_statement() -> None:
    example = build_few_shot_example(
        sector=" aviation ", technique_id=TECHNIQUE, statement="  line one \n line two  "
    )
    assert example == FewShotExample(
        sector="aviation", techniqueId=TECHNIQUE, statement="line one line two"
    )
    assert build_few_shot_example(sector="aviation", technique_id=TECHNIQUE, statement="  ") is None
    with pytest.raises(PydanticValidationError):
        FewShotExample(sector="aviation", techniqueId="not-a-technique", statement="x")
    with pytest.raises(PydanticValidationError):
        FewShotExample(
            sector="aviation", techniqueId=TECHNIQUE, statement="x", extra=1  # type: ignore[call-arg]
        )


def test_routes_are_published_additively_and_never_use_from_feed() -> None:
    from app.interfaces.analyst_api.hunt_routes import router as hunt_router
    from app.interfaces.analyst_api.router import router as analyst_router

    def _collect(routes: Any) -> set[str]:
        found: set[str] = set()
        for route in routes:
            path = getattr(route, "path", None)
            if isinstance(path, str):
                found.add(path)
            original = getattr(route, "original_router", None)
            if original is not None:
                found |= _collect(original.routes)
        return found

    app = create_app(build_settings())
    contract = app.openapi()
    prefix = "/api/analyst/v1"
    assert {
        f"{prefix}/customers/{{customer_id}}/hunting/hypotheses/queue",
        f"{prefix}/customers/{{customer_id}}/hunting/hypotheses/{{hypothesis_id}}",
        f"{prefix}/customers/{{customer_id}}/hunting/hypotheses/"
        "{hypothesis_id}/decisions",
    } <= set(contract["paths"])
    assert all(route.include_in_schema is not False for route in hunt_router.routes)
    assert {route.path for route in hunt_router.routes} == {
        "/customers/{customer_id}/hunting/hypotheses/queue",
        "/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}",
        "/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}/decisions",
    }
    analyst_paths = _collect(analyst_router.routes)
    assert "/customers/{customer_id}/hunting/hypotheses/queue" in analyst_paths
    assert (
        "/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}/decisions"
        in analyst_paths
    )
    import ast

    def _code_strings(source: str) -> list[str]:
        tree = ast.parse(source)
        docstrings: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ) and node.body:
                first = node.body[0]
                if (
                    isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)
                ):
                    docstrings.add(id(first.value))
        return [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ]

    hunt_routes = (
        BACKEND_DIR / "app" / "interfaces" / "analyst_api" / "hunt_routes.py"
    ).read_text(encoding="utf-8")
    review_source = (
        BACKEND_DIR / "app" / "modules" / "hunting" / "review_service.py"
    ).read_text(encoding="utf-8")
    assert not any("from-feed" in value for value in _code_strings(hunt_routes))
    assert not any("from-feed" in value for value in _code_strings(review_source))
    assert "HypothesisBridge" not in review_source
    assert "generate_hunt_card" not in review_source


# --- database: real 0044 definer functions, CAS, audit, few-shot ------------

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

HUNT_TABLES = (
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypothesis_feedback",
)
CUSTOMERS = (CUSTOMER_A, CUSTOMER_B)
USERS = (AUTHOR_A, USER_B, REVIEWER_A)


def _disable_triggers(connection: Any, tables: tuple[str, ...]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))


def _enable_triggers(connection: Any, tables: tuple[str, ...]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _purge(engine: Engine) -> None:
    with engine.begin() as connection:
        _disable_triggers(connection, HUNT_TABLES)
        _disable_triggers(connection, ("governance.audit_events",))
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
        connection.execute(
            text(
                "DELETE FROM governance.audit_events "
                "WHERE object_id IN (:a, :b, :c) OR customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B, "c": HYPOTHESIS_ID},
        )
        _enable_triggers(connection, HUNT_TABLES)
        _enable_triggers(connection, ("governance.audit_events",))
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
            text("DELETE FROM identity.users WHERE id IN (:a, :b, :c)"),
            {"a": AUTHOR_A, "b": USER_B, "c": REVIEWER_A},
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
                "(:a, 'M10-06 org A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['windows'], 'qradar'), "
                "(:b, 'M10-06 org B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['windows'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                "VALUES (:a, 'm10-06-author@example.test', 'M10-06 author', true), "
                "(:b, 'm10-06-b@example.test', 'M10-06 analyst B', true), "
                "(:c, 'm10-06-reviewer@example.test', 'M10-06 reviewer', true)"
            ),
            {"a": AUTHOR_A, "b": USER_B, "c": REVIEWER_A},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) "
                "VALUES (:r, 'feed:m10-06-synthetic-report')"
            ),
            {"r": REPORT_ID},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:rev, :report, 1, 'M10-06 report', :body, ARRAY['windows'], "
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


def _insert_card(session: Session, *, hypothesis_id: uuid.UUID = HYPOTHESIS_ID) -> uuid.UUID:
    session.execute(
        text(
            "SELECT hunting.insert_hunt_hypothesis("
            "CAST(:id AS uuid), CAST(:customer AS uuid), CAST(:report AS uuid), "
            ":report_digest, :technique, :log_source, :statement, "
            "CAST(:admiralty AS jsonb), CAST(:aql AS jsonb), :content_digest)"
        ),
        {
            "id": hypothesis_id,
            "customer": CUSTOMER_A,
            "report": REPORT_ID,
            "report_digest": DIGEST,
            "technique": TECHNIQUE,
            "log_source": "windows_sysmon",
            "statement": STATEMENT,
            "admiralty": (
                '{"sourceReliability":"B","informationCredibility":"3",'
                '"confidence":"LOW"}'
            ),
            "aql": (
                '{"query":"SELECT * FROM events","mapping":[],'
                '"staticCheck":"FAIL","note":"draft"}'
            ),
            "content_digest": CONTENT_DIGEST,
        },
    )
    session.execute(
        text(
            "SELECT hunting.insert_hunt_hypothesis_evidence("
            "CAST(:id AS uuid), CAST(:customer AS uuid), CAST(:hypothesis AS uuid), "
            ":quote, CAST(:revision AS uuid), 0, true)"
        ),
        {
            "id": uuid.uuid4(),
            "customer": CUSTOMER_A,
            "hypothesis": hypothesis_id,
            "quote": EVIDENCE_SENTENCE,
            "revision": REVISION_ID,
        },
    )
    return hypothesis_id


def _revision_id(session: Session, hypothesis_id: uuid.UUID = HYPOTHESIS_ID) -> uuid.UUID:
    value = session.execute(
        text(
            "SELECT revision_id FROM hunting.authorized_hunt_hypothesis("
            "CAST(:hypothesis AS uuid), CAST(:ids AS uuid[]))"
        ),
        {"hypothesis": hypothesis_id, "ids": [str(CUSTOMER_A)]},
    ).scalar_one()
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


@db
def test_db_accept_persists_card_feedback_audit_and_few_shot(
    dbs: tuple[Engine, Engine],
) -> None:
    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    try:
        session = _runtime_session(runtime, CUSTOMER_A, AUTHOR_A)
        try:
            _insert_card(session)
            record_hypothesis_author(
                session, customer_id=CUSTOMER_A, hypothesis_id=HYPOTHESIS_ID, author_id=AUTHOR_A
            )
            session.commit()
        finally:
            session.close()

        session = _runtime_session(runtime, CUSTOMER_A, REVIEWER_A)
        try:
            store = SqlHuntReviewStore(session)
            queue = queue_hypotheses(
                _identity(REVIEWER_A, ("REVIEWER",)), customer_id=CUSTOMER_A, store=store
            )
            assert [card.id for card in queue] == [HYPOTHESIS_ID]
            assert queue[0].status == "PROPOSED"
            revision = _revision_id(session)
            out = decide_hunt_hypothesis(
                _identity(REVIEWER_A, ("REVIEWER",)),
                customer_id=CUSTOMER_A,
                hypothesis_id=HYPOTHESIS_ID,
                request=_request(expectedRevisionId=revision),
                store=store,
                sector=store.customer_sector(CUSTOMER_A),
            )
            session.commit()
        finally:
            session.close()

        assert out.status == "ACCEPTED"
        assert out.card.status == "ACCEPTED"
        assert out.card.note == "Confirmed against the QRadar inventory."
        assert out.card.linkedCustomerId == CUSTOMER_A
        assert out.card.linkedAsset is not None
        assert out.card.linkedAsset.name == "dc-01"
        assert out.fewShotExample == FewShotExample(
            sector="aviation", techniqueId=TECHNIQUE, statement=STATEMENT
        )

        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c AND status = 'ACCEPTED'",
                c=CUSTOMER_A,
            )
            == 1
        )
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                "WHERE customer_id = :c AND hypothesis_id = :h AND kind = 'ACCEPT' "
                "AND sector = 'aviation' AND technique_id = :t "
                "AND accepted_statement = :s AND reviewer_id = :r",
                c=CUSTOMER_A,
                h=HYPOTHESIS_ID,
                t=TECHNIQUE,
                s=STATEMENT,
                r=REVIEWER_A,
            )
            == 1
        )
        with migrator.connect() as connection:
            payload = connection.execute(
                text(
                    "SELECT payload::text FROM governance.audit_events "
                    "WHERE id = CAST(:id AS uuid)"
                ),
                {"id": out.auditId},
            ).scalar_one()
        assert "Confirmed against the QRadar inventory." in payload
        assert "dc-01" in payload
        assert "vault://" not in payload
        assert "sk-" not in payload

        # Queue is empty after the decision; decision cannot be replayed.
        session = _runtime_session(runtime, CUSTOMER_A, REVIEWER_A)
        try:
            store = SqlHuntReviewStore(session)
            assert queue_hypotheses(
                _identity(REVIEWER_A, ("REVIEWER",)), customer_id=CUSTOMER_A, store=store
            ) == []
            with pytest.raises(ConflictError):
                decide_hunt_hypothesis(
                    _identity(REVIEWER_A, ("REVIEWER",)),
                    customer_id=CUSTOMER_A,
                    hypothesis_id=HYPOTHESIS_ID,
                    request=_request(expectedRevisionId=revision),
                    store=store,
                    sector="aviation",
                )
            session.rollback()
        finally:
            session.close()

        # Accepted feedback reads back through the 0044 definer projection and
        # feeds the next in-contour generation for the same (sector, technique).
        session = _runtime_session(runtime, CUSTOMER_A, REVIEWER_A)
        try:
            few_shot = SqlFewShotFeedback(session)
            examples = few_shot.examples_for(
                customer_id=CUSTOMER_A, sector="aviation", technique_id=TECHNIQUE
            )
            assert examples == (
                FewShotExample(sector="aviation", techniqueId=TECHNIQUE, statement=STATEMENT),
            )
            assert few_shot.examples_for(
                customer_id=CUSTOMER_A, sector="aviation", technique_id="T1566"
            ) == ()
            assert few_shot.examples_for(
                customer_id=CUSTOMER_A, sector="finance", technique_id=TECHNIQUE
            ) == ()
            spy = _spy()
            with socket_guard():
                card = generate_hunt_card(
                    _report(),
                    customer_id=CUSTOMER_A,
                    gate=_gate(),
                    log_structure=_structure(),
                    registry=_Registry(),
                    model=_cloud_model(spy),
                    sector="aviation",
                    few_shot=as_generator_examples(examples),
                )
            assert f"Precedent: {STATEMENT}" in card.statement
            assert set(spy.captured[0].body) == set(CLOUD_REQUEST_KEYS)
            assert STATEMENT not in spy.sent_text()
            assert detect_forbidden(spy.sent_text()) == {}

            # The same reader plugs into the in-contour usecase as a few-shot port.
            spy_reader = _spy()
            usecase_card = generate_hunt_card_for_report_for_test(
                session,
                _identity(AUTHOR_A, ("ANALYST",)),
                model=_cloud_model(spy_reader),
                few_shot_reader=few_shot.as_generator_reader(),
            )
            assert f"Precedent: {STATEMENT}" in usecase_card.statement
            assert set(spy_reader.captured[0].body) == set(CLOUD_REQUEST_KEYS)
        finally:
            session.close()
    finally:
        _purge(migrator)


def generate_hunt_card_for_report_for_test(
    session: Session,
    identity: Identity,
    *,
    model: CloudModelAdapter,
    few_shot_reader: Any,
) -> HuntHypothesisCard:
    from app.modules.agents.hypothesis_bridge import (
        InMemoryHuntCardStore,
        generate_hunt_card_for_report,
    )

    return generate_hunt_card_for_report(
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
        store=InMemoryHuntCardStore(),
        few_shot_reader=few_shot_reader,
    )


@db
def test_db_self_review_is_forbidden_and_denial_is_audited(
    dbs: tuple[Engine, Engine],
) -> None:
    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    try:
        session = _runtime_session(runtime, CUSTOMER_A, AUTHOR_A)
        try:
            _insert_card(session)
            record_hypothesis_author(
                session, customer_id=CUSTOMER_A, hypothesis_id=HYPOTHESIS_ID, author_id=AUTHOR_A
            )
            session.commit()
        finally:
            session.close()
        session = _runtime_session(runtime, CUSTOMER_A, AUTHOR_A)
        try:
            revision = _revision_id(session)
        finally:
            session.close()

        author = _identity(AUTHOR_A, ("REVIEWER",))
        session = _runtime_session(runtime, CUSTOMER_A, AUTHOR_A)
        try:
            store = SqlHuntReviewStore(session)
            with pytest.raises(ForbiddenError):
                decide_hunt_hypothesis(
                    author,
                    customer_id=CUSTOMER_A,
                    hypothesis_id=HYPOTHESIS_ID,
                    request=_request(expectedRevisionId=revision),
                    store=store,
                    sector="aviation",
                )
            session.rollback()
        finally:
            session.close()

        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c AND status = 'PROPOSED'",
                c=CUSTOMER_A,
            )
            == 1
        )
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                "WHERE customer_id = :c",
                c=CUSTOMER_A,
            )
            == 0
        )
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM governance.audit_events "
                "WHERE customer_id = :c AND object_id = :h "
                "AND action = :action",
                c=CUSTOMER_A,
                h=HYPOTHESIS_ID,
                action=ACTION_REVIEW_DENIED,
            )
            == 1
        )
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM governance.audit_events "
                "WHERE customer_id = :c AND object_id = :h "
                "AND action IN (:a, :b)",
                c=CUSTOMER_A,
                h=HYPOTHESIS_ID,
                a=ACTION_ACCEPTED,
                b=ACTION_REJECTED,
            )
            == 0
        )
    finally:
        _purge(migrator)


@db
def test_db_stale_revision_and_foreign_reviewer_are_refused(
    dbs: tuple[Engine, Engine],
) -> None:
    migrator, runtime = dbs
    _purge(migrator)
    _seed(migrator)
    try:
        session = _runtime_session(runtime, CUSTOMER_A, AUTHOR_A)
        try:
            _insert_card(session)
            record_hypothesis_author(
                session, customer_id=CUSTOMER_A, hypothesis_id=HYPOTHESIS_ID, author_id=AUTHOR_A
            )
            session.commit()
        finally:
            session.close()
        session = _runtime_session(runtime, CUSTOMER_A, AUTHOR_A)
        try:
            revision = _revision_id(session)
        finally:
            session.close()

        reviewer = _identity(REVIEWER_A, ("REVIEWER",))
        session = _runtime_session(runtime, CUSTOMER_A, REVIEWER_A)
        try:
            store = SqlHuntReviewStore(session)
            with pytest.raises(ConflictError):
                decide_hunt_hypothesis(
                    reviewer,
                    customer_id=CUSTOMER_A,
                    hypothesis_id=HYPOTHESIS_ID,
                    request=_request(expectedRevisionId=uuid.uuid4()),
                    store=store,
                    sector="aviation",
                )
            session.rollback()
        finally:
            session.close()
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                "WHERE customer_id = :c",
                c=CUSTOMER_A,
            )
            == 0
        )

        foreign = _identity(USER_B, ("REVIEWER",), (CUSTOMER_B,))
        session = _runtime_session(runtime, CUSTOMER_B, USER_B)
        try:
            store = SqlHuntReviewStore(session)
            with pytest.raises(NotFoundError):
                decide_hunt_hypothesis(
                    foreign,
                    customer_id=CUSTOMER_A,
                    hypothesis_id=HYPOTHESIS_ID,
                    request=_request(expectedRevisionId=revision),
                    store=store,
                    sector="aviation",
                )
            session.rollback()
        finally:
            session.close()

        # Reviewer with a stale token after a valid decision is a conflict.
        session = _runtime_session(runtime, CUSTOMER_A, REVIEWER_A)
        try:
            store = SqlHuntReviewStore(session)
            out = decide_hunt_hypothesis(
                reviewer,
                customer_id=CUSTOMER_A,
                hypothesis_id=HYPOTHESIS_ID,
                request=_request(expectedRevisionId=revision),
                store=store,
                sector="aviation",
            )
            session.commit()
        finally:
            session.close()
        assert out.status == "ACCEPTED"
        session = _runtime_session(runtime, CUSTOMER_A, REVIEWER_A)
        try:
            store = SqlHuntReviewStore(session)
            with pytest.raises(ConflictError):
                decide_hunt_hypothesis(
                    reviewer,
                    customer_id=CUSTOMER_A,
                    hypothesis_id=HYPOTHESIS_ID,
                    request=_request(expectedRevisionId=revision, decision="REJECT"),
                    store=store,
                    sector="aviation",
                )
            session.rollback()
        finally:
            session.close()
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                "WHERE customer_id = :c AND hypothesis_id = :h",
                c=CUSTOMER_A,
                h=HYPOTHESIS_ID,
            )
            == 1
        )
        assert (
            _count(
                migrator,
                "SELECT count(*) FROM governance.audit_events "
                "WHERE customer_id = :c AND object_id = :h AND action = :action",
                c=CUSTOMER_A,
                h=HYPOTHESIS_ID,
                action=ACTION_PROPOSED,
            )
            == 1
        )
    finally:
        _purge(migrator)
