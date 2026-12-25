"""M13 H-03 intel notifications API: drafts derived from a match revision.

The pure tests pin the OpenAPI additions, the unchanged existing DTOs and the
zero-network import boundary. Database tests seed two tenants and drive the
three routes through one request transaction per call; each test reseeds and
cleans its own synthetic UUID range.
"""

from __future__ import annotations

import ast
import json
import os
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from app.core.config import AppEnv
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0048"
BASE = "/api/analyst/v1"
PRODUCT_TYPE = "INTEL_NOTIFICATION"
AUDIT_ACTION = "product.intel_notification.draft_created"
INTEL_PATH = "/api/analyst/v1/customers/{customer_id}/intel-notifications"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-00000013a000")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-00000013b000")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-00000013a001")
ANALYST_A2 = uuid.UUID("00000000-0000-4000-8000-00000013a002")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-00000013b001")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000131001")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000131002")
REPORT_REV_A = uuid.UUID("00000000-0000-4000-8000-000000132001")
REPORT_REV_B = uuid.UUID("00000000-0000-4000-8000-000000132002")
REPORT_REV_MISSING = uuid.UUID("00000000-0000-4000-8000-000000132003")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000133001")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000133002")
MATCH_REV_A_MATCH = uuid.UUID("00000000-0000-4000-8000-000000134001")
MATCH_REV_A_NO_MATCH = uuid.UUID("00000000-0000-4000-8000-000000134002")
MATCH_REV_A_UNKNOWN = uuid.UUID("00000000-0000-4000-8000-000000134003")
MATCH_REV_B = uuid.UUID("00000000-0000-4000-8000-000000134004")
MATCH_REV_NO_META = uuid.UUID("00000000-0000-4000-8000-000000134005")
MATCH_REV_BAD_DIGEST = uuid.UUID("00000000-0000-4000-8000-000000134006")
PROFILE_REV_A = uuid.UUID("00000000-0000-4000-8000-000000135001")
ANALYSIS_A = uuid.UUID("00000000-0000-4000-8000-000000136001")
HYPOTHESIS_A = uuid.UUID("00000000-0000-4000-8000-000000136002")
NON_INTEL_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000137001")
NON_INTEL_REV = uuid.UUID("00000000-0000-4000-8000-000000137002")

REPORT_DIGEST_A = "a" * 64
REPORT_DIGEST_B = "b" * 64
REPORT_DIGEST_F = "f" * 64
MATCH_DIGEST_MATCH = "c" * 64
MATCH_DIGEST_NO_MATCH = "d" * 64
MATCH_DIGEST_UNKNOWN = "e" * 64
MATCH_DIGEST_B = "1" * 64
MATCH_DIGEST_NO_META = "7" * 64
MATCH_DIGEST_BAD = "z" * 64
PROFILE_DIGEST = "2" * 64
NON_INTEL_DIGEST = "3" * 64

