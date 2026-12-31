"""P2-3: a 0024 downgrade must not erase cost history without an owner waiver."""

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
GUARD_REVISION = "0024"
HEAD_REVISION = "0049"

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
    *arguments: str,
    waiver: bool = False,
    security_waiver: bool = False,
    assessment_waiver: bool = False,
    status_waiver: bool = False,
) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    flags = [
        "-c app.allow_m5_release_drop=true",
        "-c app.allow_m5_delivery_drop=true",
        "-c app.allow_m5_fts_drop=true",
        "-c app.allow_m5_memory_drop=true",
        "-c app.allow_m6_r4_drop=true",
    ]
    if waiver:
        flags.append("-c app.allow_budget_history_drop=true")
    if security_waiver:
        flags.append("-c app.allow_security_regression=true")
    if assessment_waiver:
        flags.append("-c app.allow_m4_assessment_drop=true")
    if status_waiver:
        flags.append("-c app.allow_m4_status_drop=true")
    if flags:
        environment["PGOPTIONS"] = " ".join(flags)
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


def _ensure_guard_revision(engine: Engine) -> None:
    """Stand on 0024 so `downgrade -1` exercises the 0024 guard, not 0025."""
    _ensure_head(engine)
    if _version(engine) == HEAD_REVISION:
        result = _alembic(
            "downgrade", "0027", status_waiver=True, waiver=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
    if _version(engine) == "0027":
        result = _alembic(
            "downgrade", "0025", security_waiver=True, assessment_waiver=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
    if _version(engine) == "0025":
        result = _alembic("downgrade", GUARD_REVISION, security_waiver=True)
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == GUARD_REVISION


def _seed_spend(engine: Engine, *, used: int, ledger_rows: int) -> uuid.UUID:
    with engine.begin() as connection:
        account_id = connection.execute(
            text(
                "SELECT id FROM operations.budget_accounts WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        ).scalar_one()
        connection.execute(
            text("DELETE FROM operations.budget_ledger_entries WHERE account_id = :id"),
            {"id": account_id},
        )
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET used_units = :used "
                "WHERE id = :id"
            ),
            {"used": used, "id": account_id},
        )
        for _ in range(ledger_rows):
            connection.execute(
                text(
                    "INSERT INTO operations.budget_ledger_entries "
                    "(id, account_id, delta_units, reason) "
                    "VALUES (:id, :account_id, 1, 'RESERVATION')"
                ),
                {"id": uuid.uuid4(), "account_id": account_id},
            )
    return account_id  # type: ignore[return-value]


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('operations.budget_accounts')")
            ).scalar_one()
            is not None
        )


def _guard(engine: Engine, *, used: int, ledger_rows: int) -> None:
    _ensure_guard_revision(engine)
    account_id = _seed_spend(engine, used=used, ledger_rows=ledger_rows)
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(engine) == GUARD_REVISION
        assert _table_exists(engine)
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT used_units FROM operations.budget_accounts "
                        "WHERE id = :id"
                    ),
                    {"id": account_id},
                ).scalar_one()
                == used
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM operations.budget_ledger_entries "
                        "WHERE account_id = :id"
                    ),
                    {"id": account_id},
                ).scalar_one()
                == ledger_rows
            )

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(engine) == "0023"
        assert not _table_exists(engine)
    finally:
        if _version(engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(engine) == HEAD_REVISION
    with engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT used_units FROM operations.budget_accounts "
                    "WHERE scope_key = :scope"
                ),
                {"scope": SCOPE},
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM operations.budget_ledger_entries")
            ).scalar_one()
            == 0
        )


def test_spent_units_block_the_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _guard(migrator_engine, used=3, ledger_rows=1)


def test_a_ledger_row_alone_blocks_the_downgrade(migrator_engine: Engine) -> None:
    _guard(migrator_engine, used=0, ledger_rows=1)
