"""P2: a 0029 downgrade must not erase provider budget history without a waiver."""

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
GUARD_MESSAGE = "budget history"
SCOPE = "mock-intelligence"
HEAD_REVISION = "0050"
GUARD_REVISION = "0029"

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL, reason="TEST_DATABASE_URL_MIGRATOR is not set"
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


def _alembic(*arguments: str, waiver: bool = False) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    options = [
        "-c app.allow_m5_release_drop=true",
        "-c app.allow_m5_delivery_drop=true",
        "-c app.allow_m5_fts_drop=true",
        "-c app.allow_m5_memory_drop=true",
        "-c app.allow_m6_r4_drop=true",
    ]
    if waiver:
        options.append("-c app.allow_budget_history_drop=true")
    environment["PGOPTIONS"] = " ".join(options)
    environment["PGOPTIONS"] = (
        environment.get("PGOPTIONS", "") + " -c app.allow_m8_a_drop=true -c app.allow_m11_drop=true"
    ).strip()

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


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('operations.provider_reset_windows')")
            ).scalar_one()
            is not None
        )


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM operations.provider_reset_windows"))
        connection.execute(text("DELETE FROM operations.budget_ledger_entries"))
        connection.execute(
            text(
                "UPDATE operations.budget_accounts "
                "SET used_units = 0, reset_at = NULL WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        )


def _seed_window(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO operations.provider_reset_windows "
                "(id, scope_key, reset_at, timezone, used_units) "
                "VALUES (:id, :scope, :reset_at, 'America/Toronto', 1)"
            ),
            {
                "id": uuid.uuid4(),
                "scope": SCOPE,
                "reset_at": "2026-12-08T05:00:00Z",
            },
        )


def _seed_terminal_ledger(engine: Engine) -> None:
    with engine.begin() as connection:
        account_id = connection.execute(
            text("SELECT id FROM operations.budget_accounts WHERE scope_key = :scope"),
            {"scope": SCOPE},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO operations.budget_ledger_entries "
                "(id, account_id, delta_units, reason, terminal_error) "
                "VALUES (:id, :account, 1, 'RESERVATION', 'CREDITS_REQUIRED')"
            ),
            {"id": uuid.uuid4(), "account": account_id},
        )
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET used_units = 1 "
                "WHERE id = :id"
            ),
            {"id": account_id},
        )


def _step_to_guard_revision(engine: Engine) -> None:
    """Stand on 0029 so `downgrade -1` exercises the 0029 guard itself."""
    result = _alembic("downgrade", GUARD_REVISION)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == GUARD_REVISION


def _assert_guarded(engine: Engine) -> None:
    _ensure_head(engine)
    _step_to_guard_revision(engine)
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(engine) == GUARD_REVISION
        assert _table_exists(engine)

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(engine) != HEAD_REVISION
        assert not _table_exists(engine)
    finally:
        if _version(engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        _reset(engine)
    assert _version(engine) == HEAD_REVISION


def test_a_reset_window_blocks_the_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _ensure_head(migrator_engine)
    _seed_window(migrator_engine)
    _assert_guarded(migrator_engine)


def test_a_terminal_ledger_row_alone_blocks_the_downgrade(
    migrator_engine: Engine,
) -> None:
    _ensure_head(migrator_engine)
    _seed_terminal_ledger(migrator_engine)
    _assert_guarded(migrator_engine)