_ALEMBIC_TRIGGER_TABLES = (
    "products.feedback_triage",
    "products.feedback_tasks",
    "products.deliveries",
    "products.export_artifacts",
    "products.product_revisions",
    "products.products",
    "relevance.match_revisions",
    "relevance.matches",
    "governance.audit_events",
    "analysis.hypotheses",
    "intelligence.report_revisions",
    "customers.profile_revisions",
)
_CLEANUP_ORDER = (
    "products.feedback_triage",
    "products.feedback_tasks",
    "products.deliveries",
    "products.export_artifacts",
    "products.product_revisions",
    "products.products",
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
    return f"m13-intel-{user_id.hex[-8:]}@example.test"


def _headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User": _email(user_id)}


def _base(customer: uuid.UUID = CUSTOMER_A) -> str:
    return f"{BASE}/customers/{customer}/intel-notifications"


def _payload(
    match_revision_id: uuid.UUID = MATCH_REV_A_MATCH,
    *,
    title: str = "Intel draft title",
    body: str = "Synthetic notification body",
) -> dict[str, Any]:
    return {
        "match_revision_id": str(match_revision_id),
        "title": title,
        "body": body,
    }


def _post(
    client: TestClient,
    *,
    customer: uuid.UUID = CUSTOMER_A,
    user: uuid.UUID = ANALYST_A,
    match_revision_id: uuid.UUID = MATCH_REV_A_MATCH,
    title: str = "Intel draft title",
    body: str = "Synthetic notification body",
) -> Any:
    return client.post(
        _base(customer),
        headers=_headers(user),
        json=_payload(match_revision_id, title=title, body=body),
    )


def _cleanup(engine: Engine) -> None:
    params = {
        "a": CUSTOMER_A,
        "b": CUSTOMER_B,
        "u1": ANALYST_A,
        "u2": ANALYST_A2,
        "u3": ANALYST_B,
    }
    with engine.begin() as connection:
        for table in _ALEMBIC_TRIGGER_TABLES:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        # Clear the deferred revision pointers before deleting revision rows.
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = NULL "
                "WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        for table in _CLEANUP_ORDER:
            if table == "products.products":
                continue
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params
            )
        connection.execute(
            text("DELETE FROM products.products WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b) "
                "OR actor_id IN (:u1, :u2, :u3)"
            ),
            params,
        )
        # Analysis rows point at both a match revision and a profile revision.
        connection.execute(
            text("DELETE FROM analysis.hypotheses WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM analysis.analyses WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM customers.profile_revisions WHERE customer_id IN (:a, :b)"),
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
            {"ra": REPORT_A, "rb": REPORT_B},
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:ra, :rb)"),
            {"ra": REPORT_A, "rb": REPORT_B},
        )
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id IN (:u1, :u2, :u3)"),
            params,
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:u1, :u2, :u3)"), params
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"), params
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        for table in reversed(_ALEMBIC_TRIGGER_TABLES):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _seed(engine: Engine) -> None:
    _cleanup(engine)
    with engine.begin() as connection:
        connection.execute(text(f"SET LOCAL app.migration_head = '{HEAD_REVISION}'"))
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M13 Intel Tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, 'M13 Intel Tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user_id, role, customer in (
            (ANALYST_A, "ANALYST", CUSTOMER_A),
            (ANALYST_A2, "ANALYST", CUSTOMER_A),
            (ANALYST_B, "ANALYST", CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true)"
                ),
                {
                    "id": user_id,
                    "email": _email(user_id),
                    "name": f"m13 intel {user_id.hex[-4:]}",
                },
            )
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, :role)"
                ),
                {"id": user_id, "role": role},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) VALUES "
                    "(:id, :customer, 'write')"
                ),
                {"id": user_id, "customer": customer},
            )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:m13-intel-report-a'), (:b, 'feed:m13-intel-report-b')"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        for rev_id, report_id, number, title, digest in (
            (REPORT_REV_A, REPORT_A, 1, "M13 intel report A", REPORT_DIGEST_A),
            (REPORT_REV_MISSING, REPORT_A, 2, "M13 intel report A r2", REPORT_DIGEST_F),
            (REPORT_REV_B, REPORT_B, 1, "M13 intel report B", REPORT_DIGEST_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO intelligence.report_revisions "
                    "(id, report_id, revision_no, title, summary, affected_platforms, "
                    "applicability, sectors, geography, content_digest) VALUES "
                    "(:id, :report, :number, :title, 'Synthetic summary.', "
                    "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                    "ARRAY['Kazakhstan'], :digest)"
                ),
                {
                    "id": rev_id,
                    "report": report_id,
                    "number": number,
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
        revision_rows = [
            {
                "id": MATCH_REV_A_MATCH,
                "match": MATCH_A,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_A,
                "number": 1,
                "outcome": "MATCH",
                "digest": MATCH_DIGEST_MATCH,
            },
            {
                "id": MATCH_REV_A_NO_MATCH,
                "match": MATCH_A,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_A,
                "number": 2,
                "outcome": "NO_MATCH",
                "digest": MATCH_DIGEST_NO_MATCH,
            },
            {
                "id": MATCH_REV_A_UNKNOWN,
                "match": MATCH_A,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_A,
                "number": 3,
                "outcome": "UNKNOWN",
                "digest": MATCH_DIGEST_UNKNOWN,
            },
            {
                "id": MATCH_REV_B,
                "match": MATCH_B,
                "customer": CUSTOMER_B,
                "report": REPORT_B,
                "report_rev": REPORT_REV_B,
                "number": 1,
                "outcome": "NO_MATCH",
                "digest": MATCH_DIGEST_B,
            },
            # SQL fixture for a missing report_revision_meta row: the revision
            # claims tenant A, but its match belongs to tenant B, so the definer
            # projection finds no report revision for tenant A.
            {
                "id": MATCH_REV_NO_META,
                "match": MATCH_B,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_MISSING,
                "number": 2,
                "outcome": "UNKNOWN",
                "digest": MATCH_DIGEST_NO_META,
            },
            # Negative fixture for the 64-hex digest check.
            {
                "id": MATCH_REV_BAD_DIGEST,
                "match": MATCH_A,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_A,
                "number": 4,
                "outcome": "UNKNOWN",
                "digest": MATCH_DIGEST_BAD,
            },
        ]
        for row in revision_rows:
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions "
                    "(id, match_id, customer_id, report_id, report_revision_id, "
                    "profile_revision_id, revision_no, rule_version, outcome, rationale, "
                    "factors, content_digest, actor) VALUES "
                    "(:id, :match, :customer, :report, :report_rev, NULL, :number, "
                    "'relevance-v2', :outcome, 'm13 intel synthetic', '[]'::jsonb, "
                    ":digest, 'system')"
                ),
                row,
            )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = :rev, "
                "effective_revision_id = :rev WHERE id = :match"
            ),
            {"rev": MATCH_REV_A_MATCH, "match": MATCH_A},
        )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = :rev, "
                "effective_revision_id = :rev WHERE id = :match"
            ),
            {"rev": MATCH_REV_B, "match": MATCH_B},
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
                "'M13 intel seed analysis', :user)"
            ),
            {
                "id": ANALYSIS_A,
                "c": CUSTOMER_A,
                "report": REPORT_A,
                "match_rev": MATCH_REV_A_MATCH,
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
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by, current_revision_id) VALUES "
                "(:id, :c, :hyp, 'ANALYSIS_BRIEF', NULL, NULL, :user, NULL)"
            ),
            {
                "id": NON_INTEL_PRODUCT,
                "c": CUSTOMER_A,
                "hyp": HYPOTHESIS_A,
                "user": ANALYST_A,
            },
        )
        non_intel_refs = [
            {
                "entity": "report",
                "revision_id": str(REPORT_REV_A),
                "digest": REPORT_DIGEST_A,
            },
            {
                "entity": "match",
                "revision_id": str(MATCH_REV_A_MATCH),
                "digest": MATCH_DIGEST_MATCH,
            },
        ]
        connection.execute(
            text(
                "INSERT INTO products.product_revisions "
                "(id, product_id, customer_id, revision_no, title, body, source_refs, "
                "content_digest, created_by) VALUES "
                "(:id, :product, :c, 1, 'Seed analysis brief', 'Seed analysis body', "
                "CAST(:refs AS jsonb), :digest, :user)"
            ),
            {
                "id": NON_INTEL_REV,
                "product": NON_INTEL_PRODUCT,
                "c": CUSTOMER_A,
                "refs": json.dumps(non_intel_refs),
                "digest": NON_INTEL_DIGEST,
                "user": ANALYST_A,
            },
        )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = :rev WHERE id = :id"
            ),
            {"rev": NON_INTEL_REV, "id": NON_INTEL_PRODUCT},
        )


