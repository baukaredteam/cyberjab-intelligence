"""V1-01: manual JSON report import into a feed source -> digest -> LINKED -> feed.

Pure DTO tests need no database. Storage, scope, revision and route tests run
against the disposable test database at head 0050 and skip when the test
database URLs are unset.
"""

from __future__ import annotations

import copy
import inspect
import json
import logging
import os
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.body_limit import MAX_JSON_BODY_BYTES
from app.core.config import AppEnv
from app.core.errors import InternalError
from app.interfaces.analyst_api.feed_routes import router as feed_router
from app.interfaces.analyst_api.report_link_routes import router as link_router
from app.main import create_app
from app.modules.intel import feed_ingestion, report_import, report_link
from app.modules.intelligence.importing import NAMESPACE
from tests.conftest import build_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0050"
BASE = "/api/analyst/v1"

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000001a001")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000001b001")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

SIGMA_RULE = (
    "title: Synthetic SIGMA rule\n"
    "logsource:\n"
    "  product: windows\n"
    "detection:\n"
    "  CommandLine: 'powershell'"
)
SPLUNK_QUERY = (
    'index=main sourcetype=WinEventLog:Security CommandLine="powershell"'
)


def _body(external_id: str = "v101-report-0001") -> dict[str, Any]:
    return {
        "externalId": external_id,
        "publishedAt": "2026-12-20T09:00:00Z",
        "tlp": "AMBER",
        "report": {
            "title": "Synthetic V1-01 advisory",
            "summary": (
                "The loader executed a PowerShell payload via technique "
                "T1059.001 on Windows hosts."
            ),
            "affectedPlatforms": ["windows_sysmon"],
            "applicability": "exhaustive",
            "sectors": ["finance"],
            "geography": ["Singapore"],
            "sigma": [SIGMA_RULE],
            "splunk": [SPLUNK_QUERY],
        },
    }


def _mutation(mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    body = _body()
    mutate(body)
    return body


def _invalid_bodies() -> list[tuple[str, dict[str, Any]]]:
    def set_path(target: str, value: Any) -> Callable[[dict[str, Any]], None]:
        def mutate(body: dict[str, Any]) -> None:
            node: Any = body
            keys = target.split(".")
            for key in keys[:-1]:
                node = node[key]
            node[keys[-1]] = value

        return mutate

    def set_external_id(value: str) -> Callable[[dict[str, Any]], None]:
        return set_path("externalId", value)

    def set_report_platforms(value: list[str]) -> Callable[[dict[str, Any]], None]:
        return set_path("report.affectedPlatforms", value)

    def set_sigma(value: list[str]) -> Callable[[dict[str, Any]], None]:
        return set_path("report.sigma", value)

    def set_splunk(value: list[str]) -> Callable[[dict[str, Any]], None]:
        return set_path("report.splunk", value)

    cases: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
        ("extra-root-key", lambda body: body.__setitem__("extra", 1)),
        (
            "extra-report-key",
            lambda body: body["report"].__setitem__("extra", 1),
        ),
        ("tlp-red", set_path("tlp", "RED")),
        ("tlp-amber-strict", set_path("tlp", "AMBER+STRICT")),
        ("tlp-white", set_path("tlp", "WHITE")),
        ("external-id-296", set_external_id("a" * 296)),
        ("external-id-space", set_external_id("v101 report")),
        ("external-id-invalid-char", set_external_id("v101@report")),
        ("external-id-leading-dash", set_external_id("-v101-report")),
        ("published-at-naive", set_path("publishedAt", "2026-12-20T09:00:00")),
        ("published-at-not-iso", set_path("publishedAt", "20/12/2026 09:00")),
        ("published-at-epoch-number", set_path("publishedAt", 1734685200)),
        ("published-at-epoch-string", set_path("publishedAt", "1766221200")),
        ("published-at-space-separator", set_path("publishedAt", "2026-12-20 09:00:00Z")),
        ("published-at-lowercase-z", set_path("publishedAt", "2026-12-20T09:00:00z")),
        (
            "published-at-offset-no-colon",
            set_path("publishedAt", "2026-12-20T09:00:00+0000"),
        ),
        (
            "published-at-overflow-high",
            set_path("publishedAt", "9999-12-31T23:59:59-05:00"),
        ),
        (
            "published-at-overflow-low",
            set_path("publishedAt", "0001-01-01T00:00:00+05:00"),
        ),
        (
            "published-at-above-upper-bound",
            set_path("publishedAt", "9999-12-31T10:00:00Z"),
        ),
        (
            "published-at-old-upper-bound",
            set_path("publishedAt", "9999-12-31T23:59:59Z"),
        ),
        (
            "published-at-above-upper-fraction",
            set_path("publishedAt", "9999-12-31T09:59:59.999999Z"),
        ),
        (
            "published-at-above-upper-microsecond",
            set_path("publishedAt", "9999-12-31T09:59:59.000001Z"),
        ),
        (
            "published-at-above-upper-offset",
            set_path("publishedAt", "9999-12-31T09:59:59-00:01"),
        ),
        ("published-at-year-1-utc", set_path("publishedAt", "0001-01-01T00:00:00Z")),
        (
            "published-at-before-1970-utc",
            set_path("publishedAt", "1969-12-31T23:59:59Z"),
        ),
        (
            "published-at-before-1970-offset",
            set_path("publishedAt", "1969-12-31T18:59:59-05:00"),
        ),
        (
            "published-at-before-1970-plus-minute",
            set_path("publishedAt", "1970-01-01T00:00:00+00:01"),
        ),
        ("title-empty", set_path("report.title", "")),
        ("title-blank", set_path("report.title", "   ")),
        ("summary-empty", set_path("report.summary", "")),
        ("summary-blank", set_path("report.summary", " \n\t ")),
        ("summary-20001", set_path("report.summary", "x" * 20001)),
        ("affected-platforms-51", set_report_platforms([f"platform-{i}" for i in range(51)])),
        ("affected-platforms-item-101", set_report_platforms(["p" * 101])),
        ("affected-platforms-blank-item", set_report_platforms(["  "])),
        ("applicability-invalid", set_path("report.applicability", "full")),
        (
            "attachments-21",
            lambda body: (
                body["report"].__setitem__("sigma", ["s"] * 20),
                body["report"].__setitem__("splunk", ["p"]),
            ),
        ),
        ("sigma-blank-item", set_sigma([""])),
        ("sigma-whitespace-item", set_sigma(["   "])),
        ("sigma-item-20001", set_sigma(["x" * 20001])),
        (
            "attachments-over-200000",
            set_sigma(["x" * 20000 for _ in range(11)]),
        ),
        ("external-id-nul", set_external_id("v101-\u0000report")),
        ("title-nul", set_path("report.title", "T\u0000T")),
        ("summary-nul", set_path("report.summary", "S\u0000S")),
        ("affected-platforms-nul", set_report_platforms(["a\u0000b"])),
        ("sectors-nul", set_path("report.sectors", ["s\u0000"])),
        ("geography-nul", set_path("report.geography", ["g\u0000"])),
        ("sigma-nul", set_sigma(["s\u0000"])),
        ("splunk-nul", set_splunk(["p\u0000"])),
        ("title-zero-width-only", set_path("report.title", "\u200b")),
        ("summary-zero-width-only", set_path("report.summary", "\u200b\u200c")),
        ("affected-platforms-zero-width-only", set_report_platforms(["\u200b"])),
        ("sectors-zero-width-only", set_path("report.sectors", ["\ufeff"])),
        ("geography-zero-width-only", set_path("report.geography", ["\u200c"])),
        ("sigma-zero-width-only", set_sigma(["\u200b"])),
        ("splunk-zero-width-only", set_splunk(["\u200b"])),
        ("title-combining-only", set_path("report.title", "\u0301")),
        ("title-hangul-filler", set_path("report.title", "\u3164")),
        ("summary-choseong-filler", set_path("report.summary", "\u115f")),
        ("summary-braille-blank", set_path("report.summary", "\u2800")),
        ("affected-platforms-combining-only", set_report_platforms(["\u0301"])),
        ("sectors-hangul-filler", set_path("report.sectors", ["\u3164"])),
        ("geography-choseong-filler", set_path("report.geography", ["\u115f"])),
        ("sigma-braille-blank", set_sigma(["\u2800"])),
        ("splunk-combining-only", set_splunk(["\u0301"])),
    ]
    return [(name, _mutation(mutate_fn)) for name, mutate_fn in cases]


