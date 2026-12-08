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
                import_profile(
                    session, parse_profile_file(path), allow_authorless=True
                )
            for path in sorted((FIXTURES / "reports").glob("*.yaml")):
                import_report(session, parse_report_file(path))
        with Session(engine) as session, session.begin():
            # A changed report body yields a fresh match revision for this
            # module, so an analysis another module left on a shared revision
            # is never silently reused by start_analysis.
            tag = uuid.uuid4()
            for path in sorted((FIXTURES / "reports").glob("*.yaml")):
                data = parse_report_file(path)
                import_report(
                    session,
                    {**data, "summary": f"{data['summary']} (isolation {tag})"},
                )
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


def test_reverting_to_earlier_content_is_allowed(client: TestClient) -> None:
    """A -> B -> A must not violate a digest uniqueness rule."""
    data = _start(client, ANALYST)
    original = data["hypothesis"]["current_revision"]
    first = client.patch(
        f"{BASE}/analyses/{data['id']}/hypothesis",
        json={
            "expected_revision": original["revision_no"],
            "statement": f"B {uuid.uuid4()}",
            "rationale": "B",
        },
        headers=ANALYST,
    )
    assert first.status_code == 200
    back = client.patch(
        f"{BASE}/analyses/{data['id']}/hypothesis",
        json={
            "expected_revision": first.json()["hypothesis"]["current_revision"]["revision_no"],
            "statement": original["statement"],
            "rationale": original["rationale"],
            "alternatives": original["alternatives"],
            "criteria": original["criteria"],
        },
        headers=ANALYST,
    )
    assert back.status_code == 200, back.text


def test_concurrent_start_returns_one_analysis(client: TestClient) -> None:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with Session(engine) as session, session.begin():
            data = parse_report_file(FIXTURES / "reports" / "R1.yaml")
            import_report(
                session,
                {**data, "summary": data["summary"] + f" (race {uuid.uuid4()})"},
            )
        with Session(engine) as session, session.begin():
            recompute_all(session)
        with engine.connect() as connection:
            match_revision = connection.execute(
                text(
                    "SELECT mr.id FROM relevance.matches m "
                    "JOIN relevance.match_revisions mr ON mr.id = m.current_revision_id "
                    "JOIN customers.organizations o ON o.id = m.customer_id "
                    "JOIN intelligence.reports r ON r.id = m.report_id "
                    "WHERE o.name = 'Northwind Aviation' AND r.source_key LIKE '%/R1'"
                )
            ).scalar_one()
    finally:
        engine.dispose()

    def start(index: int) -> tuple[int, str]:
        response = client.post(
            f"{BASE}/analyses",
            json={
                "match_revision_id": str(match_revision),
                "title": f"Race {index}",
                "statement": "Race statement",
                "rationale": "Race rationale",
            },
            headers=ANALYST,
        )
        body = response.json()
        return response.status_code, body.get("id", "")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(start, range(8)))
    assert [status for status, _ in results] == [200] * 8
    assert len({analysis_id for _, analysis_id in results}) == 1


def test_history_contains_all_transitions(client: TestClient) -> None:
    data = _start(client, ANALYST)
    revision = data["hypothesis"]["current_revision"]
    edited = client.patch(
        f"{BASE}/analyses/{data['id']}/hypothesis",
        json={
            "expected_revision": revision["revision_no"],
            "statement": f"History {uuid.uuid4()}",
            "rationale": "History",
        },
        headers=ANALYST,
    ).json()
    client.post(
        f"{BASE}/analyses/{data['id']}/submit",
        json={
            "expected_revision": edited["hypothesis"]["current_revision"]["revision_no"]
        },
        headers=ANALYST,
    )
    actions = {
        entry["action"]
        for entry in client.get(
            f"{BASE}/analyses/{data['id']}/history", headers=ANALYST
        ).json()
    }
    assert {"analysis.started", "hypothesis.revised", "hypothesis.submitted"} <= actions


