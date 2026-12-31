"""P2: a 0040 downgrade must not erase egress policy/audit without a waiver."""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BACKEND_DIR = Path(__file__).resolve().parents[1]
GUARD_MESSAGE = "egress policy"
GUARD_REVISION = "0040"
HEAD_REVISION = "0049"

CUSTOMER = uuid.UUID("00000000-0000-4000-8000-00000008d0a1")
SOURCE = uuid.UUID("00000000-0000-4000-8000-00000008d1a1")
SOURCE_LIMITS = uuid.UUID("00000000-0000-4000-8000-00000008d1b1")
AUDIT = uuid.UUID("00000000-0000-4000-8000-00000008d2a1")

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL, reason="TEST_DATABASE_URL_MIGRATOR is not set"
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


def _alembic(
    *arguments: str, waiver: bool = False, upstream_waiver: bool = False
) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    flags: list[str] = ["-c app.allow_m11_drop=true"]
    if waiver:
        flags.append("-c app.allow_m8_a_drop=true")
    if upstream_waiver:
        # Stepping 0045 -> 0040 passes the 0045, 0044, 0043, 0042 and 0041 guards.
        flags.extend(
            [
                "-c app.allow_m10_drop=true",
                "-c app.allow_m9_drop=true",
                "-c app.allow_m8_f_drop=true",
                "-c app.allow_m8_c_drop=true",
            ]
        )
    if flags:
        environment["PGOPTIONS"] = " ".join(flags)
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


def _ensure_guard_revision(engine: Engine) -> None:
    """Stand on 0040 so `downgrade -1` exercises the 0040 guard."""
    if _version(engine) == HEAD_REVISION:
        result = _alembic("downgrade", GUARD_REVISION, upstream_waiver=True)
        assert result.returncode == 0, result.stdout + result.stderr
    elif _version(engine) != GUARD_REVISION:
        result = _alembic("upgrade", GUARD_REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == GUARD_REVISION


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('intel.mcp_egress_audit')")
            ).scalar_one()
            is not None
        )


def _column_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema = 'intel' AND table_name = 'mcp_sources' "
                    "AND column_name = 'egress_enabled'"
                )
            ).scalar_one()
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:id, '0040 downgrade probe', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": CUSTOMER},
        )
        connection.execute(
            text(
                "INSERT INTO intel.mcp_sources ("
                "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, "
                "status, egress_enabled, destination_allowlist, query_profile_ref, "
                "max_attempts, timeout_ms, rate_per_minute, max_concurrency) VALUES ("
                ":id, :customer, :scope, 'https://intel.threadlinqs.com/mcp', "
                "'token_header', 'vault://m8a/downgrade/probe', "
                "ARRAY['search_reports'], '*/15 * * * *', true, 'B', 'ACTIVE', "
                "true, ARRAY['intel.threadlinqs.com/mcp'], "
                "'m8a/downgrade/profile', 2, 5000, 6, 1)"
            ),
            {"id": SOURCE, "customer": CUSTOMER, "scope": f"customer:{CUSTOMER}"},
        )
        connection.execute(
            text(
                "INSERT INTO intel.mcp_egress_audit ("
                "id, customer_id, scope_key, source_id, tool, query_digest, "
                "destination_host, status, attempts) VALUES ("
                ":id, :customer, :scope, :source, 'search_reports', "
                "repeat('a', 64), 'intel.threadlinqs.com', 'OK', 1)"
            ),
            {
                "id": AUDIT,
                "customer": CUSTOMER,
                "scope": f"customer:{CUSTOMER}",
                "source": SOURCE,
            },
        )


def _seed_limits_only(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:id, '0040 limits probe', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": CUSTOMER},
        )
        connection.execute(
            text(
                "INSERT INTO intel.mcp_sources ("
                "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, "
                "status, egress_enabled, destination_allowlist, query_profile_ref, "
                "max_attempts, timeout_ms, rate_per_minute, max_concurrency) VALUES ("
                ":id, :customer, :scope, 'https://intel.threadlinqs.com/mcp', "
                "'token_header', 'vault://m8a/downgrade/limits', "
                "ARRAY['search_reports'], '*/15 * * * *', false, 'B', 'PAUSED', "
                "false, ARRAY[]::text[], '', 2, 5000, 6, 1)"
            ),
            {
                "id": SOURCE_LIMITS,
                "customer": CUSTOMER,
                "scope": f"customer:{CUSTOMER}",
            },
        )


def _count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT count(*) FROM intel.mcp_egress_audit "
                    "WHERE customer_id = :customer"
                ),
                {"customer": CUSTOMER},
            ).scalar_one()
        )


def _egress_enabled(engine: Engine) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.execute(
                text(
                    "SELECT egress_enabled FROM intel.mcp_sources "
                    "WHERE id = :id"
                ),
                {"id": SOURCE},
            ).scalar_one()
        )


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE intel.mcp_egress_audit DISABLE TRIGGER "
                "trg_intel_mcp_egress_audit_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intel.mcp_sources DISABLE TRIGGER "
                "trg_intel_mcp_sources_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intel.mcp_egress_audit WHERE customer_id = :customer"),
            {"customer": CUSTOMER},
        )
        connection.execute(
            text("DELETE FROM intel.mcp_sources WHERE customer_id = :customer"),
            {"customer": CUSTOMER},
        )
        connection.execute(
            text(
                "ALTER TABLE intel.mcp_egress_audit ENABLE TRIGGER "
                "trg_intel_mcp_egress_audit_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intel.mcp_sources ENABLE TRIGGER "
                "trg_intel_mcp_sources_immutable"
            )
        )
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :id"),
            {"id": CUSTOMER},
        )


def test_egress_state_blocks_the_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _seed(migrator_engine)
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_REVISION
        assert _table_exists(migrator_engine)
        assert _column_exists(migrator_engine)
        assert _count(migrator_engine) == 1

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) == "0039"
        assert not _table_exists(migrator_engine)
        assert not _column_exists(migrator_engine)
    finally:
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION


def test_a_repeated_upgrade_does_not_duplicate_audit_or_flags(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _seed(migrator_engine)
    try:
        repeated = _alembic("upgrade", "head")
        assert repeated.returncode == 0, repeated.stdout + repeated.stderr
        assert _version(migrator_engine) == HEAD_REVISION
        assert _count(migrator_engine) == 1
        assert _egress_enabled(migrator_engine) is True
    finally:
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION


def test_non_default_limits_block_the_downgrade(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _seed_limits_only(migrator_engine)
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_REVISION

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) == "0039"
    finally:
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION
