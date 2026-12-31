"""M9-02: the 0043 agent-control schema, its guard and the head pins.

The pure tests pin the migration contract and the repository-wide head pin.
The database tests run against the disposable test database and skip when its
URLs are unset; they prove the RLS/definer surface, the raw-key refusal and the
owner-waived downgrade.
"""

from __future__ import annotations

import os
import re
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
MIGRATION = BACKEND_DIR / "alembic" / "versions" / "0043_m9_agent_control.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0049"
GUARD_REVISION = "0043"
GUARD_MESSAGE = "0043 downgrade drops the M9 agent control objects"
TABLES = ("agents.agent_sessions", "agents.analyst_keys", "agents.agent_enabled")
FUNCTIONS = (
    "authorized_sessions",
    "insert_session_for_run",
    "authorized_analyst_keys",
    "upsert_analyst_key",
    "authorized_agent_enabled",
    "set_agent_enabled",
)

CUSTOMER = uuid.UUID("00000000-0000-4000-8000-000000094a00")
USER = uuid.UUID("00000000-0000-4000-8000-000000094a01")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


# --- pure: migration contract and head pins ---------------------------------


def test_migration_chain_is_additive() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0043"' in source
    assert 'down_revision = "0042"' in source
    # No definition version is rewritten or extended.
    assert "ADD COLUMN" not in source
    assert "UPDATE agents.agent_definitions" not in source
    assert "INSERT INTO agents.agent_runs" not in source
    # The widened role list keeps every 0037 role.
    for role in (
        "intel_ingest_triager",
        "field_onboarding",
        "hypothesis_generator",
        "hunt_planner",
        "log_parser",
        "field_mapper",
    ):
        assert f'"{role}"' in source


def test_rls_functions_and_immutability_are_declared() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert "TABLES = (SESSIONS, ANALYST_KEYS, AGENT_ENABLED)" in source
    assert "ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in source
    assert "ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in source
    assert "SET search_path = pg_catalog" in source
    assert "SECURITY DEFINER" in source
    assert "trg_{SESSIONS.replace('.', '_')}_immutable" in source
    assert "app.forbid_mutation()" in source
    # The raw key is refused by a CHECK, never stored.
    assert "'^vault://[A-Za-z0-9._/-]+$'" in source
    assert "char_length(api_key_ref) <= 300" in source


def test_downgrade_guard_is_the_first_statement() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    downgrade = source[source.index("def downgrade") :]
    assert downgrade.index("app.allow_m9_drop") < downgrade.index("DROP FUNCTION")
    assert downgrade.index("app.allow_m9_drop") < downgrade.index("DROP TABLE")
    assert downgrade.index("app.allow_m9_drop") < downgrade.index(
        "ck_agents_definitions_role"
    )


def test_no_head_pin_still_says_0044() -> None:
    pinned: list[tuple[Path, int, str]] = []
    candidates: list[Path] = sorted((BACKEND_DIR / "tests").glob("*.py"))
    candidates += [
        REPO_ROOT / "scripts" / "test.ps1",
        REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs",
        REPO_ROOT / ".github" / "workflows" / "ci.yml",
    ]
    pattern = re.compile(r'HEAD_REVISION\s*=\s*"0044"|EXPECTED_HEAD[^\n]*["\']0044["\']|'
                         r'\?\?\s*["\']0044["\']|_version\([^)]*\)\s*==\s*"0044"')
    for path in candidates:
        if not path.exists() or path == Path(__file__).resolve():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                pinned.append((path, number, line.strip()))
    assert not pinned, f"stale 0044 head pins: {pinned}"


# --- database harness -------------------------------------------------------


def _alembic_environment() -> dict[str, str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    environment["PGOPTIONS"] = "-c app.allow_m11_drop=true"
    return environment


def _alembic(*arguments: str, waiver: bool = False) -> subprocess.CompletedProcess[str]:
    environment = _alembic_environment()
    if waiver:
        environment["PGOPTIONS"] = (
            "-c app.allow_m9_drop=true -c app.allow_m11_drop=true"
        )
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


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


def _seed_identity(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:id, '0043 schema probe', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": CUSTOMER},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users "
                "(id, email, display_name, is_synthetic) VALUES "
                "(:id, '0043-schema-probe@example.test', '0043 probe', true) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": USER},
        )


def _reset_identity(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM agents.analyst_keys WHERE customer_id = :c"),
            {"c": CUSTOMER},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = :id"), {"id": USER}
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :id"),
            {"id": CUSTOMER},
        )


def _table_exists(engine: Engine, name: str) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(text(f"SELECT to_regclass('{name}')")).scalar_one()
            is not None
        )


