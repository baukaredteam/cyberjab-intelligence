"""The 0046 product migration, its additive schema, policies and head pins.

Pure tests pin the migration contract and the repository-wide head pin to 0046.
Database tests run against the disposable test database and skip when its URLs
are unset; they prove the HUNT_REPORT columns/constraints, the RLS policy ties,
the downgrade guard and the owner-waived downgrade round-trip.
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
MIGRATION = BACKEND_DIR / "alembic" / "versions" / "0046_hunt_report_product.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0051"
PREVIOUS_REVISION = "0045"
GUARD_MESSAGE = "0046 downgrade removes HUNT_REPORT products"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000126a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000126b00")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-000000126a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000126a02")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-000000126b01")
RUN_A = uuid.UUID("00000000-0000-4000-8000-000000126701")
RUN_B = uuid.UUID("00000000-0000-4000-8000-000000126702")
IDEMPOTENCY_A = "1" * 64
IDEMPOTENCY_B = "2" * 64
BUDGET = {"maxTokens": 1000, "maxCost": 5, "maxToolCalls": 10, "maxStages": 8}
PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000126801")
REVISION = uuid.UUID("00000000-0000-4000-8000-000000126802")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def test_migration_chain_is_additive() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0046"' in source
    assert 'down_revision = "0045"' in source
    assert "product_type" in source
    assert "DEFAULT 'ANALYSIS_BRIEF'" in source
    assert "IN ('ANALYSIS_BRIEF', 'HUNT_REPORT')" in source
    assert "DROP NOT NULL" in source
    assert "harness_run_id" in source
    assert "fk_products_harness_run" in source
    assert "app.allow_m11_report_drop" in source
    assert "harness.authorized_run" in source
    assert "execution_approvals" not in source
    assert "memory." not in source.replace("memory records", "")
    assert "products.create_draft" not in source.split("def upgrade")[1]


def test_no_active_head_pin_still_says_0045() -> None:
    pinned: list[tuple[Path, int, str]] = []
    candidates: list[Path] = sorted((BACKEND_DIR / "tests").glob("*.py"))
    candidates += [
        REPO_ROOT / "scripts" / "test.ps1",
        REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs",
        REPO_ROOT / ".github" / "workflows" / "ci.yml",
    ]
    pattern = re.compile(
        r'HEAD_REVISION\s*=\s*"0045"'
        r'|EXPECTED_HEAD[^\n]*["\']0045["\']'
        r'|\?\?\s*["\']0045["\']'
        r'|_version\([^)]*\)\s*==\s*"0045"'
    )
    this_file = Path(__file__).resolve()
    for path in candidates:
        if not path.exists() or path.resolve() == this_file:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                pinned.append((path, number, line.strip()))
    assert not pinned, f"stale 0045 head pins: {pinned}"


def test_sql_seed_head_pins_accept_0046_and_gate_lists_the_new_probes() -> None:
    sql = BACKEND_DIR / "tests" / "sql"
    seed_0042 = (sql / "0042_tenant_report_seed.sql").read_text(encoding="utf-8")
    seed_0043 = (sql / "0043_agent_control_seed.sql").read_text(encoding="utf-8")
    seed_0044 = (sql / "0044_hunt_seed.sql").read_text(encoding="utf-8")
    seed_0045 = (sql / "0045_harness_seed.sql").read_text(encoding="utf-8")
    assert (
        "IN ('0042', '0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')"
        in seed_0042
    )
    assert (
        "IN ('0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')"
        in seed_0043
    )
    assert "IN ('0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')" in seed_0044
    assert "IN ('0045', '0046', '0047', '0048', '0049', '0050', '0051')" in seed_0045
    gate = (REPO_ROOT / "scripts" / "test.ps1").read_text(encoding="utf-8")
    for probe in (
        "0046_hunt_report_seed.sql",
        "0046_hunt_report_probe.sql",
        "0046_hunt_report_cleanup.sql",
    ):
        assert probe in gate
    prepare = (REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs").read_text(encoding="utf-8")
    assert "app.allow_m11_report_drop=true" in prepare
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "app.allow_m11_report_drop=true" in ci


def _alembic_environment() -> dict[str, str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return environment


def _alembic(*arguments: str, waiver: bool = False) -> subprocess.CompletedProcess[str]:
    environment = _alembic_environment()
    if waiver:
        environment["PGOPTIONS"] = (
            "-c app.allow_m11_report_drop=true -c app.allow_m11_drop=true"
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


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None)
    return str(state) if state is not None else None


def _cleanup(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE products.product_revisions DISABLE TRIGGER USER"))
        connection.execute(text("ALTER TABLE products.deliveries DISABLE TRIGGER USER"))
        for table in ("products.export_artifacts", "products.deliveries"):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        connection.execute(
            text("DELETE FROM products.product_revisions WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM products.products WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        connection.execute(text("ALTER TABLE products.deliveries ENABLE TRIGGER USER"))
        connection.execute(text("ALTER TABLE products.product_revisions ENABLE TRIGGER USER"))
        connection.execute(text("ALTER TABLE harness.runs DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "ALTER TABLE harness.run_events "
                "DISABLE TRIGGER trg_harness_run_events_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM harness.run_events WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM harness.runs WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        connection.execute(
            text(
                "ALTER TABLE harness.run_events "
                "ENABLE TRIGGER trg_harness_run_events_immutable"
            )
        )
        connection.execute(text("ALTER TABLE harness.runs ENABLE TRIGGER USER"))
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id IN (:a, :b, :c)"),
            {"a": ANALYST_A, "b": REVIEWER_A, "c": ANALYST_B},
        )
        connection.execute(
            text(
                "DELETE FROM identity.customer_access "
                "WHERE user_id IN (:a, :b, :c) OR customer_id IN (:ca, :cb)"
            ),
            {"a": ANALYST_A, "b": REVIEWER_A, "c": ANALYST_B, "ca": CUSTOMER_A, "cb": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:a, :b, :c)"),
            {"a": ANALYST_A, "b": REVIEWER_A, "c": ANALYST_B},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, '0046 report tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, '0046 report tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user, email in (
            (ANALYST_A, "0046-analyst-a@example.test"),
            (REVIEWER_A, "0046-reviewer-a@example.test"),
            (ANALYST_B, "0046-analyst-b@example.test"),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true) ON CONFLICT DO NOTHING"
                ),
                {"id": user, "email": email, "name": email},
            )
        for user, role, customer in (
            (ANALYST_A, "ANALYST", CUSTOMER_A),
            (REVIEWER_A, "REVIEWER", CUSTOMER_A),
            (ANALYST_B, "ANALYST", CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, :role) ON CONFLICT DO NOTHING"
                ),
                {"id": user, "role": role},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) VALUES "
                    "(:id, :customer, 'write') ON CONFLICT DO NOTHING"
                ),
                {"id": user, "customer": customer},
            )


def _create_run(
    engine: Engine,
    *,
    run_id: uuid.UUID,
    customer_id: uuid.UUID,
    user_id: uuid.UUID,
    idempotency: str,
) -> None:
    trigger_ref = '{"analystQuestionDigest":"' + ("a" * 64) + '"}'
    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(user_id)},
        )
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer_id)},
        )
        connection.execute(
            text(
                "SELECT harness.create_run(:id, :customer, 'ANALYST_QUESTION', "
                "CAST(:ref AS jsonb), :user, :key, CAST(:budget AS jsonb))"
            ),
            {
                "id": run_id,
                "customer": customer_id,
                "ref": trigger_ref,
                "user": user_id,
                "key": idempotency,
                "budget": (
                    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":8}'
                ),
            },
        )


def _insert_hunt_report(
    engine: Engine,
    *,
    product_id: uuid.UUID,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(user_id)},
        )
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer_id)},
        )
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "created_by, current_revision_id) VALUES "
                "(:id, :customer, NULL, 'HUNT_REPORT', :run, :user, NULL)"
            ),
            {
                "id": product_id,
                "customer": customer_id,
                "run": run_id,
                "user": user_id,
            },
        )


@pytest.fixture(scope="module")
def migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    engine = create_engine(MIGRATOR_URL)
    _ensure_head(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def report_db(migrator: Engine) -> Iterator[Engine]:
    assert RUNTIME_URL
    _cleanup(migrator)
    _seed(migrator)
    try:
        yield migrator
    finally:
        _cleanup(migrator)


@db
def test_head_is_0046_columns_constraints_and_policies(report_db: Engine) -> None:
    with report_db.connect() as connection:
        assert _version(report_db) == HEAD_REVISION
        columns = {
            row[0]: (row[1], row[2], row[3])
            for row in connection.execute(
                text(
                    "SELECT column_name, data_type, is_nullable, column_default "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'products' AND table_name = 'products' "
                    "AND column_name IN ('product_type', 'hypothesis_id', 'harness_run_id')"
                )
            ).all()
        }
        assert columns["product_type"][0] == "text"
        assert columns["product_type"][1] == "NO"
        assert "'ANALYSIS_BRIEF'" in str(columns["product_type"][2])
        assert columns["hypothesis_id"][1] == "YES"
        assert columns["harness_run_id"][1] == "YES"
        constraints = {
            row[0]: row[1]
            for row in connection.execute(
                text(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname IN ('ck_products_type_shape', 'fk_products_harness_run')"
                )
            ).all()
        }
        assert "HUNT_REPORT" in constraints["ck_products_type_shape"]
        assert "harness_run_id IS NOT NULL" in constraints["ck_products_type_shape"]
        assert "hypothesis_id IS NULL" in constraints["ck_products_type_shape"]
        assert "ANALYSIS_BRIEF" in constraints["ck_products_type_shape"]
        assert "harness.runs" in constraints["fk_products_harness_run"]
        assert "customer_id" in constraints["fk_products_harness_run"]
        policies = {
            row[0]: row[1]
            for row in connection.execute(
                text(
                    "SELECT policyname, coalesce(qual, '') || ' | ' || "
                    "coalesce(with_check, '') "
                    "FROM pg_policies WHERE schemaname = 'products' "
                    "AND tablename = 'products' "
                    "AND policyname IN ('products_insert', 'products_update')"
                )
            ).all()
        }
        assert set(policies) == {"products_insert", "products_update"}
        assert "harness.authorized_run" in policies["products_insert"]
        assert "HUNT_REPORT" in policies["products_insert"]
        assert "harness.authorized_run" in policies["products_update"]
        assert "HUNT_REPORT" in policies["products_update"]
        assert "analysis.hypotheses" in policies["products_insert"]


@db
def test_hunt_report_insert_fk_check_and_cross_tenant_isolation(
    report_db: Engine,
) -> None:
    _create_run(
        report_db,
        run_id=RUN_A,
        customer_id=CUSTOMER_A,
        user_id=ANALYST_A,
        idempotency=IDEMPOTENCY_A,
    )
    _create_run(
        report_db,
        run_id=RUN_B,
        customer_id=CUSTOMER_B,
        user_id=ANALYST_B,
        idempotency=IDEMPOTENCY_B,
    )
    _insert_hunt_report(
        report_db,
        product_id=PRODUCT,
        customer_id=CUSTOMER_A,
        run_id=RUN_A,
        user_id=ANALYST_A,
    )
    with report_db.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(ANALYST_A)},
        )
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(CUSTOMER_A)},
        )
        connection.execute(
            text(
                "INSERT INTO products.product_revisions "
                "(id, product_id, customer_id, revision_no, title, body, source_refs, "
                "content_digest, created_by) VALUES "
                "(:id, :product, :customer, 1, '0046 report', 'body', '[]'::jsonb, "
                ":digest, :user)"
            ),
            {
                "id": REVISION,
                "product": PRODUCT,
                "customer": CUSTOMER_A,
                "digest": "a" * 64,
                "user": ANALYST_A,
            },
        )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = :rev WHERE id = :product"
            ),
            {"rev": REVISION, "product": PRODUCT},
        )

    # Unknown product_type is refused by the CHECK.
    with pytest.raises(DBAPIError) as unknown, report_db.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(CUSTOMER_A)},
        )
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "created_by) VALUES (:id, :c, NULL, 'BRIEF', :run, :u)"
            ),
            {
                "id": uuid.uuid4(),
                "c": CUSTOMER_A,
                "run": RUN_A,
                "u": ANALYST_A,
            },
        )
    assert _sqlstate(unknown.value) == "23514"

    # ANALYSIS_BRIEF cannot be tied to a harness run, and needs a hypothesis.
    with pytest.raises(DBAPIError) as invariant, report_db.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(CUSTOMER_A)},
        )
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "created_by) VALUES (:id, :customer, NULL, 'ANALYSIS_BRIEF', :run, :user)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "run": RUN_A,
                "user": ANALYST_A,
            },
        )
    assert _sqlstate(invariant.value) == "23514"

    # Cross-tenant run reference fails the products_insert RLS policy tie.
    with pytest.raises(DBAPIError) as foreign, report_db.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(CUSTOMER_A)},
        )
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "created_by) VALUES (:id, :customer, NULL, 'HUNT_REPORT', :run, :user)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "run": RUN_B,
                "user": ANALYST_A,
            },
        )
    assert _sqlstate(foreign.value) in ("42501", "23503")

    with report_db.begin() as connection:
        row = connection.execute(
            text(
                "SELECT product_type, hypothesis_id, harness_run_id "
                "FROM products.products WHERE id = :id"
            ),
            {"id": PRODUCT},
        ).one()
        assert tuple(row) == ("HUNT_REPORT", None, RUN_A)


@db
def test_owner_waiver_is_required_to_drop_hunt_report_products(
    report_db: Engine,
) -> None:
    _create_run(
        report_db,
        run_id=RUN_A,
        customer_id=CUSTOMER_A,
        user_id=ANALYST_A,
        idempotency=IDEMPOTENCY_A,
    )
    _insert_hunt_report(
        report_db,
        product_id=PRODUCT,
        customer_id=CUSTOMER_A,
        run_id=RUN_A,
        user_id=ANALYST_A,
    )
    refused = _alembic("downgrade", "0045")
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, output
    assert GUARD_MESSAGE in output
    assert _version(report_db) == HEAD_REVISION
    with report_db.connect() as connection:
        assert (
            connection.execute(
                text("SELECT to_regclass('harness.runs')")
            ).scalar_one()
            is not None
        )

    waived = _alembic("downgrade", "0045", waiver=True)
    assert waived.returncode == 0, waived.stdout + waived.stderr
    assert _version(report_db) == PREVIOUS_REVISION
    with report_db.connect() as connection:
        columns = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'products' AND table_name = 'products'"
                )
            ).all()
        }
        assert "product_type" not in columns
        assert "harness_run_id" not in columns
        assert "current_revision_id" in columns

    restored = _alembic("upgrade", "head")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert _version(report_db) == HEAD_REVISION
    with report_db.connect() as connection:
        assert connection.execute(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_schema = 'products' AND table_name = 'products' "
                "AND column_name = 'product_type'"
            )
        ).scalar_one() == 1