def test_cross_tenant_revision_insert_is_denied(client: TestClient) -> None:
    """Even with both tenants in scope, a child row must match its parent tenant."""
    assert MIGRATOR_URL and RUNTIME_URL
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    org_b = _org_id(client, ANALYST, "Meridian Fintech")
    match_b = _match_revision(client, org_b, ANALYST)
    created = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": match_b,
            "title": "Tenant B",
            "statement": "B",
            "rationale": "B",
        },
        headers=ANALYST,
    ).json()

    from sqlalchemy.exc import DBAPIError

    migrator = create_engine(MIGRATOR_URL)
    try:
        with migrator.connect() as connection:
            hypothesis_b = connection.execute(
                text("SELECT id FROM analysis.hypotheses WHERE analysis_id = :id"),
                {"id": created["id"]},
            ).scalar_one()
            analyst = connection.execute(
                text("SELECT id FROM identity.users WHERE email = 'analyst@cyberjab.local'")
            ).scalar_one()
            other_b_match = connection.execute(
                text(
                    "SELECT mr.id FROM relevance.matches m "
                    "JOIN relevance.match_revisions mr ON mr.id = m.current_revision_id "
                    "WHERE m.customer_id = :c AND m.report_id <> :r LIMIT 1"
                ),
                {"c": org_b, "r": created["report_id"]},
            ).scalar_one()
    finally:
        migrator.dispose()

    runtime = create_engine(RUNTIME_URL)
    try:
        with runtime.connect() as connection:
            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.user_id', :v, true)"), {"v": str(analyst)}
            )
            connection.execute(
                text("SELECT set_config('app.customer_ids', :v, true)"),
                {"v": f"{org_a},{org_b}"},
            )
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO analysis.hypothesis_revisions "
                        "(id, hypothesis_id, customer_id, revision_no, statement, rationale, "
                        "alternatives, criteria, content_digest, author_id) "
                        "VALUES (gen_random_uuid(), :h, :c, 998, 'x', 'x', '', '', :d, :a)"
                    ),
                    {
                        "h": str(hypothesis_b),
                        "c": str(org_a),
                        "d": "1" * 64,
                        "a": str(analyst),
                    },
                )
            transaction.rollback()

            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.customer_ids', :v, true)"),
                {"v": f"{org_a},{org_b}"},
            )
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO analysis.analyses "
                        "(id, customer_id, report_id, match_revision_id, "
                        "profile_revision_id, title, created_by) "
                        "SELECT gen_random_uuid(), :c, mr.report_id, mr.id, "
                        "mr.profile_revision_id, 'Cross', :a "
                        "FROM relevance.match_revisions mr WHERE mr.id = :m"
                    ),
                    {"c": str(org_a), "a": str(analyst), "m": str(other_b_match)},
                )
            transaction.rollback()

            # A profile revision from another tenant must not be attached.
            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.customer_ids', :v, true)"),
                {"v": f"{org_a},{org_b}"},
            )
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO analysis.analyses "
                        "(id, customer_id, report_id, match_revision_id, "
                        "profile_revision_id, title, created_by) "
                        "SELECT gen_random_uuid(), mr.customer_id, mr.report_id, mr.id, "
                        "pr.id, 'Cross profile', :a "
                        "FROM relevance.match_revisions mr, customers.profile_revisions pr "
                        "WHERE mr.id = :m AND pr.customer_id = :a_org LIMIT 1"
                    ),
                    {"a": str(analyst), "m": str(other_b_match), "a_org": str(org_a)},
                )
            transaction.rollback()

            # A review decision must bind a revision of the same hypothesis.
            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.customer_ids', :v, true)"),
                {"v": f"{org_a},{org_b}"},
            )
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO review.review_decisions "
                        "(id, hypothesis_id, hypothesis_revision_id, reviewer_id, "
                        "decision, rationale) "
                        "SELECT gen_random_uuid(), h.id, r.id, :a, 'APPROVE', 'cross' "
                        "FROM analysis.hypotheses h, analysis.hypothesis_revisions r "
                        "WHERE h.customer_id = :a_org AND r.customer_id = :b_org LIMIT 1"
                    ),
                    {"a": str(analyst), "a_org": str(org_a), "b_org": str(org_b)},
                )
            transaction.rollback()
    finally:
        runtime.dispose()


def test_production_import_graph_has_all_tables() -> None:
    """The real process imports app.main only; every mapped table must exist."""
    import subprocess
    import sys

    code = (
        "import app.main\n"
        "from app.core.db import Base\n"
        "print(','.join(sorted(Base.metadata.tables)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(FIXTURES.parent / "backend"),
        env={**os.environ, "APP_ENV": "test", "AUTH_MODE": "mock"},
    )
    tables = result.stdout.strip()
    for expected in (
        "analysis.analyses",
        "analysis.hypotheses",
        "customers.organizations",
        "governance.audit_events",
        "identity.users",
        "intelligence.reports",
        "relevance.matches",
        "review.review_decisions",
    ):
        assert expected in tables, f"{expected} missing from the production import graph"
