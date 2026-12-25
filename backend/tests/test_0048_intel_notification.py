"""The 0048 intel-notification migration, its schema, RLS, guard and head pins.

Pure tests pin the migration contract, the ORM models and the repository-wide
head pin to 0048. Database tests run against the disposable test database and
skip when its URLs are unset; they prove the INTEL_NOTIFICATION shape/FK/RLS
ties, the append-only feedback_triage table, and the guard/waiver round-trip.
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
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
MIGRATION = BACKEND_DIR / "alembic" / "versions" / "0048_intel_notification.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0048"
PREVIOUS_REVISION = "0047"
GUARD_MESSAGE = (
    "0048 downgrade removes INTEL_NOTIFICATION products and all "
    "products.feedback_triage rows"
)

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000128a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000128b00")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-000000128a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000128a02")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-000000128b01")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000128101")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000128102")
REPORT_REV_A = uuid.UUID("00000000-0000-4000-8000-000000128201")
REPORT_REV_B = uuid.UUID("00000000-0000-4000-8000-000000128202")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000128301")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000128302")
MATCH_REV_A = uuid.UUID("00000000-0000-4000-8000-000000128401")
MATCH_REV_B = uuid.UUID("00000000-0000-4000-8000-000000128402")
MATCH_REV_A2 = uuid.UUID("00000000-0000-4000-8000-000000128403")
RUN_A = uuid.UUID("00000000-0000-4000-8000-000000128701")
RUN_B = uuid.UUID("00000000-0000-4000-8000-000000128702")

INTEL_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000128801")
INTEL_REVISION = uuid.UUID("00000000-0000-4000-8000-000000128802")
INTEL_EXPORT = uuid.UUID("00000000-0000-4000-8000-000000128803")
INTEL_DELIVERY = uuid.UUID("00000000-0000-4000-8000-000000128804")
INTEL_FEEDBACK = uuid.UUID("00000000-0000-4000-8000-000000128805")
INTEL_TRIAGE = uuid.UUID("00000000-0000-4000-8000-000000128806")

INTEL_PRODUCT_B = uuid.UUID("00000000-0000-4000-8000-000000128821")
INTEL_REVISION_B = uuid.UUID("00000000-0000-4000-8000-000000128822")
INTEL_EXPORT_B = uuid.UUID("00000000-0000-4000-8000-000000128823")
INTEL_DELIVERY_B = uuid.UUID("00000000-0000-4000-8000-000000128824")
INTEL_FEEDBACK_B = uuid.UUID("00000000-0000-4000-8000-000000128825")
INTEL_TRIAGE_B = uuid.UUID("00000000-0000-4000-8000-000000128826")

HUNT_PRODUCT = uuid.UUID("00000000-0000-4000-8000-000000128811")
HUNT_REVISION = uuid.UUID("00000000-0000-4000-8000-000000128812")
HUNT_EXPORT = uuid.UUID("00000000-0000-4000-8000-000000128813")
HUNT_DELIVERY = uuid.UUID("00000000-0000-4000-8000-000000128814")
HUNT_FEEDBACK = uuid.UUID("00000000-0000-4000-8000-000000128815")
HUNT_TRIAGE = uuid.UUID("00000000-0000-4000-8000-000000128816")

IMMUTABLE_TRIGGERS = (
    "trg_products_product_revisions_immutable",
    "trg_products_export_artifacts_immutable",
    "trg_products_deliveries_immutable",
    "trg_products_feedback_tasks_immutable",
)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def test_migration_chain_and_contract() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0048"' in source
    assert 'down_revision = "0047"' in source
    for name in (
        "uq_match_revisions_customer_id_id",
        "match_revision_id",
        "fk_products_match_revision",
        "uq_products_match_revision",
        "ck_products_product_type",
        "INTEL_NOTIFICATION",
        "ck_products_type_shape",
        "ck_products_type_hunt",
        "products_insert",
        "products_update",
        "feedback_triage_scope",
        "feedback_triage_migrator",
        "feedback_triage_insert",
        "pk_feedback_triage",
        "fk_feedback_triage_customer",
        "fk_feedback_triage_feedback",
        "fk_feedback_triage_actor",
        "uq_feedback_triage_feedback",
        "ck_feedback_triage_verdict",
        "ck_feedback_triage_note_length",
        "trg_products_feedback_triage_immutable",
        "app.forbid_mutation()",
        "app.allow_m13_notification_drop",
        "SET CONSTRAINTS ALL IMMEDIATE",
    ):
        assert name in source, name
    upgrade = source[source.index("def upgrade") : source.index("def downgrade")]
    assert "CREATE SCHEMA" not in upgrade
    assert "CREATE TABLE products.feedback_triage" in source
    assert "CREATE POLICY feedback_triage_scope ON products.feedback_triage" in source
    assert "FOR SELECT" in source
    assert "TO cyberjab_migrator" in source
    assert "GRANT SELECT, INSERT ON products.feedback_triage TO cyberjab_app" in source
    assert "REVOKE UPDATE, DELETE ON products.feedback_triage FROM cyberjab_app" in source
    assert "REVOKE ALL ON products.feedback_triage FROM PUBLIC" in source
    assert "ALTER TABLE products.feedback_triage ENABLE ROW LEVEL SECURITY" in source
    assert "ALTER TABLE products.feedback_triage FORCE ROW LEVEL SECURITY" in source
    assert "ALTER TABLE relevance.match_revisions" in upgrade
    assert "FOREIGN KEY (customer_id, match_revision_id)" in upgrade
    assert "REFERENCES relevance.match_revisions (customer_id, id)" in upgrade
    for trigger in IMMUTABLE_TRIGGERS:
        assert trigger in source


def test_downgrade_guard_is_first_statement_and_restores_0047() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    downgrade = source[source.index("def downgrade") :]
    assert downgrade.index("app.allow_m13_notification_drop") < downgrade.index("DROP TABLE")
    assert downgrade.index("app.allow_m13_notification_drop") < downgrade.index(
        "DISABLE TRIGGER"
    )
    assert "EXISTS (SELECT 1 FROM products.products" in downgrade
    assert "product_type = 'INTEL_NOTIFICATION'" in downgrade
    assert "EXISTS (SELECT 1 FROM products.feedback_triage)" in downgrade
    assert "DROP TABLE products.feedback_triage" in downgrade
    for trigger in IMMUTABLE_TRIGGERS:
        assert trigger in downgrade
    assert "DISABLE TRIGGER {trigger}" in downgrade
    assert "ENABLE TRIGGER {trigger}" in downgrade
    assert "SET CONSTRAINTS ALL IMMEDIATE" in downgrade
    assert "DROP CONSTRAINT ck_products_type_shape" in downgrade
    assert "ADD CONSTRAINT ck_products_type_hunt" in downgrade
    assert "ADD CONSTRAINT ck_products_product_type" in downgrade
    assert "IN ('ANALYSIS_BRIEF', 'HUNT_REPORT')" in downgrade
    assert "DROP CONSTRAINT fk_products_match_revision" in downgrade
    assert "DROP CONSTRAINT uq_products_match_revision" in downgrade
    assert "DROP COLUMN match_revision_id" in downgrade
    assert "DROP CONSTRAINT uq_match_revisions_customer_id_id" in downgrade
    assert "_restore_0047_policies()" in downgrade
    assert "harness.authorized_run" in source
    assert "_products_policies()" in source[
        source.index("def upgrade") : source.index("def downgrade")
    ]
    restored = source[
        source.index("def _restore_0047_policies") : source.index("def _products_policies")
    ]
    assert "harness.authorized_run" in restored
    assert "INTEL_NOTIFICATION" not in restored
    assert "match_revision_id" not in restored


def test_models_expose_match_revision_and_feedback_triage() -> None:
    from sqlalchemy import UniqueConstraint

    from app.modules.products.models import FeedbackTriage, Product

    column = Product.__table__.c.match_revision_id
    assert column.nullable is True
    assert not column.foreign_keys
    assert column.type.__class__.__name__ == "UUID"

    table = FeedbackTriage.__table__
    assert FeedbackTriage.__tablename__ == "feedback_triage"
    assert table.schema == "products"
    assert set(table.c.keys()) == {
        "id",
        "customer_id",
        "feedback_id",
        "verdict",
        "note",
        "actor_id",
        "created_at",
    }
    assert table.c.id.primary_key is True
    assert table.c.customer_id.nullable is False
    assert table.c.feedback_id.nullable is False
    assert table.c.verdict.nullable is False
    assert table.c.note.nullable is True
    assert table.c.actor_id.nullable is False
    assert table.c.created_at.nullable is False
    assert table.c.created_at.type.timezone is True
    assert table.c.created_at.server_default is not None
    uniques = {
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert "uq_feedback_triage_feedback" in uniques
    assert {constraint.name for constraint in table.foreign_key_constraints} == {
        "fk_feedback_triage_customer",
        "fk_feedback_triage_feedback",
        "fk_feedback_triage_actor",
    }


def test_no_active_head_pin_still_says_0047() -> None:
    pinned: list[tuple[Path, int, str]] = []
    candidates: list[Path] = sorted((BACKEND_DIR / "tests").glob("*.py"))
    candidates += [
        REPO_ROOT / "scripts" / "test.ps1",
        REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs",
        REPO_ROOT / ".github" / "workflows" / "ci.yml",
    ]
    pattern = re.compile(
        r'HEAD_REVISION\s*=\s*"0047"'
        r'|EXPECTED_HEAD[^\n]*["\']0047["\']'
        r'|\?\?\s*["\']0047["\']'
        r'|_version\([^)]*\)\s*[!=]=\s*"0047"'
    )
    this_file = Path(__file__).resolve()
    for path in candidates:
        if not path.exists() or path.resolve() == this_file:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                pinned.append((path, number, line.strip()))
    assert not pinned, f"stale 0047 head pins: {pinned}"


def test_sql_seed_head_pins_accept_0048_and_gate_lists_the_new_probes() -> None:
    sql = BACKEND_DIR / "tests" / "sql"
    seed_0042 = (sql / "0042_tenant_report_seed.sql").read_text(encoding="utf-8")
    seed_0043 = (sql / "0043_agent_control_seed.sql").read_text(encoding="utf-8")
    seed_0044 = (sql / "0044_hunt_seed.sql").read_text(encoding="utf-8")
    seed_0045 = (sql / "0045_harness_seed.sql").read_text(encoding="utf-8")
    seed_0046 = (sql / "0046_hunt_report_seed.sql").read_text(encoding="utf-8")
    seed_0047 = (sql / "0047_copilot_seed.sql").read_text(encoding="utf-8")
    assert "IN ('0042', '0043', '0044', '0045', '0046', '0047', '0048')" in seed_0042
    assert "IN ('0043', '0044', '0045', '0046', '0047', '0048')" in seed_0043
    assert "IN ('0044', '0045', '0046', '0047', '0048')" in seed_0044
    assert "IN ('0045', '0046', '0047', '0048')" in seed_0045
    assert "IN ('0046', '0047', '0048')" in seed_0046
    assert "IN ('0047', '0048')" in seed_0047
    gate = (REPO_ROOT / "scripts" / "test.ps1").read_text(encoding="utf-8")
    for probe in (
        "0048_intel_notification_seed.sql",
        "0048_intel_notification_probe.sql",
        "0048_intel_notification_cleanup.sql",
    ):
        assert probe in gate
    assert "EXPECTED_HEAD = '0048'" in gate
    prepare = (REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs").read_text(encoding="utf-8")
    assert "app.allow_m13_notification_drop=true" in prepare
    assert 'process.env.EXPECTED_HEAD ?? "0048"' in prepare
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "app.allow_m13_notification_drop=true" in ci
    assert 'EXPECTED_HEAD: "0048"' in ci


def test_application_schemas_still_cover_twenty_schemas() -> None:
    from app.core.db import APPLICATION_SCHEMAS

    expected = {
        "app", "identity", "customers", "intelligence", "relevance", "analysis",
        "assessment", "review", "products", "search", "memory", "m6", "intel",
        "onboarding", "agents", "hunting", "governance", "operations", "harness",
        "copilot",
    }
    assert len(APPLICATION_SCHEMAS) == 20
    assert set(APPLICATION_SCHEMAS) == expected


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
            "-c app.allow_m13_notification_drop=true "
            "-c app.allow_m11_report_drop=true "
            "-c app.allow_m5_release_drop=true "
            "-c app.allow_m5_delivery_drop=true"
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


def _scope(connection: Connection, customer: uuid.UUID, user: uuid.UUID) -> None:
    connection.execute(
        text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user)}
    )
    connection.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )


def _exists(engine: Engine, regclass: str) -> bool:
    with engine.connect() as connection:
        found = connection.execute(
            text("SELECT to_regclass(:name)"), {"name": regclass}
        ).scalar()
        return found is not None


def _cleanup(engine: Engine) -> None:
    with engine.connect() as connection:
        has_triage = _exists(engine, "products.feedback_triage")
    with engine.begin() as connection:
        for table in ("product_revisions", "export_artifacts", "deliveries", "feedback_tasks"):
            connection.execute(text(f"ALTER TABLE products.{table} DISABLE TRIGGER USER"))
        if has_triage:
            connection.execute(
                text("ALTER TABLE products.feedback_triage DISABLE TRIGGER USER")
            )
            connection.execute(
                text("DELETE FROM products.feedback_triage WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        for table in ("feedback_tasks", "deliveries", "export_artifacts", "product_revisions"):
            connection.execute(
                text(f"DELETE FROM products.{table} WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        connection.execute(
            text("DELETE FROM products.products WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        if has_triage:
            connection.execute(
                text("ALTER TABLE products.feedback_triage ENABLE TRIGGER USER")
            )
        for table in ("product_revisions", "export_artifacts", "deliveries", "feedback_tasks"):
            connection.execute(text(f"ALTER TABLE products.{table} ENABLE TRIGGER USER"))

        connection.execute(text("ALTER TABLE harness.runs DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "ALTER TABLE harness.run_events DISABLE TRIGGER trg_harness_run_events_immutable"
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
                "ALTER TABLE harness.run_events ENABLE TRIGGER trg_harness_run_events_immutable"
            )
        )
        connection.execute(text("ALTER TABLE harness.runs ENABLE TRIGGER USER"))

        connection.execute(
            text("ALTER TABLE relevance.match_revisions DISABLE TRIGGER USER")
        )
        connection.execute(
            text("DELETE FROM relevance.match_revisions WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        connection.execute(
            text("ALTER TABLE relevance.match_revisions ENABLE TRIGGER USER")
        )
        connection.execute(
            text("DELETE FROM relevance.matches WHERE id IN (:a, :b)"),
            {"a": MATCH_A, "b": MATCH_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.report_revisions WHERE id IN (:a, :b)"),
            {"a": REPORT_REV_A, "b": REPORT_REV_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:a, :b)"),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id IN (:a, :b, :c)"),
            {"a": ANALYST_A, "b": REVIEWER_A, "c": ANALYST_B},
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
                "(:a, '0048 intel tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, '0048 intel tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user, email in (
            (ANALYST_A, "0048-analyst-a@example.test"),
            (REVIEWER_A, "0048-reviewer-a@example.test"),
            (ANALYST_B, "0048-analyst-b@example.test"),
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
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:0048-intel-probe-a'), (:b, 'feed:0048-intel-probe-b') "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions "
                "(id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:ra, :report_a, 1, '0048 intel report A', 'Synthetic summary A.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :da), "
                "(:rb, :report_b, 1, '0048 intel report B', 'Synthetic summary B.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :db) ON CONFLICT DO NOTHING"
            ),
            {
                "ra": REPORT_REV_A,
                "rb": REPORT_REV_B,
                "report_a": REPORT_A,
                "report_b": REPORT_B,
                "da": "a" * 64,
                "db": "b" * 64,
            },
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches (id, customer_id, report_id) VALUES "
                "(:ma, :ca, :ra), (:mb, :cb, :rb) ON CONFLICT DO NOTHING"
            ),
            {
                "ma": MATCH_A,
                "ca": CUSTOMER_A,
                "ra": REPORT_A,
                "mb": MATCH_B,
                "cb": CUSTOMER_B,
                "rb": REPORT_B,
            },
        )
        for revision_id, match_id, customer_id, report_id, report_rev, number, digest, outcome in (
            (MATCH_REV_A, MATCH_A, CUSTOMER_A, REPORT_A, REPORT_REV_A, 1, "c" * 64, "MATCH"),
            (MATCH_REV_A2, MATCH_A, CUSTOMER_A, REPORT_A, REPORT_REV_A, 2, "e" * 64, "MATCH"),
            (MATCH_REV_B, MATCH_B, CUSTOMER_B, REPORT_B, REPORT_REV_B, 1, "d" * 64, "NO_MATCH"),
        ):
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions "
                    "(id, match_id, customer_id, report_id, report_revision_id, "
                    "profile_revision_id, revision_no, rule_version, outcome, rationale, "
                    "factors, content_digest, actor) VALUES "
                    "(:id, :match, :customer, :report, :report_rev, NULL, :number, "
                    "'relevance-v2', :outcome, '0048 synthetic', '[]'::jsonb, :digest, "
                    "'system') ON CONFLICT DO NOTHING"
                ),
                {
                    "id": revision_id,
                    "match": match_id,
                    "customer": customer_id,
                    "report": report_id,
                    "report_rev": report_rev,
                    "number": number,
                    "outcome": outcome,
                    "digest": digest,
                },
            )


def _create_run(
    runtime: Engine,
    *,
    run_id: uuid.UUID,
    customer_id: uuid.UUID,
    user_id: uuid.UUID,
    idempotency: str,
) -> None:
    with runtime.begin() as connection:
        _scope(connection, customer_id, user_id)
        connection.execute(
            text(
                "SELECT harness.create_run(:id, :customer, 'ANALYST_QUESTION', "
                "CAST(:ref AS jsonb), :user, :key, CAST(:budget AS jsonb))"
            ),
            {
                "id": run_id,
                "customer": customer_id,
                "ref": '{"analystQuestionDigest":"' + ("a" * 64) + '"}',
                "user": user_id,
                "key": idempotency,
                "budget": '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":8}',
            },
        )


def _create_chain(
    runtime: Engine,
    *,
    product_type: str,
    product: uuid.UUID,
    revision: uuid.UUID,
    export: uuid.UUID,
    delivery: uuid.UUID,
    feedback: uuid.UUID,
    triage: uuid.UUID,
    customer: uuid.UUID,
    user: uuid.UUID,
    match_revision_id: uuid.UUID | None = None,
    harness_run_id: uuid.UUID | None = None,
    verdict: str = "USEFUL",
    note: str | None = None,
    digest_char: str = "f",
) -> None:
    source_refs = (
        '[{"entity":"report","revision_id":"00000000-0000-4000-8000-000000128201",'
        '"digest":"' + ("a" * 64) + '"},'
        '{"entity":"match","revision_id":"00000000-0000-4000-8000-000000128401",'
        '"digest":"' + ("c" * 64) + '"}]'
        if product_type == "INTEL_NOTIFICATION"
        else '[{"artifactId":"00000000-0000-4000-8000-000000128901","digest":"' + ("9" * 64) + '"}]'
    )
    with runtime.begin() as connection:
        _scope(connection, customer, user)
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by, current_revision_id) VALUES "
                "(:id, :customer, NULL, :product_type, :run_id, :match_rev, :user, NULL)"
            ),
            {
                "id": product,
                "customer": customer,
                "product_type": product_type,
                "run_id": harness_run_id,
                "match_rev": match_revision_id,
                "user": user,
            },
        )
        connection.execute(
            text(
                "INSERT INTO products.product_revisions "
                "(id, product_id, customer_id, revision_no, title, body, source_refs, "
                "content_digest, created_by) VALUES "
                "(:id, :product, :customer, 1, '0048 probe', 'Synthetic body', "
                "CAST(:refs AS jsonb), :digest, :user)"
            ),
            {
                "id": revision,
                "product": product,
                "customer": customer,
                "refs": source_refs,
                "digest": digest_char * 64,
                "user": user,
            },
        )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = :rev WHERE id = :product"
            ),
            {"rev": revision, "product": product},
        )
        connection.execute(
            text(
                "INSERT INTO products.export_artifacts "
                "(id, customer_id, product_id, revision_id, content_digest, format, "
                "actor_id, payload) VALUES "
                "(:id, :customer, :product, :revision, :digest, 'md', :actor, '{}'::jsonb)"
            ),
            {
                "id": export,
                "customer": customer,
                "product": product,
                "revision": revision,
                "digest": ("7" if digest_char == "f" else "6") * 64,
                "actor": user,
            },
        )
        connection.execute(
            text(
                "INSERT INTO products.deliveries "
                "(id, customer_id, product_id, revision_id, export_id, actor_id) VALUES "
                "(:id, :customer, :product, :revision, :export, :actor)"
            ),
            {
                "id": delivery,
                "customer": customer,
                "product": product,
                "revision": revision,
                "export": export,
                "actor": user,
            },
        )
        connection.execute(
            text(
                "INSERT INTO products.feedback_tasks "
                "(id, customer_id, delivery_id, due_at, created_by) VALUES "
                "(:id, :customer, :delivery, now() + interval '2 hours', :user)"
            ),
            {"id": feedback, "customer": customer, "delivery": delivery, "user": user},
        )
        connection.execute(
            text(
                "INSERT INTO products.feedback_triage "
                "(id, customer_id, feedback_id, verdict, note, actor_id) VALUES "
                "(:id, :customer, :feedback, :verdict, :note, :actor)"
            ),
            {
                "id": triage,
                "customer": customer,
                "feedback": feedback,
                "verdict": verdict,
                "note": note,
                "actor": user,
            },
        )


def _create_intel_chain(runtime: Engine) -> None:
    _create_chain(
        runtime,
        product_type="INTEL_NOTIFICATION",
        product=INTEL_PRODUCT,
        revision=INTEL_REVISION,
        export=INTEL_EXPORT,
        delivery=INTEL_DELIVERY,
        feedback=INTEL_FEEDBACK,
        triage=INTEL_TRIAGE,
        customer=CUSTOMER_A,
        user=ANALYST_A,
        match_revision_id=MATCH_REV_A,
    )


@pytest.fixture(scope="module")
def migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    engine = create_engine(MIGRATOR_URL)
    _ensure_head(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def runtime() -> Iterator[Engine]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    yield engine
    engine.dispose()


@pytest.fixture
def intel_db(migrator: Engine, runtime: Engine) -> Iterator[tuple[Engine, Engine]]:
    _ensure_head(migrator)
    _cleanup(migrator)
    _seed(migrator)
    try:
        yield migrator, runtime
    finally:
        try:
            if _version(migrator) != HEAD_REVISION:
                _alembic("upgrade", "head")
            _cleanup(migrator)
        finally:
            if _version(migrator) != HEAD_REVISION:
                _alembic("upgrade", "head")


@db
def test_head_is_0048_schema_constraints_policies_grants_and_trigger(
    intel_db: tuple[Engine, Engine],
) -> None:
    from app.core.db import assert_unprivileged_runtime_role

    migrator_engine, runtime = intel_db
    _ensure_head(migrator_engine)
    assert_unprivileged_runtime_role(runtime)
    with migrator_engine.connect() as connection:
        assert _version(migrator_engine) == HEAD_REVISION

        columns = {
            row[0]: row[1:]
            for row in connection.execute(
                text(
                    "SELECT column_name, data_type, is_nullable, column_default "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'products' AND table_name = 'products' "
                    "AND column_name = 'match_revision_id'"
                )
            ).all()
        }
        assert list(columns) == ["match_revision_id"]
        assert columns["match_revision_id"][0] == "uuid"
        assert columns["match_revision_id"][1] == "YES"
        assert columns["match_revision_id"][2] is None

        constraints = {
            row[0]: (row[1], row[2], row[3])
            for row in connection.execute(
                text(
                    "SELECT conname, contype, pg_get_constraintdef(oid), convalidated "
                    "FROM pg_constraint WHERE conname IN ("
                    "'uq_match_revisions_customer_id_id', 'fk_products_match_revision', "
                    "'uq_products_match_revision', 'ck_products_product_type', "
                    "'ck_products_type_shape', 'ck_products_type_hunt', "
                    "'pk_feedback_triage', 'fk_feedback_triage_customer', "
                    "'fk_feedback_triage_feedback', 'fk_feedback_triage_actor', "
                    "'uq_feedback_triage_feedback', 'ck_feedback_triage_verdict', "
                    "'ck_feedback_triage_note_length')"
                )
            ).all()
        }
        assert "ck_products_type_hunt" not in constraints
        assert set(constraints) == {
            "uq_match_revisions_customer_id_id",
            "fk_products_match_revision",
            "uq_products_match_revision",
            "ck_products_product_type",
            "ck_products_type_shape",
            "pk_feedback_triage",
            "fk_feedback_triage_customer",
            "fk_feedback_triage_feedback",
            "fk_feedback_triage_actor",
            "uq_feedback_triage_feedback",
            "ck_feedback_triage_verdict",
            "ck_feedback_triage_note_length",
        }
        assert all(row[2] for row in constraints.values())
        assert constraints["uq_match_revisions_customer_id_id"][0] == "u"
        assert "UNIQUE (customer_id, id)" in constraints["uq_match_revisions_customer_id_id"][1]
        assert constraints["fk_products_match_revision"][0] == "f"
        fk_def = constraints["fk_products_match_revision"][1]
        assert "FOREIGN KEY (customer_id, match_revision_id)" in fk_def
        assert "REFERENCES relevance.match_revisions(customer_id, id)" in fk_def
        assert constraints["uq_products_match_revision"][0] == "u"
        assert "UNIQUE (match_revision_id)" in constraints["uq_products_match_revision"][1]
        type_def = constraints["ck_products_product_type"][1]
        for product_type in ("ANALYSIS_BRIEF", "HUNT_REPORT", "INTEL_NOTIFICATION"):
            assert product_type in type_def
        shape_def = constraints["ck_products_type_shape"][1]
        assert "ANALYSIS_BRIEF" in shape_def
        assert "HUNT_REPORT" in shape_def
        assert "INTEL_NOTIFICATION" in shape_def
        assert "match_revision_id IS NOT NULL" in shape_def
        assert "match_revision_id IS NULL" in shape_def
        assert "hypothesis_id IS NULL" in shape_def
        assert "harness_run_id IS NULL" in shape_def

        assert constraints["pk_feedback_triage"][0] == "p"
        assert "PRIMARY KEY (id)" in constraints["pk_feedback_triage"][1]
        assert (
            "REFERENCES customers.organizations(id)"
            in constraints["fk_feedback_triage_customer"][1]
        )
        assert (
            "REFERENCES products.feedback_tasks(id)"
            in constraints["fk_feedback_triage_feedback"][1]
        )
        assert "REFERENCES identity.users(id)" in constraints["fk_feedback_triage_actor"][1]
        assert "UNIQUE (feedback_id)" in constraints["uq_feedback_triage_feedback"][1]
        verdict_def = constraints["ck_feedback_triage_verdict"][1]
        for verdict in ("USEFUL", "NOT_USEFUL", "NEEDS_FOLLOWUP"):
            assert verdict in verdict_def
        assert "char_length(note) <= 2000" in constraints["ck_feedback_triage_note_length"][1]

        triage_columns = {
            row[0]: row[1:]
            for row in connection.execute(
                text(
                    "SELECT column_name, data_type, is_nullable, column_default "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'products' AND table_name = 'feedback_triage'"
                )
            ).all()
        }
        assert set(triage_columns) == {
            "id", "customer_id", "feedback_id", "verdict", "note", "actor_id", "created_at",
        }
        assert triage_columns["id"][0] == "uuid"
        assert triage_columns["id"][1] == "NO"
        assert triage_columns["id"][2] is None
        assert triage_columns["customer_id"][1] == "NO"
        assert triage_columns["feedback_id"][1] == "NO"
        assert triage_columns["verdict"][0] == "text"
        assert triage_columns["verdict"][1] == "NO"
        assert triage_columns["note"][0] == "text"
        assert triage_columns["note"][1] == "YES"
        assert triage_columns["actor_id"][1] == "NO"
        assert triage_columns["created_at"][0] == "timestamp with time zone"
        assert triage_columns["created_at"][1] == "NO"
        assert "now()" in str(triage_columns["created_at"][2])

        trigger = connection.execute(
            text(
                "SELECT t.tgenabled, pg_get_triggerdef(t.oid) "
                "FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'products' AND c.relname = 'feedback_triage' "
                "AND t.tgname = 'trg_products_feedback_triage_immutable' AND NOT t.tgisinternal"
            )
        ).one_or_none()
        assert trigger is not None
        assert trigger[0] == "O"
        assert "BEFORE DELETE OR UPDATE ON products.feedback_triage" in trigger[1]
        assert "EXECUTE FUNCTION app.forbid_mutation()" in trigger[1]

        rls = connection.execute(
            text(
                "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'products' AND c.relname = 'feedback_triage'"
            )
        ).one()
        assert tuple(rls) == (True, True)

        triage_policies = {
            row[0]: (row[1], row[2], row[3], row[4])
            for row in connection.execute(
                text(
                    "SELECT policyname, cmd, roles::text, coalesce(qual, ''), "
                    "coalesce(with_check, '') FROM pg_policies "
                    "WHERE schemaname = 'products' AND tablename = 'feedback_triage'"
                )
            ).all()
        }
        assert set(triage_policies) == {
            "feedback_triage_scope",
            "feedback_triage_migrator",
            "feedback_triage_insert",
        }
        assert triage_policies["feedback_triage_scope"][0] == "SELECT"
        assert "current_customer_ids()" in triage_policies["feedback_triage_scope"][2]
        assert triage_policies["feedback_triage_migrator"][0] == "ALL"
        assert "cyberjab_migrator" in triage_policies["feedback_triage_migrator"][1]
        assert triage_policies["feedback_triage_insert"][0] == "INSERT"
        insert_check = triage_policies["feedback_triage_insert"][3]
        assert "current_customer_ids()" in insert_check
        for fragment in (
            "products.feedback_tasks",
            "products.deliveries",
            "products.products",
            "f.id = feedback_triage.feedback_id",
            "f.customer_id = feedback_triage.customer_id",
            "d.customer_id = feedback_triage.customer_id",
            "p.customer_id = feedback_triage.customer_id",
        ):
            assert fragment in insert_check

        product_policies = {
            row[0]: (row[1], row[2])
            for row in connection.execute(
                text(
                    "SELECT policyname, coalesce(qual, ''), coalesce(with_check, '') "
                    "FROM pg_policies WHERE schemaname = 'products' "
                    "AND tablename = 'products' "
                    "AND policyname IN ('products_insert', 'products_update')"
                )
            ).all()
        }
        assert set(product_policies) == {"products_insert", "products_update"}
        for name in ("products_insert", "products_update"):
            qual, check = product_policies[name]
            text_def = qual + " " + check
            for fragment in (
                "INTEL_NOTIFICATION",
                "match_revision_id IS NOT NULL",
                "relevance.match_revisions mr",
                "mr.id = products.match_revision_id",
                "mr.customer_id = products.customer_id",
                "analysis.hypotheses",
                "harness.authorized_run",
                "HUNT_REPORT",
            ):
                assert fragment in text_def, (name, fragment)
        assert "current_revision_id" in product_policies["products_update"][1]

        privileges = connection.execute(
            text(
                "SELECT has_table_privilege('cyberjab_app', 'products.feedback_triage', "
                "'SELECT'), has_table_privilege('cyberjab_app', "
                "'products.feedback_triage', 'INSERT'), "
                "has_table_privilege('cyberjab_app', 'products.feedback_triage', 'UPDATE'), "
                "has_table_privilege('cyberjab_app', 'products.feedback_triage', 'DELETE'), "
                "has_table_privilege('cyberjab_app', 'products.feedback_triage', 'TRUNCATE'), "
                "has_table_privilege('cyberjab_app', 'products.feedback_triage', 'TRIGGER')"
            )
        ).one()
        assert tuple(privileges) == (True, True, False, False, False, False)
        public_grants = connection.execute(
            text(
                "SELECT count(*) FROM pg_class c, "
                "aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a "
                "WHERE c.oid = 'products.feedback_triage'::regclass AND a.grantee = 0"
            )
        ).scalar_one()
        assert public_grants == 0

        for trigger_name in IMMUTABLE_TRIGGERS:
            assert (
                connection.execute(
                    text(
                        "SELECT t.tgenabled FROM pg_trigger t WHERE t.tgname = :name"
                    ),
                    {"name": trigger_name},
                ).scalar_one()
                == "O"
            ), trigger_name


@db
def test_intel_notification_shape_fk_unique_and_rls(
    intel_db: tuple[Engine, Engine],
) -> None:
    migrator_engine, runtime = intel_db
    _create_run(
        runtime, run_id=RUN_A, customer_id=CUSTOMER_A, user_id=ANALYST_A, idempotency="1" * 64
    )
    _create_intel_chain(runtime)

    with migrator_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT product_type, hypothesis_id, harness_run_id, match_revision_id, "
                "current_revision_id FROM products.products WHERE id = :id"
            ),
            {"id": INTEL_PRODUCT},
        ).one()
        assert tuple(row) == ("INTEL_NOTIFICATION", None, None, MATCH_REV_A, INTEL_REVISION)
        status = connection.execute(
            text(
                "SELECT f.status, t.verdict, t.note, t.actor_id "
                "FROM products.feedback_tasks f JOIN products.feedback_triage t "
                "ON t.feedback_id = f.id WHERE f.id = :id"
            ),
            {"id": INTEL_FEEDBACK},
        ).one()
        assert tuple(status) == ("DRAFT", "USEFUL", None, ANALYST_A)
        assert connection.execute(
            text("SELECT created_at IS NOT NULL FROM products.feedback_triage WHERE id = :id"),
            {"id": INTEL_TRIAGE},
        ).scalar_one() is True

    # One product per match revision: a second product for the same revision is refused.
    with pytest.raises(DBAPIError) as duplicate, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by) VALUES "
                "(:id, :customer, NULL, 'INTEL_NOTIFICATION', NULL, :match_rev, :user)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "match_rev": MATCH_REV_A,
                "user": ANALYST_A,
            },
        )
    assert _sqlstate(duplicate.value) == "23505"

    # Shape CHECK branches (exercised via the bypassing owner so RLS cannot mask
    # the constraint error): old types cannot carry a match revision, INTEL
    # cannot carry a run or hypothesis, and INTEL requires a match revision.
    for statement, params in (
        (
            "INSERT INTO products.products "
            "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
            "match_revision_id, created_by) VALUES "
            "(:id, :customer, NULL, 'ANALYSIS_BRIEF', NULL, :match_rev, :user)",
            {"id": uuid.uuid4(), "customer": CUSTOMER_A, "match_rev": MATCH_REV_A2,
             "user": ANALYST_A},
        ),
        (
            "INSERT INTO products.products "
            "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
            "match_revision_id, created_by) VALUES "
            "(:id, :customer, NULL, 'HUNT_REPORT', :run_id, :match_rev, :user)",
            {"id": uuid.uuid4(), "customer": CUSTOMER_A, "run_id": RUN_A,
             "match_rev": MATCH_REV_A2, "user": ANALYST_A},
        ),
        (
            "INSERT INTO products.products "
            "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
            "match_revision_id, created_by) VALUES "
            "(:id, :customer, NULL, 'INTEL_NOTIFICATION', :run_id, :match_rev, :user)",
            {"id": uuid.uuid4(), "customer": CUSTOMER_A, "run_id": RUN_A,
             "match_rev": MATCH_REV_A2, "user": ANALYST_A},
        ),
        (
            "INSERT INTO products.products "
            "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
            "match_revision_id, created_by) VALUES "
            "(:id, :customer, NULL, 'INTEL_NOTIFICATION', NULL, NULL, :user)",
            {"id": uuid.uuid4(), "customer": CUSTOMER_A, "user": ANALYST_A},
        ),
        (
            "INSERT INTO products.products "
            "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
            "match_revision_id, created_by) VALUES "
            "(:id, :customer, NULL, 'BRIEF', NULL, :match_rev, :user)",
            {"id": uuid.uuid4(), "customer": CUSTOMER_A, "match_rev": MATCH_REV_A2,
             "user": ANALYST_A},
        ),
    ):
        with pytest.raises(DBAPIError) as invalid, migrator_engine.begin() as connection:
            connection.execute(text(statement), params)
        assert _sqlstate(invalid.value) == "23514"

    # INTEL with a hypothesis reference is refused by the shape CHECK.
    with pytest.raises(DBAPIError) as hypothesis_ref, migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by) VALUES "
                "(:id, :customer, :hypothesis, 'INTEL_NOTIFICATION', NULL, :match_rev, :user)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "hypothesis": uuid.uuid4(),
                "match_rev": MATCH_REV_A2,
                "user": ANALYST_A,
            },
        )
    assert _sqlstate(hypothesis_ref.value) == "23514"

    # Another tenant's match revision is refused even when the caller claims
    # access to both tenants (RLS branch), and the composite FK refuses the
    # mismatched (customer_id, match_revision_id) pair for the bypassing owner.
    with pytest.raises(DBAPIError) as foreign_rls, runtime.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(ANALYST_A)}
        )
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": f"{CUSTOMER_A},{CUSTOMER_B}"},
        )
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by) VALUES "
                "(:id, :customer, NULL, 'INTEL_NOTIFICATION', NULL, :match_rev, :user)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "match_rev": MATCH_REV_B,
                "user": ANALYST_A,
            },
        )
    assert _sqlstate(foreign_rls.value) == "42501"

    with pytest.raises(DBAPIError) as foreign_fk, migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by) VALUES "
                "(:id, :customer, NULL, 'INTEL_NOTIFICATION', NULL, :match_rev, :user)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "match_rev": MATCH_REV_B,
                "user": ANALYST_A,
            },
        )
    assert _sqlstate(foreign_fk.value) == "23503"

    # Filing a product under tenant B with A's identity is refused by RLS.
    with pytest.raises(DBAPIError) as rls, runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, product_type, harness_run_id, "
                "match_revision_id, created_by) VALUES "
                "(:id, :customer, NULL, 'INTEL_NOTIFICATION', NULL, :match_rev, :user)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_B,
                "match_rev": MATCH_REV_B,
                "user": ANALYST_A,
            },
        )
    assert _sqlstate(rls.value) == "42501"


@db
def test_feedback_triage_rls_append_only_checks_and_tenant_chain(
    intel_db: tuple[Engine, Engine],
) -> None:
    migrator_engine, runtime = intel_db
    _create_intel_chain(runtime)
    _create_chain(
        runtime,
        product_type="INTEL_NOTIFICATION",
        product=INTEL_PRODUCT_B,
        revision=INTEL_REVISION_B,
        export=INTEL_EXPORT_B,
        delivery=INTEL_DELIVERY_B,
        feedback=INTEL_FEEDBACK_B,
        triage=INTEL_TRIAGE_B,
        customer=CUSTOMER_B,
        user=ANALYST_B,
        match_revision_id=MATCH_REV_B,
        digest_char="e",
    )

    with runtime.connect() as connection:
        _scope(connection, CUSTOMER_A, ANALYST_A)
        assert connection.execute(
            text("SELECT id::text FROM products.feedback_triage")
        ).scalars().all() == [str(INTEL_TRIAGE)]
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": f"{CUSTOMER_A},{CUSTOMER_B}"},
        )
        assert set(
            connection.execute(
                text("SELECT id::text FROM products.feedback_triage")
            ).scalars().all()
        ) == {str(INTEL_TRIAGE), str(INTEL_TRIAGE_B)}

    # A triage row must follow the feedback_tasks -> deliveries -> products chain.
    with pytest.raises(DBAPIError) as chain, runtime.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(ANALYST_A)}
        )
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": f"{CUSTOMER_A},{CUSTOMER_B}"},
        )
        connection.execute(
            text(
                "INSERT INTO products.feedback_triage "
                "(id, customer_id, feedback_id, verdict, actor_id) VALUES "
                "(:id, :customer, :feedback, 'USEFUL', :actor)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "feedback": INTEL_FEEDBACK_B,
                "actor": ANALYST_A,
            },
        )
    assert _sqlstate(chain.value) == "42501"

    # CHECK constraints: verdict set and note length; duplicate feedback_id.
    for verdict, note, expected in (
        ("MAYBE", None, "23514"),
        ("USEFUL", "x" * 2001, "23514"),
        ("NOT_USEFUL", None, "23505"),
    ):
        with pytest.raises(DBAPIError) as invalid, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, ANALYST_A)
            connection.execute(
                text(
                    "INSERT INTO products.feedback_triage "
                    "(id, customer_id, feedback_id, verdict, note, actor_id) VALUES "
                    "(:id, :customer, :feedback, :verdict, :note, :actor)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "feedback": INTEL_FEEDBACK,
                    "verdict": verdict,
                    "note": note,
                    "actor": ANALYST_A,
                },
            )
        assert _sqlstate(invalid.value) == expected, (verdict, note)

    # cyberjab_app has no UPDATE/DELETE grant on the append-only table.
    for statement in (
        "UPDATE products.feedback_triage SET verdict = 'NOT_USEFUL' WHERE id = :id",
        "DELETE FROM products.feedback_triage WHERE id = :id",
    ):
        with pytest.raises(DBAPIError) as mutation, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, ANALYST_A)
            connection.execute(text(statement), {"id": INTEL_TRIAGE})
        assert _sqlstate(mutation.value) == "42501"

    # Even the migrator's UPDATE/DELETE is blocked by app.forbid_mutation().
    for statement in (
        "UPDATE products.feedback_triage SET verdict = 'NOT_USEFUL' WHERE id = :id",
        "DELETE FROM products.feedback_triage WHERE id = :id",
    ):
        with pytest.raises(DBAPIError) as immutable, migrator_engine.begin() as connection:
            connection.execute(text(statement), {"id": INTEL_TRIAGE})
        assert _sqlstate(immutable.value) == "42501"

    with migrator_engine.connect() as connection:
        assert connection.execute(
            text("SELECT status FROM products.feedback_tasks WHERE id = :id"),
            {"id": INTEL_FEEDBACK},
        ).scalar_one() == "DRAFT"


@db
def test_guard_refuses_downgrade_with_intel_product_and_waived_downgrade_is_reversible(
    intel_db: tuple[Engine, Engine],
) -> None:
    migrator_engine, runtime = intel_db
    _create_intel_chain(runtime)

    refused = _alembic("downgrade", "0047")
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, output
    assert GUARD_MESSAGE in output
    assert "app.allow_m13_notification_drop=true" in output
    assert _version(migrator_engine) == HEAD_REVISION
    with migrator_engine.connect() as connection:
        assert connection.execute(
            text("SELECT to_regclass('products.feedback_triage')")
        ).scalar_one() is not None
        assert connection.execute(
            text("SELECT count(*) FROM products.products WHERE id = :id"),
            {"id": INTEL_PRODUCT},
        ).scalar_one() == 1
        assert connection.execute(
            text("SELECT count(*) FROM products.feedback_triage WHERE id = :id"),
            {"id": INTEL_TRIAGE},
        ).scalar_one() == 1
        assert connection.execute(
            text("SELECT count(*) FROM products.deliveries WHERE id = :id"),
            {"id": INTEL_DELIVERY},
        ).scalar_one() == 1
        assert connection.execute(
            text(
                "SELECT count(*) FROM pg_trigger WHERE tgname = "
                "'trg_products_feedback_triage_immutable'"
            )
        ).scalar_one() == 1

    waived = _alembic("downgrade", "0047", waiver=True)
    assert waived.returncode == 0, waived.stdout + waived.stderr
    assert _version(migrator_engine) == PREVIOUS_REVISION
    with migrator_engine.connect() as connection:
        assert _exists_connection(connection, "products.feedback_triage") is False
        for regclass in (
            "products.feedback_tasks",
            "products.deliveries",
            "products.export_artifacts",
            "products.product_revisions",
            "products.products",
        ):
            assert _exists_connection(connection, regclass) is True, regclass
        tables = (
            "products.products",
            "products.product_revisions",
            "products.export_artifacts",
            "products.deliveries",
            "products.feedback_tasks",
        )
        for table in tables:
            assert connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE id IN (:a, :b, :c, :d, :e, :f)"),
                {
                    "a": INTEL_PRODUCT,
                    "b": INTEL_REVISION,
                    "c": INTEL_EXPORT,
                    "d": INTEL_DELIVERY,
                    "e": INTEL_FEEDBACK,
                    "f": INTEL_TRIAGE,
                },
            ).scalar_one() == 0, table
        assert connection.execute(
            text("SELECT count(*) FROM relevance.match_revisions WHERE id = :id"),
            {"id": MATCH_REV_A},
        ).scalar_one() == 1
        assert connection.execute(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_schema = 'products' AND table_name = 'products' "
                "AND column_name = 'match_revision_id'"
            )
        ).scalar_one() == 0
        assert connection.execute(
            text(
                "SELECT count(*) FROM pg_constraint WHERE conname = "
                "'uq_match_revisions_customer_id_id'"
            )
        ).scalar_one() == 0
        constraints = {
            row[0]: row[1]
            for row in connection.execute(
                text(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname IN ('ck_products_type_hunt', 'ck_products_type_shape', "
                    "'ck_products_product_type')"
                )
            ).all()
        }
        assert "ck_products_type_shape" not in constraints
        assert "ck_products_type_hunt" in constraints
        assert "HUNT_REPORT" in constraints["ck_products_type_hunt"]
        assert "ANALYSIS_BRIEF" in constraints["ck_products_type_hunt"]
        assert "INTEL_NOTIFICATION" not in constraints["ck_products_product_type"]
        assert "HUNT_REPORT" in constraints["ck_products_product_type"]
        policies = {
            row[0]: row[1] + " " + row[2]
            for row in connection.execute(
                text(
                    "SELECT policyname, coalesce(qual, ''), coalesce(with_check, '') "
                    "FROM pg_policies WHERE schemaname = 'products' "
                    "AND tablename = 'products' "
                    "AND policyname IN ('products_insert', 'products_update')"
                )
            ).all()
        }
        assert set(policies) == {"products_insert", "products_update"}
        for name, definition in policies.items():
            assert "INTEL_NOTIFICATION" not in definition, name
            assert "match_revision_id" not in definition, name
            assert "HUNT_REPORT" in definition, name
            assert "harness.authorized_run" in definition, name
            assert "analysis.hypotheses" in definition, name
        assert "current_revision_id" in policies["products_update"]
        for trigger_name in IMMUTABLE_TRIGGERS:
            assert connection.execute(
                text("SELECT tgenabled FROM pg_trigger WHERE tgname = :name"),
                {"name": trigger_name},
            ).scalar_one() == "O", trigger_name

    restored = _alembic("upgrade", "head")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    with migrator_engine.connect() as connection:
        assert connection.execute(
            text("SELECT to_regclass('products.feedback_triage')")
        ).scalar_one() is not None
        assert connection.execute(
            text("SELECT count(*) FROM products.feedback_triage")
        ).scalar_one() == 0
        assert connection.execute(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_schema = 'products' AND table_name = 'products' "
                "AND column_name = 'match_revision_id'"
            )
        ).scalar_one() == 1


@db
def test_guard_refuses_downgrade_with_only_feedback_triage_and_preserves_old_products(
    intel_db: tuple[Engine, Engine],
) -> None:
    migrator_engine, runtime = intel_db
    _create_run(
        runtime, run_id=RUN_A, customer_id=CUSTOMER_A, user_id=ANALYST_A, idempotency="1" * 64
    )
    _create_chain(
        runtime,
        product_type="HUNT_REPORT",
        product=HUNT_PRODUCT,
        revision=HUNT_REVISION,
        export=HUNT_EXPORT,
        delivery=HUNT_DELIVERY,
        feedback=HUNT_FEEDBACK,
        triage=HUNT_TRIAGE,
        customer=CUSTOMER_A,
        user=ANALYST_A,
        harness_run_id=RUN_A,
        digest_char="d",
    )
    with migrator_engine.connect() as connection:
        assert connection.execute(
            text("SELECT count(*) FROM products.products WHERE product_type = 'INTEL_NOTIFICATION'")
        ).scalar_one() == 0
        assert connection.execute(
            text("SELECT count(*) FROM products.feedback_triage WHERE id = :id"),
            {"id": HUNT_TRIAGE},
        ).scalar_one() == 1

    refused = _alembic("downgrade", "0047")
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, output
    assert GUARD_MESSAGE in output
    assert "app.allow_m13_notification_drop=true" in output
    assert _version(migrator_engine) == HEAD_REVISION
    with migrator_engine.connect() as connection:
        assert connection.execute(
            text("SELECT to_regclass('products.feedback_triage')")
        ).scalar_one() is not None
        assert connection.execute(
            text("SELECT count(*) FROM products.feedback_triage WHERE id = :id"),
            {"id": HUNT_TRIAGE},
        ).scalar_one() == 1

    waived = _alembic("downgrade", "0047", waiver=True)
    assert waived.returncode == 0, waived.stdout + waived.stderr
    assert _version(migrator_engine) == PREVIOUS_REVISION
    with migrator_engine.connect() as connection:
        assert connection.execute(
            text("SELECT to_regclass('products.feedback_triage')")
        ).scalar_one() is None
        assert connection.execute(
            text(
                "SELECT product_type, harness_run_id, hypothesis_id FROM products.products "
                "WHERE id = :id"
            ),
            {"id": HUNT_PRODUCT},
        ).one() == ("HUNT_REPORT", RUN_A, None)
        for table, row_id in (
            ("products.product_revisions", HUNT_REVISION),
            ("products.export_artifacts", HUNT_EXPORT),
            ("products.deliveries", HUNT_DELIVERY),
            ("products.feedback_tasks", HUNT_FEEDBACK),
        ):
            assert connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE id = :id"), {"id": row_id}
            ).scalar_one() == 1, table
        assert connection.execute(
            text("SELECT current_revision_id FROM products.products WHERE id = :id"),
            {"id": HUNT_PRODUCT},
        ).scalar_one() == HUNT_REVISION

    # Re-enabled immutable triggers still block destructive statements.
    with pytest.raises(DBAPIError) as immutable, migrator_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM products.feedback_tasks WHERE id = :id"), {"id": HUNT_FEEDBACK}
        )
    assert _sqlstate(immutable.value) == "42501"

    restored = _alembic("upgrade", "head")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    with migrator_engine.connect() as connection:
        assert connection.execute(
            text("SELECT count(*) FROM products.feedback_triage")
        ).scalar_one() == 0
        assert connection.execute(
            text("SELECT count(*) FROM products.products WHERE id = :id"),
            {"id": HUNT_PRODUCT},
        ).scalar_one() == 1


def _exists_connection(connection: Connection, regclass: str) -> bool:
    found = connection.execute(
        text("SELECT to_regclass(:name)"), {"name": regclass}
    ).scalar()
    return found is not None
