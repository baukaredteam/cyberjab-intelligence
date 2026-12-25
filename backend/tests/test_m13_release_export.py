"""M13 H-05: INTEL_NOTIFICATION / HUNT_REPORT exports and strict provenance.

Pure tests pin strict ref validation, shape checks, rendering and the
zero-network import boundary. Database tests seed two tenants, real match
revisions, report metadata, harness H3 artifacts and gate rows, then drive
POST /exports and GET /export through the runtime role with RLS active.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import sessionmaker

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ConflictError
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from app.modules.identity.scope import apply_identity_scope
from app.modules.products import release
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0048"
BASE = "/api/analyst/v1"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-00000015a000")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-00000015b000")
AUTHOR_A = uuid.UUID("00000000-0000-4000-8000-00000015a001")
EXPORTER_A = uuid.UUID("00000000-0000-4000-8000-00000015a002")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-00000015a003")
AUTHOR_B = uuid.UUID("00000000-0000-4000-8000-00000015b001")
EXPORTER_B = uuid.UUID("00000000-0000-4000-8000-00000015b002")
USERS = (AUTHOR_A, EXPORTER_A, REVIEWER_A, AUTHOR_B, EXPORTER_B)

REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000151001")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000151002")
REPORT_REV_A = uuid.UUID("00000000-0000-4000-8000-000000152001")
REPORT_REV_A_ALT = uuid.UUID("00000000-0000-4000-8000-000000152002")
REPORT_REV_B = uuid.UUID("00000000-0000-4000-8000-000000152003")
REPORT_REV_MISSING = uuid.UUID("00000000-0000-4000-8000-000000152004")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000153001")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000153002")
MATCH_REV_A = uuid.UUID("00000000-0000-4000-8000-000000154001")
MATCH_REV_A_NO_MATCH = uuid.UUID("00000000-0000-4000-8000-000000154002")
MATCH_REV_A_NO_META = uuid.UUID("00000000-0000-4000-8000-000000154003")
MATCH_REV_A_FOREIGN_REPORT = uuid.UUID("00000000-0000-4000-8000-000000154004")
MATCH_REV_B = uuid.UUID("00000000-0000-4000-8000-000000154005")
PROFILE_REV_A = uuid.UUID("00000000-0000-4000-8000-000000155001")
ANALYSIS_A = uuid.UUID("00000000-0000-4000-8000-000000156001")
HYPOTHESIS_A = uuid.UUID("00000000-0000-4000-8000-000000156002")
HYPOTHESIS_REV_A = uuid.UUID("00000000-0000-4000-8000-000000156003")

REPORT_DIGEST_A = "a" * 64
REPORT_DIGEST_A_ALT = "b" * 64
REPORT_DIGEST_B = "c" * 64
MATCH_DIGEST_A = "d" * 64
MATCH_DIGEST_A_NO_MATCH = "e" * 64
MATCH_DIGEST_A_NO_META = "f" * 64
MATCH_DIGEST_A_FOREIGN = "1" * 64
MATCH_DIGEST_B = "2" * 64
PROFILE_DIGEST_A = "3" * 64
BRIEF_DIGEST = "4" * 64
HYPOTHESIS_DIGEST_A = "5" * 64
ARTIFACT_DIGEST_1 = "6" * 64
ARTIFACT_DIGEST_2 = "7" * 64
ARTIFACT_DIGEST_B = "8" * 64
WRONG_DIGEST = "9" * 64

HEADERS_AUTHOR_A = {"X-Dev-User": f"m13-release-{AUTHOR_A.hex[-8:]}@example.test"}
HEADERS_EXPORTER_A = {"X-Dev-User": f"m13-release-{EXPORTER_A.hex[-8:]}@example.test"}
HEADERS_EXPORTER_B = {"X-Dev-User": f"m13-release-{EXPORTER_B.hex[-8:]}@example.test"}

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

INTEL_DEFAULTS: dict[uuid.UUID, tuple[uuid.UUID, str, str]] = {
    MATCH_REV_A: (REPORT_REV_A, REPORT_DIGEST_A, MATCH_DIGEST_A),
    MATCH_REV_A_NO_MATCH: (REPORT_REV_A, REPORT_DIGEST_A, MATCH_DIGEST_A_NO_MATCH),
    MATCH_REV_A_NO_META: (
        REPORT_REV_MISSING,
        "0" * 64,
        MATCH_DIGEST_A_NO_META,
    ),
    MATCH_REV_A_FOREIGN_REPORT: (
        REPORT_REV_B,
        REPORT_DIGEST_B,
        MATCH_DIGEST_A_FOREIGN,
    ),
    MATCH_REV_B: (REPORT_REV_B, REPORT_DIGEST_B, MATCH_DIGEST_B),
}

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
    "analysis.hypothesis_revisions",
    "analysis.hypotheses",
    "analysis.analyses",
    "relevance.match_revisions",
    "relevance.matches",
    "governance.audit_events",
    "intelligence.report_revisions",
    "intelligence.reports",
    "customers.profile_revisions",
)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _email(user_id: uuid.UUID) -> str:
    return f"m13-release-{user_id.hex[-8:]}@example.test"


def _headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User": _email(user_id)}


def _intel_refs(
    report_revision_id: uuid.UUID = REPORT_REV_A,
    match_revision_id: uuid.UUID = MATCH_REV_A,
    *,
    report_digest: str = REPORT_DIGEST_A,
    match_digest: str = MATCH_DIGEST_A,
) -> list[dict[str, str]]:
    return [
        {
            "entity": "report",
            "revision_id": str(report_revision_id),
            "digest": report_digest,
        },
        {
            "entity": "match",
            "revision_id": str(match_revision_id),
            "digest": match_digest,
        },
    ]


def _default_intel_refs(match_revision_id: uuid.UUID) -> list[dict[str, str]]:
    report_revision_id, report_digest, match_digest = INTEL_DEFAULTS[
        match_revision_id
    ]
    return _intel_refs(
        report_revision_id,
        match_revision_id,
        report_digest=report_digest,
        match_digest=match_digest,
    )


def _brief_refs() -> list[dict[str, str]]:
    return [
        {
            "entity": "report",
            "revision_id": str(REPORT_REV_A),
            "digest": REPORT_DIGEST_A,
        },
        {
            "entity": "profile",
            "revision_id": str(PROFILE_REV_A),
            "digest": PROFILE_DIGEST_A,
        },
        {
            "entity": "match",
            "revision_id": str(MATCH_REV_A),
            "digest": MATCH_DIGEST_A,
        },
        {
            "entity": "hypothesis",
            "revision_id": str(HYPOTHESIS_REV_A),
            "digest": HYPOTHESIS_DIGEST_A,
        },
    ]


def _assert_provenance_mismatch(call: Any) -> None:
    with pytest.raises(ConflictError) as exc:
        call()
    assert exc.value.status_code == 409
    assert exc.value.code == "CONFLICT"
    assert exc.value.message == "PROVENANCE_MISMATCH"


def _assert_http_provenance_refusal(response: Any) -> None:
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "CONFLICT"
    assert body["message"] == "PROVENANCE_MISMATCH"
    assert body["correlation_id"]


# ---------------------------------------------------------------- pure tests


def test_release_has_no_network_llm_or_harness_imports() -> None:
    backend = Path(__file__).resolve().parents[1]
    path = backend / "app" / "modules" / "products" / "release.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)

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
        "app.modules.harness",
        "app.modules.hunting",
        "app.modules.copilot",
        "app.modules.memory",
        "app.integrations",
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden_roots, alias.name
                assert not alias.name.startswith(forbidden_prefixes), alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert module.split(".")[0] not in forbidden_roots, module
            assert not module.startswith(forbidden_prefixes), module
            for alias in node.names:
                full = f"{module}.{alias.name}"
                assert full.split(".")[0] not in forbidden_roots, full
                assert not full.startswith(forbidden_prefixes), full

    assert "harness.authorized_gate_results" in source
    assert "harness.authorized_artifacts" in source
    assert "g.details ->> 'expectedArtifactDigest' = a.digest" in source
    assert "g.details ->> 'productId' = :product_id" in source
    assert "g.details ->> 'productRevisionId' = :revision_id" in source
    assert "g.gate = 'H3'" in source
    assert "g.outcome = 'ACCEPT'" in source
    assert "a.artifact_type = 'HUNT_REPORT_DRAFT'" in source
    assert "a.status = 'ACCEPTED'" in source


def test_render_document_handles_entity_and_artifact_refs_and_json() -> None:
    payload: dict[str, Any] = {
        "schema": "product-export/v1",
        "customer_id": str(CUSTOMER_A),
        "product_id": str(uuid.uuid4()),
        "revision_id": str(uuid.uuid4()),
        "revision_no": 1,
        "title": "Mixed export",
        "body": "Synthetic body.",
        "format": "md",
        "source_refs": [
            {
                "entity": "report",
                "revision_id": str(REPORT_REV_A),
                "digest": REPORT_DIGEST_A,
            },
            {"artifactId": str(MATCH_REV_A), "digest": MATCH_DIGEST_A},
            {
                "entity": "match",
                "revision_id": str(MATCH_REV_A),
                "digest": MATCH_DIGEST_A,
            },
        ],
    }
    expected_md = (
        "# Mixed export\n"
        "\n"
        "Synthetic body.\n"
        "\n"
        "## Source refs\n"
        "\n"
        f"- report: {REPORT_REV_A} ({REPORT_DIGEST_A})\n"
        f"- artifact: {MATCH_REV_A} ({MATCH_DIGEST_A})\n"
        f"- match: {MATCH_REV_A} ({MATCH_DIGEST_A})\n"
    )
    assert release.render_document(payload) == expected_md

    json_payload = dict(payload, format="json")
    expected_json = json.dumps(
        json_payload, sort_keys=True, indent=2, ensure_ascii=False
    )
    assert release.render_document(json_payload) == expected_json
    assert release.document_media_type(payload) == "text/markdown"
    assert release.document_media_type(json_payload) == "application/json"
    assert (
        release.document_filename({"payload": payload})
        == f"product-{payload['product_id']}-rev-1.md"
    )
    assert (
        release.document_filename({"payload": json_payload})
        == f"product-{payload['product_id']}-rev-1.json"
    )


def test_intel_refs_validator_accepts_only_two_strict_refs_and_normalizes() -> None:
    report = {
        "entity": "report",
        "revision_id": str(REPORT_REV_A),
        "digest": REPORT_DIGEST_A,
    }
    match = {
        "entity": "match",
        "revision_id": str(MATCH_REV_A),
        "digest": MATCH_DIGEST_A,
    }
    assert release._intel_source_refs([match, report]) == (report, match)
    assert release._intel_source_refs(
        [dict(report, revision_id=str(REPORT_REV_A).upper()), match]
    )[0]["revision_id"] == str(REPORT_REV_A).upper()

    cases: list[tuple[str, Any]] = [
        ("none", None),
        ("dict", report),
        ("empty", []),
        ("single", [report]),
        ("three", [report, match, report]),
        ("extra-key", [dict(report, extra="x"), match]),
        ("missing-key", [{"entity": "report", "revision_id": str(REPORT_REV_A)}, match]),
        ("unknown-entity", [dict(report, entity="profile"), match]),
        ("duplicate-entity", [report, dict(report)]),
        ("duplicate-match", [match, dict(match)]),
        ("bad-report-uuid", [dict(report, revision_id="not-a-uuid"), match]),
        ("bad-match-uuid", [report, dict(match, revision_id="12345")]),
        ("numeric-uuid", [dict(report, revision_id=123), match]),
        ("short-digest", [dict(report, digest=REPORT_DIGEST_A[:-1]), match]),
        ("long-digest", [dict(report, digest=REPORT_DIGEST_A + "0"), match]),
        ("uppercase-digest", [dict(report, digest=REPORT_DIGEST_A.upper()), match]),
        ("nonhex-digest", [dict(report, digest="g" * 64), match]),
        ("numeric-digest", [dict(report, digest=123), match]),
        ("non-dict-ref", [report, ["match", str(MATCH_REV_A), MATCH_DIGEST_A]]),
    ]
    for name, raw in cases:
        with pytest.raises(ConflictError) as exc:
            release._intel_source_refs(raw)
        assert exc.value.message == "PROVENANCE_MISMATCH", name


def test_hunt_refs_validator_accepts_only_unique_strict_refs_in_stored_order() -> None:
    first_id = uuid.uuid4()
    second_id = uuid.uuid4()
    first = {"artifactId": str(first_id), "digest": ARTIFACT_DIGEST_1}
    second = {"artifactId": str(second_id), "digest": ARTIFACT_DIGEST_2}
    assert release._hunt_source_refs([second, first]) == [second, first]
    # Same digest on distinct artifacts is allowed; order is preserved.
    same_digest = {"artifactId": str(second_id), "digest": ARTIFACT_DIGEST_1}
    assert release._hunt_source_refs([first, same_digest]) == [first, same_digest]

    cases: list[tuple[str, Any]] = [
        ("none", None),
        ("dict", first),
        ("empty", []),
        ("non-dict", [first, ["artifact", str(second_id), ARTIFACT_DIGEST_2]]),
        ("missing-artifact-id", [{"digest": ARTIFACT_DIGEST_1}]),
        ("missing-digest", [{"artifactId": str(first_id)}]),
        ("extra-key", [dict(first, entity="report")]),
        ("bad-uuid", [dict(first, artifactId="not-a-uuid")]),
        ("numeric-uuid", [dict(first, artifactId=123)]),
        ("short-digest", [dict(first, digest=ARTIFACT_DIGEST_1[:-1])]),
        ("long-digest", [dict(first, digest=ARTIFACT_DIGEST_1 + "0")]),
        ("uppercase-digest", [dict(first, digest="A" * 64)]),
        ("nonhex-digest", [dict(first, digest="g" * 64)]),
        ("numeric-digest", [dict(first, digest=123)]),
        ("duplicate-artifact", [first, dict(first, digest=ARTIFACT_DIGEST_2)]),
        (
            "duplicate-artifact-equivalent-uuid",
            [first, {"artifactId": first_id.hex, "digest": ARTIFACT_DIGEST_2}],
        ),
    ]
    for name, raw in cases:
        with pytest.raises(ConflictError) as exc:
            release._hunt_source_refs(raw)
        assert exc.value.message == "PROVENANCE_MISMATCH", name


def test_branch_shape_guards_reject_only_valid_shapes() -> None:
    match_id = uuid.uuid4()
    run_id = uuid.uuid4()
    hypothesis_id = uuid.uuid4()
    release._require_intel_shape(
        cast(
            Any,
            SimpleNamespace(
                hypothesis_id=None, harness_run_id=None, match_revision_id=match_id
            ),
        )
    )
    release._require_hunt_shape(
        cast(
            Any,
            SimpleNamespace(
                hypothesis_id=None, harness_run_id=run_id, match_revision_id=None
            ),
        )
    )
    for kwargs in (
        {"hypothesis_id": None, "harness_run_id": None, "match_revision_id": None},
        {"hypothesis_id": hypothesis_id, "harness_run_id": None, "match_revision_id": match_id},
        {"hypothesis_id": None, "harness_run_id": run_id, "match_revision_id": match_id},
    ):
        _assert_provenance_mismatch(
            lambda kwargs=kwargs: release._require_intel_shape(
                cast(Any, SimpleNamespace(**kwargs))
            )
        )
    for kwargs in (
        {"hypothesis_id": None, "harness_run_id": None, "match_revision_id": None},
        {"hypothesis_id": hypothesis_id, "harness_run_id": run_id, "match_revision_id": None},
        {"hypothesis_id": None, "harness_run_id": run_id, "match_revision_id": match_id},
    ):
        _assert_provenance_mismatch(
            lambda kwargs=kwargs: release._require_hunt_shape(
                cast(Any, SimpleNamespace(**kwargs))
            )
        )


def test_intel_provenance_rejects_foreign_match_revision_even_without_fk() -> None:
    product = SimpleNamespace(
        id=uuid.uuid4(),
        customer_id=CUSTOMER_A,
        match_revision_id=MATCH_REV_A,
    )
    foreign_match = SimpleNamespace(
        customer_id=CUSTOMER_B,
        report_revision_id=REPORT_REV_A,
        content_digest=MATCH_DIGEST_A,
    )

    class FakeSession:
        def get(self, *_args: Any) -> Any:
            return foreign_match

        def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("meta must not be queried after a tenant mismatch")

    report_ref, match_ref = release._intel_source_refs(
        _intel_refs(
            REPORT_REV_A,
            MATCH_REV_A,
            report_digest=REPORT_DIGEST_A,
            match_digest=MATCH_DIGEST_A,
        )
    )
    _assert_provenance_mismatch(
        lambda: release._verify_intel_provenance(
            cast(Any, FakeSession()),
            cast(Any, product),
            report_ref,
            match_ref,
        )
    )


# --------------------------------------------------------------- db fixtures


def _cleanup(engine: Engine) -> None:
    params: dict[str, Any] = {
        "a": CUSTOMER_A,
        "b": CUSTOMER_B,
        "u1": AUTHOR_A,
        "u2": EXPORTER_A,
        "u3": REVIEWER_A,
        "u4": AUTHOR_B,
        "u5": EXPORTER_B,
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
                "OR actor_id IN (:u1, :u2, :u3, :u4, :u5)"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM analysis.hypothesis_revisions "
                "WHERE customer_id IN (:a, :b)"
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
                "DELETE FROM customers.profile_revisions WHERE customer_id IN (:a, :b)"
            ),
            params,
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
                "OR user_id IN (:u1, :u2, :u3, :u4, :u5)"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles "
                "WHERE user_id IN (:u1, :u2, :u3, :u4, :u5)"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM identity.users "
                "WHERE id IN (:u1, :u2, :u3, :u4, :u5)"
            ),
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
                "(:a, 'M13 Release Tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, 'M13 Release Tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar')"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user_id, customer_id in (
            (AUTHOR_A, CUSTOMER_A),
            (EXPORTER_A, CUSTOMER_A),
            (REVIEWER_A, CUSTOMER_A),
            (AUTHOR_B, CUSTOMER_B),
            (EXPORTER_B, CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true)"
                ),
                {
                    "id": user_id,
                    "email": _email(user_id),
                    "name": f"m13 release {user_id.hex[-4:]}",
                },
            )
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, 'ANALYST')"
                ),
                {"id": user_id},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) VALUES "
                    "(:id, :customer, 'write')"
                ),
                {"id": user_id, "customer": customer_id},
            )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:m13-release-report-a'), (:b, 'feed:m13-release-report-b')"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        for rev_id, report_id, number, title, digest in (
            (REPORT_REV_A, REPORT_A, 1, "M13 release report A", REPORT_DIGEST_A),
            (
                REPORT_REV_A_ALT,
                REPORT_A,
                2,
                "M13 release report A alt",
                REPORT_DIGEST_A_ALT,
            ),
            (REPORT_REV_B, REPORT_B, 1, "M13 release report B", REPORT_DIGEST_B),
            (
                REPORT_REV_MISSING,
                REPORT_A,
                3,
                "M13 release report hidden meta",
                "0" * 64,
            ),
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
                "INSERT INTO customers.profile_revisions "
                "(id, customer_id, revision_no, content, content_digest) VALUES "
                "(:id, :c, 1, '{}'::jsonb, :digest)"
            ),
            {"id": PROFILE_REV_A, "c": CUSTOMER_A, "digest": PROFILE_DIGEST_A},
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
                "profile": PROFILE_REV_A,
                "number": 1,
                "outcome": "MATCH",
                "digest": MATCH_DIGEST_A,
            },
            {
                "id": MATCH_REV_A_NO_MATCH,
                "match": MATCH_A,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_A,
                "profile": None,
                "number": 2,
                "outcome": "NO_MATCH",
                "digest": MATCH_DIGEST_A_NO_MATCH,
            },
            # SQL fixture for a missing report_revision_meta row: the revision
            # claims tenant A, but its match belongs to tenant B.
            {
                "id": MATCH_REV_A_NO_META,
                "match": MATCH_B,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_MISSING,
                "profile": None,
                "number": 2,
                "outcome": "UNKNOWN",
                "digest": MATCH_DIGEST_A_NO_META,
            },
            # The report revision exists, but only tenant B's matches point at it.
            {
                "id": MATCH_REV_A_FOREIGN_REPORT,
                "match": MATCH_B,
                "customer": CUSTOMER_A,
                "report": REPORT_A,
                "report_rev": REPORT_REV_B,
                "profile": None,
                "number": 3,
                "outcome": "UNKNOWN",
                "digest": MATCH_DIGEST_A_FOREIGN,
            },
            {
                "id": MATCH_REV_B,
                "match": MATCH_B,
                "customer": CUSTOMER_B,
                "report": REPORT_B,
                "report_rev": REPORT_REV_B,
                "profile": None,
                "number": 1,
                "outcome": "NO_MATCH",
                "digest": MATCH_DIGEST_B,
            },
        ):
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions "
                    "(id, match_id, customer_id, report_id, report_revision_id, "
                    "profile_revision_id, revision_no, rule_version, outcome, "
                    "rationale, factors, content_digest, actor) VALUES "
                    "(:id, :match, :customer, :report, :report_rev, :profile, "
                    ":number, 'relevance-v2', :outcome, 'm13 release synthetic', "
                    "'[]'::jsonb, :digest, 'system')"
                ),
                row,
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
                "UPDATE relevance.matches SET current_revision_id = :rev, "
                "effective_revision_id = :rev WHERE id = :match"
            ),
            {"rev": MATCH_REV_B, "match": MATCH_B},
        )
        connection.execute(
            text(
                "INSERT INTO analysis.analyses "
                "(id, customer_id, report_id, match_revision_id, profile_revision_id, "
                "title, created_by) VALUES "
                "(:id, :c, :report, :match_rev, :profile, "
                "'M13 release seed analysis', :user)"
            ),
            {
                "id": ANALYSIS_A,
                "c": CUSTOMER_A,
                "report": REPORT_A,
                "match_rev": MATCH_REV_A,
                "profile": PROFILE_REV_A,
                "user": AUTHOR_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypotheses "
                "(id, analysis_id, customer_id, author_id, status) VALUES "
                "(:id, :analysis, :c, :user, 'APPROVED')"
            ),
            {
                "id": HYPOTHESIS_A,
                "analysis": ANALYSIS_A,
                "c": CUSTOMER_A,
                "user": AUTHOR_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypothesis_revisions "
                "(id, hypothesis_id, customer_id, revision_no, statement, rationale, "
                "alternatives, criteria, content_digest, author_id) VALUES "
                "(:id, :hypothesis, :c, 1, 'Synthetic statement.', "
                "'Synthetic rationale.', 'Synthetic alternative.', "
                "'Synthetic criterion.', :digest, :user)"
            ),
            {
                "id": HYPOTHESIS_REV_A,
                "hypothesis": HYPOTHESIS_A,
                "c": CUSTOMER_A,
                "digest": HYPOTHESIS_DIGEST_A,
                "user": AUTHOR_A,
            },
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = :rev "
                "WHERE id = :id"
            ),
            {"rev": HYPOTHESIS_REV_A, "id": HYPOTHESIS_A},
        )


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


# ------------------------------------------------------------- db seed helpers


def _insert_product_and_revision(
    connection: Connection,
    *,
    product_type: str,
    customer_id: uuid.UUID,
    created_by: uuid.UUID,
    title: str,
    body: str,
    refs: Any,
    hypothesis_id: uuid.UUID | None = None,
    harness_run_id: uuid.UUID | None = None,
    match_revision_id: uuid.UUID | None = None,
    revision_no: int = 1,
) -> tuple[uuid.UUID, uuid.UUID]:
    product_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    digest = canonical_digest({"title": title, "body": body, "source_refs": refs})
    connection.execute(
        text(
            "INSERT INTO products.products "
            "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
            "match_revision_id, created_by, current_revision_id) VALUES "
            "(:id, :c, :hypothesis, :ptype, :run, :match_rev, :by, NULL)"
        ),
        {
            "id": product_id,
            "c": customer_id,
            "hypothesis": hypothesis_id,
            "ptype": product_type,
            "run": harness_run_id,
            "match_rev": match_revision_id,
            "by": created_by,
        },
    )
    connection.execute(
        text(
            "INSERT INTO products.product_revisions "
            "(id, product_id, customer_id, revision_no, title, body, source_refs, "
            "content_digest, created_by) VALUES "
            "(:id, :product, :customer, :number, :title, :body, "
            "CAST(:refs AS jsonb), :digest, :by)"
        ),
        {
            "id": revision_id,
            "product": product_id,
            "customer": customer_id,
            "number": revision_no,
            "title": title,
            "body": body,
            "refs": json.dumps(refs),
            "digest": digest,
            "by": created_by,
        },
    )
    connection.execute(
        text("UPDATE products.products SET current_revision_id = :rev WHERE id = :id"),
        {"rev": revision_id, "id": product_id},
    )
    return product_id, revision_id


def _insert_intel_case(
    engine: Engine,
    *,
    customer_id: uuid.UUID = CUSTOMER_A,
    match_revision_id: uuid.UUID = MATCH_REV_A,
    refs: Any = None,
    author: uuid.UUID = AUTHOR_A,
    title: str = "Intel notification title",
    body: str = "Synthetic intel notification body.",
) -> dict[str, Any]:
    actual_refs = _default_intel_refs(match_revision_id) if refs is None else refs
    with engine.begin() as connection:
        product_id, revision_id = _insert_product_and_revision(
            connection,
            product_type="INTEL_NOTIFICATION",
            customer_id=customer_id,
            created_by=author,
            title=title,
            body=body,
            refs=actual_refs,
            match_revision_id=match_revision_id,
        )
    return {
        "product_id": product_id,
        "revision_id": revision_id,
        "refs": actual_refs,
        "title": title,
        "body": body,
    }


def _new_match_revision(
    engine: Engine,
    *,
    report_id: uuid.UUID = REPORT_A,
    report_revision_id: uuid.UUID = REPORT_REV_A,
    existing_match_id: uuid.UUID | None = None,
    outcome: str = "UNKNOWN",
) -> tuple[uuid.UUID, str]:
    """Insert one fresh match revision for tenant A on an existing match."""
    match_revision_id = uuid.uuid4()
    digest = uuid.uuid4().hex * 2
    match_id = existing_match_id or MATCH_A
    with engine.begin() as connection:
        revision_no = int(
            connection.execute(
                text(
                    "SELECT coalesce(max(revision_no), 0) + 1 "
                    "FROM relevance.match_revisions WHERE match_id = :match"
                ),
                {"match": match_id},
            ).scalar_one()
        )
        connection.execute(
            text(
                "INSERT INTO relevance.match_revisions "
                "(id, match_id, customer_id, report_id, report_revision_id, "
                "profile_revision_id, revision_no, rule_version, outcome, rationale, "
                "factors, content_digest, actor) VALUES "
                "(:id, :match, :customer, :report, :report_rev, NULL, :number, "
                "'relevance-v2', :outcome, 'm13 release synthetic', '[]'::jsonb, "
                ":digest, 'system')"
            ),
            {
                "id": match_revision_id,
                "match": match_id,
                "customer": CUSTOMER_A,
                "report": report_id,
                "report_rev": report_revision_id,
                "number": revision_no,
                "outcome": outcome,
                "digest": digest,
            },
        )
    return match_revision_id, digest


def _insert_brief_case(
    engine: Engine,
    *,
    refs: Any = None,
    author: uuid.UUID = AUTHOR_A,
    title: str = "Analysis brief title",
    body: str = "Synthetic analysis brief body.",
) -> dict[str, Any]:
    actual_refs = _brief_refs() if refs is None else refs
    with engine.begin() as connection:
        product_id, revision_id = _insert_product_and_revision(
            connection,
            product_type="ANALYSIS_BRIEF",
            customer_id=CUSTOMER_A,
            created_by=author,
            title=title,
            body=body,
            refs=actual_refs,
            hypothesis_id=HYPOTHESIS_A,
        )
    return {
        "product_id": product_id,
        "revision_id": revision_id,
        "refs": actual_refs,
        "title": title,
        "body": body,
    }


def _append_revision(
    engine: Engine,
    *,
    product_id: uuid.UUID,
    customer_id: uuid.UUID = CUSTOMER_A,
    revision_no: int = 2,
    created_by: uuid.UUID = AUTHOR_A,
    title: str = "Second revision",
    body: str = "Second synthetic body.",
    refs: Any,
) -> uuid.UUID:
    revision_id = uuid.uuid4()
    digest = canonical_digest({"title": title, "body": body, "source_refs": refs})
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products.product_revisions "
                "(id, product_id, customer_id, revision_no, title, body, source_refs, "
                "content_digest, created_by) VALUES "
                "(:id, :product, :customer, :number, :title, :body, "
                "CAST(:refs AS jsonb), :digest, :by)"
            ),
            {
                "id": revision_id,
                "product": product_id,
                "customer": customer_id,
                "number": revision_no,
                "title": title,
                "body": body,
                "refs": json.dumps(refs),
                "digest": digest,
                "by": created_by,
            },
        )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = :rev "
                "WHERE id = :id"
            ),
            {"rev": revision_id, "id": product_id},
        )
    return revision_id


def _insert_run(
    connection: Connection,
    *,
    run_id: uuid.UUID,
    customer_id: uuid.UUID,
    requested_by: uuid.UUID,
) -> None:
    report_id = REPORT_A if customer_id == CUSTOMER_A else REPORT_B
    report_rev = REPORT_REV_A if customer_id == CUSTOMER_A else REPORT_REV_B
    report_digest = REPORT_DIGEST_A if customer_id == CUSTOMER_A else REPORT_DIGEST_B
    trigger_ref = {
        "reportId": str(report_id),
        "reportRevisionId": str(report_rev),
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
            "by": requested_by,
            "rev": uuid.uuid4(),
            "key": hashlib.sha256(run_id.bytes).hexdigest(),
            "budget": json.dumps(budget),
        },
    )


def _insert_artifact(
    connection: Connection,
    *,
    artifact_id: uuid.UUID,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    digest: str,
    artifact_type: str,
    status: str,
    created_by: uuid.UUID,
) -> None:
    connection.execute(
        text(
            "INSERT INTO harness.artifacts "
            "(id, customer_id, run_id, stage, artifact_type, schema_version, body, "
            "digest, status, created_by) VALUES "
            "(:id, :customer, :run, 'S7', :atype, 1, CAST(:body AS jsonb), "
            ":digest, :status, :by)"
        ),
        {
            "id": artifact_id,
            "customer": customer_id,
            "run": run_id,
            "atype": artifact_type,
            "body": json.dumps({"summary": "synthetic hunt report"}),
            "digest": digest,
            "status": status,
            "by": created_by,
        },
    )


def _insert_gate(
    connection: Connection,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    gate: str,
    outcome: str,
    reason_code: str,
    details: dict[str, Any],
    decided_by: uuid.UUID,
) -> None:
    connection.execute(
        text(
            "INSERT INTO harness.gate_results "
            "(id, customer_id, run_id, artifact_id, gate, outcome, reason_code, "
            "details, decided_by) VALUES "
            "(:id, :customer, :run, :artifact, :gate, :outcome, :reason, "
            "CAST(:details AS jsonb), :decided_by)"
        ),
        {
            "id": uuid.uuid4(),
            "customer": customer_id,
            "run": run_id,
            "artifact": artifact_id,
            "gate": gate,
            "outcome": outcome,
            "reason": reason_code,
            "details": json.dumps(details),
            "decided_by": decided_by,
        },
    )


def _insert_hunt_case(
    engine: Engine,
    *,
    customer_id: uuid.UUID = CUSTOMER_A,
    author: uuid.UUID = AUTHOR_A,
    refs: Any = None,
    with_gate: bool = True,
    gate_name: str = "H3",
    gate_outcome: str = "ACCEPT",
    gate_on_other_run: bool = False,
    gate_expected_digest: str | None = None,
    details_product_id: str | None = None,
    details_revision_id: str | None = None,
    artifact_type: str = "HUNT_REPORT_DRAFT",
    artifact_status: str = "ACCEPTED",
    artifact_digest: str = ARTIFACT_DIGEST_1,
    second_artifact: bool = False,
    title: str = "Hunt report title",
    body: str = "Synthetic hunt report body.",
) -> dict[str, Any]:
    product_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    run_id = uuid.uuid4()
    artifact1_id = uuid.uuid4()
    artifact2_id = uuid.uuid4() if second_artifact else None
    if refs is None:
        if artifact2_id is not None:
            refs = [
                {"artifactId": str(artifact2_id), "digest": ARTIFACT_DIGEST_2},
                {"artifactId": str(artifact1_id), "digest": artifact_digest},
            ]
        else:
            refs = [{"artifactId": str(artifact1_id), "digest": artifact_digest}]
    owner = AUTHOR_A if customer_id == CUSTOMER_A else AUTHOR_B
    reviewer = REVIEWER_A if customer_id == CUSTOMER_A else AUTHOR_B
    with engine.begin() as connection:
        _insert_run(
            connection, run_id=run_id, customer_id=customer_id, requested_by=owner
        )
        gate_run_id = run_id
        if gate_on_other_run:
            gate_run_id = uuid.uuid4()
            _insert_run(
                connection,
                run_id=gate_run_id,
                customer_id=customer_id,
                requested_by=owner,
            )
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by, current_revision_id) VALUES "
                "(:id, :c, NULL, 'HUNT_REPORT', :run, NULL, :by, NULL)"
            ),
            {"id": product_id, "c": customer_id, "run": run_id, "by": author},
        )
        digest = canonical_digest({"title": title, "body": body, "source_refs": refs})
        connection.execute(
            text(
                "INSERT INTO products.product_revisions "
                "(id, product_id, customer_id, revision_no, title, body, source_refs, "
                "content_digest, created_by) VALUES "
                "(:id, :product, :customer, 1, :title, :body, "
                "CAST(:refs AS jsonb), :digest, :by)"
            ),
            {
                "id": revision_id,
                "product": product_id,
                "customer": customer_id,
                "title": title,
                "body": body,
                "refs": json.dumps(refs),
                "digest": digest,
                "by": author,
            },
        )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = :rev "
                "WHERE id = :id"
            ),
            {"rev": revision_id, "id": product_id},
        )
        _insert_artifact(
            connection,
            artifact_id=artifact1_id,
            customer_id=customer_id,
            run_id=gate_run_id,
            digest=artifact_digest,
            artifact_type=artifact_type,
            status=artifact_status,
            created_by=owner,
        )
        if artifact2_id is not None:
            _insert_artifact(
                connection,
                artifact_id=artifact2_id,
                customer_id=customer_id,
                run_id=gate_run_id,
                digest=ARTIFACT_DIGEST_2,
                artifact_type=artifact_type,
                status=artifact_status,
                created_by=owner,
            )
        if with_gate:
            details = {
                "expectedArtifactDigest": gate_expected_digest or artifact_digest,
                "productId": (
                    details_product_id
                    if details_product_id is not None
                    else str(product_id)
                ),
                "productRevisionId": (
                    details_revision_id
                    if details_revision_id is not None
                    else str(revision_id)
                ),
            }
            reason_code = (
                "HUNT_PUBLISHED" if gate_outcome == "ACCEPT" else "HUMAN_REJECTED"
            )
            _insert_gate(
                connection,
                customer_id=customer_id,
                run_id=gate_run_id,
                artifact_id=artifact1_id,
                gate=gate_name,
                outcome=gate_outcome,
                reason_code=reason_code,
                details=details,
                decided_by=reviewer,
            )
    return {
        "product_id": product_id,
        "revision_id": revision_id,
        "run_id": run_id,
        "gate_run_id": gate_run_id,
        "artifact_ids": [artifact1_id]
        + ([artifact2_id] if artifact2_id is not None else []),
        "artifact_digest": artifact_digest,
        "refs": refs,
        "title": title,
        "body": body,
        "digest": digest,
    }


# ----------------------------------------------------------- db query helpers


def _scalar(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params or {}).scalar_one()


def _rows(
    engine: Engine, sql: str, params: dict[str, Any] | None = None
) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


def _artifact_rows(engine: Engine, product_id: str | uuid.UUID) -> list[dict[str, Any]]:
    rows = _rows(
        engine,
        "SELECT id, customer_id, product_id, revision_id, content_digest, format, "
        "actor_id, created_at, payload FROM products.export_artifacts "
        "WHERE product_id = :pid ORDER BY created_at, id",
        {"pid": product_id},
    )
    return [
        {
            "id": row[0],
            "customer_id": row[1],
            "product_id": row[2],
            "revision_id": row[3],
            "content_digest": row[4],
            "format": row[5],
            "actor_id": row[6],
            "created_at": row[7],
            "payload": row[8],
        }
        for row in rows
    ]


def _audit_rows(engine: Engine, product_id: str | uuid.UUID) -> list[dict[str, Any]]:
    rows = _rows(
        engine,
        "SELECT id, actor_id, action, object_type, object_id, customer_id, "
        "revision_id, payload FROM governance.audit_events "
        "WHERE object_id = :pid AND action = 'product.export.created' "
        "ORDER BY occurred_at, id",
        {"pid": product_id},
    )
    return [
        {
            "id": row[0],
            "actor_id": row[1],
            "action": row[2],
            "object_type": row[3],
            "object_id": row[4],
            "customer_id": row[5],
            "revision_id": row[6],
            "payload": row[7],
        }
        for row in rows
    ]


def _export(
    client: TestClient,
    product_id: str | uuid.UUID,
    revision_id: str | uuid.UUID,
    *,
    user: uuid.UUID = EXPORTER_A,
    export_format: str = "md",
    expected_revision_id: str | uuid.UUID | None = None,
) -> Any:
    return client.post(
        f"{BASE}/products/{product_id}/exports",
        json={
            "revision_id": str(revision_id),
            "expected_revision_id": str(expected_revision_id or revision_id),
            "format": export_format,
        },
        headers=_headers(user),
    )


def _download(
    client: TestClient,
    product_id: str | uuid.UUID,
    export_id: str,
    *,
    user: uuid.UUID = EXPORTER_A,
) -> Any:
    return client.get(
        f"{BASE}/products/{product_id}/export",
        params={"export_id": export_id},
        headers=_headers(user),
    )


def _expected_payload(
    *,
    product_id: str | uuid.UUID,
    revision_id: str | uuid.UUID,
    revision_no: int,
    title: str,
    body: str,
    export_format: str,
    refs: Any,
    customer_id: uuid.UUID = CUSTOMER_A,
) -> dict[str, Any]:
    return {
        "schema": "product-export/v1",
        "customer_id": str(customer_id),
        "product_id": str(product_id),
        "revision_id": str(revision_id),
        "revision_no": revision_no,
        "title": title,
        "body": body,
        "format": export_format,
        "source_refs": refs,
    }


def _assert_artifact_and_audit(
    engine: Engine,
    *,
    product_id: uuid.UUID,
    revision_id: uuid.UUID,
    actor_id: uuid.UUID,
    expected_payload: dict[str, Any],
    export_id: str | None = None,
) -> dict[str, Any]:
    digest = canonical_digest(expected_payload)
    artifacts = _artifact_rows(engine, product_id)
    if export_id is not None:
        matching = [row for row in artifacts if str(row["id"]) == export_id]
        assert len(matching) == 1
        artifact = matching[0]
    else:
        assert len(artifacts) == 1
        artifact = artifacts[0]
    assert artifact["product_id"] == product_id
    assert artifact["revision_id"] == revision_id
    assert artifact["customer_id"] == CUSTOMER_A
    assert artifact["content_digest"] == digest
    assert artifact["content_digest"] == canonical_digest(artifact["payload"])
    assert artifact["payload"] == expected_payload
    assert artifact["format"] == expected_payload["format"]
    assert artifact["actor_id"] == actor_id

    audits = _audit_rows(engine, product_id)
    matching_audits = [
        row for row in audits if row["payload"]["export_id"] == str(artifact["id"])
    ]
    assert len(matching_audits) == 1
    audit = matching_audits[0]
    assert audit["actor_id"] == actor_id
    assert audit["action"] == "product.export.created"
    assert audit["object_type"] == "product"
    assert audit["object_id"] == product_id
    assert audit["customer_id"] == CUSTOMER_A
    assert audit["revision_id"] == revision_id
    assert audit["payload"] == {
        "export_id": str(artifact["id"]),
        "format": expected_payload["format"],
        "content_digest": digest,
    }
    return artifact


# --------------------------------------------------------------- INTEL tests


@db
def test_intel_export_happy_md_json_idempotent_and_exact_payload(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    title = "Intel notification title"
    body = "Synthetic intel notification body."
    # Stored order is deliberately [match, report]; the export normalizes it.
    stored_refs = list(
        reversed(
            _intel_refs(
                REPORT_REV_A,
                MATCH_REV_A,
                report_digest=REPORT_DIGEST_A,
                match_digest=MATCH_DIGEST_A,
            )
        )
    )
    case = _insert_intel_case(engine, refs=stored_refs, title=title, body=body)
    product_id = case["product_id"]
    revision_id = case["revision_id"]
    normalized_refs = _intel_refs(
        REPORT_REV_A,
        MATCH_REV_A,
        report_digest=REPORT_DIGEST_A,
        match_digest=MATCH_DIGEST_A,
    )

    first = _export(client, product_id, revision_id, export_format="md")
    assert first.status_code == 200, first.text
    body_json = first.json()
    assert set(body_json) == EXPORT_OUT_KEYS
    expected_md_payload = _expected_payload(
        product_id=product_id,
        revision_id=revision_id,
        revision_no=1,
        title=title,
        body=body,
        export_format="md",
        refs=normalized_refs,
    )
    assert body_json["product_id"] == str(product_id)
    assert body_json["revision_id"] == str(revision_id)
    assert body_json["source_refs"] == normalized_refs
    assert body_json["format"] == "md"
    assert body_json["actor_id"] == str(EXPORTER_A)
    assert body_json["content_digest"] == canonical_digest(expected_md_payload)
    assert body_json["content_digest"] == canonical_digest(
        _expected_payload(
            product_id=product_id,
            revision_id=revision_id,
            revision_no=1,
            title=title,
            body=body,
            export_format="md",
            refs=normalized_refs,
        )
    )
    md_artifact = _assert_artifact_and_audit(
        engine,
        product_id=product_id,
        revision_id=revision_id,
        actor_id=EXPORTER_A,
        expected_payload=expected_md_payload,
        export_id=body_json["id"],
    )
    assert str(md_artifact["id"]) == body_json["id"]

    downloaded = _download(client, product_id, body_json["id"])
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["content-type"].startswith("text/markdown")
    expected_md = (
        f"# {title}\n"
        "\n"
        f"{body}\n"
        "\n"
        "## Source refs\n"
        "\n"
        f"- report: {REPORT_REV_A} ({REPORT_DIGEST_A})\n"
        f"- match: {MATCH_REV_A} ({MATCH_DIGEST_A})\n"
    )
    assert downloaded.text == expected_md
    assert downloaded.text.index("- report:") < downloaded.text.index("- match:")

    repeat_md = _export(client, product_id, revision_id, export_format="md")
    assert repeat_md.status_code == 200, repeat_md.text
    assert repeat_md.json()["id"] == body_json["id"]
    assert len(_artifact_rows(engine, product_id)) == 1
    assert len(_audit_rows(engine, product_id)) == 1

    json_export = _export(client, product_id, revision_id, export_format="json")
    assert json_export.status_code == 200, json_export.text
    json_body = json_export.json()
    assert set(json_body) == EXPORT_OUT_KEYS
    assert json_body["id"] != body_json["id"]
    assert json_body["source_refs"] == normalized_refs
    expected_json_payload = _expected_payload(
        product_id=product_id,
        revision_id=revision_id,
        revision_no=1,
        title=title,
        body=body,
        export_format="json",
        refs=normalized_refs,
    )
    assert json_body["content_digest"] == canonical_digest(expected_json_payload)
    assert len(_artifact_rows(engine, product_id)) == 2
    assert len(_audit_rows(engine, product_id)) == 2
    _assert_artifact_and_audit(
        engine,
        product_id=product_id,
        revision_id=revision_id,
        actor_id=EXPORTER_A,
        expected_payload=expected_json_payload,
        export_id=json_body["id"],
    )

    json_download = _download(client, product_id, json_body["id"])
    assert json_download.status_code == 200, json_download.text
    assert json_download.headers["content-type"].startswith("application/json")
    assert json_download.text == json.dumps(
        expected_json_payload, sort_keys=True, indent=2, ensure_ascii=False
    )
    assert json.loads(json_download.text)["schema"] == "product-export/v1"

    repeat_json = _export(client, product_id, revision_id, export_format="json")
    assert repeat_json.status_code == 200, repeat_json.text
    assert repeat_json.json()["id"] == json_body["id"]
    assert len(_artifact_rows(engine, product_id)) == 2
    assert len(_audit_rows(engine, product_id)) == 2

    listed = client.get(
        f"{BASE}/products/{product_id}/exports", headers=HEADERS_EXPORTER_A
    )
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert {row["id"] for row in rows} == {body_json["id"], json_body["id"]}
    assert all(row["source_refs"] == normalized_refs for row in rows)

    # No analysis/hypothesis gate is required: the product has no hypothesis
    # and the no-match match revision exports just as well.
    no_match = _insert_intel_case(engine, match_revision_id=MATCH_REV_A_NO_MATCH)
    assert (
        _scalar(
            engine,
            "SELECT hypothesis_id IS NULL FROM products.products WHERE id = :id",
            {"id": no_match["product_id"]},
        )
        is True
    )
    no_match_export = _export(
        client, no_match["product_id"], no_match["revision_id"]
    )
    assert no_match_export.status_code == 200, no_match_export.text
    assert no_match_export.json()["source_refs"] == _intel_refs(
        REPORT_REV_A,
        MATCH_REV_A_NO_MATCH,
        report_digest=REPORT_DIGEST_A,
        match_digest=MATCH_DIGEST_A_NO_MATCH,
    )


@db
def test_intel_export_rejects_author_after_provenance_gate(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    mr_valid, digest_valid = _new_match_revision(engine)
    valid = _insert_intel_case(
        engine,
        match_revision_id=mr_valid,
        refs=_intel_refs(
            REPORT_REV_A,
            mr_valid,
            report_digest=REPORT_DIGEST_A,
            match_digest=digest_valid,
        ),
    )
    author_try = _export(
        client, valid["product_id"], valid["revision_id"], user=AUTHOR_A
    )
    assert author_try.status_code == 403, author_try.text
    assert author_try.json()["code"] == "FORBIDDEN"
    assert _artifact_rows(engine, valid["product_id"]) == []
    assert _audit_rows(engine, valid["product_id"]) == []

    mr_broken, _ = _new_match_revision(engine)
    broken = _insert_intel_case(engine, match_revision_id=mr_broken, refs=[])
    broken_try = _export(
        client, broken["product_id"], broken["revision_id"], user=AUTHOR_A
    )
    _assert_http_provenance_refusal(broken_try)
    assert _artifact_rows(engine, broken["product_id"]) == []
    assert _audit_rows(engine, broken["product_id"]) == []


@db
def test_intel_export_refuses_db_provenance_mismatches(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    cases: list[tuple[str, dict[str, Any]]] = []

    mr1, d1 = _new_match_revision(engine)
    cases.append(
        (
            "report-digest-mismatch",
            {
                "match_revision_id": mr1,
                "refs": _intel_refs(
                    REPORT_REV_A,
                    mr1,
                    report_digest=WRONG_DIGEST,
                    match_digest=d1,
                ),
            },
        )
    )
    mr2, d2 = _new_match_revision(engine)
    cases.append(
        (
            "report-revision-mismatch",
            {
                "match_revision_id": mr2,
                "refs": _intel_refs(
                    REPORT_REV_A_ALT,
                    mr2,
                    report_digest=REPORT_DIGEST_A_ALT,
                    match_digest=d2,
                ),
            },
        )
    )
    mr3, _ = _new_match_revision(engine)
    cases.append(
        (
            "match-digest-mismatch",
            {
                "match_revision_id": mr3,
                "refs": _intel_refs(
                    REPORT_REV_A,
                    mr3,
                    report_digest=REPORT_DIGEST_A,
                    match_digest=WRONG_DIGEST,
                ),
            },
        )
    )
    mr4, d4 = _new_match_revision(engine)
    cases.append(
        (
            "match-ref-revision-mismatch",
            {
                "match_revision_id": mr4,
                "refs": _intel_refs(
                    REPORT_REV_A,
                    uuid.uuid4(),
                    report_digest=REPORT_DIGEST_A,
                    match_digest=d4,
                ),
            },
        )
    )
    mr5, _ = _new_match_revision(engine)
    mr6, d6 = _new_match_revision(engine)
    cases.append(
        (
            "product-match-revision-mismatch",
            {
                "match_revision_id": mr5,
                "refs": _intel_refs(
                    REPORT_REV_A,
                    mr6,
                    report_digest=REPORT_DIGEST_A,
                    match_digest=d6,
                ),
            },
        )
    )
    mr7, d7 = _new_match_revision(
        engine,
        report_revision_id=REPORT_REV_MISSING,
        existing_match_id=MATCH_B,
    )
    cases.append(
        (
            "missing-report-meta",
            {
                "match_revision_id": mr7,
                "refs": _intel_refs(
                    REPORT_REV_MISSING,
                    mr7,
                    report_digest="0" * 64,
                    match_digest=d7,
                ),
            },
        )
    )
    mr8, d8 = _new_match_revision(
        engine,
        report_id=REPORT_B,
        report_revision_id=REPORT_REV_B,
        existing_match_id=MATCH_B,
    )
    cases.append(
        (
            "foreign-tenant-report-meta",
            {
                "match_revision_id": mr8,
                "refs": _intel_refs(
                    REPORT_REV_B,
                    mr8,
                    report_digest=REPORT_DIGEST_B,
                    match_digest=d8,
                ),
            },
        )
    )
    for name, kwargs in cases:
        case = _insert_intel_case(engine, **kwargs)
        response = _export(client, case["product_id"], case["revision_id"])
        _assert_http_provenance_refusal(response)
        assert _artifact_rows(engine, case["product_id"]) == [], name
        assert _audit_rows(engine, case["product_id"]) == [], name


@db
def test_intel_export_refuses_malformed_refs(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    report = {
        "entity": "report",
        "revision_id": str(REPORT_REV_A),
        "digest": REPORT_DIGEST_A,
    }
    match = {
        "entity": "match",
        "revision_id": str(MATCH_REV_A),
        "digest": MATCH_DIGEST_A,
    }
    cases: list[tuple[str, Any]] = [
        ("extra-key", [dict(report, extra="x"), match]),
        ("missing-key", [{"entity": "report", "revision_id": str(REPORT_REV_A)}, match]),
        ("duplicate-entity", [report, dict(report)]),
        ("unknown-entity", [report, dict(match, entity="profile")]),
        ("three-refs", [report, match, report]),
        ("one-ref", [report]),
        ("empty-list", []),
        ("not-a-list", report),
        ("non-dict-ref", [report, ["match", str(MATCH_REV_A), MATCH_DIGEST_A]]),
        ("bad-uuid", [dict(report, revision_id="not-a-uuid"), match]),
        ("numeric-uuid", [dict(report, revision_id=123), match]),
        ("short-digest", [dict(report, digest=REPORT_DIGEST_A[:-1]), match]),
        ("uppercase-digest", [dict(report, digest=REPORT_DIGEST_A.upper()), match]),
        ("nonhex-digest", [dict(report, digest="g" * 64), match]),
        ("numeric-digest", [dict(report, digest=123), match]),
    ]
    for name, refs in cases:
        mr_id, _ = _new_match_revision(engine)
        case = _insert_intel_case(engine, match_revision_id=mr_id, refs=refs)
        response = _export(client, case["product_id"], case["revision_id"])
        _assert_http_provenance_refusal(response)
        assert _artifact_rows(engine, case["product_id"]) == [], name
        assert _audit_rows(engine, case["product_id"]) == [], name


@db
def test_intel_export_stale_revision_and_unknown_format(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    case = _insert_intel_case(engine)
    refs = case["refs"]
    second_rev = _append_revision(
        engine,
        product_id=case["product_id"],
        revision_no=2,
        title="Second intel revision",
        body="Second synthetic intel body.",
        refs=refs,
    )

    stale_rev = _export(
        client,
        case["product_id"],
        case["revision_id"],
        expected_revision_id=case["revision_id"],
    )
    assert stale_rev.status_code == 409, stale_rev.text
    assert stale_rev.json()["message"] == "STALE_REVISION"

    cas = _export(
        client,
        case["product_id"],
        second_rev,
        expected_revision_id=case["revision_id"],
    )
    assert cas.status_code == 409, cas.text
    assert cas.json()["message"] == "STALE_REVISION"

    # STALE_REVISION wins over malformed provenance on a non-head revision.
    broken = _insert_intel_case(
        engine, match_revision_id=MATCH_REV_A_NO_MATCH, refs=[]
    )
    broken_second = _append_revision(
        engine,
        product_id=broken["product_id"],
        revision_no=2,
        refs=[],
        title="Broken second",
        body="Broken body.",
    )
    broken_stale = _export(
        client,
        broken["product_id"],
        broken["revision_id"],
        expected_revision_id=broken["revision_id"],
    )
    assert broken_stale.status_code == 409, broken_stale.text
    assert broken_stale.json()["message"] == "STALE_REVISION"
    assert broken_second != broken["revision_id"]

    for product in (case["product_id"], broken["product_id"]):
        assert _artifact_rows(engine, product) == []
        assert _audit_rows(engine, product) == []

    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    factory = sessionmaker(bind=runtime, expire_on_commit=False)
    identity = Identity(
        user_id=EXPORTER_A,
        email=_email(EXPORTER_A),
        display_name="m13 release exporter",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )
    try:
        with (
            factory() as session,
            pytest.raises(ConflictError) as exc,
            session.begin(),
        ):
            apply_identity_scope(session, identity)
            release.create_export(
                session,
                identity,
                product_id=case["product_id"],
                revision_id=second_rev,
                expected_revision_id=second_rev,
                export_format="pdf",
            )
        assert exc.value.status_code == 409
        assert exc.value.code == "CONFLICT"
        assert exc.value.detail == "Unknown export format"
    finally:
        runtime.dispose()
    assert _artifact_rows(engine, case["product_id"]) == []
    assert _audit_rows(engine, case["product_id"]) == []


@db
def test_export_tenant_isolation_and_404_before_provenance(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    valid = _insert_intel_case(engine)
    other = _insert_intel_case(engine, match_revision_id=MATCH_REV_A_NO_MATCH)
    bad_mr, _ = _new_match_revision(engine)
    malformed = _insert_intel_case(engine, match_revision_id=bad_mr, refs={"bad": "refs"})

    foreign = _export(
        client, valid["product_id"], valid["revision_id"], user=EXPORTER_B
    )
    assert foreign.status_code == 404, foreign.text
    malformed_foreign = _export(
        client, malformed["product_id"], malformed["revision_id"], user=EXPORTER_B
    )
    assert malformed_foreign.status_code == 404, malformed_foreign.text
    missing_product = _export(
        client, uuid.uuid4(), uuid.uuid4(), user=EXPORTER_A
    )
    assert missing_product.status_code == 404, missing_product.text
    missing_revision = _export(
        client, valid["product_id"], uuid.uuid4(), user=EXPORTER_A
    )
    assert missing_revision.status_code == 404, missing_revision.text
    other_product_revision = _export(
        client, valid["product_id"], other["revision_id"], user=EXPORTER_A
    )
    assert other_product_revision.status_code == 404, other_product_revision.text
    assert (
        client.get(
            f"{BASE}/products/{valid['product_id']}/exports", headers=HEADERS_EXPORTER_B
        ).status_code
        == 404
    )

    for product in (
        valid["product_id"],
        other["product_id"],
        malformed["product_id"],
    ):
        assert _artifact_rows(engine, product) == []
        assert _audit_rows(engine, product) == []

    hunt_b = _insert_hunt_case(engine, customer_id=CUSTOMER_B)
    exported_b = _export(
        client,
        hunt_b["product_id"],
        hunt_b["revision_id"],
        user=EXPORTER_B,
    )
    assert exported_b.status_code == 200, exported_b.text
    assert exported_b.json()["actor_id"] == str(EXPORTER_B)
    foreign_hunt = _export(
        client,
        hunt_b["product_id"],
        hunt_b["revision_id"],
        user=EXPORTER_A,
    )
    assert foreign_hunt.status_code == 404, foreign_hunt.text
    assert len(_artifact_rows(engine, hunt_b["product_id"])) == 1
    assert len(_audit_rows(engine, hunt_b["product_id"])) == 1


# ---------------------------------------------------------------- HUNT tests


@db
def test_hunt_export_happy_md_json_idempotent_and_exact_payload(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    case = _insert_hunt_case(engine, second_artifact=True)
    product_id = case["product_id"]
    revision_id = case["revision_id"]
    artifact1_id, artifact2_id = case["artifact_ids"]
    stored_refs = [
        {"artifactId": str(artifact2_id), "digest": ARTIFACT_DIGEST_2},
        {"artifactId": str(artifact1_id), "digest": ARTIFACT_DIGEST_1},
    ]
    assert case["refs"] == stored_refs
    title = case["title"]
    body = case["body"]

    first = _export(client, product_id, revision_id, export_format="md")
    assert first.status_code == 200, first.text
    body_json = first.json()
    assert set(body_json) == EXPORT_OUT_KEYS
    expected_md_payload = _expected_payload(
        product_id=product_id,
        revision_id=revision_id,
        revision_no=1,
        title=title,
        body=body,
        export_format="md",
        refs=stored_refs,
    )
    assert body_json["source_refs"] == stored_refs
    assert body_json["content_digest"] == canonical_digest(expected_md_payload)
    assert body_json["actor_id"] == str(EXPORTER_A)
    assert body_json["format"] == "md"
    _assert_artifact_and_audit(
        engine,
        product_id=product_id,
        revision_id=revision_id,
        actor_id=EXPORTER_A,
        expected_payload=expected_md_payload,
        export_id=body_json["id"],
    )

    downloaded = _download(client, product_id, body_json["id"])
    assert downloaded.status_code == 200, downloaded.text
    expected_md = (
        f"# {title}\n"
        "\n"
        f"{body}\n"
        "\n"
        "## Source refs\n"
        "\n"
        f"- artifact: {artifact2_id} ({ARTIFACT_DIGEST_2})\n"
        f"- artifact: {artifact1_id} ({ARTIFACT_DIGEST_1})\n"
    )
    assert downloaded.text == expected_md
    assert downloaded.text.index(f"- artifact: {artifact2_id}") < downloaded.text.index(
        f"- artifact: {artifact1_id}"
    )

    repeat_md = _export(client, product_id, revision_id)
    assert repeat_md.status_code == 200, repeat_md.text
    assert repeat_md.json()["id"] == body_json["id"]
    assert len(_artifact_rows(engine, product_id)) == 1
    assert len(_audit_rows(engine, product_id)) == 1

    json_export = _export(client, product_id, revision_id, export_format="json")
    assert json_export.status_code == 200, json_export.text
    json_body = json_export.json()
    assert json_body["id"] != body_json["id"]
    assert json_body["source_refs"] == stored_refs
    expected_json_payload = _expected_payload(
        product_id=product_id,
        revision_id=revision_id,
        revision_no=1,
        title=title,
        body=body,
        export_format="json",
        refs=stored_refs,
    )
    assert json_body["content_digest"] == canonical_digest(expected_json_payload)
    assert len(_artifact_rows(engine, product_id)) == 2
    assert len(_audit_rows(engine, product_id)) == 2
    _assert_artifact_and_audit(
        engine,
        product_id=product_id,
        revision_id=revision_id,
        actor_id=EXPORTER_A,
        expected_payload=expected_json_payload,
        export_id=json_body["id"],
    )
    json_download = _download(client, product_id, json_body["id"])
    assert json_download.status_code == 200, json_download.text
    assert json_download.text == json.dumps(
        expected_json_payload, sort_keys=True, indent=2, ensure_ascii=False
    )
    assert json.loads(json_download.text)["schema"] == "product-export/v1"

    repeat_json = _export(client, product_id, revision_id, export_format="json")
    assert repeat_json.status_code == 200, repeat_json.text
    assert repeat_json.json()["id"] == json_body["id"]
    assert len(_artifact_rows(engine, product_id)) == 2
    assert len(_audit_rows(engine, product_id)) == 2


@db
def test_hunt_export_refuses_missing_or_wrong_h3_accept(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    cases: list[tuple[str, dict[str, Any]]] = [
        ("no-gate", {"with_gate": False}),
        ("reject-gate", {"gate_outcome": "REJECT"}),
        ("h2-accept", {"gate_name": "H2"}),
        ("accept-on-other-run", {"gate_on_other_run": True}),
        ("wrong-artifact-type", {"artifact_type": "HUNT_OUTCOME"}),
        ("proposed-artifact", {"artifact_status": "PROPOSED"}),
        ("expected-digest-mismatch", {"gate_expected_digest": WRONG_DIGEST}),
        ("details-product-mismatch", {"details_product_id": str(uuid.uuid4())}),
        ("details-revision-mismatch", {"details_revision_id": str(uuid.uuid4())}),
    ]
    for name, kwargs in cases:
        case = _insert_hunt_case(engine, **kwargs)
        response = _export(client, case["product_id"], case["revision_id"])
        _assert_http_provenance_refusal(response)
        assert _artifact_rows(engine, case["product_id"]) == [], name
        assert _audit_rows(engine, case["product_id"]) == [], name

    # A valid ACCEPT in tenant B cannot satisfy a tenant A product, and is not
    # visible to tenant A at all.
    hunt_b = _insert_hunt_case(engine, customer_id=CUSTOMER_B)
    foreign_try = _export(
        client, hunt_b["product_id"], hunt_b["revision_id"], user=EXPORTER_B
    )
    # Tenant B has its own ACCEPT and exports fine; tenant A sees 404 instead.
    assert foreign_try.status_code == 200, foreign_try.text
    hunt_a_no_gate = _insert_hunt_case(engine, with_gate=False)
    assert (
        _export(
            client,
            hunt_a_no_gate["product_id"],
            hunt_a_no_gate["revision_id"],
            user=EXPORTER_A,
        ).status_code
        == 409
    )
    assert _artifact_rows(engine, hunt_a_no_gate["product_id"]) == []


@db
def test_hunt_export_refuses_malformed_refs(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    first_id = uuid.uuid4()
    second_id = uuid.uuid4()
    first = {"artifactId": str(first_id), "digest": ARTIFACT_DIGEST_1}
    cases: list[tuple[str, Any]] = [
        ("empty", []),
        ("not-a-list", first),
        ("non-dict-ref", [first, [str(second_id), ARTIFACT_DIGEST_2]]),
        ("missing-artifact-id", [{"digest": ARTIFACT_DIGEST_1}]),
        ("missing-digest", [{"artifactId": str(first_id)}]),
        ("extra-key", [dict(first, entity="report")]),
        ("bad-uuid", [dict(first, artifactId="not-a-uuid")]),
        ("numeric-uuid", [dict(first, artifactId=123)]),
        ("short-digest", [dict(first, digest=ARTIFACT_DIGEST_1[:-1])]),
        ("uppercase-digest", [dict(first, digest="A" * 64)]),
        ("nonhex-digest", [dict(first, digest="g" * 64)]),
        ("numeric-digest", [dict(first, digest=123)]),
        ("duplicate-artifact", [first, dict(first, digest=ARTIFACT_DIGEST_2)]),
        ("duplicate-artifact-equivalent", [first, dict(first, artifactId=first_id.hex)]),
    ]
    for name, refs in cases:
        case = _insert_hunt_case(engine, refs=refs)
        response = _export(client, case["product_id"], case["revision_id"])
        _assert_http_provenance_refusal(response)
        assert _artifact_rows(engine, case["product_id"]) == [], name
        assert _audit_rows(engine, case["product_id"]) == [], name


@db
def test_hunt_export_rejects_revision_author_after_h3_gate(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    valid = _insert_hunt_case(engine)
    author_try = _export(
        client, valid["product_id"], valid["revision_id"], user=AUTHOR_A
    )
    assert author_try.status_code == 403, author_try.text
    assert author_try.json()["code"] == "FORBIDDEN"
    assert _artifact_rows(engine, valid["product_id"]) == []
    assert _audit_rows(engine, valid["product_id"]) == []

    no_gate = _insert_hunt_case(engine, with_gate=False)
    author_no_gate = _export(
        client, no_gate["product_id"], no_gate["revision_id"], user=AUTHOR_A
    )
    _assert_http_provenance_refusal(author_no_gate)
    assert _artifact_rows(engine, no_gate["product_id"]) == []
    assert _audit_rows(engine, no_gate["product_id"]) == []


@db
def test_hunt_export_stale_revision_precedes_provenance(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    case = _insert_hunt_case(engine, with_gate=False)
    stale = _export(
        client,
        case["product_id"],
        case["revision_id"],
        expected_revision_id=uuid.uuid4(),
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["message"] == "STALE_REVISION"
    assert _artifact_rows(engine, case["product_id"]) == []
    assert _audit_rows(engine, case["product_id"]) == []


# ------------------------------------------------------ ANALYSIS_BRIEF tests


@db
def test_analysis_brief_export_remains_byte_for_byte_unchanged(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    case = _insert_brief_case(engine)
    product_id = case["product_id"]
    revision_id = case["revision_id"]
    title = case["title"]
    body = case["body"]
    refs = _brief_refs()

    author_try = _export(
        client, product_id, revision_id, user=AUTHOR_A
    )
    assert author_try.status_code == 403, author_try.text
    assert _artifact_rows(engine, product_id) == []
    assert _audit_rows(engine, product_id) == []

    first = _export(client, product_id, revision_id)
    assert first.status_code == 200, first.text
    body_json = first.json()
    assert body_json["source_refs"] == refs
    expected_md_payload = _expected_payload(
        product_id=product_id,
        revision_id=revision_id,
        revision_no=1,
        title=title,
        body=body,
        export_format="md",
        refs=refs,
    )
    assert body_json["content_digest"] == canonical_digest(expected_md_payload)
    _assert_artifact_and_audit(
        engine,
        product_id=product_id,
        revision_id=revision_id,
        actor_id=EXPORTER_A,
        expected_payload=expected_md_payload,
        export_id=body_json["id"],
    )
    downloaded = _download(client, product_id, body_json["id"])
    assert downloaded.status_code == 200, downloaded.text
    expected_md = (
        f"# {title}\n"
        "\n"
        f"{body}\n"
        "\n"
        "## Source refs\n"
        "\n"
        f"- report: {REPORT_REV_A} ({REPORT_DIGEST_A})\n"
        f"- profile: {PROFILE_REV_A} ({PROFILE_DIGEST_A})\n"
        f"- match: {MATCH_REV_A} ({MATCH_DIGEST_A})\n"
        f"- hypothesis: {HYPOTHESIS_REV_A} ({HYPOTHESIS_DIGEST_A})\n"
    )
    assert downloaded.text == expected_md

    repeat = _export(client, product_id, revision_id)
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["id"] == body_json["id"]
    assert len(_artifact_rows(engine, product_id)) == 1
    assert len(_audit_rows(engine, product_id)) == 1

    json_export = _export(client, product_id, revision_id, export_format="json")
    assert json_export.status_code == 200, json_export.text
    expected_json_payload = dict(expected_md_payload, format="json")
    assert json_export.json()["source_refs"] == refs
    assert json_export.json()["content_digest"] == canonical_digest(
        expected_json_payload
    )
    assert len(_artifact_rows(engine, product_id)) == 2
    assert len(_audit_rows(engine, product_id)) == 2
    json_download = _download(client, product_id, json_export.json()["id"])
    assert json_download.status_code == 200, json_download.text
    assert json_download.text == json.dumps(
        expected_json_payload, sort_keys=True, indent=2, ensure_ascii=False
    )


@db
def test_analysis_brief_stale_not_approved_and_author_regressions(
    seeded: tuple[Engine, TestClient],
) -> None:
    engine, client = seeded
    case = _insert_brief_case(engine)
    product_id = case["product_id"]
    refs = _brief_refs()
    second_rev = _append_revision(
        engine,
        product_id=product_id,
        revision_no=2,
        title="Brief second revision",
        body="Brief second body.",
        refs=refs,
    )

    stale_rev = _export(
        client, product_id, case["revision_id"], expected_revision_id=case["revision_id"]
    )
    assert stale_rev.status_code == 409, stale_rev.text
    assert stale_rev.json()["message"] == "STALE_REVISION"
    cas = _export(
        client, product_id, second_rev, expected_revision_id=case["revision_id"]
    )
    assert cas.status_code == 409, cas.text
    assert cas.json()["message"] == "STALE_REVISION"

    author_try = _export(client, product_id, second_rev, user=AUTHOR_A)
    assert author_try.status_code == 403, author_try.text

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE analysis.hypotheses SET status = 'DRAFT' WHERE id = :id"),
            {"id": HYPOTHESIS_A},
        )
    not_approved = _export(client, product_id, second_rev)
    assert not_approved.status_code == 409, not_approved.text
    assert not_approved.json()["message"] == "NOT_APPROVED"
    assert _artifact_rows(engine, product_id) == []
    assert _audit_rows(engine, product_id) == []

    # Existing strict 4-entity refs check is unchanged.
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE analysis.hypotheses SET status = 'APPROVED' WHERE id = :id"),
            {"id": HYPOTHESIS_A},
        )
    bad_rev = _append_revision(
        engine,
        product_id=product_id,
        revision_no=3,
        title="Brief bad refs",
        body="Brief bad refs body.",
        refs=refs[:3],
    )
    bad_refs = _export(client, product_id, bad_rev)
    assert bad_refs.status_code == 409, bad_refs.text
    assert bad_refs.json()["code"] == "CONFLICT"
    assert _artifact_rows(engine, product_id) == []
    assert _audit_rows(engine, product_id) == []