# --- database: schema surface ----------------------------------------------


@db
def test_head_is_0045_and_rls_is_enabled_and_forced(migrator_engine: Engine) -> None:
    _ensure_head(migrator_engine)
    with migrator_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE oid IN ('agents.agent_sessions'::regclass, "
                "'agents.analyst_keys'::regclass, "
                "'agents.agent_enabled'::regclass)"
            )
        ).all()
    assert {row[0] for row in rows} == {"agent_sessions", "analyst_keys", "agent_enabled"}
    assert all(row[1] and row[2] for row in rows)


@db
def test_projections_are_security_definer_with_a_fixed_search_path(
    migrator_engine: Engine,
) -> None:
    _ensure_head(migrator_engine)
    with migrator_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT proname, prosecdef, proconfig FROM pg_proc "
                "WHERE proname = ANY (:names)"
            ),
            {"names": list(FUNCTIONS)},
        ).all()
    assert {row[0] for row in rows} == set(FUNCTIONS)
    for name, is_definer, config in rows:
        assert is_definer, name
        assert config is not None and "search_path=pg_catalog" in config, name


@db
def test_the_app_role_has_no_direct_table_privilege(migrator_engine: Engine) -> None:
    _ensure_head(migrator_engine)
    with migrator_engine.connect() as connection:
        for table in TABLES:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                allowed = connection.execute(
                    text("SELECT has_table_privilege('cyberjab_app', :t, :p)"),
                    {"t": table, "p": privilege},
                ).scalar_one()
                assert allowed is False, f"{table} grants {privilege} to cyberjab_app"


@db
def test_the_database_refuses_a_raw_api_key(migrator_engine: Engine) -> None:
    _ensure_head(migrator_engine)
    _seed_identity(migrator_engine)
    try:
        with pytest.raises(DBAPIError), migrator_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO agents.analyst_keys "
                    "(customer_id, user_id, api_key_ref) VALUES "
                    "(:c, :u, 'sk-live-0043-raw-key')"
                ),
                {"c": CUSTOMER, "u": USER},
            )
        # A conforming ref with an empty path is refused too.
        with pytest.raises(DBAPIError), migrator_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO agents.analyst_keys "
                    "(customer_id, user_id, api_key_ref) VALUES "
                    "(:c, :u, 'vault://')"
                ),
                {"c": CUSTOMER, "u": USER},
            )
        with migrator_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO agents.analyst_keys "
                    "(customer_id, user_id, api_key_ref) VALUES "
                    "(:c, :u, 'vault://vault-0043/analyst/cloud-llm')"
                ),
                {"c": CUSTOMER, "u": USER},
            )
            stored = connection.execute(
                text(
                    "SELECT api_key_ref FROM agents.analyst_keys "
                    "WHERE customer_id = :c AND user_id = :u"
                ),
                {"c": CUSTOMER, "u": USER},
            ).scalar_one()
        assert stored == "vault://vault-0043/analyst/cloud-llm"
    finally:
        _reset_identity(migrator_engine)


# --- database: downgrade guard ---------------------------------------------


@db
def test_the_owner_waiver_is_required_to_drop_the_m9_objects(
    migrator_engine: Engine,
) -> None:
    _ensure_head(migrator_engine)
    # Stand on 0043 so `downgrade -1` exercises the 0043 guard, not 0044/0045.
    if _version(migrator_engine) == HEAD_REVISION:
        stepped = _alembic("downgrade", GUARD_REVISION)
        assert stepped.returncode == 0, stepped.stdout + stepped.stderr
    assert _version(migrator_engine) == GUARD_REVISION
    _seed_identity(migrator_engine)
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO agents.analyst_keys "
                "(customer_id, user_id, api_key_ref) VALUES "
                "(:c, :u, 'vault://vault-0043/guard/cloud-llm')"
            ),
            {"c": CUSTOMER, "u": USER},
        )
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_REVISION
        assert _table_exists(migrator_engine, "agents.analyst_keys")

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) == "0042"
        for table in TABLES:
            assert not _table_exists(migrator_engine, table)
        # The 0037 role CHECK is restored without rewriting a definition version.
        with migrator_engine.connect() as connection:
            definition = connection.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = 'ck_agents_definitions_role'"
                )
            ).scalar_one()
        assert "log_parser" not in definition

        restored = _alembic("upgrade", "head")
        assert restored.returncode == 0, restored.stdout + restored.stderr
        assert _version(migrator_engine) == HEAD_REVISION
    finally:
        if _version(migrator_engine) in ("0042", "0043"):
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        _reset_identity(migrator_engine)