def _scalar(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params or {}).scalar_one()


def _rows(
    engine: Engine, sql: str, params: dict[str, Any] | None = None
) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


def _audit_events(
    engine: Engine, product_id: uuid.UUID | str
) -> list[dict[str, Any]]:
    rows = _rows(
        engine,
        "SELECT actor_id, action, object_type, object_id, customer_id, revision_id, "
        "payload FROM governance.audit_events WHERE object_id = :pid "
        "ORDER BY occurred_at, id",
        {"pid": product_id},
    )
    return [
        {
            "actor_id": row[0],
            "action": row[1],
            "object_type": row[2],
            "object_id": row[3],
            "customer_id": row[4],
            "revision_id": row[5],
            "payload": row[6],
        }
        for row in rows
    ]


def _revision_snapshot(
    engine: Engine, product_id: uuid.UUID | str
) -> list[tuple[Any, ...]]:
    return _rows(
        engine,
        "SELECT id, product_id, customer_id, revision_no, title, body, source_refs, "
        "content_digest, created_by, created_at FROM products.product_revisions "
        "WHERE product_id = :pid ORDER BY revision_no",
        {"pid": product_id},
    )


def _expected_refs(match_revision_id: uuid.UUID) -> list[dict[str, str]]:
    match_digest = {
        MATCH_REV_A_MATCH: MATCH_DIGEST_MATCH,
        MATCH_REV_A_NO_MATCH: MATCH_DIGEST_NO_MATCH,
        MATCH_REV_A_UNKNOWN: MATCH_DIGEST_UNKNOWN,
        MATCH_REV_B: MATCH_DIGEST_B,
    }[match_revision_id]
    report_revision = (
        REPORT_REV_B if match_revision_id == MATCH_REV_B else REPORT_REV_A
    )
    report_digest = (
        REPORT_DIGEST_B if match_revision_id == MATCH_REV_B else REPORT_DIGEST_A
    )
    return [
        {
            "entity": "report",
            "revision_id": str(report_revision),
            "digest": report_digest,
        },
        {
            "entity": "match",
            "revision_id": str(match_revision_id),
            "digest": match_digest,
        },
    ]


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


def _worker_app() -> Any:
    return create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )


