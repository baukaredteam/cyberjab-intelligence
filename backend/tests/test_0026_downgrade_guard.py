"""0026 downgrade must not reopen self-approval without an owner waiver."""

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
HEAD_REVISION = "0049"
GUARD_REVISION = "0025"
GUARD_HEAD_REVISION = "0026"
GUARD_MESSAGE = "reopens self-approval"
GUARDED_POLICY = "revision_approvals_insert"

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
    if waiver:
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


def _policy_has_guard(engine: Engine) -> bool:
    with engine.connect() as connection:
        definition = connection.execute(
            text(
                "SELECT with_check FROM pg_policies "
                "WHERE schemaname = 'customers' "
                "AND tablename = 'revision_approvals' "
                "AND policyname = :name"
            ),
            {"name": GUARDED_POLICY},
        ).scalar_one()
    return "app.current_user_id()" in (definition or "") and (
        "governance.audit_events" in (definition or "")
    )


def _data_fingerprint(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text(
                    "SELECT md5(concat_ws('|', "
                    "(SELECT count(*) FROM customers.revision_approvals), "
                    "(SELECT md5(coalesce(string_agg(id::text, ',' ORDER BY id),'')) "
                    " FROM customers.revision_approvals), "
                    "(SELECT count(*) FROM governance.audit_events), "
                    "(SELECT md5(coalesce(string_agg(id::text, ',' ORDER BY id),'')) "
                    " FROM governance.audit_events)))"
                )
            ).scalar_one()
        )


def test_downgrade_0026_requires_the_security_waiver(
    migrator_engine: Engine,
) -> None:
    if _version(migrator_engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    assert _policy_has_guard(migrator_engine)
    data_before = _data_fingerprint(migrator_engine)

    # 0027-0029 sit above the guarded policy; dropping them keeps the 0026
    # guard as the next downgrade step. The new tables are empty here.
    stepped = _alembic(
        "downgrade",
        GUARD_HEAD_REVISION,
        assessment_waiver=True,
        status_waiver=True,
        budget_waiver=True,
    )
    assert stepped.returncode == 0, stepped.stdout + stepped.stderr
    assert _version(migrator_engine) == GUARD_HEAD_REVISION
    assert _policy_has_guard(migrator_engine)

    refused = _alembic("downgrade", "-1")
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, output
    assert GUARD_MESSAGE in output
    assert _version(migrator_engine) == GUARD_HEAD_REVISION
    assert _policy_has_guard(migrator_engine)
    assert _data_fingerprint(migrator_engine) == data_before

    waived = _alembic("downgrade", "-1", waiver=True)
    assert waived.returncode == 0, waived.stdout + waived.stderr
    assert _version(migrator_engine) == GUARD_REVISION
    assert not _policy_has_guard(migrator_engine)
    assert _data_fingerprint(migrator_engine) == data_before

    upgraded = _alembic("upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    assert _policy_has_guard(migrator_engine)
    assert _data_fingerprint(migrator_engine) == data_before
