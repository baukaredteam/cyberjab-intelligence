"""M12 H-05 Copilot Suggestions Apply/Discard: role matrix, CAS, gates, audits.

The DB tests seed their own tenant family, four run states (H1, active S3/S4,
H3), hunting hypotheses, S7 report/memory artifacts and onboarding uploads.
Every Apply/Discard call goes through the HTTP routes; the service is also
called directly where rollback atomicity has to be proven.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from app.core.config import AppEnv
from app.core.errors import ServiceUnavailableError
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from app.modules.harness.contracts import REPORT_DISCLAIMER, digest_body
from app.modules.harness.stages.query import query_digest
from tests.conftest import build_settings
from tests.m8_llm_spy import socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0048"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000125a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000125b00")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-000000125a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000125a02")
ANALYST_A2 = uuid.UUID("00000000-0000-4000-8000-000000125a03")
STEWARD_A = uuid.UUID("00000000-0000-4000-8000-000000125a04")
ROLELESS_A = uuid.UUID("00000000-0000-4000-8000-000000125a05")
STEWARD_REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000125a06")
ANALYST_REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000125a07")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-000000125b01")
REVIEWER_B = uuid.UUID("00000000-0000-4000-8000-000000125b02")

REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000125101")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-000000125201")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000125301")
MATCH_REV_A = uuid.UUID("00000000-0000-4000-8000-000000125401")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000125102")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-000000125202")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000125302")
MATCH_REV_B = uuid.UUID("00000000-0000-4000-8000-000000125402")
PROFILE_A = uuid.UUID("00000000-0000-4000-8000-000000125501")
PROFILE_B = uuid.UUID("00000000-0000-4000-8000-000000125502")
INVENTORY_A = uuid.UUID("00000000-0000-4000-8000-000000125601")
INVENTORY_B = uuid.UUID("00000000-0000-4000-8000-000000125602")

RUN_H1 = uuid.UUID("00000000-0000-4000-8000-000000125801")
RUN_PLAN = uuid.UUID("00000000-0000-4000-8000-000000125802")
RUN_QUERY = uuid.UUID("00000000-0000-4000-8000-000000125803")
RUN_H3 = uuid.UUID("00000000-0000-4000-8000-000000125804")
RUN_H1SELF = uuid.UUID("00000000-0000-4000-8000-000000125805")
RUN_H3SELF = uuid.UUID("00000000-0000-4000-8000-000000125806")
RUN_LONG = uuid.UUID("00000000-0000-4000-8000-000000125807")

HYP_A = uuid.UUID("00000000-0000-4000-8000-000000125901")
HYP_A_REV = uuid.UUID("00000000-0000-4000-8000-000000125911")
HYP_SELF = uuid.UUID("00000000-0000-4000-8000-000000125902")
HYP_SELF_REV = uuid.UUID("00000000-0000-4000-8000-000000125912")

THREAD_HUNT = uuid.UUID("00000000-0000-4000-8000-000000125e01")
MSG_UPLOAD = uuid.UUID("00000000-0000-4000-8000-000000125e02")
UPLOAD_HUNT = uuid.UUID("00000000-0000-4000-8000-000000125e03")
MSG_UPLOAD_FAIL = uuid.UUID("00000000-0000-4000-8000-000000125e04")
UPLOAD_HUNT_FAIL = uuid.UUID("00000000-0000-4000-8000-000000125e05")
MSG_UPLOAD_SELF = uuid.UUID("00000000-0000-4000-8000-000000125e06")
UPLOAD_HUNT_SELF = uuid.UUID("00000000-0000-4000-8000-000000125e07")

DIGEST_A = "a5" * 32
DIGEST_B = "b5" * 32
PROFILE_DIGEST_A = "c5" * 32
PROFILE_DIGEST_B = "c6" * 32
INVENTORY_DIGEST_A = "d5" * 32
INVENTORY_DIGEST_B = "d6" * 32
QUERY_TEXT = "SELECT * FROM events WHERE Image = 'svchost'"
NEW_QUERY_TEXT = "SELECT * FROM events WHERE Image = 'explorer'"
FAIL_QUERY_TEXT = "SELECT * FROM events WHERE UnknownField = 'x'"
WIN_START = "2026-12-01T00:00:00+00:00"
WIN_END = "2026-12-08T00:00:00+00:00"
WIN_END_NEW = "2026-12-07T00:00:00+00:00"
RETENTION_BOUND = "2026-09-15T00:00:00+00:00"
REPORT_BODY = "SYNTHETIC_REPORT_BODY_ The loader executes PowerShell via T1059.001."
FACTORS = [
    {
        "factor": "platform",
        "state": "MATCH",
        "evidence_field": "platforms",
        "evidence_value": "synthetic-vpn",
        "explanation": "Declared platform overlaps the affected platforms.",
    }
]
INVENTORY_CONTENT: dict[str, Any] = {
    "siem": [
        {"name": "qradar", "scope": "customer", "source": "qradar", "status_code": "verified"}
    ],
    "log_sources": [
        {
            "name": "synthetic-vpn",
            "scope": "customer",
            "source": "synthetic-vpn",
            "status_code": "verified",
        }
    ],
    "fields": [
        {
            "name": "CommandLine",
            "scope": "customer",
            "source": "synthetic-vpn",
            "status_code": "verified",
            "gap_reason": None,
            "last_validated_at": "2026-12-01T00:00:00+00:00",
        },
        {
            "name": "Image",
            "scope": "customer",
            "source": "synthetic-vpn",
            "status_code": "source_sampled",
            "gap_reason": None,
            "last_validated_at": None,
        },
        {
            "name": "username",
            "scope": "customer",
            "source": "synthetic-vpn",
            "status_code": "verified",
            "gap_reason": None,
            "last_validated_at": "2026-12-01T00:00:00+00:00",
        },
    ],
}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

_TRIGGER_TABLES = (
    "harness.runs",
    "harness.artifacts",
    "harness.run_events",
    "harness.gate_results",
    "governance.audit_events",
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypothesis_feedback",
    "intelligence.report_revisions",
    "customers.revision_approvals",
    "customers.profile_revisions",
    "customers.inventory_revisions",
    "customers.field_catalog_entries",
    "m6.environment_declarations",
    "relevance.matches",
    "relevance.match_revisions",
    "onboarding.chat_threads",
    "onboarding.chat_messages",
    "onboarding.uploaded_files",
    "onboarding.field_suggestions",
)
_USERS = (
    ANALYST_A,
    REVIEWER_A,
    ANALYST_A2,
    STEWARD_A,
    ROLELESS_A,
    STEWARD_REVIEWER_A,
    ANALYST_REVIEWER_A,
    ANALYST_B,
    REVIEWER_B,
)


def _long_aql(total: int) -> str:
    prefix = "SELECT * FROM events WHERE Image = '"
    suffix = "'"
    return prefix + "x" * (total - len(prefix) - len(suffix)) + suffix


LONG_QUERY_2143 = _long_aql(2143)
LONG_QUERY_2100 = _long_aql(2100)
assert len(LONG_QUERY_2143) == 2143 and len(LONG_QUERY_2100) == 2100


def _email(user_id: uuid.UUID) -> str:
    return f"m12-sug-{user_id.hex[-8:]}@example.test"


def _headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User": _email(user_id)}


def _base(customer: uuid.UUID = CUSTOMER_A) -> str:
    return f"/api/analyst/v1/customers/{customer}/copilot"


def _trigger_ref() -> dict[str, Any]:
    return {
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
    }


def _run_idempotency_key() -> str:
    from app.modules.harness.contracts import TriggerRef, trigger_digest
    from app.modules.harness.run_service import derive_idempotency_key

    ref = TriggerRef(
        reportId=REPORT_A,
        reportRevisionId=REVISION_A,
        reportDigest=DIGEST_A,
    )
    return derive_idempotency_key(CUSTOMER_A, "REPORT_REVISION", trigger_digest(ref))


def _card_body(
    *,
    run_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    plan_ref: tuple[uuid.UUID, str],
    query_ref: tuple[uuid.UUID, str],
    aql_query: str,
    content_digest: str = "7" * 64,
) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(run_id),
        "card": {
            "id": str(hypothesis_id),
            "customerId": str(CUSTOMER_A),
            "reportId": str(REPORT_A),
            "reportDigest": DIGEST_A,
            "techniqueId": "T1059.001",
            "logSourceType": "Linux Auth Logs",
            "statement": "Synthetic PowerShell hunt hypothesis.",
            "evidence": [
                {
                    "quote": "SYNTHETIC_REPORT_BODY_",
                    "reportRevisionId": str(REVISION_A),
                    "reportDigest": DIGEST_A,
                    "verified": True,
                }
            ],
            "admiralty": {
                "sourceReliability": "B",
                "informationCredibility": "2",
                "confidence": "MODERATE",
            },
            "aqlDraft": {
                "query": aql_query,
                "mapping": [],
                "staticCheck": "PASS",
                "note": "Synthetic.",
            },
            "status": "PROPOSED",
            "note": None,
            "linkedCustomerId": None,
            "linkedAsset": None,
            "contentDigest": content_digest,
            "createdAt": "2026-12-24T00:00:00+00:00",
        },
        "planRef": {"artifactId": str(plan_ref[0]), "digest": plan_ref[1]},
        "queryRef": {"artifactId": str(query_ref[0]), "digest": query_ref[1]},
        "reworkRound": 0,
        "reviewNote": None,
    }


def _plan_artifact_body(
    run_id: uuid.UUID,
    *,
    proposal_id: uuid.UUID,
    proposal_digest: str,
    window_end: str = WIN_END,
    feasibility: str = "GO",
) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(run_id),
        "hypothesisRef": {"artifactId": str(proposal_id), "digest": proposal_digest},
        "inventoryRevisionId": str(INVENTORY_A),
        "scope": {"assets": [], "segments": [], "exclusions": []},
        "window": {
            "start": WIN_START,
            "end": window_end,
            "retentionBound": RETENTION_BOUND,
        },
        "requirements": [
            {
                "dataComponent": "synthetic-vpn",
                "available": True,
                "source": "synthetic-vpn",
            }
        ],
        "telemetryGaps": [],
        "feasibility": feasibility,
        "conditions": [],
        "stories": [
            {
                "id": "story-1",
                "techniqueId": "T1059.001",
                "proposalContentDigest": proposal_digest,
                "methodology": "Review matched events in the planned window.",
                "expectedMalicious": "Unexpected PowerShell launch.",
                "expectedBenign": "Approved admin script.",
            }
        ],
        "validationPlan": "Confirm telemetry coverage for synthetic-vpn.",
        "intelQuestion": "What behavior should be hunted?",
        "reworkRound": 0,
        "reviewNote": None,
    }


def _query_artifact_body(
    run_id: uuid.UUID,
    *,
    plan_id: uuid.UUID,
    plan_digest: str,
    query: str,
    story_id: str = "story-1",
) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(run_id),
        "planRef": {"artifactId": str(plan_id), "digest": plan_digest},
        "drafts": [
            {
                "schemaVersion": 1,
                "customerId": str(CUSTOMER_A),
                "runId": str(run_id),
                "storyId": story_id,
                "dialect": "AQL",
                "query": query,
                "mapping": [
                    {
                        "sigmaField": "Image",
                        "qradarField": "Image",
                        "source": "DETERMINISTIC",
                    }
                ]
                if "Image" in query
                else [],
                "staticCheck": "PASS",
                "checkDetails": [],
                "inventoryRevisionId": str(INVENTORY_A),
                "queryDigest": query_digest(query),
            }
        ],
        "reworkRound": 0,
        "reviewNote": None,
    }


def _report_artifact_body(run_id: uuid.UUID, plan_ref: tuple[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(run_id),
        "title": "Threat hunt report — SUPPORTED",
        "sections": [
            {
                "heading": "Outcome",
                "body": "Synthetic draft body.",
                "artifactRefs": [{"artifactId": str(plan_ref[0]), "digest": plan_ref[1]}],
            }
        ],
        "verdict": "SUPPORTED",
        "coverage": {
            "windowStart": WIN_START,
            "windowEnd": WIN_END,
            "coverageConfirmed": True,
            "plannedWindowCovered": True,
            "allStoriesExecuted": True,
            "dispositionCounts": {"TP": 1, "FP": 0, "BENIGN": 0, "UNDETERMINED": 0},
            "hits": 1,
            "queriesRun": ["story-1"],
            "reasonCodes": [],
        },
        "typedOutcomes": [],
        "openQuestions": [],
        "escalation": False,
        "disclaimer": REPORT_DISCLAIMER,
        "status": "DRAFT",
    }


def _memory_artifact_body(run_id: uuid.UUID, plan_ref: tuple[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(run_id),
        "candidates": [
            {
                "entityType": "CLAIM",
                "statement": "Synthetic memory candidate statement.",
                "uncertainty": "LOW",
                "epistemicClass": "OBSERVATION",
                "sourceRefs": [{"artifactId": str(plan_ref[0]), "digest": plan_ref[1]}],
                "linkCandidates": [],
                "retentionDays": 1826,
            }
        ],
    }


def _cleanup(engine: Engine) -> None:
    params: dict[str, Any] = {
        "a": CUSTOMER_A,
        "b": CUSTOMER_B,
        "ra": REPORT_A,
        "rb": REPORT_B,
    }
    for index, user in enumerate(_USERS):
        params[f"u{index}"] = user
    user_list = ", ".join(f":u{i}" for i in range(len(_USERS)))
    with engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.copilot_purge', 'true', true)"))
        for table in _TRIGGER_TABLES:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM copilot.suggestions WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM copilot.messages WHERE customer_id IN (:a, :b)"), params
        )
        connection.execute(
            text("DELETE FROM copilot.sessions WHERE customer_id IN (:a, :b)"), params
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b) "
                f"OR actor_id IN ({user_list})"
            ),
            params,
        )
        for table in (
            "harness.gate_results",
            "harness.run_events",
            "harness.artifacts",
            "harness.runs",
        ):
            connection.execute(text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params)
        connection.execute(
            text(
                "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                "WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        for table in (
            "hunting.hunt_hypothesis_feedback",
            "hunting.hunt_hypothesis_evidence",
            "hunting.hunt_hypotheses",
            "onboarding.field_suggestions",
            "onboarding.uploaded_files",
            "onboarding.chat_messages",
            "onboarding.chat_threads",
            "m6.environment_declarations",
        ):
            connection.execute(text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params)
        connection.execute(
            text(
                "DELETE FROM relevance.match_reasons WHERE match_revision_id IN "
                "(SELECT id FROM relevance.match_revisions WHERE customer_id IN (:a, :b))"
            ),
            params,
        )
        for table in ("relevance.match_revisions", "relevance.matches"):
            connection.execute(text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params)
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.report_revisions WHERE report_id IN (:ra, :rb)"),
            params,
        )
        connection.execute(text("DELETE FROM intelligence.reports WHERE id IN (:ra, :rb)"), params)
        for table in (
            "customers.revision_approvals",
            "customers.field_catalog_entries",
            "customers.profile_revisions",
            "customers.inventory_revisions",
        ):
            connection.execute(text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params)
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text(f"DELETE FROM identity.user_roles WHERE user_id IN ({user_list})"),
            params,
        )
        connection.execute(text(f"DELETE FROM identity.users WHERE id IN ({user_list})"), params)
        connection.execute(text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"), params)
    with engine.begin() as connection:
        for table in reversed(_TRIGGER_TABLES):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _insert_artifact(
    connection: Any,
    artifact_id: uuid.UUID,
    run_id: uuid.UUID,
    stage: str,
    artifact_type: str,
    body: Mapping[str, Any],
    *,
    created_by: uuid.UUID = ANALYST_A,
    parent_artifact_id: uuid.UUID | None = None,
    customer_id: uuid.UUID = CUSTOMER_A,
) -> str:
    digest = digest_body(body)
    connection.execute(
        text(
            "INSERT INTO harness.artifacts (id, revision_id, customer_id, run_id, "
            "stage, artifact_type, schema_version, parent_artifact_id, body, digest, "
            "report_id, report_revision_id, report_digest, profile_revision_id, "
            "inventory_revision_id, status, created_by) VALUES "
            "(:id, :rev, :c, :run, :stage, :type, 1, :parent, CAST(:body AS jsonb), "
            ":digest, :report, :report_rev, :report_digest, :profile, "
            ":inventory, 'PROPOSED', :by)"
        ),
        {
            "id": artifact_id,
            "rev": uuid.uuid4(),
            "c": customer_id,
            "run": run_id,
            "stage": stage,
            "type": artifact_type,
            "parent": parent_artifact_id,
            "body": json.dumps(body),
            "digest": digest,
            "report": REPORT_A if customer_id == CUSTOMER_A else REPORT_B,
            "report_rev": REVISION_A if customer_id == CUSTOMER_A else REVISION_B,
            "report_digest": DIGEST_A if customer_id == CUSTOMER_A else DIGEST_B,
            "profile": PROFILE_A if customer_id == CUSTOMER_A else PROFILE_B,
            "inventory": INVENTORY_A if customer_id == CUSTOMER_A else INVENTORY_B,
            "by": created_by,
        },
    )
    return digest


def _insert_run(
    connection: Any,
    run_id: uuid.UUID,
    *,
    status: str,
    stage: str,
    requested_by: uuid.UUID,
    idempotency_key: str,
    customer_id: uuid.UUID = CUSTOMER_A,
) -> None:
    trigger_ref = (
        _trigger_ref()
        if customer_id == CUSTOMER_A
        else {
            "reportId": str(REPORT_B),
            "reportRevisionId": str(REVISION_B),
            "reportDigest": DIGEST_B,
        }
    )
    connection.execute(
        text(
            "INSERT INTO harness.runs (id, customer_id, trigger_kind, trigger_ref, "
            "requested_by, status, current_stage, revision_id, idempotency_key, "
            "budget, budget_spent) VALUES "
            "(:id, :c, 'REPORT_REVISION', CAST(:ref AS jsonb), :by, :status, :stage, "
            ":rev, :key, CAST(:budget AS jsonb), '{}'::jsonb)"
        ),
        {
            "id": run_id,
            "c": customer_id,
            "ref": json.dumps(trigger_ref),
            "by": requested_by,
            "status": status,
            "stage": stage,
            "rev": uuid.uuid4(),
            "key": idempotency_key
            if len(idempotency_key) == 64
            else hashlib.sha256(idempotency_key.encode()).hexdigest(),
            "budget": json.dumps(
                {"maxTokens": 0, "maxCost": 0.0, "maxToolCalls": 8, "maxStages": 12}
            ),
        },
    )


def _insert_hypothesis(
    connection: Any,
    *,
    hypothesis_id: uuid.UUID,
    revision_id: uuid.UUID,
    author_id: uuid.UUID,
    aql_query: str = LONG_QUERY_2100,
    content_digest: str = "7" * 64,
) -> None:
    connection.execute(
        text(
            "INSERT INTO hunting.hunt_hypotheses (id, revision_id, customer_id, "
            "report_id, report_digest, technique_id, log_source_type, statement, "
            "admiralty, aql, status, content_digest, created_at, updated_at) VALUES "
            "(:id, :rev, :c, :report, :digest, 'T1059.001', 'Linux Auth Logs', "
            "'Synthetic PowerShell hunt hypothesis.', CAST(:admiralty AS jsonb), "
            "CAST(:aql AS jsonb), 'PROPOSED', :cdigest, now(), now())"
        ),
        {
            "id": hypothesis_id,
            "rev": revision_id,
            "c": CUSTOMER_A,
            "report": REPORT_A,
            "digest": DIGEST_A,
            "admiralty": json.dumps(
                {
                    "sourceReliability": "B",
                    "informationCredibility": "2",
                    "confidence": "MODERATE",
                }
            ),
            "aql": json.dumps(
                {
                    "query": aql_query,
                    "mapping": [],
                    "staticCheck": "PASS",
                    "note": "Synthetic.",
                }
            ),
            "cdigest": content_digest,
        },
    )
    connection.execute(
        text(
            "INSERT INTO hunting.hunt_hypothesis_evidence (id, customer_id, "
            "hypothesis_id, quote, report_revision_id, ordinal, verified) VALUES "
            "(:id, :c, :hyp, 'SYNTHETIC_REPORT_BODY_', :rev, 0, true)"
        ),
        {
            "id": uuid.uuid4(),
            "c": CUSTOMER_A,
            "hyp": hypothesis_id,
            "rev": REVISION_A,
        },
    )
    connection.execute(
        text(
            "INSERT INTO governance.audit_events (id, actor_id, action, "
            "object_type, object_id, customer_id, correlation_id, payload) VALUES "
            "(:id, :actor, 'HUNT_HYPOTHESIS_PROPOSED', 'hunt_hypothesis', :hyp, :c, "
            "'m12-sug', '{}'::jsonb)"
        ),
        {
            "id": uuid.uuid4(),
            "actor": author_id,
            "hyp": hypothesis_id,
            "c": CUSTOMER_A,
        },
    )


def _seed(engine: Engine) -> None:
    _cleanup(engine)
    run_key = _run_idempotency_key()
    with engine.begin() as connection:
        connection.execute(text(f"SET LOCAL app.migration_head = '{HEAD_REVISION}'"))
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M12 Sug Client A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, 'M12 Sug Client B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user_id, roles, customer in (
            (ANALYST_A, ("ANALYST",), CUSTOMER_A),
            (REVIEWER_A, ("REVIEWER",), CUSTOMER_A),
            (ANALYST_A2, ("ANALYST",), CUSTOMER_A),
            (STEWARD_A, ("CUSTOMER_STEWARD",), CUSTOMER_A),
            (ROLELESS_A, (), CUSTOMER_A),
            (STEWARD_REVIEWER_A, ("CUSTOMER_STEWARD", "REVIEWER"), CUSTOMER_A),
            (ANALYST_REVIEWER_A, ("ANALYST", "REVIEWER"), CUSTOMER_A),
            (ANALYST_B, ("ANALYST",), CUSTOMER_B),
            (REVIEWER_B, ("REVIEWER",), CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true)"
                ),
                {"id": user_id, "email": _email(user_id), "name": f"m12 sug {user_id.hex[-4:]}"},
            )
            for role in roles:
                connection.execute(
                    text(
                        "INSERT INTO identity.user_roles (user_id, role_name) VALUES (:id, :role)"
                    ),
                    {"id": user_id, "role": role},
                )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access (user_id, customer_id, "
                    "access_level) VALUES (:id, :customer, 'write')"
                ),
                {"id": user_id, "customer": customer},
            )
        for profile, customer, digest, approver in (
            (PROFILE_A, CUSTOMER_A, PROFILE_DIGEST_A, REVIEWER_A),
            (PROFILE_B, CUSTOMER_B, PROFILE_DIGEST_B, REVIEWER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.profile_revisions (id, customer_id, "
                    "revision_no, content, content_digest) VALUES "
                    "(:id, :c, 1, CAST(:content AS jsonb), :digest)"
                ),
                {
                    "id": profile,
                    "c": customer,
                    "content": json.dumps(
                        {
                            "sector": "aviation",
                            "geo": ["Kazakhstan"],
                            "platforms": ["synthetic-vpn"],
                            "technologies": ["synthetic-vpn"],
                        }
                    ),
                    "digest": digest,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO customers.revision_approvals (id, customer_id, "
                    "entity_type, revision_id, revision_no, content_digest, decision, "
                    "approver_id, rationale, correlation_id) VALUES (:id, :c, "
                    "'profile', :rev, 1, :digest, 'APPROVED', :approver, "
                    "'m12 sug synthetic approval', 'm12-sug-profile')"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": customer,
                    "rev": profile,
                    "digest": digest,
                    "approver": approver,
                },
            )
        for inventory, customer, digest, content, approver, creator in (
            (
                INVENTORY_A,
                CUSTOMER_A,
                INVENTORY_DIGEST_A,
                INVENTORY_CONTENT,
                REVIEWER_A,
                ANALYST_A,
            ),
            (
                INVENTORY_B,
                CUSTOMER_B,
                INVENTORY_DIGEST_B,
                {"siem": [], "log_sources": [], "fields": []},
                REVIEWER_B,
                ANALYST_B,
            ),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.inventory_revisions (id, customer_id, "
                    "revision_no, content, content_digest, schema_marker, created_by) "
                    "VALUES (:id, :c, 1, CAST(:content AS jsonb), :digest, "
                    "'inventory/v1', :by)"
                ),
                {
                    "id": inventory,
                    "c": customer,
                    "content": json.dumps(content),
                    "digest": digest,
                    "by": creator,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO customers.revision_approvals (id, customer_id, "
                    "entity_type, revision_id, revision_no, content_digest, decision, "
                    "approver_id, rationale, correlation_id) VALUES (:id, :c, "
                    "'inventory', :rev, 1, :digest, 'APPROVED', :approver, "
                    "'m12 sug synthetic approval', 'm12-sug-inventory')"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": customer,
                    "rev": inventory,
                    "digest": digest,
                    "approver": approver,
                },
            )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:m12-sug-report-a'), (:b, 'feed:m12-sug-report-b')"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions (id, report_id, "
                "revision_no, title, summary, affected_platforms, applicability, "
                "sectors, geography, content_digest) VALUES "
                "(:ra, :a, 1, 'M12 Sug report A', :body, ARRAY['synthetic-vpn'], "
                "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :da), "
                "(:rb, :b, 1, 'M12 Sug report B', :body, ARRAY['synthetic-vpn'], "
                "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :db)"
            ),
            {
                "ra": REVISION_A,
                "rb": REVISION_B,
                "a": REPORT_A,
                "b": REPORT_B,
                "body": REPORT_BODY,
                "da": DIGEST_A,
                "db": DIGEST_B,
            },
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        for (
            match,
            match_rev,
            customer,
            report,
            revision,
            profile,
            inventory,
            digest,
        ) in (
            (
                MATCH_A,
                MATCH_REV_A,
                CUSTOMER_A,
                REPORT_A,
                REVISION_A,
                PROFILE_A,
                INVENTORY_A,
                DIGEST_A,
            ),
            (
                MATCH_B,
                MATCH_REV_B,
                CUSTOMER_B,
                REPORT_B,
                REVISION_B,
                PROFILE_B,
                INVENTORY_B,
                DIGEST_B,
            ),
        ):
            connection.execute(
                text(
                    "INSERT INTO relevance.matches (id, customer_id, report_id, "
                    "current_revision_id) VALUES (:id, :c, :r, NULL)"
                ),
                {"id": match, "c": customer, "r": report},
            )
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions (id, match_id, customer_id, "
                    "report_id, report_revision_id, profile_revision_id, "
                    "inventory_revision_id, revision_no, rule_version, outcome, "
                    "rationale, factors, content_digest, actor) VALUES (:id, :m, "
                    ":c, :r, :rev, :profile, :inventory, 1, 'relevance-v1', 'MATCH', "
                    "'Synthetic rationale.', CAST(:factors AS jsonb), :digest, 'system')"
                ),
                {
                    "id": match_rev,
                    "m": match,
                    "c": customer,
                    "r": report,
                    "rev": revision,
                    "profile": profile,
                    "inventory": inventory,
                    "factors": json.dumps(FACTORS),
                    "digest": digest,
                },
            )
            connection.execute(
                text(
                    "UPDATE relevance.matches SET current_revision_id = :rev, "
                    "effective_revision_id = :rev WHERE id = :id"
                ),
                {"rev": match_rev, "id": match},
            )

        # Onboarding thread with three confirmed-redaction uploads.
        payload = b'eventName="User Login" srcip=10.0.0.1 srcuser=alice action=success\n'
        connection.execute(
            text(
                "INSERT INTO onboarding.chat_threads (id, customer_id, title, "
                "scope_key, created_by) VALUES (:id, :c, 'hunt:Linux Auth Logs', "
                ":scope, :by)"
            ),
            {
                "id": THREAD_HUNT,
                "c": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "by": ANALYST_A,
            },
        )
        for message_id, upload_id, digest in (
            (MSG_UPLOAD, UPLOAD_HUNT, "b5" * 32),
            (MSG_UPLOAD_FAIL, UPLOAD_HUNT_FAIL, "b6" * 32),
            (MSG_UPLOAD_SELF, UPLOAD_HUNT_SELF, "b7" * 32),
        ):
            connection.execute(
                text(
                    "INSERT INTO onboarding.chat_messages (id, customer_id, thread_id, "
                    "role, content, created_by) VALUES (:id, :c, :thread, 'user', "
                    "'Hunt log upload', :by)"
                ),
                {"id": message_id, "c": CUSTOMER_A, "thread": THREAD_HUNT, "by": ANALYST_A},
            )
            connection.execute(
                text(
                    "INSERT INTO onboarding.uploaded_files (id, customer_id, thread_id, "
                    "message_id, filename, content_type, size_bytes, digest, storage_ref, "
                    "payload, created_by) VALUES (:id, :c, :thread, :message, "
                    "'hunt-auth.log', 'text/plain', :size, :digest, :ref, :payload, :by)"
                ),
                {
                    "id": upload_id,
                    "c": CUSTOMER_A,
                    "thread": THREAD_HUNT,
                    "message": message_id,
                    "size": len(payload),
                    "digest": digest,
                    "ref": f"onboarding://{CUSTOMER_A}/{digest}",
                    "payload": payload,
                    "by": ANALYST_A,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO governance.audit_events (id, actor_id, action, "
                    "object_type, object_id, customer_id, correlation_id, payload) "
                    "VALUES (:id, :actor, 'HUNT_LOG_REDACTION_CONFIRMED', "
                    "'hunt_log_upload', :upload, :c, 'm12-sug-hunt', '{}'::jsonb)"
                ),
                {"id": uuid.uuid4(), "actor": REVIEWER_A, "upload": upload_id, "c": CUSTOMER_A},
            )

        # Runs: H1, plan (active S3), query (active S4), H3, H1/H3 self-review, long AQL.
        _insert_run(
            connection,
            RUN_H1,
            status="WAITING_HUMAN",
            stage="H1",
            requested_by=ANALYST_A,
            idempotency_key=run_key,
        )
        _insert_run(
            connection,
            RUN_PLAN,
            status="RUNNING",
            stage="S3",
            requested_by=ANALYST_A,
            idempotency_key="125802",
        )
        _insert_run(
            connection,
            RUN_QUERY,
            status="RUNNING",
            stage="S4",
            requested_by=ANALYST_A,
            idempotency_key="125803",
        )
        _insert_run(
            connection,
            RUN_H3,
            status="WAITING_HUMAN",
            stage="H3",
            requested_by=ANALYST_A,
            idempotency_key="125804",
        )
        _insert_run(
            connection,
            RUN_H1SELF,
            status="WAITING_HUMAN",
            stage="H1",
            requested_by=ANALYST_REVIEWER_A,
            idempotency_key="125805",
        )
        _insert_run(
            connection,
            RUN_H3SELF,
            status="WAITING_HUMAN",
            stage="H3",
            requested_by=ANALYST_REVIEWER_A,
            idempotency_key="125806",
        )
        _insert_run(
            connection,
            RUN_LONG,
            status="WAITING_HUMAN",
            stage="H1",
            requested_by=ANALYST_A,
            idempotency_key="125807",
        )

        ART = art
        art_h1_prop = ART("h1-proposal")
        _insert_artifact(
            connection,
            art_h1_prop,
            RUN_H1,
            "S2",
            "HYPOTHESIS_PROPOSAL",
            {"schemaVersion": 1, "customerId": str(CUSTOMER_A), "runId": str(RUN_H1)},
        )
        plan_h1 = _plan_artifact_body(RUN_H1, proposal_id=art_h1_prop, proposal_digest="4" * 64)
        art_h1_plan = ART("h1-plan")
        plan_h1_digest = _insert_artifact(
            connection, art_h1_plan, RUN_H1, "S3", "HUNT_PLAN", plan_h1
        )
        art_h1_query = ART("h1-query")
        query_h1_digest = _insert_artifact(
            connection,
            art_h1_query,
            RUN_H1,
            "S4",
            "QUERY_DRAFT",
            _query_artifact_body(
                RUN_H1, plan_id=art_h1_plan, plan_digest=plan_h1_digest, query=QUERY_TEXT
            ),
        )
        _insert_artifact(
            connection,
            ART("h1-card"),
            RUN_H1,
            "S4_VIEW",
            "HUNT_HYPOTHESIS_CARD_VIEW",
            _card_body(
                run_id=RUN_H1,
                hypothesis_id=HYP_A,
                plan_ref=(art_h1_plan, plan_h1_digest),
                query_ref=(art_h1_query, query_h1_digest),
                aql_query=LONG_QUERY_2100,
            ),
        )
        _insert_hypothesis(
            connection,
            hypothesis_id=HYP_A,
            revision_id=HYP_A_REV,
            author_id=ANALYST_A,
            aql_query=LONG_QUERY_2100,
        )

        _insert_artifact(
            connection,
            ART("plan-prop"),
            RUN_PLAN,
            "S2",
            "HYPOTHESIS_PROPOSAL",
            {"schemaVersion": 1, "customerId": str(CUSTOMER_A), "runId": str(RUN_PLAN)},
        )
        plan_active = _plan_artifact_body(
            RUN_PLAN, proposal_id=ART("plan-prop"), proposal_digest="4" * 64
        )
        _insert_artifact(connection, ART("plan-active"), RUN_PLAN, "S3", "HUNT_PLAN", plan_active)

        _insert_artifact(
            connection,
            ART("query-prop"),
            RUN_QUERY,
            "S2",
            "HYPOTHESIS_PROPOSAL",
            {"schemaVersion": 1, "customerId": str(CUSTOMER_A), "runId": str(RUN_QUERY)},
        )
        plan_query = _plan_artifact_body(
            RUN_QUERY, proposal_id=ART("query-prop"), proposal_digest="4" * 64
        )
        art_plan_query = ART("query-plan")
        plan_query_digest = _insert_artifact(
            connection, art_plan_query, RUN_QUERY, "S3", "HUNT_PLAN", plan_query
        )
        _insert_artifact(
            connection,
            ART("query-active"),
            RUN_QUERY,
            "S4",
            "QUERY_DRAFT",
            _query_artifact_body(
                RUN_QUERY, plan_id=art_plan_query, plan_digest=plan_query_digest, query=QUERY_TEXT
            ),
        )

        plan_h3 = _plan_artifact_body(RUN_H3, proposal_id=ART("h3-prop"), proposal_digest="4" * 64)
        art_h3_plan = ART("h3-plan")
        plan_h3_digest = _insert_artifact(
            connection, art_h3_plan, RUN_H3, "S3", "HUNT_PLAN", plan_h3
        )
        _insert_artifact(
            connection,
            ART("h3-report"),
            RUN_H3,
            "S7",
            "HUNT_REPORT_DRAFT",
            _report_artifact_body(RUN_H3, (art_h3_plan, plan_h3_digest)),
        )
        _insert_artifact(
            connection,
            ART("h3-memory"),
            RUN_H3,
            "S7",
            "MEMORY_CANDIDATE",
            _memory_artifact_body(RUN_H3, (art_h3_plan, plan_h3_digest)),
        )

        # RUN_H1SELF artifacts (card authored by ANALYST_A, run requested by ANALYST_REVIEWER_A).
        art_h1s_prop = ART("h1s-prop")
        _insert_artifact(
            connection,
            art_h1s_prop,
            RUN_H1SELF,
            "S2",
            "HYPOTHESIS_PROPOSAL",
            {"schemaVersion": 1, "customerId": str(CUSTOMER_A), "runId": str(RUN_H1SELF)},
        )
        plan_h1s = _plan_artifact_body(
            RUN_H1SELF, proposal_id=art_h1s_prop, proposal_digest="4" * 64
        )
        art_h1s_plan = ART("h1s-plan")
        plan_h1s_digest = _insert_artifact(
            connection, art_h1s_plan, RUN_H1SELF, "S3", "HUNT_PLAN", plan_h1s
        )
        art_h1s_query = ART("h1s-query")
        query_h1s_digest = _insert_artifact(
            connection,
            art_h1s_query,
            RUN_H1SELF,
            "S4",
            "QUERY_DRAFT",
            _query_artifact_body(
                RUN_H1SELF, plan_id=art_h1s_plan, plan_digest=plan_h1s_digest, query=QUERY_TEXT
            ),
        )
        _insert_artifact(
            connection,
            ART("h1s-card"),
            RUN_H1SELF,
            "S4_VIEW",
            "HUNT_HYPOTHESIS_CARD_VIEW",
            _card_body(
                run_id=RUN_H1SELF,
                hypothesis_id=HYP_SELF,
                plan_ref=(art_h1s_plan, plan_h1s_digest),
                query_ref=(art_h1s_query, query_h1s_digest),
                aql_query=QUERY_TEXT,
                content_digest="8" * 64,
            ),
            created_by=ANALYST_A,
        )
        _insert_hypothesis(
            connection,
            hypothesis_id=HYP_SELF,
            revision_id=HYP_SELF_REV,
            author_id=ANALYST_A,
            aql_query=QUERY_TEXT,
            content_digest="8" * 64,
        )

        plan_h3s = _plan_artifact_body(
            RUN_H3SELF, proposal_id=ART("h3s-prop"), proposal_digest="4" * 64
        )
        art_h3s_plan = ART("h3s-plan")
        plan_h3s_digest = _insert_artifact(
            connection, art_h3s_plan, RUN_H3SELF, "S3", "HUNT_PLAN", plan_h3s
        )
        _insert_artifact(
            connection,
            ART("h3s-report"),
            RUN_H3SELF,
            "S7",
            "HUNT_REPORT_DRAFT",
            _report_artifact_body(RUN_H3SELF, (art_h3s_plan, plan_h3s_digest)),
            created_by=ANALYST_A,
        )
        _insert_artifact(
            connection,
            ART("h3s-memory"),
            RUN_H3SELF,
            "S7",
            "MEMORY_CANDIDATE",
            _memory_artifact_body(RUN_H3SELF, (art_h3s_plan, plan_h3s_digest)),
            created_by=ANALYST_A,
        )

        # RUN_LONG artifacts (2143-char valid AQL draft).
        art_long_prop = ART("long-prop")
        _insert_artifact(
            connection,
            art_long_prop,
            RUN_LONG,
            "S2",
            "HYPOTHESIS_PROPOSAL",
            {"schemaVersion": 1, "customerId": str(CUSTOMER_A), "runId": str(RUN_LONG)},
        )
        plan_long = _plan_artifact_body(
            RUN_LONG, proposal_id=art_long_prop, proposal_digest="4" * 64
        )
        art_long_plan = ART("long-plan")
        plan_long_digest = _insert_artifact(
            connection, art_long_plan, RUN_LONG, "S3", "HUNT_PLAN", plan_long
        )
        _insert_artifact(
            connection,
            ART("long-query"),
            RUN_LONG,
            "S4",
            "QUERY_DRAFT",
            _query_artifact_body(
                RUN_LONG, plan_id=art_long_plan, plan_digest=plan_long_digest, query=LONG_QUERY_2143
            ),
        )


def art(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"m12-sug:{name}")


def _create_copilot_session(
    engine: Engine,
    *,
    owner: uuid.UUID,
    customer_id: uuid.UUID = CUSTOMER_A,
) -> uuid.UUID:
    session_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO copilot.sessions (id, customer_id, user_id, title, "
                "context_kind) VALUES (:id, :c, :u, 'M12 suggestions', 'CLIENT')"
            ),
            {"id": session_id, "c": customer_id, "u": owner},
        )
    return session_id


def _insert_copilot_message(
    engine: Engine,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
) -> uuid.UUID:
    message_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO copilot.messages (id, customer_id, session_id, seq, "
                "role, author_kind, agent_key, content, context_ref, tool_calls) "
                "VALUES (:id, :c, :s, 1, 'assistant', 'agent', 'copilot', "
                "'Предложение готово.', '{\"kind\":\"CLIENT\"}'::jsonb, '[]'::jsonb)"
            ),
            {"id": message_id, "c": customer_id, "s": session_id},
        )
    return message_id


def _insert_suggestion(
    engine: Engine,
    *,
    target_kind: str,
    target_ref: Mapping[str, Any],
    body: Mapping[str, Any],
    owner: uuid.UUID,
    typed: Mapping[str, Any] | None = None,
    session_id: uuid.UUID | None = None,
    customer_id: uuid.UUID = CUSTOMER_A,
    agent_key: str = "copilot",
) -> dict[str, Any]:
    from app.modules.copilot.contracts import suggestion_content_digest

    if session_id is None:
        session_id = _create_copilot_session(engine, owner=owner, customer_id=customer_id)
    message_id = _insert_copilot_message(engine, customer_id=customer_id, session_id=session_id)
    suggestion_id = uuid.uuid4()
    digest = suggestion_content_digest(target_kind, target_ref, body)
    columns: dict[str, Any] = {
        "id": suggestion_id,
        "c": customer_id,
        "s": session_id,
        "m": message_id,
        "kind": target_kind,
        "target_ref": json.dumps(dict(target_ref)),
        "body": json.dumps(dict(body)),
        "digest": digest,
        "agent_key": agent_key,
    }
    typed_columns = {
        "target_run_id": None,
        "target_hypothesis_id": None,
        "target_artifact_id": None,
        "target_report_id": None,
        "target_report_revision_id": None,
        "target_report_digest": None,
        "target_inventory_revision_id": None,
        "target_onboarding_thread_id": None,
    }
    typed_columns.update(dict(typed or {}))
    columns.update(typed_columns)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO copilot.suggestions (id, customer_id, session_id, "
                "message_id, target_kind, target_run_id, target_hypothesis_id, "
                "target_artifact_id, target_report_id, target_report_revision_id, "
                "target_report_digest, target_inventory_revision_id, "
                "target_onboarding_thread_id, target_ref, body, content_digest, "
                "status, agent_key) VALUES (:id, :c, :s, :m, :kind, "
                "CAST(:target_run_id AS uuid), CAST(:target_hypothesis_id AS uuid), "
                "CAST(:target_artifact_id AS uuid), CAST(:target_report_id AS uuid), "
                "CAST(:target_report_revision_id AS uuid), "
                "CAST(:target_report_digest AS text), "
                "CAST(:target_inventory_revision_id AS uuid), "
                "CAST(:target_onboarding_thread_id AS uuid), CAST(:target_ref AS jsonb), "
                "CAST(:body AS jsonb), :digest, 'PROPOSED', :agent_key)"
            ),
            columns,
        )
    return {
        "id": suggestion_id,
        "digest": digest,
        "sessionId": session_id,
        "messageId": message_id,
    }


def _apply(
    client: TestClient,
    suggestion_id: uuid.UUID,
    digest: str,
    *,
    user: uuid.UUID = ANALYST_A,
    customer: uuid.UUID = CUSTOMER_A,
) -> Any:
    return client.post(
        f"{_base(customer)}/suggestions/{suggestion_id}/apply",
        headers=_headers(user),
        json={"expectedDigest": digest},
    )


def _discard(
    client: TestClient,
    suggestion_id: uuid.UUID,
    digest: str,
    *,
    user: uuid.UUID = ANALYST_A,
    customer: uuid.UUID = CUSTOMER_A,
) -> Any:
    return client.post(
        f"{_base(customer)}/suggestions/{suggestion_id}/discard",
        headers=_headers(user),
        json={"expectedDigest": digest},
    )


def _suggestion_row(engine: Engine, suggestion_id: uuid.UUID) -> dict[str, Any]:
    with engine.connect() as connection:
        row = (
            connection.execute(
                text("SELECT * FROM copilot.suggestions WHERE id = :id"),
                {"id": suggestion_id},
            )
            .mappings()
            .one()
        )
    return dict(row)


def _audit_rows(
    engine: Engine,
    *,
    action: str,
    customer_id: uuid.UUID = CUSTOMER_A,
    object_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    query = "SELECT * FROM governance.audit_events WHERE customer_id = :c AND action = :action"
    params: dict[str, Any] = {"c": customer_id, "action": action}
    if object_id is not None:
        query += " AND object_id = :object_id"
        params["object_id"] = object_id
    query += " ORDER BY occurred_at, id"
    with engine.connect() as connection:
        rows = connection.execute(text(query), params).mappings().all()
    return [dict(row) for row in rows]


def _artifact_rows(engine: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text("SELECT * FROM harness.artifacts WHERE run_id = :run ORDER BY created_at, id"),
                {"run": run_id},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def _gate_rows(engine: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    "SELECT * FROM harness.gate_results WHERE run_id = :run ORDER BY decided_at, id"
                ),
                {"run": run_id},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def _scalar(engine: Engine, sql: str, params: Mapping[str, Any] | None = None) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), dict(params or {})).scalar_one()


def _plan_target_body(
    *,
    plan_id: uuid.UUID,
    plan_digest: str,
    hypothesis_ref: tuple[uuid.UUID, str],
    window_end: str = WIN_END_NEW,
    feasibility: str = "GO",
    requirement_status: str = "available",
) -> tuple[dict[str, Any], dict[str, Any]]:
    target_ref = {
        "runId": None,
        "artifactId": str(plan_id),
        "artifactDigest": plan_digest,
        "hypothesisRef": {
            "artifactId": str(hypothesis_ref[0]),
            "digest": hypothesis_ref[1],
        },
    }
    body = {
        "schemaVersion": 1,
        "runId": None,
        "parentArtifactId": str(plan_id),
        "parentArtifactDigest": plan_digest,
        "plan": {
            "feasibility": feasibility,
            "window": {"start": WIN_START, "end": window_end, "retentionBound": RETENTION_BOUND},
            "requirements": [
                {
                    "code": "synthetic-vpn",
                    "statement": "synthetic-vpn: synthetic-vpn",
                    "status": requirement_status,
                }
            ],
            "telemetryGaps": [],
        },
    }
    return target_ref, body


def _query_suggestion_payload(
    *,
    run_id: uuid.UUID,
    source_artifact_id: uuid.UUID,
    source_artifact_digest: str,
    plan_id: uuid.UUID,
    plan_digest: str,
    hypothesis_ref: tuple[uuid.UUID, str],
    query: str,
    inventory_revision_id: uuid.UUID = INVENTORY_A,
    inventory_digest: str = INVENTORY_DIGEST_A,
) -> tuple[dict[str, Any], dict[str, Any]]:
    target_ref = {
        "runId": str(run_id),
        "sourceArtifactId": str(source_artifact_id),
        "sourceArtifactDigest": source_artifact_digest,
        "inventoryRevisionId": str(inventory_revision_id),
        "inventoryDigest": inventory_digest,
    }
    body = {
        "schemaVersion": 1,
        "runId": str(run_id),
        "parentArtifactId": str(source_artifact_id),
        "planRef": {"artifactId": str(plan_id), "digest": plan_digest},
        "draft": {
            "draftId": "story-1",
            "hypothesisRef": {
                "artifactId": str(hypothesis_ref[0]),
                "digest": hypothesis_ref[1],
            },
            "query": query,
            "queryHash": query_digest(query),
            "mapping": [{"field": "Image", "source": "DETERMINISTIC"}] if "Image" in query else [],
            "staticCheck": "PASS",
            "staticCheckDigest": canonical_digest(
                {
                    "query": query,
                    "status": "PASS",
                    "inventoryRevisionId": str(inventory_revision_id),
                }
            ),
        },
        "reworkRound": 0,
    }
    return target_ref, body


@pytest.fixture(scope="module")
def migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    with engine.connect() as connection:
        head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert head == HEAD_REVISION
    yield engine
    engine.dispose()


@pytest.fixture
def seeded(migrator: Engine) -> Iterator[tuple[Engine, TestClient]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _seed(migrator)
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    try:
        with TestClient(app) as client:
            yield migrator, client
    finally:
        _cleanup(migrator)
        runtime.dispose()


def test_role_matrix_openapi_and_zero_network_tokens() -> None:
    from pathlib import Path

    from app.modules.copilot import policy, suggestions

    assert suggestions.APPLY_ROLES == policy.APPLY_ROLES
    assert {
        "HUNT_HYPOTHESIS": frozenset({"ANALYST"}),
        "HUNT_PLAN": frozenset({"ANALYST"}),
        "QUERY_DRAFT": frozenset({"ANALYST"}),
        "FIELD_MAPPING": frozenset({"CUSTOMER_STEWARD"}),
        "REPORT_DRAFT": frozenset({"REVIEWER"}),
        "MEMORY_CANDIDATE": frozenset({"REVIEWER"}),
        "NOTE": frozenset(policy.COPILOT_CHAT_ROLES),
    } == suggestions.APPLY_ROLES
    assert suggestions.can_apply(("ANALYST",), "HUNT_PLAN") is True
    assert suggestions.can_apply(("REVIEWER",), "HUNT_PLAN") is False
    assert suggestions.can_apply(("ANALYST",), "REPORT_DRAFT") is False
    assert suggestions.can_apply(("CUSTOMER_STEWARD",), "FIELD_MAPPING") is True
    assert suggestions.can_apply(("ANALYST",), "FIELD_MAPPING") is False
    assert suggestions.available_actions(
        ("REVIEWER",), "HUNT_HYPOTHESIS", "PROPOSED", is_owner=True
    ) == ["DISCARD"]
    assert (
        suggestions.available_actions(("REVIEWER",), "HUNT_HYPOTHESIS", "PROPOSED", is_owner=False)
        == []
    )

    app = create_app(build_settings())
    document = app.openapi()
    base = "/api/analyst/v1/customers/{customer_id}/copilot/suggestions/{suggestion_id}"
    apply_op = document["paths"][f"{base}/apply"]["post"]
    discard_op = document["paths"][f"{base}/discard"]["post"]
    for op in (apply_op, discard_op):
        assert op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
            "/CopilotSuggestionOut"
        )
        schema_ref = op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        assert schema_ref.endswith("/CopilotSuggestionDecisionIn")

    root = Path(__file__).resolve().parents[1] / "app" / "modules" / "copilot"
    for name in ("suggestions.py", "adapters.py"):
        source = (root / name).read_text(encoding="utf-8")
        for token in (
            "httpx",
            "requests",
            "urllib",
            "aiohttp",
            "import socket",
            "cloud_model_adapter",
        ):
            assert token not in source, f"{name} must not reference {token}"


@db
def test_hunt_hypothesis_apply_links_h1_queue_atomically(seeded: tuple[Engine, TestClient]) -> None:
    engine, client = seeded
    session_id = _create_copilot_session(engine, owner=ANALYST_A)
    target_ref = {
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
        "runId": str(RUN_H1),
        "hypothesisId": str(HYP_A),
        "hypothesisRevisionId": str(HYP_A_REV),
        "queue": "H1",
    }
    body = {
        "schemaVersion": 1,
        "runId": str(RUN_H1),
        "queue": "H1",
        "hypothesisId": str(HYP_A),
        "hypothesisRevisionId": str(HYP_A_REV),
        "cardDigest": "7" * 64,
        "preview": {
            "techniqueId": "T1059.001",
            "logSourceType": "Linux Auth Logs",
            "statement": "Synthetic PowerShell hunt hypothesis.",
            "admiralty": {"reliability": "B", "credibility": 2},
            "aqlDraft": {"query": LONG_QUERY_2100, "staticCheck": "PASS"},
        },
    }
    suggestion = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=target_ref,
        body=body,
        owner=ANALYST_A,
        session_id=session_id,
        typed={
            "target_run_id": RUN_H1,
            "target_hypothesis_id": HYP_A,
        },
    )
    hyp_before = _scalar(
        engine,
        "SELECT row_to_json(h)::text FROM (SELECT id, revision_id, status, updated_at "
        "FROM hunting.hunt_hypotheses WHERE id = :id) h",
        {"id": HYP_A},
    )
    artifacts_before = len(_artifact_rows(engine, RUN_H1))
    gates_before = len(_gate_rows(engine, RUN_H1))

    with socket_guard():
        response = _apply(client, suggestion["id"], suggestion["digest"])
    assert response.status_code == 200, response.text
    card = response.json()
    assert card["status"] == "APPLIED"
    assert card["appliedBy"] == str(ANALYST_A)
    assert card["appliedAt"] is not None
    assert card["discardedBy"] is None
    assert card["resultRef"] == {
        "kind": "H1_QUEUE",
        "runId": str(RUN_H1),
        "hypothesisId": str(HYP_A),
        "hypothesisRevisionId": str(HYP_A_REV),
        "queue": "H1",
    }
    assert card["availableActions"] == []

    row = _suggestion_row(engine, suggestion["id"])
    assert row["status"] == "APPLIED"
    assert row["result_ref"] == card["resultRef"]
    assert row["content_digest"] == suggestion["digest"]
    hyp_after = _scalar(
        engine,
        "SELECT row_to_json(h)::text FROM (SELECT id, revision_id, status, updated_at "
        "FROM hunting.hunt_hypotheses WHERE id = :id) h",
        {"id": HYP_A},
    )
    assert hyp_after == hyp_before
    assert len(_artifact_rows(engine, RUN_H1)) == artifacts_before
    assert len(_gate_rows(engine, RUN_H1)) == gates_before
    applied_audits = _audit_rows(
        engine, action="COPILOT_SUGGESTION_APPLIED", object_id=suggestion["id"]
    )
    assert len(applied_audits) == 1
    assert applied_audits[0]["payload"]["targetKind"] == "HUNT_HYPOTHESIS"
    assert applied_audits[0]["payload"]["resultRef"] == card["resultRef"]
    assert applied_audits[0]["payload"]["contentDigest"] == suggestion["digest"]

    replay = _apply(client, suggestion["id"], suggestion["digest"])
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"
    assert _suggestion_row(engine, suggestion["id"])["status"] == "APPLIED"
    assert (
        len(_audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=suggestion["id"]))
        == 1
    )

    fresh = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=target_ref,
        body=body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_H1, "target_hypothesis_id": HYP_A},
    )
    wrong = _apply(client, fresh["id"], "0" * 64)
    assert wrong.status_code == 409, wrong.text
    assert wrong.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"
    assert _suggestion_row(engine, fresh["id"])["status"] == "PROPOSED"

    not_h1_ref = dict(target_ref, runId=str(RUN_PLAN))
    not_h1_body = dict(body, runId=str(RUN_PLAN))
    not_h1 = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=not_h1_ref,
        body=not_h1_body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_PLAN, "target_hypothesis_id": HYP_A},
    )
    not_h1_response = _apply(client, not_h1["id"], not_h1["digest"])
    assert not_h1_response.status_code == 409, not_h1_response.text
    assert not_h1_response.json()["code"] == "COPILOT_APPLY_TARGET_NOT_READY"
    assert "run_not_waiting_h1" in not_h1_response.json()["message"]
    assert _suggestion_row(engine, not_h1["id"])["status"] == "PROPOSED"

    missing_ref = dict(target_ref, hypothesisId=None, hypothesisRevisionId=None)
    missing_body = dict(body, hypothesisId=None, hypothesisRevisionId=None)
    missing = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref={k: v for k, v in missing_ref.items() if v is not None},
        body=missing_body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_H1, "target_hypothesis_id": None},
    )
    missing_response = _apply(client, missing["id"], missing["digest"])
    assert missing_response.status_code == 409, missing_response.text
    assert missing_response.json()["code"] == "COPILOT_APPLY_TARGET_NOT_READY"
    assert "card_missing" in missing_response.json()["message"]
    assert _suggestion_row(engine, missing["id"])["status"] == "PROPOSED"


@db
def test_role_matrix_denials_audit_and_non_owner_404(seeded: tuple[Engine, TestClient]) -> None:
    engine, client = seeded
    hyp_target = {
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
        "runId": str(RUN_H1),
        "hypothesisId": str(HYP_A),
        "hypothesisRevisionId": str(HYP_A_REV),
        "queue": "H1",
    }
    hyp_body = {
        "schemaVersion": 1,
        "runId": str(RUN_H1),
        "queue": "H1",
        "hypothesisId": str(HYP_A),
        "hypothesisRevisionId": str(HYP_A_REV),
        "preview": {
            "techniqueId": "T1059.001",
            "logSourceType": "Linux Auth Logs",
            "statement": "Synthetic PowerShell hunt hypothesis.",
            "admiralty": {"reliability": "B", "credibility": 2},
        },
    }
    owned_by_analyst = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=hyp_target,
        body=hyp_body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_H1, "target_hypothesis_id": HYP_A},
    )
    foreign = _apply(client, owned_by_analyst["id"], owned_by_analyst["digest"], user=REVIEWER_A)
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["code"] == "COPILOT_SUGGESTION_NOT_FOUND"
    assert _suggestion_row(engine, owned_by_analyst["id"])["status"] == "PROPOSED"

    reviewer_suggestion = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=hyp_target,
        body=hyp_body,
        owner=REVIEWER_A,
        typed={"target_run_id": RUN_H1, "target_hypothesis_id": HYP_A},
    )
    denied = _apply(
        client, reviewer_suggestion["id"], reviewer_suggestion["digest"], user=REVIEWER_A
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "COPILOT_ROLE_DENIED"
    assert _suggestion_row(engine, reviewer_suggestion["id"])["status"] == "PROPOSED"
    denied_audits = _audit_rows(
        engine, action="COPILOT_APPLY_DENIED", object_id=reviewer_suggestion["id"]
    )
    assert len(denied_audits) == 1
    assert denied_audits[0]["actor_id"] == REVIEWER_A
    assert denied_audits[0]["payload"]["targetKind"] == "HUNT_HYPOTHESIS"
    assert denied_audits[0]["payload"]["reason"] == "role_denied"

    foreign_client = _apply(
        client,
        owned_by_analyst["id"],
        owned_by_analyst["digest"],
        user=REVIEWER_B,
        customer=CUSTOMER_A,
    )
    assert foreign_client.status_code == 404, foreign_client.text
    cross_audits = _audit_rows(
        engine, action="CUSTOMER_ACCESS_DENIED", customer_id=CUSTOMER_A, object_id=None
    )
    # Denial rows carry customer_id NULL; look them up by actor instead.
    with engine.connect() as connection:
        cross_rows = (
            connection.execute(
                text(
                    "SELECT * FROM governance.audit_events WHERE attempted_customer_id = :a "
                    "AND actor_id = :actor AND action = 'CUSTOMER_ACCESS_DENIED'"
                ),
                {"a": CUSTOMER_A, "actor": REVIEWER_B},
            )
            .mappings()
            .all()
        )
    assert len(cross_rows) == 1
    assert cross_audits == []

    field_ref = {
        "uploadId": str(UPLOAD_HUNT),
        "logSourceType": "Linux Auth Logs",
        "inventoryRevisionId": str(INVENTORY_A),
        "inventoryDigest": INVENTORY_DIGEST_A,
        "onboardingThreadId": str(THREAD_HUNT),
    }
    field_body = {
        "schemaVersion": 1,
        "uploadId": str(UPLOAD_HUNT),
        "inventoryRevisionId": str(INVENTORY_A),
        "logSourceType": "Linux Auth Logs",
        "fields": [{"name": "Image", "type": "keyword", "pii": False, "example": "***"}],
        "previewDigest": "e" * 64,
    }
    analyst_field = _insert_suggestion(
        engine,
        target_kind="FIELD_MAPPING",
        target_ref=field_ref,
        body=field_body,
        owner=ANALYST_A,
        typed={
            "target_inventory_revision_id": INVENTORY_A,
            "target_onboarding_thread_id": THREAD_HUNT,
        },
    )
    denied_field = _apply(client, analyst_field["id"], analyst_field["digest"])
    assert denied_field.status_code == 403, denied_field.text
    assert denied_field.json()["code"] == "COPILOT_ROLE_DENIED"
    assert (
        len(_audit_rows(engine, action="COPILOT_APPLY_DENIED", object_id=analyst_field["id"])) == 1
    )

    report_ref = {
        "runId": str(RUN_H3),
        "artifactId": str(art("h3-report")),
        "artifactDigest": _scalar(
            engine, "SELECT digest FROM harness.artifacts WHERE id = :id", {"id": art("h3-report")}
        ),
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "queue": "H3",
    }
    report_body = {
        "schemaVersion": 1,
        "runId": str(RUN_H3),
        "title": "Threat hunt report — SUPPORTED",
        "verdict": "SUPPORTED",
        "coverage": {
            "windowStart": WIN_START,
            "windowEnd": WIN_END,
            "coverageConfirmed": True,
            "plannedWindowCovered": True,
            "allStoriesExecuted": True,
            "dispositionCounts": {"TP": 1, "FP": 0, "BENIGN": 0, "UNDETERMINED": 0},
            "hits": 1,
            "queriesRun": ["story-1"],
            "reasonCodes": [],
        },
        "sectionCount": 1,
        "disclaimer": "DRAFT · 0 доставок",
    }
    analyst_report = _insert_suggestion(
        engine,
        target_kind="REPORT_DRAFT",
        target_ref=report_ref,
        body=report_body,
        owner=ANALYST_A,
        typed={
            "target_run_id": RUN_H3,
            "target_artifact_id": art("h3-report"),
            "target_report_id": REPORT_A,
            "target_report_revision_id": REVISION_A,
            "target_report_digest": DIGEST_A,
        },
    )
    denied_report = _apply(client, analyst_report["id"], analyst_report["digest"])
    assert denied_report.status_code == 403, denied_report.text
    assert denied_report.json()["code"] == "COPILOT_ROLE_DENIED"

    steward_report = _insert_suggestion(
        engine,
        target_kind="REPORT_DRAFT",
        target_ref=report_ref,
        body=report_body,
        owner=STEWARD_A,
        typed={
            "target_run_id": RUN_H3,
            "target_artifact_id": art("h3-report"),
            "target_report_id": REPORT_A,
            "target_report_revision_id": REVISION_A,
            "target_report_digest": DIGEST_A,
        },
    )
    denied_steward = _apply(client, steward_report["id"], steward_report["digest"], user=STEWARD_A)
    assert denied_steward.status_code == 403, denied_steward.text
    assert denied_steward.json()["code"] == "COPILOT_ROLE_DENIED"

    roleless_session = _create_copilot_session(engine, owner=ROLELESS_A)
    roleless = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=hyp_target,
        body=hyp_body,
        owner=ROLELESS_A,
        session_id=roleless_session,
        typed={"target_run_id": RUN_H1, "target_hypothesis_id": HYP_A},
    )
    roleless_discard = _discard(client, roleless["id"], roleless["digest"], user=ROLELESS_A)
    assert roleless_discard.status_code == 403, roleless_discard.text
    assert roleless_discard.json()["code"] == "COPILOT_ROLE_DENIED"
    assert _suggestion_row(engine, roleless["id"])["status"] == "PROPOSED"


@db
def test_discard_changes_only_the_suggestion(seeded: tuple[Engine, TestClient]) -> None:
    engine, client = seeded
    hyp_target = {
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
        "runId": str(RUN_H1),
        "hypothesisId": str(HYP_A),
        "hypothesisRevisionId": str(HYP_A_REV),
        "queue": "H1",
    }
    hyp_body = {
        "schemaVersion": 1,
        "runId": str(RUN_H1),
        "queue": "H1",
        "hypothesisId": str(HYP_A),
        "hypothesisRevisionId": str(HYP_A_REV),
        "preview": {
            "techniqueId": "T1059.001",
            "logSourceType": "Linux Auth Logs",
            "statement": "Synthetic PowerShell hunt hypothesis.",
            "admiralty": {"reliability": "B", "credibility": 2},
        },
    }
    suggestion = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=hyp_target,
        body=hyp_body,
        owner=REVIEWER_A,
        typed={"target_run_id": RUN_H1, "target_hypothesis_id": HYP_A},
    )
    denied = _apply(client, suggestion["id"], suggestion["digest"], user=REVIEWER_A)
    assert denied.status_code == 403, denied.text
    assert _suggestion_row(engine, suggestion["id"])["status"] == "PROPOSED"

    hyp_before = _scalar(
        engine,
        "SELECT row_to_json(h)::text FROM (SELECT id, revision_id, status, updated_at "
        "FROM hunting.hunt_hypotheses WHERE id = :id) h",
        {"id": HYP_A},
    )
    artifacts_before = _artifact_rows(engine, RUN_H1)

    forged = _discard(client, suggestion["id"], "0" * 64, user=REVIEWER_A)
    assert forged.status_code == 409, forged.text
    assert forged.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"
    assert _suggestion_row(engine, suggestion["id"])["status"] == "PROPOSED"

    non_owner = _discard(client, suggestion["id"], suggestion["digest"], user=ANALYST_A2)
    assert non_owner.status_code == 404, non_owner.text
    assert non_owner.json()["code"] == "COPILOT_SUGGESTION_NOT_FOUND"

    response = _discard(client, suggestion["id"], suggestion["digest"], user=REVIEWER_A)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "DISCARDED"
    assert body["discardedBy"] == str(REVIEWER_A)
    assert body["discardedAt"] is not None
    assert body["appliedBy"] is None
    assert body["resultRef"] is None
    assert body["availableActions"] == []

    row = _suggestion_row(engine, suggestion["id"])
    assert row["status"] == "DISCARDED"
    assert row["discarded_by"] == REVIEWER_A
    assert row["applied_by"] is None
    assert row["result_ref"] is None
    hyp_after = _scalar(
        engine,
        "SELECT row_to_json(h)::text FROM (SELECT id, revision_id, status, updated_at "
        "FROM hunting.hunt_hypotheses WHERE id = :id) h",
        {"id": HYP_A},
    )
    assert hyp_after == hyp_before
    assert _artifact_rows(engine, RUN_H1) == artifacts_before
    discarded_audits = _audit_rows(
        engine, action="COPILOT_SUGGESTION_DISCARDED", object_id=suggestion["id"]
    )
    assert len(discarded_audits) == 1
    assert discarded_audits[0]["actor_id"] == REVIEWER_A
    assert discarded_audits[0]["payload"]["targetKind"] == "HUNT_HYPOTHESIS"

    repeat = _discard(client, suggestion["id"], suggestion["digest"], user=REVIEWER_A)
    assert repeat.status_code == 409, repeat.text
    assert repeat.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"
    assert (
        len(_audit_rows(engine, action="COPILOT_SUGGESTION_DISCARDED", object_id=suggestion["id"]))
        == 1
    )

    after_discard_apply = _apply(client, suggestion["id"], suggestion["digest"], user=REVIEWER_A)
    assert after_discard_apply.status_code == 409, after_discard_apply.text
    assert after_discard_apply.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"


@db
def test_hunt_plan_apply_creates_new_proposed_revision_after_g3(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    plan_id = art("plan-active")
    plan_row = next(row for row in _artifact_rows(engine, RUN_PLAN) if row["id"] == plan_id)
    plan_digest = str(plan_row["digest"])
    plan_body = (
        plan_row["body"] if isinstance(plan_row["body"], dict) else json.loads(plan_row["body"])
    )
    hypothesis_ref = (
        plan_body["hypothesisRef"]["artifactId"],
        plan_body["hypothesisRef"]["digest"],
    )
    target_ref, body = _plan_target_body(
        plan_id=plan_id, plan_digest=plan_digest, hypothesis_ref=hypothesis_ref
    )
    target_ref["runId"] = str(RUN_PLAN)
    body["runId"] = str(RUN_PLAN)
    suggestion = _insert_suggestion(
        engine,
        target_kind="HUNT_PLAN",
        target_ref=target_ref,
        body=body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_PLAN, "target_artifact_id": plan_id},
    )
    artifacts_before = {row["id"]: dict(row) for row in _artifact_rows(engine, RUN_PLAN)}

    with socket_guard():
        response = _apply(client, suggestion["id"], suggestion["digest"])
    assert response.status_code == 200, response.text
    card = response.json()
    assert card["status"] == "APPLIED"
    ref = card["resultRef"]
    assert ref["kind"] == "HARNESS_ARTIFACT"
    assert ref["runId"] == str(RUN_PLAN)
    assert ref["stage"] == "S3"
    assert ref["gateOutcome"] == "GO"
    new_artifact_id = uuid.UUID(ref["artifactId"])
    assert new_artifact_id != plan_id
    assert ref["artifactDigest"] != plan_digest

    artifacts_after = {row["id"]: dict(row) for row in _artifact_rows(engine, RUN_PLAN)}
    assert len(artifacts_after) == len(artifacts_before) + 1
    new_row = artifacts_after[new_artifact_id]
    assert new_row["status"] == "PROPOSED"
    assert new_row["artifact_type"] == "HUNT_PLAN"
    assert new_row["stage"] == "S3"
    assert new_row["parent_artifact_id"] == plan_id
    assert new_row["digest"] == ref["artifactDigest"]
    assert new_row["created_by"] == ANALYST_A
    new_body = new_row["body"] if isinstance(new_row["body"], dict) else json.loads(new_row["body"])
    assert new_body["window"]["end"].startswith("2026-12-07T00:00:00")
    # The old artifact is untouched (same status, revision and digest).
    for old_id, old_row in artifacts_before.items():
        assert artifacts_after[old_id]["status"] == old_row["status"]
        assert artifacts_after[old_id]["revision_id"] == old_row["revision_id"]
        assert artifacts_after[old_id]["digest"] == old_row["digest"]
    gates = [g for g in _gate_rows(engine, RUN_PLAN) if g["artifact_id"] == new_artifact_id]
    assert len(gates) == 1
    assert gates[0]["gate"] == "G3"
    assert gates[0]["outcome"] == "GO"
    # The run state is not decided by Copilot: still RUNNING/S3.
    run_status = _scalar(
        engine,
        "SELECT row_to_json(r)::text FROM (SELECT status, current_stage "
        "FROM harness.runs WHERE id = :id) r",
        {"id": RUN_PLAN},
    )
    assert json.loads(run_status) == {"status": "RUNNING", "current_stage": "S3"}
    events = _scalar(
        engine,
        "SELECT count(*) FROM harness.run_events WHERE run_id = :run "
        "AND event_type IN ('ARTIFACT_APPENDED','GATE_RESULT')",
        {"run": RUN_PLAN},
    )
    assert events == 2
    assert (
        len(_audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=suggestion["id"]))
        == 1
    )

    replay = _apply(client, suggestion["id"], suggestion["digest"])
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"

    # A G3 failure (feasibility NO-GO vs inventory) is 409 and writes nothing.
    bad_ref, bad_body = _plan_target_body(
        plan_id=plan_id,
        plan_digest=plan_digest,
        hypothesis_ref=hypothesis_ref,
        window_end="2026-12-06T00:00:00+00:00",
        feasibility="NO-GO",
    )
    bad_ref["runId"] = str(RUN_PLAN)
    bad_body["runId"] = str(RUN_PLAN)
    bad = _insert_suggestion(
        engine,
        target_kind="HUNT_PLAN",
        target_ref=bad_ref,
        body=bad_body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_PLAN, "target_artifact_id": plan_id},
    )
    artifacts_before_bad = len(_artifact_rows(engine, RUN_PLAN))
    gates_before_bad = len(_gate_rows(engine, RUN_PLAN))
    bad_response = _apply(client, bad["id"], bad["digest"])
    assert bad_response.status_code == 409, bad_response.text
    assert bad_response.json()["code"] == "COPILOT_APPLY_TARGET_CONFLICT"
    assert _suggestion_row(engine, bad["id"])["status"] == "PROPOSED"
    assert len(_artifact_rows(engine, RUN_PLAN)) == artifacts_before_bad
    assert len(_gate_rows(engine, RUN_PLAN)) == gates_before_bad
    assert _audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=bad["id"]) == []

    # Unavailable feasibility mismatch (status says missing, inventory says available).
    mismatch_ref, mismatch_body = _plan_target_body(
        plan_id=plan_id,
        plan_digest=plan_digest,
        hypothesis_ref=hypothesis_ref,
        window_end="2026-12-05T00:00:00+00:00",
        requirement_status="missing",
    )
    mismatch_ref["runId"] = str(RUN_PLAN)
    mismatch_body["runId"] = str(RUN_PLAN)
    mismatch = _insert_suggestion(
        engine,
        target_kind="HUNT_PLAN",
        target_ref=mismatch_ref,
        body=mismatch_body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_PLAN, "target_artifact_id": plan_id},
    )
    mismatch_response = _apply(client, mismatch["id"], mismatch["digest"])
    assert mismatch_response.status_code == 409, mismatch_response.text
    assert mismatch_response.json()["code"] == "COPILOT_APPLY_TARGET_CONFLICT"
    assert _suggestion_row(engine, mismatch["id"])["status"] == "PROPOSED"


@db
def test_query_draft_apply_rechecks_aql_pass_only_and_never_executes(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    query_id = art("query-active")
    query_row = next(row for row in _artifact_rows(engine, RUN_QUERY) if row["id"] == query_id)
    query_digest_value = str(query_row["digest"])
    plan_row = next(
        row for row in _artifact_rows(engine, RUN_QUERY) if row["artifact_type"] == "HUNT_PLAN"
    )
    plan_id = plan_row["id"]
    plan_digest = str(plan_row["digest"])
    hypothesis_ref = (art("query-prop"), "4" * 64)

    target_ref, body = _query_suggestion_payload(
        run_id=RUN_QUERY,
        source_artifact_id=query_id,
        source_artifact_digest=query_digest_value,
        plan_id=plan_id,
        plan_digest=plan_digest,
        hypothesis_ref=hypothesis_ref,
        query=NEW_QUERY_TEXT,
    )
    suggestion = _insert_suggestion(
        engine,
        target_kind="QUERY_DRAFT",
        target_ref=target_ref,
        body=body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_QUERY, "target_artifact_id": query_id},
    )
    artifacts_before = {row["id"]: dict(row) for row in _artifact_rows(engine, RUN_QUERY)}

    with socket_guard():
        response = _apply(client, suggestion["id"], suggestion["digest"])
    assert response.status_code == 200, response.text
    ref = response.json()["resultRef"]
    assert ref["kind"] == "HARNESS_ARTIFACT"
    assert ref["runId"] == str(RUN_QUERY)
    assert ref["stage"] == "S4"
    assert ref["gateOutcome"] == "PASS"
    new_id = uuid.UUID(ref["artifactId"])
    assert new_id != query_id
    assert ref["artifactDigest"] != query_digest_value

    artifacts_after = {row["id"]: dict(row) for row in _artifact_rows(engine, RUN_QUERY)}
    assert len(artifacts_after) == len(artifacts_before) + 1
    new_row = artifacts_after[new_id]
    assert new_row["status"] == "PROPOSED"
    assert new_row["artifact_type"] == "QUERY_DRAFT"
    assert new_row["stage"] == "S4"
    assert new_row["parent_artifact_id"] == query_id
    new_body = new_row["body"] if isinstance(new_row["body"], dict) else json.loads(new_row["body"])
    assert new_body["drafts"][0]["query"] == NEW_QUERY_TEXT
    assert new_body["drafts"][0]["queryDigest"] == query_digest(NEW_QUERY_TEXT)
    for old_id, old_row in artifacts_before.items():
        assert artifacts_after[old_id]["digest"] == old_row["digest"]
        assert artifacts_after[old_id]["status"] == old_row["status"]
        assert artifacts_after[old_id]["body"] == old_row["body"]
    gates = [g for g in _gate_rows(engine, RUN_QUERY) if g["artifact_id"] == new_id]
    assert len(gates) == 1
    assert (gates[0]["gate"], gates[0]["outcome"]) == ("G4", "PASS")

    replay = _apply(client, suggestion["id"], suggestion["digest"])
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"

    # FAIL static check (unknown field) is refused with no artifact and no gate.
    bad_ref, bad_body = _query_suggestion_payload(
        run_id=RUN_QUERY,
        source_artifact_id=query_id,
        source_artifact_digest=query_digest_value,
        plan_id=plan_id,
        plan_digest=plan_digest,
        hypothesis_ref=hypothesis_ref,
        query=FAIL_QUERY_TEXT,
    )
    bad = _insert_suggestion(
        engine,
        target_kind="QUERY_DRAFT",
        target_ref=bad_ref,
        body=bad_body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_QUERY, "target_artifact_id": query_id},
    )
    artifacts_before_bad = len(_artifact_rows(engine, RUN_QUERY))
    gates_before_bad = len(_gate_rows(engine, RUN_QUERY))
    with socket_guard():
        bad_response = _apply(client, bad["id"], bad["digest"])
    assert bad_response.status_code == 409, bad_response.text
    assert bad_response.json()["code"] == "COPILOT_APPLY_TARGET_CONFLICT"
    assert (
        "static_check" in bad_response.json()["message"].lower()
        or "aql" in bad_response.json()["message"].lower()
    )
    assert _suggestion_row(engine, bad["id"])["status"] == "PROPOSED"
    assert len(_artifact_rows(engine, RUN_QUERY)) == artifacts_before_bad
    assert len(_gate_rows(engine, RUN_QUERY)) == gates_before_bad
    assert _audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=bad["id"]) == []

    stale_ref, stale_body = _query_suggestion_payload(
        run_id=RUN_QUERY,
        source_artifact_id=query_id,
        source_artifact_digest=query_digest_value,
        plan_id=plan_id,
        plan_digest=plan_digest,
        hypothesis_ref=hypothesis_ref,
        query="SELECT * FROM events WHERE Image = 'cmd'",
        inventory_digest="f" * 64,
    )
    stale = _insert_suggestion(
        engine,
        target_kind="QUERY_DRAFT",
        target_ref=stale_ref,
        body=stale_body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_QUERY, "target_artifact_id": query_id},
    )
    stale_response = _apply(client, stale["id"], stale["digest"])
    assert stale_response.status_code == 409, stale_response.text
    assert stale_response.json()["code"] == "COPILOT_APPLY_TARGET_CONFLICT"
    assert _suggestion_row(engine, stale["id"])["status"] == "PROPOSED"
    assert len(_artifact_rows(engine, RUN_QUERY)) == artifacts_before_bad


@db
def test_field_mapping_apply_uses_onboarding_proposal_and_keeps_self_review_gate(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded

    def field_suggestion(owner: uuid.UUID, upload_id: uuid.UUID) -> dict[str, Any]:
        target_ref = {
            "uploadId": str(upload_id),
            "logSourceType": "Linux Auth Logs",
            "inventoryRevisionId": str(INVENTORY_A),
            "inventoryDigest": INVENTORY_DIGEST_A,
            "onboardingThreadId": str(THREAD_HUNT),
        }
        body = {
            "schemaVersion": 1,
            "uploadId": str(upload_id),
            "inventoryRevisionId": str(INVENTORY_A),
            "logSourceType": "Linux Auth Logs",
            "fields": [{"name": "Image", "type": "keyword", "pii": False, "example": "***"}],
            "previewDigest": "e" * 64,
        }
        return _insert_suggestion(
            engine,
            target_kind="FIELD_MAPPING",
            target_ref=target_ref,
            body=body,
            owner=owner,
            typed={
                "target_inventory_revision_id": INVENTORY_A,
                "target_onboarding_thread_id": THREAD_HUNT,
            },
        )

    failing = field_suggestion(STEWARD_A, UPLOAD_HUNT_FAIL)

    class _FailingPort:
        def propose(self, redacted_excerpt: str, detected_format: str) -> Any:
            raise ServiceUnavailableError("field suggestion port unavailable")

    client.app.state.field_suggestion_port = _FailingPort()
    failed = _apply(client, failing["id"], failing["digest"], user=STEWARD_A)
    client.app.state.field_suggestion_port = None
    assert failed.status_code == 503, failed.text
    assert _suggestion_row(engine, failing["id"])["status"] == "PROPOSED"
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM onboarding.field_suggestions WHERE upload_id = :u",
            {"u": UPLOAD_HUNT_FAIL},
        )
        == 0
    )
    # Happy path: the existing onboarding propose service creates a PROPOSED field suggestion.
    inventory_before = _scalar(
        engine,
        "SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = :c",
        {"c": CUSTOMER_A},
    )
    happy = field_suggestion(STEWARD_A, UPLOAD_HUNT)
    with socket_guard():
        response = _apply(client, happy["id"], happy["digest"], user=STEWARD_A)
    assert response.status_code == 200, response.text
    card = response.json()
    assert card["status"] == "APPLIED"
    ref = card["resultRef"]
    assert ref["kind"] == "ONBOARDING_FIELD_SUGGESTION"
    assert ref["uploadId"] == str(UPLOAD_HUNT)
    assert ref["inventoryRevisionId"] == str(INVENTORY_A)
    onboarding_id = uuid.UUID(ref["onboardingSuggestionId"])
    with engine.connect() as connection:
        field_row = (
            connection.execute(
                text("SELECT * FROM onboarding.field_suggestions WHERE id = :id"),
                {"id": onboarding_id},
            )
            .mappings()
            .one()
        )
    assert field_row["status"] == "PROPOSED"
    assert field_row["upload_id"] == UPLOAD_HUNT
    assert field_row["proposed_by"] == "model"
    assert field_row["created_by"] == STEWARD_A
    assert field_row["suggestion"]["fields"][0]["examples"] == ["***"]
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == inventory_before
    )
    assert len(_audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=happy["id"])) == 1

    replay = _apply(client, happy["id"], happy["digest"], user=STEWARD_A)
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"

    # Self-review: STEWARD+REVIEWER proposes, then tries to decide the same suggestion.
    self_suggestion = field_suggestion(STEWARD_REVIEWER_A, UPLOAD_HUNT_SELF)
    applied_self = _apply(
        client, self_suggestion["id"], self_suggestion["digest"], user=STEWARD_REVIEWER_A
    )
    assert applied_self.status_code == 200, applied_self.text
    onboarding_self_id = uuid.UUID(applied_self.json()["resultRef"]["onboardingSuggestionId"])
    decision_body = {
        "suggestionId": str(onboarding_self_id),
        "expectedRevisionId": str(onboarding_self_id),
        "decision": "ACCEPT",
        "reviewerId": str(STEWARD_REVIEWER_A),
        "rationale": "Synthetic acceptance.",
    }
    self_review = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/onboarding/suggestions/{onboarding_self_id}/decisions",
        headers=_headers(STEWARD_REVIEWER_A),
        json=decision_body,
    )
    assert self_review.status_code == 403, self_review.text
    with engine.connect() as connection:
        self_audit = (
            connection.execute(
                text(
                    "SELECT * FROM governance.audit_events WHERE action = "
                    "'FIELD_SUGGESTION_REVIEW_DENIED' AND object_id = :id"
                ),
                {"id": onboarding_self_id},
            )
            .mappings()
            .all()
        )
    assert len(self_audit) == 1
    assert self_audit[0]["actor_id"] == STEWARD_REVIEWER_A
    with engine.connect() as connection:
        still = connection.execute(
            text("SELECT status FROM onboarding.field_suggestions WHERE id = :id"),
            {"id": onboarding_self_id},
        ).scalar_one()
    assert still == "PROPOSED"
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == inventory_before
    )

    # A different REVIEWER is not the proposer and can decide it.
    decided = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/onboarding/suggestions/{onboarding_self_id}/decisions",
        headers=_headers(REVIEWER_A),
        json=dict(decision_body, reviewerId=str(REVIEWER_A)),
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "ACCEPTED"
    assert decided.json()["reviewerId"] == str(REVIEWER_A)
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == inventory_before + 1
    )


@db
def test_report_and_memory_apply_only_link_h3_queue(seeded: tuple[Engine, TestClient]) -> None:
    engine, client = seeded
    report_id = art("h3-report")
    memory_id = art("h3-memory")
    report_digest = _scalar(
        engine, "SELECT digest FROM harness.artifacts WHERE id = :id", {"id": report_id}
    )
    memory_digest = _scalar(
        engine, "SELECT digest FROM harness.artifacts WHERE id = :id", {"id": memory_id}
    )
    report_target = {
        "runId": str(RUN_H3),
        "artifactId": str(report_id),
        "artifactDigest": report_digest,
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "queue": "H3",
    }
    report_body = {
        "schemaVersion": 1,
        "runId": str(RUN_H3),
        "title": "Threat hunt report — SUPPORTED",
        "verdict": "SUPPORTED",
        "coverage": {
            "windowStart": WIN_START,
            "windowEnd": WIN_END,
            "coverageConfirmed": True,
            "plannedWindowCovered": True,
            "allStoriesExecuted": True,
            "dispositionCounts": {"TP": 1, "FP": 0, "BENIGN": 0, "UNDETERMINED": 0},
            "hits": 1,
            "queriesRun": ["story-1"],
            "reasonCodes": [],
        },
        "sectionCount": 1,
        "disclaimer": "DRAFT · 0 доставок",
    }
    memory_target = {
        "runId": str(RUN_H3),
        "artifactId": str(memory_id),
        "artifactDigest": memory_digest,
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "candidateIndex": 0,
        "queue": "H3",
    }
    memory_body = {
        "schemaVersion": 1,
        "runId": str(RUN_H3),
        "candidateIndex": 0,
        "candidateKind": "CLAIM",
        "statement": "Synthetic memory candidate statement.",
        "statementDigest": canonical_digest({"statement": "Synthetic memory candidate statement."}),
        "retentionDays": 1826,
    }
    typed = {
        "target_run_id": RUN_H3,
        "target_artifact_id": report_id,
        "target_report_id": REPORT_A,
        "target_report_revision_id": REVISION_A,
        "target_report_digest": DIGEST_A,
    }
    report_suggestion = _insert_suggestion(
        engine,
        target_kind="REPORT_DRAFT",
        target_ref=report_target,
        body=report_body,
        owner=REVIEWER_A,
        typed=typed,
    )
    memory_suggestion = _insert_suggestion(
        engine,
        target_kind="MEMORY_CANDIDATE",
        target_ref=memory_target,
        body=memory_body,
        owner=REVIEWER_A,
        typed={**typed, "target_artifact_id": memory_id},
    )
    harness_before = (
        len(_artifact_rows(engine, RUN_H3)),
        len(_gate_rows(engine, RUN_H3)),
    )
    with engine.connect() as connection:
        products_tables = [
            (str(row[0]), str(row[1]))
            for row in connection.execute(
                text(
                    "SELECT table_schema, table_name FROM information_schema.tables "
                    "WHERE table_schema IN ('memory','products') "
                    "AND table_type = 'BASE TABLE' ORDER BY table_schema, table_name"
                )
            ).all()
        ]
        counts_before = {
            f"{schema}.{name}": connection.execute(
                text(f'SELECT count(*) FROM "{schema}"."{name}"')
            ).scalar_one()
            for schema, name in products_tables
        }

    with socket_guard():
        report_response = _apply(
            client, report_suggestion["id"], report_suggestion["digest"], user=REVIEWER_A
        )
        memory_response = _apply(
            client, memory_suggestion["id"], memory_suggestion["digest"], user=REVIEWER_A
        )
    assert report_response.status_code == 200, report_response.text
    assert memory_response.status_code == 200, memory_response.text
    assert report_response.json()["resultRef"] == {
        "kind": "H3_QUEUE",
        "runId": str(RUN_H3),
        "artifactId": str(report_id),
        "artifactDigest": report_digest,
        "queue": "H3",
    }
    memory_ref = memory_response.json()["resultRef"]
    assert memory_ref["kind"] == "H3_QUEUE"
    assert memory_ref["runId"] == str(RUN_H3)
    assert memory_ref["artifactId"] == str(memory_id)
    assert memory_ref["artifactDigest"] == memory_digest
    assert memory_ref["candidateIndex"] == 0
    assert memory_ref["queue"] == "H3"

    assert (
        len(_artifact_rows(engine, RUN_H3)),
        len(_gate_rows(engine, RUN_H3)),
    ) == harness_before
    with engine.connect() as connection:
        counts_after = {
            f"{schema}.{name}": connection.execute(
                text(f'SELECT count(*) FROM "{schema}"."{name}"')
            ).scalar_one()
            for schema, name in products_tables
        }
    assert counts_after == counts_before
    with engine.connect() as connection:
        product_counts = {}
        for table in ("hunt_reports", "hunt_report_revisions", "reports", "report_revisions"):
            exists = connection.execute(
                text(
                    "SELECT 1 FROM information_schema.tables WHERE table_schema = 'products' "
                    "AND table_name = :t"
                ),
                {"t": table},
            ).scalar_one_or_none()
            if exists:
                product_counts[table] = connection.execute(
                    text(f"SELECT count(*) FROM products.{table}")
                ).scalar_one()
    assert all(value == 0 for value in product_counts.values())

    # Repeat Apply -> 409; each Apply wrote exactly one audit row.
    for suggestion in (report_suggestion, memory_suggestion):
        replay = _apply(client, suggestion["id"], suggestion["digest"], user=REVIEWER_A)
        assert replay.status_code == 409, replay.text
        assert replay.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"
        assert (
            len(
                _audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=suggestion["id"])
            )
            == 1
        )

    h1_plan_id = art("h1-plan")
    h1_plan_digest = _scalar(
        engine, "SELECT digest FROM harness.artifacts WHERE id = :id", {"id": h1_plan_id}
    )
    not_ready = _insert_suggestion(
        engine,
        target_kind="REPORT_DRAFT",
        target_ref={
            "runId": str(RUN_H1),
            "artifactId": str(h1_plan_id),
            "artifactDigest": h1_plan_digest,
            "reportId": str(REPORT_A),
            "reportRevisionId": str(REVISION_A),
            "queue": "H3",
        },
        body={**report_body, "runId": str(RUN_H1)},
        owner=REVIEWER_A,
        typed={**typed, "target_run_id": RUN_H1, "target_artifact_id": h1_plan_id},
    )
    not_ready_response = _apply(client, not_ready["id"], not_ready["digest"], user=REVIEWER_A)
    assert not_ready_response.status_code == 409, not_ready_response.text
    assert not_ready_response.json()["code"] == "COPILOT_APPLY_TARGET_NOT_READY"
    assert "run_not_waiting_h3" in not_ready_response.json()["message"]
    assert _suggestion_row(engine, not_ready["id"])["status"] == "PROPOSED"

    stale = _insert_suggestion(
        engine,
        target_kind="REPORT_DRAFT",
        target_ref={**report_target, "artifactDigest": "0" * 64},
        body=report_body,
        owner=REVIEWER_A,
        typed=typed,
    )
    stale_response = _apply(client, stale["id"], stale["digest"], user=REVIEWER_A)
    assert stale_response.status_code == 409, stale_response.text
    assert stale_response.json()["code"] == "COPILOT_APPLY_TARGET_CONFLICT"
    assert _suggestion_row(engine, stale["id"])["status"] == "PROPOSED"

    # REPORT_DRAFT error before H3 must never invoke publish_hunt_report.
    assert all(
        _scalar(engine, f"SELECT count(*) FROM products.{table}") == 0 for table in product_counts
    )


@db
def test_note_apply_writes_human_audit_and_validates_target(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    session_id = _create_copilot_session(engine, owner=ANALYST_A)
    target_ref = {"targetKind": "CLIENT", "targetId": str(session_id)}
    body = {
        "schemaVersion": 1,
        "targetKind": "CLIENT",
        "targetId": str(session_id),
        "text": "Заметка по клиенту",
    }
    suggestion = _insert_suggestion(
        engine,
        target_kind="NOTE",
        target_ref=target_ref,
        body=body,
        owner=ANALYST_A,
        session_id=session_id,
    )
    response = _apply(client, suggestion["id"], suggestion["digest"])
    assert response.status_code == 200, response.text
    card = response.json()
    assert card["status"] == "APPLIED"
    ref = card["resultRef"]
    assert ref["kind"] == "AUDIT_NOTE"
    audit_event_id = uuid.UUID(ref["auditEventId"])
    with engine.connect() as connection:
        event = (
            connection.execute(
                text("SELECT * FROM governance.audit_events WHERE id = :id"),
                {"id": audit_event_id},
            )
            .mappings()
            .one()
        )
    assert event["actor_id"] == ANALYST_A
    assert event["action"] == "COPILOT_NOTE_APPLIED"
    assert event["object_type"] == "copilot_note"
    assert event["object_id"] == suggestion["id"]
    assert event["customer_id"] == CUSTOMER_A
    payload = (
        event["payload"] if isinstance(event["payload"], dict) else json.loads(event["payload"])
    )
    assert payload == {
        "suggestionId": str(suggestion["id"]),
        "targetKind": "CLIENT",
        "targetId": str(session_id),
        "text": "Заметка по клиенту",
        "author": "human",
        "viaAgent": "copilot",
    }
    assert (
        len(_audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=suggestion["id"]))
        == 1
    )

    replay = _apply(client, suggestion["id"], suggestion["digest"])
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"

    missing_session = _create_copilot_session(engine, owner=ANALYST_A)
    missing_ref = {"targetKind": "HARNESS_RUN", "targetId": str(uuid.uuid4())}
    missing_body = {
        "schemaVersion": 1,
        "targetKind": "HARNESS_RUN",
        "targetId": missing_ref["targetId"],
        "text": "Заметка к несуществующему run",
    }
    missing = _insert_suggestion(
        engine,
        target_kind="NOTE",
        target_ref=missing_ref,
        body=missing_body,
        owner=ANALYST_A,
        session_id=missing_session,
    )
    missing_response = _apply(client, missing["id"], missing["digest"])
    assert missing_response.status_code == 404, missing_response.text
    assert missing_response.json()["code"] == "COPILOT_CONTEXT_NOT_FOUND"
    assert _suggestion_row(engine, missing["id"])["status"] == "PROPOSED"
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM governance.audit_events WHERE action = "
            "'COPILOT_NOTE_APPLIED' AND object_id = :id",
            {"id": missing["id"]},
        )
        == 0
    )

    # NOTE is allowed for any chat role (REVIEWER owner) on an existing run.
    reviewer_session = _create_copilot_session(engine, owner=REVIEWER_A)
    run_ref = {"targetKind": "HARNESS_RUN", "targetId": str(RUN_H1)}
    run_body = {
        "schemaVersion": 1,
        "targetKind": "HARNESS_RUN",
        "targetId": str(RUN_H1),
        "text": "Заметка к run H1",
    }
    reviewer_note = _insert_suggestion(
        engine,
        target_kind="NOTE",
        target_ref=run_ref,
        body=run_body,
        owner=REVIEWER_A,
        session_id=reviewer_session,
        typed={"target_run_id": RUN_H1},
    )
    allowed = _apply(client, reviewer_note["id"], reviewer_note["digest"], user=REVIEWER_A)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "APPLIED"
    assert allowed.json()["resultRef"]["kind"] == "AUDIT_NOTE"

    report_ref = {
        "targetKind": "REPORT",
        "targetId": str(REPORT_A),
        "targetDigest": DIGEST_A,
    }
    report_body = {
        "schemaVersion": 1,
        "targetKind": "REPORT",
        "targetId": str(REPORT_A),
        "text": "Заметка к отчёту",
    }
    report_note = _insert_suggestion(
        engine,
        target_kind="NOTE",
        target_ref=report_ref,
        body=report_body,
        owner=ANALYST_A,
        typed={
            "target_report_id": REPORT_A,
            "target_report_revision_id": REVISION_A,
            "target_report_digest": DIGEST_A,
        },
    )
    report_response = _apply(client, report_note["id"], report_note["digest"])
    assert report_response.status_code == 200, report_response.text


@db
def test_self_review_on_existing_h1_and_h3_routes_is_403_and_audited(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    # H1: owner with ANALYST+REVIEWER applies HUNT_HYPOTHESIS, then reviews own run.
    h1_target = {
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
        "runId": str(RUN_H1SELF),
        "hypothesisId": str(HYP_SELF),
        "hypothesisRevisionId": str(HYP_SELF_REV),
        "queue": "H1",
    }
    h1_body = {
        "schemaVersion": 1,
        "runId": str(RUN_H1SELF),
        "queue": "H1",
        "hypothesisId": str(HYP_SELF),
        "hypothesisRevisionId": str(HYP_SELF_REV),
        "preview": {
            "techniqueId": "T1059.001",
            "logSourceType": "Linux Auth Logs",
            "statement": "Synthetic PowerShell hunt hypothesis.",
            "admiralty": {"reliability": "B", "credibility": 2},
        },
    }
    h1_suggestion = _insert_suggestion(
        engine,
        target_kind="HUNT_HYPOTHESIS",
        target_ref=h1_target,
        body=h1_body,
        owner=ANALYST_REVIEWER_A,
        typed={"target_run_id": RUN_H1SELF, "target_hypothesis_id": HYP_SELF},
    )
    applied_h1 = _apply(
        client, h1_suggestion["id"], h1_suggestion["digest"], user=ANALYST_REVIEWER_A
    )
    assert applied_h1.status_code == 200, applied_h1.text
    card_id = art("h1s-card")
    card_digest = _scalar(
        engine, "SELECT digest FROM harness.artifacts WHERE id = :id", {"id": card_id}
    )
    h1_denied = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/runs/{RUN_H1SELF}/h1/decisions",
        headers=_headers(ANALYST_REVIEWER_A),
        json={
            "artifactId": str(card_id),
            "expectedArtifactDigest": card_digest,
            "hypothesisId": str(HYP_SELF),
            "expectedRevisionId": str(HYP_SELF_REV),
            "decision": "ACCEPT",
            "note": "self review attempt",
        },
    )
    assert h1_denied.status_code == 403, h1_denied.text
    with engine.connect() as connection:
        h1_audit = (
            connection.execute(
                text(
                    "SELECT * FROM governance.audit_events WHERE action = "
                    "'HARNESS_SELF_REVIEW_DENIED' AND payload->>'reason' = "
                    "'SELF_REVIEW' AND correlation_id = :run"
                ),
                {"run": str(RUN_H1SELF)},
            )
            .mappings()
            .all()
        )
    assert len(h1_audit) == 1
    assert h1_audit[0]["actor_id"] == ANALYST_REVIEWER_A
    assert _gate_rows(engine, RUN_H1SELF) == []
    assert (
        _scalar(
            engine, "SELECT status FROM hunting.hunt_hypotheses WHERE id = :id", {"id": HYP_SELF}
        )
        == "PROPOSED"
    )

    # H3: owner with REVIEWER applies REPORT_DRAFT, then reviews own run.
    report_id = art("h3s-report")
    report_digest = _scalar(
        engine, "SELECT digest FROM harness.artifacts WHERE id = :id", {"id": report_id}
    )
    h3_target = {
        "runId": str(RUN_H3SELF),
        "artifactId": str(report_id),
        "artifactDigest": report_digest,
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "queue": "H3",
    }
    h3_body = {
        "schemaVersion": 1,
        "runId": str(RUN_H3SELF),
        "title": "Threat hunt report — SUPPORTED",
        "verdict": "SUPPORTED",
        "coverage": {
            "windowStart": WIN_START,
            "windowEnd": WIN_END,
            "coverageConfirmed": True,
            "plannedWindowCovered": True,
            "allStoriesExecuted": True,
            "dispositionCounts": {"TP": 1, "FP": 0, "BENIGN": 0, "UNDETERMINED": 0},
            "hits": 1,
            "queriesRun": ["story-1"],
            "reasonCodes": [],
        },
        "sectionCount": 1,
        "disclaimer": "DRAFT · 0 доставок",
    }
    h3_suggestion = _insert_suggestion(
        engine,
        target_kind="REPORT_DRAFT",
        target_ref=h3_target,
        body=h3_body,
        owner=ANALYST_REVIEWER_A,
        typed={
            "target_run_id": RUN_H3SELF,
            "target_artifact_id": report_id,
            "target_report_id": REPORT_A,
            "target_report_revision_id": REVISION_A,
            "target_report_digest": DIGEST_A,
        },
    )
    applied_h3 = _apply(
        client, h3_suggestion["id"], h3_suggestion["digest"], user=ANALYST_REVIEWER_A
    )
    assert applied_h3.status_code == 200, applied_h3.text
    h3_denied = client.post(
        f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/runs/{RUN_H3SELF}/h3/decisions",
        headers=_headers(ANALYST_REVIEWER_A),
        json={
            "artifactId": str(report_id),
            "expectedArtifactDigest": report_digest,
            "decision": "ACCEPT",
            "note": "self review attempt",
        },
    )
    assert h3_denied.status_code == 403, h3_denied.text
    with engine.connect() as connection:
        h3_audit = (
            connection.execute(
                text(
                    "SELECT * FROM governance.audit_events WHERE action = "
                    "'HARNESS_SELF_REVIEW_DENIED' AND payload->>'reason' = "
                    "'SELF_REVIEW' AND correlation_id = :run"
                ),
                {"run": str(RUN_H3SELF)},
            )
            .mappings()
            .all()
        )
    assert len(h3_audit) == 1
    assert h3_audit[0]["actor_id"] == ANALYST_REVIEWER_A
    assert _gate_rows(engine, RUN_H3SELF) == []
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM memory.records",
        )
        == 0
        if _scalar(
            engine,
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema = 'memory' AND table_name = 'records'",
        )
        else True
    )


@db
def test_failed_cas_rolls_back_target_writes(seeded: tuple[Engine, TestClient]) -> None:
    engine, client = seeded
    from app.modules.copilot import suggestions

    # NOTE target write (audit) happens before the suggestion CAS; force a CAS failure.
    session_id = _create_copilot_session(engine, owner=ANALYST_A)
    note = _insert_suggestion(
        engine,
        target_kind="NOTE",
        target_ref={"targetKind": "CLIENT", "targetId": str(session_id)},
        body={
            "schemaVersion": 1,
            "targetKind": "CLIENT",
            "targetId": str(session_id),
            "text": "Заметка для отката",
        },
        owner=ANALYST_A,
        session_id=session_id,
    )

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise suggestions.CopilotSuggestionConflict("forced CAS failure")

    original = suggestions._finalize_apply
    suggestions._finalize_apply = _boom
    try:
        failed = _apply(client, note["id"], note["digest"])
    finally:
        suggestions._finalize_apply = original
    assert failed.status_code == 409, failed.text
    assert failed.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"
    assert _suggestion_row(engine, note["id"])["status"] == "PROPOSED"
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM governance.audit_events WHERE action = "
            "'COPILOT_NOTE_APPLIED' AND object_id = :id",
            {"id": note["id"]},
        )
        == 0
    )
    assert _audit_rows(engine, action="COPILOT_SUGGESTION_APPLIED", object_id=note["id"]) == []

    # Freeze the patch state: retry without the patch succeeds and writes both rows.
    retried = _apply(client, note["id"], note["digest"])
    assert retried.status_code == 200, retried.text
    assert _suggestion_row(engine, note["id"])["status"] == "APPLIED"
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM governance.audit_events WHERE action = "
            "'COPILOT_NOTE_APPLIED' AND object_id = :id",
            {"id": note["id"]},
        )
        == 1
    )


@db
def test_long_valid_aql_2143_and_2100_chars_produce_suggestions(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    from app.modules.copilot.contracts import build_context_ref

    # QUERY_DRAFT simplify: 2143-char valid AQL must not be rejected by suggestion limits.
    context = build_context_ref(kind="HARNESS_RUN", harnessRunId=RUN_LONG).model_dump(
        mode="json", exclude_none=True
    )
    created = client.post(
        f"{_base()}/sessions",
        headers=_headers(ANALYST_A),
        json={"context": context, "title": "Long AQL"},
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    with socket_guard():
        response = client.post(
            f"{_base()}/sessions/{session_id}/messages",
            headers=_headers(ANALYST_A),
            json={"content": "упрости AQL", "agentKey": "copilot"},
        )
    assert response.status_code == 201, response.text
    payload = response.json()
    assert [call["tool"] for call in payload["toolCalls"]] == ["simplify_aql"]
    query_cards = [item for item in payload["suggestions"] if item["targetKind"] == "QUERY_DRAFT"]
    assert len(query_cards) == 1, payload["assistantMessage"]["content"]
    query_text = query_cards[0]["body"]["draft"]["query"]
    assert query_text == LONG_QUERY_2143
    assert len(query_text) >= 2143
    assert query_cards[0]["body"]["draft"]["staticCheck"] == "PASS"
    applied = _apply(client, uuid.UUID(query_cards[0]["id"]), query_cards[0]["contentDigest"])
    assert applied.status_code == 200, applied.text
    assert applied.json()["resultRef"]["kind"] == "HARNESS_ARTIFACT"
    new_id = uuid.UUID(applied.json()["resultRef"]["artifactId"])
    with engine.connect() as connection:
        new_body = connection.execute(
            text("SELECT body FROM harness.artifacts WHERE id = :id"), {"id": new_id}
        ).scalar_one()
    new_body = new_body if isinstance(new_body, dict) else json.loads(new_body)
    assert new_body["drafts"][0]["query"] == LONG_QUERY_2143

    # HUNT_HYPOTHESIS card with a 2100-char aqlDraft.query keeps its card.
    report_context = build_context_ref(
        kind="REPORT", reportId=REPORT_A, reportRevisionId=REVISION_A, reportDigest=DIGEST_A
    ).model_dump(mode="json", exclude_none=True)
    generated = client.post(
        f"{_base()}/sessions",
        headers=_headers(ANALYST_A),
        json={"context": report_context, "title": "Long hypothesis card"},
    )
    assert generated.status_code == 201, generated.text
    with socket_guard():
        turn = client.post(
            f"{_base()}/sessions/{generated.json()['id']}/messages",
            headers=_headers(ANALYST_A),
            json={"content": "сгенерируй гипотезу по отчёту", "agentKey": "copilot"},
        )
    assert turn.status_code == 201, turn.text
    turn_body = turn.json()
    assert [call["tool"] for call in turn_body["toolCalls"]] == ["generate_hypothesis"]
    cards = [item for item in turn_body["suggestions"] if item["targetKind"] == "HUNT_HYPOTHESIS"]
    assert len(cards) == 1, turn_body["assistantMessage"]["content"]
    aql = cards[0]["body"]["preview"]["aqlDraft"]
    assert aql["query"] == LONG_QUERY_2100
    assert len(aql["query"]) >= 2100


def _http_session(
    client: TestClient,
    context: Mapping[str, Any],
    *,
    user: uuid.UUID = ANALYST_A,
) -> str:
    response = client.post(
        f"{_base()}/sessions",
        headers=_headers(user),
        json={"context": dict(context), "title": "M12 real turn"},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _http_message(
    client: TestClient,
    session_id: str,
    content: str,
    *,
    user: uuid.UUID = ANALYST_A,
) -> dict[str, Any]:
    response = client.post(
        f"{_base()}/sessions/{session_id}/messages",
        headers=_headers(user),
        json={"content": content, "agentKey": "copilot"},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


@db
def test_real_turn_surface_hunt_plan_and_simplify_aql_apply_e2e(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    from app.modules.copilot.contracts import build_context_ref

    context = build_context_ref(kind="HARNESS_RUN", harnessRunId=RUN_H1).model_dump(
        mode="json", exclude_none=True
    )
    session_id = _http_session(client, context)
    artifacts_before = {row["id"]: dict(row) for row in _artifact_rows(engine, RUN_H1)}
    events_before = _scalar(
        engine,
        "SELECT count(*) FROM harness.run_events WHERE run_id = :r",
        {"r": RUN_H1},
    )
    gates_before = _scalar(
        engine,
        "SELECT count(*) FROM harness.gate_results WHERE run_id = :r",
        {"r": RUN_H1},
    )

    # Real H-04 surface_run_artifact turn -> HUNT_PLAN card.
    turn = _http_message(client, session_id, "покажи артефакты")
    assert "surface_run_artifact" in [call["tool"] for call in turn["toolCalls"]]
    plan_cards = [item for item in turn["suggestions"] if item["targetKind"] == "HUNT_PLAN"]
    assert len(plan_cards) == 1, turn["assistantMessage"]["content"]
    plan_card = plan_cards[0]
    plan_artifact_id = art("h1-plan")
    plan_row = artifacts_before[plan_artifact_id]
    # P1-1: the card parent is the S3 artifact it points at, not hypothesisRef.
    assert plan_card["body"]["parentArtifactId"] == str(plan_artifact_id)
    assert plan_card["body"]["parentArtifactDigest"] == str(plan_row["digest"])
    assert plan_card["targetRef"]["artifactId"] == str(plan_artifact_id)

    with socket_guard():
        plan_response = _apply(
            client, uuid.UUID(plan_card["id"]), plan_card["contentDigest"], user=ANALYST_A
        )
    assert plan_response.status_code == 200, plan_response.text
    plan_ref = plan_response.json()["resultRef"]
    assert plan_ref["kind"] == "HARNESS_ARTIFACT"
    assert plan_ref["stage"] == "S3"
    assert plan_ref["gateOutcome"] == "GO"
    new_plan_id = uuid.UUID(plan_ref["artifactId"])
    assert new_plan_id != plan_artifact_id
    artifacts_after_plan = {row["id"]: dict(row) for row in _artifact_rows(engine, RUN_H1)}
    assert len(artifacts_after_plan) == len(artifacts_before) + 1
    new_plan_row = artifacts_after_plan[new_plan_id]
    assert new_plan_row["status"] == "PROPOSED"
    assert new_plan_row["artifact_type"] == "HUNT_PLAN"
    assert new_plan_row["parent_artifact_id"] == plan_artifact_id
    assert new_plan_row["created_by"] == ANALYST_A
    assert new_plan_row["digest"] == plan_ref["artifactDigest"]
    assert artifacts_after_plan[plan_artifact_id]["digest"] == plan_row["digest"]
    assert artifacts_after_plan[plan_artifact_id]["status"] == plan_row["status"]
    assert artifacts_after_plan[plan_artifact_id]["revision_id"] == plan_row["revision_id"]
    assert artifacts_after_plan[plan_artifact_id]["body"] == plan_row["body"]
    plan_gates = [g for g in _gate_rows(engine, RUN_H1) if g["artifact_id"] == new_plan_id]
    assert len(plan_gates) == 1
    assert (plan_gates[0]["gate"], plan_gates[0]["outcome"]) == ("G3", "GO")
    plan_events = json.loads(
        _scalar(
            engine,
            "SELECT coalesce(jsonb_agg(jsonb_build_object('eventType', event_type, "
            "'payload', payload) ORDER BY seq), '[]'::jsonb)::text "
            "FROM harness.run_events WHERE run_id = :r",
            {"r": RUN_H1},
        )
    )
    new_events = [
        item for item in plan_events if item["payload"].get("artifactId") == str(new_plan_id)
    ]
    assert [item["eventType"] for item in new_events] == [
        "ARTIFACT_APPENDED",
        "GATE_RESULT",
    ]
    expected_advance_key = hashlib.sha256(
        f"explicit|copilot:{plan_card['id']}".encode()
    ).hexdigest()
    assert all(item["payload"]["advanceKey"] == expected_advance_key for item in new_events)
    replay_plan = _apply(
        client, uuid.UUID(plan_card["id"]), plan_card["contentDigest"], user=ANALYST_A
    )
    assert replay_plan.status_code == 409, replay_plan.text
    assert replay_plan.json()["code"] == "COPILOT_SUGGESTION_CONFLICT"

    # Real H-04 simplify_aql turn -> QUERY_DRAFT card -> Apply creates a new S4 revision.
    simplify_turn = _http_message(client, session_id, "упрости AQL")
    assert [call["tool"] for call in simplify_turn["toolCalls"]] == ["simplify_aql"]
    query_cards = [
        item for item in simplify_turn["suggestions"] if item["targetKind"] == "QUERY_DRAFT"
    ]
    assert len(query_cards) == 1, simplify_turn["assistantMessage"]["content"]
    query_card = query_cards[0]
    source_id = uuid.UUID(query_card["targetRef"]["sourceArtifactId"])
    source_row = artifacts_after_plan[source_id]
    parent_body = (
        source_row["body"]
        if isinstance(source_row["body"], dict)
        else json.loads(source_row["body"])
    )
    with socket_guard():
        query_response = _apply(
            client, uuid.UUID(query_card["id"]), query_card["contentDigest"], user=ANALYST_A
        )
    assert query_response.status_code == 200, query_response.text
    query_ref = query_response.json()["resultRef"]
    assert query_ref["kind"] == "HARNESS_ARTIFACT"
    assert query_ref["stage"] == "S4"
    assert query_ref["gateOutcome"] == "PASS"
    new_query_id = uuid.UUID(query_ref["artifactId"])
    assert new_query_id != source_id
    artifacts_after_query = {row["id"]: dict(row) for row in _artifact_rows(engine, RUN_H1)}
    assert len(artifacts_after_query) == len(artifacts_before) + 2
    new_query_row = artifacts_after_query[new_query_id]
    assert new_query_row["status"] == "PROPOSED"
    assert new_query_row["artifact_type"] == "QUERY_DRAFT"
    assert new_query_row["parent_artifact_id"] == source_id
    assert new_query_row["created_by"] == ANALYST_A
    assert new_query_row["digest"] == query_ref["artifactDigest"]
    new_query_body = (
        new_query_row["body"]
        if isinstance(new_query_row["body"], dict)
        else json.loads(new_query_row["body"])
    )
    assert new_query_body["drafts"][0]["query"] == QUERY_TEXT
    assert new_query_body["reworkRound"] == parent_body["reworkRound"] + 1
    assert artifacts_after_query[source_id]["digest"] == source_row["digest"]
    assert artifacts_after_query[source_id]["status"] == source_row["status"]
    query_gates = [g for g in _gate_rows(engine, RUN_H1) if g["artifact_id"] == new_query_id]
    assert len(query_gates) == 1
    assert (query_gates[0]["gate"], query_gates[0]["outcome"]) == ("G4", "PASS")
    assert _scalar(
        engine,
        "SELECT count(*) FROM harness.gate_results WHERE run_id = :r",
        {"r": RUN_H1},
    ) == (gates_before + 2)
    assert _scalar(
        engine,
        "SELECT count(*) FROM harness.run_events WHERE run_id = :r",
        {"r": RUN_H1},
    ) == (events_before + 4)


@db
def test_real_turn_other_card_kinds_apply_end_to_end(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    from app.modules.copilot.contracts import build_context_ref

    # HUNT_HYPOTHESIS from real generate_hypothesis turn.
    report_context = build_context_ref(
        kind="REPORT", reportId=REPORT_A, reportRevisionId=REVISION_A, reportDigest=DIGEST_A
    ).model_dump(mode="json", exclude_none=True)
    report_session = _http_session(client, report_context)
    hyp_turn = _http_message(client, report_session, "сгенерируй гипотезу по отчёту")
    assert [call["tool"] for call in hyp_turn["toolCalls"]] == ["generate_hypothesis"]
    hyp_cards = [s for s in hyp_turn["suggestions"] if s["targetKind"] == "HUNT_HYPOTHESIS"]
    assert len(hyp_cards) == 1, hyp_turn["assistantMessage"]["content"]
    hyp_rev_before = _scalar(
        engine,
        "SELECT revision_id FROM hunting.hunt_hypotheses WHERE id = :id",
        {"id": HYP_A},
    )
    hyp_apply = _apply(
        client, uuid.UUID(hyp_cards[0]["id"]), hyp_cards[0]["contentDigest"], user=ANALYST_A
    )
    assert hyp_apply.status_code == 200, hyp_apply.text
    assert hyp_apply.json()["resultRef"]["kind"] == "H1_QUEUE"
    assert hyp_apply.json()["resultRef"]["hypothesisRevisionId"] == str(HYP_A_REV)
    assert (
        _scalar(
            engine,
            "SELECT revision_id FROM hunting.hunt_hypotheses WHERE id = :id",
            {"id": HYP_A},
        )
        == hyp_rev_before
    )

    # REPORT_DRAFT + MEMORY_CANDIDATE from real surface_run_artifact turn (H3).
    h3_context = build_context_ref(kind="HARNESS_RUN", harnessRunId=RUN_H3).model_dump(
        mode="json", exclude_none=True
    )
    h3_session = _http_session(client, h3_context, user=ANALYST_REVIEWER_A)
    h3_turn = _http_message(client, h3_session, "покажи артефакты", user=ANALYST_REVIEWER_A)
    report_cards = [s for s in h3_turn["suggestions"] if s["targetKind"] == "REPORT_DRAFT"]
    memory_cards = [s for s in h3_turn["suggestions"] if s["targetKind"] == "MEMORY_CANDIDATE"]
    assert len(report_cards) == 1 and len(memory_cards) == 1
    memory_before = _scalar(engine, "SELECT count(*) FROM memory.records")
    report_apply = _apply(
        client,
        uuid.UUID(report_cards[0]["id"]),
        report_cards[0]["contentDigest"],
        user=ANALYST_REVIEWER_A,
    )
    assert report_apply.status_code == 200, report_apply.text
    assert report_apply.json()["resultRef"]["kind"] == "H3_QUEUE"
    assert report_apply.json()["resultRef"]["queue"] == "H3"
    assert "candidateIndex" not in report_apply.json()["resultRef"]
    memory_apply = _apply(
        client,
        uuid.UUID(memory_cards[0]["id"]),
        memory_cards[0]["contentDigest"],
        user=ANALYST_REVIEWER_A,
    )
    assert memory_apply.status_code == 200, memory_apply.text
    assert memory_apply.json()["resultRef"]["kind"] == "H3_QUEUE"
    assert memory_apply.json()["resultRef"]["candidateIndex"] == 0
    assert _scalar(engine, "SELECT count(*) FROM memory.records") == memory_before

    # NOTE from real draft_note turn.
    h1_context = build_context_ref(kind="HARNESS_RUN", harnessRunId=RUN_H1).model_dump(
        mode="json", exclude_none=True
    )
    note_session = _http_session(client, h1_context)
    note_turn = _http_message(client, note_session, "заметка: проверить гипотезу")
    assert [call["tool"] for call in note_turn["toolCalls"]] == ["draft_note"]
    note_cards = [s for s in note_turn["suggestions"] if s["targetKind"] == "NOTE"]
    assert len(note_cards) == 1
    note_apply = _apply(
        client, uuid.UUID(note_cards[0]["id"]), note_cards[0]["contentDigest"], user=ANALYST_A
    )
    assert note_apply.status_code == 200, note_apply.text
    note_ref = note_apply.json()["resultRef"]
    assert note_ref["kind"] == "AUDIT_NOTE"
    note_event = _scalar(
        engine,
        "SELECT payload::text FROM governance.audit_events WHERE id = :id",
        {"id": uuid.UUID(note_ref["auditEventId"])},
    )
    note_payload = json.loads(note_event)
    assert note_payload["author"] == "human"
    assert note_payload["targetKind"] == "HARNESS_RUN"
    assert note_payload["targetId"] == str(RUN_H1)

    # FIELD_MAPPING from real draft_field_mapping turn.
    onboarding_context = build_context_ref(
        kind="FIELD_ONBOARDING", onboardingThreadId=THREAD_HUNT
    ).model_dump(mode="json", exclude_none=True)
    onboarding_session = _http_session(client, onboarding_context, user=STEWARD_A)
    mapping_turn = _http_message(client, onboarding_session, "предложи поля", user=STEWARD_A)
    assert [call["tool"] for call in mapping_turn["toolCalls"]] == ["draft_field_mapping"]
    mapping_cards = [s for s in mapping_turn["suggestions"] if s["targetKind"] == "FIELD_MAPPING"]
    assert len(mapping_cards) == 1
    mapping_apply = _apply(
        client,
        uuid.UUID(mapping_cards[0]["id"]),
        mapping_cards[0]["contentDigest"],
        user=STEWARD_A,
    )
    assert mapping_apply.status_code == 200, mapping_apply.text
    assert mapping_apply.json()["resultRef"]["kind"] == "ONBOARDING_FIELD_SUGGESTION"


@db
def test_hunt_plan_apply_accepts_legacy_h04_parent_shape(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    plan_id = art("plan-active")
    plan_row = next(row for row in _artifact_rows(engine, RUN_PLAN) if row["id"] == plan_id)
    plan_digest = str(plan_row["digest"])
    plan_body = (
        plan_row["body"] if isinstance(plan_row["body"], dict) else json.loads(plan_row["body"])
    )
    hypothesis_ref = {
        "artifactId": plan_body["hypothesisRef"]["artifactId"],
        "digest": plan_body["hypothesisRef"]["digest"],
    }
    target_ref = {
        "runId": str(RUN_PLAN),
        "artifactId": str(plan_id),
        "artifactDigest": plan_digest,
        "hypothesisRef": hypothesis_ref,
    }
    body = {
        "schemaVersion": 1,
        "runId": str(RUN_PLAN),
        "parentArtifactId": hypothesis_ref["artifactId"],
        "parentArtifactDigest": hypothesis_ref["digest"],
        "plan": {
            "feasibility": "GO",
            "window": {
                "start": WIN_START,
                "end": WIN_END_NEW,
                "retentionBound": RETENTION_BOUND,
            },
            "requirements": [
                {
                    "code": "synthetic-vpn",
                    "statement": "synthetic-vpn: synthetic-vpn",
                    "status": "available",
                }
            ],
            "telemetryGaps": [],
        },
    }
    legacy = _insert_suggestion(
        engine,
        target_kind="HUNT_PLAN",
        target_ref=target_ref,
        body=body,
        owner=ANALYST_A,
        typed={"target_run_id": RUN_PLAN, "target_artifact_id": plan_id},
    )
    response = _apply(client, legacy["id"], legacy["digest"])
    assert response.status_code == 200, response.text
    ref = response.json()["resultRef"]
    assert ref["kind"] == "HARNESS_ARTIFACT"
    new_id = uuid.UUID(ref["artifactId"])
    assert new_id != plan_id
    new_row = next(row for row in _artifact_rows(engine, RUN_PLAN) if row["id"] == new_id)
    assert new_row["parent_artifact_id"] == plan_id
    assert new_row["status"] == "PROPOSED"
