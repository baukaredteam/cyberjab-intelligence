"""M8-F: tenant-safe report revision projection (0042, P2-3).

The pure tests pin the migration contract. The database tests run against the
disposable test database at head 0045 and skip when its URLs are unset.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.modules.relevance.reassessment_service import authorized_report_row

BACKEND_DIR = Path(__file__).resolve().parents[1]
MIGRATION = (
    BACKEND_DIR / "alembic" / "versions" / "0042_m8_f_tenant_report_revision.py"
)
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0051"
GUARD_MESSAGE = "0042 downgrade restores the cross-tenant function"
LINK_INDEX = "ix_intel_link_report_digest_status"

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000008f0a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000008f0b1")

REPORT_SHARED = uuid.UUID("00000000-0000-4000-8000-00000008f101")
REPORT_ANOMALY = uuid.UUID("00000000-0000-4000-8000-00000008f102")
REPORT_LEGACY = uuid.UUID("00000000-0000-4000-8000-00000008f103")
REPORT_FOREIGN = uuid.UUID("00000000-0000-4000-8000-00000008f104")

REV_SHARED_A = uuid.UUID("00000000-0000-4000-8000-00000008f201")
REV_SHARED_B = uuid.UUID("00000000-0000-4000-8000-00000008f202")
REV_ANOMALY_B = uuid.UUID("00000000-0000-4000-8000-00000008f203")
REV_ANOMALY_A = uuid.UUID("00000000-0000-4000-8000-00000008f204")
REV_LEGACY = uuid.UUID("00000000-0000-4000-8000-00000008f205")
REV_FOREIGN = uuid.UUID("00000000-0000-4000-8000-00000008f206")

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64
DIGEST_D = "d" * 64
DIGEST_E = "e" * 64
DIGEST_F = "f" * 64

REPORTS = (REPORT_SHARED, REPORT_ANOMALY, REPORT_LEGACY, REPORT_FOREIGN)
REVISIONS = (
    REV_SHARED_A,
    REV_SHARED_B,
    REV_ANOMALY_B,
    REV_ANOMALY_A,
    REV_LEGACY,
    REV_FOREIGN,
)
SOURCES = (
    "feed:0042-m8f-shared",
    "feed:0042-m8f-anomaly",
    "operator:0042-m8f-legacy",
    "feed:0042-m8f-foreign",
)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


# --- pure: the migration contract ------------------------------------------


def test_migration_chain_head_and_scope() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0042"' in source
    assert 'down_revision = "0041"' in source
    # No DDL or backfill on the immutable report tables.
    assert "ALTER TABLE" not in source
    assert "INSERT INTO intelligence" not in source
    assert "UPDATE intelligence" not in source


def test_downgrade_guard_is_the_first_statement() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    body = source[source.index("def downgrade") :]
    # The guard runs before any downgrade DDL (DROP or CREATE OR REPLACE).
    assert body.index("app.allow_m8_f_drop") < body.index("DROP FUNCTION")
    assert body.index("app.allow_m8_f_drop") < body.index(
        "CREATE OR REPLACE FUNCTION"
    )


def test_link_lookup_index_is_added_idempotently_and_dropped() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    upgrade = source[source.index("def upgrade") : source.index("def downgrade")]
    downgrade = source[source.index("def downgrade") :]
    assert f'INDEX = "{LINK_INDEX}"' in source
    assert 'EVENTS = "intel.feed_report_link_events"' in source
    assert "CREATE INDEX IF NOT EXISTS {INDEX}" in upgrade
    assert "ON {EVENTS} (report_id, report_digest, status)" in upgrade
    assert "DROP INDEX IF EXISTS intel.{INDEX}" in downgrade
    # The waiver guard still precedes the index drop.
    assert downgrade.index("app.allow_m8_f_drop") < downgrade.index("DROP INDEX")


# --- database harness -------------------------------------------------------


def _alembic_environment() -> dict[str, str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return environment


def _alembic(
    *arguments: str, waiver: bool = False, head_waiver: bool = False
) -> subprocess.CompletedProcess[str]:
    environment = _alembic_environment()
    flags: list[str] = []
    if waiver:
        flags.append("-c app.allow_m8_f_drop=true")
    if head_waiver:
        # Stepping 0046 -> 0042 passes the 0046, 0045, 0044 and 0043 guards.
        flags.append("-c app.allow_m10_drop=true")
        flags.append("-c app.allow_m9_drop=true")
        flags.append("-c app.allow_m11_drop=true")
        flags.append("-c app.allow_m11_report_drop=true")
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


def _ensure_head(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(engine) == HEAD_REVISION


def _stand_on_0042(engine: Engine) -> None:
    """Stand on 0042 so `downgrade -1` exercises the 0042 guard."""
    if _version(engine) == HEAD_REVISION:
        stepped = _alembic("downgrade", "0042", head_waiver=True)
        assert stepped.returncode == 0, stepped.stdout + stepped.stderr
    assert _version(engine) == "0042"


def _has_two_argument_projection(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text(
                    "SELECT to_regprocedure("
                    "'intelligence.authorized_latest_report(uuid,uuid[])')"
                )
            ).scalar_one()
            is not None
        )


def _scalar(engine: Engine, statement: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(statement), params).scalar_one()


def _rows(engine: Engine, statement: str, **params: Any) -> list[tuple[Any, ...]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(statement), params).all()]


def _set_guards(connection: Any, *, enable: bool) -> None:
    action = "ENABLE" if enable else "DISABLE"
    for table in (
        "intel.feed_report_link_events",
        "intelligence.source_refs",
        "intelligence.report_revisions",
    ):
        connection.execute(
            text(
                f"ALTER TABLE {table} {action} TRIGGER "
                f"trg_{table.replace('.', '_')}_immutable"
            )
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M8-F tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'M8-F tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar')"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        for report, source_key in zip(REPORTS, SOURCES, strict=True):
            connection.execute(
                text(
                    "INSERT INTO intelligence.reports (id, source_key) "
                    "VALUES (:id, :source_key)"
                ),
                {"id": report, "source_key": source_key},
            )
        revisions = (
            (REV_SHARED_A, REPORT_SHARED, 1, "shared A", DIGEST_A),
            (REV_SHARED_B, REPORT_SHARED, 2, "shared B", DIGEST_B),
            (REV_ANOMALY_B, REPORT_ANOMALY, 1, "anomaly B", DIGEST_D),
            (REV_ANOMALY_A, REPORT_ANOMALY, 2, "anomaly A", DIGEST_C),
            (REV_LEGACY, REPORT_LEGACY, 1, "legacy operator", DIGEST_E),
            (REV_FOREIGN, REPORT_FOREIGN, 1, "foreign B", DIGEST_F),
        )
        for revision_id, report, revision_no, title, digest in revisions:
            connection.execute(
                text(
                    "INSERT INTO intelligence.report_revisions ("
                    "id, report_id, revision_no, title, summary, "
                    "affected_platforms, applicability, sectors, geography, "
                    "content_digest) VALUES ("
                    ":id, :report, :revision_no, :title, 'synthetic', "
                    "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                    "ARRAY['Kazakhstan'], :digest)"
                ),
                {
                    "id": revision_id,
                    "report": report,
                    "revision_no": revision_no,
                    "title": title,
                    "digest": digest,
                },
            )
        links = (
            (ORG_A, REPORT_SHARED, DIGEST_A),
            (ORG_B, REPORT_SHARED, DIGEST_B),
            (ORG_B, REPORT_ANOMALY, DIGEST_D),
            (ORG_A, REPORT_ANOMALY, DIGEST_C),
            (ORG_B, REPORT_FOREIGN, DIGEST_F),
        )
        for customer, report, digest in links:
            connection.execute(
                text(
                    "INSERT INTO intel.feed_report_link_events ("
                    "customer_id, scope_key, feed_item_digest, report_id, "
                    "report_digest, status) VALUES ("
                    ":customer, :scope, :digest, :report, :digest, 'LINKED')"
                ),
                {
                    "customer": customer,
                    "scope": f"customer:{customer}",
                    "digest": digest,
                    "report": report,
                },
            )
        # The legacy revision has no LINKED event; tenant A holds the M7 match.
        connection.execute(
            text(
                "INSERT INTO relevance.matches "
                "(id, customer_id, report_id, current_revision_id) "
                "VALUES (gen_random_uuid(), :customer, :report, NULL)"
            ),
            {"customer": ORG_A, "report": REPORT_LEGACY},
        )


def _cleanup(engine: Engine) -> None:
    with engine.begin() as connection:
        _set_guards(connection, enable=False)
        connection.execute(
            text("DELETE FROM relevance.matches WHERE report_id = ANY(:reports)"),
            {"reports": list(REPORTS)},
        )
        connection.execute(
            text(
                "DELETE FROM intel.feed_report_link_events "
                "WHERE customer_id IN (:a, :b)"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.source_refs "
                "WHERE report_revision_id = ANY(:revisions)"
            ),
            {"revisions": list(REVISIONS)},
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions "
                "WHERE id = ANY(:revisions)"
            ),
            {"revisions": list(REVISIONS)},
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id = ANY(:reports)"),
            {"reports": list(REPORTS)},
        )
        _set_guards(connection, enable=True)
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    try:
        _ensure_head(migrator)
        _cleanup(migrator)
        _seed(migrator)
        yield {"migrator": migrator, "runtime": runtime}
    finally:
        _cleanup(migrator)
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    return harness


def _scope(connection: Any, app_ids: Sequence[uuid.UUID]) -> None:
    connection.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": ",".join(str(value) for value in app_ids)},
    )


def _project(
    engine: Engine,
    report_id: uuid.UUID,
    ids: Sequence[uuid.UUID] | None,
    *,
    app_ids: Sequence[uuid.UUID] = (ORG_A,),
) -> list[tuple[int, str]]:
    with Session(engine) as session:
        _scope(session, app_ids)
        rows = session.execute(
            text(
                "SELECT revision_no, content_digest "
                "FROM intelligence.authorized_latest_report("
                ":report, CAST(:ids AS uuid[]))"
            ),
            {"report": report_id, "ids": None if ids is None else list(ids)},
        ).all()
        session.rollback()
    return [(int(row[0]), str(row[1])) for row in rows]


def _project_legacy(
    engine: Engine, report_id: uuid.UUID, *, app_ids: Sequence[uuid.UUID] = (ORG_A,)
) -> list[tuple[int, str]]:
    with Session(engine) as session:
        _scope(session, app_ids)
        rows = session.execute(
            text(
                "SELECT revision_no, content_digest "
                "FROM intelligence.authorized_latest_report(:report)"
            ),
            {"report": report_id},
        ).all()
        session.rollback()
    return [(int(row[0]), str(row[1])) for row in rows]


# --- database: the projection ----------------------------------------------


@db
def test_migration_head_is_0046(api: dict[str, Any]) -> None:
    assert _version(api["migrator"]) == HEAD_REVISION


@db
@pytest.mark.parametrize(
    ("name", "report", "tenant", "revision_no", "digest", "other"),
    [
        ("shared-a", REPORT_SHARED, ORG_A, 1, DIGEST_A, DIGEST_B),
        ("shared-b", REPORT_SHARED, ORG_B, 2, DIGEST_B, DIGEST_A),
        ("anomaly-a", REPORT_ANOMALY, ORG_A, 2, DIGEST_C, DIGEST_D),
        ("anomaly-b", REPORT_ANOMALY, ORG_B, 1, DIGEST_D, DIGEST_C),
    ],
)
def test_two_tenants_see_only_their_own_revision(
    api: dict[str, Any],
    name: str,
    report: uuid.UUID,
    tenant: uuid.UUID,
    revision_no: int,
    digest: str,
    other: str,
) -> None:
    rows = _project(api["runtime"], report, [tenant], app_ids=[tenant])
    assert rows == [(revision_no, digest)], name
    assert other not in [row[1] for row in rows], name


@db
def test_foreign_report_returns_zero_rows(api: dict[str, Any]) -> None:
    assert _project(api["runtime"], REPORT_FOREIGN, [ORG_A], app_ids=[ORG_A]) == []
    assert _project(api["runtime"], REPORT_FOREIGN, [ORG_B], app_ids=[ORG_B]) == [
        (1, DIGEST_F)
    ]


@db
def test_forged_null_and_empty_scopes_return_zero_rows(api: dict[str, Any]) -> None:
    # A caller-supplied tenant id cannot widen the server set scope.
    assert _project(api["runtime"], REPORT_FOREIGN, [ORG_B], app_ids=[ORG_A]) == []
    # A null argument list and an empty server scope both fail closed.
    assert _project(api["runtime"], REPORT_SHARED, None, app_ids=[ORG_A]) == []
    assert _project(api["runtime"], REPORT_SHARED, [ORG_A], app_ids=[]) == []


@db
def test_feed_revision_is_visible_before_any_match_row(api: dict[str, Any]) -> None:
    matches = _scalar(
        api["migrator"],
        "SELECT count(*) FROM relevance.matches WHERE report_id IN (:shared, :anom)",
        shared=REPORT_SHARED,
        anom=REPORT_ANOMALY,
    )
    assert int(matches) == 0
    assert _project(api["runtime"], REPORT_SHARED, [ORG_A], app_ids=[ORG_A]) == [
        (1, DIGEST_A)
    ]
    assert _project(api["runtime"], REPORT_SHARED, [ORG_B], app_ids=[ORG_B]) == [
        (2, DIGEST_B)
    ]


@db
def test_operator_revision_stays_visible_through_the_match_gate(
    api: dict[str, Any],
) -> None:
    assert _project(api["runtime"], REPORT_LEGACY, [ORG_A], app_ids=[ORG_A]) == [
        (1, DIGEST_E)
    ]
    assert _project(api["runtime"], REPORT_LEGACY, [ORG_B], app_ids=[ORG_B]) == []


@db
def test_reassessment_is_404_for_a_foreign_report(api: dict[str, Any]) -> None:
    with Session(api["runtime"]) as session:
        _scope(session, [ORG_A])
        with pytest.raises(NotFoundError):
            authorized_report_row(session, REPORT_FOREIGN)
        session.rollback()


@db
def test_one_argument_wrapper_keeps_the_m7_call(api: dict[str, Any]) -> None:
    assert _project_legacy(api["runtime"], REPORT_SHARED, app_ids=[ORG_A]) == [
        (1, DIGEST_A)
    ]
    assert _project_legacy(api["runtime"], REPORT_FOREIGN, app_ids=[ORG_A]) == []


@db
def test_projection_is_definer_and_granted(api: dict[str, Any]) -> None:
    functions = _rows(
        api["migrator"],
        "SELECT p.oid::regprocedure::text, p.prosecdef, p.proretset, "
        "       pg_get_userbyid(p.proowner), "
        "       coalesce(array_to_string(p.proconfig, ','), ''), "
        "       (SELECT count(*) FROM information_schema.parameters ip "
        "        WHERE ip.specific_schema = 'intelligence' "
        "          AND ip.specific_name = p.proname || '_' || p.oid "
        "          AND ip.parameter_mode = 'OUT') "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'intelligence' "
        "  AND p.proname = 'authorized_latest_report' "
        "ORDER BY 1",
    )
    assert [row[0] for row in functions] == [
        "intelligence.authorized_latest_report(uuid)",
        "intelligence.authorized_latest_report(uuid,uuid[])",
    ]
    for row in functions:
        assert row[1] is True
        assert row[2] is True
        assert row[3] == "cyberjab_migrator"
        assert "intel" in row[4]
        assert row[5] == 10
    assert (
        _scalar(
            api["migrator"],
            "SELECT count(*) FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "JOIN LATERAL aclexplode(coalesce(p.proacl, "
            "  acldefault('f', p.proowner))) a ON true "
            "WHERE n.nspname = 'intelligence' "
            "  AND p.proname = 'authorized_latest_report' "
            "  AND a.grantee = 0 AND a.privilege_type = 'EXECUTE'",
        )
        == 0
    )
    assert _scalar(
        api["migrator"],
        "SELECT count(*) FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'intelligence' "
        "  AND p.proname = 'authorized_latest_report' "
        "  AND has_function_privilege('cyberjab_app', p.oid, 'EXECUTE')",
    ) == 2


# --- database: downgrade guard and forward recovery -------------------------


@db
def test_downgrade_guard_refuses_then_waives_and_recovers(
    api: dict[str, Any],
) -> None:
    migrator: Engine = api["migrator"]
    events_before = _scalar(
        migrator, "SELECT count(*) FROM intel.feed_report_link_events"
    )
    revisions_before = _scalar(
        migrator, "SELECT count(*) FROM intelligence.report_revisions"
    )
    try:
        _stand_on_0042(migrator)
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator) == "0042"
        assert _has_two_argument_projection(migrator)

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator) == "0041"
        assert not _has_two_argument_projection(migrator)
        restored = _rows(
            migrator,
            "SELECT pg_get_functiondef("
            "'intelligence.authorized_latest_report(uuid)'::regprocedure)",
        )
        assert len(restored) == 1
        assert "feed_report_link_events" not in str(restored[0][0])
        # A waived downgrade drops only the function objects; rows stay put.
        assert (
            _scalar(migrator, "SELECT count(*) FROM intel.feed_report_link_events")
            == events_before
        )
        assert (
            _scalar(migrator, "SELECT count(*) FROM intelligence.report_revisions")
            == revisions_before
        )
    finally:
        if _version(migrator) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator) == HEAD_REVISION
    assert _has_two_argument_projection(migrator)
    assert _project(api["runtime"], REPORT_SHARED, [ORG_A], app_ids=[ORG_A]) == [
        (1, DIGEST_A)
    ]


def _link_index_definition(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = 'intel' AND indexname = :name"
            ),
            {"name": LINK_INDEX},
        ).scalar_one_or_none()


@db
def test_link_lookup_index_exists_and_a_waived_downgrade_drops_it(
    api: dict[str, Any],
) -> None:
    migrator: Engine = api["migrator"]
    definition = _link_index_definition(migrator)
    assert definition is not None
    assert "(report_id, report_digest, status)" in definition

    # A repeat of the exact upgrade DDL leaves one index behind.
    for _ in range(2):
        with migrator.begin() as connection:
            connection.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS {LINK_INDEX} "
                    "ON intel.feed_report_link_events "
                    "(report_id, report_digest, status)"
                )
            )
    assert _scalar(
        migrator,
        "SELECT count(*) FROM pg_indexes "
        "WHERE schemaname = 'intel' AND indexname = :name",
        name=LINK_INDEX,
    ) == 1

    try:
        _stand_on_0042(migrator)
        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator) == "0041"
        assert _link_index_definition(migrator) is None
    finally:
        if _version(migrator) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _link_index_definition(migrator) is not None
