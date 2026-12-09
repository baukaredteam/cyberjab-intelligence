"""M5-D: relational memory — scope history, exact lineage and human review.

Requires the real test database at head 0033. The memory router is mounted on a
local parent router; registering it in the shared `router.py` belongs to M5-E.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.core.config import AppEnv
from app.interfaces.analyst_api.memory_routes import router as memory_router
from app.main import create_app
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"
MIGRATOR_HEADERS = {"X-Dev-User": "reviewer@cyberjab.local"}
A_READ = {"X-Dev-User": "limited@cyberjab.local"}
B_READ = {"X-Dev-User": "m5d-b-analyst@example.test"}
B_EMAIL = "m5d-b-analyst@example.test"
SCOPE = "m5d-scope"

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
    parent = APIRouter(prefix=BASE)
    parent.include_router(memory_router)
    app.include_router(parent)
    with TestClient(app) as test_client:
        yield test_client


def _org_id(engine: Engine, name: str) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT id FROM customers.organizations WHERE name = :name"),
                {"name": name},
            ).scalar_one()
        )


def _user_id(engine: Engine, email: str) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT id FROM identity.users WHERE email = :email"),
                {"email": email},
            ).scalar_one()
        )


def _source_ref(engine: Engine) -> tuple[str, int]:
    with engine.connect() as connection:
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


def _new_claim(engine: Engine, *, author_id: str, source_ref: tuple[str, int]) -> dict[str, str]:
    claim_key = uuid.uuid4()
    claim_id = uuid.uuid4()
    digest = uuid.uuid4().hex * 2
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO assessment.claims ("
                "id, claim_key, revision_no, content_digest, statement, claim_kind, "
                "provenance, source_ref_id, source_revision_no, created_by) VALUES ("
                ":id, :claim_key, 1, :digest, :statement, 'FACT', 'CURATED', "
                ":source_ref, :source_revision, :author)"
            ),
            {
                "id": claim_id,
                "claim_key": claim_key,
                "digest": digest,
                "statement": f"M5-D shared claim {claim_key}",
                "source_ref": source_ref[0],
                "source_revision": source_ref[1],
                "author": author_id,
            },
        )
    return {
        "entity_id": str(claim_key),
        "revision_id": str(claim_id),
        "digest": digest,
    }


def _new_hypothesis(
    engine: Engine,
    *,
    customer_id: str,
    author_id: str,
    revisions: int,
    tag: str,
) -> dict[str, Any]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT match_id, report_id, report_revision_id, profile_revision_id "
                "FROM relevance.match_revisions "
                "WHERE customer_id = :customer_id "
                "AND profile_revision_id IS NOT NULL "
                "ORDER BY created_at DESC, id DESC LIMIT 1"
            ),
            {"customer_id": customer_id},
        ).first()
    if row is None:
        pytest.skip("no match revision fixture for the requested tenant")
    match_id, report_id, report_revision_id, profile_revision_id = row
    match_revision_id = uuid.uuid4()
    analysis_id = uuid.uuid4()
    hypothesis_id = uuid.uuid4()
    revision_rows: list[dict[str, str]] = []
    with engine.begin() as connection:
        next_no = connection.execute(
            text(
                "SELECT coalesce(max(revision_no), 0) + 1 "
                "FROM relevance.match_revisions WHERE match_id = :match_id"
            ),
            {"match_id": match_id},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO relevance.match_revisions ("
                "id, match_id, customer_id, report_id, report_revision_id, "
                "profile_revision_id, revision_no, rule_version, outcome, "
                "rationale, factors, content_digest, actor) VALUES ("
                ":id, :match_id, :customer_id, :report_id, :report_revision_id, "
                ":profile_revision_id, :revision_no, 'relevance-v2', 'MATCH', "
                ":rationale, '[]'::jsonb, :digest, 'system')"
            ),
            {
                "id": match_revision_id,
                "match_id": match_id,
                "customer_id": customer_id,
                "report_id": report_id,
                "report_revision_id": report_revision_id,
                "profile_revision_id": profile_revision_id,
                "revision_no": next_no,
                "rationale": f"M5-D {tag} fixture",
                "digest": uuid.uuid4().hex * 2,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.analyses ("
                "id, customer_id, report_id, match_revision_id, "
                "profile_revision_id, title, created_by) VALUES ("
                ":id, :customer_id, :report_id, :match_revision_id, "
                ":profile_revision_id, :title, :author)"
            ),
            {
                "id": analysis_id,
                "customer_id": customer_id,
                "report_id": report_id,
                "match_revision_id": match_revision_id,
                "profile_revision_id": profile_revision_id,
                "title": f"M5-D {tag}",
                "author": author_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypotheses ("
                "id, analysis_id, customer_id, author_id, status) "
                "VALUES (:id, :analysis_id, :customer_id, :author, 'APPROVED')"
            ),
            {
                "id": hypothesis_id,
                "analysis_id": analysis_id,
                "customer_id": customer_id,
                "author": author_id,
            },
        )
        for index in range(revisions):
            revision_id = uuid.uuid4()
            digest = uuid.uuid4().hex * 2
            revision_rows.append(
                {"revision_id": str(revision_id), "digest": digest}
            )
            connection.execute(
                text(
                    "INSERT INTO analysis.hypothesis_revisions ("
                    "id, hypothesis_id, customer_id, revision_no, statement, "
                    "rationale, alternatives, criteria, content_digest, author_id) "
                    "VALUES (:id, :hypothesis_id, :customer_id, :revision_no, "
                    ":statement, 'synthetic rationale', 'none', 'scope', "
                    ":digest, :author)"
                ),
                {
                    "id": revision_id,
                    "hypothesis_id": hypothesis_id,
                    "customer_id": customer_id,
                    "revision_no": index + 1,
                    "statement": f"M5-D {tag} revision {index + 1}",
                    "digest": digest,
                    "author": author_id,
                },
            )
        head = revision_rows[-1]["revision_id"]
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = :head "
                "WHERE id = :id"
            ),
            {"head": head, "id": hypothesis_id},
        )
    return {
        "entity_id": str(hypothesis_id),
        "revisions": revision_rows,
        "head": head,
    }


def _ensure_b_reader(engine: Engine, customer_id: str) -> None:
    user_id = uuid.uuid5(uuid.NAMESPACE_URL, f"m5d-reader:{customer_id}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name) "
                "VALUES (:id, :email, 'M5-D B reader') ON CONFLICT (id) DO NOTHING"
            ),
            {"id": user_id, "email": B_EMAIL},
        )
        connection.execute(
            text(
                "INSERT INTO identity.customer_access "
                "(user_id, customer_id, access_level) "
                "VALUES (:user_id, :customer_id, 'read') "
                "ON CONFLICT DO NOTHING"
            ),
            {"user_id": user_id, "customer_id": customer_id},
        )
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:user_id, 'ANALYST') ON CONFLICT DO NOTHING"
            ),
            {"user_id": user_id},
        )


def _body(
    *,
    entity_type: str,
    entity_id: str,
    revision_id: str,
    digest: str,
    expected_revision_id: str,
    scope: str = SCOPE,
    epistemic_class: str = "DECISION",
    links: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "entityRef": {
            "type": entity_type,
            "id": entity_id,
            "revisionId": revision_id,
        },
        "scopeKey": scope,
        "epistemicClass": epistemic_class,
        "sourceRefs": [
            {
                "entity": entity_type,
                "revisionId": revision_id,
                "digest": digest,
            }
        ],
        "statement": f"M5-D decision {uuid.uuid4()}",
        "uncertainty": "LOW",
        "rationale": "Bounded synthetic verification.",
        "expectedRevisionId": expected_revision_id,
        "links": links or [],
    }


def _accept(
    client: TestClient,
    *,
    entity_type: str,
    entity: dict[str, Any],
    revision: dict[str, str],
    headers: dict[str, str] = MIGRATOR_HEADERS,
    scope: str = SCOPE,
    epistemic_class: str = "DECISION",
    links: list[dict[str, str]] | None = None,
) -> httpx.Response:
    return client.post(
        f"{BASE}/memory/records",
        json=_body(
            entity_type=entity_type,
            entity_id=entity["entity_id"],
            revision_id=revision["revision_id"],
            digest=revision["digest"],
            expected_revision_id=entity["head"],
            scope=scope,
            epistemic_class=epistemic_class,
            links=links,
        ),
        headers=headers,
    )


@pytest.fixture(scope="module")
def seeded(
    migrator_engine: Engine, client: TestClient
) -> dict[str, Any]:
    northwind = _org_id(migrator_engine, "Northwind Aviation")
    meridian = _org_id(migrator_engine, "Meridian Fintech")
    reviewer = _user_id(migrator_engine, "reviewer@cyberjab.local")
    analyst = _user_id(migrator_engine, "analyst@cyberjab.local")
    _ensure_b_reader(migrator_engine, meridian)
    source_ref = _source_ref(migrator_engine)

    tenant_a = _new_hypothesis(
        migrator_engine,
        customer_id=northwind,
        author_id=analyst,
        revisions=50,
        tag="tenant A",
    )
    tenant_b = _new_hypothesis(
        migrator_engine,
        customer_id=meridian,
        author_id=analyst,
        revisions=50,
        tag="tenant B",
    )
    shared_claims = [
        _new_claim(migrator_engine, author_id=analyst, source_ref=source_ref)
        for _ in range(10)
    ]

    for revision in tenant_a["revisions"]:
        response = _accept(
            client,
            entity_type="HYPOTHESIS",
            entity=tenant_a,
            revision=revision,
        )
        assert response.status_code == 200, response.text
    for revision in tenant_b["revisions"]:
        response = _accept(
            client,
            entity_type="HYPOTHESIS",
            entity=tenant_b,
            revision=revision,
        )
        assert response.status_code == 200, response.text
    for claim in shared_claims:
        response = _accept(
            client,
            entity_type="CLAIM",
            entity={"entity_id": claim["entity_id"], "head": claim["revision_id"]},
            revision=claim,
        )
        assert response.status_code == 200, response.text

    return {
        "northwind": northwind,
        "meridian": meridian,
        "reviewer": reviewer,
        "analyst": analyst,
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "shared_claims": shared_claims,
    }


# --- AC-10: 2 customers, 50 decisions each, 10 shared ----------------------


def test_ac10_two_customers_see_their_own_set_plus_shared(
    client: TestClient, seeded: dict[str, Any]
) -> None:
    a_rows = client.get(
        f"{BASE}/memory/history", params={"scope": SCOPE}, headers=A_READ
    )
    assert a_rows.status_code == 200, a_rows.text
    a_data = a_rows.json()
    assert len(a_data) == 60
    assert {row["customerId"] for row in a_data} == {
        seeded["northwind"],
        None,
    }

    b_rows = client.get(
        f"{BASE}/memory/history", params={"scope": SCOPE}, headers=B_READ
    )
    assert b_rows.status_code == 200, b_rows.text
    b_data = b_rows.json()
    assert len(b_data) == 60
    assert {row["customerId"] for row in b_data} == {
        seeded["meridian"],
        None,
    }

    shared_ids = [row["id"] for row in a_data if row["customerId"] is None]
    assert len(shared_ids) == 10
    assert shared_ids == [row["id"] for row in b_data if row["customerId"] is None]

    next_a = client.get(
        f"{BASE}/memory/history", params={"scope": SCOPE}, headers=A_READ
    ).json()
    assert [row["id"] for row in next_a] == [row["id"] for row in a_data]

    foreign = client.get(
        f"{BASE}/memory/history",
        params={"scope": "m5d-scope-of-another-tenant"},
        headers=A_READ,
    )
    assert foreign.status_code == 200
    assert foreign.json() == []


def test_ac10_shared_rows_are_explicitly_shared(
    client: TestClient, seeded: dict[str, Any]
) -> None:
    rows = client.get(
        f"{BASE}/memory/history", params={"scope": SCOPE}, headers=A_READ
    ).json()
    shared = [row for row in rows if row["customerId"] is None]
    assert len(shared) == 10
    assert all(row["entityType"] == "CLAIM" for row in shared)
    assert all(row["outcome"] == "KNOWN" for row in shared)


# --- AC-09: five epistemic classes, exact lineage --------------------------


def test_ac09_five_classes_are_accepted_and_the_sixth_is_422(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=1,
        tag="classes",
    )
    for epistemic_class in (
        "SOURCE_ASSERTION",
        "HYPOTHESIS",
        "OBSERVATION",
        "DECISION",
        "UNKNOWN",
    ):
        response = _accept(
            client,
            entity_type="HYPOTHESIS",
            entity=hypothesis,
            revision=hypothesis["revisions"][0],
            scope="m5d-classes",
            epistemic_class=epistemic_class,
        )
        assert response.status_code == 200, response.text
    refused = client.post(
        f"{BASE}/memory/records",
        json=_body(
            entity_type="HYPOTHESIS",
            entity_id=hypothesis["entity_id"],
            revision_id=hypothesis["revisions"][0]["revision_id"],
            digest=hypothesis["revisions"][0]["digest"],
            expected_revision_id=hypothesis["head"],
            scope="m5d-classes",
            epistemic_class="RULE",
        ),
        headers=MIGRATOR_HEADERS,
    )
    assert refused.status_code == 422


def test_ac09_unknown_revision_is_404(
    client: TestClient, seeded: dict[str, Any]
) -> None:
    response = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity={
            "entity_id": str(uuid.uuid4()),
            "head": str(uuid.uuid4()),
        },
        revision={"revision_id": str(uuid.uuid4()), "digest": "a" * 64},
    )
    assert response.status_code == 404


def test_ac09_source_ref_is_required(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=1,
        tag="no-source",
    )
    body = _body(
        entity_type="HYPOTHESIS",
        entity_id=hypothesis["entity_id"],
        revision_id=hypothesis["revisions"][0]["revision_id"],
        digest=hypothesis["revisions"][0]["digest"],
        expected_revision_id=hypothesis["head"],
        scope="m5d-no-source",
    )
    body["sourceRefs"] = []
    response = client.post(
        f"{BASE}/memory/records", json=body, headers=MIGRATOR_HEADERS
    )
    assert response.status_code == 422


def test_ac09_source_digest_must_match(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=1,
        tag="digest",
    )
    response = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision={
            "revision_id": hypothesis["revisions"][0]["revision_id"],
            "digest": "b" * 64,
        },
        scope="m5d-digest",
    )
    assert response.status_code == 422


def test_ac09_exact_revision_and_digest_are_returned(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=1,
        tag="lineage",
    )
    revision = hypothesis["revisions"][0]
    response = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=revision,
        scope="m5d-lineage",
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["revisionId"] == revision["revision_id"]
    assert payload["sourceRefs"][0]["revisionId"] == revision["revision_id"]
    assert payload["sourceRefs"][0]["digest"] == revision["digest"]
    assert payload["contentDigest"] == payload["contentDigest"].lower()
    assert len(payload["contentDigest"]) == 64


# --- AC-03: human review, stale CAS and concurrency -----------------------


def test_ac03_author_cannot_accept_their_own_revision(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["reviewer"],
        revisions=1,
        tag="self-review",
    )
    response = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=hypothesis["revisions"][0],
        scope="m5d-self",
    )
    assert response.status_code == 403
    with migrator_engine.connect() as connection:
        denials = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events "
                "WHERE action = 'memory.record.denied' AND actor_id = :actor"
            ),
            {"actor": seeded["reviewer"]},
        ).scalar_one()
    assert denials >= 1


def test_ac03_stale_expected_revision_is_409(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=2,
        tag="stale",
    )
    first, second = hypothesis["revisions"]
    response = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=first,
        scope="m5d-stale",
    )
    assert response.status_code == 200, response.text
    stale = client.post(
        f"{BASE}/memory/records",
        json=_body(
            entity_type="HYPOTHESIS",
            entity_id=hypothesis["entity_id"],
            revision_id=second["revision_id"],
            digest=second["digest"],
            expected_revision_id=first["revision_id"],
            scope="m5d-stale",
        ),
        headers=MIGRATOR_HEADERS,
    )
    assert stale.status_code == 409


def test_ac03_parallel_accepts_one_success(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=1,
        tag="parallel",
    )
    body = _body(
        entity_type="HYPOTHESIS",
        entity_id=hypothesis["entity_id"],
        revision_id=hypothesis["revisions"][0]["revision_id"],
        digest=hypothesis["revisions"][0]["digest"],
        expected_revision_id=hypothesis["head"],
        scope="m5d-parallel",
    )

    async def _run() -> list[int]:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", timeout=60
        ) as async_client:
            responses = await asyncio.gather(
                *[
                    async_client.post(
                        f"{BASE}/memory/records",
                        json=body,
                        headers=MIGRATOR_HEADERS,
                    )
                    for _ in range(20)
                ]
            )
        return [response.status_code for response in responses]

    statuses = asyncio.run(_run())
    assert statuses.count(200) == 1
    assert statuses.count(409) == 19
    assert statuses.count(500) == 0


# --- AC-04: typed links, stale context ------------------------------------


def test_ac04_typed_links_carry_the_exact_target_revision(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=2,
        tag="links",
    )
    first, second = hypothesis["revisions"]
    base = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=first,
        scope="m5d-links",
    )
    assert base.status_code == 200, base.text
    base_row = base.json()
    linked = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=second,
        scope="m5d-links",
        links=[
            {
                "type": "SUPPORTS",
                "toId": base_row["id"],
                "toRevisionId": base_row["revisionId"],
            }
        ],
    )
    assert linked.status_code == 200, linked.text
    link = linked.json()["links"][0]
    assert link["type"] == "SUPPORTS"
    assert link["toId"] == base_row["id"]
    assert link["toRevisionId"] == base_row["revisionId"]
    assert link["toDigest"] == base_row["contentDigest"]

    stale = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=second,
        scope="m5d-links",
        epistemic_class="OBSERVATION",
        links=[
            {
                "type": "RELATES_TO",
                "toId": base_row["id"],
                "toRevisionId": str(uuid.uuid4()),
            }
        ],
    )
    assert stale.status_code == 409

    unknown = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=second,
        scope="m5d-links",
        epistemic_class="UNKNOWN",
        links=[
            {
                "type": "RELATES_TO",
                "toId": str(uuid.uuid4()),
                "toRevisionId": str(uuid.uuid4()),
            }
        ],
    )
    assert unknown.status_code == 404


def test_ac04_changed_context_is_unknown_needs_context(
    client: TestClient, migrator_engine: Engine, seeded: dict[str, Any]
) -> None:
    hypothesis = _new_hypothesis(
        migrator_engine,
        customer_id=seeded["northwind"],
        author_id=seeded["analyst"],
        revisions=1,
        tag="context",
    )
    revision = hypothesis["revisions"][0]
    accepted = _accept(
        client,
        entity_type="HYPOTHESIS",
        entity=hypothesis,
        revision=revision,
        scope="m5d-context",
    )
    assert accepted.status_code == 200, accepted.text
    record_id = accepted.json()["id"]

    with migrator_engine.begin() as connection:
        next_revision = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO analysis.hypothesis_revisions ("
                "id, hypothesis_id, customer_id, revision_no, statement, "
                "rationale, alternatives, criteria, content_digest, author_id) "
                "VALUES (:id, :hypothesis_id, :customer_id, 2, "
                "'M5-D context moved', 'synthetic', 'none', 'scope', :digest, "
                ":author)"
            ),
            {
                "id": next_revision,
                "hypothesis_id": hypothesis["entity_id"],
                "customer_id": seeded["northwind"],
                "digest": uuid.uuid4().hex * 2,
                "author": seeded["analyst"],
            },
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = :head "
                "WHERE id = :id"
            ),
            {"head": next_revision, "id": hypothesis["entity_id"]},
        )

    rows = client.get(
        f"{BASE}/memory/history",
        params={"scope": "m5d-context"},
        headers=A_READ,
    ).json()
    assert len(rows) == 1
    assert rows[0]["id"] == record_id
    assert rows[0]["outcome"] == "UNKNOWN"
    assert rows[0]["needsContext"] is True
    assert "ENTITY_REVISION_STALE" in rows[0]["unknownFactors"]
    assert "SOURCE_REVISION_STALE" in rows[0]["unknownFactors"]
    assert rows[0]["epistemicClass"] == "DECISION"


# --- AC-02 / AC-09: storage boundaries under the runtime role --------------


def test_ac02_direct_read_under_app_is_denied(runtime_engine: Engine) -> None:
    with (
        pytest.raises(DBAPIError) as error,
        runtime_engine.connect() as connection,
    ):
        connection.execute(text("SELECT count(*) FROM memory.records"))
    state = getattr(error.value.orig, "sqlstate", None) or getattr(
        error.value.orig, "pgcode", None
    )
    assert state == "42501"


def test_ac09_update_and_delete_under_app_are_denied(runtime_engine: Engine) -> None:
    for statement in (
        "UPDATE memory.records SET status = 'REJECTED'",
        "DELETE FROM memory.records",
    ):
        with (
            pytest.raises(DBAPIError) as error,
            runtime_engine.begin() as connection,
        ):
            connection.execute(text(statement))
        state = getattr(error.value.orig, "sqlstate", None) or getattr(
            error.value.orig, "pgcode", None
        )
        assert state == "42501"


def test_ac02_grants_and_rls_are_exactly_append_only(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT "
                " has_table_privilege('cyberjab_app', 'memory.records', 'INSERT'),"
                " has_table_privilege('cyberjab_app', 'memory.records', 'SELECT'),"
                " has_table_privilege('cyberjab_app', 'memory.relationships', 'INSERT'),"
                " has_table_privilege('cyberjab_app', 'memory.relationships', 'SELECT')"
            )
        ).one()
        assert row[0] is True
        assert row[1] is False
        assert row[2] is True
        assert row[3] is False
        forced = connection.execute(
            text(
                "SELECT count(*) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'memory' "
                "AND c.relname IN ('records', 'relationships') "
                "AND c.relrowsecurity AND c.relforcerowsecurity"
            )
        ).scalar_one()
    assert forced == 2
