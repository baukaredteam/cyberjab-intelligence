"""M4-B: Admiralty, assessment reviews and their 422/403/409 contract.

Requires the real test database (the gate prepares it at 0027). The router is
mounted only in this test app; registering it in the shared router belongs to
M4-E.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import uuid
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.core.config import AppEnv
from app.interfaces.analyst_api.assessment_routes import router as assessment_router
from app.main import create_app
from app.modules.assessment import schemas as assessment_schemas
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

FORBIDDEN_KEYS = re.compile(
    r"(score|average|percent|probability|combined|rating_value)", re.IGNORECASE
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def runtime_engine() -> Iterator[Engine]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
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
    app = create_app(settings)
    app.include_router(assessment_router)
    with TestClient(app) as test_client:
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
                "ORDER BY sr.id LIMIT 1"
            )
        ).first()
    if row is None:
        pytest.skip("no versioned source_ref fixture is available")
    return str(row[0]), int(row[1])


def _payload(source_ref: tuple[str, int], **overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "source_ref_id": source_ref[0],
        "source_revision_no": source_ref[1],
        "claim_kind": "FACT",
        "statement": f"Synthetic claim {uuid.uuid4()}",
        "provenance": "CURATED",
        "pending_research": False,
        "truncated": False,
    }
    data.update(overrides)
    return data


def _create_claim(
    client: TestClient,
    source_ref: tuple[str, int],
    headers: dict[str, str] = ANALYST,
    **overrides: object,
) -> httpx.Response:
    return client.post(
        f"{BASE}/claims", json=_payload(source_ref, **overrides), headers=headers
    )


def _review(
    client: TestClient,
    claim_id: object,
    decision: str,
    headers: dict[str, str] = REVIEWER,
) -> httpx.Response:
    return client.post(
        f"{BASE}/claims/{claim_id}:review",
        json={
            "revision_id": str(claim_id),
            "decision": decision,
            "rationale": f"{decision} rationale",
        },
        headers=headers,
    )


# --- HTTP 422 / 404 on claim creation (AC-01, AC-04, AC-05) -----------------


def test_claim_requires_a_source_ref(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    body = _payload(source_ref)
    body.pop("source_ref_id")
    response = client.post(f"{BASE}/claims", json=body, headers=ANALYST)
    assert response.status_code == 422


def test_unknown_source_ref_is_404(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    response = _create_claim(
        client, source_ref, source_ref_id=str(uuid.uuid4())
    )
    assert response.status_code == 404


def test_source_revision_must_match(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    response = _create_claim(
        client, source_ref, source_revision_no=source_ref[1] + 1
    )
    assert response.status_code == 422


def test_tlp_vocabulary(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    invalid = _create_claim(client, source_ref, tlp="PURPLE")
    assert invalid.status_code == 422
    valid = _create_claim(client, source_ref, tlp="AMBER+STRICT")
    assert valid.status_code == 201, valid.text


def test_truncated_requires_caveat(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    response = _create_claim(client, source_ref, truncated=True)
    assert response.status_code == 422


def test_confirmed_by_other_sources_is_not_accepted(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    response = _create_claim(
        client, source_ref, confirmed_by_other_sources=True
    )
    assert response.status_code == 422


# --- Claim character (AC-03) -----------------------------------------------


def test_machine_correlation_requires_estimative_language(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    response = _create_claim(
        client,
        source_ref,
        claim_kind="MACHINE_CORRELATION",
        provenance="MACHINE_DERIVED",
        statement="The engine links two indicators",
    )
    assert response.status_code == 422


def test_machine_correlation_rejects_same_campaign(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    response = _create_claim(
        client,
        source_ref,
        claim_kind="MACHINE_CORRELATION",
        provenance="MACHINE_DERIVED",
        statement="This is the same campaign as before",
        estimative_language="The engine links the two records",
    )
    assert response.status_code == 422


def test_machine_correlation_accepts_estimative_phrasing(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    response = _create_claim(
        client,
        source_ref,
        claim_kind="MACHINE_CORRELATION",
        provenance="MACHINE_DERIVED",
        statement="The engine links the two indicators",
        estimative_language="The engine links the two records",
    )
    assert response.status_code == 201, response.text


# --- Admiralty vocabulary and single origin (AC-02, AC-07) ------------------


def test_admiralty_a4_and_e2_are_accepted(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref).json()
    for reliability, credibility in (("A", "4"), ("E", "2")):
        response = client.post(
            f"{BASE}/admiralty-ratings",
            json={
                "claim_id": claim["id"],
                "source_reliability": reliability,
                "information_credibility": credibility,
                "analyst_confidence": "MODERATE",
                "rationale": f"Pair {reliability}{credibility}",
            },
            headers=ANALYST,
        )
        assert response.status_code == 201, response.text
        assert response.json()["origin_backed"] is False
        assert response.json()["credibility_1_reachable"] is False


@pytest.mark.parametrize(
    "reliability,credibility",
    [("G", "2"), ("0", "2"), ("A", "7"), ("A", 1)],
)
def test_invalid_admiralty_codes_are_422(
    client: TestClient,
    source_ref: tuple[str, int],
    reliability: object,
    credibility: object,
) -> None:
    claim = _create_claim(client, source_ref).json()
    response = client.post(
        f"{BASE}/admiralty-ratings",
        json={
            "claim_id": claim["id"],
            "source_reliability": reliability,
            "information_credibility": credibility,
            "analyst_confidence": "LOW",
            "rationale": "invalid codes",
        },
        headers=ANALYST,
    )
    assert response.status_code == 422


def test_credibility_one_is_single_origin(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref).json()
    response = client.post(
        f"{BASE}/admiralty-ratings",
        json={
            "claim_id": claim["id"],
            "source_reliability": "B",
            "information_credibility": "1",
            "analyst_confidence": "LOW",
            "rationale": "single origin",
        },
        headers=ANALYST,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "SINGLE_ORIGIN"


def test_no_score_like_fields() -> None:
    for _, value in inspect.getmembers(assessment_schemas, inspect.isclass):
        if not issubclass(value, BaseModel) or value is BaseModel:
            continue
        for name in value.model_fields:
            assert not FORBIDDEN_KEYS.search(name), f"{value.__name__}.{name}"


# --- Reviews: author, CAS and terminal decisions (AC-09) -------------------


def test_self_review_is_forbidden_and_audited(
    client: TestClient, source_ref: tuple[str, int], migrator_engine: Engine
) -> None:
    claim = _create_claim(client, source_ref, headers=REVIEWER).json()
    response = _review(client, claim["id"], "ACCEPT", headers=REVIEWER)
    assert response.status_code == 403
    with migrator_engine.connect() as connection:
        denied = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events "
                "WHERE action = 'ASSESSMENT_REVIEW_DENIED' "
                "AND object_id = :claim_id"
            ),
            {"claim_id": claim["id"]},
        ).scalar_one()
    assert int(denied) == 1


def test_analyst_cannot_review(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref).json()
    response = _review(client, claim["id"], "ACCEPT", headers=ANALYST)
    assert response.status_code == 403


def test_authorless_review_is_403_not_500(
    client: TestClient,
    source_ref: tuple[str, int],
    migrator_engine: Engine,
) -> None:
    claim_id = uuid.uuid4()
    claim_key = uuid.uuid4()
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO assessment.claims ("
                "id, claim_key, revision_no, content_digest, statement, "
                "claim_kind, provenance, source_ref_id, source_revision_no, "
                "created_by) VALUES ("
                ":id, :claim_key, 1, :digest, 'Authorless claim', 'FACT', "
                "'CURATED', :source_ref_id, :revision_no, NULL)"
            ),
            {
                "id": claim_id,
                "claim_key": claim_key,
                "digest": "0" * 64,
                "source_ref_id": source_ref[0],
                "revision_no": source_ref[1],
            },
        )
    response = _review(client, claim_id, "ACCEPT")
    assert response.status_code == 403


def test_second_decision_is_409(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref).json()
    assert _review(client, claim["id"], "ACCEPT").status_code == 201
    assert _review(client, claim["id"], "REJECT").status_code == 409


def test_request_evidence_is_terminal(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref).json()
    assert _review(client, claim["id"], "REQUEST_EVIDENCE").status_code == 201
    assert _review(client, claim["id"], "ACCEPT").status_code == 409


def test_stale_revision_is_409(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    statement = f"Stale revision {uuid.uuid4()}"
    first = _create_claim(client, source_ref, statement=statement).json()
    second = _create_claim(
        client, source_ref, statement=statement, as_of="2026-12-07T00:00:00Z"
    ).json()
    assert second["revision_no"] == 2
    assert _review(client, first["id"], "ACCEPT").status_code == 409


def test_parallel_decisions_one_success(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    claim = _create_claim(client, source_ref).json()
    url = f"{BASE}/claims/{claim['id']}:review"
    body = {
        "revision_id": claim["id"],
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


# --- Derived active and versioning (AC-10) ---------------------------------


def test_new_revision_deactivates_the_old_approval(
    client: TestClient, source_ref: tuple[str, int]
) -> None:
    statement = f"Versioned claim {uuid.uuid4()}"
    first = _create_claim(client, source_ref, statement=statement).json()
    assert _review(client, first["id"], "ACCEPT").status_code == 201
    active = client.get(f"{BASE}/claims/{first['id']}", headers=ANALYST).json()
    assert active["review_state"] == "ACCEPT"
    assert active["active"] is True

    second = _create_claim(
        client, source_ref, statement=statement, as_of="2026-12-07T00:00:00Z"
    ).json()
    assert second["revision_no"] == 2
    old = client.get(f"{BASE}/claims/{first['id']}", headers=ANALYST).json()
    assert old["review_state"] == "ACCEPT"
    assert old["active"] is False
    new = client.get(f"{BASE}/claims/{second['id']}", headers=ANALYST).json()
    assert new["review_state"] == "PENDING"
    assert new["active"] is False


# --- Grants and the customer-approval boundary (AC-11, AC-14) --------------


def test_assessment_grants_are_insert_only(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as connection:
        for table in (
            "assessment.claims",
            "assessment.evidence",
            "assessment.admiralty_ratings",
            "review.assessment_reviews",
        ):
            assert connection.execute(
                text("SELECT has_table_privilege('cyberjab_app', :t, 'INSERT')"),
                {"t": table},
            ).scalar_one()
            assert not connection.execute(
                text("SELECT has_table_privilege('cyberjab_app', :t, 'SELECT')"),
                {"t": table},
            ).scalar_one()
            assert not connection.execute(
                text("SELECT has_table_privilege('cyberjab_app', :t, 'UPDATE')"),
                {"t": table},
            ).scalar_one()
            assert not connection.execute(
                text("SELECT has_table_privilege('cyberjab_app', :t, 'DELETE')"),
                {"t": table},
            ).scalar_one()
        count = connection.execute(
            text("SELECT count(*) FROM assessment.authorized_claim_feed()")
        ).scalar_one()
        assert int(count) >= 0


def test_new_path_cannot_approve_a_customer_revision(
    client: TestClient, migrator_engine: Engine
) -> None:
    with migrator_engine.connect() as connection:
        revision_id = connection.execute(
            text("SELECT id FROM customers.profile_revisions LIMIT 1")
        ).scalar_one_or_none()
    if revision_id is None:
        pytest.skip("no customer profile revision is available")
    response = _review(client, revision_id, "ACCEPT")
    assert response.status_code == 409
    with migrator_engine.connect() as connection:
        written = connection.execute(
            text(
                "SELECT count(*) FROM review.assessment_reviews "
                "WHERE subject_id = :revision_id"
            ),
            {"revision_id": revision_id},
        ).scalar_one()
    assert int(written) == 0


def test_0026_self_approval_guard_is_unchanged(migrator_engine: Engine) -> None:
    with migrator_engine.connect() as connection:
        definition = connection.execute(
            text(
                "SELECT with_check FROM pg_policies "
                "WHERE schemaname = 'customers' "
                "AND tablename = 'revision_approvals' "
                "AND policyname = 'revision_approvals_insert'"
            )
        ).scalar_one()
    assert "app.current_user_id()" in (definition or "")
    assert "governance.audit_events" in (definition or "")


def test_review_subject_type_check_rejects_profile(migrator_engine: Engine) -> None:
    with migrator_engine.connect() as connection:
        transaction = connection.begin()
        try:
            reviewer_id = connection.execute(
                text(
                    "SELECT id FROM identity.users "
                    "WHERE email = 'reviewer@cyberjab.local'"
                )
            ).scalar_one()
            with pytest.raises(DBAPIError) as error:
                connection.execute(
                    text(
                        "INSERT INTO review.assessment_reviews ("
                        "id, subject_type, subject_id, decision, reviewer_id, "
                        "rationale) VALUES (gen_random_uuid(), 'PROFILE', "
                        "gen_random_uuid(), 'ACCEPT', :reviewer_id, 'x')"
                    ),
                    {"reviewer_id": reviewer_id},
                )
            assert getattr(error.value.orig, "sqlstate", None) == "23514"
        finally:
            transaction.rollback()