INVALID_BODIES = _invalid_bodies()


def test_report_import_in_defaults_and_bounds() -> None:
    parsed = report_import.ReportImportIn.model_validate(
        {
            "externalId": "a" * 295,
            "publishedAt": "2026-12-20T12:00:00+03:00",
            "report": {"title": "T", "summary": "S"},
        }
    )
    assert parsed.tlp == "UNKNOWN"
    assert parsed.report.applicability == "partial"
    assert parsed.report.affectedPlatforms == []
    assert parsed.report.sectors == []
    assert parsed.report.geography == []
    assert parsed.report.sigma == []
    assert parsed.report.splunk == []
    assert report_import.canonical_utc(parsed.publishedAt) == "2026-12-20T09:00:00Z"

    constrained = report_import.ReportImportIn.model_validate(
        {
            "externalId": "V1.a_b:c+d/e=f-1",
            "publishedAt": "2026-12-20T09:00:00.123456Z",
            "tlp": "CLEAR",
            "report": {
                "title": "T" * 300,
                "summary": "S" * 20000,
                "affectedPlatforms": ["p" * 100] * 50,
                "sectors": ["s" * 100] * 50,
                "geography": ["g" * 100] * 50,
                "sigma": ["q" * 1000] * 10,
                "splunk": ["r" * 1000] * 10,
            },
        }
    )
    assert len(constrained.report.sigma) + len(constrained.report.splunk) == 20
    assert constrained.report.applicability == "partial"
    assert report_import.canonical_utc(constrained.publishedAt) == (
        "2026-12-20T09:00:00.123456Z"
    )


def test_canonical_utc_is_zulu_and_drops_empty_microseconds() -> None:
    utc = UTC
    assert report_import.canonical_utc(
        datetime(2026, 12, 20, 9, 0, 0, tzinfo=utc)
    ) == "2026-12-20T09:00:00Z"
    assert report_import.canonical_utc(
        datetime(2026, 12, 20, 9, 0, 0, 1000, tzinfo=utc)
    ) == "2026-12-20T09:00:00.001000Z"
    shifted = datetime(
        2026, 12, 20, 12, 30, 0, tzinfo=timezone(timedelta(hours=3, minutes=30))
    )
    assert report_import.canonical_utc(shifted) == "2026-12-20T09:00:00Z"


def test_raw_budget_accepts_exactly_64512_bytes_and_rejects_64513() -> None:
    assert report_import.MAX_RAW_BYTES == 65536
    assert report_import.MAX_CANONICAL_RAW_BYTES == 64512

    accepted = _budget_body(report_import.MAX_CANONICAL_RAW_BYTES)
    parsed = report_import.ReportImportIn.model_validate(accepted)
    assert parsed.report.sigma == ["x" * 20000]

    rejected = _budget_body(report_import.MAX_CANONICAL_RAW_BYTES + 1)
    with pytest.raises(ValidationError, match="64512"):
        report_import.ReportImportIn.model_validate(rejected)


def test_raw_budget_counts_canonical_escaped_bytes_for_multibyte_text() -> None:
    under = _body("v101-emoji-under")
    under["report"]["title"] = "Отчёт 😀"
    under["report"]["summary"] = "Кириллица и 😀 " * 300
    assert _canonical_size(under) <= report_import.MAX_CANONICAL_RAW_BYTES
    parsed = report_import.ReportImportIn.model_validate(under)
    assert parsed.report.title == "Отчёт 😀"

    over = _body("v101-emoji-over")
    over["report"]["summary"] = "😀" * 6000
    assert len(over["report"]["summary"]) == 6000
    assert _canonical_size(over) > report_import.MAX_CANONICAL_RAW_BYTES
    with pytest.raises(ValidationError, match="64512"):
        report_import.ReportImportIn.model_validate(over)


@pytest.mark.parametrize(
    ("name", "payload"), INVALID_BODIES, ids=[case[0] for case in INVALID_BODIES]
)
def test_report_import_in_rejects_invalid_payloads(
    name: str, payload: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        report_import.ReportImportIn.model_validate(payload)


def test_report_import_constants_match_the_contract() -> None:
    assert report_import.IMPORT_ROLES == ("ANALYST", "CUSTOMER_STEWARD")
    assert report_import.IMPORTED_ACTION == "FEED_REPORT_IMPORTED"
    assert report_import.SOURCE_KIND_MANUAL == "manual-import"
    assert report_import.ReportImportOut.model_config.get("extra") == "forbid"
    assert report_import.ReportImportIn.model_config.get("extra") == "forbid"
    assert report_import.ReportBodyIn.model_config.get("extra") == "forbid"


def test_fetch_source_delegates_ingestion_to_the_shared_helper() -> None:
    source = inspect.getsource(feed_ingestion.fetch_source)
    assert "ingest_items(" in source
    assert "begin_nested" not in source
    assert "INSERT INTO intel.feed_items" not in source
    assert "feed_content_digest" not in source
    assert "resolve_report_id" not in source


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
    connection: Any, key: str, customer: uuid.UUID, role: str
) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"v101-{key}-{uuid.uuid4().hex[:10]}@test.local"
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
            "VALUES (:id, :role)"
        ),
        {"id": user_id, "role": role},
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
                "WHERE r.source_key LIKE 'feed:v101-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN ("
                "SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v101-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v101-%'"
            )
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
            text(
                "DELETE FROM identity.users "
                "WHERE id = ANY(CAST(:users AS uuid[]))"
            ),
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
                    "(:a, 'V1-01 tenant A', 'finance', ARRAY['Singapore'], "
                    "ARRAY['windows_sysmon'], 'splunk'), "
                    "(:b, 'V1-01 tenant B', 'finance', ARRAY['Singapore'], "
                    "ARRAY['windows_sysmon'], 'splunk')"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
            users["analyst"] = _create_user(connection, "analyst", ORG_A, "ANALYST")
            users["steward"] = _create_user(
                connection, "steward", ORG_A, "CUSTOMER_STEWARD"
            )
            users["reviewer"] = _create_user(
                connection, "reviewer", ORG_A, "REVIEWER"
            )
            users["foreign"] = _create_user(connection, "foreign", ORG_B, "ANALYST")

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


