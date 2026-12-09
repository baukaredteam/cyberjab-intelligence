"""Approved export (M5-A): head-only, human-approved, digest-idempotent."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.config import AppEnv
from app.interfaces.analyst_api.export_routes import router as export_router
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
REVIEWER = {"X-Dev-User": "reviewer@cyberjab.local"}
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}

DENYLIST = (
    "Threadlinqs",
    "threadlinqs.com",
    "intel.threadlinqs.com",
    "tl-creds",
    "Threadlinqs Purple",
)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert RUNTIME_URL
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        database_url=RUNTIME_URL,
    )
    app = create_app(settings)
    # M5-E registers this router in the shared analyst router; the slice mounts
    # it here so the exporter is exercised end to end without touching M5-E.
    app.include_router(export_router)
    with TestClient(app) as test_client:
        yield test_client


def _fresh_match_revision(org_id: str) -> str:
    """Clone a well-formed MATCH revision for one tenant.

    This is the same shape a relevance re-import produces, without running a
    global recompute that would touch operator fixtures owned by other tests.
    """
    assert MIGRATOR_URL
    org = uuid.UUID(org_id)
    engine = create_engine(MIGRATOR_URL)
    revision_id = uuid.uuid4()
    digest = hashlib.sha256(revision_id.bytes).hexdigest()
    try:
        with engine.begin() as connection:
            current = connection.execute(
                text(
                    "SELECT mr.id, mr.match_id, mr.revision_no "
                    "FROM relevance.match_revisions mr "
                    "JOIN relevance.matches m ON m.id = mr.match_id "
                    "WHERE m.customer_id = :org AND mr.outcome = 'MATCH' "
                    "AND mr.factors <> '[]'::jsonb "
                    "ORDER BY mr.created_at DESC, mr.revision_no DESC LIMIT 1"
                ),
                {"org": org},
            ).one()
            next_no = int(
                connection.execute(
                    text(
                        "SELECT coalesce(max(revision_no), 0) + 1 "
                        "FROM relevance.match_revisions WHERE match_id = :match"
                    ),
                    {"match": current[1]},
                ).scalar_one()
            )
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions "
                    "(id, match_id, customer_id, report_id, report_revision_id, "
                    "profile_revision_id, pir_revision_id, inventory_revision_id, "
                    "overrides_revision_id, revision_no, rule_version, outcome, "
                    "rationale, factors, content_digest, actor) "
                    "SELECT :new_id, match_id, customer_id, report_id, "
                    "report_revision_id, profile_revision_id, pir_revision_id, "
                    "inventory_revision_id, overrides_revision_id, :revision_no, "
                    "rule_version, outcome, rationale, factors, :digest, 'system' "
                    "FROM relevance.match_revisions WHERE id = :current"
                ),
                {
                    "new_id": revision_id,
                    "revision_no": next_no,
                    "digest": digest,
                    "current": current[0],
                },
            )
            connection.execute(
                text(
                    "UPDATE relevance.matches SET current_revision_id = :revision, "
                    "effective_revision_id = :revision WHERE id = :match"
                ),
                {"revision": revision_id, "match": current[1]},
            )
    finally:
        engine.dispose()
    return str(revision_id)


def _org_id(client: TestClient, name: str) -> str:
    rows = client.get(f"{BASE}/customers", headers=ANALYST).json()
    return next(row["id"] for row in rows if row["name"] == name)


def _approved_analysis(
    client: TestClient, organization: str = "Northwind Aviation"
) -> dict[str, str]:
    org_id = _org_id(client, organization)
    match_revision_id = _fresh_match_revision(org_id)
    started = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": match_revision_id,
            "title": "Export flow",
            "statement": "Initial",
            "rationale": "Initial",
        },
        headers=ANALYST,
    ).json()
    edited = client.patch(
        f"{BASE}/analyses/{started['id']}/hypothesis",
        json={
            "expected_revision": started["hypothesis"]["current_revision"]["revision_no"],
            "statement": f"Exportable {uuid.uuid4()}",
            "rationale": "Rationale",
            "alternatives": "Alternative",
            "criteria": "Criterion",
        },
        headers=ANALYST,
    ).json()
    revision = edited["hypothesis"]["current_revision"]
    submitted = client.post(
        f"{BASE}/analyses/{started['id']}/submit",
        json={"expected_revision": revision["revision_no"]},
        headers=ANALYST,
    )
    assert submitted.status_code == 200, submitted.text
    approved = client.post(
        f"{BASE}/analyses/{started['id']}/review-decisions",
        json={
            "revision_id": revision["id"],
            "decision": "APPROVE",
            "rationale": "Approved for export",
        },
        headers=REVIEWER,
    )
    assert approved.status_code == 200, approved.text
    return {
        "analysis_id": started["id"],
        "revision_id": revision["id"],
        "org_id": org_id,
    }


def _product(
    client: TestClient,
    analysis_id: str,
    *,
    title: str = "Export draft",
    drafter: dict[str, str] = ANALYST,
) -> dict[str, object]:
    created = client.post(
        f"{BASE}/products",
        json={"analysis_id": analysis_id, "title": title, "body": "Synthetic body."},
        headers=drafter,
    )
    assert created.status_code == 200, created.text
    return created.json()  # type: ignore[no-any-return]


def _revision_id(product: dict[str, object]) -> str:
    revision = product["current_revision"]
    assert isinstance(revision, dict)
    return str(revision["id"])


def _export(
    client: TestClient,
    product: dict[str, object],
    *,
    headers: dict[str, str] = REVIEWER,
    export_format: str = "md",
    expected_revision_id: str | None = None,
    extra: dict[str, object] | None = None,
) -> object:
    revision = product["current_revision"]
    assert isinstance(revision, dict)
    body: dict[str, object] = {
        "revision_id": revision["id"],
        "expected_revision_id": expected_revision_id or revision["id"],
        "format": export_format,
    }
    if extra:
        body.update(extra)
    return client.post(
        f"{BASE}/products/{product['id']}/exports", json=body, headers=headers
    )


def _artifact_count(product_id: str) -> int:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with engine.connect() as connection:
            return int(
                connection.execute(
                    text(
                        "SELECT count(*) FROM products.export_artifacts "
                        "WHERE product_id = :product"
                    ),
                    {"product": product_id},
                ).scalar_one()
            )
    finally:
        engine.dispose()


def _stored_digest(export_id: str) -> str:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with engine.connect() as connection:
            payload = connection.execute(
                text(
                    "SELECT payload FROM products.export_artifacts WHERE id = :id"
                ),
                {"id": export_id},
            ).scalar_one()
    finally:
        engine.dispose()
    return canonical_digest(json.loads(payload) if isinstance(payload, str) else payload)


def _set_hypothesis_status(analysis_id: str, status: str) -> None:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE analysis.hypotheses SET status = :status "
                    "WHERE analysis_id = :analysis"
                ),
                {"status": status, "analysis": analysis_id},
            )
    finally:
        engine.dispose()


def test_export_requires_the_approved_head(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"], drafter=ANALYST)

    _set_hypothesis_status(submitted["analysis_id"], "DRAFT")
    refused = _export(client, product)
    assert refused.status_code == 409, refused.text  # type: ignore[attr-defined]
    assert refused.json()["message"] == "NOT_APPROVED"  # type: ignore[attr-defined]
    assert _artifact_count(str(product["id"])) == 0


def test_export_rejects_a_stale_revision_and_cas_mismatch(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    first = _product(client, submitted["analysis_id"], title="First")
    second = _product(client, submitted["analysis_id"], title="Second")
    first_revision = first["current_revision"]
    assert isinstance(first_revision, dict)

    stale = _export(
        client,
        {**second, "current_revision": first_revision},
    )
    assert stale.status_code == 409, stale.text  # type: ignore[attr-defined]
    assert stale.json()["message"] == "STALE_REVISION"  # type: ignore[attr-defined]

    cas = _export(
        client, second, expected_revision_id=str(first_revision["id"])
    )
    assert cas.status_code == 409, cas.text  # type: ignore[attr-defined]
    assert cas.json()["message"] == "STALE_REVISION"  # type: ignore[attr-defined]

    missing = client.post(
        f"{BASE}/products/{second['id']}/exports",
        json={
            "revision_id": str(uuid.uuid4()),
            "expected_revision_id": str(uuid.uuid4()),
            "format": "md",
        },
        headers=REVIEWER,
    )
    assert missing.status_code == 404


def test_export_is_idempotent_on_the_same_digest(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"], drafter=ANALYST)

    first = _export(client, product)
    second = _export(client, product)
    assert first.status_code == 200, first.text  # type: ignore[attr-defined]
    assert second.status_code == 200, second.text  # type: ignore[attr-defined]
    assert first.json()["id"] == second.json()["id"]  # type: ignore[attr-defined]
    assert _artifact_count(str(product["id"])) == 1

    other_format = _export(client, product, export_format="json")
    assert other_format.status_code == 200, other_format.text  # type: ignore[attr-defined]
    assert other_format.json()["id"] != first.json()["id"]  # type: ignore[attr-defined]
    assert _artifact_count(str(product["id"])) == 2


def test_export_refuses_the_draft_author(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"], drafter=ANALYST)

    refused = _export(client, product, headers=ANALYST)
    assert refused.status_code == 403, refused.text  # type: ignore[attr-defined]
    assert _artifact_count(str(product["id"])) == 0


def test_export_carries_the_four_exact_source_refs(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"], drafter=ANALYST)

    exported = _export(client, product)
    assert exported.status_code == 200, exported.text  # type: ignore[attr-defined]
    body = exported.json()  # type: ignore[attr-defined]
    refs = body["source_refs"]
    assert {ref["entity"] for ref in refs} == {
        "report",
        "profile",
        "match",
        "hypothesis",
    }
    by_entity = {ref["entity"]: ref for ref in refs}
    assert by_entity["hypothesis"]["revision_id"] == submitted["revision_id"]
    detail = client.get(
        f"{BASE}/analyses/{submitted['analysis_id']}", headers=ANALYST
    ).json()
    assert by_entity["match"]["revision_id"] == detail["match_revision_id"]
    assert by_entity["profile"]["revision_id"] == detail["profile_revision_id"]
    assert (
        by_entity["hypothesis"]["digest"]
        == detail["hypothesis"]["current_revision"]["content_digest"]
    )
    assert all(len(ref["digest"]) == 64 for ref in refs)
    assert len(body["content_digest"]) == 64
    assert _stored_digest(str(body["id"])) == body["content_digest"]


def test_export_download_is_scoped_and_free_of_provider_terms(
    client: TestClient,
) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"], drafter=ANALYST)
    exported = _export(client, product).json()  # type: ignore[attr-defined]

    listed = client.get(
        f"{BASE}/products/{product['id']}/exports", headers=REVIEWER
    )
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [exported["id"]]

    downloaded = client.get(
        f"{BASE}/products/{product['id']}/export",
        params={"export_id": exported["id"]},
        headers=REVIEWER,
    )
    assert downloaded.status_code == 200, downloaded.text
    assert "attachment" in downloaded.headers["content-disposition"]
    assert downloaded.headers["content-type"].startswith("text/markdown")
    document = downloaded.text
    assert "Synthetic body." in document
    assert all(ref["digest"] in document for ref in exported["source_refs"])
    for term in DENYLIST:
        assert term not in document

    latest = client.get(f"{BASE}/products/{product['id']}/export", headers=REVIEWER)
    assert latest.status_code == 200
    assert latest.text == document

    # The second identity only sees tenant A: a tenant B product is a 404.
    other = _approved_analysis(client, "Meridian Fintech")
    foreign_product = _product(client, other["analysis_id"], drafter=ANALYST)
    foreign_revision = _revision_id(foreign_product)
    assert (
        client.post(
            f"{BASE}/products/{foreign_product['id']}/exports",
            json={
                "revision_id": foreign_revision,
                "expected_revision_id": foreign_revision,
                "format": "md",
            },
            headers=LIMITED,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"{BASE}/products/{product['id']}/export",
            params={"export_id": uuid.uuid4()},
            headers=REVIEWER,
        ).status_code
        == 404
    )


def test_export_request_forbids_provider_fields(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"], drafter=ANALYST)

    rejected = _export(client, product, extra={"provider": "live-provider"})
    assert rejected.status_code == 422, rejected.text  # type: ignore[attr-defined]
    assert _artifact_count(str(product["id"])) == 0
