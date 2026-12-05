"""Analysis workflow: start, CAS edits, submit, history and isolation (M1-06a).

Requires a migrated and seeded database; the module fixture prepares fixture
data and matches when TEST_DATABASE_URL_MIGRATOR is set.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.main import create_app
from app.modules.customers.importing import import_profile, parse_profile_file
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
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}


@pytest.fixture(autouse=True)
def reset_hypothesis_state() -> Iterator[None]:
    """Test-only: each test starts from a DRAFT hypothesis (shared seeded DB)."""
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
    assert RUNTIME_URL and MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with Session(engine) as session, session.begin():
            for path in sorted((FIXTURES / "organizations").glob("*.yaml")):
                import_profile(session, parse_profile_file(path))
            for path in sorted((FIXTURES / "reports").glob("*.yaml")):
                import_report(session, parse_report_file(path))
        with Session(engine) as session, session.begin():
            recompute_all(session)
    finally:
        engine.dispose()
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        database_url=RUNTIME_URL,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def _org_id(client: TestClient, headers: dict[str, str], name: str) -> str:
    customers = client.get(f"{BASE}/customers", headers=headers).json()
    return next(row["id"] for row in customers if row["name"] == name)


def _match_revision(client: TestClient, org_id: str, headers: dict[str, str]) -> str:
    feed = client.get(
        f"{BASE}/intelligence", params={"customer_id": org_id}, headers=headers
    ).json()
    report_id = feed[0]["report_id"]
    match = client.get(
        f"{BASE}/intelligence/{report_id}/matches/{org_id}", headers=headers
    ).json()
    return match["revision_id"]


def _start(client: TestClient, headers: dict[str, str]) -> dict:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    response = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": _match_revision(client, org_a, ANALYST),
            "title": "Endpoint hardening review",
            "statement": "Northwind may be affected by the policy gap.",
            "rationale": "Declared Windows platform overlaps.",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_start_creates_analysis_hypothesis_and_steps(client: TestClient) -> None:
    data = _start(client, ANALYST)
    assert data["hypothesis"]["status"] == "DRAFT"
    assert data["hypothesis"]["current_revision"]["revision_no"] >= 1
    assert [step["step_no"] for step in data["steps"]] == [1, 2, 3, 4]


def test_start_is_idempotent_for_the_same_match_revision(client: TestClient) -> None:
    first = _start(client, ANALYST)
    second = _start(client, ANALYST)
    assert first["id"] == second["id"]


def test_edit_creates_a_new_revision(client: TestClient) -> None:
    data = _start(client, ANALYST)
    revision = data["hypothesis"]["current_revision"]
    response = client.patch(
        f"{BASE}/analyses/{data['id']}/hypothesis",
        json={
            "expected_revision": revision["revision_no"],
            "statement": f"Updated statement {uuid.uuid4()}.",
            "rationale": "Updated rationale.",
            "alternatives": "Inventory may be stale.",
            "criteria": "Confirm the policy gap.",
        },
        headers=ANALYST,
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["hypothesis"]["current_revision"]["revision_no"] == revision["revision_no"] + 1
    assert updated["hypothesis"]["status"] == "DRAFT"


def test_stale_edit_is_rejected(client: TestClient) -> None:
    data = _start(client, ANALYST)
    response = client.patch(
        f"{BASE}/analyses/{data['id']}/hypothesis",
        json={
            "expected_revision": 999,
            "statement": "Stale.",
            "rationale": "Stale.",
        },
        headers=ANALYST,
    )
    assert response.status_code == 409


def test_parallel_edits_have_exactly_one_winner(client: TestClient) -> None:
    data = _start(client, ANALYST)
    expected = data["hypothesis"]["current_revision"]["revision_no"]

    def edit(index: int) -> int:
        return client.patch(
            f"{BASE}/analyses/{data['id']}/hypothesis",
            json={
                "expected_revision": expected,
                "statement": f"Parallel {index} {uuid.uuid4()}",
                "rationale": "CAS test",
            },
            headers=ANALYST,
        ).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(edit, range(20)))
    assert statuses.count(200) == 1
    assert statuses.count(409) == 19


def test_submit_then_edit_is_conflict(client: TestClient) -> None:
    data = _start(client, ANALYST)
    revision_no = data["hypothesis"]["current_revision"]["revision_no"]
    submitted = client.post(
        f"{BASE}/analyses/{data['id']}/submit",
        json={"expected_revision": revision_no},
        headers=ANALYST,
    )
    assert submitted.status_code == 200
    assert submitted.json()["hypothesis"]["status"] == "UNDER_REVIEW"

    edit = client.patch(
        f"{BASE}/analyses/{data['id']}/hypothesis",
        json={"expected_revision": revision_no, "statement": f"x {uuid.uuid4()}", "rationale": "x"},
        headers=ANALYST,
    )
    assert edit.status_code == 409
    second_submit = client.post(
        f"{BASE}/analyses/{data['id']}/submit",
        json={"expected_revision": revision_no},
        headers=ANALYST,
    )
    assert second_submit.status_code == 409


def test_limited_cannot_start_from_organization_b_match(client: TestClient) -> None:
    org_b = _org_id(client, ANALYST, "Meridian Fintech")
    match_revision = _match_revision(client, org_b, ANALYST)
    response = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": match_revision,
            "title": "B analysis",
            "statement": "x",
            "rationale": "x",
        },
        headers=LIMITED,
    )
    assert response.status_code == 404


def test_limited_cannot_read_organization_b_analysis(client: TestClient) -> None:
    org_b = _org_id(client, ANALYST, "Meridian Fintech")
    match_revision = _match_revision(client, org_b, ANALYST)
    created = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": match_revision,
            "title": "B analysis",
            "statement": "x",
            "rationale": "x",
        },
        headers=ANALYST,
    ).json()
    for path in (
        f"{BASE}/analyses/{created['id']}",
        f"{BASE}/analyses/{created['id']}/history",
    ):
        assert client.get(path, headers=LIMITED).status_code == 404


def test_history_records_transitions_with_correlation(client: TestClient) -> None:
    data = _start(client, ANALYST)
    response = client.get(
        f"{BASE}/analyses/{data['id']}/history",
        headers={**ANALYST, "X-Request-ID": "history-cid"},
    )
    assert response.status_code == 200
    entries = response.json()
    actions = [entry["action"] for entry in entries]
    assert "analysis.started" in actions
    assert all(entry["correlation_id"] for entry in entries)
    assert all(entry["actor_email"] for entry in entries)


def test_unknown_analysis_is_not_found(client: TestClient) -> None:
    response = client.get(f"{BASE}/analyses/{uuid.uuid4()}", headers=ANALYST)
    assert response.status_code == 404
