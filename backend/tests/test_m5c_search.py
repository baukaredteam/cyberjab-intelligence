"""M5-C: scoped full-text search, bounded paging and failure containment.

Requires the real test database at 0032. The search router is mounted in a thin
analyst wrapper because `analyst_api/router.py` and the OpenAPI contract are
owned by M5-E on this branch.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import quantiles

import httpx
import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.core.config import AppEnv
from app.interfaces.analyst_api.search_routes import router as search_router
from app.main import create_app
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BACKEND_DIR = Path(__file__).resolve().parents[1]
BASE = "/api/analyst/v1"
ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}

NS = uuid.UUID("6f1c6f8e-2d5a-4f5e-9c1e-1d2a3b4c5d6e")
DENYLIST = (
    "Threadlinqs",
    "threadlinqs.com",
    "intel.threadlinqs.com",
    "tl-creds",
    "Threadlinqs Purple",
)

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    with engine.connect() as connection:
        present = connection.execute(
            text("SELECT to_regclass('search.search_documents')")
        ).scalar_one()
    if present is None:
        environment = os.environ.copy()
        environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
        upgraded = subprocess.run(
            ["uv", "run", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=environment,
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def runtime_engine() -> Iterator[Engine]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def customer_ids(migrator_engine: Engine) -> dict[str, uuid.UUID]:
    with migrator_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT name, id FROM customers.organizations")
        ).all()
    by_name = {str(row[0]): row[1] for row in rows}
    northwind = by_name.get("Northwind Aviation")
    meridian = by_name.get("Meridian Fintech")
    if northwind is None or meridian is None:
        pytest.skip("the seeded organizations are not present")
    return {"org_a": northwind, "org_b": meridian}


def _document_values(
    customer_id: uuid.UUID,
    *,
    sequence: int,
    title: str,
    body: str,
) -> dict[str, object]:
    entity_id = uuid.uuid5(NS, f"m5c:document:entity:{sequence}")
    revision_id = uuid.uuid5(NS, f"m5c:document:revision:{sequence}")
    digest = f"{sequence:04d}" * 16
    return {
        "customer_id": customer_id,
        "entity_type": "REPORT",
        "entity_id": entity_id,
        "revision_id": revision_id,
        "digest": digest,
        "title": title,
        "body": body,
        "source_refs": json.dumps(
            [
                {
                    "entity": "REPORT",
                    "revision_id": str(revision_id),
                    "digest": digest,
                }
            ]
        ),
    }


_DOCUMENT_SQL = text(
    "INSERT INTO search.search_documents "
    "(customer_id, entity_type, entity_id, revision_id, content_digest, "
    " title, body, source_refs) VALUES "
    "(:customer_id, :entity_type, :entity_id, :revision_id, :digest, "
    " :title, :body, CAST(:source_refs AS jsonb)) ON CONFLICT DO NOTHING"
)


@pytest.fixture(scope="module", autouse=True)
def seeded_documents(
    migrator_engine: Engine, customer_ids: dict[str, uuid.UUID]
) -> Iterator[None]:
    org_a = customer_ids["org_a"]
    org_b = customer_ids["org_b"]
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM search.revocations WHERE entity_id IN "
                "(SELECT entity_id FROM search.search_documents "
                " WHERE title LIKE 'M5C %')"
            )
        )
        connection.execute(
            text("DELETE FROM search.search_documents WHERE title LIKE 'M5C %'")
        )
        for sequence in range(1, 201):
            connection.execute(
                _DOCUMENT_SQL,
                _document_values(
                    org_a,
                    sequence=sequence,
                    title=f"M5C advisory {sequence}",
                    body=(
                        "M5C shared synthetic aviation signal for Northwind "
                        f"number {sequence}."
                    ),
                ),
            )
        for sequence in range(201, 206):
            connection.execute(
                _DOCUMENT_SQL,
                _document_values(
                    org_b,
                    sequence=sequence,
                    title=f"M5C advisory {sequence}",
                    body=(
                        "M5C shared synthetic aviation signal for Meridian "
                        f"number {sequence}."
                    ),
                ),
            )
        connection.execute(
            _DOCUMENT_SQL,
            _document_values(
                org_a,
                sequence=301,
                title="M5C Кибератака",
                body="Кибератака эксплуатирует уязвимость и требует проверки сети.",
            ),
        )
        connection.execute(
            _DOCUMENT_SQL,
            _document_values(
                org_a,
                sequence=302,
                title="M5C CVE-2026-0001 advisory",
                body="CVE-2026-0001 is exploited in the synthetic lab only.",
            ),
        )
        connection.execute(
            _DOCUMENT_SQL,
            _document_values(
                org_a,
                sequence=303,
                title="M5C revocable source",
                body="M5C revocable synthetic signal disappears on revocation.",
            ),
        )
    yield
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM search.revocations WHERE entity_id IN "
                "(SELECT entity_id FROM search.search_documents "
                " WHERE title LIKE 'M5C %')"
            )
        )
        connection.execute(
            text("DELETE FROM search.search_documents WHERE title LIKE 'M5C %'")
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
    analyst = APIRouter(prefix=BASE)
    analyst.include_router(search_router)
    app.include_router(analyst)
    with TestClient(app) as test_client:
        yield test_client


def _search(
    client: TestClient,
    payload: dict[str, object],
    headers: dict[str, str] = ANALYST,
) -> httpx.Response:
    return client.post(f"{BASE}/search", json=payload, headers=headers)


def test_m5c_search_returns_exact_revision_digest_and_source_refs(
    client: TestClient, customer_ids: dict[str, uuid.UUID]
) -> None:
    response = _search(
        client,
        {"query": "M5C advisory", "limit": 5, "scopeKey": str(customer_ids["org_a"])},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert 0 < len(body["hits"]) <= 5
    for hit in body["hits"]:
        assert hit["entity_type"] == "REPORT"
        assert len(hit["content_digest"]) == 64
        assert hit["revision_id"]
        assert hit["source_refs"][0]["revision_id"] == hit["revision_id"]
        assert hit["source_refs"][0]["digest"] == hit["content_digest"]
        assert hit["snippet"]
        for term in DENYLIST:
            assert term.lower() not in hit["title"].lower()
            assert term.lower() not in hit["snippet"].lower()


def test_m5c_search_limit_cap_offset_and_total(
    client: TestClient, customer_ids: dict[str, uuid.UUID]
) -> None:
    org_a = str(customer_ids["org_a"])
    first = _search(client, {"query": "M5C shared", "limit": 50, "scopeKey": org_a})
    assert first.status_code == 200, first.text
    page = first.json()
    assert len(page["hits"]) == 50
    assert page["total"] == 200
    assert [hit["position"] for hit in page["hits"]] == list(range(1, 51))

    tail = _search(
        client,
        {"query": "M5C shared", "limit": 50, "offset": 195, "scopeKey": org_a},
    )
    assert tail.status_code == 200, tail.text
    tail_body = tail.json()
    assert len(tail_body["hits"]) == 5
    assert [hit["position"] for hit in tail_body["hits"]] == [196, 197, 198, 199, 200]

    too_many = _search(client, {"query": "M5C shared", "limit": 51})
    assert too_many.status_code == 422
    negative = _search(client, {"query": "M5C shared", "offset": -1})
    assert negative.status_code == 422
    empty = _search(client, {"query": "   "})
    assert empty.status_code == 422
    missing = _search(client, {"limit": 10})
    assert missing.status_code == 422


def test_m5c_search_foreign_scope_is_not_found(
    client: TestClient, customer_ids: dict[str, uuid.UUID]
) -> None:
    foreign = _search(
        client,
        {"query": "M5C shared", "scopeKey": str(customer_ids["org_b"])},
        headers=LIMITED,
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["code"] == "NOT_FOUND"

    own = _search(
        client,
        {"query": "M5C shared", "scopeKey": str(customer_ids["org_a"])},
        headers=LIMITED,
    )
    assert own.status_code == 200, own.text
    assert own.json()["total"] == 200

    malformed = _search(client, {"query": "M5C shared", "scopeKey": "not-a-uuid"})
    assert malformed.status_code == 422


def test_m5c_search_never_returns_another_customer(
    client: TestClient, customer_ids: dict[str, uuid.UUID]
) -> None:
    response = _search(client, {"query": "M5C shared", "limit": 50}, headers=LIMITED)
    assert response.status_code == 200, response.text
    allowed = {
        uuid.uuid5(NS, f"m5c:document:entity:{sequence}")
        for sequence in range(1, 201)
    }
    for hit in response.json()["hits"]:
        assert uuid.UUID(hit["entity_id"]) in allowed
    assert response.json()["total"] == 200
    assert customer_ids["org_a"]


def test_m5c_search_cyrillic_and_identifier_tokens(client: TestClient) -> None:
    cyrillic = _search(client, {"query": "кибератака"})
    assert cyrillic.status_code == 200, cyrillic.text
    assert cyrillic.json()["total"] == 1
    assert "Кибератака" in cyrillic.json()["hits"][0]["title"]

    identifier = _search(client, {"query": "CVE-2026-0001"})
    assert identifier.status_code == 200, identifier.text
    assert identifier.json()["total"] == 1
    assert "CVE-2026-0001" in identifier.json()["hits"][0]["title"]


def test_m5c_search_revoked_source_disappears(
    client: TestClient,
    migrator_engine: Engine,
    customer_ids: dict[str, uuid.UUID],
) -> None:
    before = _search(client, {"query": "M5C revocable"})
    assert before.status_code == 200, before.text
    assert before.json()["total"] == 1
    entity_id = uuid.UUID(before.json()["hits"][0]["entity_id"])
    revision_id = uuid.UUID(before.json()["hits"][0]["revision_id"])

    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO search.revocations "
                "(customer_id, entity_type, entity_id, revision_id) "
                "VALUES (:customer_id, 'REPORT', :entity_id, :revision_id) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "customer_id": customer_ids["org_a"],
                "entity_id": entity_id,
                "revision_id": revision_id,
            },
        )

    after = _search(client, {"query": "M5C revocable"})
    assert after.status_code == 200, after.text
    assert after.json()["total"] == 0
    assert after.json()["hits"] == []

    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM search.revocations "
                "WHERE entity_id = :entity_id AND revision_id = :revision_id"
            ),
            {"entity_id": entity_id, "revision_id": revision_id},
        )


def test_m5c_search_stix_and_taxii_shapes_are_rejected(client: TestClient) -> None:
    stix_body = _search(
        client,
        {
            "query": "M5C shared",
            "type": "bundle",
            "objects": [{"type": "indicator"}],
        },
    )
    assert stix_body.status_code == 422
    taxii_body = _search(
        client, {"query": "M5C shared", "taxii_collection": "collection-1"}
    )
    assert taxii_body.status_code == 422
    assert client.get(f"{BASE}/taxii2/collections").status_code == 404
    assert client.post(f"{BASE}/search/stix", json={}).status_code == 404


def test_m5c_search_no_vector_columns_generated_tsvector_and_gin(
    migrator_engine: Engine,
) -> None:
    with migrator_engine.connect() as connection:
        generated = connection.execute(
            text(
                "SELECT a.attgenerated FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'search' AND c.relname = 'search_documents' "
                "AND a.attname = 'search_vector'"
            )
        ).scalar_one()
        gin = connection.execute(
            text(
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'search' "
                "AND tablename = 'search_documents' "
                "AND indexdef LIKE '%USING gin%' "
                "AND indexdef LIKE '%search_vector%'"
            )
        ).scalar_one()
        vector_columns = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_schema = 'search' AND (data_type = 'vector' "
                "OR column_name ~* 'embedding' "
                "OR (column_name ~* 'vector' AND column_name <> 'search_vector'))"
            )
        ).scalar_one()
    assert generated == "s"
    assert gin == 1
    assert vector_columns == 0


def test_m5c_search_direct_select_is_denied(runtime_engine: Engine) -> None:
    with pytest.raises(DBAPIError) as error, runtime_engine.connect() as connection:
        connection.execute(text("SELECT * FROM search.search_documents"))
    assert getattr(error.value.orig, "sqlstate", None) == "42501"


def test_m5c_search_thousand_requests_never_return_500(client: TestClient) -> None:
    def call(_: int) -> int:
        return _search(client, {"query": "M5C shared", "limit": 10}).status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        statuses = list(pool.map(call, range(1000)))
    assert statuses.count(500) == 0
    assert set(statuses) == {200}


def test_m5c_search_p95_is_under_500ms(client: TestClient) -> None:
    _search(client, {"query": "M5C shared", "limit": 50})
    samples: list[float] = []
    for _ in range(200):
        started = time.perf_counter()
        response = _search(client, {"query": "M5C shared", "limit": 50})
        samples.append(time.perf_counter() - started)
        assert response.status_code == 200
    p95 = quantiles(samples, n=20)[18]
    assert p95 < 0.5, f"p95 was {p95:.3f}s"


def test_m5c_search_position_is_stable_for_a_repeated_request(
    client: TestClient, customer_ids: dict[str, uuid.UUID]
) -> None:
    payload = {
        "query": "M5C shared",
        "limit": 20,
        "offset": 40,
        "scopeKey": str(customer_ids["org_a"]),
    }
    first = _search(client, payload)
    second = _search(client, payload)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()
