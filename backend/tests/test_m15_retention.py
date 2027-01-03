"""M15-05b: migration 0051, raw-log retention and tenant-scoped shared memory.

Pure tests pin the migration contract, the untouched 0001-0050 chain, the
forbidden-file boundary and the repository-wide head pin to 0051. Database tests
run against the disposable test database and skip when its URLs are unset; they
prove the retention columns/constraints, the redaction-only guard, the owner-only
cleanup that keeps structure/digest/audit, the tenant-scoped cleanup audit, the
tenant-scoped shared-memory read and the downgrade guard/waiver round-trip.
"""

from __future__ import annotations

import os
import re
import subprocess
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
MIGRATION = BACKEND_DIR / "alembic" / "versions" / "0051_m15_05b_retention.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0051"
PREVIOUS_REVISION = "0050"
BASE_COMMIT = "b84ef3c"
GUARD_MESSAGE = "0051 downgrade drops redacted raw-log payloads"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000161a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000161b00")
USER_A = uuid.UUID("00000000-0000-4000-8000-000000161a01")
USER_B = uuid.UUID("00000000-0000-4000-8000-000000161b01")
THREAD_A = uuid.UUID("00000000-0000-4000-8000-000000161a11")
THREAD_B = uuid.UUID("00000000-0000-4000-8000-000000161b11")
MSG_A1 = uuid.UUID("00000000-0000-4000-8000-000000161a21")
MSG_A2 = uuid.UUID("00000000-0000-4000-8000-000000161a22")
MSG_B1 = uuid.UUID("00000000-0000-4000-8000-000000161b21")
MSG_B2 = uuid.UUID("00000000-0000-4000-8000-000000161b22")
UP_EXPIRED_A = uuid.UUID("00000000-0000-4000-8000-000000161a31")
UP_LIVE_A = uuid.UUID("00000000-0000-4000-8000-000000161a32")
UP_EXPIRED_B = uuid.UUID("00000000-0000-4000-8000-000000161b31")
UP_LIVE_B = uuid.UUID("00000000-0000-4000-8000-000000161b32")
MEM_A = uuid.UUID("00000000-0000-4000-8000-000000161a41")
MEM_B = uuid.UUID("00000000-0000-4000-8000-000000161b41")
MEM_SHARED = uuid.UUID("00000000-0000-4000-8000-000000161c41")
MEM_EXPIRED_A = uuid.UUID("00000000-0000-4000-8000-000000161a42")

SCOPE_KEY = "m15-05b-test-scope"

db = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATOR_URL),
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _git(*arguments: str) -> str:
    result = subprocess.run(
        ["git", *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


# --- pure: migration contract, untouched chain, boundary, head pin ----------


def test_migration_is_linear_after_0050() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert re.search(r'^revision = "0051"$', source, re.MULTILINE)
    assert re.search(r'^down_revision = "0050"$', source, re.MULTILINE)
    assert "memory.authorized_history" in source
    assert "onboarding.cleanup_expired_payloads" in source


def test_migrations_0001_to_0050_are_untouched() -> None:
    changed = [
        line
        for line in _git(
            "diff", "--name-only", BASE_COMMIT, "--", "backend/alembic/versions"
        ).splitlines()
        if line.strip()
    ]
    assert all(Path(path).name.startswith("0051") for path in changed), changed


def test_forbidden_files_are_untouched() -> None:
    forbidden = [
        "backend/app/modules/harness",
        "backend/app/modules/multiagent",
        "backend/app/modules/hunting/contracts.py",
        "contracts/operator/openapi.json",
        "apps/analyst-web/src/api/generated.ts",
    ]
    changed = _git("diff", "--name-only", BASE_COMMIT, "--", *forbidden).splitlines()
    assert not [line for line in changed if line.strip()], changed


def test_no_active_head_pin_still_says_0050() -> None:
    pinned: list[tuple[Path, int, str]] = []
    candidates: list[Path] = sorted((BACKEND_DIR / "tests").glob("*.py"))
    candidates += [
        REPO_ROOT / "scripts" / "test.ps1",
        REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs",
        REPO_ROOT / ".github" / "workflows" / "ci.yml",
    ]
    pattern = re.compile(
        r'HEAD_REVISION\s*=\s*"0050"'
        r'|EXPECTED_HEAD[^\n]*["\']0050["\']'
        r'|\?\?\s*["\']0050["\']'
        r'|_version\([^)]*\)\s*[!=]=\s*"0050"'
    )
    this_file = Path(__file__).resolve()
    for path in candidates:
        if not path.exists() or path.resolve() == this_file:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                pinned.append((path, number, line.strip()))
    assert not pinned, f"stale 0050 head pins: {pinned}"


def test_gate_and_ci_pin_0051_and_list_the_new_probes() -> None:
    gate = (REPO_ROOT / "scripts" / "test.ps1").read_text(encoding="utf-8")
    for probe in (
        "0051_retention_seed.sql",
        "0051_retention_probe.sql",
        "0051_retention_cleanup.sql",
    ):
        assert probe in gate
    assert "EXPECTED_HEAD = '0051'" in gate
    prepare = (REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs").read_text(encoding="utf-8")
    assert 'process.env.EXPECTED_HEAD ?? "0051"' in prepare
    assert "app.allow_m15_05b_drop=true" in prepare
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'EXPECTED_HEAD: "0051"' in ci
    assert "app.allow_m15_05b_drop=true" in ci


def test_sql_seed_head_pins_accept_0051() -> None:
    sql = BACKEND_DIR / "tests" / "sql"
    for name in (
        "0042_tenant_report_seed.sql",
        "0043_agent_control_seed.sql",
        "0044_hunt_seed.sql",
        "0045_harness_seed.sql",
        "0046_hunt_report_seed.sql",
        "0047_copilot_seed.sql",
        "0048_intel_notification_seed.sql",
        "0049_multiagent_seed.sql",
        "0050_sync_seed.sql",
    ):
        source = (sql / name).read_text(encoding="utf-8")
        assert "'0051'" in source, f"{name} does not accept the 0051 head"


# --- database: schema, cleanup, memory scope, downgrade guard ---------------


@pytest.fixture(scope="module")
def migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    _ensure_head(engine)
    yield engine
    engine.dispose()


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _alembic(*arguments: str, waiver: bool = False) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    if waiver:
        environment["PGOPTIONS"] = "-c app.allow_m15_05b_drop=true"
    return subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _ensure_head(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == HEAD_REVISION


def _seed(engine: Engine) -> None:
    now = datetime.now(UTC)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, '0051 test A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['0051-synthetic'], 'qradar'), "
                "(:b, '0051 test B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['0051-synthetic'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                "VALUES (:a, '0051-a@example.test', '0051 A', true), "
                "(:b, '0051-b@example.test', '0051 B', true) ON CONFLICT DO NOTHING"
            ),
            {"a": USER_A, "b": USER_B},
        )
        connection.execute(
            text(
                "INSERT INTO onboarding.chat_threads "
                "(id, customer_id, title, scope_key, created_by) VALUES "
                "(:ta, :a, '0051 thread A', '0051-a', :ua), "
                "(:tb, :b, '0051 thread B', '0051-b', :ub) ON CONFLICT DO NOTHING"
            ),
            {
                "ta": THREAD_A,
                "tb": THREAD_B,
                "a": CUSTOMER_A,
                "b": CUSTOMER_B,
                "ua": USER_A,
                "ub": USER_B,
            },
        )
        for message, thread, customer, user in (
            (MSG_A1, THREAD_A, CUSTOMER_A, USER_A),
            (MSG_A2, THREAD_A, CUSTOMER_A, USER_A),
            (MSG_B1, THREAD_B, CUSTOMER_B, USER_B),
            (MSG_B2, THREAD_B, CUSTOMER_B, USER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO onboarding.chat_messages "
                    "(id, customer_id, thread_id, role, content, created_by) "
                    "VALUES (:m, :c, :t, 'user', '0051 message', :u) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"m": message, "c": customer, "t": thread, "u": user},
            )
        for upload, thread, message, customer, user, digest, expired in (
            (UP_EXPIRED_A, THREAD_A, MSG_A1, CUSTOMER_A, USER_A, "a", True),
            (UP_LIVE_A, THREAD_A, MSG_A2, CUSTOMER_A, USER_A, "b", False),
            (UP_EXPIRED_B, THREAD_B, MSG_B1, CUSTOMER_B, USER_B, "c", True),
            (UP_LIVE_B, THREAD_B, MSG_B2, CUSTOMER_B, USER_B, "d", False),
        ):
            connection.execute(
                text(
                    "INSERT INTO onboarding.uploaded_files ("
                    "id, customer_id, thread_id, message_id, filename, "
                    "content_type, size_bytes, digest, storage_ref, payload, "
                    "created_by, retention_until) VALUES ("
                    ":u, :c, :t, :m, 'log.txt', 'text/plain', 16, :d, "
                    "'onboarding://test', decode(repeat('ab', 16), 'hex'), :by, "
                    "now() + (:days * interval '1 day')) ON CONFLICT DO NOTHING"
                ),
                {
                    "u": upload,
                    "c": customer,
                    "t": thread,
                    "m": message,
                    "d": digest * 64,
                    "by": user,
                    "days": -1 if expired else 100,
                },
            )

    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE memory.records DISABLE TRIGGER trg_memory_records_entity")
        )
        for record, customer, entity_type, entity_id, revision_id, epistemic in (
            (
                MEM_A,
                CUSTOMER_A,
                "HYPOTHESIS",
                "00000000-0000-4000-8000-000000161a51",
                "00000000-0000-4000-8000-000000161a52",
                "OBSERVATION",
            ),
            (
                MEM_B,
                CUSTOMER_B,
                "HYPOTHESIS",
                "00000000-0000-4000-8000-000000161b51",
                "00000000-0000-4000-8000-000000161b52",
                "OBSERVATION",
            ),
            (
                MEM_SHARED,
                None,
                "CLAIM",
                "00000000-0000-4000-8000-000000161c51",
                "00000000-0000-4000-8000-000000161c52",
                "SOURCE_ASSERTION",
            ),
            (
                MEM_EXPIRED_A,
                CUSTOMER_A,
                "HYPOTHESIS",
                "00000000-0000-4000-8000-000000161a53",
                "00000000-0000-4000-8000-000000161a54",
                "DECISION",
            ),
        ):
            connection.execute(
                text(
                    "INSERT INTO memory.records ("
                    "id, customer_id, entity_type, entity_id, revision_id, "
                    "source_refs, epistemic_class, status, scope_key, "
                    "content_digest, statement, uncertainty, rationale, "
                    "occurred_at, retention_until) VALUES ("
                    ":id, :c, :et, :eid, :rid, "
                    "jsonb_build_array(jsonb_build_object("
                    "'entity', CAST(:etj AS text), 'revisionId', CAST(:ridj AS text), "
                    "'digest', CAST(:digestj AS text))), "
                    ":ec, 'ACCEPTED', :scope, :digest, '0051 memory', 'LOW', "
                    "'0051 synthetic', now() - interval '10 years', :until) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": record,
                    "c": customer,
                    "et": entity_type,
                    "eid": uuid.UUID(entity_id),
                    "rid": uuid.UUID(revision_id),
                    "digest": "e" * 64,
                    "etj": entity_type,
                    "ridj": str(revision_id),
                    "digestj": "e" * 64,
                    "ec": epistemic,
                    "scope": SCOPE_KEY,
                    "until": (
                        now - timedelta(days=1)
                        if record == MEM_EXPIRED_A
                        else now + timedelta(days=1826)
                    ),
                },
            )
        connection.execute(
            text("ALTER TABLE memory.records ENABLE TRIGGER trg_memory_records_entity")
        )


def _cleanup(engine: Engine) -> None:
    triggers = (
        ("onboarding", "uploaded_files", "trg_onboarding_uploaded_files_mutation"),
        (
            "onboarding",
            "payload_cleanup_events",
            "trg_onboarding_payload_cleanup_events_immutable",
        ),
        ("onboarding", "chat_messages", "trg_onboarding_chat_messages_immutable"),
        ("onboarding", "chat_threads", "trg_onboarding_chat_threads_immutable"),
        ("memory", "records", "trg_memory_records_immutable"),
    )
    with engine.begin() as connection:
        for schema, table, trigger in triggers:
            connection.execute(
                text(f"ALTER TABLE {schema}.{table} DISABLE TRIGGER {trigger}")
            )
        params = {"a": CUSTOMER_A, "b": CUSTOMER_B}
        connection.execute(
            text(
                "DELETE FROM onboarding.payload_cleanup_events "
                "WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM onboarding.uploaded_files WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM onboarding.chat_messages WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM onboarding.chat_threads WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM memory.records WHERE customer_id IN (:a, :b) "
                "OR id = :shared"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B, "shared": MEM_SHARED},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:a, :b)"),
            {"a": USER_A, "b": USER_B},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for schema, table, trigger in triggers:
            connection.execute(
                text(f"ALTER TABLE {schema}.{table} ENABLE TRIGGER {trigger}")
            )


@pytest.fixture
def seeded(migrator: Engine) -> Iterator[Engine]:
    _cleanup(migrator)
    _seed(migrator)
    try:
        yield migrator
    finally:
        _cleanup(migrator)


@db
def test_db_schema_rls_grants_and_definers(migrator: Engine) -> None:
    with migrator.connect() as connection:
        assert connection.execute(
            text("SELECT to_regclass('onboarding.payload_cleanup_events')")
        ).scalar() is not None
        assert connection.execute(
            text(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
                "WHERE oid = 'onboarding.payload_cleanup_events'::regclass"
            )
        ).scalar() is True
        assert connection.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema='onboarding' AND table_name='uploaded_files' "
                "AND column_name IN ('payload','payload_cleared_at') "
                "ORDER BY column_name"
            )
        ).scalars().all() == ["YES", "YES"]
        assert connection.execute(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema='onboarding' AND table_name='uploaded_files' "
                "AND column_name='retention_until'"
            )
        ).scalar() == "NO"
        assert connection.execute(
            text(
                "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='onboarding' AND c.relname='uploaded_files' "
                "AND t.tgname='trg_onboarding_uploaded_files_mutation' "
                "AND t.tgenabled='O'"
            )
        ).scalar_one() == 1
        assert connection.execute(
            text(
                "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='onboarding' AND c.relname='uploaded_files' "
                "AND t.tgname='trg_onboarding_uploaded_files_immutable'"
            )
        ).scalar_one() == 0
        assert connection.execute(
            text(
                "SELECT pg_get_functiondef("
                "'memory.authorized_history(text, uuid[])'::regprocedure) "
                "LIKE '%current_customer_ids%'"
            )
        ).scalar() is True
        assert connection.execute(
            text(
                "SELECT has_function_privilege('cyberjab_app', "
                "'onboarding.cleanup_expired_payloads(timestamptz, integer)', "
                "'EXECUTE')"
            )
        ).scalar() is False


@db
def test_db_cleanup_preserves_structure_digest_and_audit(seeded: Engine) -> None:
    with seeded.begin() as connection:
        cleared = connection.execute(
            text("SELECT rows_cleared FROM onboarding.cleanup_expired_payloads(now(), 100)")
        ).scalar_one()
        assert cleared == 2

        redacted = connection.execute(
            text(
                "SELECT payload, payload_cleared_at, size_bytes, digest, storage_ref, "
                "created_by FROM onboarding.uploaded_files WHERE id = :id"
            ),
            {"id": UP_EXPIRED_A},
        ).one()
        assert redacted.payload is None
        assert redacted.payload_cleared_at is not None
        assert redacted.size_bytes == 16
        assert len(redacted.digest) == 64
        assert redacted.storage_ref == "onboarding://test"
        assert redacted.created_by == USER_A

        live = connection.execute(
            text(
                "SELECT payload, payload_cleared_at FROM onboarding.uploaded_files "
                "WHERE id = :id"
            ),
            {"id": UP_LIVE_A},
        ).one()
        assert live.payload is not None
        assert live.payload_cleared_at is None

        audit = connection.execute(
            text(
                "SELECT upload_id, digest, size_bytes FROM "
                "onboarding.payload_cleanup_events WHERE customer_id = :c ORDER BY upload_id"
            ),
            {"c": CUSTOMER_A},
        ).all()
        assert [row.upload_id for row in audit] == [UP_EXPIRED_A]
        assert audit[0].size_bytes == 16

        # The runtime role never redacts; the guard refuses the owner too,
        # unless the transaction-local waiver is set by the definer.
        with pytest.raises(DBAPIError):
            connection.execute(
                text("UPDATE onboarding.uploaded_files SET payload = NULL WHERE id = :id"),
                {"id": UP_LIVE_A},
            )