def _headers(api: dict[str, Any], key: str = "analyst") -> dict[str, str]:
    return {"X-Dev-User": api["users"][key][1]}


def _identity(api: dict[str, Any], key: str = "analyst") -> Identity:
    user_id, email = api["users"][key]
    role = "CUSTOMER_STEWARD" if key == "steward" else (
        "REVIEWER" if key == "reviewer" else "ANALYST"
    )
    customer = ORG_B if key == "foreign" else ORG_A
    return Identity(
        user_id=user_id,
        email=email,
        display_name=email,
        roles=(role,),
        customer_ids=(customer,),
    )


def _create_source(
    api: dict[str, Any],
    *,
    enabled: bool = True,
    customer: uuid.UUID = ORG_A,
    key: str = "analyst",
) -> uuid.UUID:
    response = api["client"].post(
        f"{BASE}/customers/{customer}/feed-sources",
        json={
            "url": "https://intel.example.invalid/mcp",
            "authMode": "token_header",
            "authSecretRef": "vault://v101/synthetic/source",
            "toolAllowlist": ["list_reports"],
            "syncSchedule": "*/15 * * * *",
            "enabled": enabled,
            "sourceReliability": "B",
        },
        headers=_headers(api, key),
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


def _import(
    api: dict[str, Any],
    source_id: uuid.UUID,
    body: dict[str, Any],
    *,
    customer: uuid.UUID = ORG_A,
    key: str = "analyst",
) -> Any:
    return api["client"].post(
        f"{BASE}/customers/{customer}/feed-sources/{source_id}/imports",
        json=body,
        headers=_headers(api, key),
    )


@contextmanager
def _tz_client(tz: str) -> Iterator[TestClient]:
    assert RUNTIME_URL
    url = make_url(RUNTIME_URL).update_query_dict(
        {"options": f"-c timezone={tz}"}
    )
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        database_url=url.render_as_string(hide_password=False),
    )
    app = create_app(settings)
    parent = APIRouter(prefix=BASE)
    parent.include_router(feed_router)
    parent.include_router(link_router)
    app.include_router(parent)
    with TestClient(app) as client:
        factory = app.state.session_factory
        assert factory is not None
        with factory() as session:
            assert session.execute(text("SHOW TimeZone")).scalar_one() == tz
            session.rollback()
        yield client


def _raw_from_body(
    body: dict[str, Any], source_id: uuid.UUID
) -> feed_ingestion.FeedItemRaw:
    report = body["report"]
    payload: dict[str, object] = {
        "title": report["title"],
        "summary": report["summary"],
        "affected_platforms": list(report.get("affectedPlatforms", [])),
        "applicability": report.get("applicability", "partial"),
        "sectors": list(report.get("sectors", [])),
        "geography": list(report.get("geography", [])),
    }
    if report.get("sigma"):
        payload["sigma"] = list(report["sigma"])
    if report.get("splunk"):
        payload["splunk"] = list(report["splunk"])
    return feed_ingestion.FeedItemRaw(
        external_id=body["externalId"],
        source_id=str(source_id),
        published_at=report_import.canonical_utc(
            datetime.fromisoformat(body["publishedAt"].replace("Z", "+00:00"))
        ),
        payload=payload,
        tlp=body.get("tlp", "UNKNOWN"),
    )


def _canonical_size(body: dict[str, Any]) -> int:
    report = body["report"]
    payload: dict[str, object] = {
        "title": report["title"],
        "summary": report["summary"],
        "affected_platforms": list(report.get("affectedPlatforms", [])),
        "applicability": report.get("applicability", "partial"),
        "sectors": list(report.get("sectors", [])),
        "geography": list(report.get("geography", [])),
    }
    if report.get("sigma"):
        payload["sigma"] = list(report["sigma"])
    if report.get("splunk"):
        payload["splunk"] = list(report["splunk"])
    return len(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
    )


def _budget_body(target_bytes: int, external_id: str = "v101-budget-0001") -> dict[str, Any]:
    body = _body(external_id)
    report = body["report"]
    report["title"] = "T" * 300
    report["summary"] = "S" * 20000
    report["affectedPlatforms"] = ["p" * 100] * 50
    report["sectors"] = ["s" * 100] * 50
    report["geography"] = ["g" * 100] * 50
    report["sigma"] = ["x" * 20000]
    report["splunk"] = ["y"]
    extra = target_bytes - _canonical_size(body)
    assert 0 <= extra <= 19999, extra
    report["splunk"] = ["y" * (1 + extra)]
    assert _canonical_size(body) == target_bytes
    return body


def _scalar(engine: Engine, statement: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(statement), params).scalar_one()


def _rows(engine: Engine, statement: str, **params: Any) -> list[tuple[Any, ...]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(statement), params).all()]


def _counts(engine: Engine) -> dict[str, int]:
    params = {"a": ORG_A, "b": ORG_B}
    return {
        "feed_items": int(
            _scalar(
                engine,
                "SELECT count(*) FROM intel.feed_items WHERE customer_id IN (:a, :b)",
                **params,
            )
        ),
        "events": int(
            _scalar(
                engine,
                "SELECT count(*) FROM intel.feed_report_link_events "
                "WHERE customer_id IN (:a, :b)",
                **params,
            )
        ),
        "audits": int(
            _scalar(
                engine,
                "SELECT count(*) FROM governance.audit_events "
                "WHERE customer_id IN (:a, :b) "
                "AND action = 'FEED_REPORT_IMPORTED'",
                **params,
            )
        ),
        "reports": int(
            _scalar(
                engine,
                "SELECT count(*) FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v101-%'",
            )
        ),
        "revisions": int(
            _scalar(
                engine,
                "SELECT count(*) FROM intelligence.report_revisions rr "
                "JOIN intelligence.reports r ON r.id = rr.report_id "
                "WHERE r.source_key LIKE 'feed:v101-%'",
            )
        ),
        "source_refs": int(
            _scalar(
                engine,
                "SELECT count(*) FROM intelligence.source_refs "
                "WHERE source_key LIKE 'feed:v101-%'",
            )
        ),
        "feed_sources": int(
            _scalar(
                engine,
                "SELECT count(*) FROM intel.feed_sources "
                "WHERE customer_id IN (:a, :b)",
                **params,
            )
        ),
        "mcp_sources": int(
            _scalar(
                engine,
                "SELECT count(*) FROM intel.mcp_sources "
                "WHERE customer_id IN (:a, :b)",
                **params,
            )
        ),
    }


def _zero_content(counts: dict[str, int]) -> None:
    for key in (
        "feed_items",
        "events",
        "audits",
        "reports",
        "revisions",
        "source_refs",
    ):
        assert counts[key] == 0, key


