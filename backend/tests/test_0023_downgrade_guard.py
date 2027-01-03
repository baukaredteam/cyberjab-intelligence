"""P2-1 probe: an open job alone must block the 0023 downgrade.

The original guard only looked at outbox events and RESERVED adapter calls, so a
QUEUED job without either was silently dropped by `alembic downgrade -1`. This
probe inserts only a job, proves the downgrade is refused and the schema/row are
intact, then proves the explicit owner waiver still works and `upgrade head`
restores 0023.
"""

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

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL, reason="TEST_DATABASE_URL_MIGRATOR is not set"
)

QUEUED_JOB = uuid.UUID("00000000-0000-4000-8000-0000002304a1")
RECONCILIATION_JOB = uuid.UUID("00000000-0000-4000-8000-0000002304a2")
GUARD_MESSAGE = "open intake work"
GUARD_REVISION = "0023"
HEAD_REVISION = "0051"


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


def _alembic(
    *arguments: str,
    waiver: bool = False,
    budget_waiver: bool = False,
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
        flags.append("-c app.allow_pending_job_drop=true")
    if budget_waiver:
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


def _ensure_guard_revision(engine: Engine) -> None:
    """Stand exactly on 0023 so `downgrade -1` exercises its guard.

    Head is 0029; this steps 0029 -> 0027 with the provider-budget and
    hypothesis-lifecycle waivers, 0027 -> 0025 with the security waiver, then
    0025 -> 0023 with the explicit budget waiver (the budget tables are recreated
    by the next upgrade), and finally asserts the 0023 guard revision.
    """
    if _version(engine) == HEAD_REVISION:
        result = _alembic(
            "downgrade", "0027", status_waiver=True, budget_waiver=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
    if _version(engine) == "0027":
        result = _alembic(
            "downgrade", "0025", security_waiver=True, assessment_waiver=True
        )
        assert result.returncode == 0, result.stdout + result.stderr
    if _version(engine) == "0025":
        result = _alembic("downgrade", "0024", security_waiver=True)
        assert result.returncode == 0, result.stdout + result.stderr
    if _version(engine) == "0024":
        result = _alembic("downgrade", GUARD_REVISION, budget_waiver=True)
        assert result.returncode == 0, result.stdout + result.stderr
    elif _version(engine) not in {GUARD_REVISION, "0022"}:
        result = _alembic("upgrade", GUARD_REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
    if _version(engine) == "0022":
        result = _alembic("upgrade", GUARD_REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == GUARD_REVISION


def _insert_job(engine: Engine, job_id: uuid.UUID, key: str, status: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO operations.ingestion_jobs "
                "(id, idempotency_key, dedupe_key, status) "
                "VALUES (:id, :key, :dedupe, :status) ON CONFLICT DO NOTHING"
            ),
            {
                "id": job_id,
                "key": key,
                "dedupe": "d" * 64,
                "status": status,
            },
        )


def _job_exists(engine: Engine, job_id: uuid.UUID) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.execute(
                text("SELECT count(*) FROM operations.ingestion_jobs WHERE id = :id"),
                {"id": job_id},
            ).scalar_one()
        )


def test_queued_job_alone_blocks_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _insert_job(
        migrator_engine, QUEUED_JOB, "0023-p2-1-queued-only", "QUEUED"
    )
    assert _job_exists(migrator_engine, QUEUED_JOB)

    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_REVISION
        assert _job_exists(migrator_engine, QUEUED_JOB), (
            "a refused downgrade must leave the job row and the schema intact"
        )

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) == "0022"
        with migrator_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regclass('operations.ingestion_jobs')")
                ).scalar_one()
                is None
            )
    finally:
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION


def test_needs_reconciliation_job_also_blocks_downgrade(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _insert_job(
        migrator_engine,
        RECONCILIATION_JOB,
        "0023-p2-1-needs-reconciliation",
        "NEEDS_RECONCILIATION",
    )
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_REVISION
        assert _job_exists(migrator_engine, RECONCILIATION_JOB)
    finally:
        with migrator_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM operations.ingestion_jobs WHERE id = :id"),
                {"id": RECONCILIATION_JOB},
            )
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION
