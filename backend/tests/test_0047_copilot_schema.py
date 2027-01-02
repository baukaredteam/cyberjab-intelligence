"""The 0047 copilot schema, RLS, definer functions, guards and head pins.

Pure tests pin the migration contract and the repository-wide head pin to
0047. Database tests run against the disposable test database and skip when
its URLs are unset; they prove the schema, RLS, grants, definer projections,
append-only messages, CAS suggestions, purge and the owner-waived downgrade.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
MIGRATION = BACKEND_DIR / "alembic" / "versions" / "0047_copilot_schema.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0051"
PREVIOUS_REVISION = "0046"
GUARD_MESSAGE = "0047 downgrade drops the M12 copilot objects"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000127a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000127b00")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-000000127a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000127a02")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-000000127b01")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000127101")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000127102")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-000000127201")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-000000127202")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000127301")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000127302")
DIGEST_A = "a" * 64
DIGEST_B = "b" * 64

TABLES = ("copilot.sessions", "copilot.messages", "copilot.suggestions")
APP_FUNCTIONS = (
    "copilot.authorized_sessions(uuid, uuid[])",
    "copilot.authorized_messages(uuid, uuid[], uuid)",
    "copilot.authorized_suggestions(uuid, uuid[], uuid)",
    "copilot.create_session(uuid, uuid, text, text, uuid, uuid, text, uuid, uuid, uuid, text)",
    (
        "copilot.update_session(uuid, uuid, text, text, uuid, uuid, text, uuid, uuid, uuid, "
        "text, boolean)"
    ),
    "copilot.lock_suggestion(uuid, uuid)",
    "copilot.append_message(uuid, uuid, text, text, uuid, text, uuid, integer, text, jsonb, "
    "jsonb, uuid)",
    (
        "copilot.create_suggestion(uuid, uuid, uuid, text, uuid, uuid, uuid, uuid, uuid, text, "
        "uuid, uuid, jsonb, jsonb, text, text)"
    ),
    "copilot.apply_suggestion(uuid, text, jsonb)",
    "copilot.discard_suggestion(uuid, text)",
)
PRIVATE_FUNCTIONS = (
    "copilot.guard_message_mutation()",
    "copilot.guard_suggestion_mutation()",
    "copilot.guard_session_delete()",
    "copilot.purge_expired(timestamp with time zone, integer)",
)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def test_migration_chain_is_additive() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0047"' in source
    assert 'down_revision = "0046"' in source
    assert "CREATE SCHEMA copilot" in source
    assert "REVOKE ALL ON SCHEMA copilot FROM PUBLIC" in source
    assert "GRANT USAGE ON SCHEMA copilot TO cyberjab_app" in source
    for name in (
        "copilot.sessions",
        "copilot.messages",
        "copilot.suggestions",
        "fk_copilot_sessions_customer",
        "fk_copilot_sessions_user",
        "fk_copilot_sessions_match",
        "fk_copilot_sessions_report",
        "fk_copilot_sessions_hypothesis",
        "fk_copilot_sessions_run",
        "fk_copilot_sessions_thread",
        "fk_copilot_messages_session",
        "fk_copilot_messages_author",
        "fk_copilot_suggestions_session",
        "fk_copilot_suggestions_message",
        "fk_copilot_suggestions_run",
        "fk_copilot_suggestions_hypothesis",
        "fk_copilot_suggestions_artifact",
        "fk_copilot_suggestions_match",
        "fk_copilot_suggestions_report",
        "fk_copilot_suggestions_inventory",
        "fk_copilot_suggestions_thread",
        "fk_copilot_suggestions_applied_by",
        "fk_copilot_suggestions_discarded_by",
        "uq_copilot_sessions_customer_id",
        "uq_copilot_messages_session_seq",
        "uq_copilot_messages_customer_id",
        "uq_copilot_messages_customer_session_id",
        "uq_copilot_messages_client_id",
        "ix_copilot_sessions_owner",
        "ix_copilot_sessions_retention",
        "ix_copilot_messages_session",
        "ix_copilot_suggestions_message",
        "ix_copilot_suggestions_session_status",
        "ck_copilot_sessions_title",
        "ck_copilot_sessions_context_kind",
        "ck_copilot_sessions_context",
        "ck_copilot_sessions_status",
        "ck_copilot_sessions_archived",
        "ck_copilot_messages_role",
        "ck_copilot_messages_author_kind",
        "ck_copilot_messages_author",
        "ck_copilot_messages_content",
        "ck_copilot_messages_user_len",
        "ck_copilot_messages_tool_calls",
        "ck_copilot_messages_tool_calls_assistant",
        "ck_copilot_suggestions_target_kind",
        "ck_copilot_suggestions_decision",
        "ck_copilot_suggestions_target_cols",
        "ck_copilot_suggestions_body",
        "ck_copilot_suggestions_content_digest",
        "ck_copilot_suggestions_status",
        "ck_copilot_suggestions_result_ref",
        "trg_copilot_sessions_guard",
        "trg_copilot_messages_immutable",
        "trg_copilot_suggestions_guard",
    ):
        assert name in source, name
    for signature in APP_FUNCTIONS + PRIVATE_FUNCTIONS:
        name = signature.split("(")[0].split(".")[-1]
        assert f"CREATE FUNCTION {signature.split('(')[0]}(" in source, name
    assert "app.allow_m12_drop" in source
    assert "execution_approvals" not in source
    assert "app.current_customer_ids()" in source
    assert "app.current_user_id()" in source
    assert "SET search_path = pg_catalog" in source
    assert "SECURITY DEFINER" in source
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "ENABLE ROW LEVEL SECURITY" in source


def test_downgrade_guard_is_the_first_statement() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    downgrade = source[source.index("def downgrade") :]
    assert downgrade.index("app.allow_m12_drop") < downgrade.index("DROP TABLE")
    assert downgrade.index("app.allow_m12_drop") < downgrade.index("DROP FUNCTION")
    assert "EXISTS (SELECT 1 FROM copilot.suggestions)" in downgrade
    assert "EXISTS (SELECT 1 FROM copilot.messages)" in downgrade
    assert "EXISTS (SELECT 1 FROM copilot.sessions)" in downgrade
    assert "DROP TABLE IF EXISTS copilot.suggestions" in downgrade
    assert "DROP TABLE IF EXISTS copilot.messages" in downgrade
    assert "DROP TABLE IF EXISTS copilot.sessions" in downgrade
    assert "DROP SCHEMA IF EXISTS copilot" in downgrade


def test_no_active_head_pin_still_says_0046() -> None:
    pinned: list[tuple[Path, int, str]] = []
    candidates: list[Path] = sorted((BACKEND_DIR / "tests").glob("*.py"))
    candidates += [
        REPO_ROOT / "scripts" / "test.ps1",
        REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs",
        REPO_ROOT / ".github" / "workflows" / "ci.yml",
    ]
    pattern = re.compile(
        r'HEAD_REVISION\s*=\s*"0046"'
        r'|EXPECTED_HEAD[^\n]*["\']0046["\']'
        r'|\?\?\s*["\']0046["\']'
        r'|_version\([^)]*\)\s*==\s*"0046"'
    )
    this_file = Path(__file__).resolve()
    for path in candidates:
        if not path.exists() or path.resolve() == this_file:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                pinned.append((path, number, line.strip()))
    assert not pinned, f"stale 0046 head pins: {pinned}"


def test_sql_seed_head_pins_accept_0047_and_gate_lists_the_new_probes() -> None:
    sql = BACKEND_DIR / "tests" / "sql"
    seed_0042 = (sql / "0042_tenant_report_seed.sql").read_text(encoding="utf-8")
    seed_0043 = (sql / "0043_agent_control_seed.sql").read_text(encoding="utf-8")
    seed_0044 = (sql / "0044_hunt_seed.sql").read_text(encoding="utf-8")
    seed_0045 = (sql / "0045_harness_seed.sql").read_text(encoding="utf-8")
    seed_0046 = (sql / "0046_hunt_report_seed.sql").read_text(encoding="utf-8")
    seed_0047 = (sql / "0047_copilot_seed.sql").read_text(encoding="utf-8")
    assert (
        "IN ('0042', '0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')"
        in seed_0042
    )
    assert (
        "IN ('0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')"
        in seed_0043
    )
    assert "IN ('0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')" in seed_0044
    assert "IN ('0045', '0046', '0047', '0048', '0049', '0050', '0051')" in seed_0045
    assert "IN ('0046', '0047', '0048', '0049', '0050', '0051')" in seed_0046
    assert "IN ('0047', '0048', '0049', '0050', '0051')" in seed_0047
    gate = (REPO_ROOT / "scripts" / "test.ps1").read_text(encoding="utf-8")
    for probe in (
        "0047_copilot_seed.sql",
        "0047_copilot_probe.sql",
        "0047_copilot_cleanup.sql",
    ):
        assert probe in gate
    prepare = (REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs").read_text(encoding="utf-8")
    assert "app.allow_m12_drop=true" in prepare
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "app.allow_m12_drop=true" in ci


def test_application_schemas_cover_all_twenty_schemas() -> None:
    from app.core.db import APPLICATION_SCHEMAS

    expected = {
        "app", "identity", "customers", "intelligence", "relevance", "analysis",
        "assessment", "review", "products", "search", "memory", "m6", "intel",
        "onboarding", "agents", "hunting", "governance", "operations", "harness",
        "copilot",
    }
    assert len(APPLICATION_SCHEMAS) == 20
    assert set(APPLICATION_SCHEMAS) == expected


def _alembic_environment() -> dict[str, str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return environment


def _alembic(*arguments: str, waiver: bool = False) -> subprocess.CompletedProcess[str]:
    environment = _alembic_environment()
    if waiver:
        environment["PGOPTIONS"] = "-c app.allow_m12_drop=true"
    environment["PGOPTIONS"] = (
        (environment.get("PGOPTIONS", "") + " -c app.allow_m15_drop=true").strip()
    )
    return subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _ensure_head(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == HEAD_REVISION


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None)
    return str(state) if state is not None else None


def _scope(connection: Connection, customer: uuid.UUID, user: uuid.UUID) -> None:
    connection.execute(
        text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user)}
    )
    connection.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )


def _cleanup(engine: Engine) -> None:
    with engine.connect() as connection:
        tables = connection.execute(text("SELECT to_regclass('copilot.suggestions')")).scalar()
    with engine.begin() as connection:
        if tables is not None:
            connection.execute(text("SELECT set_config('app.copilot_purge', 'true', true)"))
            connection.execute(
                text("DELETE FROM copilot.suggestions WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text("DELETE FROM copilot.messages WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text("DELETE FROM copilot.sessions WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        connection.execute(
            text("DELETE FROM relevance.matches WHERE id IN (:a, :b)"),
            {"a": MATCH_A, "b": MATCH_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.report_revisions WHERE id IN (:a, :b)"),
            {"a": REVISION_A, "b": REVISION_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:a, :b)"),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id IN (:a, :b, :c)"),
            {"a": ANALYST_A, "b": REVIEWER_A, "c": ANALYST_B},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:a, :b, :c)"),
            {"a": ANALYST_A, "b": REVIEWER_A, "c": ANALYST_B},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, '0047 copilot tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, '0047 copilot tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user, email in (
            (ANALYST_A, "0047-analyst-a@example.test"),
            (REVIEWER_A, "0047-reviewer-a@example.test"),
            (ANALYST_B, "0047-analyst-b@example.test"),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true) ON CONFLICT DO NOTHING"
                ),
                {"id": user, "email": email, "name": email},
            )
        for user, role, customer in (
            (ANALYST_A, "ANALYST", CUSTOMER_A),
            (REVIEWER_A, "REVIEWER", CUSTOMER_A),
            (ANALYST_B, "ANALYST", CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, :role) ON CONFLICT DO NOTHING"
                ),
                {"id": user, "role": role},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) VALUES "
                    "(:id, :customer, 'write') ON CONFLICT DO NOTHING"
                ),
                {"id": user, "customer": customer},
            )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:0047-copilot-probe-a'), (:b, 'feed:0047-copilot-probe-b') "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions "
                "(id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:ra, :report_a, 1, '0047 copilot report A', 'Synthetic summary A.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :da), "
                "(:rb, :report_b, 1, '0047 copilot report B', 'Synthetic summary B.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :db) ON CONFLICT DO NOTHING"
            ),
            {
                "ra": REVISION_A,
                "rb": REVISION_B,
                "report_a": REPORT_A,
                "report_b": REPORT_B,
                "da": DIGEST_A,
                "db": DIGEST_B,
            },
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches (id, customer_id, report_id) VALUES "
                "(:ma, :ca, :ra), (:mb, :cb, :rb) ON CONFLICT DO NOTHING"
            ),
            {
                "ma": MATCH_A,
                "ca": CUSTOMER_A,
                "ra": REPORT_A,
                "mb": MATCH_B,
                "cb": CUSTOMER_B,
                "rb": REPORT_B,
            },
        )


def _create_session(
    runtime: Engine,
    *,
    customer: uuid.UUID = CUSTOMER_A,
    user: uuid.UUID = ANALYST_A,
    title: str = "0047 copilot probe",
    context_kind: str = "CLIENT",
    report_id: uuid.UUID | None = None,
    report_revision_id: uuid.UUID | None = None,
    report_digest: str | None = None,
    hunt_hypothesis_id: uuid.UUID | None = None,
    harness_run_id: uuid.UUID | None = None,
    onboarding_thread_id: uuid.UUID | None = None,
    context_digest: str | None = None,
) -> uuid.UUID:
    with runtime.begin() as connection:
        _scope(connection, customer, user)
        value = connection.execute(
            text(
                "SELECT id FROM copilot.create_session("
                ":customer, :user, :title, :kind, CAST(:report_id AS uuid), "
                "CAST(:report_revision_id AS uuid), CAST(:report_digest AS text), "
                "CAST(:hypothesis AS uuid), CAST(:harness_run AS uuid), "
                "CAST(:thread AS uuid), CAST(:context_digest AS text))"
            ),
            {
                "customer": customer,
                "user": user,
                "title": title,
                "kind": context_kind,
                "report_id": report_id,
                "report_revision_id": report_revision_id,
                "report_digest": report_digest,
                "hypothesis": hunt_hypothesis_id,
                "harness_run": harness_run_id,
                "thread": onboarding_thread_id,
                "context_digest": context_digest,
            },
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
    agent_definition_id: uuid.UUID | None = None,
    agent_definition_version: int | None = None,
    context_ref: dict[str, object] | None = None,
    tool_calls: list[dict[str, object]] | None = None,
    client_message_id: uuid.UUID | None = None,
    customer: uuid.UUID = CUSTOMER_A,
    user: uuid.UUID = ANALYST_A,
) -> dict[str, object]:
    with runtime.begin() as connection:
        _scope(connection, customer, user)
        row = connection.execute(
            text(
                "SELECT * FROM copilot.append_message("
                ":customer, :session, :role, :author_kind, CAST(:author_user AS uuid), "
                "CAST(:agent_key AS text), CAST(:definition AS uuid), "
                "CAST(:definition_version AS integer), :content, CAST(:context_ref AS jsonb), "
                "CAST(:tool_calls AS jsonb), CAST(:client_message AS uuid))"
            ),
            {
                "customer": customer,
                "session": session_id,
                "role": role,
                "author_kind": author_kind,
                "author_user": author_user_id,
                "agent_key": agent_key,
                "definition": agent_definition_id,
                "definition_version": agent_definition_version,
                "content": content,
                "context_ref": json.dumps(context_ref or {"kind": "CLIENT"}),
                "tool_calls": json.dumps(tool_calls or []),
                "client_message": client_message_id,
            },
        ).mappings().one()
    return dict(row)


def _create_suggestion(
    runtime: Engine,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    target_kind: str = "NOTE",
    target_ref: dict[str, object] | None = None,
    body: dict[str, object] | None = None,
    content_digest: str = "f" * 64,
    agent_key: str = "copilot",
    customer: uuid.UUID = CUSTOMER_A,
    user: uuid.UUID = ANALYST_A,
) -> dict[str, object]:
    with runtime.begin() as connection:
        _scope(connection, customer, user)
        row = connection.execute(
            text(
                "SELECT * FROM copilot.create_suggestion("
                ":customer, :session, :message, :target_kind, NULL, NULL, NULL, NULL, NULL, "
                "NULL, NULL, NULL, CAST(:target_ref AS jsonb), CAST(:body AS jsonb), "
                ":digest, :agent_key)"
            ),
            {
                "customer": customer,
                "session": session_id,
                "message": message_id,
                "target_kind": target_kind,
                "target_ref": json.dumps(
                    target_ref or {"targetKind": "NOTE", "targetId": str(uuid.uuid4())}
                ),
                "body": json.dumps(body or {"text": "0047 note"}),
                "digest": content_digest,
                "agent_key": agent_key,
            },
        ).mappings().one()
    return dict(row)


@pytest.fixture(scope="module")
def migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    engine = create_engine(MIGRATOR_URL)
    _ensure_head(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def runtime() -> Iterator[Engine]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    yield engine
    engine.dispose()


@pytest.fixture
def copilot_db(migrator: Engine) -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _ensure_head(migrator)
    _cleanup(migrator)
    _seed(migrator)
    try:
        yield migrator, runtime
    finally:
        _cleanup(migrator)
        runtime.dispose()


@db
def test_head_is_0047_schema_rls_grants_and_definers(
    copilot_db: tuple[Engine, Engine],
) -> None:
    from app.core.db import assert_unprivileged_runtime_role

    migrator, runtime = copilot_db
    _ensure_head(migrator)
    assert_unprivileged_runtime_role(runtime)
    with migrator.connect() as connection:
        assert _version(migrator) == HEAD_REVISION
        rows = connection.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE oid = ANY (CAST(:tables AS regclass[]))"
            ),
            {"tables": list(TABLES)},
        ).all()
        assert {row[0] for row in rows} == {"sessions", "messages", "suggestions"}
        assert all(row[1] and row[2] for row in rows)

        columns: dict[str, set[str]] = {}
        for table in ("sessions", "messages", "suggestions"):
            columns[table] = {
                row[0]
                for row in connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'copilot' AND table_name = :table"
                    ),
                    {"table": table},
                ).all()
            }
        assert {
            "id", "customer_id", "user_id", "title", "context_kind", "report_id",
            "report_revision_id", "report_digest", "hunt_hypothesis_id", "harness_run_id",
            "onboarding_thread_id", "context_digest", "status", "created_at", "updated_at",
            "last_message_at", "archived_at",
        } <= columns["sessions"]
        assert {
            "id", "customer_id", "session_id", "seq", "role", "author_kind",
            "author_user_id", "agent_key", "agent_definition_id",
            "agent_definition_version", "content", "context_ref", "tool_calls",
            "client_message_id", "created_at",
        } <= columns["messages"]
        assert {
            "id", "customer_id", "session_id", "message_id", "target_kind", "target_run_id",
            "target_hypothesis_id", "target_artifact_id", "target_report_id",
            "target_report_revision_id", "target_report_digest",
            "target_inventory_revision_id", "target_onboarding_thread_id", "target_ref",
            "body", "content_digest", "status", "agent_key", "applied_by", "applied_at",
            "discarded_by", "discarded_at", "result_ref", "created_at",
        } <= columns["suggestions"]

        constraints = {
            row[0]: (row[1], row[2], row[3])
            for row in connection.execute(
                text(
                    "SELECT conname, contype, pg_get_constraintdef(oid), confdeltype "
                    "FROM pg_constraint WHERE connamespace = 'copilot'::regnamespace"
                )
            ).all()
        }
        expected_fks = {
            "fk_copilot_sessions_customer": "customers.organizations",
            "fk_copilot_sessions_user": "identity.users",
            "fk_copilot_sessions_match": "relevance.matches",
            "fk_copilot_sessions_report": "intelligence.report_revisions",
            "fk_copilot_sessions_hypothesis": "hunting.hunt_hypotheses",
            "fk_copilot_sessions_run": "harness.runs",
            "fk_copilot_sessions_thread": "onboarding.chat_threads",
            "fk_copilot_messages_session": "copilot.sessions",
            "fk_copilot_messages_author": "identity.users",
            "fk_copilot_suggestions_session": "copilot.sessions",
            "fk_copilot_suggestions_message": "copilot.messages",
            "fk_copilot_suggestions_run": "harness.runs",
            "fk_copilot_suggestions_hypothesis": "hunting.hunt_hypotheses",
            "fk_copilot_suggestions_artifact": "harness.artifacts",
            "fk_copilot_suggestions_match": "relevance.matches",
            "fk_copilot_suggestions_report": "intelligence.report_revisions",
            "fk_copilot_suggestions_inventory": "customers.inventory_revisions",
            "fk_copilot_suggestions_thread": "onboarding.chat_threads",
            "fk_copilot_suggestions_applied_by": "identity.users",
            "fk_copilot_suggestions_discarded_by": "identity.users",
        }
        for name, target in expected_fks.items():
            assert name in constraints, name
            con_type, definition, delete_action = constraints[name]
            assert con_type == "f", name
            assert target in definition, (name, definition)
            assert delete_action == "r", (name, delete_action)
        for name in (
            "ck_copilot_sessions_context",
            "ck_copilot_sessions_archived",
            "ck_copilot_messages_author",
            "ck_copilot_messages_tool_calls_assistant",
            "ck_copilot_suggestions_decision",
            "ck_copilot_suggestions_target_cols",
        ):
            assert name in constraints and constraints[name][0] == "c", name

        indexes = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = 'copilot'"
                )
            ).all()
        }
        for name in (
            "uq_copilot_sessions_customer_id",
            "uq_copilot_messages_session_seq",
            "uq_copilot_messages_customer_id",
            "uq_copilot_messages_customer_session_id",
            "uq_copilot_messages_client_id",
            "ix_copilot_sessions_owner",
            "ix_copilot_sessions_retention",
            "ix_copilot_messages_session",
            "ix_copilot_suggestions_message",
            "ix_copilot_suggestions_session_status",
        ):
            assert name in indexes, name
        assert (
            connection.execute(
                text("SELECT to_regclass('intelligence.uq_report_revisions_id_digest')")
            ).scalar_one()
            is not None
        )

        policies = {
            row[0]: (row[1], row[2], row[3])
            for row in connection.execute(
                text(
                    "SELECT policyname, tablename, cmd, coalesce(qual, '') || ' | ' || "
                    "coalesce(with_check, '') FROM pg_policies WHERE schemaname = 'copilot'"
                )
            ).all()
        }
        assert set(policies) == {
            "sessions_migrator",
            "sessions_owner",
            "messages_migrator",
            "messages_owner",
            "suggestions_migrator",
            "suggestions_owner",
        }
        assert policies["sessions_owner"][0] == "sessions"
        assert policies["sessions_owner"][1] == "ALL"
        assert "current_customer_ids" in policies["sessions_owner"][2]
        assert "current_user_id" in policies["sessions_owner"][2]
        assert policies["messages_owner"][1] == "SELECT"
        assert "current_user_id" in policies["messages_owner"][2]
        assert policies["suggestions_owner"][1] == "SELECT"
        assert "current_user_id" in policies["suggestions_owner"][2]
        assert policies["messages_migrator"][1] == "ALL"
        assert policies["suggestions_migrator"][1] == "ALL"

        for table in TABLES:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                assert not connection.execute(
                    text("SELECT has_table_privilege('cyberjab_app', :t, :p)"),
                    {"t": table, "p": privilege},
                ).scalar_one(), (table, privilege)
        assert connection.execute(
            text("SELECT has_schema_privilege('cyberjab_app', 'copilot', 'USAGE')")
        ).scalar_one()

        rows = connection.execute(
            text(
                "SELECT p.proname, pg_get_function_identity_arguments(p.oid), "
                "p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner) "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'copilot'"
            )
        ).all()
        functions = {row[0]: row[1:] for row in rows}
        expected_names = {
            "authorized_sessions", "authorized_messages", "authorized_suggestions",
            "create_session", "update_session", "lock_suggestion", "append_message",
            "create_suggestion", "apply_suggestion", "discard_suggestion",
            "guard_message_mutation", "guard_suggestion_mutation", "guard_session_delete",
            "purge_expired",
        }
        assert set(functions) == expected_names
        guard_names = {
            "guard_message_mutation", "guard_suggestion_mutation", "guard_session_delete",
        }
        for name, (_, is_definer, config, owner) in functions.items():
            assert owner == "cyberjab_migrator", name
            assert config is not None and any(
                setting.startswith("search_path=") and setting.endswith("pg_catalog")
                for setting in config
            ), name
            if name in guard_names:
                assert is_definer is False, name
            else:
                assert is_definer is True, name

        for signature in APP_FUNCTIONS:
            assert connection.execute(
                text("SELECT has_function_privilege('cyberjab_app', :f, 'EXECUTE')"),
                {"f": signature},
            ).scalar_one(), signature
        for signature in PRIVATE_FUNCTIONS:
            assert not connection.execute(
                text("SELECT has_function_privilege('cyberjab_app', :f, 'EXECUTE')"),
                {"f": signature},
            ).scalar_one(), signature


@db
def test_session_access_validates_scope_context_and_tenant(
    copilot_db: tuple[Engine, Engine],
) -> None:
    _, runtime = copilot_db
    session_id = _create_session(runtime)
    report_session = _create_session(
        runtime,
        title="0047 report dialog",
        context_kind="REPORT",
        report_id=REPORT_A,
        report_revision_id=REVISION_A,
        report_digest=DIGEST_A,
        context_digest="e" * 64,
    )
    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        visible = connection.execute(
            text(
                "SELECT id, title, context_kind FROM copilot.authorized_sessions("
                ":user, ARRAY[:customer]::uuid[])"
            ),
            {"user": ANALYST_A, "customer": CUSTOMER_A},
        ).all()
        assert {(row[0].hex if hasattr(row[0], "hex") else str(row[0])) for row in visible} >= {
            session_id.hex,
            report_session.hex,
        }
        assert any(row[2] == "REPORT" for row in visible)
        assert not connection.execute(
            text(
                "SELECT count(*) FROM copilot.authorized_sessions("
                ":user, ARRAY[:customer]::uuid[])"
            ),
            {"user": ANALYST_A, "customer": CUSTOMER_B},
        ).scalar_one()
        assert not connection.execute(
            text(
                "SELECT count(*) FROM copilot.authorized_sessions("
                ":user, ARRAY[:customer]::uuid[])"
            ),
            {"user": ANALYST_B, "customer": CUSTOMER_B},
        ).scalar_one()

    with pytest.raises(DBAPIError) as wrong_user, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.create_session(:customer, :user, 'x', 'CLIENT', "
                "NULL::uuid, NULL::uuid, NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, "
                "NULL::text)"
            ),
            {"customer": CUSTOMER_A, "user": ANALYST_B},
        )
    assert _sqlstate(wrong_user.value) == "42501"

    with pytest.raises(DBAPIError) as wrong_customer, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.create_session(:customer, :user, 'x', 'CLIENT', "
                "NULL::uuid, NULL::uuid, NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, "
                "NULL::text)"
            ),
            {"customer": CUSTOMER_B, "user": ANALYST_A},
        )
    assert _sqlstate(wrong_customer.value) == "42501"

    with pytest.raises(DBAPIError) as bad_context, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.create_session(:customer, :user, 'x', 'REPORT', "
                "NULL::uuid, NULL::uuid, NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, "
                "NULL::text)"
            ),
            {"customer": CUSTOMER_A, "user": ANALYST_A},
        )
    assert _sqlstate(bad_context.value) == "23514"

    with pytest.raises(DBAPIError) as foreign_report, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.create_session(:customer, :user, 'x', 'REPORT', "
                "CAST(:report AS uuid), CAST(:revision AS uuid), CAST(:digest AS text), "
                "NULL::uuid, NULL::uuid, NULL::uuid, CAST(:context AS text))"
            ),
            {
                "customer": CUSTOMER_A,
                "user": ANALYST_A,
                "report": REPORT_B,
                "revision": REVISION_B,
                "digest": DIGEST_B,
                "context": "e" * 64,
            },
        )
    assert _sqlstate(foreign_report.value) == "23503"

    with pytest.raises(DBAPIError) as mismatch_digest, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.create_session(:customer, :user, 'x', 'REPORT', "
                "CAST(:report AS uuid), CAST(:revision AS uuid), CAST(:digest AS text), "
                "NULL::uuid, NULL::uuid, NULL::uuid, CAST(:context AS text))"
            ),
            {
                "customer": CUSTOMER_A,
                "user": ANALYST_A,
                "report": REPORT_A,
                "revision": REVISION_A,
                "digest": DIGEST_B,
                "context": "e" * 64,
            },
        )
    assert _sqlstate(mismatch_digest.value) == "23503"

    with pytest.raises(DBAPIError) as direct_select, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(text("SELECT count(*) FROM copilot.sessions"))
    assert _sqlstate(direct_select.value) == "42501"

    with pytest.raises(DBAPIError) as direct_insert, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "INSERT INTO copilot.sessions (customer_id, user_id) "
                "VALUES (:customer, :user)"
            ),
            {"customer": CUSTOMER_A, "user": ANALYST_A},
        )
    assert _sqlstate(direct_insert.value) == "42501"

    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_B, ANALYST_B)
        assert not connection.execute(
            text(
                "SELECT count(*) FROM copilot.authorized_messages("
                ":user, ARRAY[:customer]::uuid[], :session)"
            ),
            {"user": ANALYST_B, "customer": CUSTOMER_B, "session": session_id},
        ).scalar_one()
        assert not connection.execute(
            text(
                "SELECT count(*) FROM copilot.authorized_suggestions("
                ":user, ARRAY[:customer]::uuid[], :session)"
            ),
            {"user": ANALYST_B, "customer": CUSTOMER_B, "session": session_id},
        ).scalar_one()
        assert not connection.execute(
            text(
                "SELECT count(*) FROM copilot.lock_suggestion(:suggestion, :customer)"
            ),
            {"suggestion": uuid.uuid4(), "customer": CUSTOMER_B},
        ).scalar_one()
        updated = connection.execute(
            text(
                "SELECT count(*) FROM copilot.update_session("
                ":customer, :session, 'stolen', NULL, NULL::uuid, NULL::uuid, NULL::text, "
                "NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, false)"
            ),
            {"customer": CUSTOMER_B, "session": session_id},
        ).scalar_one()
        assert updated == 0

    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        updated = connection.execute(
            text(
                "SELECT status, title FROM copilot.update_session("
                ":customer, :session, 'Renamed dialog', NULL, NULL::uuid, NULL::uuid, "
                "NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, false)"
            ),
            {"customer": CUSTOMER_A, "session": session_id},
        ).one()
        assert tuple(updated) == ("OPEN", "Renamed dialog")
        switched = connection.execute(
            text(
                "SELECT context_kind, report_id FROM copilot.update_session("
                ":customer, :session, NULL, 'REPORT', CAST(:report AS uuid), "
                "CAST(:revision AS uuid), CAST(:digest AS text), NULL::uuid, NULL::uuid, "
                "NULL::uuid, CAST(:context AS text), false)"
            ),
            {
                "customer": CUSTOMER_A,
                "session": session_id,
                "report": REPORT_A,
                "revision": REVISION_A,
                "digest": DIGEST_A,
                "context": "c" * 64,
            },
        ).one()
        assert switched[0] == "REPORT"
        assert str(switched[1]) == str(REPORT_A)
        archived = connection.execute(
            text(
                "SELECT status, archived_at FROM copilot.update_session("
                ":customer, :session, NULL, NULL, NULL::uuid, NULL::uuid, NULL::text, "
                "NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, true)"
            ),
            {"customer": CUSTOMER_A, "session": session_id},
        ).one()
        assert archived[0] == "ARCHIVED" and archived[1] is not None
        again = connection.execute(
            text(
                "SELECT status, archived_at FROM copilot.update_session("
                ":customer, :session, NULL, NULL, NULL::uuid, NULL::uuid, NULL::text, "
                "NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, true)"
            ),
            {"customer": CUSTOMER_A, "session": session_id},
        ).one()
        assert again[0] == "ARCHIVED" and again[1] == archived[1]

    with pytest.raises(DBAPIError) as archived_context, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT * FROM copilot.update_session("
                ":customer, :session, NULL, 'CLIENT', NULL::uuid, NULL::uuid, NULL::text, "
                "NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, false)"
            ),
            {"customer": CUSTOMER_A, "session": session_id},
        )
    assert _sqlstate(archived_context.value) == "23514"


@db
def test_messages_suggestions_cas_guards_and_archive(
    copilot_db: tuple[Engine, Engine],
) -> None:
    migrator, runtime = copilot_db
    session_id = _create_session(runtime, title="Новый диалог")
    client_id = uuid.uuid4()
    first = _append_message(
        runtime,
        session_id,
        role="user",
        content="Привет, Copilot",
        author_kind="human",
        author_user_id=ANALYST_A,
        agent_key=None,
        client_message_id=client_id,
    )
    assert first["seq"] == 1 and first["role"] == "user"
    replay = _append_message(
        runtime,
        session_id,
        role="user",
        content="Другое содержимое",
        author_kind="human",
        author_user_id=ANALYST_A,
        agent_key=None,
        client_message_id=client_id,
    )
    assert replay["id"] == first["id"] and replay["seq"] == 1
    tool_calls = [
        {
            "tool": "explain_relevance",
            "toolClass": "READ",
            "verdict": "ALLOW",
            "argsDigest": "1" * 64,
            "resultDigest": "2" * 64,
            "durationMs": 3,
        }
    ]
    second = _append_message(
        runtime,
        session_id,
        role="assistant",
        content="Готово",
        author_kind="agent",
        author_user_id=None,
        agent_key="copilot",
        tool_calls=tool_calls,
    )
    assert second["seq"] == 2 and second["role"] == "assistant"
    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        title = connection.execute(
            text("SELECT title FROM copilot.authorized_sessions(:u, ARRAY[:c]::uuid[])"),
            {"u": ANALYST_A, "c": CUSTOMER_A},
        ).all()
        assert any(row[0] == "Привет, Copilot" for row in title)
        messages = connection.execute(
            text(
                "SELECT id, seq, role FROM copilot.authorized_messages("
                ":u, ARRAY[:c]::uuid[], :s)"
            ),
            {"u": ANALYST_A, "c": CUSTOMER_A, "s": session_id},
        ).all()
        assert [(row[1], row[2]) for row in messages] == [(1, "user"), (2, "assistant")]
    open_session = _create_session(runtime, title="0047 suggestions dialog")
    user_message = _append_message(
        runtime,
        open_session,
        role="user",
        content="Предложи заметку",
        author_kind="human",
        author_user_id=ANALYST_A,
        agent_key=None,
    )
    assistant_message = _append_message(
        runtime,
        open_session,
        role="assistant",
        content="Вот заметка",
        author_kind="agent",
        author_user_id=None,
        agent_key="copilot",
    )
    suggestion = _create_suggestion(runtime, open_session, assistant_message["id"])
    assert suggestion["status"] == "PROPOSED"
    assert suggestion["agent_key"] == "copilot"
    suggestion_id = suggestion["id"]

    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        locked = connection.execute(
            text("SELECT id, status FROM copilot.lock_suggestion(:s, :c)"),
            {"s": suggestion_id, "c": CUSTOMER_A},
        ).one()
        assert str(locked[0]) == str(suggestion_id) and locked[1] == "PROPOSED"

    with pytest.raises(DBAPIError) as user_message_suggestion, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT * FROM copilot.create_suggestion("
                ":c, :s, :m, 'NOTE', NULL::uuid, NULL::uuid, NULL::uuid, NULL::uuid, "
                "NULL::uuid, NULL::text, NULL::uuid, NULL::uuid, '{}'::jsonb, '{}'::jsonb, "
                ":d, 'copilot')"
            ),
            {
                "c": CUSTOMER_A,
                "s": open_session,
                "m": user_message["id"],
                "d": "f" * 64,
            },
        )
    assert _sqlstate(user_message_suggestion.value) == "23514"

    with pytest.raises(DBAPIError) as wrong_digest, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.apply_suggestion(:s, :d, '{\"kind\":\"AUDIT_NOTE\"}'::jsonb)"
            ),
            {"s": suggestion_id, "d": "0" * 64},
        )
    assert _sqlstate(wrong_digest.value) == "40001"

    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        applied = connection.execute(
            text(
                "SELECT status, applied_by, applied_at, result_ref "
                "FROM copilot.apply_suggestion(:s, :d, '{\"kind\":\"AUDIT_NOTE\"}'::jsonb)"
            ),
            {"s": suggestion_id, "d": "f" * 64},
        ).one()
        assert applied[0] == "APPLIED"
        assert str(applied[1]) == str(ANALYST_A)
        assert applied[2] is not None and applied[3] is not None

    with pytest.raises(DBAPIError) as repeat_apply, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.apply_suggestion(:s, :d, '{\"kind\":\"AUDIT_NOTE\"}'::jsonb)"
            ),
            {"s": suggestion_id, "d": "f" * 64},
        )
    assert _sqlstate(repeat_apply.value) == "40001"

    second_suggestion = _create_suggestion(
        runtime, open_session, assistant_message["id"], content_digest="1" * 64
    )
    with pytest.raises(DBAPIError) as stale_discard, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text("SELECT copilot.discard_suggestion(:s, :d)"),
            {"s": second_suggestion["id"], "d": "2" * 64},
        )
    assert _sqlstate(stale_discard.value) == "40001"
    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        discarded = connection.execute(
            text(
                "SELECT status, discarded_by, discarded_at "
                "FROM copilot.discard_suggestion(:s, :d)"
            ),
            {"s": second_suggestion["id"], "d": "1" * 64},
        ).one()
        assert discarded[0] == "DISCARDED"
        assert str(discarded[1]) == str(ANALYST_A) and discarded[2] is not None
    with pytest.raises(DBAPIError) as repeat_discard, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text("SELECT copilot.discard_suggestion(:s, :d)"),
            {"s": second_suggestion["id"], "d": "1" * 64},
        )
    assert _sqlstate(repeat_discard.value) == "40001"

    with pytest.raises(DBAPIError) as message_update, migrator.begin() as connection:
        connection.execute(
            text("UPDATE copilot.messages SET content = 'tampered' WHERE id = :id"),
            {"id": assistant_message["id"]},
        )
    assert _sqlstate(message_update.value) == "42501"
    with pytest.raises(DBAPIError) as message_delete, migrator.begin() as connection:
        connection.execute(
            text("DELETE FROM copilot.messages WHERE id = :id"),
            {"id": assistant_message["id"]},
        )
    assert _sqlstate(message_delete.value) == "42501"
    with pytest.raises(DBAPIError) as suggestion_update, migrator.begin() as connection:
        connection.execute(
            text("UPDATE copilot.suggestions SET status = 'SUPERSEDED' WHERE id = :id"),
            {"id": second_suggestion["id"]},
        )
    assert _sqlstate(suggestion_update.value) == "42501"
    with pytest.raises(DBAPIError) as immutable_body, migrator.begin() as connection:
        connection.execute(text("SELECT set_config('app.copilot_suggestion_cas', 'true', true)"))
        connection.execute(
            text("UPDATE copilot.suggestions SET body = '{}'::jsonb WHERE id = :id"),
            {"id": suggestion_id},
        )
    assert _sqlstate(immutable_body.value) == "42501"
    with pytest.raises(DBAPIError) as suggestion_delete, migrator.begin() as connection:
        connection.execute(
            text("DELETE FROM copilot.suggestions WHERE id = :id"),
            {"id": second_suggestion["id"]},
        )
    assert _sqlstate(suggestion_delete.value) == "42501"

    archived = _create_session(runtime, title="0047 archived dialog")
    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT copilot.update_session(:c, :s, NULL, NULL, NULL::uuid, NULL::uuid, "
                "NULL::text, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, true)"
            ),
            {"c": CUSTOMER_A, "s": archived},
        )
    with pytest.raises(DBAPIError) as archived_message, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "SELECT * FROM copilot.append_message("
                ":c, :s, 'user', 'human', CAST(:u AS uuid), NULL::text, NULL::uuid, "
                "NULL::integer, 'x', '{\"kind\":\"CLIENT\"}'::jsonb, '[]'::jsonb, NULL::uuid)"
            ),
            {"c": CUSTOMER_A, "s": archived, "u": ANALYST_A},
        )
    assert _sqlstate(archived_message.value) == "23514"


@db
def test_purge_expired_deletes_in_order_and_requires_owner(
    copilot_db: tuple[Engine, Engine],
) -> None:
    migrator, runtime = copilot_db
    session_ids: list[uuid.UUID] = []
    for index in range(2):
        session_id = _create_session(runtime, title=f"0047 purge dialog {index}")
        session_ids.append(session_id)
        _append_message(
            runtime,
            session_id,
            role="user",
            content=f"old message {index}",
            author_kind="human",
            author_user_id=ANALYST_A,
            agent_key=None,
        )
        assistant = _append_message(
            runtime,
            session_id,
            role="assistant",
            content="old answer",
            author_kind="agent",
            author_user_id=None,
            agent_key="copilot",
        )
        if index == 0:
            _create_suggestion(runtime, session_id, assistant["id"], content_digest="9" * 64)
    with migrator.begin() as connection:
        connection.execute(
            text(
                "UPDATE copilot.sessions SET last_message_at = '2000-01-01T00:00:00Z' "
                "WHERE id = :id"
            ),
            {"id": session_ids[0]},
        )
        connection.execute(
            text(
                "UPDATE copilot.sessions SET last_message_at = '2000-01-02T00:00:00Z' "
                "WHERE id = :id"
            ),
            {"id": session_ids[1]},
        )

    with pytest.raises(DBAPIError) as app_purge, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text("SELECT * FROM copilot.purge_expired('2001-01-01'::timestamptz, 100)")
        )
    assert _sqlstate(app_purge.value) == "42501"

    with pytest.raises(DBAPIError) as bad_limit, migrator.begin() as connection:
        connection.execute(
            text("SELECT * FROM copilot.purge_expired('2001-01-01'::timestamptz, 1001)")
        )
    assert _sqlstate(bad_limit.value) == "23514"

    with migrator.begin() as connection:
        first = connection.execute(
            text("SELECT * FROM copilot.purge_expired('2001-01-01'::timestamptz, 1)")
        ).one()
        assert tuple(first) == (1, 2, 1)
        left = connection.execute(
            text("SELECT count(*) FROM copilot.sessions WHERE id = ANY (CAST(:ids AS uuid[]))"),
            {"ids": [str(session_id) for session_id in session_ids]},
        ).scalar_one()
        assert left == 1
    with migrator.begin() as connection:
        second = connection.execute(
            text("SELECT * FROM copilot.purge_expired('2001-01-01'::timestamptz, 100)")
        ).one()
        assert tuple(second) == (1, 2, 0)
    with migrator.begin() as connection:
        third = connection.execute(
            text("SELECT * FROM copilot.purge_expired('2001-01-01'::timestamptz, 100)")
        ).one()
        assert tuple(third) == (0, 0, 0)
        for table in ("suggestions", "messages", "sessions"):
            column = "id" if table == "sessions" else "session_id"
            assert (
                connection.execute(
                    text(
                        f"SELECT count(*) FROM copilot.{table} "
                        f"WHERE {column} = ANY (CAST(:ids AS uuid[]))"
                    ),
                    {"ids": [str(session_id) for session_id in session_ids]},
                ).scalar_one()
                == 0
            ), table


@db
def test_owner_waiver_is_required_to_drop_copilot_objects(
    copilot_db: tuple[Engine, Engine],
) -> None:
    migrator, runtime = copilot_db
    session_id = _create_session(runtime, title="0047 waiver dialog")
    _append_message(
        runtime,
        session_id,
        role="user",
        content="keep me",
        author_kind="human",
        author_user_id=ANALYST_A,
        agent_key=None,
    )
    refused = _alembic("downgrade", PREVIOUS_REVISION)
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, output
    assert GUARD_MESSAGE in output
    assert _version(migrator) == HEAD_REVISION
    with migrator.connect() as connection:
        assert (
            connection.execute(text("SELECT to_regclass('copilot.sessions')")).scalar_one()
            is not None
        )

    waived = _alembic("downgrade", PREVIOUS_REVISION, waiver=True)
    assert waived.returncode == 0, waived.stdout + waived.stderr
    assert _version(migrator) == PREVIOUS_REVISION
    with migrator.connect() as connection:
        assert (
            connection.execute(text("SELECT to_regclass('copilot.sessions')")).scalar_one()
            is None
        )
        assert connection.execute(text("SELECT to_regclass('copilot')")).scalar_one() is None

    restored = _alembic("upgrade", "head")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert _version(migrator) == HEAD_REVISION
    with migrator.connect() as connection:
        assert (
            connection.execute(text("SELECT to_regclass('copilot.sessions')")).scalar_one()
            is not None
        )