def _audit_payload(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        return dict(json.loads(raw))
    return dict(raw)


@db
def test_migration_head_stays_0048(api: dict[str, Any]) -> None:
    assert _version(api["migrator"]) == HEAD_REVISION


@db
def test_import_creates_linked_item_revision_and_audit(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    body = _body("v101-report-0001")
    response = _import(api, source_id, body)
    assert response.status_code == 201, response.text
    out = response.json()

    expected_report = report_link.report_id_for("v101-report-0001")
    assert expected_report == uuid.uuid5(NAMESPACE, "report:feed:v101-report-0001")
    expected_digest = feed_ingestion.feed_content_digest(
        _raw_from_body(body, source_id)
    )
    assert len(expected_digest) == 64

    assert out["created"] is True
    assert out["status"] == "LINKED"
    assert out["customerId"] == str(ORG_A)
    assert out["sourceId"] == str(source_id)
    assert out["externalId"] == "v101-report-0001"
    assert out["contentDigest"] == expected_digest
    assert out["tlp"] == "AMBER"
    assert out["publishedAt"] == "2026-12-20T09:00:00Z"
    assert out["reportId"] == str(expected_report)
    report_revision_id = uuid.UUID(out["reportRevisionId"])
    assert out["revisionNo"] == 1
    feed_item_id = uuid.UUID(out["feedItemId"])

    items = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items", headers=_headers(api)
    )
    assert items.status_code == 200, items.text
    visible = [item for item in items.json() if item["id"] == str(feed_item_id)]
    assert len(visible) == 1
    item = visible[0]
    assert item["externalId"] == out["externalId"]
    assert item["contentDigest"] == out["contentDigest"]
    assert item["reportId"] == out["reportId"]
    assert item["tlp"] == out["tlp"]
    assert item["title"] == body["report"]["title"]

    link = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items/{feed_item_id}/report-link",
        headers=_headers(api),
    )
    assert link.status_code == 200, link.text
    link_body = link.json()
    assert link_body["reportId"] == out["reportId"]
    assert link_body["feedDigest"] == expected_digest
    assert link_body["reportDigest"] == expected_digest
    assert link_body["version"] == 1

    events = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-report-link-events", headers=_headers(api)
    )
    assert events.status_code == 200, events.text
    linked = [
        event
        for event in events.json()
        if event["status"] == "LINKED" and event["reportId"] == out["reportId"]
    ]
    assert len(linked) == 1
    assert linked[0]["feedItemDigest"] == expected_digest
    assert linked[0]["reportDigest"] == expected_digest

    migrator = api["migrator"]
    feed_id = _scalar(
        migrator,
        "SELECT id FROM intel.feed_sources "
        "WHERE mcp_source_id = :source AND customer_id = :customer",
        source=source_id,
        customer=ORG_A,
    )
    item_rows = _rows(
        migrator,
        "SELECT id, source_id, report_id, content_digest, raw, tlp, external_id "
        "FROM intel.feed_items WHERE customer_id = :customer",
        customer=ORG_A,
    )
    assert len(item_rows) == 1
    row_id, row_source, row_report, row_digest, raw, tlp, external_id = item_rows[0]
    assert row_id == feed_item_id
    assert row_source == feed_id
    assert row_report == expected_report
    assert row_digest == expected_digest
    assert tlp == "AMBER"
    assert external_id == "v101-report-0001"
    if isinstance(raw, str):
        raw = json.loads(raw)
    assert raw == {
        "title": body["report"]["title"],
        "summary": body["report"]["summary"],
        "affected_platforms": ["windows_sysmon"],
        "applicability": "exhaustive",
        "sectors": ["finance"],
        "geography": ["Singapore"],
        "sigma": [SIGMA_RULE],
        "splunk": [SPLUNK_QUERY],
    }

    revisions = _rows(
        migrator,
        "SELECT id, revision_no, content_digest, title, summary "
        "FROM intelligence.report_revisions WHERE report_id = :report",
        report=expected_report,
    )
    assert revisions == [
        (
            report_revision_id,
            1,
            expected_digest,
            body["report"]["title"],
            body["report"]["summary"],
        )
    ]

    refs = _rows(
        migrator,
        "SELECT source_kind, source_key, report_revision_id "
        "FROM intelligence.source_refs WHERE report_revision_id = :revision",
        revision=report_revision_id,
    )
    assert refs == [("manual-import", "feed:v101-report-0001", report_revision_id)]

    event_rows = _rows(
        migrator,
        "SELECT status, report_id, report_digest "
        "FROM intel.feed_report_link_events WHERE customer_id = :customer",
        customer=ORG_A,
    )
    assert event_rows == [("LINKED", expected_report, expected_digest)]

    audits = _rows(
        migrator,
        "SELECT actor_id, object_type, object_id, payload "
        "FROM governance.audit_events WHERE customer_id = :customer "
        "AND action = 'FEED_REPORT_IMPORTED'",
        customer=ORG_A,
    )
    assert len(audits) == 1
    actor_id, object_type, object_id, raw_payload = audits[0]
    payload = _audit_payload(raw_payload)
    assert actor_id == api["users"]["analyst"][0]
    assert object_type == "feed_source"
    assert object_id == feed_id
    assert payload == {
        "feedItemId": out["feedItemId"],
        "reportId": out["reportId"],
        "reportRevisionId": out["reportRevisionId"],
        "externalId": "v101-report-0001",
        "contentDigest": expected_digest,
    }
    serialized = json.dumps(payload)
    assert body["report"]["title"] not in serialized
    assert "PowerShell" not in serialized


