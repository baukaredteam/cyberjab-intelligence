"""Review decisions and product drafts (M1-06b). Requires the real database."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.main import create_app
from app.modules.intelligence.importing import import_report, parse_report_file
from app.modules.relevance.service import recompute_all
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
BASE = "/api/analyst/v1"

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
REVIEWER = {"X-Dev-User": "reviewer@cyberjab.local"}
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}


@pytest.fixture(autouse=True)
def reset_hypothesis_state() -> Iterator[None]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with engine.begin() as connection:
            connection.execute(text("UPDATE analysis.hypotheses SET status = 'DRAFT'"))
    finally:
        engine.dispose()
    yield


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert RUNTIME_URL
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        database_url=RUNTIME_URL,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def _org_id(client: TestClient, name: str) -> str:
    rows = client.get(f"{BASE}/customers", headers=ANALYST).json()
    return next(row["id"] for row in rows if row["name"] == name)


def _match_revision(client: TestClient, org_id: str) -> str:
    feed = client.get(
        f"{BASE}/intelligence", params={"customer_id": org_id}, headers=ANALYST
    ).json()
    match = client.get(
        f"{BASE}/intelligence/{feed[0]['report_id']}/matches/{org_id}", headers=ANALYST
    ).json()
    return match["revision_id"]


def _submitted(
    client: TestClient, author: dict[str, str], organization: str = "Northwind Aviation"
) -> dict[str, object]:
    """Fresh match revision, start as the given identity, edit uniquely, submit."""
    _fresh_match_revision()
    org_id = _org_id(client, organization)
    started = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": _match_revision(client, org_id),
            "title": "Review flow",
            "statement": "Initial",
            "rationale": "Initial",
        },
        headers=author,
    ).json()
    edited = client.patch(
        f"{BASE}/analyses/{started['id']}/hypothesis",
        json={
            "expected_revision": started["hypothesis"]["current_revision"]["revision_no"],
            "statement": f"Reviewable {uuid.uuid4()}",
            "rationale": "Rationale",
            "alternatives": "Alternative",
            "criteria": "Criterion",
        },
        headers=author,
    ).json()
    revision = edited["hypothesis"]["current_revision"]
    submitted = client.post(
        f"{BASE}/analyses/{started['id']}/submit",
        json={"expected_revision": revision["revision_no"]},
        headers=author,
    )
    assert submitted.status_code == 200, submitted.text
    return {"analysis_id": started["id"], "revision_id": revision["id"]}


def _decide(
    client: TestClient,
    analysis_id: str,
    revision_id: str,
    decision: str,
    headers: dict[str, str] = REVIEWER,
) -> object:
    return client.post(
        f"{BASE}/analyses/{analysis_id}/review-decisions",
        json={"revision_id": revision_id, "decision": decision, "rationale": f"{decision} rationale"},
        headers=headers,
    )


def test_queue_lists_submitted_revision(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    queue = client.get(f"{BASE}/reviews/queue", headers=REVIEWER)
    assert queue.status_code == 200
    assert str(submitted["revision_id"]) in [row["revision_id"] for row in queue.json()]


def test_analyst_cannot_decide(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    response = _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "APPROVE",
        headers=ANALYST,
    )
    assert response.status_code == 403  # type: ignore[attr-defined]


def test_reviewer_approves_exact_revision(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    response = _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "APPROVE"
    )
    assert response.status_code == 200, response.text  # type: ignore[attr-defined]
    detail = client.get(f"{BASE}/analyses/{submitted['analysis_id']}", headers=ANALYST).json()
    assert detail["hypothesis"]["status"] == "APPROVED"


def test_second_decision_is_rejected(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    assert _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "APPROVE"
    ).status_code == 200  # type: ignore[attr-defined]
    again = _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "REJECT"
    )
    assert again.status_code == 409  # type: ignore[attr-defined]


def test_request_changes_returns_to_draft(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    assert _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "REQUEST_CHANGES"
    ).status_code == 200  # type: ignore[attr-defined]
    detail = client.get(f"{BASE}/analyses/{submitted['analysis_id']}", headers=ANALYST).json()
    assert detail["hypothesis"]["status"] == "DRAFT"


def test_reject_is_terminal_in_m1(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    assert _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "REJECT"
    ).status_code == 200  # type: ignore[attr-defined]
    detail = client.get(f"{BASE}/analyses/{submitted['analysis_id']}", headers=ANALYST).json()
    assert detail["hypothesis"]["status"] == "REJECTED"


def _fresh_match_revision() -> None:
    """Create a new match revision so a new analysis has a new author."""
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with Session(engine) as session, session.begin():
            data = parse_report_file(FIXTURES / "reports" / "R1.yaml")
            import_report(
                session,
                {**data, "summary": data["summary"] + f" (review {uuid.uuid4()})"},
            )
        with Session(engine) as session, session.begin():
            recompute_all(session)
    finally:
        engine.dispose()


def test_author_cannot_review_own_hypothesis(client: TestClient) -> None:
    submitted = _submitted(client, REVIEWER)
    response = _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "APPROVE"
    )
    assert response.status_code == 403  # type: ignore[attr-defined]


def test_stale_revision_is_rejected(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    stale = str(uuid.uuid4())
    response = _decide(client, str(submitted["analysis_id"]), stale, "APPROVE")
    assert response.status_code == 409  # type: ignore[attr-defined]


def test_product_draft_requires_approval(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    response = client.post(
        f"{BASE}/products",
        json={"analysis_id": submitted["analysis_id"], "title": "Draft", "body": "Body"},
        headers=ANALYST,
    )
    assert response.status_code == 409


def test_product_draft_references_exact_sources(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST)
    assert _decide(
        client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "APPROVE"
    ).status_code == 200  # type: ignore[attr-defined]
    created = client.post(
        f"{BASE}/products",
        json={
            "analysis_id": submitted["analysis_id"],
            "title": "Notification draft",
            "body": "Synthetic notification body.",
        },
        headers=ANALYST,
    )
    assert created.status_code == 200, created.text
    product = created.json()
    entities = {ref["entity"] for ref in product["current_revision"]["source_refs"]}
    assert entities == {"report", "profile", "match", "hypothesis"}
    assert all(ref["digest"] for ref in product["current_revision"]["source_refs"])

    fetched = client.get(f"{BASE}/products/{product['id']}", headers=ANALYST)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == product["id"]
    listed = client.get(f"{BASE}/products", headers=ANALYST)
    assert product["id"] in [row["id"] for row in listed.json()]


def test_product_is_isolated(client: TestClient) -> None:
    submitted = _submitted(client, ANALYST, "Meridian Fintech")
    _decide(client, str(submitted["analysis_id"]), str(submitted["revision_id"]), "APPROVE")
    product = client.post(
        f"{BASE}/products",
        json={"analysis_id": submitted["analysis_id"], "title": "Isolated", "body": "Body"},
        headers=ANALYST,
    ).json()
    assert client.get(f"{BASE}/products/{product['id']}", headers=ANALYST).status_code == 200
    assert client.get(f"{BASE}/products/{product['id']}", headers=LIMITED).status_code == 404
