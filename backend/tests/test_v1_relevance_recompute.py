"""V1-02: relevance recompute for one imported report.

Pure CLI and signature tests need no database. Storage and HTTP integration
tests run against the disposable test database at head 0048 and skip when the
test database URLs are unset.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.main import create_app
from app.modules.relevance.service import recompute_all
from tests.conftest import build_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND_DIR / "scripts" / "recompute_relevance.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0048"
BASE = "/api/analyst/v1"

ORG_WIN = uuid.UUID("00000000-0000-4000-8000-00000002a001")
ORG_MAC = uuid.UUID("00000000-0000-4000-8000-00000002b001")
OUR_ORGS = (ORG_WIN, ORG_MAC)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

_GUARDED_TABLES = (
    "intel.feed_report_link_events",
    "intel.feed_items",
    "intel.feed_sources",
    "intel.mcp_sources",
    "governance.audit_events",
    "intelligence.source_refs",
    "intelligence.report_revisions",
    "relevance.match_reasons",
    "relevance.match_revisions",
    "customers.profile_revisions",
)


def _report_body(
    external_id: str,
    *,
    applicability: str = "exhaustive",
    platforms: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "externalId": external_id,
        "publishedAt": "2026-12-21T09:00:00Z",
        "tlp": "AMBER",
        "report": {
            "title": "Synthetic V1-02 advisory",
            "summary": "Synthetic summary for the relevance recompute test.",
            "affectedPlatforms": (
                ["windows_sysmon"] if platforms is None else platforms
            ),
            "applicability": applicability,
            "sectors": ["finance"],
            "geography": ["Singapore"],
        },
    }


def test_recompute_all_report_id_is_optional_keyword_only() -> None:
    parameter = inspect.signature(recompute_all).parameters["report_id"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is None


def _run_cli(
    *args: str, env_overrides: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("DATABASE_URL_MIGRATOR", None)
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_cli_help_lists_report_id() -> None:
    result = _run_cli("--help")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--report-id" in result.stdout


def test_cli_rejects_invalid_report_id() -> None:
    result = _run_cli("--report-id", "not-a-uuid")
    assert result.returncode != 0
    assert "--report-id" in result.stderr


def test_cli_valid_report_id_requires_migrator_dsn() -> None:
    result = _run_cli("--report-id", str(uuid.uuid4()))
    assert result.returncode != 0
    assert "DATABASE_URL_MIGRATOR is required" in result.stderr


def test_cli_keeps_migrator_dsn_and_advisory_lock() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "LOCK_KEY = 741_852_963" in source
    assert 'os.environ.get("DATABASE_URL_MIGRATOR")' in source
    assert "SELECT pg_advisory_lock(:key)" in source
    assert "SELECT pg_advisory_unlock(:key)" in source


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
    params = {"a": ORG_WIN, "b": ORG_MAC}
    with engine.begin() as connection:
        _set_guards(connection, enable=False)
        connection.execute(
            text(
                "DELETE FROM relevance.match_reasons WHERE match_revision_id IN ("
                "SELECT id FROM relevance.match_revisions WHERE customer_id IN (:a, :b) "
                "OR report_id IN (SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v102-%'))"
            ),
            params,
        )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = NULL, "
                "effective_revision_id = NULL WHERE customer_id IN (:a, :b) "
                "OR report_id IN (SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v102-%')"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM relevance.match_revisions WHERE customer_id IN (:a, :b) "
                "OR report_id IN (SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v102-%')"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM relevance.matches WHERE customer_id IN (:a, :b) "
                "OR report_id IN (SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v102-%')"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "AND object_type IN ('feed_source', 'feed_item')"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM intel.feed_report_link_events "
                "WHERE customer_id IN (:a, :b)"
            ),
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
                "WHERE r.source_key LIKE 'feed:v102-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN ("
                "SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v102-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v102-%'"
            )
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        _set_guards(connection, enable=True)


def _purge_all(engine: Engine, user_ids: Sequence[uuid.UUID]) -> None:
    _reset_work(engine)
    with engine.begin() as connection:
        _set_guards(connection, enable=False)
        users = list(user_ids)
        stale = connection.execute(
            text(
                "SELECT id FROM identity.users "
                "WHERE email LIKE 'v102-%@test.local'"
            )
        ).scalars().all()
        users.extend(uid for uid in stale if uid not in users)
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE user_id = "
                "ANY(CAST(:users AS uuid[])) OR customer_id IN (:a, :b)"
            ),
            {"a": ORG_WIN, "b": ORG_MAC, "users": users},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles "
                "WHERE user_id = ANY(CAST(:users AS uuid[]))"
            ),
            {"users": users},
        )
        connection.execute(
            text(
                "DELETE FROM identity.users "
                "WHERE id = ANY(CAST(:users AS uuid[]))"
            ),
            {"users": users},
        )
        connection.execute(
            text(
                "DELETE FROM customers.profile_revisions "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": ORG_WIN, "b": ORG_MAC},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": ORG_WIN, "b": ORG_MAC},
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        _set_guards(connection, enable=True)


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    user_id = uuid.uuid4()
    email = f"v102-analyst-{uuid.uuid4().hex[:10]}@test.local"
    try:
        with migrator.connect() as connection:
            version = connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        assert str(version) == HEAD_REVISION
        _purge_all(migrator, [])
        with Session(migrator) as session, session.begin():
            recompute_all(session)
        with migrator.connect() as connection:
            base_org_count = int(
                connection.execute(
                    text("SELECT count(*) FROM customers.organizations")
                ).scalar_one()
            )
            base_report_count = int(
                connection.execute(
                    text("SELECT count(*) FROM intelligence.reports")
                ).scalar_one()
            )
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'V1-02 Windows Org', 'finance', ARRAY['Singapore'], "
                    "ARRAY['windows_sysmon'], 'splunk'), "
                    "(:b, 'V1-02 Macos Org', 'finance', ARRAY['Singapore'], "
                    "ARRAY['macos'], 'splunk')"
                ),
                {"a": ORG_WIN, "b": ORG_MAC},
            )
            for org, platforms in (
                (ORG_WIN, ["windows_sysmon"]),
                (ORG_MAC, ["macos"]),
            ):
                content = {
                    "platforms": platforms,
                    "sector": "finance",
                    "geo": ["Singapore"],
                }
                digest = hashlib.sha256(
                    json.dumps(content, sort_keys=True).encode("utf-8")
                ).hexdigest()
                connection.execute(
                    text(
                        "INSERT INTO customers.profile_revisions "
                        "(id, customer_id, revision_no, content, content_digest) "
                        "VALUES (:id, :org, 1, CAST(:content AS jsonb), :digest)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "org": org,
                        "content": json.dumps(content),
                        "digest": digest,
                    },
                )
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name) "
                    "VALUES (:id, :email, :email)"
                ),
                {"id": user_id, "email": email},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, 'ANALYST')"
                ),
                {"id": user_id},
            )
            for org in OUR_ORGS:
                connection.execute(
                    text(
                        "INSERT INTO identity.customer_access "
                        "(user_id, customer_id, access_level) "
                        "VALUES (:id, :org, 'read')"
                    ),
                    {"id": user_id, "org": org},
                )

        settings = build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
        with TestClient(create_app(settings)) as client:
            yield {
                "client": client,
                "migrator": migrator,
                "runtime": runtime,
                "email": email,
                "user_id": user_id,
                "base_org_count": base_org_count,
                "base_report_count": base_report_count,
            }
    finally:
        _purge_all(migrator, [user_id])
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    _reset_work(harness["migrator"])
    return harness


def _headers(api: dict[str, Any]) -> dict[str, str]:
    return {"X-Dev-User": api["email"]}


def _create_source(api: dict[str, Any]) -> uuid.UUID:
    response = api["client"].post(
        f"{BASE}/customers/{ORG_WIN}/feed-sources",
        json={
            "url": "https://intel.example.invalid/mcp",
            "authMode": "token_header",
            "authSecretRef": "vault://v102/synthetic/source",
            "toolAllowlist": ["list_reports"],
            "syncSchedule": "*/15 * * * *",
            "enabled": False,
            "sourceReliability": "B",
        },
        headers=_headers(api),
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


def _import(
    api: dict[str, Any], source_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    response = api["client"].post(
        f"{BASE}/customers/{ORG_WIN}/feed-sources/{source_id}/imports",
        json=body,
        headers=_headers(api),
    )
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def _scalar(engine: Engine, statement: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(statement), params).scalar_one()


def _recompute(engine: Engine, report_id: uuid.UUID | None = None) -> int:
    with Session(engine) as session, session.begin():
        if report_id is None:
            return recompute_all(session)
        return recompute_all(session, report_id=report_id)


def _match_count(engine: Engine, report_id: uuid.UUID) -> int:
    return int(
        _scalar(
            engine,
            "SELECT count(*) FROM relevance.match_revisions WHERE report_id = :rid",
            rid=report_id,
        )
    )


def _outcome_for(engine: Engine, report_id: uuid.UUID, customer: uuid.UUID) -> str:
    return str(
        _scalar(
            engine,
            "SELECT outcome FROM relevance.match_revisions "
            "WHERE report_id = :rid AND customer_id = :cid "
            "ORDER BY revision_no DESC LIMIT 1",
            rid=report_id,
            cid=customer,
        )
    )


def _feed(
    api: dict[str, Any], customer: uuid.UUID, path: str = "/intelligence"
) -> list[dict[str, Any]]:
    response = api["client"].get(
        f"{BASE}{path}",
        params={"customer_id": str(customer)},
        headers=_headers(api),
    )
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()
    return rows


def _by_report(
    rows: list[dict[str, Any]], report_id: uuid.UUID
) -> dict[str, Any] | None:
    return next(
        (row for row in rows if uuid.UUID(row["report_id"]) == report_id), None
    )


@db
def test_recompute_for_one_report_only_and_is_idempotent(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    suffix = uuid.uuid4().hex[:10]
    imported_a = _import(api, source_id, _report_body(f"v102-a-{suffix}"))
    imported_b = _import(api, source_id, _report_body(f"v102-b-{suffix}"))
    assert imported_a["status"] == "LINKED"
    assert imported_a["created"] is True
    assert imported_a["reportRevisionId"] is not None
    assert imported_a["revisionNo"] == 1
    rid_a = uuid.UUID(imported_a["reportId"])
    rid_b = uuid.UUID(imported_b["reportId"])
    assert rid_a != rid_b

    engine = api["migrator"]
    org_count = int(
        _scalar(engine, "SELECT count(*) FROM customers.organizations")
    )
    assert _match_count(engine, rid_a) == 0
    assert _match_count(engine, rid_b) == 0

    created = _recompute(engine, rid_a)
    assert created == org_count
    assert _match_count(engine, rid_a) == org_count
    assert _match_count(engine, rid_b) == 0
    assert (
        int(
            _scalar(
                engine,
                "SELECT count(*) FROM relevance.matches WHERE report_id = :rid",
                rid=rid_b,
            )
        )
        == 0
    )
    assert _outcome_for(engine, rid_a, ORG_WIN) == "MATCH"
    assert _outcome_for(engine, rid_a, ORG_MAC) == "NO_MATCH"
    reason_count = int(
        _scalar(
            engine,
            "SELECT count(*) FROM relevance.match_reasons WHERE match_revision_id IN ("
            "SELECT id FROM relevance.match_revisions WHERE report_id = :rid)",
            rid=rid_a,
        )
    )
    assert reason_count > 0

    again = _recompute(engine, rid_a)
    assert again == 0
    assert _match_count(engine, rid_a) == org_count
    assert _match_count(engine, rid_b) == 0

    created_b = _recompute(engine, rid_b)
    assert created_b == org_count
    assert _match_count(engine, rid_b) == org_count
    assert _match_count(engine, rid_a) == org_count

    assert _recompute(engine, uuid.uuid4()) == 0


@db
def test_imported_report_enters_intelligence_only_after_recompute(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    suffix = uuid.uuid4().hex[:10]
    imported = _import(api, source_id, _report_body(f"v102-match-{suffix}"))
    rid = uuid.UUID(imported["reportId"])

    assert _by_report(_feed(api, ORG_WIN), rid) is None
    assert _by_report(_feed(api, ORG_WIN, "/intelligence/needs-context"), rid) is None
    assert _by_report(_feed(api, ORG_MAC), rid) is None

    created = _recompute(api["migrator"], rid)
    assert created >= len(OUR_ORGS)

    matched = _by_report(_feed(api, ORG_WIN), rid)
    assert matched is not None
    assert matched["customer_id"] == str(ORG_WIN)
    assert matched["report_id"] == str(rid)
    assert matched["outcome"] == "MATCH"
    assert matched["title"] == "Synthetic V1-02 advisory"
    assert _by_report(_feed(api, ORG_WIN, "/intelligence/needs-context"), rid) is None
    assert _by_report(_feed(api, ORG_MAC), rid) is None
    assert _by_report(_feed(api, ORG_MAC, "/intelligence/needs-context"), rid) is None

    detail = api["client"].get(
        f"{BASE}/intelligence/{rid}/matches/{ORG_MAC}", headers=_headers(api)
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["outcome"] == "NO_MATCH"


@db
def test_partial_disjoint_report_lands_in_needs_context(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    suffix = uuid.uuid4().hex[:10]
    imported = _import(
        api,
        source_id,
        _report_body(f"v102-partial-{suffix}", applicability="partial"),
    )
    rid = uuid.UUID(imported["reportId"])

    assert _by_report(_feed(api, ORG_MAC, "/intelligence/needs-context"), rid) is None
    assert _by_report(_feed(api, ORG_MAC), rid) is None

    created = _recompute(api["migrator"], rid)
    assert created >= len(OUR_ORGS)

    assert _outcome_for(api["migrator"], rid, ORG_WIN) == "MATCH"
    assert _outcome_for(api["migrator"], rid, ORG_MAC) == "UNKNOWN"
    unknown = _by_report(_feed(api, ORG_MAC, "/intelligence/needs-context"), rid)
    assert unknown is not None
    assert unknown["outcome"] == "UNKNOWN"
    assert _by_report(_feed(api, ORG_MAC), rid) is None
    matched = _by_report(_feed(api, ORG_WIN), rid)
    assert matched is not None
    assert matched["outcome"] == "MATCH"

    detail = api["client"].get(
        f"{BASE}/intelligence/{rid}/matches/{ORG_MAC}", headers=_headers(api)
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["outcome"] == "UNKNOWN"


@db
def test_recompute_without_report_id_keeps_full_behaviour(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    suffix = uuid.uuid4().hex[:10]
    rid_a = uuid.UUID(
        _import(api, source_id, _report_body(f"v102-all-a-{suffix}"))["reportId"]
    )
    rid_b = uuid.UUID(
        _import(api, source_id, _report_body(f"v102-all-b-{suffix}"))["reportId"]
    )
    engine = api["migrator"]
    org_count = api["base_org_count"] + len(OUR_ORGS)
    expected = org_count * 2 + len(OUR_ORGS) * api["base_report_count"]

    created = _recompute(engine)
    assert created == expected
    assert _match_count(engine, rid_a) == org_count
    assert _match_count(engine, rid_b) == org_count
    for org in OUR_ORGS:
        own = int(
            _scalar(
                engine,
                "SELECT count(*) FROM relevance.match_revisions "
                "WHERE customer_id = :cid",
                cid=org,
            )
        )
        assert own == api["base_report_count"] + 2

    assert _recompute(engine) == 0


@db
def test_cli_report_id_recomputes_only_that_report(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    suffix = uuid.uuid4().hex[:10]
    rid_a = uuid.UUID(
        _import(api, source_id, _report_body(f"v102-cli-a-{suffix}"))["reportId"]
    )
    rid_b = uuid.UUID(
        _import(api, source_id, _report_body(f"v102-cli-b-{suffix}"))["reportId"]
    )
    engine = api["migrator"]
    org_count = api["base_org_count"] + len(OUR_ORGS)
    assert MIGRATOR_URL
    db_env = {"DATABASE_URL_MIGRATOR": MIGRATOR_URL}

    first = _run_cli("--report-id", str(rid_a), env_overrides=db_env)
    assert first.returncode == 0, first.stdout + first.stderr
    last_line = first.stdout.strip().splitlines()[-1]
    assert last_line == f"new match revisions: {org_count}"
    assert _match_count(engine, rid_a) == org_count
    assert _match_count(engine, rid_b) == 0

    second = _run_cli("--report-id", str(rid_a), env_overrides=db_env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert second.stdout.strip().splitlines()[-1] == "new match revisions: 0"
    assert _match_count(engine, rid_a) == org_count
    assert _match_count(engine, rid_b) == 0

    everything = _run_cli(env_overrides=db_env)
    assert everything.returncode == 0, everything.stdout + everything.stderr
    expected_rest = org_count + len(OUR_ORGS) * api["base_report_count"]
    assert everything.stdout.strip().splitlines()[-1] == (
        f"new match revisions: {expected_rest}"
    )
    assert _match_count(engine, rid_b) == org_count
