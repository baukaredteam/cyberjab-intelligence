"""0025 is an idempotent grant fix for databases already at 0024."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BACKEND_DIR = Path(__file__).resolve().parents[1]
HEAD_REVISION = "0051"
BASE_REVISION = "0024"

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
    security_waiver: bool = False,
    assessment_waiver: bool = False,
    status_waiver: bool = False,
    budget_waiver: bool = False,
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
    if security_waiver:
        flags.append("-c app.allow_security_regression=true")
    if assessment_waiver:
        flags.append("-c app.allow_m4_assessment_drop=true")
    if status_waiver:
        flags.append("-c app.allow_m4_status_drop=true")
    if budget_waiver:
        flags.append("-c app.allow_budget_history_drop=true")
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


def _grants(engine: Engine) -> dict[str, bool]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT "
                "has_table_privilege('cyberjab_app', "
                "'operations.budget_accounts', 'UPDATE') AS table_update, "
                "has_table_privilege('cyberjab_app', "
                "'operations.budget_accounts', 'INSERT') AS table_insert, "
                "has_column_privilege('cyberjab_app', "
                "'operations.budget_accounts', 'used_units', 'UPDATE') AS col_used, "
                "has_column_privilege('cyberjab_app', "
                "'operations.budget_accounts', 'limit_units', 'UPDATE') AS col_limit"
            )
        ).mappings().one()
    return {key: bool(value) for key, value in row.items()}


def _final_grants() -> dict[str, bool]:
    return {
        "table_update": False,
        "table_insert": False,
        "col_used": True,
        "col_limit": False,
    }


def test_0025_is_idempotent_and_fixes_an_existing_0024_database(
    migrator_engine: Engine,
) -> None:
    if _version(migrator_engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    assert _grants(migrator_engine) == _final_grants()

    repeated = _alembic("upgrade", "head")
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    assert _grants(migrator_engine) == _final_grants()

    # Reproduce the real post-T4 state: 0024 already applied with its original
    # table-level INSERT/UPDATE. `upgrade head` must apply 0025 and narrow it.
    downgraded = _alembic(
        "downgrade",
        BASE_REVISION,
        security_waiver=True,
        assessment_waiver=True,
        status_waiver=True,
        budget_waiver=True,
    )
    assert downgraded.returncode == 0, downgraded.stdout + downgraded.stderr
    assert _version(migrator_engine) == BASE_REVISION
    before = _grants(migrator_engine)
    assert before["table_update"] is True
    assert before["table_insert"] is True
    assert before["col_limit"] is True

    fixed = _alembic("upgrade", "head")
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    assert _grants(migrator_engine) == _final_grants()
