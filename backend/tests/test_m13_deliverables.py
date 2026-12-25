"""M13 H-04 deliverables read-model and ExportOut source_refs union.

Pure tests pin the OpenAPI additions, the unchanged existing DTOs, the strict
ref union and the zero-network import boundary. Database tests seed two tenants
and drive GET /deliverables, the export list and the unchanged /products routes
against the disposable test database; each test reseeds and cleans its own
synthetic UUID range.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import sessionmaker

from app.core.auth import Identity
from app.core.config import AppEnv
from app.interfaces.analyst_api.analysis_schemas import SourceRefOut
from app.interfaces.analyst_api.export_routes import ExportOut, _export_out
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from app.modules.identity.scope import apply_identity_scope
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0048"
BASE = "/api/analyst/v1"
DELIVERABLES_PATH = f"{BASE}/deliverables"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-00000014a000")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-00000014b000")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-00000014a001")
ANALYST_AB = uuid.UUID("00000000-0000-4000-8000-00000014a002")
ANALYST_NONE = uuid.UUID("00000000-0000-4000-8000-00000014a003")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-00000014b001")

REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000141001")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000141002")
REPORT_REV_A = uuid.UUID("00000000-0000-4000-8000-000000142001")
REPORT_REV_B = uuid.UUID("00000000-0000-4000-8000-000000142002")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000143001")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000143002")
MATCH_REV_A = uuid.UUID("00000000-0000-4000-8000-000000144001")
MATCH_REV_B = uuid.UUID("00000000-0000-4000-8000-000000144002")
PROFILE_REV_A = uuid.UUID("00000000-0000-4000-8000-000000145001")
ANALYSIS_A = uuid.UUID("00000000-0000-4000-8000-000000146001")
HYPOTHESIS_A = uuid.UUID("00000000-0000-4000-8000-000000146002")

BRIEF_A_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000147001")
HUNT_A_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000147002")
INTEL_A_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000147003")
ORPHAN_A_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000147004")
FOREIGN_PTR_A_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000147005")
HUNT_B_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000147011")

BRIEF_A_REV = uuid.UUID("00000000-0000-4000-8000-000000147101")
HUNT_A_REV = uuid.UUID("00000000-0000-4000-8000-000000147102")
INTEL_A_REV = uuid.UUID("00000000-0000-4000-8000-000000147103")
HUNT_B_REV = uuid.UUID("00000000-0000-4000-8000-000000147112")

RUN_A = uuid.UUID("00000000-0000-4000-8000-000000148001")
RUN_A_ORPHAN = uuid.UUID("00000000-0000-4000-8000-000000148002")
RUN_A_FOREIGN = uuid.UUID("00000000-0000-4000-8000-000000148003")
RUN_B = uuid.UUID("00000000-0000-4000-8000-000000148004")

ARTIFACT_A1 = uuid.UUID("00000000-0000-4000-8000-000000149001")
ARTIFACT_A2 = uuid.UUID("00000000-0000-4000-8000-000000149002")
ARTIFACT_B = uuid.UUID("00000000-0000-4000-8000-000000149003")

BAD_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000147006")
BAD_REVISION = uuid.UUID("00000000-0000-4000-8000-000000147106")
RUN_BAD = uuid.UUID("00000000-0000-4000-8000-000000148005")

EXPORT_HUNT_ID = uuid.UUID("00000000-0000-4000-8000-00000014c001")
EXPORT_MIXED_ID = uuid.UUID("00000000-0000-4000-8000-00000014c002")
EXPORT_BRIEF_ID = uuid.UUID("00000000-0000-4000-8000-00000014c003")

REPORT_DIGEST_A = "1" * 64
REPORT_DIGEST_B = "2" * 64
MATCH_DIGEST_A = "3" * 64
MATCH_DIGEST_B = "4" * 64
PROFILE_DIGEST = "5" * 64
BRIEF_DIGEST = "6" * 64
HUNT_DIGEST = "7" * 64
INTEL_DIGEST = "8" * 64
HUNT_B_DIGEST = "9" * 64
ARTIFACT_DIGEST_1 = "a" * 64
ARTIFACT_DIGEST_2 = "b" * 64
ARTIFACT_DIGEST_B = "c" * 64
HYPOTHESIS_DIGEST = "f" * 64

INTEL_REFS: list[dict[str, str]] = [
    {
        "entity": "report",
        "revision_id": str(REPORT_REV_A),
        "digest": REPORT_DIGEST_A,
    },
    {
        "entity": "match",
        "revision_id": str(MATCH_REV_A),
        "digest": MATCH_DIGEST_A,
    },
]
BRIEF_REFS: list[dict[str, str]] = [
    {
        "entity": "report",
        "revision_id": str(REPORT_REV_A),
        "digest": REPORT_DIGEST_A,
    },
    {
        "entity": "profile",
        "revision_id": str(PROFILE_REV_A),
        "digest": PROFILE_DIGEST,
    },
    {
        "entity": "match",
        "revision_id": str(MATCH_REV_A),
        "digest": MATCH_DIGEST_A,
    },
    {
        "entity": "hypothesis",
        "revision_id": str(HYPOTHESIS_A),
        "digest": HYPOTHESIS_DIGEST,
    },
]
# Stored order is deliberately not sorted by artifact id.
HUNT_REFS: list[dict[str, str]] = [
    {"artifactId": str(ARTIFACT_A2), "digest": ARTIFACT_DIGEST_2},
    {"artifactId": str(ARTIFACT_A1), "digest": ARTIFACT_DIGEST_1},
]
HUNT_B_REFS: list[dict[str, str]] = [
    {"artifactId": str(ARTIFACT_B), "digest": ARTIFACT_DIGEST_B},
]
MIXED_REFS: list[dict[str, str]] = [
    {
        "entity": "report",
        "revision_id": str(REPORT_REV_A),
        "digest": REPORT_DIGEST_A,
    },
    {"artifactId": str(ARTIFACT_A1), "digest": ARTIFACT_DIGEST_1},
]

DELIVERABLE_KEYS = {
    "id",
    "customer_id",
    "product_type",
    "hypothesis_id",
    "match_revision_id",
    "harness_run_id",
    "current_revision",
}
DELIVERABLE_REVISION_KEYS = {
    "id",
    "revision_no",
    "title",
    "body",
    "source_refs",
    "content_digest",
    "created_at",
}
EXPORT_OUT_KEYS = {
    "id",
    "product_id",
    "revision_id",
    "content_digest",
    "source_refs",
    "format",
    "actor_id",
    "created_at",
}
PRODUCT_OUT_KEYS = {"id", "customer_id", "hypothesis_id", "current_revision"}

_TRIGGER_TABLES = (
    "products.feedback_triage",
    "products.feedback_tasks",
    "products.deliveries",
    "products.export_artifacts",
    "products.product_revisions",
    "products.products",
    "harness.gate_results",
    "harness.artifacts",
    "harness.run_events",
    "harness.runs",
    "relevance.match_revisions",
    "relevance.matches",
    "governance.audit_events",
    "analysis.hypotheses",
    "analysis.analyses",
    "intelligence.report_revisions",
    "intelligence.reports",
    "customers.profile_revisions",
)

OPERATOR_ONLY_PROPERTIES = {
    "dedupe_key",
    "adapter_key",
    "invoke_count",
    "budget",
    "usage",
    "spend",
    "raw_error",
}

BASE_SCHEMAS: dict[str, dict[str, Any]] = {
    "ProductOut": json.loads(
        '{"additionalProperties": false, "properties": {"current_revision": '
        '{"$ref": "#/components/schemas/ProductRevisionOut"}, "customer_id": '
        '{"format": "uuid", "title": "Customer Id", "type": "string"}, '
        '"hypothesis_id": {"format": "uuid", "title": "Hypothesis Id", '
        '"type": "string"}, "id": {"format": "uuid", "title": "Id", '
        '"type": "string"}}, "required": ["id", "customer_id", "hypothesis_id", '
        '"current_revision"], "title": "ProductOut", "type": "object"}'
    ),
    "ProductRevisionOut": json.loads(
        '{"additionalProperties": false, "properties": {"body": {"title": "Body", '
        '"type": "string"}, "content_digest": {"title": "Content Digest", '
        '"type": "string"}, "created_at": {"format": "date-time", '
        '"title": "Created At", "type": "string"}, "id": {"format": "uuid", '
        '"title": "Id", "type": "string"}, "revision_no": {"title": "Revision No", '
        '"type": "integer"}, "source_refs": {"items": {"$ref": '
        '"#/components/schemas/SourceRefOut"}, "title": "Source Refs", '
        '"type": "array"}, "title": {"title": "Title", "type": "string"}}, '
        '"required": ["id", "revision_no", "title", "body", "source_refs", '
        '"content_digest", "created_at"], "title": "ProductRevisionOut", '
        '"type": "object"}'
    ),
    "SourceRefOut": json.loads(
        '{"additionalProperties": false, "properties": {"digest": {"title": '
        '"Digest", "type": "string"}, "entity": {"enum": ["report", "profile", '
        '"match", "hypothesis"], "title": "Entity", "type": "string"}, '
        '"revision_id": {"title": "Revision Id", "type": "string"}}, '
        '"required": ["entity", "revision_id", "digest"], '
        '"title": "SourceRefOut", "type": "object"}'
    ),
    "ProductDraftRequest": json.loads(
        '{"additionalProperties": false, "properties": {"analysis_id": '
        '{"format": "uuid", "title": "Analysis Id", "type": "string"}, "body": '
        '{"maxLength": 20000, "minLength": 1, "title": "Body", "type": "string"}, '
        '"title": {"maxLength": 300, "minLength": 1, "title": "Title", '
        '"type": "string"}}, "required": ["analysis_id", "title", "body"], '
        '"title": "ProductDraftRequest", "type": "object"}'
    ),
}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _email(user_id: uuid.UUID) -> str:
    return f"m13-deliv-{user_id.hex[-8:]}@example.test"


def _headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User": _email(user_id)}


def _property_names(node: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            names.update(properties)
        for value in node.values():
            names |= _property_names(value)
    elif isinstance(node, list):
        for value in node:
            names |= _property_names(value)
    return names


def _is_nullable_uuid(schema: dict[str, Any]) -> bool:
    variants = schema.get("anyOf", [schema])
    return {"type": "null"} in variants and {
        "format": "uuid",
        "type": "string",
    } in variants


def _union_refs() -> list[dict[str, str]]:
    return [
        {"$ref": "#/components/schemas/SourceRefOut"},
        {"$ref": "#/components/schemas/HarnessArtifactRefOut"},
    ]


def _insert_run(
    connection: Connection,
    *,
    run_id: uuid.UUID,
    customer_id: uuid.UUID,
    user_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
    report_digest: str,
) -> None:
    trigger_ref = {
        "reportId": str(report_id),
        "reportRevisionId": str(report_revision_id),
        "reportDigest": report_digest,
    }
    budget = {
        "maxTokens": 0,
        "maxCost": 0.0,
        "maxToolCalls": 8,
        "maxStages": 12,
    }
    connection.execute(
        text(
            "INSERT INTO harness.runs (id, customer_id, trigger_kind, trigger_ref, "
            "requested_by, status, current_stage, revision_id, idempotency_key, "
            "budget, budget_spent) VALUES "
            "(:id, :customer, 'REPORT_REVISION', CAST(:ref AS jsonb), :by, "
            "'WAITING_HUMAN', 'H3', :rev, :key, CAST(:budget AS jsonb), '{}'::jsonb)"
        ),
        {
            "id": run_id,
            "customer": customer_id,
            "ref": json.dumps(trigger_ref),
            "by": user_id,
            "rev": uuid.uuid4(),
            "key": hashlib.sha256(run_id.bytes).hexdigest(),
            "budget": json.dumps(budget),
        },
    )


def _insert_product(
    connection: Connection,
    *,
    product_id: uuid.UUID,
    customer_id: uuid.UUID,
    product_type: str,
    created_by: uuid.UUID,
    created_at: str,
    hypothesis_id: uuid.UUID | None = None,
    harness_run_id: uuid.UUID | None = None,
    match_revision_id: uuid.UUID | None = None,
) -> None:
    connection.execute(
        text(
            "INSERT INTO products.products (id, customer_id, hypothesis_id, "
            "product_type, harness_run_id, match_revision_id, created_by, "
            "current_revision_id, created_at) VALUES "
            "(:id, :customer, :hypothesis, :ptype, :run, :match_rev, :by, NULL, "
            "CAST(:created AS timestamptz))"
        ),
        {
            "id": product_id,
            "customer": customer_id,
            "hypothesis": hypothesis_id,
            "ptype": product_type,
            "run": harness_run_id,
            "match_rev": match_revision_id,
            "by": created_by,
            "created": created_at,
        },
    )


def _insert_revision(
    connection: Connection,
    *,
    revision_id: uuid.UUID,
    product_id: uuid.UUID,
    customer_id: uuid.UUID,
    title: str,
    body: str,
    refs: list[dict[str, str]],
    content_digest: str,
    created_by: uuid.UUID,
) -> None:
    connection.execute(
        text(
            "INSERT INTO products.product_revisions (id, product_id, customer_id, "
            "revision_no, title, body, source_refs, content_digest, created_by) "
            "VALUES (:id, :product, :customer, 1, :title, :body, "
            "CAST(:refs AS jsonb), :digest, :by)"
        ),
        {
            "id": revision_id,
            "product": product_id,
            "customer": customer_id,
            "title": title,
            "body": body,
            "refs": json.dumps(refs),
            "digest": content_digest,
            "by": created_by,
        },
    )


def _point_product(
    connection: Connection, *, product_id: uuid.UUID, revision_id: uuid.UUID
) -> None:
    connection.execute(
        text(
            "UPDATE products.products SET current_revision_id = :rev WHERE id = :id"
        ),
        {"rev": revision_id, "id": product_id},
    )


def _insert_export_artifact(
    connection: Connection,
    *,
    artifact_id: uuid.UUID,
    customer_id: uuid.UUID,
    product_id: uuid.UUID,
    revision_id: uuid.UUID,
    export_format: str,
    refs: list[dict[str, str]],
    actor_id: uuid.UUID,
    title: str,
    body: str,
) -> str:
    payload = {
        "schema": "product-export/v1",
        "customer_id": str(customer_id),
        "product_id": str(product_id),
        "revision_id": str(revision_id),
        "revision_no": 1,
        "title": title,
        "body": body,
        "format": export_format,
        "source_refs": refs,
    }
    digest = canonical_digest(payload)
    connection.execute(
        text(
            "INSERT INTO products.export_artifacts (id, customer_id, product_id, "
            "revision_id, content_digest, format, actor_id, payload) VALUES "
            "(:id, :customer, :product, :revision, :digest, :format, :actor, "
            "CAST(:payload AS jsonb))"
        ),
        {
            "id": artifact_id,
            "customer": customer_id,
            "product": product_id,
            "revision": revision_id,
            "digest": digest,
            "format": export_format,
            "actor": actor_id,
            "payload": json.dumps(payload),
        },
    )
    return digest


def _cleanup(engine: Engine) -> None:
    params = {
        "a": CUSTOMER_A,
        "b": CUSTOMER_B,
        "u1": ANALYST_A,
        "u2": ANALYST_AB,
        "u3": ANALYST_NONE,
        "u4": ANALYST_B,
        "ra": REPORT_A,
        "rb": REPORT_B,
    }
    with engine.begin() as connection:
        for table in _TRIGGER_TABLES:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = NULL "
                "WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        for table in (
            "products.feedback_triage",
            "products.feedback_tasks",
            "products.deliveries",
            "products.export_artifacts",
            "products.product_revisions",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params
            )
        connection.execute(
            text("DELETE FROM products.products WHERE customer_id IN (:a, :b)"),
            params,
        )
        for table in (
            "harness.gate_results",
            "harness.artifacts",
            "harness.run_events",
            "harness.runs",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params
            )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b) "
                "OR actor_id IN (:u1, :u2, :u3, :u4)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM analysis.hypotheses WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM analysis.analyses WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM customers.profile_revisions WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = NULL, "
                "effective_revision_id = NULL WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM relevance.match_revisions WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM relevance.matches WHERE customer_id IN (:a, :b)"), params
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions "
                "WHERE report_id IN (:ra, :rb)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:ra, :rb)"), params
        )
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b) "
                "OR user_id IN (:u1, :u2, :u3, :u4)"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles WHERE user_id IN (:u1, :u2, :u3, :u4)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:u1, :u2, :u3, :u4)"),
            params,
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"), params
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        for table in reversed(_TRIGGER_TABLES):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _seed(engine: Engine) -> None:
    _cleanup(engine)
    with engine.begin() as connection:
        connection.execute(text(f"SET LOCAL app.migration_head = '{HEAD_REVISION}'"))
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M13 Deliverables Tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, 'M13 Deliverables Tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user_id in (ANALYST_A, ANALYST_AB, ANALYST_NONE, ANALYST_B):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true)"
                ),
                {
                    "id": user_id,
                    "email": _email(user_id),
                    "name": f"m13 deliv {user_id.hex[-4:]}",
                },
            )
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, 'ANALYST')"
                ),
                {"id": user_id},
            )
        for user_id, customer_id in (
            (ANALYST_A, CUSTOMER_A),
            (ANALYST_AB, CUSTOMER_A),
            (ANALYST_AB, CUSTOMER_B),
            (ANALYST_B, CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) VALUES "
                    "(:user, :customer, 'write')"
                ),
                {"user": user_id, "customer": customer_id},
            )

        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:m13-deliv-report-a'), (:b, 'feed:m13-deliv-report-b')"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        for rev_id, report_id, title, digest in (
            (REPORT_REV_A, REPORT_A, "M13 deliv report A", REPORT_DIGEST_A),
            (REPORT_REV_B, REPORT_B, "M13 deliv report B", REPORT_DIGEST_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO intelligence.report_revisions "
                    "(id, report_id, revision_no, title, summary, affected_platforms, "
                    "applicability, sectors, geography, content_digest) VALUES "
                    "(:id, :report, 1, :title, 'Synthetic summary.', "
                    "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                    "ARRAY['Kazakhstan'], :digest)"
                ),
                {
                    "id": rev_id,
                    "report": report_id,
                    "title": title,
                    "digest": digest,
                },
            )
        connection.execute(
            text(
                "INSERT INTO relevance.matches (id, customer_id, report_id) VALUES "
                "(:ma, :ca, :ra), (:mb, :cb, :rb)"
            ),
            {
                "ma": MATCH_A,
                "ca": CUSTOMER_A,
                "ra": REPORT_A,
                "mb": MATCH_B,
                "cb": CUSTOMER_B,
                "rb": REPORT_B,
            },
        )
        for row in (
            {
                "id": MATCH_REV_A,
                "match": MATCH_A,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_A,
                "digest": MATCH_DIGEST_A,
            },
            {
                "id": MATCH_REV_B,
                "match": MATCH_B,
                "customer": CUSTOMER_B,
                "report": REPORT_B,
                "report_rev": REPORT_REV_B,
                "digest": MATCH_DIGEST_B,
            },
        ):
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions "
                    "(id, match_id, customer_id, report_id, report_revision_id, "
                    "profile_revision_id, revision_no, rule_version, outcome, "
                    "rationale, factors, content_digest, actor) VALUES "
                    "(:id, :match, :customer, :report, :report_rev, NULL, 1, "
                    "'relevance-v2', 'MATCH', 'm13 deliv synthetic', '[]'::jsonb, "
                    ":digest, 'system')"
                ),
                row,
            )
        for match_id, revision_id in (
            (MATCH_A, MATCH_REV_A),
            (MATCH_B, MATCH_REV_B),
        ):
            connection.execute(
                text(
                    "UPDATE relevance.matches SET current_revision_id = :rev, "
                    "effective_revision_id = :rev WHERE id = :match"
                ),
                {"rev": revision_id, "match": match_id},
            )
        connection.execute(
            text(
                "INSERT INTO customers.profile_revisions "
                "(id, customer_id, revision_no, content, content_digest) VALUES "
                "(:id, :c, 1, '{}'::jsonb, :digest)"
            ),
            {"id": PROFILE_REV_A, "c": CUSTOMER_A, "digest": PROFILE_DIGEST},
        )
        connection.execute(
            text(
                "INSERT INTO analysis.analyses "
                "(id, customer_id, report_id, match_revision_id, profile_revision_id, "
                "title, created_by) VALUES "
                "(:id, :c, :report, :match_rev, :profile, "
                "'M13 deliv seed analysis', :user)"
            ),
            {
                "id": ANALYSIS_A,
                "c": CUSTOMER_A,
                "report": REPORT_A,
                "match_rev": MATCH_REV_A,
                "profile": PROFILE_REV_A,
                "user": ANALYST_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypotheses "
                "(id, analysis_id, customer_id, author_id, status) VALUES "
                "(:id, :analysis, :c, :user, 'DRAFT')"
            ),
            {
                "id": HYPOTHESIS_A,
                "analysis": ANALYSIS_A,
                "c": CUSTOMER_A,
                "user": ANALYST_A,
            },
        )

        for run_id, customer_id, user_id, report_id, rev_id, digest in (
            (RUN_A, CUSTOMER_A, ANALYST_A, REPORT_A, REPORT_REV_A, REPORT_DIGEST_A),
            (
                RUN_A_ORPHAN,
                CUSTOMER_A,
                ANALYST_A,
                REPORT_A,
                REPORT_REV_A,
                REPORT_DIGEST_A,
            ),
            (
                RUN_A_FOREIGN,
                CUSTOMER_A,
                ANALYST_A,
                REPORT_A,
                REPORT_REV_A,
                REPORT_DIGEST_A,
            ),
            (RUN_B, CUSTOMER_B, ANALYST_B, REPORT_B, REPORT_REV_B, REPORT_DIGEST_B),
        ):
            _insert_run(
                connection,
                run_id=run_id,
                customer_id=customer_id,
                user_id=user_id,
                report_id=report_id,
                report_revision_id=rev_id,
                report_digest=digest,
            )

        _insert_product(
            connection,
            product_id=BRIEF_A_PRODUCT,
            customer_id=CUSTOMER_A,
            product_type="ANALYSIS_BRIEF",
            hypothesis_id=HYPOTHESIS_A,
            created_by=ANALYST_A,
            created_at="2026-01-01T00:00:00+00:00",
        )
        _insert_product(
            connection,
            product_id=HUNT_A_PRODUCT,
            customer_id=CUSTOMER_A,
            product_type="HUNT_REPORT",
            harness_run_id=RUN_A,
            created_by=ANALYST_A,
            created_at="2026-01-03T00:00:00+00:00",
        )
        _insert_product(
            connection,
            product_id=INTEL_A_PRODUCT,
            customer_id=CUSTOMER_A,
            product_type="INTEL_NOTIFICATION",
            match_revision_id=MATCH_REV_A,
            created_by=ANALYST_A,
            created_at="2026-01-03T00:00:00+00:00",
        )
        _insert_product(
            connection,
            product_id=ORPHAN_A_PRODUCT,
            customer_id=CUSTOMER_A,
            product_type="HUNT_REPORT",
            harness_run_id=RUN_A_ORPHAN,
            created_by=ANALYST_A,
            created_at="2026-01-05T00:00:00+00:00",
        )
        _insert_product(
            connection,
            product_id=FOREIGN_PTR_A_PRODUCT,
            customer_id=CUSTOMER_A,
            product_type="HUNT_REPORT",
            harness_run_id=RUN_A_FOREIGN,
            created_by=ANALYST_A,
            created_at="2026-01-06T00:00:00+00:00",
        )
        _insert_product(
            connection,
            product_id=HUNT_B_PRODUCT,
            customer_id=CUSTOMER_B,
            product_type="HUNT_REPORT",
            harness_run_id=RUN_B,
            created_by=ANALYST_B,
            created_at="2026-01-04T00:00:00+00:00",
        )

        _insert_revision(
            connection,
            revision_id=BRIEF_A_REV,
            product_id=BRIEF_A_PRODUCT,
            customer_id=CUSTOMER_A,
            title="M13 brief A",
            body="Synthetic analysis brief body.",
            refs=BRIEF_REFS,
            content_digest=BRIEF_DIGEST,
            created_by=ANALYST_A,
        )
        _insert_revision(
            connection,
            revision_id=HUNT_A_REV,
            product_id=HUNT_A_PRODUCT,
            customer_id=CUSTOMER_A,
            title="M13 hunt A",
            body="Synthetic hunt report body.",
            refs=HUNT_REFS,
            content_digest=HUNT_DIGEST,
            created_by=ANALYST_A,
        )
        _insert_revision(
            connection,
            revision_id=INTEL_A_REV,
            product_id=INTEL_A_PRODUCT,
            customer_id=CUSTOMER_A,
            title="M13 intel A",
            body="Synthetic intel notification body.",
            refs=INTEL_REFS,
            content_digest=INTEL_DIGEST,
            created_by=ANALYST_A,
        )
        _insert_revision(
            connection,
            revision_id=HUNT_B_REV,
            product_id=HUNT_B_PRODUCT,
            customer_id=CUSTOMER_B,
            title="M13 hunt B",
            body="Synthetic hunt B body.",
            refs=HUNT_B_REFS,
            content_digest=HUNT_B_DIGEST,
            created_by=ANALYST_B,
        )
        for product_id, revision_id in (
            (BRIEF_A_PRODUCT, BRIEF_A_REV),
            (HUNT_A_PRODUCT, HUNT_A_REV),
            (INTEL_A_PRODUCT, INTEL_A_REV),
            (HUNT_B_PRODUCT, HUNT_B_REV),
            # A tenant A product pointing at a foreign tenant's revision.
            (FOREIGN_PTR_A_PRODUCT, HUNT_B_REV),
        ):
            _point_product(
                connection, product_id=product_id, revision_id=revision_id
            )


def _add_hunt_product(
    engine: Engine,
    *,
    product_id: uuid.UUID,
    run_id: uuid.UUID,
    revision_id: uuid.UUID,
    refs: list[dict[str, str]],
    digest: str,
    title: str = "Extra hunt product",
    body: str = "Synthetic extra hunt body.",
    created_at: str = "2026-01-07T00:00:00+00:00",
) -> None:
    with engine.begin() as connection:
        _insert_run(
            connection,
            run_id=run_id,
            customer_id=CUSTOMER_A,
            user_id=ANALYST_A,
            report_id=REPORT_A,
            report_revision_id=REPORT_REV_A,
            report_digest=REPORT_DIGEST_A,
        )
        _insert_product(
            connection,
            product_id=product_id,
            customer_id=CUSTOMER_A,
            product_type="HUNT_REPORT",
            harness_run_id=run_id,
            created_by=ANALYST_A,
            created_at=created_at,
        )
        _insert_revision(
            connection,
            revision_id=revision_id,
            product_id=product_id,
            customer_id=CUSTOMER_A,
            title=title,
            body=body,
            refs=refs,
            content_digest=digest,
            created_by=ANALYST_A,
        )
        _point_product(
            connection, product_id=product_id, revision_id=revision_id
        )


def _rows(
    engine: Engine, sql: str, params: dict[str, Any] | None = None
) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


def _scalar(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params or {}).scalar_one()


def _snapshot(engine: Engine) -> dict[str, Any]:
    params = {"a": CUSTOMER_A, "b": CUSTOMER_B}
    snapshot: dict[str, Any] = {}
    for table in (
        "products.products",
        "products.product_revisions",
        "products.export_artifacts",
        "products.deliveries",
        "products.feedback_tasks",
        "products.feedback_triage",
        "governance.audit_events",
        "harness.runs",
    ):
        snapshot[table] = [
            tuple(row)
            for row in _rows(
                engine,
                f"SELECT * FROM {table} WHERE customer_id IN (:a, :b) ORDER BY id",
                params,
            )
        ]
    snapshot["operations.outbox_events"] = _scalar(
        engine, "SELECT count(*) FROM operations.outbox_events"
    )
    return snapshot


def _expected_a_ids() -> list[str]:
    # Same created_at for HUNT_A and INTEL_A; INTEL_A has the larger id.
    return [str(INTEL_A_PRODUCT), str(HUNT_A_PRODUCT), str(BRIEF_A_PRODUCT)]


@pytest.fixture(scope="module")
def migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    with engine.connect() as connection:
        head = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    assert head == HEAD_REVISION
    yield engine
    engine.dispose()


@pytest.fixture
def seeded(migrator: Engine) -> Iterator[tuple[Engine, TestClient]]:
    assert RUNTIME_URL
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


def test_openapi_adds_deliverables_and_export_union() -> None:
    document = create_app(build_settings()).openapi()
    paths = document["paths"]
    schemas = document["components"]["schemas"]

    assert DELIVERABLES_PATH in paths
    operation = paths[DELIVERABLES_PATH]["get"]
    assert set(paths[DELIVERABLES_PATH]) == {"get"}
    assert operation["tags"] == ["deliverables"]
    assert operation.get("parameters", []) == []
    assert operation["responses"]["200"]["content"]["application/json"]["schema"][
        "type"
    ] == "array"
    assert operation["responses"]["200"]["content"]["application/json"]["schema"][
        "items"
    ] == {"$ref": "#/components/schemas/DeliverableOut"}
    for status in (401, 403, 404, 409, 422, 500, 503):
        assert str(status) in operation["responses"], status
        schema = operation["responses"][str(status)]["content"]["application/json"][
            "schema"
        ]
        assert schema == {"$ref": "#/components/schemas/ErrorEnvelope"}

    assert not any(
        path.startswith(f"{BASE}/api/analyst/v1") for path in paths
    ), "the deliverables router prefix was applied twice"

    for name in ("DeliverableOut", "DeliverableRevisionOut", "HarnessArtifactRefOut"):
        assert name in schemas, name

    artifact_schema = schemas["HarnessArtifactRefOut"]
    assert artifact_schema["additionalProperties"] is False
    assert set(artifact_schema["properties"]) == {"artifactId", "digest"}
    assert set(artifact_schema["required"]) == {"artifactId", "digest"}
    assert all(
        prop["type"] == "string" for prop in artifact_schema["properties"].values()
    )

    revision_schema = schemas["DeliverableRevisionOut"]
    assert revision_schema["additionalProperties"] is False
    assert set(revision_schema["properties"]) == DELIVERABLE_REVISION_KEYS
    assert set(revision_schema["required"]) == DELIVERABLE_REVISION_KEYS
    assert revision_schema["properties"]["source_refs"]["items"] == {
        "anyOf": _union_refs()
    }
    assert revision_schema["properties"]["created_at"]["format"] == "date-time"
    assert "created_by" not in revision_schema["properties"]
    assert "product_id" not in revision_schema["properties"]
    assert "customer_id" not in revision_schema["properties"]

    deliverable_schema = schemas["DeliverableOut"]
    assert deliverable_schema["additionalProperties"] is False
    assert set(deliverable_schema["properties"]) == DELIVERABLE_KEYS
    assert set(deliverable_schema["required"]) == DELIVERABLE_KEYS
    assert deliverable_schema["properties"]["product_type"]["enum"] == [
        "ANALYSIS_BRIEF",
        "HUNT_REPORT",
        "INTEL_NOTIFICATION",
    ]
    assert deliverable_schema["properties"]["current_revision"] == {
        "$ref": "#/components/schemas/DeliverableRevisionOut"
    }
    for field in ("hypothesis_id", "match_revision_id", "harness_run_id"):
        assert _is_nullable_uuid(deliverable_schema["properties"][field]), field

    export_schema = schemas["ExportOut"]
    assert set(export_schema["properties"]) == EXPORT_OUT_KEYS
    assert export_schema["properties"]["source_refs"]["items"] == {
        "anyOf": _union_refs()
    }
    assert export_schema["properties"]["format"]["enum"] == ["md", "json"]

    # Existing analyst product routes and their DTOs stay untouched.
    list_products_schema = paths["/api/analyst/v1/products"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    assert list_products_schema["type"] == "array"
    assert list_products_schema["items"] == {
        "$ref": "#/components/schemas/ProductOut"
    }
    assert paths["/api/analyst/v1/products"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"] == {"$ref": "#/components/schemas/ProductOut"}
    assert paths["/api/analyst/v1/products/{product_id}"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"] == {"$ref": "#/components/schemas/ProductOut"}
    for name, frozen in BASE_SCHEMAS.items():
        assert schemas[name] == frozen, f"{name} changed"

    intel_out = schemas["IntelNotificationOut"]
    assert intel_out["additionalProperties"] is False
    assert set(intel_out["properties"]) == {
        "id",
        "customer_id",
        "match_revision_id",
        "product_type",
        "current_revision",
    }
    intel_request = schemas["IntelNotificationRequest"]
    assert intel_request["additionalProperties"] is False
    assert set(intel_request["properties"]) == {"match_revision_id", "title", "body"}

    assert not any(path.startswith("/api/operator") for path in paths)
    assert _property_names(document) & OPERATOR_ONLY_PROPERTIES == set()


def test_new_dtos_forbid_extra_fields_and_union_source_refs() -> None:
    from app.interfaces.analyst_api.analysis_schemas import (
        DeliverableOut,
        DeliverableRevisionOut,
        HarnessArtifactRefOut,
    )

    artifact = {"artifactId": str(ARTIFACT_A1), "digest": ARTIFACT_DIGEST_1}
    source = INTEL_REFS[0]
    valid = {
        "id": str(INTEL_A_PRODUCT),
        "customer_id": str(CUSTOMER_A),
        "product_type": "INTEL_NOTIFICATION",
        "hypothesis_id": None,
        "match_revision_id": str(MATCH_REV_A),
        "harness_run_id": None,
        "current_revision": {
            "id": str(INTEL_A_REV),
            "revision_no": 1,
            "title": "Intel A",
            "body": "Body",
            "source_refs": [source, artifact],
            "content_digest": INTEL_DIGEST,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        },
    }
    parsed = DeliverableOut.model_validate(valid)
    assert isinstance(parsed.current_revision.source_refs[0], SourceRefOut)
    assert isinstance(
        parsed.current_revision.source_refs[1], HarnessArtifactRefOut
    )
    assert parsed.model_dump(mode="json")["current_revision"]["source_refs"] == [
        source,
        artifact,
    ]

    with pytest.raises(ValidationError):
        DeliverableOut.model_validate({**valid, "extra": "forbidden"})
    with pytest.raises(ValidationError):
        DeliverableOut.model_validate({**valid, "product_type": "UNKNOWN"})
    with pytest.raises(ValidationError):
        DeliverableRevisionOut.model_validate(
            {**valid["current_revision"], "created_by": str(ANALYST_A)}
        )
    with pytest.raises(ValidationError):
        DeliverableRevisionOut.model_validate(
            {
                **valid["current_revision"],
                "source_refs": [
                    {
                        "entity": "report",
                        "revision_id": str(REPORT_REV_A),
                        "digest": REPORT_DIGEST_A,
                        "artifactId": str(ARTIFACT_A1),
                    }
                ],
            }
        )
    with pytest.raises(ValidationError):
        HarnessArtifactRefOut.model_validate({**artifact, "entity": "report"})
    with pytest.raises(ValidationError):
        HarnessArtifactRefOut.model_validate({"artifactId": str(ARTIFACT_A1)})


def test_source_refs_mapping_accepts_only_exact_shapes() -> None:
    from app.interfaces.analyst_api.analysis_schemas import HarnessArtifactRefOut
    from app.interfaces.analyst_api.deliverables_routes import _source_refs_out

    source = INTEL_REFS[0]
    artifacts = [
        {"artifactId": str(ARTIFACT_A2), "digest": ARTIFACT_DIGEST_2},
        {"artifactId": str(ARTIFACT_A1), "digest": ARTIFACT_DIGEST_1},
    ]
    mapped = _source_refs_out([source, *artifacts])
    assert [type(item) for item in mapped] == [
        SourceRefOut,
        HarnessArtifactRefOut,
        HarnessArtifactRefOut,
    ]
    assert [item.model_dump() for item in mapped] == [source, *artifacts]

    bad_refs: list[Any] = [
        {
            "entity": "report",
            "revision_id": str(REPORT_REV_A),
            "digest": REPORT_DIGEST_A,
            "artifactId": str(ARTIFACT_A1),
        },
        {**artifacts[0], "entity": "match"},
        {"entity": "report", "revision_id": str(REPORT_REV_A)},
        {"artifactId": str(ARTIFACT_A1)},
        {"entity": "unknown", "revision_id": str(REPORT_REV_A), "digest": "d" * 64},
        "not-a-ref",
        None,
    ]
    for ref in bad_refs:
        with pytest.raises(ValueError):
            _source_refs_out([ref])
        with pytest.raises(ValueError):
            _source_refs_out([source, ref])


def test_export_out_unions_source_refs_and_keeps_analysis_brief_json() -> None:
    from app.interfaces.analyst_api.analysis_schemas import HarnessArtifactRefOut

    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    base_row = {
        "id": EXPORT_HUNT_ID,
        "product_id": HUNT_A_PRODUCT,
        "revision_id": HUNT_A_REV,
        "content_digest": HUNT_DIGEST,
        "format": "json",
        "actor_id": ANALYST_A,
        "created_at": created_at,
    }

    hunt = _export_out({**base_row, "payload": {"source_refs": HUNT_REFS}})
    assert all(isinstance(ref, HarnessArtifactRefOut) for ref in hunt.source_refs)
    assert hunt.model_dump(mode="json")["source_refs"] == HUNT_REFS

    analysis = _export_out({**base_row, "payload": {"source_refs": BRIEF_REFS}})
    assert all(isinstance(ref, SourceRefOut) for ref in analysis.source_refs)
    dumped = analysis.model_dump(mode="json")
    assert set(dumped) == EXPORT_OUT_KEYS
    assert dumped["source_refs"] == BRIEF_REFS
    assert "artifactId" not in json.dumps(dumped, sort_keys=True)

    mixed = _export_out({**base_row, "payload": {"source_refs": MIXED_REFS}})
    assert isinstance(mixed.source_refs[0], SourceRefOut)
    assert isinstance(mixed.source_refs[1], HarnessArtifactRefOut)
    assert mixed.model_dump(mode="json")["source_refs"] == MIXED_REFS

    for bad in (
        [
            {
                "entity": "report",
                "revision_id": str(REPORT_REV_A),
                "digest": REPORT_DIGEST_A,
                "artifactId": str(ARTIFACT_A1),
            }
        ],
        [{"artifactId": str(ARTIFACT_A1)}],
        [
            {
                "entity": "unknown",
                "revision_id": str(REPORT_REV_A),
                "digest": REPORT_DIGEST_A,
            }
        ],
    ):
        with pytest.raises(ValidationError):
            _export_out({**base_row, "payload": {"source_refs": bad}})

    validated = ExportOut.model_validate(hunt.model_dump())
    assert isinstance(validated.source_refs[0], HarnessArtifactRefOut)


def test_service_and_routes_have_zero_network_llm_or_write_imports() -> None:
    backend = Path(__file__).resolve().parents[1]
    paths = (
        backend / "app" / "modules" / "products" / "deliverables.py",
        backend / "app" / "interfaces" / "analyst_api" / "deliverables_routes.py",
    )
    for path in paths:
        assert path.exists(), path

    forbidden_roots = {
        "httpx",
        "requests",
        "urllib",
        "urllib3",
        "aiohttp",
        "socket",
        "http",
        "openai",
        "anthropic",
        "langchain",
        "litellm",
        "ollama",
        "cohere",
        "boto3",
        "botocore",
        "websockets",
        "paramiko",
    }
    forbidden_prefixes = (
        "app.modules.products.release",
        "app.modules.products.delivery",
        "app.modules.products.feedback",
        "app.modules.products.service",
        "app.modules.products.intel_notifications",
        "app.modules.harness",
        "app.modules.hunting",
        "app.modules.copilot",
        "app.modules.memory",
        "app.modules.relevance.engine",
        "app.modules.relevance.service",
        "app.integrations",
    )
    forbidden_calls = {
        "create_export",
        "list_exports",
        "get_export",
        "record_human_delivery",
        "list_deliveries",
        "triage_feedback",
        "complete",
        "chat",
        "invoke",
        "generate",
        "commit",
        "flush",
        "add",
        "delete",
    }
    forbidden_text = (
        "outbox",
        "httpx",
        "aiohttp",
        "requests.",
        "urllib",
        "socket",
        "openai",
        "anthropic",
        "langchain",
        "litellm",
        "create_export",
        "record_human_delivery",
        "triage_feedback",
        "products.release",
        "products.delivery",
        "products.feedback",
        "products.service",
        ".commit(",
        ".flush(",
        ".add(",
    )
    for path in paths:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden_roots, (path.name, alias.name)
                    assert not alias.name.startswith(forbidden_prefixes), (
                        path.name,
                        alias.name,
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                root = module.split(".")[0]
                assert root not in forbidden_roots, (path.name, module)
                assert not module.startswith(forbidden_prefixes), (
                    path.name,
                    module,
                )
                for alias in node.names:
                    full = f"{module}.{alias.name}"
                    assert not full.startswith(forbidden_prefixes), (
                        path.name,
                        full,
                    )
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    name = func.id
                elif isinstance(func, ast.Attribute):
                    name = func.attr
                else:
                    name = ""
                assert name not in forbidden_calls, (path.name, name)
        lowered = source.lower()
        for token in forbidden_text:
            assert token not in lowered, (path.name, token)


@db
def test_deliverables_unifies_three_types_with_anchors_refs_and_order(
    seeded: tuple[Engine, TestClient],
) -> None:
    _engine, client = seeded
    response = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_A))
    assert response.status_code == 200, response.text
    items = response.json()
    assert [item["id"] for item in items] == _expected_a_ids()
    assert all(set(item) == DELIVERABLE_KEYS for item in items)
    assert all(
        set(item["current_revision"]) == DELIVERABLE_REVISION_KEYS for item in items
    )
    by_id = {item["id"]: item for item in items}

    brief = by_id[str(BRIEF_A_PRODUCT)]
    assert brief["customer_id"] == str(CUSTOMER_A)
    assert brief["product_type"] == "ANALYSIS_BRIEF"
    assert brief["hypothesis_id"] == str(HYPOTHESIS_A)
    assert brief["match_revision_id"] is None
    assert brief["harness_run_id"] is None
    assert brief["current_revision"]["id"] == str(BRIEF_A_REV)
    assert brief["current_revision"]["revision_no"] == 1
    assert brief["current_revision"]["title"] == "M13 brief A"
    assert brief["current_revision"]["body"] == "Synthetic analysis brief body."
    assert brief["current_revision"]["source_refs"] == BRIEF_REFS
    assert brief["current_revision"]["content_digest"] == BRIEF_DIGEST

    hunt = by_id[str(HUNT_A_PRODUCT)]
    assert hunt["customer_id"] == str(CUSTOMER_A)
    assert hunt["product_type"] == "HUNT_REPORT"
    assert hunt["hypothesis_id"] is None
    assert hunt["match_revision_id"] is None
    assert hunt["harness_run_id"] == str(RUN_A)
    assert hunt["current_revision"]["id"] == str(HUNT_A_REV)
    assert hunt["current_revision"]["title"] == "M13 hunt A"
    assert hunt["current_revision"]["body"] == "Synthetic hunt report body."
    assert hunt["current_revision"]["source_refs"] == HUNT_REFS
    assert hunt["current_revision"]["content_digest"] == HUNT_DIGEST

    intel = by_id[str(INTEL_A_PRODUCT)]
    assert intel["customer_id"] == str(CUSTOMER_A)
    assert intel["product_type"] == "INTEL_NOTIFICATION"
    assert intel["hypothesis_id"] is None
    assert intel["match_revision_id"] == str(MATCH_REV_A)
    assert intel["harness_run_id"] is None
    assert intel["current_revision"]["id"] == str(INTEL_A_REV)
    assert intel["current_revision"]["title"] == "M13 intel A"
    assert intel["current_revision"]["body"] == "Synthetic intel notification body."
    assert intel["current_revision"]["source_refs"] == INTEL_REFS
    assert intel["current_revision"]["content_digest"] == INTEL_DIGEST

    # HUNT references keep their stored order and exact shape.
    assert [ref["artifactId"] for ref in hunt["current_revision"]["source_refs"]] == [
        str(ARTIFACT_A2),
        str(ARTIFACT_A1),
    ]
    assert all(
        set(ref) == {"entity", "revision_id", "digest"}
        for ref in brief["current_revision"]["source_refs"]
        + intel["current_revision"]["source_refs"]
    )


@db
def test_deliverables_tenant_isolation_multi_tenant_and_exclusions(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded

    own = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_A))
    assert own.status_code == 200, own.text
    assert [item["id"] for item in own.json()] == _expected_a_ids()
    assert all(item["customer_id"] == str(CUSTOMER_A) for item in own.json())

    foreign = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_B))
    assert foreign.status_code == 200, foreign.text
    foreign_items = foreign.json()
    assert [item["id"] for item in foreign_items] == [str(HUNT_B_PRODUCT)]
    assert foreign_items[0]["customer_id"] == str(CUSTOMER_B)
    assert foreign_items[0]["product_type"] == "HUNT_REPORT"
    assert foreign_items[0]["harness_run_id"] == str(RUN_B)
    assert foreign_items[0]["current_revision"]["id"] == str(HUNT_B_REV)
    assert foreign_items[0]["current_revision"]["source_refs"] == HUNT_B_REFS

    # A user with access to both tenants sees exactly both tenants' products.
    combined = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_AB))
    assert combined.status_code == 200, combined.text
    assert [item["id"] for item in combined.json()] == [
        str(HUNT_B_PRODUCT),
        str(INTEL_A_PRODUCT),
        str(HUNT_A_PRODUCT),
        str(BRIEF_A_PRODUCT),
    ]

    empty = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_NONE))
    assert empty.status_code == 200, empty.text
    assert empty.json() == []

    # Missing/foreign current_revision_id products never appear.
    all_a_ids = {item["id"] for item in own.json()}
    assert str(ORPHAN_A_PRODUCT) not in all_a_ids
    assert str(FOREIGN_PTR_A_PRODUCT) not in all_a_ids

    # RLS defense in depth: the runtime role scoped to tenant A never sees B.
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    try:
        with runtime.connect() as connection:
            connection.execute(
                text("SELECT set_config('app.user_id', :uid, true)"),
                {"uid": str(ANALYST_A)},
            )
            connection.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(CUSTOMER_A)},
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM products.products WHERE customer_id = :b"
                    ),
                    {"b": CUSTOMER_B},
                ).scalar_one()
                == 0
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM products.product_revisions "
                        "WHERE customer_id = :b"
                    ),
                    {"b": CUSTOMER_B},
                ).scalar_one()
                == 0
            )
    finally:
        runtime.dispose()
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM products.products WHERE customer_id = :b",
            {"b": CUSTOMER_B},
        )
        == 1
    )


@db
def test_deliverables_one_select_and_routes_are_read_only(
    seeded: tuple[Engine, TestClient],
) -> None:
    from app.modules.products import deliverables as deliverables_service

    engine, client = seeded
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    statements: list[str] = []

    def _capture(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(runtime, "before_cursor_execute", _capture)
    identity = Identity(
        user_id=ANALYST_A,
        email=_email(ANALYST_A),
        display_name="m13 deliv analyst",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )
    try:
        factory = sessionmaker(bind=runtime, expire_on_commit=False)
        with factory() as session, session.begin():
            apply_identity_scope(session, identity)
            statements.clear()
            rows = deliverables_service.list_deliverables(session, identity)
    finally:
        event.remove(runtime, "before_cursor_execute", _capture)
        runtime.dispose()

    assert len(statements) == 1, statements
    raw_sql = statements[0]
    sql = raw_sql.lstrip().upper()
    assert sql.startswith("SELECT")
    assert "JOIN" in sql and "ORDER BY" in sql
    lowered_sql = raw_sql.lower()
    assert "products.products" in lowered_sql
    assert "products.product_revisions" in lowered_sql
    assert [str(row["id"]) for row in rows] == _expected_a_ids()
    assert all(set(row) == DELIVERABLE_KEYS for row in rows)
    assert all(
        set(row["current_revision"]) == DELIVERABLE_REVISION_KEYS for row in rows
    )

    # Empty identity short-circuits without touching the database at all.
    runtime = create_engine(RUNTIME_URL)
    statements.clear()
    event.listen(runtime, "before_cursor_execute", _capture)
    try:
        factory = sessionmaker(bind=runtime, expire_on_commit=False)
        empty_identity = Identity(
            user_id=ANALYST_NONE,
            email=_email(ANALYST_NONE),
            display_name="m13 deliv none",
            roles=("ANALYST",),
            customer_ids=(),
        )
        with factory() as session, session.begin():
            apply_identity_scope(session, empty_identity)
            statements.clear()
            assert deliverables_service.list_deliverables(
                session, empty_identity
            ) == []
    finally:
        event.remove(runtime, "before_cursor_execute", _capture)
        runtime.dispose()
    assert statements == []

    # The HTTP route performs no writes and leaves every row untouched.
    before = _snapshot(engine)
    first = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_A))
    second = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_A))
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json() == second.json()
    assert _snapshot(engine) == before
    assert (
        _scalar(
            engine,
            "SELECT count(*) FROM governance.audit_events WHERE customer_id = :a",
            {"a": CUSTOMER_A},
        )
        == 0
    )


@db
def test_broken_or_mixed_refs_are_not_coerced(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    ok = client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_A))
    assert ok.status_code == 200, ok.text

    hybrid = [
        {
            "entity": "report",
            "revision_id": str(REPORT_REV_A),
            "digest": REPORT_DIGEST_A,
            "artifactId": str(ARTIFACT_A1),
        }
    ]
    _add_hunt_product(
        engine,
        product_id=BAD_PRODUCT,
        run_id=RUN_BAD,
        revision_id=BAD_REVISION,
        refs=hybrid,
        digest="e" * 64,
        title="Broken refs product",
    )
    assert RUNTIME_URL
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    with TestClient(app, raise_server_exceptions=False) as raw_client:
        before = _snapshot(engine)
        response = raw_client.get(DELIVERABLES_PATH, headers=_headers(ANALYST_A))
        assert response.status_code == 500, response.text
        envelope = response.json()
        assert set(envelope) == {"code", "message", "correlation_id"}
        assert envelope["code"] == "INTERNAL"
        assert envelope["message"] == "Internal server error"
        assert envelope["correlation_id"]
        assert "artifactId" not in response.text
        assert "entity" not in response.text
        assert _snapshot(engine) == before


@db
def test_export_out_route_serves_hunt_refs_and_mixed_refs(
    seeded: tuple[Engine, TestClient],
) -> None:
    from app.interfaces.analyst_api.analysis_schemas import HarnessArtifactRefOut

    engine, client = seeded
    with engine.begin() as connection:
        hunt_digest = _insert_export_artifact(
            connection,
            artifact_id=EXPORT_HUNT_ID,
            customer_id=CUSTOMER_A,
            product_id=HUNT_A_PRODUCT,
            revision_id=HUNT_A_REV,
            export_format="json",
            refs=HUNT_REFS,
            actor_id=ANALYST_A,
            title="M13 hunt A",
            body="Synthetic hunt report body.",
        )
        mixed_digest = _insert_export_artifact(
            connection,
            artifact_id=EXPORT_MIXED_ID,
            customer_id=CUSTOMER_A,
            product_id=HUNT_A_PRODUCT,
            revision_id=HUNT_A_REV,
            export_format="md",
            refs=MIXED_REFS,
            actor_id=ANALYST_A,
            title="M13 hunt A",
            body="Synthetic hunt report body.",
        )
        brief_digest = _insert_export_artifact(
            connection,
            artifact_id=EXPORT_BRIEF_ID,
            customer_id=CUSTOMER_A,
            product_id=BRIEF_A_PRODUCT,
            revision_id=BRIEF_A_REV,
            export_format="json",
            refs=BRIEF_REFS,
            actor_id=ANALYST_A,
            title="M13 brief A",
            body="Synthetic analysis brief body.",
        )

    hunt_response = client.get(
        f"{BASE}/products/{HUNT_A_PRODUCT}/exports",
        headers=_headers(ANALYST_A),
    )
    assert hunt_response.status_code == 200, hunt_response.text
    hunt_items = {item["id"]: item for item in hunt_response.json()}
    assert set(hunt_items) == {str(EXPORT_HUNT_ID), str(EXPORT_MIXED_ID)}
    assert all(set(item) == EXPORT_OUT_KEYS for item in hunt_items.values())

    hunt_item = hunt_items[str(EXPORT_HUNT_ID)]
    assert hunt_item["product_id"] == str(HUNT_A_PRODUCT)
    assert hunt_item["revision_id"] == str(HUNT_A_REV)
    assert hunt_item["content_digest"] == hunt_digest
    assert hunt_item["source_refs"] == HUNT_REFS
    assert all(
        set(ref) == {"artifactId", "digest"} for ref in hunt_item["source_refs"]
    )
    hunt_parsed = ExportOut.model_validate(hunt_item)
    assert all(
        isinstance(ref, HarnessArtifactRefOut) for ref in hunt_parsed.source_refs
    )

    mixed_item = hunt_items[str(EXPORT_MIXED_ID)]
    assert mixed_item["content_digest"] == mixed_digest
    assert mixed_item["source_refs"] == MIXED_REFS
    mixed_parsed = ExportOut.model_validate(mixed_item)
    assert isinstance(mixed_parsed.source_refs[0], SourceRefOut)
    assert isinstance(mixed_parsed.source_refs[1], HarnessArtifactRefOut)

    brief_response = client.get(
        f"{BASE}/products/{BRIEF_A_PRODUCT}/exports",
        headers=_headers(ANALYST_A),
    )
    assert brief_response.status_code == 200, brief_response.text
    brief_items = brief_response.json()
    assert len(brief_items) == 1
    brief_item = brief_items[0]
    assert brief_item["id"] == str(EXPORT_BRIEF_ID)
    assert brief_item["content_digest"] == brief_digest
    assert brief_item["source_refs"] == BRIEF_REFS
    assert all(
        isinstance(ref, SourceRefOut)
        for ref in ExportOut.model_validate(brief_item).source_refs
    )
    assert "artifactId" not in json.dumps(brief_item, sort_keys=True)

    # Foreign tenant cannot list either product's artifacts.
    assert (
        client.get(
            f"{BASE}/products/{HUNT_A_PRODUCT}/exports",
            headers=_headers(ANALYST_B),
        ).status_code
        == 404
    )


@db
def test_products_routes_remain_analysis_brief_only(
    seeded: tuple[Engine, TestClient],
) -> None:
    _engine, client = seeded
    listed = client.get(f"{BASE}/products", headers=_headers(ANALYST_A))
    assert listed.status_code == 200, listed.text
    items = listed.json()
    assert [item["id"] for item in items] == [str(BRIEF_A_PRODUCT)]
    assert set(items[0]) == PRODUCT_OUT_KEYS
    assert items[0]["hypothesis_id"] == str(HYPOTHESIS_A)

    detail = client.get(
        f"{BASE}/products/{BRIEF_A_PRODUCT}", headers=_headers(ANALYST_A)
    )
    assert detail.status_code == 200, detail.text
    assert detail.json() == items[0]

    for product_id in (HUNT_A_PRODUCT, INTEL_A_PRODUCT, ORPHAN_A_PRODUCT):
        response = client.get(
            f"{BASE}/products/{product_id}", headers=_headers(ANALYST_A)
        )
        assert response.status_code == 404, (product_id, response.text)
        assert response.json()["code"] == "NOT_FOUND"

    assert (
        client.get(
            f"{BASE}/products/{BRIEF_A_PRODUCT}", headers=_headers(ANALYST_B)
        ).status_code
        == 404
    )
    foreign_list = client.get(f"{BASE}/products", headers=_headers(ANALYST_B))
    assert foreign_list.status_code == 200
    assert foreign_list.json() == []