@db
def test_repeat_identical_request_is_200_without_new_rows(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    body = _body("v101-report-0001")
    first = _import(api, source_id, body)
    assert first.status_code == 201, first.text
    before = _counts(api["migrator"])

    second = _import(api, source_id, body)
    assert second.status_code == 200, second.text
    out_first = first.json()
    out_second = second.json()
    assert out_second["created"] is False
    for key in (
        "feedItemId",
        "reportId",
        "reportRevisionId",
        "revisionNo",
        "contentDigest",
        "externalId",
        "sourceId",
        "customerId",
        "tlp",
        "publishedAt",
        "status",
    ):
        assert out_second[key] == out_first[key], key
    assert _counts(api["migrator"]) == before


@db
def test_changed_summary_appends_revision_and_keeps_old_rows(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    first_body = _body("v101-report-0007")
    first = _import(api, source_id, first_body)
    assert first.status_code == 201, first.text
    first_out = first.json()
    migrator = api["migrator"]
    feed_id = _scalar(
        migrator,
        "SELECT id FROM intel.feed_sources WHERE mcp_source_id = :source",
        source=source_id,
    )
    old_item = _rows(
        migrator,
        "SELECT id, source_id, external_id, content_digest, raw, tlp, "
        "published_at, report_id FROM intel.feed_items WHERE id = :id",
        id=uuid.UUID(first_out["feedItemId"]),
    )
    old_revision = _rows(
        migrator,
        "SELECT id, report_id, revision_no, title, summary, affected_platforms, "
        "applicability, sectors, geography, content_digest "
        "FROM intelligence.report_revisions WHERE id = :id",
        id=uuid.UUID(first_out["reportRevisionId"]),
    )
    old_ref = _rows(
        migrator,
        "SELECT id, report_revision_id, source_kind, source_key "
        "FROM intelligence.source_refs WHERE report_revision_id = :id",
        id=uuid.UUID(first_out["reportRevisionId"]),
    )

    second_body = copy.deepcopy(first_body)
    second_body["report"]["summary"] = (
        "A changed synthetic summary: C2 activity observed via technique T1071.001."
    )
    second = _import(api, source_id, second_body)
    assert second.status_code == 201, second.text
    second_out = second.json()
    assert second_out["created"] is True
    assert second_out["reportId"] == first_out["reportId"]
    assert second_out["revisionNo"] == 2
    assert second_out["feedItemId"] != first_out["feedItemId"]
    assert second_out["reportRevisionId"] != first_out["reportRevisionId"]
    assert second_out["contentDigest"] != first_out["contentDigest"]

    assert _rows(
        migrator,
        "SELECT id, source_id, external_id, content_digest, raw, tlp, "
        "published_at, report_id FROM intel.feed_items WHERE id = :id",
        id=uuid.UUID(first_out["feedItemId"]),
    ) == old_item
    assert _rows(
        migrator,
        "SELECT id, report_id, revision_no, title, summary, affected_platforms, "
        "applicability, sectors, geography, content_digest "
        "FROM intelligence.report_revisions WHERE id = :id",
        id=uuid.UUID(first_out["reportRevisionId"]),
    ) == old_revision
    assert _rows(
        migrator,
        "SELECT id, report_revision_id, source_kind, source_key "
        "FROM intelligence.source_refs WHERE report_revision_id = :id",
        id=uuid.UUID(first_out["reportRevisionId"]),
    ) == old_ref

    report = uuid.UUID(first_out["reportId"])
    revisions = _rows(
        migrator,
        "SELECT revision_no, id, content_digest FROM intelligence.report_revisions "
        "WHERE report_id = :report ORDER BY revision_no",
        report=report,
    )
    assert [(row[0], row[1], row[2]) for row in revisions] == [
        (1, uuid.UUID(first_out["reportRevisionId"]), first_out["contentDigest"]),
        (2, uuid.UUID(second_out["reportRevisionId"]), second_out["contentDigest"]),
    ]
    events = _rows(
        migrator,
        "SELECT report_digest FROM intel.feed_report_link_events "
        "WHERE customer_id = :customer",
        customer=ORG_A,
    )
    assert sorted(row[0] for row in events) == sorted(
        [first_out["contentDigest"], second_out["contentDigest"]]
    )
    counts = _counts(migrator)
    assert counts["feed_items"] == 2
    assert counts["revisions"] == 2
    assert counts["source_refs"] == 2
    assert counts["events"] == 2
    assert counts["audits"] == 2
    assert counts["reports"] == 1
    assert feed_id is not None

    repeat_second = _import(api, source_id, second_body)
    assert repeat_second.status_code == 200, repeat_second.text
    assert repeat_second.json()["created"] is False
    assert repeat_second.json()["feedItemId"] == second_out["feedItemId"]
    assert repeat_second.json()["reportRevisionId"] == second_out["reportRevisionId"]
    assert repeat_second.json()["revisionNo"] == 2
    assert _counts(migrator) == counts

    # Repeating revision 1 after revision 2 still answers with revision 1.
    repeat_first = _import(api, source_id, first_body)
    assert repeat_first.status_code == 200, repeat_first.text
    assert repeat_first.json()["created"] is False
    assert repeat_first.json()["feedItemId"] == first_out["feedItemId"]
    assert repeat_first.json()["reportRevisionId"] == first_out["reportRevisionId"]
    assert repeat_first.json()["revisionNo"] == 1
    assert _counts(migrator) == counts


@db
def test_same_body_under_another_external_id_is_a_new_report(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    first = _import(api, source_id, _body("v101-report-0008"))
    second = _import(api, source_id, _body("v101-report-0009"))
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_out = first.json()
    second_out = second.json()
    assert first_out["reportId"] != second_out["reportId"]
    assert first_out["reportId"] == str(report_link.report_id_for("v101-report-0008"))
    assert second_out["reportId"] == str(report_link.report_id_for("v101-report-0009"))
    assert first_out["revisionNo"] == 1
    assert second_out["revisionNo"] == 1
    assert first_out["feedItemId"] != second_out["feedItemId"]
    assert first_out["contentDigest"] != second_out["contentDigest"]
    counts = _counts(api["migrator"])
    assert counts["reports"] == 2
    assert counts["revisions"] == 2
    assert counts["source_refs"] == 2
    assert counts["feed_items"] == 2
    assert counts["audits"] == 2


@db
def test_published_at_is_canonicalized_to_utc_for_digest(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    shifted = _body("v101-report-0002")
    shifted["publishedAt"] = "2026-12-20T12:00:00+03:00"
    first = _import(api, source_id, shifted)
    assert first.status_code == 201, first.text
    assert first.json()["publishedAt"] == "2026-12-20T09:00:00Z"

    utc = _body("v101-report-0002")
    second = _import(api, source_id, utc)
    assert second.status_code == 200, second.text
    assert second.json()["created"] is False
    assert second.json()["contentDigest"] == first.json()["contentDigest"]
    assert _counts(api["migrator"])["feed_items"] == 1


@db
def test_empty_attachment_lists_are_omitted_from_the_digest(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    minimal = _body("v101-report-0003")
    del minimal["report"]["sigma"]
    del minimal["report"]["splunk"]
    explicit_empty = copy.deepcopy(minimal)
    explicit_empty["report"]["sigma"] = []
    explicit_empty["report"]["splunk"] = []
    explicit_empty["tlp"] = "UNKNOWN"
    minimal["tlp"] = "UNKNOWN"

    first = _import(api, source_id, minimal)
    assert first.status_code == 201, first.text
    second = _import(api, source_id, explicit_empty)
    assert second.status_code == 200, second.text
    assert second.json()["created"] is False
    assert second.json()["contentDigest"] == first.json()["contentDigest"]
    raw = _scalar(
        api["migrator"],
        "SELECT raw FROM intel.feed_items WHERE id = :id",
        id=uuid.UUID(first.json()["feedItemId"]),
    )
    if isinstance(raw, str):
        raw = json.loads(raw)
    assert "sigma" not in raw
    assert "splunk" not in raw
    assert raw["applicability"] == "exhaustive"
    assert raw["title"] == minimal["report"]["title"]


@db
def test_foreign_customer_is_404(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    response = _import(api, source_id, _body(), key="foreign")
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "NOT_FOUND"
    _zero_content(_counts(api["migrator"]))


@db
def test_foreign_and_unknown_sources_are_404(api: dict[str, Any]) -> None:
    own_source = _create_source(api)
    foreign_source = _create_source(api, customer=ORG_B, key="foreign")

    foreign = _import(api, foreign_source, _body())
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["code"] == "NOT_FOUND"

    unknown = _import(api, uuid.uuid4(), _body())
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["code"] == "NOT_FOUND"

    with api["migrator"].begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intel.mcp_sources ("
                "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, status"
                ") VALUES (:id, :customer, :scope, "
                "'https://intel.example.invalid/mcp-orphan', "
                "'token_header', 'vault://v101/synthetic/orphan', "
                "ARRAY['list_reports'], '*/15 * * * *', true, 'B', 'ACTIVE')"
            ),
            {
                "id": uuid.uuid4(),
                "customer": ORG_A,
                "scope": f"customer:{ORG_A}",
            },
        )
    channel_missing = _import(api, uuid.uuid4(), _body())
    assert channel_missing.status_code == 404, channel_missing.text
    assert channel_missing.json()["code"] == "NOT_FOUND"

    ok = _import(api, own_source, _body())
    assert ok.status_code == 201, ok.text
    counts = _counts(api["migrator"])
    assert counts["feed_items"] == 1
    assert counts["feed_sources"] == 2
    assert counts["mcp_sources"] == 3


@db
def test_role_gate_allows_analyst_and_steward_and_refuses_reviewer(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    before = _counts(api["migrator"])

    refused = _import(api, source_id, _body(), key="reviewer")
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "FORBIDDEN"
    assert _counts(api["migrator"]) == before

    steward = _import(api, source_id, _body("v101-report-0004"), key="steward")
    assert steward.status_code == 201, steward.text
    assert steward.json()["created"] is True

    analyst = _import(api, source_id, _body("v101-report-0005"), key="analyst")
    assert analyst.status_code == 201, analyst.text
    assert analyst.json()["created"] is True


@db
def test_disabled_source_imports(api: dict[str, Any]) -> None:
    source_id = _create_source(api, enabled=False)
    response = _import(api, source_id, _body("v101-report-0006"))
    assert response.status_code == 201, response.text
    assert response.json()["created"] is True
    assert response.json()["status"] == "LINKED"


@db
@pytest.mark.parametrize(
    ("name", "payload"), INVALID_BODIES, ids=[case[0] for case in INVALID_BODIES]
)
def test_invalid_payload_is_422_and_writes_nothing(
    api: dict[str, Any], name: str, payload: dict[str, Any]
) -> None:
    source_id = _create_source(api)
    before = _counts(api["migrator"])
    response = _import(api, source_id, payload)
    assert response.status_code == 422, f"{name}: {response.text}"
    assert response.json()["code"] == "VALIDATION", name
    assert _counts(api["migrator"]) == before
    _zero_content(before)


@db
def test_body_over_the_middleware_limit_is_422_and_writes_nothing(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    before = _counts(api["migrator"])
    oversized = b'{"externalId":"v101-' + b"a" * MAX_JSON_BODY_BYTES + b'"}'
    response = api["client"].post(
        f"{BASE}/customers/{ORG_A}/feed-sources/{source_id}/imports",
        headers={**_headers(api), "Content-Type": "application/json"},
        content=oversized,
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION"
    assert response.json()["message"] == "Request body is too large"
    assert response.json()["correlation_id"]
    assert response.headers["X-Request-ID"] == response.json()["correlation_id"]
    assert _counts(api["migrator"]) == before
    _zero_content(before)


@db
def test_direct_service_call_accepts_an_identity_and_returns_created_flag(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    parsed = report_import.ReportImportIn.model_validate(_body("v101-report-0010"))
    identity = _identity(api, "analyst")
    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        out, created = report_import.import_report(
            session,
            identity,
            customer_id=ORG_A,
            source_id=source_id,
            body=parsed,
        )
        session.commit()
    assert created is True
    assert out.created is True
    assert out.status == "LINKED"
    assert out.revisionNo == 1

    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        again, created_again = report_import.import_report(
            session,
            identity,
            customer_id=ORG_A,
            source_id=source_id,
            body=parsed,
        )
        session.commit()
    assert created_again is False
    assert again.created is False
    assert again.feedItemId == out.feedItemId
    assert again.reportRevisionId == out.reportRevisionId


@db
def test_raw_budget_boundary_is_persisted_and_above_is_422(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    migrator = api["migrator"]
    accepted_body = _budget_body(
        report_import.MAX_CANONICAL_RAW_BYTES, "v101-budget-ok"
    )
    response = _import(api, source_id, accepted_body)
    assert response.status_code == 201, response.text
    out = response.json()
    assert out["created"] is True
    assert out["contentDigest"] == feed_ingestion.feed_content_digest(
        _raw_from_body(accepted_body, source_id)
    )
    rows = _rows(
        migrator,
        "SELECT pg_column_size(raw), pg_column_size(raw::text::jsonb), raw "
        "FROM intel.feed_items WHERE id = :id",
        id=uuid.UUID(out["feedItemId"]),
    )
    assert len(rows) == 1
    stored_size, jsonb_size, raw = rows[0]
    assert int(stored_size) <= report_import.MAX_RAW_BYTES
    assert 60000 < int(jsonb_size) <= report_import.MAX_RAW_BYTES
    if isinstance(raw, str):
        raw = json.loads(raw)
    assert raw["title"] == "T" * 300
    assert raw["summary"] == "S" * 20000
    assert raw["sigma"] == ["x" * 20000]
    assert raw["splunk"] == ["y" * 8632]
    counts = _counts(migrator)
    assert counts["feed_items"] == 1
    assert counts["revisions"] == 1
    assert counts["source_refs"] == 1
    assert counts["events"] == 1
    assert counts["audits"] == 1

    over_body = _budget_body(
        report_import.MAX_CANONICAL_RAW_BYTES + 1, "v101-budget-over"
    )
    over = _import(api, source_id, over_body)
    assert over.status_code == 422, over.text
    assert over.json()["code"] == "VALIDATION"
    assert _counts(migrator) == counts
    assert (
        _scalar(
            migrator,
            "SELECT count(*) FROM intelligence.reports "
            "WHERE source_key = 'feed:v101-budget-over'",
        )
        == 0
    )


@db
def test_multibyte_and_many_key_payloads_respect_the_raw_budget(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    migrator = api["migrator"]

    over = _body("v101-emoji-over")
    over["report"]["summary"] = "😀" * 6000
    rejected = _import(api, source_id, over)
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["code"] == "VALIDATION"
    _zero_content(_counts(migrator))

    under = _body("v101-emoji-ok")
    under["report"]["title"] = "Отчёт 😀"
    under["report"]["summary"] = "Кириллица и 😀 " * 300
    accepted = _import(api, source_id, under)
    assert accepted.status_code == 201, accepted.text
    out = accepted.json()
    rows = _rows(
        migrator,
        "SELECT pg_column_size(raw::text::jsonb), raw "
        "FROM intel.feed_items WHERE id = :id",
        id=uuid.UUID(out["feedItemId"]),
    )
    assert len(rows) == 1
    size, raw = rows[0]
    assert 0 < int(size) <= report_import.MAX_RAW_BYTES
    if isinstance(raw, str):
        raw = json.loads(raw)
    assert raw["title"] == "Отчёт 😀"
    assert raw["summary"] == "Кириллица и 😀 " * 300
    assert out["contentDigest"] == feed_ingestion.feed_content_digest(
        _raw_from_body(under, source_id)
    )

    many = _body("v101-many-keys-ok")
    many["report"] = {
        "title": "T",
        "summary": "S",
        "affectedPlatforms": ["😀"] * 50,
        "applicability": "exhaustive",
        "sectors": ["ж"] * 50,
        "geography": ["g"] * 50,
        "sigma": ["a"] * 10,
        "splunk": ["b"] * 10,
    }
    many_response = _import(api, source_id, many)
    assert many_response.status_code == 201, many_response.text
    many_rows = _rows(
        migrator,
        "SELECT pg_column_size(raw::text::jsonb), raw "
        "FROM intel.feed_items WHERE id = :id",
        id=uuid.UUID(many_response.json()["feedItemId"]),
    )
    assert len(many_rows) == 1
    many_size, many_raw = many_rows[0]
    assert 0 < int(many_size) <= report_import.MAX_RAW_BYTES
    if isinstance(many_raw, str):
        many_raw = json.loads(many_raw)
    assert set(many_raw) == {
        "title",
        "summary",
        "affected_platforms",
        "applicability",
        "sectors",
        "geography",
        "sigma",
        "splunk",
    }
    assert many_raw["affected_platforms"] == ["😀"] * 50
    assert many_raw["sectors"] == ["ж"] * 50


@db
def test_db_error_on_import_returns_safe_500_without_report_body_in_logs(
    api: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source_id = _create_source(api)
    body = _body("v101-log-safety-0001")
    title_sentinel = "SENTINEL-TITLE-4f1c"
    summary_sentinel = "SENTINEL-SUMMARY-9b2e"
    body["report"]["title"] = title_sentinel
    body["report"]["summary"] = summary_sentinel
    real_ingest = feed_ingestion.ingest_items

    def overflowing_ingest(
        session: Session,
        identity: Identity,
        *,
        customer_id: uuid.UUID,
        feed_id: uuid.UUID,
        items: Sequence[feed_ingestion.FeedItemRaw],
        source_kind: str = report_link.SOURCE_KIND,
    ) -> feed_ingestion.IngestOutcome:
        raw = items[0]
        payload = dict(raw.payload)
        payload["summary"] = summary_sentinel + "z" * 70000
        oversized = feed_ingestion.FeedItemRaw(
            external_id=raw.external_id,
            source_id=raw.source_id,
            published_at=raw.published_at,
            payload=payload,
            tlp=raw.tlp,
        )
        return real_ingest(
            session,
            identity,
            customer_id=customer_id,
            feed_id=feed_id,
            items=(oversized,),
            source_kind=source_kind,
        )

    monkeypatch.setattr(feed_ingestion, "ingest_items", overflowing_ingest)
    before = _counts(api["migrator"])
    with caplog.at_level(logging.DEBUG):
        response = _import(api, source_id, body)
    assert response.status_code == 500, response.text
    envelope = response.json()
    assert envelope["code"] == "INTERNAL"
    assert envelope["message"] == "Internal server error"
    assert envelope["correlation_id"]
    assert response.headers["X-Request-ID"] == envelope["correlation_id"]
    assert "report import db failure:" in caplog.text
    assert "23514" in caplog.text
    for logged in (caplog.text, response.text):
        assert title_sentinel not in logged
        assert summary_sentinel not in logged
        assert "zzzzzzzz" not in logged
        assert "ck_intel_item_raw_size" not in logged
    assert "INSERT INTO intel.feed_items" not in caplog.text
    assert _counts(api["migrator"]) == before
    _zero_content(before)


@db
def test_direct_service_check_violation_rolls_back_without_logging_body(
    api: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    source_id = _create_source(api)
    title_sentinel = "SENTINEL-DIRECT-TITLE-7d3a"
    summary_sentinel = "SENTINEL-DIRECT-SUMMARY-2e6b"
    report = report_import.ReportBodyIn.model_construct(
        title=title_sentinel,
        summary=summary_sentinel + "q" * 70000,
        affectedPlatforms=[],
        applicability="partial",
        sectors=[],
        geography=[],
        sigma=[],
        splunk=[],
    )
    body = report_import.ReportImportIn.model_construct(
        externalId="v101-direct-overflow",
        publishedAt=datetime(2026, 12, 20, 9, tzinfo=UTC),
        tlp="UNKNOWN",
        report=report,
    )
    identity = _identity(api, "analyst")
    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        with caplog.at_level(logging.DEBUG), pytest.raises(InternalError):
            report_import.import_report(
                session,
                identity,
                customer_id=ORG_A,
                source_id=source_id,
                body=body,
            )
        assert session.execute(text("SELECT 1")).scalar_one() == 1
        session.commit()
    assert "report import db failure:" in caplog.text
    assert "23514" in caplog.text
    assert title_sentinel not in caplog.text
    assert summary_sentinel not in caplog.text
    assert "ck_intel_item_raw_size" not in caplog.text
    _zero_content(_counts(api["migrator"]))


@db
def test_commit_error_returns_safe_500_logged_without_report_body(
    api: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source_id = _create_source(api)
    body = _body("v101-commit-failure-0001")
    title_sentinel = "SENTINEL-COMMIT-TITLE-1a2b"
    summary_sentinel = "SENTINEL-COMMIT-SUMMARY-3c4d"
    body["report"]["title"] = title_sentinel
    body["report"]["summary"] = summary_sentinel
    before = _counts(api["migrator"])
    original_commit = Session.commit

    def failing_commit(self: Session) -> None:
        raise IntegrityError(
            "COMMIT-SQL-SENTINEL",
            {
                "raw": json.dumps(
                    {"title": title_sentinel, "summary": summary_sentinel}
                )
            },
            Exception("commit failure"),
        )

    monkeypatch.setattr(Session, "commit", failing_commit)
    with caplog.at_level(logging.DEBUG):
        response = _import(api, source_id, body)
    monkeypatch.setattr(Session, "commit", original_commit)
    assert response.status_code == 500, response.text
    envelope = response.json()
    assert envelope["code"] == "INTERNAL"
    assert envelope["message"] == "Internal server error"
    assert envelope["correlation_id"]
    assert response.headers["X-Request-ID"] == envelope["correlation_id"]
    assert "report import db failure:" in caplog.text
    assert "IntegrityError" in caplog.text
    for logged in (caplog.text, response.text):
        assert title_sentinel not in logged
        assert summary_sentinel not in logged
        assert "COMMIT-SQL-SENTINEL" not in logged
    assert _counts(api["migrator"]) == before
    _zero_content(before)


@db
def test_utc_upper_bound_control_is_accepted(api: dict[str, Any]) -> None:
    source_id = _create_source(api)
    body = _body("v101-year-9999")
    body["publishedAt"] = "9999-12-31T09:59:59Z"
    response = _import(api, source_id, body)
    assert response.status_code == 201, response.text
    out = response.json()
    assert out["created"] is True
    assert out["publishedAt"] == "9999-12-31T09:59:59Z"
    assert _counts(api["migrator"])["feed_items"] == 1

    items_response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items", headers=_headers(api)
    )
    assert items_response.status_code == 200, items_response.text
    assert any(
        row["externalId"] == "v101-year-9999" for row in items_response.json()
    )

    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        session.execute(text("SET LOCAL TIME ZONE 'America/Los_Angeles'"))
        items = feed_ingestion.list_items(
            session, _identity(api, "analyst"), customer_id=ORG_A
        )
        session.rollback()
    listed = [item for item in items if item.externalId == "v101-year-9999"]
    assert len(listed) == 1
    assert listed[0].publishedAt is not None
    assert listed[0].publishedAt.year == 9999


@db
@pytest.mark.parametrize(
    "tz", ["Asia/Tokyo", "Pacific/Kiritimati", "Europe/Moscow"]
)
def test_upper_bound_is_safe_under_positive_session_timezones(
    api: dict[str, Any], tz: str
) -> None:
    source_id = _create_source(api)
    key = tz.replace("/", "-").lower()
    headers = _headers(api, "analyst")
    imports_path = (
        f"{BASE}/customers/{ORG_A}/feed-sources/{source_id}/imports"
    )
    items_path = f"{BASE}/customers/{ORG_A}/feed-items"
    accepted = (
        (f"v101-tz-{key}-max", "9999-12-31T09:59:59Z"),
        (f"v101-tz-{key}-offset", "9999-12-31T23:59:59+14:00"),
        (f"v101-tz-{key}-1970", "1970-01-01T00:00:00Z"),
    )
    with _tz_client(tz) as client:
        for external_id, published_at in accepted:
            body = _body(external_id)
            body["publishedAt"] = published_at
            response = client.post(imports_path, json=body, headers=headers)
            assert response.status_code == 201, (tz, published_at, response.text)
            assert response.json()["created"] is True

        items_response = client.get(items_path, headers=headers)
        assert items_response.status_code == 200, (tz, items_response.text)
        by_external = {
            row["externalId"]: row for row in items_response.json()
        }
        expected_instants = {
            f"v101-tz-{key}-max": datetime(
                9999, 12, 31, 9, 59, 59, tzinfo=UTC
            ),
            f"v101-tz-{key}-offset": datetime(
                9999, 12, 31, 9, 59, 59, tzinfo=UTC
            ),
            f"v101-tz-{key}-1970": datetime(1970, 1, 1, tzinfo=UTC),
        }
        for external_id, expected in expected_instants.items():
            assert external_id in by_external, (tz, external_id)
            raw_published = by_external[external_id]["publishedAt"]
            parsed = datetime.fromisoformat(raw_published)
            assert parsed.tzinfo is not None
            assert parsed.astimezone(UTC) == expected

        before = _counts(api["migrator"])
        for index, published_at in enumerate(
            (
                "9999-12-31T10:00:00Z",
                "9999-12-31T23:59:59Z",
                "9999-12-31T09:59:59.999999Z",
                "9999-12-31T09:59:59.000001Z",
            )
        ):
            body = _body(f"v101-tz-{key}-rej-{index}")
            body["publishedAt"] = published_at
            rejected = client.post(imports_path, json=body, headers=headers)
            assert rejected.status_code == 422, (tz, published_at, rejected.text)
            assert rejected.json()["code"] == "VALIDATION"
        assert _counts(api["migrator"]) == before


@db
def test_published_at_lower_bound_1970_is_accepted_and_listable(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    body = _body("v101-year-1970")
    body["publishedAt"] = "1970-01-01T00:00:00Z"
    response = _import(api, source_id, body)
    assert response.status_code == 201, response.text
    out = response.json()
    assert out["created"] is True
    assert out["publishedAt"] == "1970-01-01T00:00:00Z"

    same_instant = _body("v101-year-1970")
    same_instant["publishedAt"] = "1970-01-01T05:00:00+05:00"
    duplicate = _import(api, source_id, same_instant)
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["created"] is False
    assert duplicate.json()["contentDigest"] == out["contentDigest"]
    assert duplicate.json()["reportRevisionId"] == out["reportRevisionId"]

    items_response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/feed-items", headers=_headers(api)
    )
    assert items_response.status_code == 200, items_response.text
    visible = [
        row
        for row in items_response.json()
        if row["externalId"] == "v101-year-1970"
    ]
    assert len(visible) == 1
    assert visible[0]["reportId"] == out["reportId"]
    assert visible[0]["contentDigest"] == out["contentDigest"]

    with Session(api["runtime"]) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(ORG_A)},
        )
        session.execute(text("SET LOCAL TIME ZONE 'America/Los_Angeles'"))
        items = feed_ingestion.list_items(
            session, _identity(api, "analyst"), customer_id=ORG_A
        )
        session.rollback()
    listed = [item for item in items if item.externalId == "v101-year-1970"]
    assert len(listed) == 1
    assert listed[0].publishedAt is not None
    assert listed[0].publishedAt.year == 1969
    assert listed[0].publishedAt.utcoffset() is not None


@db
def test_visible_text_with_zero_width_adjacent_is_accepted(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    body = _body("v101-visible-zero-width")
    body["report"]["title"] = "Отчёт\u200b"
    body["report"]["summary"] = "Summary\u200b text"
    body["report"]["sectors"] = ["finance\u200b"]
    response = _import(api, source_id, body)
    assert response.status_code == 201, response.text
    assert response.json()["created"] is True
    assert _counts(api["migrator"])["feed_items"] == 1


@db
def test_visible_text_with_combining_marks_and_indic_base_is_accepted(
    api: dict[str, Any],
) -> None:
    source_id = _create_source(api)
    body = _body("v101-combining-base")
    body["report"]["title"] = "e\u0301"
    body["report"]["summary"] = "हिन्दी العربية क\u093f"
    body["report"]["sectors"] = ["e\u0301"]
    response = _import(api, source_id, body)
    assert response.status_code == 201, response.text
    assert response.json()["created"] is True
    raw = _scalar(
        api["migrator"],
        "SELECT raw FROM intel.feed_items WHERE id = :id",
        id=uuid.UUID(response.json()["feedItemId"]),
    )
    if isinstance(raw, str):
        raw = json.loads(raw)
    assert raw["title"] == "e\u0301"
    assert raw["summary"] == "हिन्दी العربية क\u093f"


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            IntegrityError(
                "SQL-LEAK INSERT",
                {"raw": "BODY-LEAK"},
                SimpleNamespace(sqlstate=None, pgcode="23505"),
            ),
            "IntegrityError 23505",
        ),
        (
            OperationalError(
                "SQL-LEAK INSERT",
                {"raw": "BODY-LEAK"},
                SimpleNamespace(sqlstate="", pgcode="40001"),
            ),
            "OperationalError 40001",
        ),
        (
            IntegrityError(
                "SQL-LEAK INSERT",
                {"raw": "BODY-LEAK"},
                SimpleNamespace(sqlstate="", pgcode=""),
            ),
            "IntegrityError -",
        ),
        (
            OperationalError(
                "SQL-LEAK INSERT",
                {"raw": "BODY-LEAK"},
                SimpleNamespace(),
            ),
            "OperationalError -",
        ),
        (SQLAlchemyError("SQL-LEAK BODY-LEAK"), "SQLAlchemyError -"),
    ],
)
def test_log_db_failure_fallback_codes_are_safe(
    caplog: pytest.LogCaptureFixture, exc: SQLAlchemyError, expected: str
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.modules.intel.report_import"):
        report_import._log_db_failure(exc)
    assert f"report import db failure: {expected} -" in caplog.text
    assert "SQL-LEAK" not in caplog.text
    assert "BODY-LEAK" not in caplog.text
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