def test_openapi_adds_intel_notification_contract_and_preserves_base_dtos() -> None:
    document = create_app(build_settings()).openapi()
    paths = document["paths"]
    schemas = document["components"]["schemas"]

    detail_path = f"{INTEL_PATH}/{{notification_id}}"
    assert INTEL_PATH in paths
    assert detail_path in paths
    collection = paths[INTEL_PATH]
    detail = paths[detail_path]
    assert "post" in collection and "get" in collection
    assert "get" in detail

    # A single path prefix, never doubled by include_router.
    assert not any(
        path.startswith(f"{BASE}/api/analyst/v1") for path in paths
    ), "the intel notification router prefix was applied twice"

    for operation in (collection["post"], collection["get"], detail["get"]):
        responses = operation["responses"]
        for status in (401, 403, 404, 409, 422, 500, 503):
            assert str(status) in responses, status
            schema = responses[str(status)]["content"]["application/json"]["schema"]
            assert schema == {"$ref": "#/components/schemas/ErrorEnvelope"}

    post_ok = collection["post"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]
    assert post_ok == {"$ref": "#/components/schemas/IntelNotificationOut"}
    list_ok = collection["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]
    assert list_ok["type"] == "array"
    assert list_ok["items"] == {"$ref": "#/components/schemas/IntelNotificationOut"}
    detail_ok = detail["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]
    assert detail_ok == {"$ref": "#/components/schemas/IntelNotificationOut"}

    request_ref = collection["post"]["requestBody"]["content"]["application/json"][
        "schema"
    ]
    assert request_ref == {"$ref": "#/components/schemas/IntelNotificationRequest"}
    detail_params = {
        param["name"]: param["in"] for param in detail["get"]["parameters"]
    }
    assert detail_params["customer_id"] == "path"
    assert detail_params["notification_id"] == "path"
    assert "intel-notifications" in collection["post"]["tags"]

    request_schema = schemas["IntelNotificationRequest"]
    assert request_schema["additionalProperties"] is False
    assert set(request_schema["properties"]) == {
        "match_revision_id",
        "title",
        "body",
    }
    assert set(request_schema["required"]) == {"match_revision_id", "title", "body"}
    assert request_schema["properties"]["match_revision_id"]["format"] == "uuid"
    assert request_schema["properties"]["title"]["minLength"] == 1
    assert request_schema["properties"]["title"]["maxLength"] == 300
    assert request_schema["properties"]["body"]["minLength"] == 1
    assert request_schema["properties"]["body"]["maxLength"] == 20000

    out_schema = schemas["IntelNotificationOut"]
    assert out_schema["additionalProperties"] is False
    assert set(out_schema["properties"]) == {
        "id",
        "customer_id",
        "match_revision_id",
        "product_type",
        "current_revision",
    }
    assert set(out_schema["required"]) == set(out_schema["properties"])
    product_type_schema = out_schema["properties"]["product_type"]
    assert product_type_schema.get("const") == PRODUCT_TYPE
    assert product_type_schema.get("enum") in (None, [PRODUCT_TYPE])
    assert out_schema["properties"]["current_revision"] == {
        "$ref": "#/components/schemas/ProductRevisionOut"
    }
    assert "hypothesis_id" not in out_schema["properties"]
    assert "harness_run_id" not in out_schema["properties"]

    for name, frozen in BASE_SCHEMAS.items():
        assert schemas[name] == frozen, f"{name} changed"
        assert json.dumps(schemas[name], sort_keys=True) == json.dumps(
            frozen, sort_keys=True
        )

    assert not any(path.startswith("/api/operator") for path in paths)

    def property_names(node: Any) -> set[str]:
        names: set[str] = set()
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                names.update(properties)
            for value in node.values():
                names |= property_names(value)
        elif isinstance(node, list):
            for value in node:
                names |= property_names(value)
        return names

    assert property_names(document) & OPERATOR_ONLY_PROPERTIES == set()


def test_service_and_routes_have_zero_network_llm_release_or_delivery_imports() -> None:
    backend = Path(__file__).resolve().parents[1]
    service_path = backend / "app" / "modules" / "products" / "intel_notifications.py"
    routes_path = (
        backend
        / "app"
        / "interfaces"
        / "analyst_api"
        / "intel_notification_routes.py"
    )
    for path in (service_path, routes_path):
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
    )
    for path in (service_path, routes_path):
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
def test_create_from_match_revision_for_all_outcomes_uses_db_provenance(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, client = seeded
    before_analyses = _scalar(
        migrator_engine,
        "SELECT count(*) FROM analysis.analyses WHERE customer_id = :c",
        {"c": CUSTOMER_A},
    )
    before_hypotheses = _scalar(
        migrator_engine,
        "SELECT count(*) FROM analysis.hypotheses WHERE customer_id = :c",
        {"c": CUSTOMER_A},
    )
    created: list[tuple[dict[str, Any], uuid.UUID]] = []
    for revision_id, outcome in (
        (MATCH_REV_A_MATCH, "MATCH"),
        (MATCH_REV_A_NO_MATCH, "NO_MATCH"),
        (MATCH_REV_A_UNKNOWN, "UNKNOWN"),
    ):
        assert _scalar(
            migrator_engine,
            "SELECT outcome FROM relevance.match_revisions WHERE id = :id",
            {"id": revision_id},
        ) == outcome
        title = f"Intel draft {outcome}"
        body = f"Synthetic notification body for {outcome}."
        response = _post(
            client, match_revision_id=revision_id, title=title, body=body
        )
        assert response.status_code == 200, response.text
        body_json = response.json()
        assert set(body_json) == {
            "id",
            "customer_id",
            "match_revision_id",
            "product_type",
            "current_revision",
        }
        assert body_json["customer_id"] == str(CUSTOMER_A)
        assert body_json["match_revision_id"] == str(revision_id)
        assert body_json["product_type"] == PRODUCT_TYPE
        revision = body_json["current_revision"]
        assert revision["revision_no"] == 1
        assert revision["title"] == title
        assert revision["body"] == body
        refs = _expected_refs(revision_id)
        assert revision["source_refs"] == refs
        assert revision["content_digest"] == canonical_digest(
            {"title": title, "body": body, "source_refs": refs}
        )
        created.append((body_json, revision_id))

        row = _rows(
            migrator_engine,
            "SELECT id, customer_id, hypothesis_id, product_type, harness_run_id, "
            "match_revision_id, created_by, current_revision_id "
            "FROM products.products WHERE id = :id",
            {"id": body_json["id"]},
        )
        assert len(row) == 1
        product = row[0]
        assert product[0] == uuid.UUID(body_json["id"])
        assert product[1] == CUSTOMER_A
        assert product[2] is None
        assert product[3] == PRODUCT_TYPE
        assert product[4] is None
        assert product[5] == revision_id
        assert product[6] == ANALYST_A
        assert product[7] == uuid.UUID(revision["id"])

        stored = _rows(
            migrator_engine,
            "SELECT product_id, customer_id, revision_no, title, body, source_refs, "
            "content_digest, created_by FROM products.product_revisions "
            "WHERE id = :id",
            {"id": revision["id"]},
        )
        assert len(stored) == 1
        stored_rev = stored[0]
        assert stored_rev[0] == uuid.UUID(body_json["id"])
        assert stored_rev[1] == CUSTOMER_A
        assert stored_rev[2] == 1
        assert stored_rev[3] == title
        assert stored_rev[4] == body
        assert stored_rev[5] == refs
        assert stored_rev[6] == revision["content_digest"]
        assert stored_rev[7] == ANALYST_A

        # The seeded ANALYSIS_BRIEF analysis is the only analysis for the MATCH
        # revision; the other outcomes must never gain one through this route.
        assert (
            _scalar(
                migrator_engine,
                "SELECT count(*) FROM analysis.analyses WHERE match_revision_id = :rev",
                {"rev": revision_id},
            )
            == (1 if revision_id == MATCH_REV_A_MATCH else 0)
        )
        assert (
            _scalar(
                migrator_engine,
                "SELECT count(*) FROM products.products "
                "WHERE hypothesis_id IS NOT NULL AND id = :id",
                {"id": body_json["id"]},
            )
            == 0
        )
        events = _audit_events(migrator_engine, body_json["id"])
        assert len(events) == 1
        assert events[0]["action"] == AUDIT_ACTION
        assert events[0]["revision_id"] == uuid.UUID(revision["id"])

    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM analysis.analyses WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == before_analyses
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM analysis.hypotheses WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == before_hypotheses
    )
    assert len({item[0]["id"] for item in created}) == 3
    assert len(
        _rows(
            migrator_engine,
            "SELECT match_revision_id FROM products.products "
            "WHERE match_revision_id IN (:a, :b, :c)",
            {
                "a": MATCH_REV_A_MATCH,
                "b": MATCH_REV_A_NO_MATCH,
                "c": MATCH_REV_A_UNKNOWN,
            },
        )
    ) == 3


@db
def test_repeat_same_body_is_idempotent_and_changed_content_appends_revision(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, client = seeded
    first = _post(client, title="First title", body="First body")
    assert first.status_code == 200, first.text
    first_body = first.json()
    product_id = first_body["id"]
    revision_id = first_body["current_revision"]["id"]
    assert first_body["current_revision"]["revision_no"] == 1

    def counts() -> tuple[Any, Any, Any]:
        return (
            _scalar(
                migrator_engine,
                "SELECT count(*) FROM products.products WHERE match_revision_id = :m",
                {"m": MATCH_REV_A_MATCH},
            ),
            _scalar(
                migrator_engine,
                "SELECT count(*) FROM products.product_revisions WHERE product_id = :p",
                {"p": product_id},
            ),
            _scalar(
                migrator_engine,
                "SELECT count(*) FROM governance.audit_events "
                "WHERE customer_id = :c AND action = :action",
                {"c": CUSTOMER_A, "action": AUDIT_ACTION},
            ),
        )

    assert counts() == (1, 1, 1)
    snapshot = _revision_snapshot(migrator_engine, product_id)

    repeat = _post(client, title="First title", body="First body")
    assert repeat.status_code == 200, repeat.text
    repeat_body = repeat.json()
    assert repeat_body["id"] == product_id
    assert repeat_body["current_revision"]["id"] == revision_id
    assert repeat_body["current_revision"]["revision_no"] == 1
    assert counts() == (1, 1, 1)
    assert _revision_snapshot(migrator_engine, product_id) == snapshot

    second = _post(client, title="Second title", body="First body")
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["id"] == product_id
    second_rev = second_body["current_revision"]
    assert second_rev["revision_no"] == 2
    assert second_rev["id"] != revision_id
    assert second_rev["title"] == "Second title"
    assert counts() == (1, 2, 2)
    rows_after_second = _revision_snapshot(migrator_engine, product_id)
    assert len(rows_after_second) == 2
    assert rows_after_second[0] == snapshot[0]
    assert rows_after_second[1][2] == CUSTOMER_A
    assert rows_after_second[1][3] == 2
    assert _scalar(
        migrator_engine,
        "SELECT current_revision_id FROM products.products WHERE id = :id",
        {"id": product_id},
    ) == uuid.UUID(second_rev["id"])

    third = _post(client, title="Second title", body="Second body")
    assert third.status_code == 200, third.text
    third_body = third.json()
    assert third_body["id"] == product_id
    third_rev = third_body["current_revision"]
    assert third_rev["revision_no"] == 3
    assert third_rev["id"] not in {revision_id, second_rev["id"]}
    assert counts() == (1, 3, 3)
    rows_after_third = _revision_snapshot(migrator_engine, product_id)
    assert len(rows_after_third) == 3
    assert rows_after_third[:2] == rows_after_second
    assert rows_after_third[2][3] == 3
    assert _scalar(
        migrator_engine,
        "SELECT current_revision_id FROM products.products WHERE id = :id",
        {"id": product_id},
    ) == uuid.UUID(third_rev["id"])

    events = _audit_events(migrator_engine, product_id)
    assert [event["payload"]["revision_no"] for event in events] == [1, 2, 3]
    assert [event["revision_id"] for event in events] == [
        uuid.UUID(revision_id),
        uuid.UUID(second_rev["id"]),
        uuid.UUID(third_rev["id"]),
    ]
    assert all(
        event["payload"] == {
            "match_revision_id": str(MATCH_REV_A_MATCH),
            "revision_no": event["payload"]["revision_no"],
            "product_type": PRODUCT_TYPE,
        }
        for event in events
    )


@db
def test_tenant_isolation_rls_listing_and_detail_404(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, client = seeded
    own = _post(client)
    assert own.status_code == 200, own.text
    own_body = own.json()
    foreign = _post(
        client,
        customer=CUSTOMER_B,
        user=ANALYST_B,
        match_revision_id=MATCH_REV_B,
        title="Tenant B title",
        body="Tenant B body",
    )
    assert foreign.status_code == 200, foreign.text
    foreign_body = foreign.json()

    # POST: no access to the customer, foreign match revision, unknown revision.
    assert (
        _post(
            client,
            customer=CUSTOMER_B,
            match_revision_id=MATCH_REV_A_MATCH,
        ).status_code
        == 404
    )
    assert (
        _post(
            client,
            customer=CUSTOMER_B,
            user=ANALYST_A,
            match_revision_id=MATCH_REV_B,
        ).status_code
        == 404
    )
    assert _post(client, match_revision_id=MATCH_REV_B).status_code == 404
    assert _post(client, match_revision_id=uuid.uuid4()).status_code == 404
    assert (
        _post(
            client,
            customer=CUSTOMER_B,
            user=ANALYST_A,
            match_revision_id=uuid.uuid4(),
        ).status_code
        == 404
    )

    # GET list: foreign customer is 404; own list returns only own intel products.
    assert (
        client.get(_base(CUSTOMER_B), headers=_headers(ANALYST_A)).status_code == 404
    )
    list_a = client.get(_base(CUSTOMER_A), headers=_headers(ANALYST_A))
    assert list_a.status_code == 200, list_a.text
    assert [item["id"] for item in list_a.json()] == [own_body["id"]]
    list_b = client.get(_base(CUSTOMER_B), headers=_headers(ANALYST_B))
    assert list_b.status_code == 200, list_b.text
    assert [item["id"] for item in list_b.json()] == [foreign_body["id"]]

    # GET detail: own product works; foreign/cross-tenant/non-intel are 404.
    detail_own = client.get(
        f"{_base(CUSTOMER_A)}/{own_body['id']}", headers=_headers(ANALYST_A)
    )
    assert detail_own.status_code == 200, detail_own.text
    assert detail_own.json() == own_body
    assert (
        client.get(
            f"{_base(CUSTOMER_B)}/{foreign_body['id']}", headers=_headers(ANALYST_B)
        ).status_code
        == 200
    )
    for url, user in (
        (f"{_base(CUSTOMER_B)}/{own_body['id']}", ANALYST_A),
        (f"{_base(CUSTOMER_A)}/{own_body['id']}", ANALYST_B),
        (f"{_base(CUSTOMER_A)}/{foreign_body['id']}", ANALYST_A),
        (f"{_base(CUSTOMER_A)}/{foreign_body['id']}", ANALYST_B),
        (f"{_base(CUSTOMER_A)}/{NON_INTEL_PRODUCT}", ANALYST_A),
        (f"{_base(CUSTOMER_A)}/{uuid.uuid4()}", ANALYST_A),
    ):
        response = client.get(url, headers=_headers(user))
        assert response.status_code == 404, (url, user, response.text)
        assert response.json()["code"] == "NOT_FOUND"

    # Existing /products stays ANALYSIS_BRIEF-only and never shows intel drafts.
    products = client.get(f"{BASE}/products", headers=_headers(ANALYST_A))
    assert products.status_code == 200, products.text
    assert [item["id"] for item in products.json()] == [str(NON_INTEL_PRODUCT)]
    assert (
        client.get(
            f"{BASE}/products/{own_body['id']}", headers=_headers(ANALYST_A)
        ).status_code
        == 404
    )

    # RLS defense in depth: the runtime role scoped to tenant A sees no tenant B rows.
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
                    text("SELECT id FROM products.products WHERE id = :id"),
                    {"id": uuid.UUID(foreign_body["id"])},
                ).one_or_none()
                is None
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

    # The foreign product row does exist for the migrator.
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.products WHERE id = :id",
            {"id": foreign_body["id"]},
        )
        == 1
    )


