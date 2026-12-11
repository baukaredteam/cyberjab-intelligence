"""M8-C: deterministic feed to report link, append-only journal and routes.

Pure tests need no database. Storage, scope and digest tests run against the
real test database at head 0041 and skip when the test database URLs are unset.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.integrations.threadlinqs_feed_port.port import FeedItemRaw, FeedPage
from app.interfaces.analyst_api.feed_routes import router as feed_router
from app.interfaces.analyst_api.report_link_routes import router as link_router
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from app.modules.intel import feed_ingestion, report_link
from app.modules.intel.feed_ingestion import FeedSyncOut
from app.modules.intelligence.importing import NAMESPACE
from tests.conftest import build_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "organizations"
BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0042"
BASE = "/api/analyst/v1"

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000008c0a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000008c0b1")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

LINKED_PAYLOAD: dict[str, Any] = {
    "title": "Synthetic linked advisory one",
    "summary": "A synthetic report that must resolve to a shared report revision.",
    "affected_platforms": ["synthetic-vpn"],
    "applicability": "exhaustive",
    "sectors": ["aviation"],
    "geography": ["Kazakhstan"],
    "indicators": ["198.51.100.77"],
}


def _raw(
    external_id: str,
    payload: dict[str, Any],
    *,
    published_at: str = "2026-12-07T09:00:00Z",
    source_id: str = "m8c-synthetic-source",
) -> FeedItemRaw:
    return FeedItemRaw(
        external_id=external_id,
        source_id=source_id,
        published_at=published_at,
        payload=payload,
        tlp="CLEAR",
    )


class _StaticFeed:
    """A deterministic, socket-free feed port for one fetch cycle."""

    def __init__(self, items: Sequence[FeedItemRaw]) -> None:
        self._items = tuple(items)
        self.calls = 0

    def list_since(self, cursor: str | None, limit: int) -> FeedPage:
        self.calls += 1
        return FeedPage(items=self._items, next_cursor=None)

    def get_item(self, external_id: str) -> FeedItemRaw:
        raise AssertionError("the synthetic port is list-only in this test")


def _lines(name: str) -> list[dict[str, Any]]:
    path = FIXTURES / name
    return [
        dict(item)
        for item in (
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    ]


# --- pure: deterministic identity, digest and DTO shape ---------------------


def test_report_source_key_is_namespaced_and_deterministic() -> None:
    assert report_link.report_source_key("m8c-report-1") == "feed:m8c-report-1"
    assert report_link.report_id_for("m8c-report-1") == uuid.uuid5(
        NAMESPACE, "report:feed:m8c-report-1"
    )
    assert report_link.report_id_for("m8c-report-1") == report_link.report_id_for(
        "m8c-report-1"
    )


def test_source_key_longer_than_the_column_is_refused() -> None:
    report_link.report_source_key("a" * 295)
    with pytest.raises(report_link.ReportLinkError):
        report_link.report_source_key("a" * 296)


def test_payload_permutation_keeps_the_feed_digest() -> None:
    first = {"title": "T", "summary": "S", "indicators": ["a", "b"]}
    second = {"indicators": ["a", "b"], "summary": "S", "title": "T"}
    assert feed_ingestion.feed_content_digest(_raw("x", first)) == (
        feed_ingestion.feed_content_digest(_raw("x", second))
    )


def test_event_dto_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        report_link.FeedReportLinkEventOut(
            id=uuid.uuid4(),
            customerId=ORG_A,
            feedItemDigest="a" * 64,
            reportId=None,
            reportDigest=None,
            status="NO_MATCH",
            createdAt="2026-12-07T09:00:00Z",
            extra="forbidden",
        )


def test_malformed_payload_is_no_match_without_a_write() -> None:
    link = report_link.resolve_report_id(
        cast(Session, None),
        _raw("m8c-no-summary", {"title": "Only a title"}),
        feed_digest="a" * 64,
    )
    assert link.status == report_link.STATUS_NO_MATCH
    assert link.report_id is None
    assert link.report_digest is None
    assert link.reason is not None


# --- database harness -------------------------------------------------------


def _alembic_environment() -> dict[str, str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return environment


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _ensure_head(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        import subprocess

        result = subprocess.run(
            ["uv", "run", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=_alembic_environment(),
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == HEAD_REVISION


def _create_user(
    connection: Any, key: str, customer: uuid.UUID
) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"m8c-{key}-{uuid.uuid4().hex[:10]}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :display_name)"
        ),
        {"id": user_id, "email": email, "display_name": email},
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
            "(user_id, customer_id, access_level) VALUES (:id, :customer, 'read')"
        ),
        {"id": user_id, "customer": customer},
    )
    return user_id, email


_GUARDED_TABLES = (
    "intel.feed_report_link_events",
    "intel.feed_items",
    "intel.feed_sources",
    "intel.mcp_sources",
    "governance.audit_events",
    "intelligence.source_refs",
    "intelligence.report_revisions",
)


def _set_guards(connection: Any, *, enable: bool) -> None:
    action = "ENABLE" if enable else "DISABLE"
    for table in _GUARDED_TABLES:
        connection.execute(
            text(
                f"ALTER TABLE {table} {action} TRIGGER "
                f"trg_{table.replace('.', '_')}_immutable"
            )
        )


def _reset_work(engine: Engine) -> None:
    with engine.begin() as connection:
        _set_guards(connection, enable=False)
        params = {"a": ORG_A, "b": ORG_B}
        connection.execute(
            text(
                "DELETE FROM governance.audit_events "
                "WHERE customer_id IN (:a, :b) "
                "AND object_type IN ('feed_source', 'feed_item')"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM intel.feed_report_link_events "
                 "WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM intel.feed_items WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM intel.feed_sources WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM intel.mcp_sources WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.source_refs WHERE report_revision_id IN ("
                "SELECT rr.id FROM intelligence.report_revisions rr "
                "JOIN intelligence.reports r ON r.id = rr.report_id "
                "WHERE r.source_key LIKE 'feed:m8c-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN ("
                "SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:m8c-%')"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE source_key LIKE 'feed:m8c-%'")
        )
        _set_guards(connection, enable=True)


def _purge_all(engine: Engine, user_ids: Sequence[uuid.UUID]) -> None:
    _reset_work(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE user_id = "
                "ANY(CAST(:users AS uuid[])) OR customer_id IN (:a, :b)"
            ),
            {"a": ORG_A, "b": ORG_B, "users": list(user_ids)},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles "
                "WHERE user_id = ANY(CAST(:users AS uuid[]))"
            ),
            {"users": list(user_ids)},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = ANY(CAST(:users AS uuid[]))"),
            {"users": list(user_ids)},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    users: dict[str, tuple[uuid.UUID, str]] = {}
    try:
        _ensure_head(migrator)
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'M8-C tenant A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'M8-C tenant B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar')"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
            users["analyst"] = _create_user(connection, "analyst", ORG_A)
            users["foreign"] = _create_user(connection, "foreign", ORG_B)

        settings = build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
        app = create_app(settings)
        parent = APIRouter(prefix=BASE)
        parent.include_router(feed_router)
        parent.include_router(link_router)
        app.include_router(parent)
        with TestClient(app) as client:
            yield {
                "client": client,
                "migrator": migrator,
                "runtime": runtime,
                "users": users,
            }
    finally:
        _purge_all(migrator, [value[0] for value in users.values()])
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    _reset_work(harness["migrator"])
    return harness


def _headers(harness: dict[str, Any], key: str = "analyst") -> dict[str, str]:
    return {"X-Dev-User": harness["users"][key][1]}


def _identity(harness: dict[str, Any], key: str = "analyst") -> Identity:
    user_id, email = harness["users"][key]
    return Identity(
        user_id=user_id,
        email=email,
        display_name=email,
        roles=("ANALYST",),
        customer_ids=(ORG_A if key == "analyst" else ORG_B,),
    )


def _create_source(
    harness: dict[str, Any], *, customer: uuid.UUID = ORG_A, key: str = "analyst"
) -> uuid.UUID:
    response = harness["client"].post(
        f"{BASE}/customers/{customer}/feed-sources",
        json={
            "url": "https://intel.threadlinqs.com/mcp",
            "authMode": "token_header",
            "authSecretRef": "vault://m8c/synthetic/source",
            "toolAllowlist": ["list_reports"],
            "syncSchedule": "*/15 * * * *",
            "enabled": True,
            "sourceReliability": "B",
        },
        headers=_headers(harness, key),
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


def _fetch(
    harness: dict[str, Any],
    source_id: uuid.UUID,
    items: Sequence[FeedItemRaw],
    *,
    customer: uuid.UUID = ORG_A,
    key: str = "analyst",
) -> FeedSyncOut:
    with Session(harness["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer)},
        )
        outcome = feed_ingestion.fetch_source(
            session,
            _identity(harness, key),
            customer_id=customer,
            source_id=source_id,
            feed_port=cast(Any, _StaticFeed(items)),
        )
        session.commit()
    return outcome


def _items(harness: dict[str, Any]) -> list[dict[str, Any]]:
    response = harness["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items", headers=_headers(harness)
    )
    assert response.status_code == 200, response.text
    return cast(list[dict[str, Any]], response.json())


def _item_by_external_id(harness: dict[str, Any], external_id: str) -> dict[str, Any]:
    for item in _items(harness):
        if item["externalId"] == external_id:
            return item
    raise AssertionError(f"feed item {external_id} is not visible")


def _scalar(engine: Engine, statement: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(statement), params).scalar_one()


def _rows(engine: Engine, statement: str, **params: Any) -> list[tuple[Any, ...]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(statement), params).all()]


def _sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None) or getattr(
        error.orig, "pgcode", None
    )


_COMMIT_SQL = text(
    "SELECT linked_revision_no FROM intel.commit_feed_report_revision("
    ":report_id, :source_key, :title, :summary, CAST(:platforms AS text[]), "
    ":applicability, CAST(:sectors AS text[]), CAST(:geography AS text[]), "
    ":digest, :source_kind)"
)


def _commit_params(
    *,
    source_key: str = "feed:m8c-helper-probe",
    digest: str = "d" * 64,
) -> dict[str, Any]:
    return {
        "report_id": uuid.uuid4(),
        "source_key": source_key,
        "title": "helper probe",
        "summary": "A synthetic helper probe.",
        "platforms": ["synthetic-vpn"],
        "applicability": "partial",
        "sectors": ["aviation"],
        "geography": ["Kazakhstan"],
        "digest": digest,
        "source_kind": "threadlinqs-feed",
    }


# --- database: active link, idempotency, revisions, journal -----------------


@db
def test_migration_head_is_the_current_chain(api: dict[str, Any]) -> None:
    assert _version(api["migrator"]) == HEAD_REVISION


@db
def test_linked_item_carries_the_deterministic_report_id(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    raw = _raw("m8c-report-1", LINKED_PAYLOAD)
    outcome = _fetch(api, source_id, [raw])
    assert outcome.stored == 1

    item = _item_by_external_id(api, "m8c-report-1")
    expected_id = str(report_link.report_id_for("m8c-report-1"))
    digest = feed_ingestion.feed_content_digest(raw)
    assert item["contentDigest"] == digest
    assert item["reportId"] == expected_id

    revision = _rows(
        api["migrator"],
        "SELECT revision_no, content_digest FROM intelligence.report_revisions "
        "WHERE report_id = :report",
        report=uuid.UUID(expected_id),
    )
    assert revision == [(1, digest)]
    ref = _scalar(
        api["migrator"],
        "SELECT source_key FROM intelligence.source_refs s "
        "JOIN intelligence.report_revisions rr ON rr.id = s.report_revision_id "
        "WHERE rr.report_id = :report",
        report=uuid.UUID(expected_id),
    )
    assert ref == "feed:m8c-report-1"


@db
def test_repeat_fetch_stores_nothing_and_keeps_one_link(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    raw = _raw("m8c-report-1", LINKED_PAYLOAD)
    first = _fetch(api, source_id, [raw])
    second = _fetch(api, source_id, [raw])
    assert first.stored == 1
    assert second.stored == 0
    assert second.duplicates == 1

    assert len(_items(api)) == 1
    assert (
        _scalar(
            api["migrator"],
            "SELECT count(*) FROM intel.feed_report_link_events "
            "WHERE customer_id = :customer",
            customer=ORG_A,
        )
        == 1
    )


@db
def test_new_digest_appends_a_revision_without_rewriting(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    first_raw = _raw("m8c-report-1", LINKED_PAYLOAD)
    second_payload = dict(LINKED_PAYLOAD)
    second_payload["summary"] = "A changed synthetic summary."
    second_raw = _raw(
        "m8c-report-1", second_payload, published_at="2026-12-08T09:00:00Z"
    )

    _fetch(api, source_id, [first_raw])
    changed = _fetch(api, source_id, [first_raw, second_raw])
    assert changed.stored == 1

    report = report_link.report_id_for("m8c-report-1")
    revisions = _rows(
        api["migrator"],
        "SELECT revision_no, content_digest FROM intelligence.report_revisions "
        "WHERE report_id = :report ORDER BY revision_no",
        report=report,
    )
    assert [row[0] for row in revisions] == [1, 2]
    assert revisions[0][1] == feed_ingestion.feed_content_digest(first_raw)
    assert revisions[1][1] == feed_ingestion.feed_content_digest(second_raw)
    assert len(_items(api)) == 2


@db
def test_unlinked_payload_is_journaled_as_no_match(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    raw = _raw("m8c-report-2", {"title": "Only a title"})
    outcome = _fetch(api, source_id, [raw])
    assert outcome.stored == 1

    item = _item_by_external_id(api, "m8c-report-2")
    assert item["reportId"] is None
    event = _rows(
        api["migrator"],
        "SELECT status, report_id, report_digest "
        "FROM intel.feed_report_link_events WHERE customer_id = :customer",
        customer=ORG_A,
    )
    assert event == [("NO_MATCH", None, None)]
    assert (
        _scalar(
            api["migrator"],
            "SELECT count(*) FROM intelligence.reports "
            "WHERE source_key = 'feed:m8c-report-2'",
        )
        == 0
    )


@db
def test_link_and_event_routes_serve_the_active_link(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    raw = _raw("m8c-report-1", LINKED_PAYLOAD)
    _fetch(api, source_id, [raw])
    item = _item_by_external_id(api, "m8c-report-1")

    link = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items/{item['id']}/report-link",
        headers=_headers(api),
    )
    assert link.status_code == 200, link.text
    body = link.json()
    assert body["reportId"] == str(report_link.report_id_for("m8c-report-1"))
    assert body["feedDigest"] == feed_ingestion.feed_content_digest(raw)
    assert body["reportDigest"] == body["feedDigest"]
    assert body["version"] == 1

    events = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-report-link-events", headers=_headers(api)
    )
    assert events.status_code == 200, events.text
    statuses = [event["status"] for event in events.json()]
    assert statuses == ["LINKED"]

    foreign = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items/{item['id']}/report-link",
        headers=_headers(api, "foreign"),
    )
    assert foreign.status_code == 404, foreign.text


@db
def test_unlinked_item_link_route_is_404(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    _fetch(api, source_id, [_raw("m8c-report-2", {"title": "Only a title"})])
    item = _item_by_external_id(api, "m8c-report-2")
    response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items/{item['id']}/report-link",
        headers=_headers(api),
    )
    assert response.status_code == 404, response.text


@db
def test_foreign_scope_and_direct_read_are_refused(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    _fetch(api, source_id, [_raw("m8c-report-1", LINKED_PAYLOAD)])

    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_B)},
        )
        seen = session.execute(
            text(
                "SELECT count(*) FROM intel.authorized_feed_report_events("
                ":scope_key, CAST(:ids AS uuid[]))"
            ),
            {"scope_key": f"customer:{ORG_A}", "ids": [ORG_A]},
        ).scalar_one()
        assert int(seen) == 0

        with pytest.raises(DBAPIError) as denied:
            session.execute(text("SELECT count(*) FROM intel.feed_report_link_events"))
        assert _sqlstate(denied.value) == "42501"
        session.rollback()


@db
def test_definer_path_requires_the_ingestion_flag(api: dict[str, Any]) -> None:
    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        with pytest.raises(DBAPIError) as denied:
            session.execute(_COMMIT_SQL, _commit_params())
        assert _sqlstate(denied.value) == "42501"
        session.rollback()


@db
def test_definer_path_rejects_a_foreign_key_and_digest(api: dict[str, Any]) -> None:
    for source_key, digest in (
        ("other:m8c-helper", "d" * 64),
        ("feed:m8c-helper", "NOT-A-DIGEST"),
    ):
        with Session(api["runtime"]) as session:
            session.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(ORG_A)},
            )
            session.execute(
                text("SELECT set_config('app.feed_ingest', 'true', true)")
            )
            with pytest.raises(DBAPIError) as denied:
                session.execute(
                    _COMMIT_SQL,
                    _commit_params(source_key=source_key, digest=digest),
                )
            assert _sqlstate(denied.value) == "42501"
            session.rollback()


@db
def test_definer_path_accepts_a_flagged_scoped_call(api: dict[str, Any]) -> None:
    source_key = f"feed:m8c-helper-{uuid.uuid4().hex}"
    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        session.execute(text("SELECT set_config('app.feed_ingest', 'true', true)"))
        revision_no = session.execute(
            _COMMIT_SQL, _commit_params(source_key=source_key)
        ).scalar_one()
        assert int(revision_no) == 1
        session.rollback()


@db
def test_non_duplicate_integrity_error_is_not_masked(
    api: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id = _create_source(api)
    bogus = report_link.ReportLink(
        status=report_link.STATUS_LINKED,
        report_id=uuid.uuid4(),
        report_digest="a" * 64,
        revision_no=1,
    )
    monkeypatch.setattr(
        report_link, "resolve_report_id", lambda *args, **kwargs: bogus
    )
    with pytest.raises(IntegrityError):
        _fetch(api, source_id, [_raw("m8c-report-1", LINKED_PAYLOAD)])
    assert _items(api) == []


@db
def test_two_tenants_append_revisions_to_one_shared_report(
    api: dict[str, Any],
) -> None:
    source_a = _create_source(api, customer=ORG_A, key="analyst")
    source_b = _create_source(api, customer=ORG_B, key="foreign")
    raw_a = _raw(
        "m8c-shared-report", LINKED_PAYLOAD, source_id="m8c-config-a"
    )
    raw_b = _raw(
        "m8c-shared-report", LINKED_PAYLOAD, source_id="m8c-config-b"
    )
    assert feed_ingestion.feed_content_digest(raw_a) != (
        feed_ingestion.feed_content_digest(raw_b)
    )

    _fetch(api, source_a, [raw_a], customer=ORG_A, key="analyst")
    _fetch(api, source_b, [raw_b], customer=ORG_B, key="foreign")

    report = report_link.report_id_for("m8c-shared-report")
    revisions = _rows(
        api["migrator"],
        "SELECT revision_no, content_digest FROM intelligence.report_revisions "
        "WHERE report_id = :report ORDER BY revision_no",
        report=report,
    )
    # Both tenant revisions stay in the shared immutable chain (M8-C), but the
    # M8-F projection (0042) resolves each tenant to its own revision by the
    # LINKED journal row, never by fetch order.
    assert [row[0] for row in revisions] == [1, 2]
    assert revisions[0][1] != revisions[1][1]
    assert (
        _scalar(
            api["migrator"],
            "SELECT count(*) FROM intel.feed_items "
            "WHERE external_id = 'm8c-shared-report'",
        )
        == 2
    )

    digest_a = feed_ingestion.feed_content_digest(raw_a)
    digest_b = feed_ingestion.feed_content_digest(raw_b)

    def _visible(tenant: uuid.UUID, ids: list[uuid.UUID]) -> list[tuple[Any, ...]]:
        with Session(api["runtime"]) as session:
            session.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(tenant)},
            )
            seen = session.execute(
                text(
                    "SELECT revision_no, content_digest FROM "
                    "intelligence.authorized_latest_report("
                    ":report, CAST(:ids AS uuid[]))"
                ),
                {"report": report, "ids": ids},
            ).all()
            session.rollback()
        return [tuple(row) for row in seen]

    assert _visible(ORG_A, [ORG_A]) == [(1, digest_a)]
    assert _visible(ORG_B, [ORG_B]) == [(2, digest_b)]
    # A caller-supplied foreign tenant id cannot widen the server scope.
    assert _visible(ORG_A, [ORG_B]) == []
    assert _visible(ORG_B, [ORG_A]) == []


@db
def test_link_route_is_404_when_the_revision_version_is_missing(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    _fetch(api, source_id, [_raw("m8c-report-1", LINKED_PAYLOAD)])
    item = _item_by_external_id(api, "m8c-report-1")
    with api["migrator"].begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intel.feed_report_link_events ("
                "id, customer_id, scope_key, feed_item_digest, report_id, "
                "report_digest, status, created_at) VALUES ("
                ":id, :customer, :scope, :digest, :report, :bogus, 'LINKED', "
                "now() + interval '1 minute')"
            ),
            {
                "id": uuid.uuid4(),
                "customer": ORG_A,
                "scope": f"customer:{ORG_A}",
                "digest": item["contentDigest"],
                "report": uuid.UUID(item["reportId"]),
                "bogus": "c" * 64,
            },
        )

    response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items/{item['id']}/report-link",
        headers=_headers(api),
    )
    assert response.status_code == 404, response.text


@db
def test_feed_and_relevance_digests_are_byte_equal_before_and_after(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    raw = _raw("m8c-report-1", LINKED_PAYLOAD)
    feed_before = feed_ingestion.feed_content_digest(raw)
    relevance_before = canonical_digest(
        {
            "platforms": LINKED_PAYLOAD["affected_platforms"],
            "applicability": LINKED_PAYLOAD["applicability"],
            "sectors": LINKED_PAYLOAD["sectors"],
            "geography": LINKED_PAYLOAD["geography"],
        }
    )

    _fetch(api, source_id, [raw])

    report = report_link.report_id_for("m8c-report-1")
    row = _rows(
        api["migrator"],
        "SELECT affected_platforms, applicability, sectors, geography, "
        "content_digest FROM intelligence.report_revisions "
        "WHERE report_id = :report",
        report=report,
    )
    assert len(row) == 1
    platforms, applicability, sectors, geography, stored_digest = row[0]
    assert stored_digest == feed_before
    # The relevance key is built from the four report fields only; the link id
    # is never part of it (ADR-008 section 3).
    relevance_after = canonical_digest(
        {
            "platforms": platforms,
            "applicability": applicability,
            "sectors": sectors,
            "geography": geography,
        }
    )
    assert relevance_after == relevance_before


def test_fixture_file_is_a_bounded_linked_report_set() -> None:
    lines = _lines("m8c_synthetic_linked_reports.ndjson")
    assert len(lines) == 3
    raw = _raw(str(lines[0]["external_id"]), dict(lines[0]["payload"]))
    assert raw.payload["summary"]
    assert report_link.report_source_key(raw.external_id).startswith("feed:")
