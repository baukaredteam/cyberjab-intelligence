"""M5-E: additive RATING-review HTTP route, CAS and one-winner concurrency.

The route lives on the shared analyst router (mounted by `main.py`), so this
test exercises the real application factory. It requires the disposable test
database at head 0033 with the M4 assessment fixtures seeded.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.config import AppEnv
from app.main import create_app
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1/assessment"
ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
REVIEWER = {"X-Dev-User": "reviewer@cyberjab.local"}

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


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


@pytest.fixture(scope="module")
def source_ref(migrator_engine: Engine) -> tuple[str, int]:
    with migrator_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT sr.id, rr.revision_no "
                "FROM intelligence.source_refs sr "
                "JOIN intelligence.report_revisions rr "
                "ON rr.id = sr.report_revision_id "
                "JOIN intelligence.reports r ON r.id = rr.report_id "
                "WHERE r.source_key NOT LIKE 'mock-intake:%' "
                "ORDER BY sr.id LIMIT 1"
            )
        ).first()
    if row is None:
        pytest.skip("no versioned source_ref fixture is available")
    return str(row[0]), int(row[1])


def _create_claim(
    client: TestClient,
    source_ref: tuple[str, int],
    headers: dict[str, str] = ANALYST,
) -> dict[str, object]:
    response = client.post(
        f"{BASE}/claims",
        json={
            "source_ref_id": source_ref[0],
            "source_revision_no": source_ref[1],
            "claim_kind": "FACT",
            "statement": f"RATING review {uuid.uuid4()}",
            "provenance": "CURATED",
            "pending_research": False,
            "truncated": False,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_rating(
    client: TestClient,
    claim_id: object,
    headers: dict[str, str] = ANALYST,
) -> dict[str, object]:
    response = client.post(
        f"{BASE}/admiralty-ratings",
        json={
            "claim_id": claim_id,
            "source_reliability": "A",
            "information_credibility": "4",
            "analyst_confidence": "MODERATE",
            "rationale": "Independent rating for M5-E",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _review(
    client: TestClient,
    rating_id: object,
    *,
    decision: str = "ACCEPT",
    headers: dict[str, str] = REVIEWER,
    revision_id: object | None = None,
    **extra: object,
) -> httpx.Response:
    body: dict[str, object] = {
        "revision_id": str(revision_id if revision_id is not None else rating_id),
        "decision": decision,
        "rationale": f"{decision} rationale",
    }
    body.update(extra)
    return client.post(
        f"{BASE}/admiralty-ratings/{rating_id}:review",
        json=body,
        headers=headers,
    )


def test_rating_review_is_created_and_derived_active(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref)
    rating = _create_rating(client, claim["id"])
    response = _review(client, rating["id"])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["subject_type"] == "RATING"
    assert body["subject_id"] == rating["id"]
    assert body["decision"] == "ACCEPT"
    assert uuid.UUID(body["reviewer_id"])
    assert body["active"] is True

    detail = client.get(f"{BASE}/claims/{claim['id']}", headers=ANALYST).json()
    reviewed = next(item for item in detail["ratings"] if item["id"] == rating["id"])
    assert reviewed["review_state"] == "ACCEPT"
    assert reviewed["active"] is True
    assert reviewed["origin_backed"] is False
    assert reviewed["credibility_1_reachable"] is False


def test_self_review_is_forbidden_and_audited(
    client: TestClient,
    source_ref: tuple[str, int],
    migrator_engine: Engine,
) -> None:
    claim = _create_claim(client, source_ref, headers=REVIEWER)
    rating = _create_rating(client, claim["id"], headers=REVIEWER)
    response = _review(client, rating["id"], headers=REVIEWER)
    assert response.status_code == 403
    with migrator_engine.connect() as connection:
        denied = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events "
                "WHERE action = 'ASSESSMENT_REVIEW_DENIED' "
                "AND object_id = :rating_id AND object_type = 'rating'"
            ),
            {"rating_id": rating["id"]},
        ).scalar_one()
    assert int(denied) == 1


def test_unknown_rating_is_404(client: TestClient) -> None:
    missing = uuid.uuid4()
    response = _review(client, missing)
    assert response.status_code == 404


def test_mismatched_revision_is_409(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref)
    rating = _create_rating(client, claim["id"])
    response = _review(client, rating["id"], revision_id=uuid.uuid4())
    assert response.status_code == 409


def test_second_decision_is_409(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref)
    rating = _create_rating(client, claim["id"])
    assert _review(client, rating["id"]).status_code == 201
    assert _review(client, rating["id"], decision="REJECT").status_code == 409


def test_extra_fields_are_422(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref)
    rating = _create_rating(client, claim["id"])
    response = _review(client, rating["id"], confirmed_by_other_sources=True)
    assert response.status_code == 422
    response = _review(client, rating["id"], score=87)
    assert response.status_code == 422


def test_parallel_reviews_have_one_winner(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref)
    rating = _create_rating(client, claim["id"])
    url = f"{BASE}/admiralty-ratings/{rating['id']}:review"
    body = {
        "revision_id": rating["id"],
        "decision": "ACCEPT",
        "rationale": "parallel",
    }

    async def _run() -> list[int]:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", timeout=60
        ) as async_client:
            responses = await asyncio.gather(
                *[
                    async_client.post(url, json=body, headers=REVIEWER)
                    for _ in range(20)
                ]
            )
        return [response.status_code for response in responses]

    statuses = asyncio.run(_run())
    assert statuses.count(201) == 1
    assert statuses.count(409) == 19
    assert statuses.count(500) == 0
