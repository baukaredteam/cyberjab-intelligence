"""H-07: Copilot retention purge CLI tests.

Pure tests pin the CLI contract, DSN masking, exit codes and the 180-day
retention constant. Database tests run against the disposable test database
and skip when its URLs are unset; they prove dry-run counting, batched
apply through the owner-only definer function, limit handling, idempotency,
rollback atomicity and the app-role privilege boundary.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import DBAPIError

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND_DIR / "scripts" / "purge_copilot.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0047"
CUSTOMER = uuid.UUID("00000000-0000-4000-8000-000000129a00")
ANALYST = uuid.UUID("00000000-0000-4000-8000-000000129a01")
TITLE_SENTINEL = "PURGE-SECRET-TITLE-7f3a"
CONTENT_SENTINEL = "PURGE-SECRET-CONTENT-7f3a"
BODY_SENTINEL = "PURGE-SECRET-BODY-7f3a"
BLOCKER_TABLE = "public.test_m12_purge_blocker"
OLD_BEFORE = "2001-01-01T00:00:00Z"

DIRECT_SQL = re.compile(r"\b(?:DELETE|UPDATE|INSERT)\b", re.IGNORECASE)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _load_cli() -> ModuleType:
    assert SCRIPT.exists(), f"missing {SCRIPT}"
    spec = importlib.util.spec_from_file_location("purge_copilot", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cli_env(migrator_url: str | None) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("DATABASE_URL_MIGRATOR", None)
    if migrator_url is not None:
        environment["DATABASE_URL_MIGRATOR"] = migrator_url
    return environment


def _run_cli(
    *arguments: str, migrator_url: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        cwd=BACKEND_DIR,
        env=_cli_env(migrator_url),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None)
    return str(state) if state is not None else None


def _password(url: str) -> str:
    from sqlalchemy.engine import make_url

    return make_url(url).password or ""


def test_help_exits_zero() -> None:
    result = _run_cli("--help")
    assert result.returncode == 0, result.stderr
    assert "usage" in result.stdout.lower()
    for flag in ("--before", "--limit", "--apply", "--json-report"):
        assert flag in result.stdout
    assert "dry-run" in result.stdout.lower()


def test_missing_database_url_migrator_exits_one() -> None:
    missing = _run_cli("--before", OLD_BEFORE)
    assert missing.returncode == 1
    assert "DATABASE_URL_MIGRATOR" in missing.stderr
    assert missing.stdout == ""
    blank = _run_cli("--before", OLD_BEFORE, migrator_url="   ")
    assert blank.returncode == 1
    assert "DATABASE_URL_MIGRATOR" in blank.stderr


@pytest.mark.parametrize("limit", ["0", "-1", "1001", "100000", "abc"])
def test_limit_outside_range_exits_one_without_connecting(limit: str) -> None:
    secret = "topsecret"
    result = _run_cli(
        "--before",
        OLD_BEFORE,
        "--limit",
        limit,
        migrator_url=f"postgresql+psycopg://user:{secret}@127.0.0.1:1/nodb",
    )
    assert result.returncode == 1
    assert "limit" in result.stderr.lower()
    assert secret not in (result.stdout + result.stderr)
    assert "error:" in result.stderr


def test_validate_limit_accepts_bounds_and_rejects_outside() -> None:
    cli = _load_cli()
    assert cli.validate_limit(1) == 1
    assert cli.validate_limit(100) == 100
    assert cli.validate_limit(1000) == 1000
    for bad in (0, -5, 1001, 99999):
        with pytest.raises(ValueError):
            cli.validate_limit(bad)


def test_naive_before_is_utc_with_warning_and_default_is_180_days() -> None:
    cli = _load_cli()
    fixed_now = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    naive, warning = cli.parse_before("2001-01-01T00:00:00", now=fixed_now)
    assert naive == datetime(2001, 1, 1, tzinfo=UTC)
    assert warning is not None
    assert "UTC" in warning
    aware, no_warning = cli.parse_before("2001-01-01T05:00:00+05:00", now=fixed_now)
    assert aware == datetime(2001, 1, 1, tzinfo=UTC)
    assert no_warning is None
    default_before, default_warning = cli.parse_before(None, now=fixed_now)
    assert default_before == fixed_now - timedelta(days=180)
    assert default_warning is None
    assert cli.MESSAGE_RETENTION_DAYS == 180
    with pytest.raises(ValueError):
        cli.parse_before("not-a-date", now=fixed_now)


def test_mask_dsn_and_error_sanitizer_hide_password() -> None:
    cli = _load_cli()
    raw = "postgresql+psycopg://cyberjab_migrator:s3cr%40t-pass@localhost:5432/cyberjab_test"
    masked = cli.mask_dsn(raw)
    assert masked == (
        "postgresql+psycopg://cyberjab_migrator:***@localhost:5432/cyberjab_test"
    )
    assert "s3cr" not in masked
    assert "t-pass" not in masked
    query = cli.mask_dsn(
        "postgresql://user:pw123@db.example:5432/x?password=pw456&sslmode=require"
    )
    assert "pw123" not in query
    assert "pw456" not in query
    assert "sslmode=require" in query
    assert cli.mask_dsn("not a url") == "***"
    cleaned = cli.sanitize_error(f"boom {raw}", raw)
    assert "s3cr" not in cleaned
    assert "t-pass" not in cleaned
    assert "***" in cleaned


def test_mask_dsn_handles_passwordless_empty_and_raw_userinfo() -> None:
    cli = _load_cli()
    without_password = (
        "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
    )
    assert cli.mask_dsn(without_password) == without_password
    assert "***" not in cli.mask_dsn(without_password)
    assert (
        cli.mask_dsn("postgresql://user:@localhost/db")
        == "postgresql://user:***@localhost/db"
    )
    assert (
        cli.mask_dsn("postgresql://user:p@ss@localhost/db")
        == "postgresql://user:***@localhost/db"
    )
    assert (
        cli.mask_dsn("postgresql://user:p:a:ss@localhost/db")
        == "postgresql://user:***@localhost/db"
    )
    query_only = cli.mask_dsn(
        "postgresql://user@localhost/db?password=QuerySecret&sslmode=require"
    )
    assert "QuerySecret" not in query_only
    assert "user@localhost/db" in query_only
    assert "sslmode=require" in query_only


def test_sanitize_error_masks_raw_url_with_password_and_query_secrets() -> None:
    cli = _load_cli()
    raw = (
        "postgresql+psycopg://user:UserPw@db.example/x"
        "?password=QueryPw&sslmode=require"
    )
    cleaned = cli.sanitize_error(f"boom {raw}", raw)
    assert "boom " in cleaned
    assert "UserPw" not in cleaned
    assert "QueryPw" not in cleaned
    assert "password=" in cleaned
    assert "sslmode=require" in cleaned


def test_sanitize_error_masks_url_variants_and_encoded_query_secrets() -> None:
    cli = _load_cli()
    raw_url = (
        "postgresql+psycopg://cyberjab_migrator:OwnPw@localhost:5432/cyberjab_test"
        "?connect_timeout=5"
    )
    message = (
        "boom postgresql+psycopg://analyst:OtherPw@other.example:6543/otherdb"
        "?sslpassword=QSec%21ret&sslmode=require&token=Tok%40en"
        "&password=Pass%40query"
    )
    cleaned = cli.sanitize_error(message, raw_url)
    for secret in (
        "OtherPw",
        "QSec%21ret",
        "QSec!ret",
        "Tok%40en",
        "Tok@en",
        "Pass%40query",
        "Pass@query",
    ):
        assert secret not in cleaned, (secret, cleaned)
    assert "other.example:6543/otherdb" in cleaned
    assert "sslmode=require" in cleaned
    assert "sslpassword=" in cleaned
    assert "token=" in cleaned
    assert "password=" in cleaned

    encoded_pair = cli.sanitize_error(
        "boom password%3DPass%40encoded&sslmode=require", raw_url
    )
    assert "Pass%40encoded" not in encoded_pair
    assert "Pass@encoded" not in encoded_pair
    assert "sslmode=require" in encoded_pair

    standalone = cli.sanitize_error("boom token=StandaloneTok", raw_url)
    assert "StandaloneTok" not in standalone
    assert "token=" in standalone

    raw_at_password = cli.sanitize_error(
        "boom postgresql://user:p@ss@host:5433/db?token=abc12345", raw_url
    )
    assert raw_at_password == "boom postgresql://user:***@host:5433/db?token=***"


def test_sanitize_error_leaves_benign_messages_unchanged() -> None:
    cli = _load_cli()
    raw_url = (
        "postgresql+psycopg://cyberjab_migrator:OwnPw@localhost:5432/cyberjab_test"
        "?password=OwnQuerySecret&sslmode=require"
    )
    for benign in (
        "connection refused",
        "timeout expired",
        "database does not exist",
        "host=db.example port=5432 user=analyst",
    ):
        assert cli.sanitize_error(benign, raw_url) == benign


def test_connection_error_exits_one_and_masks_dsn() -> None:
    secret = "Sup3rSecretPw"
    result = _run_cli(
        "--before",
        OLD_BEFORE,
        migrator_url=(
            f"postgresql+psycopg://cyberjab_migrator:{secret}@127.0.0.1:1/nodb"
            "?connect_timeout=1"
        ),
    )
    assert result.returncode == 1
    combined = result.stdout + result.stderr
    assert secret not in combined
    assert "error:" in result.stderr
    assert "cyberjab_migrator:***@127.0.0.1:1/nodb" in result.stdout


def test_script_uses_only_purge_function_and_no_network() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert re.search(r"DELETE\s+FROM|UPDATE\s+", source) is None
    assert re.search(r"app\.copilot_purge|copilot_suggestion_cas|set_config", source) is None
    assert re.search(r"\b(?:httpx|requests|aiohttp)\b|urllib\.request|socket\.", source) is None
    assert "copilot.purge_expired" in source
    assert "last_message_at < :before" in source
    assert "SET TRANSACTION READ ONLY" in source


def test_retention_contract_is_180_days() -> None:
    from app.modules.copilot import contracts
    from app.modules.copilot.retention import (
        MESSAGE_RETENTION,
        MESSAGE_RETENTION_DAYS,
        expires_at,
    )

    now = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    assert MESSAGE_RETENTION_DAYS == 180
    assert MESSAGE_RETENTION.days == 180
    assert MESSAGE_RETENTION.seconds == 0
    assert expires_at(now) == now + timedelta(days=180)
    base = {
        "id": str(uuid.uuid4()),
        "customerId": str(CUSTOMER),
        "userId": str(ANALYST),
        "title": "Retention test dialog",
        "context": {"kind": "CLIENT"},
        "status": "OPEN",
        "createdAt": now.isoformat(),
        "updatedAt": now.isoformat(),
        "lastMessageAt": now.isoformat(),
        "archivedAt": None,
        "messageCount": 0,
        "suggestionCount": 0,
        "expiresAt": (now + timedelta(days=MESSAGE_RETENTION_DAYS)).isoformat(),
    }
    out = contracts.CopilotSessionOut.model_validate(base)
    assert out.retentionDays == MESSAGE_RETENTION_DAYS
    assert out.expiresAt == now + timedelta(days=MESSAGE_RETENTION_DAYS)


def _alembic_upgrade(engine: Engine) -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL or ""
    environment.pop("PGOPTIONS", None)
    result = subprocess.run(
        ["uv", "run", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _ensure_head(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        _alembic_upgrade(engine)
    assert _version(engine) == HEAD_REVISION


def _cleanup(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text(f"DROP TABLE IF EXISTS {BLOCKER_TABLE}"))
        if connection.execute(text("SELECT to_regclass('copilot.sessions')")).scalar():
            connection.execute(text("SELECT set_config('app.copilot_purge', 'true', true)"))
            for table, column, value in (
                ("suggestions", "customer_id", CUSTOMER),
                ("messages", "customer_id", CUSTOMER),
                ("sessions", "customer_id", CUSTOMER),
            ):
                connection.execute(
                    text(f"DELETE FROM copilot.{table} WHERE {column} = :value"),
                    {"value": value},
                )
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id = :c"),
            {"c": CUSTOMER},
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id = :u"), {"u": ANALYST}
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = :u"), {"u": ANALYST}
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :c"), {"c": CUSTOMER}
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:c, 'H-07 purge tenant', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"c": CUSTOMER},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                "VALUES (:u, 'h07-purge@example.test', 'h07 purge analyst', true) "
                "ON CONFLICT DO NOTHING"
            ),
            {"u": ANALYST},
        )
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:u, 'ANALYST') ON CONFLICT DO NOTHING"
            ),
            {"u": ANALYST},
        )
        connection.execute(
            text(
                "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
                "VALUES (:u, :c, 'write') ON CONFLICT DO NOTHING"
            ),
            {"u": ANALYST, "c": CUSTOMER},
        )


def _scope(connection: object) -> None:
    connection.execute(  # type: ignore[attr-defined]
        text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(ANALYST)}
    )
    connection.execute(  # type: ignore[attr-defined]
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(CUSTOMER)},
    )


def _create_session(runtime: Engine, *, title: str) -> uuid.UUID:
    with runtime.begin() as connection:
        _scope(connection)
        value = connection.execute(
            text(
                "SELECT id FROM copilot.create_session("
                ":customer, :user, :title, 'CLIENT', NULL::uuid, NULL::uuid, "
                "NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text)"
            ),
            {"customer": CUSTOMER, "user": ANALYST, "title": title},
        ).scalar_one()
    return uuid.UUID(str(value))


def _append_message(
    runtime: Engine,
    session_id: uuid.UUID,
    *,
    role: str,
    content: str,
    author_kind: str,
    author_user_id: uuid.UUID | None,
    agent_key: str | None,
) -> uuid.UUID:
    with runtime.begin() as connection:
        _scope(connection)
        row = connection.execute(
            text(
                "SELECT id FROM copilot.append_message("
                ":customer, :session, :role, :author_kind, CAST(:author_user AS uuid), "
                "CAST(:agent_key AS text), NULL::uuid, NULL::integer, :content, "
                "'{\"kind\":\"CLIENT\"}'::jsonb, '[]'::jsonb, NULL::uuid)"
            ),
            {
                "customer": CUSTOMER,
                "session": session_id,
                "role": role,
                "author_kind": author_kind,
                "author_user": author_user_id,
                "agent_key": agent_key,
                "content": content,
            },
        ).scalar_one()
    return uuid.UUID(str(row))


def _create_suggestion(
    runtime: Engine, session_id: uuid.UUID, message_id: uuid.UUID, *, body_text: str
) -> uuid.UUID:
    digest = hashlib.sha256(f"{session_id}:{message_id}".encode()).hexdigest()
    with runtime.begin() as connection:
        _scope(connection)
        row = connection.execute(
            text(
                "SELECT id FROM copilot.create_suggestion("
                ":customer, :session, :message, 'NOTE', NULL, NULL, NULL, NULL, "
                "NULL, NULL, NULL, NULL, CAST(:target_ref AS jsonb), "
                "CAST(:body AS jsonb), :digest, 'copilot')"
            ),
            {
                "customer": CUSTOMER,
                "session": session_id,
                "message": message_id,
                "target_ref": json.dumps(
                    {"targetKind": "NOTE", "targetId": str(uuid.uuid4())}
                ),
                "body": json.dumps({"text": body_text}),
                "digest": digest,
            },
        ).scalar_one()
    return uuid.UUID(str(row))


def _seed_dialog(
    migrator: Engine,
    runtime: Engine,
    *,
    last_message_at: str | None,
    archived: bool = False,
    title: str = TITLE_SENTINEL,
    content: str = CONTENT_SENTINEL,
    body_text: str = BODY_SENTINEL,
) -> dict[str, object]:
    session_id = _create_session(runtime, title=title)
    user_message = _append_message(
        runtime,
        session_id,
        role="user",
        content=content,
        author_kind="human",
        author_user_id=ANALYST,
        agent_key=None,
    )
    assistant_message = _append_message(
        runtime,
        session_id,
        role="assistant",
        content="assistant answer",
        author_kind="agent",
        author_user_id=None,
        agent_key="copilot",
    )
    suggestion_id = _create_suggestion(
        runtime, session_id, assistant_message, body_text=body_text
    )
    with migrator.begin() as connection:
        if last_message_at is not None:
            connection.execute(
                text(
                    "UPDATE copilot.sessions SET last_message_at = CAST(:ts AS timestamptz) "
                    "WHERE id = :id"
                ),
                {"ts": last_message_at, "id": session_id},
            )
        if archived:
            connection.execute(
                text(
                    "UPDATE copilot.sessions SET status = 'ARCHIVED', archived_at = now() "
                    "WHERE id = :id"
                ),
                {"id": session_id},
            )
    return {
        "session": session_id,
        "messages": [user_message, assistant_message],
        "suggestion": suggestion_id,
    }


def _count_rows(engine: Engine, session_id: uuid.UUID) -> dict[str, int]:
    with engine.connect() as connection:
        return {
            "sessions": int(
                connection.execute(
                    text("SELECT count(*) FROM copilot.sessions WHERE id = :id"),
                    {"id": session_id},
                ).scalar_one()
            ),
            "messages": int(
                connection.execute(
                    text("SELECT count(*) FROM copilot.messages WHERE session_id = :id"),
                    {"id": session_id},
                ).scalar_one()
            ),
            "suggestions": int(
                connection.execute(
                    text("SELECT count(*) FROM copilot.suggestions WHERE session_id = :id"),
                    {"id": session_id},
                ).scalar_one()
            ),
        }


def _assert_no_sentinels(text_value: str) -> None:
    for sentinel in (TITLE_SENTINEL, CONTENT_SENTINEL, BODY_SENTINEL):
        assert sentinel not in text_value


@pytest.fixture(scope="module")
def migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    engine = create_engine(MIGRATOR_URL)
    _ensure_head(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def purge_db(migrator: Engine) -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _cleanup(migrator)
    _seed(migrator)
    try:
        yield migrator, runtime
    finally:
        _cleanup(migrator)
        runtime.dispose()


@db
def test_dry_run_counts_candidates_without_deleting_or_calling_purge(
    purge_db: tuple[Engine, Engine], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    migrator, runtime = purge_db
    old_a = _seed_dialog(migrator, runtime, last_message_at="2000-01-01T00:00:00Z")
    old_b = _seed_dialog(
        migrator,
        runtime,
        last_message_at="2000-01-02T00:00:00Z",
        archived=True,
        content=CONTENT_SENTINEL + "-b",
        body_text=BODY_SENTINEL + "-b",
    )
    fresh = _seed_dialog(migrator, runtime, last_message_at=None)
    report_path = tmp_path / "dry-run.json"
    cli = _load_cli()
    statements: list[str] = []

    def _capture(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", _capture)
    try:
        code = cli.main(
            ["--before", OLD_BEFORE, "--json-report", str(report_path)],
            environ={"DATABASE_URL_MIGRATOR": MIGRATOR_URL or ""},
        )
        captured = capsys.readouterr()
    finally:
        event.remove(Engine, "before_cursor_execute", _capture)

    assert code == 0
    assert statements
    assert any("count" in statement.lower() for statement in statements)
    assert all("purge_expired" not in statement for statement in statements)
    assert all("copilot_purge" not in statement for statement in statements)
    assert all(DIRECT_SQL.search(statement) is None for statement in statements)

    report_text = report_path.read_text(encoding="utf-8")
    report = json.loads(report_text)
    assert report["mode"] == "dry-run"
    assert report["before"] == "2001-01-01T00:00:00Z"
    assert report["limit"] == 100
    assert report["batches"] == 0
    assert report["candidates_sessions"] == 2
    assert report["candidates_messages"] == 4
    assert report["candidates_suggestions"] == 2
    assert report["sessions_deleted"] == 0
    assert report["messages_deleted"] == 0
    assert report["suggestions_deleted"] == 0
    assert set(report) == {
        "mode",
        "before",
        "limit",
        "batches",
        "candidates_sessions",
        "candidates_messages",
        "candidates_suggestions",
        "sessions_deleted",
        "messages_deleted",
        "suggestions_deleted",
        "started_at",
        "finished_at",
        "duration_ms",
    }
    _assert_no_sentinels(report_text)
    _assert_no_sentinels(captured.out)
    _assert_no_sentinels(captured.err)
    assert "candidates_sessions=2" in captured.out
    migrator_url = MIGRATOR_URL or ""
    password = _password(migrator_url)
    masked_target = cli.mask_dsn(migrator_url)
    assert f"target={masked_target}" in captured.out
    if password:
        assert "cyberjab_migrator:***@" in captured.out
        assert "cyberjab_migrator:***@" in masked_target
        assert password not in captured.out
        assert migrator_url not in captured.out
    else:
        assert masked_target == migrator_url
        assert "cyberjab_migrator@localhost:5432/cyberjab_test" in captured.out
        assert ":***@" not in captured.out
        assert ":***@" not in masked_target
        assert "***" not in captured.out

    for seeded in (old_a, old_b, fresh):
        assert _count_rows(migrator, seeded["session"]) == {
            "sessions": 1,
            "messages": 2,
            "suggestions": 1,
        }
    with migrator.connect() as connection:
        assert connection.execute(
            text("SELECT current_setting('app.copilot_purge', true)")
        ).scalar_one() in (None, "")

    subprocess_result = _run_cli(
        "--before", OLD_BEFORE, migrator_url=MIGRATOR_URL
    )
    assert subprocess_result.returncode == 0, subprocess_result.stderr
    assert "mode=dry-run" in subprocess_result.stdout
    assert "candidates_sessions=2" in subprocess_result.stdout
    assert "sessions_deleted=0" in subprocess_result.stdout
    _assert_no_sentinels(subprocess_result.stdout + subprocess_result.stderr)


@db
def test_apply_deletes_only_expired_including_archived_respects_limit_and_is_idempotent(
    purge_db: tuple[Engine, Engine], tmp_path: Path
) -> None:
    migrator, runtime = purge_db
    old = _seed_dialog(migrator, runtime, last_message_at="2000-01-01T00:00:00Z")
    archived_old = _seed_dialog(
        migrator,
        runtime,
        last_message_at="2000-01-02T00:00:00Z",
        archived=True,
        content=CONTENT_SENTINEL + "-archived",
        body_text=BODY_SENTINEL + "-archived",
    )
    fresh = _seed_dialog(migrator, runtime, last_message_at=None)
    report_path = tmp_path / "apply.json"

    first = _run_cli(
        "--apply",
        "--limit",
        "1",
        "--before",
        OLD_BEFORE,
        "--json-report",
        str(report_path),
        migrator_url=MIGRATOR_URL,
    )
    assert first.returncode == 0, first.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["mode"] == "apply"
    assert report["limit"] == 1
    assert report["before"] == "2001-01-01T00:00:00Z"
    assert report["batches"] == 3
    assert report["sessions_deleted"] == 2
    assert report["messages_deleted"] == 4
    assert report["suggestions_deleted"] == 2
    assert "candidates_sessions" not in report
    assert "sessions_deleted=2" in first.stdout
    _assert_no_sentinels(first.stdout + first.stderr)
    _assert_no_sentinels(report_path.read_text(encoding="utf-8"))
    password = _password(MIGRATOR_URL or "")
    if password:
        assert password not in (first.stdout + first.stderr)

    for seeded in (old, archived_old):
        assert _count_rows(migrator, seeded["session"]) == {
            "sessions": 0,
            "messages": 0,
            "suggestions": 0,
        }
    assert _count_rows(migrator, fresh["session"]) == {
        "sessions": 1,
        "messages": 2,
        "suggestions": 1,
    }

    repeat_path = tmp_path / "repeat.json"
    repeat = _run_cli(
        "--apply",
        "--limit",
        "1",
        "--before",
        OLD_BEFORE,
        "--json-report",
        str(repeat_path),
        migrator_url=MIGRATOR_URL,
    )
    assert repeat.returncode == 0, repeat.stderr
    repeated = json.loads(repeat_path.read_text(encoding="utf-8"))
    assert repeated["batches"] == 1
    assert repeated["sessions_deleted"] == 0
    assert repeated["messages_deleted"] == 0
    assert repeated["suggestions_deleted"] == 0
    assert _count_rows(migrator, fresh["session"]) == {
        "sessions": 1,
        "messages": 2,
        "suggestions": 1,
    }


@db
def test_failed_batch_rolls_back_without_partial_deletions(
    purge_db: tuple[Engine, Engine],
) -> None:
    migrator, runtime = purge_db
    old = _seed_dialog(migrator, runtime, last_message_at="2000-01-01T00:00:00Z")
    try:
        with migrator.begin() as connection:
            connection.execute(
                text(
                    f"CREATE TABLE {BLOCKER_TABLE} ("
                    "session_id uuid PRIMARY KEY REFERENCES copilot.sessions(id))"
                )
            )
            connection.execute(
                text(f"INSERT INTO {BLOCKER_TABLE} (session_id) VALUES (:id)"),
                {"id": old["session"]},
            )
        result = _run_cli(
            "--apply", "--limit", "10", "--before", OLD_BEFORE, migrator_url=MIGRATOR_URL
        )
        assert result.returncode == 1
        assert "error:" in result.stderr
        _assert_no_sentinels(result.stdout + result.stderr)
        assert _count_rows(migrator, old["session"]) == {
            "sessions": 1,
            "messages": 2,
            "suggestions": 1,
        }
    finally:
        with migrator.begin() as connection:
            connection.execute(text(f"DROP TABLE IF EXISTS {BLOCKER_TABLE}"))

    retry = _run_cli(
        "--apply", "--limit", "10", "--before", OLD_BEFORE, migrator_url=MIGRATOR_URL
    )
    assert retry.returncode == 0, retry.stderr
    assert "sessions_deleted=1" in retry.stdout
    assert "messages_deleted=2" in retry.stdout
    assert "suggestions_deleted=1" in retry.stdout
    assert _count_rows(migrator, old["session"]) == {
        "sessions": 0,
        "messages": 0,
        "suggestions": 0,
    }


@db
def test_direct_delete_without_purge_guc_is_rejected(purge_db: tuple[Engine, Engine]) -> None:
    migrator, runtime = purge_db
    old = _seed_dialog(migrator, runtime, last_message_at="2000-01-01T00:00:00Z")
    with pytest.raises(DBAPIError) as denied, migrator.begin() as connection:
        connection.execute(
            text("DELETE FROM copilot.sessions WHERE id = :id"), {"id": old["session"]}
        )
    assert _sqlstate(denied.value) == "42501"
    assert _count_rows(migrator, old["session"]) == {
        "sessions": 1,
        "messages": 2,
        "suggestions": 1,
    }


@db
def test_app_role_cannot_execute_purge_expired(purge_db: tuple[Engine, Engine]) -> None:
    migrator, runtime = purge_db
    with migrator.connect() as connection:
        row = connection.execute(
            text(
                "SELECT "
                "has_function_privilege('cyberjab_app', "
                "'copilot.purge_expired(timestamp with time zone, integer)', 'EXECUTE'), "
                "has_function_privilege('cyberjab_migrator', "
                "'copilot.purge_expired(timestamp with time zone, integer)', 'EXECUTE'), "
                "(SELECT proowner::regrole::text FROM pg_proc WHERE oid = "
                "'copilot.purge_expired(timestamp with time zone, integer)'::regprocedure)"
            )
        ).one()
        assert tuple(row) == (False, True, "cyberjab_migrator")
    _seed_dialog(migrator, runtime, last_message_at="2000-01-01T00:00:00Z")
    with pytest.raises(DBAPIError) as app_purge, runtime.begin() as connection:
        _scope(connection)
        connection.execute(
            text(
                "SELECT * FROM copilot.purge_expired("
                "CAST(:before AS timestamptz), 100)"
            ),
            {"before": OLD_BEFORE},
        )
    assert _sqlstate(app_purge.value) == "42501"


@db
def test_default_before_is_now_minus_180_days_and_naive_override_is_utc(
    purge_db: tuple[Engine, Engine], tmp_path: Path
) -> None:
    migrator, runtime = purge_db
    baseline_path = tmp_path / "baseline.json"
    baseline_run = _run_cli("--json-report", str(baseline_path), migrator_url=MIGRATOR_URL)
    assert baseline_run.returncode == 0, baseline_run.stderr
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))

    _seed_dialog(migrator, runtime, last_message_at="2000-01-01T00:00:00Z")
    fresh = _seed_dialog(migrator, runtime, last_message_at=None)

    report_path = tmp_path / "default.json"
    before_call = datetime.now(UTC)
    result = _run_cli("--json-report", str(report_path), migrator_url=MIGRATOR_URL)
    after_call = datetime.now(UTC)
    assert result.returncode == 0, result.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["mode"] == "dry-run"
    reported_before = datetime.fromisoformat(report["before"])
    assert reported_before.tzinfo is not None
    assert (
        before_call - timedelta(days=180) - timedelta(seconds=10)
        <= reported_before
        <= after_call - timedelta(days=180) + timedelta(seconds=10)
    )
    assert report["candidates_sessions"] == baseline["candidates_sessions"] + 1
    assert report["candidates_messages"] == baseline["candidates_messages"] + 2
    assert report["candidates_suggestions"] == baseline["candidates_suggestions"] + 1
    assert _count_rows(migrator, fresh["session"]) == {
        "sessions": 1,
        "messages": 2,
        "suggestions": 1,
    }

    aware_path = tmp_path / "aware.json"
    aware = _run_cli(
        "--before",
        "2001-01-01T00:00:00Z",
        "--json-report",
        str(aware_path),
        migrator_url=MIGRATOR_URL,
    )
    assert aware.returncode == 0, aware.stderr
    aware_report = json.loads(aware_path.read_text(encoding="utf-8"))
    naive_path = tmp_path / "naive.json"
    naive = _run_cli(
        "--before",
        "2001-01-01T00:00:00",
        "--json-report",
        str(naive_path),
        migrator_url=MIGRATOR_URL,
    )
    assert naive.returncode == 0, naive.stderr
    assert "warning" in naive.stderr.lower()
    assert "UTC" in naive.stderr
    naive_report = json.loads(naive_path.read_text(encoding="utf-8"))
    assert naive_report["before"] == "2001-01-01T00:00:00Z"
    assert naive_report["before"] == aware_report["before"]
    assert naive_report["candidates_sessions"] == aware_report["candidates_sessions"]
    assert naive_report["candidates_messages"] == aware_report["candidates_messages"]
    assert naive_report["candidates_suggestions"] == aware_report["candidates_suggestions"]
    assert naive_report["candidates_sessions"] >= 1