@db
def test_missing_report_meta_and_bad_digest_return_409_invalid_provenance(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, client = seeded
    for revision_id in (MATCH_REV_NO_META, MATCH_REV_BAD_DIGEST):
        response = _post(
            client,
            match_revision_id=revision_id,
            title="Broken provenance",
            body="Must not create a product.",
        )
        assert response.status_code == 409, (revision_id, response.text)
        body = response.json()
        assert body["code"] == "CONFLICT"
        assert body["message"] == "INVALID_PROVENANCE"
        assert body["correlation_id"]

    for revision_id in (MATCH_REV_NO_META, MATCH_REV_BAD_DIGEST):
        assert (
            _scalar(
                migrator_engine,
                "SELECT count(*) FROM products.products WHERE match_revision_id = :m",
                {"m": revision_id},
            )
            == 0
        )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.product_revisions r "
            "JOIN products.products p ON p.id = r.product_id "
            "WHERE p.match_revision_id IN (:a, :b)",
            {"a": MATCH_REV_NO_META, "b": MATCH_REV_BAD_DIGEST},
        )
        == 0
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE customer_id = :c AND action = :action",
            {"c": CUSTOMER_A, "action": AUDIT_ACTION},
        )
        == 0
    )


@db
def test_audit_payload_is_exact_and_no_export_delivery_feedback_or_outbox_rows(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, client = seeded
    before = {
        table: _scalar(migrator_engine, f"SELECT count(*) FROM {table}")
        for table in (
            "products.export_artifacts",
            "products.deliveries",
            "products.feedback_tasks",
            "products.feedback_triage",
            "operations.outbox_events",
        )
    }
    response = _post(client, title="Audit title", body="Audit body")
    assert response.status_code == 200, response.text
    body = response.json()
    product_id = body["id"]
    revision_id = body["current_revision"]["id"]

    events = _audit_events(migrator_engine, product_id)
    assert len(events) == 1
    event = events[0]
    assert event["actor_id"] == ANALYST_A
    assert event["action"] == AUDIT_ACTION
    assert event["object_type"] == "product"
    assert event["object_id"] == uuid.UUID(product_id)
    assert event["customer_id"] == CUSTOMER_A
    assert event["revision_id"] == uuid.UUID(revision_id)
    assert event["payload"] == {
        "match_revision_id": str(MATCH_REV_A_MATCH),
        "revision_no": 1,
        "product_type": PRODUCT_TYPE,
    }
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM governance.audit_events WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == 1
    )

    for table, count in before.items():
        after = _scalar(migrator_engine, f"SELECT count(*) FROM {table}")
        assert after == count, table
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.export_artifacts WHERE product_id = :p",
            {"p": product_id},
        )
        == 0
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.deliveries WHERE product_id = :p",
            {"p": product_id},
        )
        == 0
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.feedback_tasks f "
            "JOIN products.deliveries d ON d.id = f.delivery_id "
            "WHERE d.product_id = :p",
            {"p": product_id},
        )
        == 0
    )