@db
def test_db_memory_read_is_tenant_scoped_and_retention_filtered(seeded: Engine) -> None:
    with seeded.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(CUSTOMER_A)},
        )
        own = connection.execute(
            text(
                "SELECT id, customer_id FROM memory.authorized_history("
                ":scope, CAST(:ids AS uuid[]))"
            ),
            {"scope": SCOPE_KEY, "ids": "{" + str(CUSTOMER_A) + "}"},
        ).all()
        assert {row.id for row in own} == {MEM_A, MEM_SHARED}
        assert all(
            row.customer_id in (CUSTOMER_A, None) for row in own
        )

        forged = connection.execute(
            text(
                "SELECT id FROM memory.authorized_history("
                ":scope, CAST(:ids AS uuid[]))"
            ),
            {
                "scope": SCOPE_KEY,
                "ids": "{" + str(CUSTOMER_A) + "," + str(CUSTOMER_B) + "}",
            },
        ).all()
        assert {row.id for row in forged} == {MEM_A, MEM_SHARED}

        other = connection.execute(
            text(
                "SELECT id FROM memory.authorized_history("
                ":scope, CAST(:ids AS uuid[]))"
            ),
            {"scope": SCOPE_KEY, "ids": "{" + str(CUSTOMER_B) + "}"},
        ).all()
        assert {row.id for row in other} == {MEM_SHARED}


@db
def test_db_downgrade_guard_requires_a_waiver(seeded: Engine) -> None:
    with seeded.begin() as connection:
        connection.execute(
            text("SELECT rows_cleared FROM onboarding.cleanup_expired_payloads(now(), 100)")
        )
    try:
        refused = _alembic("downgrade", "-1")
        assert refused.returncode != 0, refused.stdout + refused.stderr
        assert GUARD_MESSAGE in (refused.stdout + refused.stderr)
        assert _version(seeded) == HEAD_REVISION

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(seeded) == PREVIOUS_REVISION
    finally:
        restored = _alembic("upgrade", "head")
        assert restored.returncode == 0, restored.stdout + restored.stderr
    assert _version(seeded) == HEAD_REVISION
