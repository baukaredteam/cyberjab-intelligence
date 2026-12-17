"""M10-08: end-to-end demo path from an authorized report to a reviewed card.

Pure tests need no database and open no socket. The integration test runs the
whole HTTP flow against the real test database at head 0044: profile edit and
approval, hunt log onboarding with redaction confirmation, generation over the
additive HTTP route with in-contour model, code-verified quotes, Sigma-to-AQL
static check, review decisions and few-shot reuse. All data here is synthetic
test data, never a real customer log or report.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ForbiddenError, NotFoundError, ValidationError
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudModelAdapter,
    CloudModelProviderConfig,
    InMemoryAuditSink,
)
from app.main import create_app
from app.modules.agents.hypothesis_bridge import (
    ROLE_TOOLS,
    authorize_hunt_card_generation,
)
from app.modules.agents.workers import BudgetLimits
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
        eventNames=["Process Creation"],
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


# --- pure: Sigma/Splunk attachments become a checked AQL draft -------------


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
    assert card.admiralty.confidence == "MODERATE"
    assert spy.attempts == 1
    captured = spy.captured[0]
    assert set(captured.body) == set(CLOUD_REQUEST_KEYS)
    assert detect_forbidden(spy.sent_text()) == {}
    assert QUOTE_A not in spy.sent_text()
    assert "SYNTHETIC_TEST_REPORT" not in spy.sent_text()


def test_generate_request_is_strict_about_unknown_keys() -> None:
    request = HuntGenerateRequest(reportId=REPORT_A)
    assert request.expectedReportDigest is None
    with pytest.raises(PydanticValidationError):
        HuntGenerateRequest.model_validate(
            {"reportId": str(REPORT_A), "sigma": SIGMA_RULE}
        )
    with pytest.raises(PydanticValidationError):
        HuntGenerateRequest.model_validate(
            {"reportId": str(REPORT_A), "techniqueId": "T123"}
        )


# --- pure: authorization happens before any session read -------------------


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
    request = HuntGenerateRequest(reportId=REPORT_A)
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
            agent_enabled=False,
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


# --- database: full HTTP demo flow on head 0044 ----------------------------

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
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "source": FEED_SOURCE,
                "digest": DIGEST_B,
                "raw": json.dumps(raw_payload_b),
                "report": REPORT_B,
            },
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
        # 1. Client profile: steward proposes, reviewer approves.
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

        # 2. Hunt log onboarding: analyst uploads, reviewer confirms redaction,
        #    steward proposes fields, reviewer accepts into the inventory.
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
        assert structure["eventNames"] == ["Process Creation"]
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

        # 3. The authorized report is visible in the feed with its attachment.
        feed = client.get(
            f"{base}/intelligence?customer_id={CUSTOMER_A}", headers=analyst
        )
        assert feed.status_code == 200, feed.text
        rows = [row for row in feed.json() if row["report_id"] == str(REPORT_A)]
        assert len(rows) == 1
        assert rows[0]["summary"] == REPORT_BODY_A

        # 4. Generation: only a + no cloud config -> deterministic in-contour model,
        #    zero sockets, four-field contract, verified quotes, AQL static PASS.
        gen_url = f"{path}/hunting/hypotheses/generate"
        with socket_guard():
            generated = client.post(
                gen_url,
                json={"reportId": str(REPORT_A), "uploadId": upload_id},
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
        assert card["admiralty"]["confidence"] in {"LOW", "MODERATE", "HIGH"}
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

        # Idempotent repeat: same row, 200, author recorded once.
        with socket_guard():
            repeated = client.post(
                gen_url,
                json={"reportId": str(REPORT_A), "uploadId": upload_id},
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

        # Unauthorized: reviewer-only? analyst cannot decide (403); reviewer can.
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

        # 5. Reviewer accepts with note, linked customer and asset.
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

        # 6. Few-shot: a second report with the same sector/technique reuses it.
        with socket_guard():
            generated_b = client.post(
                gen_url,
                json={"reportId": str(REPORT_B), "uploadId": upload_id},
                headers=analyst,
            )
        assert generated_b.status_code == 201, generated_b.text
        card_b = generated_b.json()
        assert card_b["id"] != hypothesis_a
        assert f"Precedent: {card['statement']}" in card_b["statement"]
        assert [q["quote"] for q in card_b["evidence"]] == [QUOTE_B]
        assert all(q["quote"] in REPORT_BODY_B for q in card_b["evidence"])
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

        # 7. Feedback rows: ACCEPT keeps the statement, REJECT does not.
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
        # No approved profile yet: UNKNOWN -> NEEDS_CONTEXT -> 409, no model.
        refused = client.post(
            base,
            json={"reportId": str(REPORT_A), "expectedReportDigest": DIGEST_A},
            headers=analyst,
        )
        assert refused.status_code == 409, refused.text
        foreign_response = client.post(
            base, json={"reportId": str(REPORT_A)}, headers=foreign
        )
        assert foreign_response.status_code == 404
        assert client.post(
            base,
            json={"reportId": str(REPORT_A), "techniqueId": "T123"},
            headers=analyst,
        ).status_code == 422
        assert client.post(
            base,
            json={"reportId": str(REPORT_A), "sigma": SIGMA_RULE},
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