@db
def test_service_failure_after_flushed_writes_rolls_back_product_revision_and_audit(
    seeded: tuple[Engine, TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.orm import sessionmaker

    from app.core.auth import Identity
    from app.modules.identity.scope import apply_identity_scope
    from app.modules.products import intel_notifications as intel_service

    migrator_engine, _client = seeded

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("injected audit failure")

    monkeypatch.setattr(intel_service, "record", _boom)
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    factory = sessionmaker(bind=runtime, expire_on_commit=False)
    identity = Identity(
        user_id=ANALYST_A,
        email=_email(ANALYST_A),
        display_name="m13 intel analyst",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )
    try:
        with (
            factory() as session,
            pytest.raises(RuntimeError, match="injected audit failure"),
            session.begin(),
        ):
            apply_identity_scope(session, identity)
            intel_service.create_intel_notification(
                session,
                identity,
                customer_id=CUSTOMER_A,
                match_revision_id=MATCH_REV_A_UNKNOWN,
                title="Rollback title",
                body="Rollback body",
            )
    finally:
        runtime.dispose()

    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.products WHERE match_revision_id = :m",
            {"m": MATCH_REV_A_UNKNOWN},
        )
        == 0
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.product_revisions r "
            "JOIN products.products p ON p.id = r.product_id "
            "WHERE p.match_revision_id = :m",
            {"m": MATCH_REV_A_UNKNOWN},
        )
        == 0
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE customer_id = :c AND action = :action",
            {"c": CUSTOMER_A, "action": AUDIT_ACTION},
        )
        == 0
    )


