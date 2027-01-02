"""0027 downgrade must not drop assessment history without an owner waiver."""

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
HEAD_REVISION = "0051"
GUARD_HEAD_REVISION = "0026"
GUARD_MESSAGE = "app.allow_m4_assessment_drop"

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


def _claim_count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text("SELECT count(*) FROM assessment.claims")
            ).scalar_one()
        )


def _insert_claim(engine: Engine) -> None:
    with engine.begin() as connection:
        source = connection.execute(
            text(
                "SELECT sr.id, rr.revision_no "
                "FROM intelligence.source_refs sr "
                "JOIN intelligence.report_revisions rr "
                "ON rr.id = sr.report_revision_id "
                "ORDER BY sr.id LIMIT 1"
            )
        ).first()
        if source is None:
            pytest.skip("no versioned source_ref fixture is available")
        claim_key = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO assessment.claims ("
                "id, claim_key, revision_no, content_digest, statement, "
                "claim_kind, provenance, source_ref_id, source_revision_no, "
                "created_by) VALUES ("
                ":id, :claim_key, 1, :digest, '0027 downgrade guard row', "
                "'FACT', 'CURATED', :source_ref_id, :revision_no, NULL)"
            ),
            {
                "id": uuid.uuid4(),
                "claim_key": claim_key,
                "digest": "0" * 64,
                "source_ref_id": source[0],
                "revision_no": int(source[1]),
            },
        )


def test_downgrade_0027_requires_the_assessment_waiver(
    migrator_engine: Engine,
) -> None:
    if _version(migrator_engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION

    _insert_claim(migrator_engine)
    assert _claim_count(migrator_engine) >= 1

    # 0028-0029 sit above the guarded 0027 policy. Leave them with their
    # waivers so the next step exercises the 0027 assessment guard.
    stepped = _alembic(
        "downgrade", "0027", status_waiver=True, budget_waiver=True
    )
    assert stepped.returncode == 0, stepped.stdout + stepped.stderr
    assert _version(migrator_engine) == "0027"
    assert _claim_count(migrator_engine) >= 1

    refused = _alembic("downgrade", GUARD_HEAD_REVISION)
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, output
    assert GUARD_MESSAGE in output
    assert _version(migrator_engine) == "0027"
    assert _claim_count(migrator_engine) >= 1

    waived = _alembic("downgrade", GUARD_HEAD_REVISION, waiver=True)
    assert waived.returncode == 0, waived.stdout + waived.stderr
    assert _version(migrator_engine) == GUARD_HEAD_REVISION

    upgraded = _alembic("upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    assert _claim_count(migrator_engine) == 0
