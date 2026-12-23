"""End-to-end demo path from an authorized report to a reviewed card.

All data here is synthetic, never a real customer log or report.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudModelAdapter,
    CloudModelProviderConfig,
    InMemoryAuditSink,
)
from app.interfaces.analyst_api.cloud_deps import build_analyst_hypothesis_model
from app.main import create_app
from app.modules.agents.hypothesis_bridge import (
    ROLE_TOOLS,
    authorize_hunt_card_generation,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.hunting import generation_service
from app.modules.hunting.contracts import HuntAqlDraft, HuntHypothesisCard
from app.modules.hunting.generation_service import (
    HuntGenerateRequest,
    generate_hunt_hypothesis,
)
from app.modules.hunting.hunt_card_generator import (
    CardRefused,
    FewShotExample,
    HuntReportRevision,
    build_transpiled_aql_draft,
    generate_hunt_card,
)
from app.modules.hunting.log_onboarding import HuntFieldOut, HuntLogStructureOut
from app.modules.hunting.relevance_gate import RelevanceGateOut
from app.modules.intel.report_link import ReportQueryAttachment
from tests.conftest import build_settings
from tests.m8_llm_spy import LLMSpy, detect_forbidden, socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-0000000f0a01")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-0000000f0b01")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-0000000f1a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-0000000f2a01")
STEWARD_A = uuid.UUID("00000000-0000-4000-8000-0000000f3a01")
REVIEWER_B = uuid.UUID("00000000-0000-4000-8000-0000000f4b01")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-0000000f5a01")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-0000000f6a01")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-0000000f5a02")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-0000000f6a02")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-0000000f7a01")
MATCH_REV_A = uuid.UUID("00000000-0000-4000-8000-0000000f8a01")
MCP_SOURCE = uuid.UUID("00000000-0000-4000-8000-0000000f9a01")
FEED_SOURCE = uuid.UUID("00000000-0000-4000-8000-0000000f9a02")
FEED_ITEM = uuid.UUID("00000000-0000-4000-8000-0000000f9a03")
FEED_ITEM_B = uuid.UUID("00000000-0000-4000-8000-0000000f9a04")
DEF_A = uuid.UUID("00000000-0000-4000-8000-0000000fca01")
DEF_A_DISABLED = uuid.UUID("00000000-0000-4000-8000-0000000fca02")
DEF_A_UNTOGGLED = uuid.UUID("00000000-0000-4000-8000-0000000fca03")
DEF_A_UNAPPROVED = uuid.UUID("00000000-0000-4000-8000-0000000fca04")
DEF_A_WRONG_ROLE = uuid.UUID("00000000-0000-4000-8000-0000000fca05")
DEF_B = uuid.UUID("00000000-0000-4000-8000-0000000fcb01")
ANALYST_KEY_REF_A = (
    f"vault://cyberjab/customers/{CUSTOMER_A}/analysts/{ANALYST_A}/cloud-model-key"
)
STEWARD_KEY_REF_A = (
    f"vault://cyberjab/customers/{CUSTOMER_A}/analysts/{STEWARD_A}/cloud-model-key"
)

TECHNIQUE = "T1059.001"
LOG_SOURCE_TYPE = "Windows Sysmon"
QUOTE_A = (
    "The loader executes PowerShell commands via technique T1059.001 on Windows hosts."
)
QUOTE_B = (
    "A second intrusion used encoded PowerShell under technique T1059.001 on Windows."
)
REPORT_BODY_A = (
    "SYNTHETIC_TEST_REPORT_A The actor used a public-facing gateway. "
    f"{QUOTE_A} Command and control used an internal relay only."
)
REPORT_BODY_B = (
    "SYNTHETIC_TEST_REPORT_B A separate cluster targeted the same sector. "
    f"{QUOTE_B} No other technique identifier appears here."
)
SIGMA_RULE = (
    "title: PowerShell process creation\n"
    "detection:\n"
    "  selection:\n"
    "    CommandLine|contains: powershell\n"
    "    Image|endswith: svchost\n"
    "  condition: selection\n"
)
SPLUNK_QUERY = 'index=main CommandLine="*powershell*"'
RAW_LOG = (
    'eventName="Process Creation" CommandLine="powershell -enc AAAA" '
    'Image="svchost.exe" Username="demo.canary.one" host="srv-01"\n'
    "\n"
    'eventName="Process Creation" CommandLine="cmd.exe /c whoami" '
    'Image="cmd.exe" Username="demo.canary.two" host="srv-02"\n'
)
BUDGET = BudgetLimits(
    maxTokens=2000, maxCost=1.0, maxToolCalls=2, maxDurationSeconds=60
)
DIGEST_A = hashlib.sha256(REPORT_BODY_A.encode("utf-8")).hexdigest()
DIGEST_B = hashlib.sha256(REPORT_BODY_B.encode("utf-8")).hexdigest()

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


class _Registry:
    def organization_alias(self, customer_id: uuid.UUID) -> str:
        assert customer_id == CUSTOMER_A
        return "Demo Client"

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]:
        del customer_id
        return ("CommandLine", "Image", "Username")

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]:
        del customer_id
        return ("windows_sysmon",)


def _structure() -> HuntLogStructureOut:
    return HuntLogStructureOut(
        uploadId=uuid.UUID("00000000-0000-4000-8000-0000000fa001"),
        threadId=uuid.UUID("00000000-0000-4000-8000-0000000fa002"),
        customerId=CUSTOMER_A,
        logSourceType=LOG_SOURCE_TYPE,
        sourceCategory="windows-sysmon",
        product=LOG_SOURCE_TYPE,
        detectedFormat="key_value",
        eventNames=["event-1"],
        fields=[
            HuntFieldOut(name="EventName", type="keyword", examples=["***"], pii=False),
            HuntFieldOut(name="CommandLine", type="keyword", examples=["***"], pii=False),
            HuntFieldOut(name="Image", type="keyword", examples=["***"], pii=False),
            HuntFieldOut(name="Username", type="keyword", examples=["***"], pii=True),
            HuntFieldOut(name="host", type="keyword", examples=["***"], pii=False),
        ],
        sourceDigest="c" * 64,
        redactionConfirmed=True,
        status="ACCEPTED",
    )


def _report(body: str = REPORT_BODY_A, digest: str = DIGEST_A) -> HuntReportRevision:
    return HuntReportRevision(
        report_id=REPORT_A,
        report_revision_id=REVISION_A,
        revision_no=1,
        report_digest=digest,
        title="Synthetic M10-08 demo report",
        body=body,
        affected_platforms=("windows",),
        applicability="exhaustive",
        sectors=("aviation",),
        geography=("Kazakhstan",),
    )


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


def _config() -> CloudModelProviderConfig:
    return CloudModelProviderConfig(
        alias="openai",
        modelRef="neutral-cloud-hypothesis",
        apiKeyRef="vault://synthetic/m10-08/provider-key",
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
        api_key_ref="vault://synthetic/m10-08/analyst-key",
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


class _RefSpy(LLMSpy):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.refs: list[str] = []

    def resolve(self, ref: str) -> str:
        self.refs.append(ref)
        return super().resolve(ref)


class _SlowSpy(_RefSpy):
    """Widens the race window so two unlocked callers both reach the provider."""

    def __init__(self, *args: Any, delay: float = 0.4, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._delay = delay
        self._attempt_lock = threading.Lock()

    def post_json(self, **kwargs: Any) -> Any:
        time.sleep(self._delay)
        with self._attempt_lock:
            return super().post_json(**kwargs)


def test_attached_sigma_transpiles_to_passing_aql_with_mapping() -> None:
    attachments = ReportQueryAttachment(sigma=(SIGMA_RULE,))
    draft = build_transpiled_aql_draft(
        log_structure=_structure(), attachments=attachments
    )
    assert isinstance(draft, HuntAqlDraft)
    assert draft.staticCheck == "PASS"
    mapping = {(row.sigmaField, row.qradarField, row.source) for row in draft.mapping}
    assert ("CommandLine", "CommandLine", "DETERMINISTIC") in mapping
    assert ("Image", "Image", "DETERMINISTIC") in mapping
    assert "LIKE" in draft.query
    assert "No query was executed" in draft.note


def test_selected_aql_is_the_first_passing_attachment() -> None:
    broken = (
        "title: broken\ndetection:\n  selection:\n"
        "    UnknownField|weird: x\n  condition: selection\n"
    )
    unattached = ReportQueryAttachment(sigma=(broken,), splunk=(SPLUNK_QUERY,))
    draft = build_transpiled_aql_draft(
        log_structure=_structure(), attachments=unattached
    )
    assert draft.staticCheck == "PASS"
    assert ("CommandLine", "CommandLine", "DETERMINISTIC") in {
        (row.sigmaField, row.qradarField, row.source) for row in draft.mapping
    }


def test_missing_attachments_yield_an_honest_failing_draft() -> None:
    for attachments in (None, ReportQueryAttachment()):
        draft = build_transpiled_aql_draft(
            log_structure=_structure(), attachments=attachments
        )
        assert draft.staticCheck == "FAIL"
        assert draft.mapping == []
        assert "No Sigma or Splunk query is attached" in draft.note
        assert "No query was executed" in draft.note


def test_generate_hunt_card_uses_transpiled_aql_and_keeps_four_field_egress() -> None:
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
            attachments=ReportQueryAttachment(sigma=(SIGMA_RULE,)),
            clock=lambda: datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
        )
    assert isinstance(card, HuntHypothesisCard)
    assert card.aqlDraft.staticCheck == "PASS"
    assert card.aqlDraft.mapping
    assert card.status == "PROPOSED"
    assert [quote.quote for quote in card.evidence] == [QUOTE_A]
    assert all(quote.verified is True for quote in card.evidence)
    assert card.admiralty.sourceReliability is None
    assert card.admiralty.informationCredibility is None
    assert card.admiralty.confidence == "LOW"
    assert spy.attempts == 1
    captured = spy.captured[0]
    assert set(captured.body) == set(CLOUD_REQUEST_KEYS)
    assert detect_forbidden(spy.sent_text()) == {}
    assert QUOTE_A not in spy.sent_text()
    assert "SYNTHETIC_TEST_REPORT" not in spy.sent_text()


def test_generate_request_is_strict_about_unknown_keys() -> None:
    request = HuntGenerateRequest(reportId=REPORT_A, agentDefinitionId=DEF_A)
    assert request.expectedReportDigest is None
    with pytest.raises(PydanticValidationError):
        HuntGenerateRequest.model_validate(
            {"reportId": str(REPORT_A), "sigma": SIGMA_RULE}
        )
    with pytest.raises(PydanticValidationError):
        HuntGenerateRequest.model_validate(
            {"reportId": str(REPORT_A), "agentDefinitionId": str(DEF_A), "techniqueId": "T123"}
        )
    with pytest.raises(PydanticValidationError):
        HuntGenerateRequest.model_validate({"reportId": str(REPORT_A)})

    spy = _spy()
    with pytest.raises(ValidationError):
        build_analyst_hypothesis_model(
            cast(
                Any,
                SimpleNamespace(
                    app=SimpleNamespace(
                        state=SimpleNamespace(
                            cloud_transport=spy, cloud_secret_resolver=spy
                        )
                    )
                ),
            ),
            _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_A,)),
            cast(Any, _BoomSession()),
            api_key_ref="https://provider.invalid/key",
            env={},
            transport=spy,
            secret_resolver=spy,
        )
    assert spy.attempts == 0
    assert spy.resolves == 0


class _BoomSession:
    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a denied caller must not reach the database")


def _identity(
    user_id: uuid.UUID, roles: Sequence[str], customers: Sequence[uuid.UUID]
) -> Identity:
    return Identity(
        user_id=user_id,
        email=f"m10-08-{user_id.hex[-8:]}@test.local",
        display_name="M10-08 synthetic user",
        roles=tuple(roles),
        customer_ids=tuple(customers),
    )


def test_generation_service_refuses_before_any_database_read() -> None:
    spy = _spy()
    model = _cloud_model(spy)
    request = HuntGenerateRequest(reportId=REPORT_A, agentDefinitionId=DEF_A)
    with pytest.raises(NotFoundError):
        generate_hunt_hypothesis(
            cast(Any, _BoomSession()),
            _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_B,)),
            customer_id=CUSTOMER_A,
            request=request,
            model=model,
        )
    with pytest.raises(ForbiddenError):
        generate_hunt_hypothesis(
            cast(Any, _BoomSession()),
            _identity(ANALYST_A, (), (CUSTOMER_A,)),
            customer_id=CUSTOMER_A,
            request=request,
            model=model,
        )
    with pytest.raises(ForbiddenError):
        generate_hunt_hypothesis(
            cast(Any, _BoomSession()),
            _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_A,)),
            customer_id=CUSTOMER_A,
            request=request,
            model=model,
            agent_role="log_parser",
        )
    with pytest.raises(ForbiddenError):
        generate_hunt_hypothesis(
            cast(Any, _BoomSession()),
            _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_A,)),
            customer_id=CUSTOMER_A,
            request=request,
            model=model,
            tool_allowlist=("read_feed_item",),
        )
    assert spy.attempts == 0
    assert "authorized_latest_report" in ROLE_TOOLS["hypothesis_generator"]
    authorize_hunt_card_generation(
        _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_A,)),
        CUSTOMER_A,
    )


def test_few_shot_and_missing_evidence_behaviour_are_unchanged() -> None:
    card = generate_hunt_card(
        _report(),
        customer_id=CUSTOMER_A,
        gate=_gate(),
        log_structure=_structure(),
        registry=_Registry(),
        model=_cloud_model(_spy()),
        sector="aviation",
        few_shot=[
            FewShotExample(
                sector="aviation",
                technique_id=TECHNIQUE,
                statement="Accepted precedent statement.",
            )
        ],
        attachments=ReportQueryAttachment(sigma=(SIGMA_RULE,)),
    )
    assert "Precedent: Accepted precedent statement." in card.statement


MUTABLE_TABLES = (
    "hunting.hunt_hypothesis_feedback",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypotheses",
    "governance.audit_events",
    "onboarding.field_suggestions",
    "onboarding.uploaded_files",
    "onboarding.chat_messages",
    "onboarding.chat_threads",
    "customers.revision_approvals",
    "m6.environment_declarations",
    "customers.field_catalog_entries",
    "customers.inventory_revisions",
    "customers.profile_revisions",
    "relevance.match_reasons",
    "relevance.match_revisions",
    "relevance.matches",
    "intel.feed_item_ratings",
    "intel.feed_items",
    "intel.feed_sources",
    "intel.mcp_sources",
)

IMMUTABLE_TABLES = (
    "intelligence.report_revisions",
    *MUTABLE_TABLES,
)


def _disable_triggers(connection: Any, tables: Sequence[str]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))


def _enable_triggers(connection: Any, tables: Sequence[str]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _purge(engine: Engine) -> None:
    with engine.begin() as connection:
        _disable_triggers(connection, IMMUTABLE_TABLES)
        connection.execute(
            text(
                "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for table in MUTABLE_TABLES:
            if table == "relevance.match_reasons":
                connection.execute(
                    text(
                        "DELETE FROM relevance.match_reasons WHERE match_revision_id IN "
                        "(SELECT id FROM relevance.match_revisions "
                        "WHERE customer_id IN (:a, :b))"
                    ),
                    {"a": CUSTOMER_A, "b": CUSTOMER_B},
                )
            elif table == "intel.feed_sources":
                connection.execute(
                    text(
                        "DELETE FROM intel.feed_sources WHERE customer_id IN (:a, :b)"
                    ),
                    {"a": CUSTOMER_A, "b": CUSTOMER_B},
                )
            elif table == "intel.mcp_sources":
                connection.execute(
                    text("DELETE FROM intel.mcp_sources WHERE customer_id IN (:a, :b)"),
                    {"a": CUSTOMER_A, "b": CUSTOMER_B},
                )
            else:
                connection.execute(
                    text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                    {"a": CUSTOMER_A, "b": CUSTOMER_B},
                )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN (:ra, :rb)"
            ),
            {"ra": REPORT_A, "rb": REPORT_B},
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:ra, :rb)"),
            {"ra": REPORT_A, "rb": REPORT_B},
        )
    with engine.begin() as connection:
        _enable_triggers(connection, IMMUTABLE_TABLES)
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE agents.agent_definitions DISABLE TRIGGER USER")
        )
        for agent_table in (
            "agents.analyst_keys",
            "agents.agent_enabled",
            "agents.agent_definitions",
        ):
            connection.execute(
                text(f"DELETE FROM {agent_table} WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        connection.execute(
            text("ALTER TABLE agents.agent_definitions ENABLE TRIGGER USER")
        )
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id IN (:u1, :u2, :u3, :u4)"),
            {
                "u1": ANALYST_A,
                "u2": REVIEWER_A,
                "u3": STEWARD_A,
                "u4": REVIEWER_B,
            },
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:u1, :u2, :u3, :u4)"),
            {
                "u1": ANALYST_A,
                "u2": REVIEWER_A,
                "u3": STEWARD_A,
                "u4": REVIEWER_B,
            },
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


def _user_email(user_id: uuid.UUID) -> str:
    return f"m10-08-{user_id.hex[-8:]}@test.local"


def _create_user(
    connection: Any, user_id: uuid.UUID, roles: Sequence[str], customer: uuid.UUID
) -> None:
    email = _user_email(user_id)
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :email)"
        ),
        {"id": user_id, "email": email},
    )
    for role in roles:
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:id, :role)"
            ),
            {"id": user_id, "role": role},
        )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
            "VALUES (:id, :customer, 'write')"
        ),
        {"id": user_id, "customer": customer},
    )


def _insert_feed_rating(
    connection: Any,
    customer_id: uuid.UUID,
    item_id: uuid.UUID,
    author_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    *,
    reliability: str,
    credibility: str,
    decision: str,
) -> None:
    proposal_id = uuid.uuid4()
    scope = f"customer:{customer_id}"
    connection.execute(
        text(
            "INSERT INTO intel.feed_item_ratings ("
            "id, customer_id, scope_key, item_id, record_kind, source_reliability, "
            "credibility, proposed_by, author_id, rationale, content_digest) VALUES ("
            ":id, :customer, :scope, :item, 'PROPOSAL', :reliability, :credibility, "
            "'rule', :author, 'M10-08 synthetic proposal', :digest)"
        ),
        {
            "id": proposal_id,
            "customer": customer_id,
            "scope": scope,
            "item": item_id,
            "reliability": reliability,
            "credibility": credibility,
            "author": author_id,
            "digest": (proposal_id.hex * 2)[:64],
        },
    )
    decision_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO intel.feed_item_ratings ("
            "id, customer_id, scope_key, item_id, record_kind, proposal_id, "
            "source_reliability, credibility, proposed_by, author_id, decided_by, "
            "decision, rationale, content_digest) VALUES ("
            ":id, :customer, :scope, :item, 'DECISION', :proposal, :reliability, "
            ":credibility, 'rule', :author, :reviewer, :decision, "
            "'M10-08 synthetic decision', :digest)"
        ),
        {
            "id": decision_id,
            "customer": customer_id,
            "scope": scope,
            "item": item_id,
            "proposal": proposal_id,
            "reliability": reliability,
            "credibility": credibility,
            "author": author_id,
            "reviewer": reviewer_id,
            "decision": decision,
            "digest": (decision_id.hex * 2)[:64],
        },
    )


def _approve_profile_and_log(
    client: TestClient,
    path: str,
    analyst: dict[str, str],
    reviewer: dict[str, str],
    steward: dict[str, str],
) -> str:
    content = {
        "schema": "organization-context/v1",
        "company": "M10-08 synthetic org A",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": ["windows"],
        "technologies": ["windows", "exchange"],
        "website": "https://m10-08.example",
        "siem": "qradar",
    }
    patched = client.patch(
        f"{path}/profile",
        json={"content": content, "expected_revision": 0},
        headers=steward,
    )
    assert patched.status_code == 200, patched.text
    profile_revision_id = patched.json()["id"]
    approved = client.post(
        f"{path}/revisions/profile:approve",
        json={"revision_id": profile_revision_id, "rationale": "demo profile"},
        headers=reviewer,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["approval"]["active"] is True

    upload = client.post(
        f"{path}/hunting/log-onboarding/uploads",
        json={
            "filename": "m10-08-sysmon.log",
            "contentType": "text/plain",
            "contentBase64": base64.b64encode(RAW_LOG.encode("utf-8")).decode("ascii"),
            "logSourceType": LOG_SOURCE_TYPE,
        },
        headers=analyst,
    )
    assert upload.status_code == 201, upload.text
    structure = upload.json()
    assert structure["eventNames"] == ["event-1"]
    assert all(field["examples"] == ["***"] for field in structure["fields"])
    assert "CommandLine" in {field["name"] for field in structure["fields"]}
    upload_id = structure["uploadId"]
    confirmed = client.post(
        f"{path}/hunting/log-onboarding/uploads/{upload_id}/redaction-confirmations",
        json={
            "reviewerId": str(REVIEWER_A),
            "expectedSourceDigest": structure["sourceDigest"],
            "rationale": "redaction checked",
        },
        headers=reviewer,
    )
    assert confirmed.status_code == 200, confirmed.text
    proposed = client.post(
        f"{path}/hunting/log-onboarding/uploads/{upload_id}/proposals",
        headers=steward,
    )
    assert proposed.status_code == 201, proposed.text
    suggestion_id = proposed.json()["id"]
    decided = client.post(
        f"{path}/hunting/log-onboarding/suggestions/{suggestion_id}/decisions",
        json={
            "suggestionId": suggestion_id,
            "expectedRevisionId": suggestion_id,
            "decision": "ACCEPT",
            "reviewerId": str(REVIEWER_A),
            "rationale": "fields accepted",
        },
        headers=reviewer,
    )
    assert decided.status_code == 200, decided.text
    return str(upload_id)


def _seed(engine: Engine) -> None:
    _purge(engine)
    raw_payload_a = {
        "title": "Synthetic M10-08 demo report A",
        "summary": REPORT_BODY_A,
        "sigma": [SIGMA_RULE],
        "splunk": [SPLUNK_QUERY],
    }
    raw_payload_b = {
        "title": "Synthetic M10-08 demo report B",
        "summary": REPORT_BODY_B,
        "sigma": [SIGMA_RULE],
    }
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M10-08 synthetic org A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['windows'], 'qradar'), "
                "(:b, 'M10-08 synthetic org B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['windows'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        _create_user(connection, ANALYST_A, ("ANALYST",), CUSTOMER_A)
        _create_user(connection, REVIEWER_A, ("REVIEWER",), CUSTOMER_A)
        _create_user(connection, STEWARD_A, ("CUSTOMER_STEWARD",), CUSTOMER_A)
        _create_user(connection, REVIEWER_B, ("REVIEWER",), CUSTOMER_B)
        connection.execute(
            text(
                "INSERT INTO agents.analyst_keys "
                "(customer_id, user_id, api_key_ref) VALUES (:c, :u, :r)"
            ),
            {"c": CUSTOMER_A, "u": ANALYST_A, "r": ANALYST_KEY_REF_A},
        )
        for definition_id, customer_id, creator in (
            (DEF_A, CUSTOMER_A, ANALYST_A),
            (DEF_A_DISABLED, CUSTOMER_A, ANALYST_A),
            (DEF_A_UNTOGGLED, CUSTOMER_A, ANALYST_A),
            (DEF_A_UNAPPROVED, CUSTOMER_A, ANALYST_A),
            (DEF_B, CUSTOMER_B, REVIEWER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO agents.agent_definitions ("
                    "customer_id, definition_id, version, name, role, "
                    "system_prompt, skills, model, tool_allowlist, customer_scope, "
                    "guardrails, output_schema, created_by) VALUES ("
                    ":customer, :definition, 1, :name, 'hypothesis_generator', "
                    "'M10-08 synthetic definition', '[]'::jsonb, "
                    "'neutral-cloud-hypothesis', ARRAY['authorized_latest_report'], "
                    ":customer, '{}'::jsonb, CAST(:output_schema AS jsonb), :creator)"
                ),
                {
                    "customer": customer_id,
                    "definition": definition_id,
                    "name": f"M10-08 synthetic {definition_id.hex[-4:]}",
                    "creator": creator,
                    "output_schema": (
                        '{"type":"object","additionalProperties":false,'
                        '"properties":{}}'
                    ),
                },
            )
        connection.execute(
            text(
                "INSERT INTO agents.agent_definitions ("
                "customer_id, definition_id, version, name, role, "
                "system_prompt, skills, model, tool_allowlist, customer_scope, "
                "guardrails, output_schema, created_by) VALUES ("
                ":customer, :definition, 1, 'M10-08 wrong role', 'log_parser', "
                "'M10-08 synthetic definition', '[]'::jsonb, "
                "'neutral-cloud-hypothesis', ARRAY['read_raw_log'], "
                ":customer, '{}'::jsonb, CAST(:output_schema AS jsonb), :creator)"
            ),
            {
                "customer": CUSTOMER_A,
                "definition": DEF_A_WRONG_ROLE,
                "creator": ANALYST_A,
                "output_schema": (
                    '{"type":"object","additionalProperties":false,'
                    '"properties":{}}'
                ),
            },
        )
        for definition_id in (DEF_A, DEF_A_DISABLED, DEF_A_UNTOGGLED, DEF_A_WRONG_ROLE):
            connection.execute(
                text(
                    "INSERT INTO governance.audit_events "
                    "(id, actor_id, action, object_type, object_id, customer_id, "
                    "correlation_id, payload) VALUES "
                    "(:id, :actor, 'AGENT_DEFINITION_APPROVED', 'agent_definition', "
                    ":definition, :customer, '-', CAST(:payload AS jsonb))"
                ),
                {
                    "id": uuid.uuid4(),
                    "actor": REVIEWER_A,
                    "definition": definition_id,
                    "customer": CUSTOMER_A,
                    "payload": json.dumps(
                        {
                            "version": 1,
                            "decision": "ACCEPT",
                            "rationale": "M11 P3-06 synthetic approval",
                            "authorId": str(ANALYST_A),
                        }
                    ),
                },
            )
        for definition_id, customer_id, enabled in (
            (DEF_A, CUSTOMER_A, True),
            (DEF_A_DISABLED, CUSTOMER_A, False),
            (DEF_A_UNAPPROVED, CUSTOMER_A, True),
            (DEF_A_WRONG_ROLE, CUSTOMER_A, True),
            (DEF_B, CUSTOMER_B, True),
        ):
            connection.execute(
                text(
                    "INSERT INTO agents.agent_enabled "
                    "(customer_id, definition_id, enabled) VALUES (:c, :d, :enabled)"
                ),
                {"c": customer_id, "d": definition_id, "enabled": enabled},
            )
        for report_id, revision_id, body, digest, title in (
            (REPORT_A, REVISION_A, REPORT_BODY_A, DIGEST_A, "Synthetic M10-08 demo report A"),
            (REPORT_B, REVISION_B, REPORT_BODY_B, DIGEST_B, "Synthetic M10-08 demo report B"),
        ):
            connection.execute(
                text("INSERT INTO intelligence.reports (id, source_key) VALUES (:r, :k)"),
                {"r": report_id, "k": f"feed:m10-08-synthetic-{report_id.hex[-4:]}"},
            )
            connection.execute(
                text(
                    "INSERT INTO intelligence.report_revisions ("
                    "id, report_id, revision_no, title, summary, affected_platforms, "
                    "applicability, sectors, geography, content_digest) VALUES "
                    "(:rev, :report, 1, :title, :body, ARRAY['windows'], "
                    "'exhaustive', ARRAY['aviation'], ARRAY['Kazakhstan'], :digest)"
                ),
                {
                    "rev": revision_id,
                    "report": report_id,
                    "title": title,
                    "body": body,
                    "digest": digest,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO relevance.matches (id, customer_id, report_id) "
                    "VALUES (:id, :customer, :report)"
                ),
                {
                    "id": MATCH_A if report_id == REPORT_A else uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "report": report_id,
                },
            )
            if report_id == REPORT_A:
                connection.execute(
                    text(
                        "INSERT INTO relevance.match_revisions ("
                        "id, match_id, customer_id, report_id, report_revision_id, "
                        "profile_revision_id, revision_no, rule_version, outcome, "
                        "rationale, factors, content_digest, actor) VALUES "
                        "(:id, :match, :customer, :report, :rev, NULL, 1, "
                        "'relevance-v1', 'MATCH', 'synthetic test match', "
                        "'[]'::jsonb, :digest, 'system')"
                    ),
                    {
                        "id": MATCH_REV_A,
                        "match": MATCH_A,
                        "customer": CUSTOMER_A,
                        "report": REPORT_A,
                        "rev": REVISION_A,
                        "digest": DIGEST_A,
                    },
                )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = :rev, "
                "effective_revision_id = :rev WHERE id = :match"
            ),
            {"rev": MATCH_REV_A, "match": MATCH_A},
        )
        connection.execute(
            text(
                "INSERT INTO intel.mcp_sources "
                "(id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, status) "
                "VALUES (:id, :customer, :scope, 'https://intel.threadlinqs.example/mcp', "
                "'token_header', 'vault://m10-08/synthetic/ref', ARRAY['get_report'], "
                "'interval:15m', false, 'B', 'ACTIVE')"
            ),
            {
                "id": MCP_SOURCE,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
            },
        )
        connection.execute(
            text(
                "INSERT INTO intel.feed_sources "
                "(id, customer_id, scope_key, mcp_source_id, channel_key, "
                "source_reliability, status) VALUES "
                "(:id, :customer, :scope, :mcp, 'm10-08-demo', 'B', 'ACTIVE')"
            ),
            {
                "id": FEED_SOURCE,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "mcp": MCP_SOURCE,
            },
        )
        connection.execute(
            text(
                "INSERT INTO intel.feed_items "
                "(id, customer_id, scope_key, source_id, external_id, content_digest, "
                "raw, tlp, report_id) VALUES "
                "(:id, :customer, :scope, :source, 'm10-08-demo-a', :digest, "
                "CAST(:raw AS jsonb), 'CLEAR', :report)"
            ),
            {
                "id": FEED_ITEM,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "source": FEED_SOURCE,
                "digest": DIGEST_A,
                "raw": json.dumps(raw_payload_a),
                "report": REPORT_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO intel.feed_items "
                "(id, customer_id, scope_key, source_id, external_id, content_digest, "
                "raw, tlp, report_id) VALUES "
                "(:id, :customer, :scope, :source, 'm10-08-demo-b', :digest, "
                "CAST(:raw AS jsonb), 'CLEAR', :report)"
            ),
            {
                "id": FEED_ITEM_B,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "source": FEED_SOURCE,
                "digest": DIGEST_B,
                "raw": json.dumps(raw_payload_b),
                "report": REPORT_B,
            },
        )
        _insert_feed_rating(
            connection,
            CUSTOMER_A,
            FEED_ITEM,
            ANALYST_A,
            REVIEWER_A,
            reliability="C",
            credibility="5",
            decision="REJECTED",
        )


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    yield migrator
    _purge(migrator)
    migrator.dispose()


@pytest.fixture
def seeded(engine: Engine) -> Engine:
    _seed(engine)
    return engine


@db
def test_http_demo_flow_generates_reviews_and_reuses_few_shot(
    seeded: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "CLOUD_MODEL_ALIAS",
        "CLOUD_MODEL_ENABLED",
        "CLOUD_MODEL_EGRESS_ENABLED",
        "MODEL_EGRESS_KILL_SWITCH",
    ):
        monkeypatch.delenv(name, raising=False)
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    base = "/api/analyst/v1"
    path = f"{base}/customers/{CUSTOMER_A}"
    analyst = {"X-Dev-User": _user_email(ANALYST_A)}
    reviewer = {"X-Dev-User": _user_email(REVIEWER_A)}
    steward = {"X-Dev-User": _user_email(STEWARD_A)}

    with TestClient(app) as client:
        upload_id = _approve_profile_and_log(client, path, analyst, reviewer, steward)

        feed = client.get(
            f"{base}/intelligence?customer_id={CUSTOMER_A}", headers=analyst
        )
        assert feed.status_code == 200, feed.text
        rows = [row for row in feed.json() if row["report_id"] == str(REPORT_A)]
        assert len(rows) == 1
        assert rows[0]["summary"] == REPORT_BODY_A

        gen_url = f"{path}/hunting/hypotheses/generate"
        base_body = {"reportId": str(REPORT_A), "uploadId": upload_id}
        assert client.post(gen_url, json=base_body, headers=analyst).status_code == 422
        for unknown_or_foreign in (uuid.uuid4(), DEF_B):
            refused_def = client.post(
                gen_url,
                json={**base_body, "agentDefinitionId": str(unknown_or_foreign)},
                headers=analyst,
            )
            assert refused_def.status_code == 404, refused_def.text
        for disabled_def in (DEF_A_DISABLED, DEF_A_UNAPPROVED, DEF_A_WRONG_ROLE):
            refused_enabled = client.post(
                gen_url,
                json={**base_body, "agentDefinitionId": str(disabled_def)},
                headers=analyst,
            )
            assert refused_enabled.status_code == 403, refused_enabled.text
        with seeded.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypotheses "
                    "WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one() == 0

        with socket_guard():
            generated = client.post(
                gen_url,
                json={**base_body, "agentDefinitionId": str(DEF_A)},
                headers=analyst,
            )
        assert generated.status_code == 201, generated.text
        card = generated.json()
        assert card["status"] == "PROPOSED"
        assert card["techniqueId"] == TECHNIQUE
        assert card["logSourceType"] == LOG_SOURCE_TYPE
        assert card["evidence"] and all(q["verified"] for q in card["evidence"])
        assert all(q["quote"] in REPORT_BODY_A for q in card["evidence"])
        assert [q["quote"] for q in card["evidence"]] == [QUOTE_A]
        # Only a REJECTED canonical rating exists for report A: honest nulls.
        assert card["admiralty"] == {
            "sourceReliability": None,
            "informationCredibility": None,
            "confidence": "LOW",
        }
        assert card["aqlDraft"]["staticCheck"] == "PASS"
        assert {
            (row["sigmaField"], row["qradarField"], row["source"])
            for row in card["aqlDraft"]["mapping"]
        } >= {
            ("CommandLine", "CommandLine", "DETERMINISTIC"),
            ("Image", "Image", "DETERMINISTIC"),
        }
        assert "No query was executed" in card["aqlDraft"]["note"]
        hypothesis_a = card["id"]

        with socket_guard():
            repeated = client.post(
                gen_url,
                json={**base_body, "agentDefinitionId": str(DEF_A)},
                headers=analyst,
            )
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["id"] == hypothesis_a
        with seeded.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypotheses "
                    "WHERE customer_id = :c AND report_id = :r"
                ),
                {"c": CUSTOMER_A, "r": REPORT_A},
            ).scalar_one() == 1
            authors = connection.execute(
                text(
                    "SELECT actor_id, count(*) FROM governance.audit_events "
                    "WHERE customer_id = :c AND object_id = :h "
                    "AND action = 'HUNT_HYPOTHESIS_PROPOSED' GROUP BY actor_id"
                ),
                {"c": CUSTOMER_A, "h": hypothesis_a},
            ).all()
            assert [(str(actor), int(count)) for actor, count in authors] == [
                (str(ANALYST_A), 1)
            ]

        queue = client.get(f"{path}/hunting/hypotheses/queue", headers=analyst)
        assert queue.status_code == 200, queue.text
        queued = queue.json()
        assert [item["id"] for item in queued] == [hypothesis_a]
        revision_id = queued[0]["revisionId"]
        denied = client.post(
            f"{path}/hunting/hypotheses/{hypothesis_a}/decisions",
            json={"expectedRevisionId": revision_id, "decision": "ACCEPT"},
            headers=analyst,
        )
        assert denied.status_code == 403, denied.text

        accepted = client.post(
            f"{path}/hunting/hypotheses/{hypothesis_a}/decisions",
            json={
                "expectedRevisionId": revision_id,
                "decision": "ACCEPT",
                "note": "Confirmed against the approved inventory.",
                "linkedCustomerId": str(CUSTOMER_A),
                "linkedAsset": {"name": "dc-01", "scope": "corp.example"},
            },
            headers=reviewer,
        )
        assert accepted.status_code == 200, accepted.text
        accepted_body = accepted.json()
        assert accepted_body["status"] == "ACCEPTED"
        assert accepted_body["card"]["note"] == "Confirmed against the approved inventory."
        assert accepted_body["card"]["linkedAsset"] == {
            "name": "dc-01",
            "scope": "corp.example",
        }
        assert accepted_body["fewShotExample"]["statement"] == card["statement"]

        with seeded.begin() as connection:
            _insert_feed_rating(
                connection,
                CUSTOMER_A,
                FEED_ITEM_B,
                ANALYST_A,
                REVIEWER_A,
                reliability="A",
                credibility="2",
                decision="ACCEPTED",
            )

        with socket_guard():
            generated_b = client.post(
                gen_url,
                json={
                    "reportId": str(REPORT_B),
                    "uploadId": upload_id,
                    "agentDefinitionId": str(DEF_A),
                },
                headers=analyst,
            )
        assert generated_b.status_code == 201, generated_b.text
        card_b = generated_b.json()
        assert card_b["id"] != hypothesis_a
        assert f"Precedent: {card['statement']}" in card_b["statement"]
        assert [q["quote"] for q in card_b["evidence"]] == [QUOTE_B]
        assert all(q["quote"] in REPORT_BODY_B for q in card_b["evidence"])
        assert card_b["admiralty"] == {
            "sourceReliability": "A",
            "informationCredibility": "2",
            "confidence": "HIGH",
        }
        assert card_b["aqlDraft"]["staticCheck"] == "PASS"

        queue_b = client.get(f"{path}/hunting/hypotheses/queue", headers=reviewer)
        assert [item["id"] for item in queue_b.json()] == [card_b["id"]]
        rejected = client.post(
            f"{path}/hunting/hypotheses/{card_b['id']}/decisions",
            json={
                "expectedRevisionId": card_b["revisionId"],
                "decision": "REJECT",
                "note": "Duplicate of the accepted hypothesis.",
            },
            headers=reviewer,
        )
        assert rejected.status_code == 200, rejected.text
        rejected_body = rejected.json()
        assert rejected_body["status"] == "REJECTED"
        assert rejected_body["fewShotExample"] is None
        assert rejected_body["card"]["note"] == "Duplicate of the accepted hypothesis."

        with seeded.connect() as connection:
            feedback = connection.execute(
                text(
                    "SELECT kind, accepted_statement IS NOT NULL FROM "
                    "hunting.hunt_hypothesis_feedback WHERE customer_id = :c "
                    "ORDER BY kind"
                ),
                {"c": CUSTOMER_A},
            ).all()
            assert [(str(kind), bool(has)) for kind, has in feedback] == [
                ("ACCEPT", True),
                ("REJECT", False),
            ]


@db
def test_http_route_reports_gate_refusal_and_denies_foreign_customer(
    seeded: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "CLOUD_MODEL_ALIAS",
        "CLOUD_MODEL_ENABLED",
        "CLOUD_MODEL_EGRESS_ENABLED",
        "MODEL_EGRESS_KILL_SWITCH",
    ):
        monkeypatch.delenv(name, raising=False)
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    base = f"/api/analyst/v1/customers/{CUSTOMER_A}/hunting/hypotheses/generate"
    analyst = {"X-Dev-User": _user_email(ANALYST_A)}
    foreign = {"X-Dev-User": _user_email(REVIEWER_B)}
    with TestClient(app) as client:
        refused = client.post(
            base,
            json={
                "reportId": str(REPORT_A),
                "expectedReportDigest": DIGEST_A,
                "agentDefinitionId": str(DEF_A),
            },
            headers=analyst,
        )
        assert refused.status_code == 409, refused.text
        foreign_response = client.post(
            base,
            json={
                "reportId": str(REPORT_A),
                "agentDefinitionId": str(DEF_A),
            },
            headers=foreign,
        )
        assert foreign_response.status_code == 404
        assert client.post(
            base,
            json={
                "reportId": str(REPORT_A),
                "agentDefinitionId": str(DEF_A),
                "techniqueId": "T123",
            },
            headers=analyst,
        ).status_code == 422
        assert client.post(
            base,
            json={
                "reportId": str(REPORT_A),
                "agentDefinitionId": str(DEF_A),
                "sigma": SIGMA_RULE,
            },
            headers=analyst,
        ).status_code == 422
    with seeded.connect() as connection:
        assert connection.execute(
            text(
                "SELECT count(*) FROM hunting.hunt_hypotheses WHERE customer_id = :c"
            ),
            {"c": CUSTOMER_A},
        ).scalar_one() == 0


@db
def test_http_generation_uses_each_analysts_own_key_and_fails_closed_without_one(
    seeded: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_ref = "vault://synthetic/m10-08/server-provider-key"
    env = {
        "CLOUD_MODEL_ALIAS": "openai",
        "CLOUD_MODEL_REF": "neutral-cloud-hypothesis",
        "CLOUD_MODEL_API_KEY_REF": server_ref,
        "CLOUD_MODEL_ENDPOINT_REF": "https://provider.invalid/v1/hypothesis",
        "MODEL_ENDPOINT_HOST_ALLOWLIST": "provider.invalid",
        "CLOUD_MODEL_ENABLED": "true",
        "CLOUD_MODEL_EGRESS_ENABLED": "true",
    }
    for name in (*env, "MODEL_EGRESS_KILL_SWITCH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    spy = _RefSpy(
        response={
            "text": "Synthetic cloud hunt hypothesis paragraph.",
            "usage": {"prompt_tokens": 10, "completion_tokens": 6},
        }
    )
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    app.state.cloud_transport = spy
    app.state.cloud_secret_resolver = spy
    base = "/api/analyst/v1"
    path = f"{base}/customers/{CUSTOMER_A}"
    analyst = {"X-Dev-User": _user_email(ANALYST_A)}
    reviewer = {"X-Dev-User": _user_email(REVIEWER_A)}
    steward = {"X-Dev-User": _user_email(STEWARD_A)}
    gen_url = f"{path}/hunting/hypotheses/generate"

    with TestClient(app) as client:
        upload_id = _approve_profile_and_log(client, path, analyst, reviewer, steward)
        missing_key = client.post(
            gen_url,
            json={
                "reportId": str(REPORT_A),
                "uploadId": upload_id,
                "agentDefinitionId": str(DEF_A),
            },
            headers=steward,
        )
        assert missing_key.status_code == 403, missing_key.text
        assert spy.attempts == 0
        assert spy.resolves == 0
        assert spy.refs == []

        first = client.post(
            gen_url,
            json={
                "reportId": str(REPORT_A),
                "uploadId": upload_id,
                "agentDefinitionId": str(DEF_A),
            },
            headers=analyst,
        )
        assert first.status_code == 201, first.text

        with seeded.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO agents.analyst_keys "
                    "(customer_id, user_id, api_key_ref) VALUES (:c, :u, :r)"
                ),
                {"c": CUSTOMER_A, "u": STEWARD_A, "r": STEWARD_KEY_REF_A},
            )
        second = client.post(
            gen_url,
            json={
                "reportId": str(REPORT_B),
                "uploadId": upload_id,
                "agentDefinitionId": str(DEF_A),
            },
            headers=steward,
        )
        assert second.status_code == 201, second.text

    assert spy.attempts == 2
    assert spy.resolves == 2
    assert spy.refs == [ANALYST_KEY_REF_A, STEWARD_KEY_REF_A]
    assert ANALYST_KEY_REF_A != STEWARD_KEY_REF_A
    assert server_ref not in spy.refs
    assert all(set(call.body) == set(CLOUD_REQUEST_KEYS) for call in spy.captured)
    assert detect_forbidden(spy.sent_text()) == {}


@db
def test_http_ambiguous_mapping_uses_no_llm_and_returns_422(
    seeded: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {
        "CLOUD_MODEL_ALIAS": "openai",
        "CLOUD_MODEL_REF": "neutral-cloud-hypothesis",
        "CLOUD_MODEL_API_KEY_REF": "vault://synthetic/m10-08/server-provider-key",
        "CLOUD_MODEL_ENDPOINT_REF": "https://provider.invalid/v1/hypothesis",
        "MODEL_ENDPOINT_HOST_ALLOWLIST": "provider.invalid",
        "CLOUD_MODEL_ENABLED": "true",
        "CLOUD_MODEL_EGRESS_ENABLED": "true",
    }
    for name in (*env, "MODEL_EGRESS_KILL_SWITCH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    spy = _RefSpy(
        response={
            "text": "ProcessName",
            "usage": {"prompt_tokens": 10, "completion_tokens": 6},
        }
    )
    ambiguous_sigma = (
        "title: Ambiguous mapping\n"
        "detection:\n"
        "  selection:\n"
        "    NewProcessName|contains: powershell\n"
        "  condition: selection\n"
    )
    with seeded.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intel.feed_items "
                "(id, customer_id, scope_key, source_id, external_id, content_digest, "
                "raw, tlp, report_id) VALUES "
                "(:id, :customer, :scope, :source, 'm10-08-demo-ambiguous', :digest, "
                "CAST(:raw AS jsonb), 'CLEAR', :report)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "source": FEED_SOURCE,
                "digest": DIGEST_B,
                "raw": json.dumps(
                    {
                        "title": "Synthetic ambiguous-mapping report B",
                        "summary": REPORT_BODY_B,
                        "sigma": [ambiguous_sigma],
                    }
                ),
                "report": REPORT_B,
            },
        )
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    app.state.cloud_transport = spy
    app.state.cloud_secret_resolver = spy
    path = f"/api/analyst/v1/customers/{CUSTOMER_A}"
    analyst = {"X-Dev-User": _user_email(ANALYST_A)}
    reviewer = {"X-Dev-User": _user_email(REVIEWER_A)}
    steward = {"X-Dev-User": _user_email(STEWARD_A)}
    with TestClient(app) as client:
        upload_id = _approve_profile_and_log(client, path, analyst, reviewer, steward)
        with socket_guard():
            response = client.post(
                f"{path}/hunting/hypotheses/generate",
                json={
                    "reportId": str(REPORT_B),
                    "uploadId": upload_id,
                    "agentDefinitionId": str(DEF_A),
                },
                headers=analyst,
            )
    assert response.status_code == 422, response.text
    assert spy.attempts == 0
    assert spy.resolves == 0
    with seeded.connect() as connection:
        assert connection.execute(
            text(
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c AND report_id = :r"
            ),
            {"c": CUSTOMER_A, "r": REPORT_B},
        ).scalar_one() == 0


@db
def test_http_definition_gate_is_fail_closed_and_matches_ui_toggle(
    seeded: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {
        "CLOUD_MODEL_ALIAS": "openai",
        "CLOUD_MODEL_REF": "neutral-cloud-hypothesis",
        "CLOUD_MODEL_API_KEY_REF": "vault://synthetic/m10-08/server-provider-key",
        "CLOUD_MODEL_ENDPOINT_REF": "https://provider.invalid/v1/hypothesis",
        "MODEL_ENDPOINT_HOST_ALLOWLIST": "provider.invalid",
        "CLOUD_MODEL_ENABLED": "true",
        "CLOUD_MODEL_EGRESS_ENABLED": "true",
    }
    for name in (*env, "MODEL_EGRESS_KILL_SWITCH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    spy = _RefSpy(
        response={
            "text": "Synthetic approved-definition hypothesis paragraph.",
            "usage": {"prompt_tokens": 10, "completion_tokens": 6},
        }
    )
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    app.state.cloud_transport = spy
    app.state.cloud_secret_resolver = spy
    path = f"/api/analyst/v1/customers/{CUSTOMER_A}"
    gen_url = f"{path}/hunting/hypotheses/generate"
    analyst = {"X-Dev-User": _user_email(ANALYST_A)}
    reviewer = {"X-Dev-User": _user_email(REVIEWER_A)}
    steward = {"X-Dev-User": _user_email(STEWARD_A)}
    with TestClient(app) as client:
        upload_id = _approve_profile_and_log(client, path, analyst, reviewer, steward)
        toggle_url = f"{path}/agents/definitions/{DEF_A_UNTOGGLED}/enabled"
        default_toggle = client.get(toggle_url, headers=reviewer)
        assert default_toggle.status_code == 200, default_toggle.text
        assert default_toggle.json()["enabled"] is True

        for refused_def, expected in (
            (uuid.uuid4(), 404),
            (DEF_B, 404),
            (DEF_A_UNAPPROVED, 403),
            (DEF_A_WRONG_ROLE, 403),
            (DEF_A_DISABLED, 403),
        ):
            refused = client.post(
                gen_url,
                json={
                    "reportId": str(REPORT_A),
                    "uploadId": upload_id,
                    "agentDefinitionId": str(refused_def),
                },
                headers=analyst,
            )
            assert refused.status_code == expected, (refused_def, refused.text)
        assert spy.attempts == 0
        assert spy.resolves == 0
        with seeded.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypotheses "
                    "WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one() == 0

        first = client.post(
            gen_url,
            json={
                "reportId": str(REPORT_A),
                "uploadId": upload_id,
                "agentDefinitionId": str(DEF_A_UNTOGGLED),
            },
            headers=analyst,
        )
        assert first.status_code == 201, first.text
        assert spy.attempts == 1

        disabled = client.post(toggle_url, json={"enabled": False}, headers=reviewer)
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["enabled"] is False
        refused_after_toggle = client.post(
            gen_url,
            json={
                "reportId": str(REPORT_B),
                "uploadId": upload_id,
                "agentDefinitionId": str(DEF_A_UNTOGGLED),
            },
            headers=analyst,
        )
        assert refused_after_toggle.status_code == 403, refused_after_toggle.text
        assert spy.attempts == 1
    with seeded.connect() as connection:
        assert connection.execute(
            text(
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c AND report_id = :r"
            ),
            {"c": CUSTOMER_A, "r": REPORT_A},
        ).scalar_one() == 1
        assert connection.execute(
            text(
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c AND report_id = :r"
            ),
            {"c": CUSTOMER_A, "r": REPORT_B},
        ).scalar_one() == 0


@db
def test_parallel_generation_calls_the_model_once_and_returns_one_existing_card(
    seeded: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {
        "CLOUD_MODEL_ALIAS": "openai",
        "CLOUD_MODEL_REF": "neutral-cloud-hypothesis",
        "CLOUD_MODEL_API_KEY_REF": "vault://synthetic/m10-08/server-provider-key",
        "CLOUD_MODEL_ENDPOINT_REF": "https://provider.invalid/v1/hypothesis",
        "MODEL_ENDPOINT_HOST_ALLOWLIST": "provider.invalid",
        "CLOUD_MODEL_ENABLED": "true",
        "CLOUD_MODEL_EGRESS_ENABLED": "true",
    }
    for name in (*env, "MODEL_EGRESS_KILL_SWITCH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    spy = _SlowSpy(
        response={
            "text": "Synthetic concurrent hunt hypothesis paragraph.",
            "usage": {"prompt_tokens": 10, "completion_tokens": 6},
        }
    )
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    app.state.cloud_transport = spy
    app.state.cloud_secret_resolver = spy
    path = f"/api/analyst/v1/customers/{CUSTOMER_A}"
    analyst = {"X-Dev-User": _user_email(ANALYST_A)}
    reviewer = {"X-Dev-User": _user_email(REVIEWER_A)}
    steward = {"X-Dev-User": _user_email(STEWARD_A)}
    with TestClient(app) as client:
        upload_id = _approve_profile_and_log(client, path, analyst, reviewer, steward)

    runtime_engine = create_engine(RUNTIME_URL)
    start = threading.Barrier(2)
    results: list[tuple[uuid.UUID, bool]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        session = Session(runtime_engine)
        try:
            session.begin()
            session.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(CUSTOMER_A)},
            )
            session.execute(
                text("SELECT set_config('app.user_id', :uid, true)"),
                {"uid": str(ANALYST_A)},
            )
            start.wait(timeout=10)
            view, created = generate_hunt_hypothesis(
                session,
                _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_A,)),
                customer_id=CUSTOMER_A,
                request=HuntGenerateRequest(
                    reportId=REPORT_A,
                    uploadId=upload_id,
                    agentDefinitionId=DEF_A,
                ),
                model=_cloud_model(spy),
            )
            session.commit()
            results.append((view.id, created))
        except BaseException as exc:
            errors.append(exc)
            session.rollback()
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    runtime_engine.dispose()
    assert not any(thread.is_alive() for thread in threads)
    assert errors == []
    assert len(results) == 2
    assert {created for _, created in results} == {True, False}
    assert len({card_id for card_id, _ in results}) == 1
    assert spy.attempts == 1
    assert all(set(call.body) == set(CLOUD_REQUEST_KEYS) for call in spy.captured)
    assert detect_forbidden(spy.sent_text()) == {}
    with seeded.connect() as connection:
        assert connection.execute(
            text(
                "SELECT count(*) FROM hunting.hunt_hypotheses "
                "WHERE customer_id = :c AND report_id = :r"
            ),
            {"c": CUSTOMER_A, "r": REPORT_A},
        ).scalar_one() == 1
        assert connection.execute(
            text(
                "SELECT count(*) FROM hunting.hunt_hypothesis_evidence "
                "WHERE customer_id = :c"
            ),
            {"c": CUSTOMER_A},
        ).scalar_one() == 1

    # A later sequential repeat reuses the card without calling the model again.
    session = Session(runtime_engine)
    try:
        session.begin()
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(CUSTOMER_A)},
        )
        session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(ANALYST_A)},
        )
        repeat_view, repeat_created = generate_hunt_hypothesis(
            session,
            _identity(ANALYST_A, ("ANALYST",), (CUSTOMER_A,)),
            customer_id=CUSTOMER_A,
            request=HuntGenerateRequest(
                reportId=REPORT_A,
                uploadId=upload_id,
                agentDefinitionId=DEF_A,
            ),
            model=_cloud_model(spy),
        )
        session.commit()
    finally:
        session.close()
    assert repeat_created is False
    assert repeat_view.id == results[0][0] or repeat_view.id == results[1][0]
    assert spy.attempts == 1


@db
def test_generation_lock_restores_previous_lock_timeout(seeded: Engine) -> None:
    session = Session(seeded)
    try:
        session.begin()
        previous = str(
            session.execute(text("SELECT current_setting('lock_timeout')")).scalar_one()
        )
        generation_service._lock_generation(
            session,
            customer_id=CUSTOMER_A,
            report_id=REPORT_A,
            technique_id=TECHNIQUE,
        )
        restored = str(
            session.execute(text("SELECT current_setting('lock_timeout')")).scalar_one()
        )
        assert restored == previous
        session.rollback()
    finally:
        session.close()


@db
def test_generation_lock_times_out_with_conflict(
    seeded: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        generation_service, "_GENERATION_LOCK_TIMEOUT", "100ms", raising=False
    )
    key = generation_service._generation_lock_key(
        customer_id=CUSTOMER_A,
        report_id=REPORT_A,
        technique_id=TECHNIQUE,
    )
    holder = Session(seeded)
    holder.begin()
    holder.execute(
        text("SELECT pg_advisory_xact_lock(CAST(:key AS bigint))"),
        {"key": key},
    )
    outcome: list[object] = []

    def waiter_worker() -> None:
        waiter = Session(seeded)
        try:
            waiter.begin()
            generation_service._lock_generation(
                waiter,
                customer_id=CUSTOMER_A,
                report_id=REPORT_A,
                technique_id=TECHNIQUE,
            )
            outcome.append("acquired")
        except BaseException as exc:
            outcome.append(exc)
        finally:
            waiter.rollback()
            waiter.close()

    thread = threading.Thread(target=waiter_worker)
    thread.start()
    time.sleep(0.5)
    holder.rollback()
    holder.close()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert len(outcome) == 1
    assert isinstance(outcome[0], ConflictError)
    assert outcome[0].status_code == 409


@db
def test_aql_never_executes_and_no_qradar_client_is_imported() -> None:
    hunting_dir = Path(__file__).resolve().parents[1] / "app" / "modules" / "hunting"
    for path in sorted(hunting_dir.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for forbidden in ("requests.", "httpx.", "urllib.request", "qradar_client"):
            assert forbidden not in source, f"{path.name} contains {forbidden}"
    assert "qradar" not in (
        hunting_dir / "generation_service.py"
    ).read_text(encoding="utf-8").lower()
    assert issubclass(CardRefused, ValidationError)
    assert "generate_hunt_hypothesis" in (
        Path(__file__).resolve().parents[1]
        / "app"
        / "interfaces"
        / "analyst_api"
        / "hunt_generation_routes.py"
    ).read_text(encoding="utf-8")