@db
def test_list_orders_by_created_at_desc_then_id_desc(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, client = seeded
    ids: list[str] = []
    for revision_id in (
        MATCH_REV_A_MATCH,
        MATCH_REV_A_NO_MATCH,
        MATCH_REV_A_UNKNOWN,
    ):
        response = _post(
            client,
            match_revision_id=revision_id,
            title=f"List {revision_id}",
            body="List body",
        )
        assert response.status_code == 200, response.text
        ids.append(response.json()["id"])

    timestamps = (
        "2026-01-01T00:00:00+00:00",
        "2026-01-02T00:00:00+00:00",
        "2026-01-02T00:00:00+00:00",
    )
    with migrator_engine.begin() as connection:
        for product_id, created_at in zip(ids, timestamps, strict=True):
            connection.execute(
                text(
                    "UPDATE products.products SET created_at = CAST(:ts AS timestamptz) "
                    "WHERE id = :id"
                ),
                {"ts": created_at, "id": product_id},
            )

    tied = sorted([ids[1], ids[2]], key=uuid.UUID, reverse=True)
    expected = [tied[0], tied[1], ids[0]]
    listed = client.get(_base(CUSTOMER_A), headers=_headers(ANALYST_A))
    assert listed.status_code == 200, listed.text
    items = listed.json()
    assert [item["id"] for item in items] == expected
    assert all(item["product_type"] == PRODUCT_TYPE for item in items)
    assert all("hypothesis_id" not in item for item in items)


@db
def test_validation_422_and_boundary_lengths(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, client = seeded
    valid = _payload(MATCH_REV_A_NO_MATCH)
    invalid_bodies: list[dict[str, Any]] = [
        {**valid, "title": ""},
        {**valid, "title": "t" * 301},
        {**valid, "body": ""},
        {**valid, "body": "b" * 20001},
        {**valid, "title": None},
        {**valid, "body": None},
        {"match_revision_id": valid["match_revision_id"], "body": "Body only"},
        {"match_revision_id": valid["match_revision_id"], "title": "Title only"},
        {
            "match_revision_id": "not-a-uuid",
            "title": "Title",
            "body": "Body",
        },
    ]
    for extra_key, extra_value in (
        ("analysis_id", str(uuid.uuid4())),
        ("hypothesis_id", str(uuid.uuid4())),
        ("digest", "a" * 64),
        ("product_type", PRODUCT_TYPE),
        ("outcome", "MATCH"),
    ):
        invalid_bodies.append({**valid, extra_key: extra_value})
    for body in invalid_bodies:
        response = client.post(_base(CUSTOMER_A), headers=_headers(ANALYST_A), json=body)
        assert response.status_code == 422, (body, response.text)
        envelope = response.json()
        assert envelope["code"] == "VALIDATION"
        assert envelope["message"] == "Request validation failed"

    bad_path = client.get(
        f"{_base(CUSTOMER_A)}/not-a-uuid", headers=_headers(ANALYST_A)
    )
    assert bad_path.status_code == 422
    assert bad_path.json()["code"] == "VALIDATION"

    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.products WHERE match_revision_id = :m",
            {"m": MATCH_REV_A_NO_MATCH},
        )
        == 0
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM governance.audit_events WHERE customer_id = :c",
            {"c": CUSTOMER_A},
        )
        == 0
    )

    accepted = _post(
        client,
        match_revision_id=MATCH_REV_A_NO_MATCH,
        title="t" * 300,
        body="b" * 20000,
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["current_revision"]["revision_no"] == 1
    assert len(body["current_revision"]["title"]) == 300
    assert len(body["current_revision"]["body"]) == 20000


@db
def test_concurrent_same_payload_creates_one_product_one_revision_one_audit(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, _client = seeded
    workers = 2
    barrier = threading.Barrier(workers)
    payload = _payload(
        MATCH_REV_A_MATCH, title="Concurrent same", body="Same body"
    )

    def send(_: int) -> Any:
        app = _worker_app()
        with TestClient(app) as worker:
            barrier.wait(timeout=20)
            return worker.post(
                _base(CUSTOMER_A), headers=_headers(ANALYST_A), json=payload
            )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        responses = list(pool.map(send, range(workers)))
    assert [response.status_code for response in responses] == [200, 200], [
        response.text for response in responses
    ]
    bodies = [response.json() for response in responses]
    assert bodies[0]["id"] == bodies[1]["id"]
    assert (
        bodies[0]["current_revision"]["id"] == bodies[1]["current_revision"]["id"]
    )
    assert [body["current_revision"]["revision_no"] for body in bodies] == [1, 1]

    product_id = bodies[0]["id"]
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.products WHERE match_revision_id = :m",
            {"m": MATCH_REV_A_MATCH},
        )
        == 1
    )
    revisions = _rows(
        migrator_engine,
        "SELECT revision_no FROM products.product_revisions "
        "WHERE product_id = :p ORDER BY revision_no",
        {"p": product_id},
    )
    assert [row[0] for row in revisions] == [1]
    events = _audit_events(migrator_engine, product_id)
    assert len(events) == 1
    assert events[0]["payload"]["revision_no"] == 1


