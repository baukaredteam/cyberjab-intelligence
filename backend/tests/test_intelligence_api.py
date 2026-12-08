"""Analyst intelligence feed, detail and match endpoints (M1-04).

Requires a migrated and seeded database plus recomputed matches.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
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
pytestmark = pytest.mark.skipif(not RUNTIME_URL, reason="TEST_DATABASE_URL is not set")

ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}
BASE = "/api/analyst/v1"


@pytest.fixture(scope="module", autouse=True)
def prepared_data() -> None:
    """Make the suite order-independent: import fixtures and recompute if possible."""
    if not MIGRATOR_URL:
        return
    engine = create_engine(MIGRATOR_URL)
    try:
        with Session(engine) as session, session.begin():
            for path in sorted((FIXTURES / "organizations").glob("*.yaml")):
                import_profile(
                    session, parse_profile_file(path), allow_authorless=True
                )
            for path in sorted((FIXTURES / "reports").glob("*.yaml")):
                import_report(session, parse_report_file(path))
        with Session(engine) as session, session.begin():
            recompute_all(session)
    finally:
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


def _org_id(client: TestClient, headers: dict[str, str], name: str) -> str:
    customers = client.get(f"{BASE}/customers", headers=headers).json()
    return next(row["id"] for row in customers if row["name"] == name)


def test_main_feed_shows_only_matches(client: TestClient) -> None:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    org_b = _org_id(client, ANALYST, "Meridian Fintech")

    feed_a = client.get(f"{BASE}/intelligence", params={"customer_id": org_a}, headers=ANALYST)
    assert feed_a.status_code == 200
    assert [row["title"] for row in feed_a.json()] == ["Endpoint hardening policy review"]

    feed_b = client.get(f"{BASE}/intelligence", params={"customer_id": org_b}, headers=ANALYST)
    assert [row["title"] for row in feed_b.json()] == ["macOS credential stealer campaign"]


def test_needs_context_queue_holds_unknown(client: TestClient) -> None:
    org_b = _org_id(client, ANALYST, "Meridian Fintech")
    response = client.get(
        f"{BASE}/intelligence/needs-context",
        params={"customer_id": org_b},
        headers=ANALYST,
    )
    assert response.status_code == 200
    assert [row["title"] for row in response.json()] == ["Endpoint hardening policy review"]


def test_non_relevant_report_is_not_in_main_feed(client: TestClient) -> None:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    feed = client.get(
        f"{BASE}/intelligence", params={"customer_id": org_a}, headers=ANALYST
    ).json()
    assert "macOS credential stealer campaign" not in [row["title"] for row in feed]


def test_limited_identity_cannot_read_organization_b(client: TestClient) -> None:
    org_b = _org_id(client, ANALYST, "Meridian Fintech")
    for path in (
        f"{BASE}/intelligence",
        f"{BASE}/intelligence/needs-context",
    ):
        response = client.get(path, params={"customer_id": org_b}, headers=LIMITED)
        assert response.status_code == 404, path
    detail = client.get(
        f"{BASE}/intelligence/{'00000000-0000-0000-0000-000000000000'}",
        params={"customer_id": org_b},
        headers=LIMITED,
    )
    assert detail.status_code == 404


def test_detail_and_match_card(client: TestClient) -> None:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    feed = client.get(
        f"{BASE}/intelligence", params={"customer_id": org_a}, headers=ANALYST
    ).json()
    report_id = feed[0]["report_id"]

    detail = client.get(
        f"{BASE}/intelligence/{report_id}", params={"customer_id": org_a}, headers=ANALYST
    )
    assert detail.status_code == 200
    assert detail.json()["title"] == "Endpoint hardening policy review"

    match = client.get(
        f"{BASE}/intelligence/{report_id}/matches/{org_a}", headers=ANALYST
    )
    assert match.status_code == 200
    body = match.json()
    assert body["outcome"] == "MATCH"
    assert body["revision_no"] >= 1
    assert body["prepared_card"]["recommended_route"] == "START_ANALYSIS"
    assert {factor["factor"] for factor in body["factors"]} == {
        "platform",
        "sector",
        "geography",
        "siem_inventory",
    }


def test_non_relevant_match_is_retrievable_but_not_in_feed(client: TestClient) -> None:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    org_b = _org_id(client, ANALYST, "Meridian Fintech")
    feed_b = client.get(
        f"{BASE}/intelligence", params={"customer_id": org_b}, headers=ANALYST
    ).json()
    report_b = feed_b[0]["report_id"]
    response = client.get(
        f"{BASE}/intelligence/{report_b}/matches/{org_a}", headers=ANALYST
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "NO_MATCH"


def test_unknown_report_match_is_not_found(client: TestClient) -> None:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    response = client.get(
        f"{BASE}/intelligence/00000000-0000-0000-0000-000000000000/matches/{org_a}",
        headers=ANALYST,
    )
    assert response.status_code == 404


def test_search_is_bounded_and_filters(client: TestClient) -> None:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    hit = client.get(
        f"{BASE}/intelligence",
        params={"customer_id": org_a, "q": "hardening"},
        headers=ANALYST,
    )
    assert hit.status_code == 200 and len(hit.json()) == 1
    miss = client.get(
        f"{BASE}/intelligence",
        params={"customer_id": org_a, "q": "no-such-text"},
        headers=ANALYST,
    )
    assert miss.json() == []
    too_long = client.get(
        f"{BASE}/intelligence",
        params={"customer_id": org_a, "q": "x" * 201},
        headers=ANALYST,
    )
    assert too_long.status_code == 422