@db
def test_concurrent_different_payloads_share_one_product_with_unique_revisions(
    seeded: tuple[Engine, TestClient],
) -> None:
    migrator_engine, _client = seeded
    workers = 2
    barrier = threading.Barrier(workers)
    payloads = [
        _payload(MATCH_REV_A_UNKNOWN, title="Concurrent A", body="Body A"),
        _payload(MATCH_REV_A_UNKNOWN, title="Concurrent B", body="Body B"),
    ]

    def send(payload: dict[str, Any]) -> Any:
        app = _worker_app()
        with TestClient(app) as worker:
            barrier.wait(timeout=20)
            return worker.post(
                _base(CUSTOMER_A), headers=_headers(ANALYST_A), json=payload
            )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        responses = list(pool.map(send, payloads))
    assert [response.status_code for response in responses] == [200, 200], [
        response.text for response in responses
    ]
    bodies = [response.json() for response in responses]
    assert bodies[0]["id"] == bodies[1]["id"]
    assert sorted(
        body["current_revision"]["revision_no"] for body in bodies
    ) == [1, 2]
    assert len({body["current_revision"]["id"] for body in bodies}) == 2
    product_id = bodies[0]["id"]

    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.products WHERE match_revision_id = :m",
            {"m": MATCH_REV_A_UNKNOWN},
        )
        == 1
    )
    revisions = _rows(
        migrator_engine,
        "SELECT revision_no, count(*) FROM products.product_revisions "
        "WHERE product_id = :p GROUP BY revision_no ORDER BY revision_no",
        {"p": product_id},
    )
    assert [(row[0], row[1]) for row in revisions] == [(1, 1), (2, 1)]
    events = _audit_events(migrator_engine, product_id)
    assert sorted(event["payload"]["revision_no"] for event in events) == [1, 2]
    assert len({event["revision_id"] for event in events}) == 2
