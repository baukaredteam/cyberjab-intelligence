"""The 0045 harness schema, its definer surface, guard and head pins.

Pure tests pin the migration contract and the repository-wide head pin.
Database tests run against the disposable test database and skip when its URLs
are unset; they prove RLS/definer isolation, idempotency, CAS, append-only
enforcement, the P3-01 substring check and the owner-waived downgrade.
"""

from __future__ import annotations

import json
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

from app.core.db import APPLICATION_SCHEMAS, assert_unprivileged_runtime_role

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
MIGRATION = BACKEND_DIR / "alembic" / "versions" / "0045_harness_schema.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0051"
PREVIOUS_REVISION = "0044"
GUARD_MESSAGE = "0045 downgrade drops the M11 harness objects"
TABLES = (
    "harness.runs",
    "harness.run_events",
    "harness.artifacts",
    "harness.gate_results",
)
FUNCTIONS = (
    "authorized_runs",
    "authorized_run",
    "authorized_run_events",
    "authorized_artifacts",
    "authorized_artifact",
    "authorized_gate_results",
    "create_run",
    "next_run_event_seq",
    "append_run_event",
    "append_artifact",
    "append_gate_result",
    "cas_run_state",
    "cas_artifact_status",
    "cancel_run",
)
GUARD_FUNCTIONS = ("guard_run_mutation", "guard_artifact_mutation")
FUNCTION_SIGNATURES = (
    "harness.authorized_runs(uuid[])",
    "harness.authorized_run(uuid, uuid[])",
    "harness.authorized_run_events(uuid, uuid[])",
    "harness.authorized_artifacts(uuid, uuid[])",
    "harness.authorized_artifact(uuid, uuid[])",
    "harness.authorized_gate_results(uuid, uuid[])",
    "harness.create_run(uuid, uuid, text, jsonb, uuid, text, jsonb)",
    "harness.next_run_event_seq(uuid, uuid)",
    "harness.append_run_event(uuid, uuid, uuid, integer, text, text, uuid, uuid, text, jsonb)",
    (
        "harness.append_artifact(uuid, uuid, uuid, text, text, integer, uuid, jsonb, text, "
        "uuid, uuid, text, uuid, uuid, uuid)"
    ),
    "harness.append_gate_result(uuid, uuid, uuid, uuid, text, text, text, jsonb, uuid)",
    "harness.cas_run_state(uuid, uuid, uuid, text, text)",
    "harness.cas_artifact_status(uuid, uuid, uuid, text)",
    "harness.cancel_run(uuid, uuid, uuid, text)",
)

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000125a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000125b00")
USER_A = uuid.UUID("00000000-0000-4000-8000-000000125a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000125a02")
USER_B = uuid.UUID("00000000-0000-4000-8000-000000125b01")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000125101")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000125102")
REPORT_A2 = uuid.UUID("00000000-0000-4000-8000-000000125103")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-000000125201")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-000000125202")
REVISION_A2 = uuid.UUID("00000000-0000-4000-8000-000000125203")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000125301")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000125302")
MATCH_A2 = uuid.UUID("00000000-0000-4000-8000-000000125303")
HYPOTHESIS = uuid.UUID("00000000-0000-4000-8000-000000125401")
RUN = uuid.UUID("00000000-0000-4000-8000-000000125701")
ARTIFACT = uuid.UUID("00000000-0000-4000-8000-000000125801")
CHILD = uuid.UUID("00000000-0000-4000-8000-000000125802")
QUOTE = "Synthetic sentence used as a verbatim hunt evidence quote."
DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64
DIGEST_D = "d" * 64
DIGEST_E = "e" * 64
DIGEST_F = "f" * 64
DIGEST_CONTENT = "1" * 64
ADMIRALTY = {
    "sourceReliability": "B",
    "informationCredibility": "2",
    "confidence": "MODERATE",
}
AQL = {
    "query": "SELECT * FROM events WHERE eventname = 'Synthetic'",
    "mapping": [],
    "staticCheck": "PASS",
}
BUDGET = {"maxTokens": 1000, "maxCost": 5, "maxToolCalls": 10, "maxStages": 8}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def test_migration_chain_is_additive() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0045"' in source
    assert 'down_revision = "0044"' in source
    assert "CREATE SCHEMA harness" in source
    assert "execution_approvals" not in source
    assert "CREATE OR REPLACE FUNCTION hunting.insert_hunt_hypothesis_evidence" in source
    assert "position(p_quote IN rr.summary) > 0" in source
    assert "verified evidence quote must be an exact substring" in source
    assert "of the authorized report revision" in source
    assert "AND r.report_revision_id = p_report_revision_id" in source
    assert "harness run is terminal" in source
    assert "IF p_outcome IN ('ACCEPT', 'REJECT') AND EXISTS (" not in source


def test_rls_definers_guards_and_constraints_are_declared() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert "TABLES = (RUNS, RUN_EVENTS, ARTIFACTS, GATE_RESULTS)" in source
    assert "ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in source
    assert "ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in source
    assert "SECURITY DEFINER" in source
    assert "SET search_path = pg_catalog" in source
    assert "app.forbid_mutation()" in source
    assert "app.allow_m11_drop" in source
    for name in (
        "uq_harness_runs_idempotency",
        "uq_harness_runs_customer_id",
        "uq_harness_artifacts_idempotency",
        "uq_harness_run_events_seq",
        "uq_harness_artifact_active_per_stage",
        "uq_harness_human_final_decision",
        "uq_profile_revisions_customer_id",
        "uq_inventory_revisions_customer_id",
        "fk_harness_artifacts_run",
        "fk_harness_run_events_artifact",
        "fk_harness_gate_results_artifact",
        "fk_harness_artifacts_parent",
        "fk_harness_artifacts_match",
        "fk_harness_artifacts_revision",
    ):
        assert name in source, name


def test_downgrade_guard_is_the_first_statement() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    downgrade = source[source.index("def downgrade") :]
    assert downgrade.index("app.allow_m11_drop") < downgrade.index("DROP TABLE")
    assert downgrade.index("app.allow_m11_drop") < downgrade.index("DROP FUNCTION")
    assert "EXISTS (SELECT 1 FROM harness.runs)" in downgrade
    assert "EXISTS (SELECT 1 FROM harness.run_events)" in downgrade
    assert "EXISTS (SELECT 1 FROM harness.artifacts)" in downgrade
    assert "EXISTS (SELECT 1 FROM harness.gate_results)" in downgrade
    assert "with_substring_check=False" in downgrade


def test_no_active_head_pin_still_says_0044() -> None:
    pinned: list[tuple[Path, int, str]] = []
    candidates: list[Path] = sorted((BACKEND_DIR / "tests").glob("*.py"))
    candidates += [
        REPO_ROOT / "scripts" / "test.ps1",
        REPO_ROOT / "scripts" / "m3-e2e-prepare.mjs",
        REPO_ROOT / ".github" / "workflows" / "ci.yml",
    ]
    pattern = re.compile(
        r'HEAD_REVISION\s*=\s*"0044"'
        r'|EXPECTED_HEAD[^\n]*["\']0044["\']'
        r'|\?\?\s*["\']0044["\']'
        r'|_version\([^)]*\)\s*==\s*"0044"'
    )
    this_file = Path(__file__).resolve()
    for path in candidates:
        if not path.exists() or path.resolve() == this_file:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                pinned.append((path, number, line.strip()))
    assert not pinned, f"stale 0044 head pins: {pinned}"


def test_sql_seed_head_pins_accept_0045_and_gate_lists_the_new_probes() -> None:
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
        "0045_harness_seed.sql",
        "0045_harness_probe.sql",
        "0045_harness_cleanup.sql",
        "0046_hunt_report_seed.sql",
        "0046_hunt_report_probe.sql",
        "0046_hunt_report_cleanup.sql",
    ):
        assert probe in gate


def test_application_schemas_cover_all_twenty_schemas() -> None:
    expected = {
        "app", "identity", "customers", "intelligence", "relevance", "analysis",
        "assessment", "review", "products", "search", "memory", "m6", "intel",
        "onboarding", "agents", "hunting", "governance", "operations", "harness",
        "copilot",
    }
    assert len(APPLICATION_SCHEMAS) == 20
    assert set(APPLICATION_SCHEMAS) == expected
    source = (BACKEND_DIR / "app" / "core" / "db.py").read_text(encoding="utf-8")
    assert "APPLICATION_SCHEMAS" in source
    assert "n.nspname IN :schemas" in source


def _alembic_environment() -> dict[str, str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return environment


def _alembic(*arguments: str, waiver: bool = False) -> subprocess.CompletedProcess[str]:
    environment = _alembic_environment()
    if waiver:
        environment["PGOPTIONS"] = "-c app.allow_m11_drop=true"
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


def _table_exists(engine: Engine, name: str) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(text(f"SELECT to_regclass('{name}')")).scalar_one()
            is not None
        )


def _sqlstate(error: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(error.value.orig, "sqlstate", None)


def _seed_reference_rows(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, '0045 harness tenant A', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar'), "
                "(:b, '0045 harness tenant B', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users "
                "(id, email, display_name, is_synthetic) VALUES "
                "(:a, '0045-analyst-a@example.test', '0045 analyst A', true), "
                "(:r, '0045-reviewer-a@example.test', '0045 reviewer A', true), "
                "(:b, '0045-analyst-b@example.test', '0045 analyst B', true) "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": USER_A, "r": REVIEWER_A, "b": USER_B},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:0045-schema-report-a'), "
                "(:b, 'feed:0045-schema-report-b'), "
                "(:c, 'feed:0045-schema-report-c') "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": REPORT_A, "b": REPORT_B, "c": REPORT_A2},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:ra, :a, 1, '0045 report A', :summary, ARRAY['synthetic-vpn'], "
                "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :da), "
                "(:rb, :b, 1, '0045 report B', :summary, ARRAY['synthetic-vpn'], "
                "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :db), "
                "(:rc, :c, 1, '0045 report C', :summary, ARRAY['synthetic-vpn'], "
                "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :da) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "ra": REVISION_A,
                "rb": REVISION_B,
                "rc": REVISION_A2,
                "a": REPORT_A,
                "b": REPORT_B,
                "c": REPORT_A2,
                "summary": QUOTE,
                "da": DIGEST_A,
                "db": DIGEST_B,
            },
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches "
                "(id, customer_id, report_id, current_revision_id) VALUES "
                "(:ma, :ca, :ra, NULL), (:mb, :cb, :rb, NULL), "
                "(:mc, :ca, :rc, NULL) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "ma": MATCH_A,
                "mb": MATCH_B,
                "mc": MATCH_A2,
                "ca": CUSTOMER_A,
                "cb": CUSTOMER_B,
                "ra": REPORT_A,
                "rb": REPORT_B,
                "rc": REPORT_A2,
            },
        )


def _reset(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    with engine.begin() as connection:
        if _table_exists(engine, "harness.runs"):
            for trigger in (
                "trg_harness_runs_guard",
                "trg_harness_artifacts_guard",
                "trg_harness_run_events_immutable",
                "trg_harness_gate_results_immutable",
            ):
                table = {
                    "trg_harness_runs_guard": "harness.runs",
                    "trg_harness_artifacts_guard": "harness.artifacts",
                    "trg_harness_run_events_immutable": "harness.run_events",
                    "trg_harness_gate_results_immutable": "harness.gate_results",
                }[trigger]
                connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
            for table in (
                "harness.gate_results",
                "harness.run_events",
                "harness.artifacts",
                "harness.runs",
            ):
                connection.execute(
                    text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                    {"a": CUSTOMER_A, "b": CUSTOMER_B},
                )
            for trigger, table in (
                ("trg_harness_gate_results_immutable", "harness.gate_results"),
                ("trg_harness_run_events_immutable", "harness.run_events"),
                ("trg_harness_artifacts_guard", "harness.artifacts"),
                ("trg_harness_runs_guard", "harness.runs"),
            ):
                connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))
        connection.execute(
            text(
                "ALTER TABLE governance.audit_events DISABLE TRIGGER "
                "trg_governance_audit_events_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "ALTER TABLE governance.audit_events ENABLE TRIGGER "
                "trg_governance_audit_events_immutable"
            )
        )
        if _table_exists(engine, "hunting.hunt_hypotheses"):
            for trigger, table in (
                ("trg_hunting_hunt_hypotheses_guard", "hunting.hunt_hypotheses"),
                (
                    "trg_hunting_hunt_hypothesis_evidence_immutable",
                    "hunting.hunt_hypothesis_evidence",
                ),
                (
                    "trg_hunting_hunt_hypothesis_feedback_immutable",
                    "hunting.hunt_hypothesis_feedback",
                ),
            ):
                connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
            connection.execute(
                text(
                    "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                    "WHERE customer_id IN (:a, :b)"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            for table in (
                "hunting.hunt_hypothesis_evidence",
                "hunting.hunt_hypothesis_feedback",
                "hunting.hunt_hypotheses",
            ):
                connection.execute(
                    text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                    {"a": CUSTOMER_A, "b": CUSTOMER_B},
                )
            for trigger, table in (
                (
                    "trg_hunting_hunt_hypothesis_feedback_immutable",
                    "hunting.hunt_hypothesis_feedback",
                ),
                (
                    "trg_hunting_hunt_hypothesis_evidence_immutable",
                    "hunting.hunt_hypothesis_evidence",
                ),
                ("trg_hunting_hunt_hypotheses_guard", "hunting.hunt_hypotheses"),
            ):
                connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))
        connection.execute(
            text("DELETE FROM relevance.matches WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions "
                "WHERE id IN (:a, :b, :c)"
            ),
            {"a": REVISION_A, "b": REVISION_B, "c": REVISION_A2},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:a, :b, :c)"),
            {"a": REPORT_A, "b": REPORT_B, "c": REPORT_A2},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:a, :r, :b)"),
            {"a": USER_A, "r": REVIEWER_A, "b": USER_B},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


@pytest.fixture(scope="module")
def engines() -> Iterator[tuple[Engine, Engine]]:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    _ensure_head(migrator)
    _seed_reference_rows(migrator)
    yield migrator, runtime
    _reset(migrator)
    runtime.dispose()
    migrator.dispose()


def _scope(
    connection: Connection, customer: uuid.UUID, user: uuid.UUID | None = None
) -> None:
    connection.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )
    connection.execute(
        text("SELECT set_config('app.user_id', :uid, true)"),
        {"uid": str(user) if user else ""},
    )


def _create_run(
    runtime: Engine,
    run_id: uuid.UUID = RUN,
    *,
    customer: uuid.UUID = CUSTOMER_A,
    user: uuid.UUID = USER_A,
    idempotency_key: str = DIGEST_CONTENT,
    trigger_ref: dict[str, object] | None = None,
    budget: dict[str, object] | None = None,
) -> tuple[uuid.UUID, bool]:
    with runtime.begin() as connection:
        _scope(connection, customer, user)
        row = connection.execute(
            text(
                "SELECT r.run_id, r.created FROM harness.create_run("
                ":id, :customer, 'REPORT_REVISION', CAST(:ref AS jsonb), "
                ":requester, :key, CAST(:budget AS jsonb)) r"
            ),
            {
                "id": run_id,
                "customer": customer,
                "ref": json.dumps(trigger_ref or {"reportId": str(REPORT_A)}),
                "requester": user,
                "key": idempotency_key,
                "budget": json.dumps(budget if budget is not None else BUDGET),
            },
        ).one()
    return uuid.UUID(str(row[0])), bool(row[1])


def _append_artifact(
    runtime: Engine,
    artifact_id: uuid.UUID = ARTIFACT,
    *,
    run_id: uuid.UUID = RUN,
    customer: uuid.UUID = CUSTOMER_A,
    user: uuid.UUID = USER_A,
    stage: str = "S0",
    artifact_type: str = "RUN_CONTEXT",
    parent: uuid.UUID | None = None,
    body: dict[str, object] | None = None,
    digest: str = DIGEST_C,
    report: uuid.UUID | None = REPORT_A,
    revision: uuid.UUID | None = REVISION_A,
    report_digest: str | None = DIGEST_A,
) -> uuid.UUID:
    with runtime.begin() as connection:
        _scope(connection, customer, user)
        value = connection.execute(
            text(
                "SELECT harness.append_artifact("
                ":id, :customer, :run, :stage, :type, 1, :parent, "
                "CAST(:body AS jsonb), :digest, :report, :revision, :report_digest, "
                "NULL, NULL, :created_by)"
            ),
            {
                "id": artifact_id,
                "customer": customer,
                "run": run_id,
                "stage": stage,
                "type": artifact_type,
                "parent": parent,
                "body": json.dumps(body or {"schemaVersion": 1, "note": "synthetic"}),
                "digest": digest,
                "report": report,
                "revision": revision,
                "report_digest": report_digest,
                "created_by": user,
            },
        ).scalar_one()
    return uuid.UUID(str(value))


def _append_gate(
    runtime: Engine,
    *,
    gate: str = "H1",
    outcome: str = "ACCEPT",
    artifact_id: uuid.UUID | None = ARTIFACT,
    run_id: uuid.UUID = RUN,
    customer: uuid.UUID = CUSTOMER_A,
    user: uuid.UUID = REVIEWER_A,
    details: dict[str, object] | None = None,
    reason: str | None = "REVIEWED",
    decided_by: uuid.UUID | None = None,
) -> uuid.UUID:
    with runtime.begin() as connection:
        _scope(connection, customer, user)
        value = connection.execute(
            text(
                "SELECT harness.append_gate_result("
                ":id, :customer, :run, :artifact, :gate, :outcome, :reason, "
                "CAST(:details AS jsonb), :decided_by)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": customer,
                "run": run_id,
                "artifact": artifact_id,
                "gate": gate,
                "outcome": outcome,
                "reason": reason,
                "details": json.dumps(details if details is not None else {}),
                "decided_by": decided_by if decided_by is not None else user,
            },
        ).scalar_one()
    return uuid.UUID(str(value))


@db
def test_head_is_0045_rls_is_enabled_and_forced_and_uniques_exist(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, _ = engines
    _ensure_head(migrator)
    with migrator.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE oid = ANY (CAST(:tables AS regclass[]))"
            ),
            {"tables": list(TABLES)},
        ).all()
        assert {row[0] for row in rows} == {
            "runs",
            "run_events",
            "artifacts",
            "gate_results",
        }
        assert all(row[1] and row[2] for row in rows)
        constraints = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conname IN ("
                    "'uq_profile_revisions_customer_id',"
                    "'uq_inventory_revisions_customer_id') AND contype = 'u'"
                )
            ).all()
        }
        assert constraints == {
            "uq_profile_revisions_customer_id",
            "uq_inventory_revisions_customer_id",
        }
        index = connection.execute(
            text(
                "SELECT to_regclass('intelligence.uq_report_revisions_id_digest')"
            )
        ).scalar_one()
        assert index is not None


@db
def test_definer_functions_privileges_and_ownership(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _ensure_head(migrator)
    assert_unprivileged_runtime_role(runtime)
    with migrator.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT p.proname, p.prosecdef, p.proconfig FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'harness' AND p.proname = ANY (:names)"
            ),
            {"names": list(FUNCTIONS) + list(GUARD_FUNCTIONS)},
        ).all()
        by_name = {row[0]: (row[1], row[2]) for row in rows}
        assert set(by_name) == set(FUNCTIONS) | set(GUARD_FUNCTIONS)
        for name in FUNCTIONS:
            is_definer, config = by_name[name]
            assert is_definer is True, name
            assert config is not None and "search_path=pg_catalog" in config, name
        for name in GUARD_FUNCTIONS:
            is_definer, config = by_name[name]
            assert is_definer is False, name
            assert config is not None and "search_path=pg_catalog" in config, name
        for table in TABLES:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                allowed = connection.execute(
                    text("SELECT has_table_privilege('cyberjab_app', :t, :p)"),
                    {"t": table, "p": privilege},
                ).scalar_one()
                assert allowed is False, f"{table} grants {privilege} to cyberjab_app"
        for signature in FUNCTION_SIGNATURES:
            allowed = connection.execute(
                text("SELECT has_function_privilege('cyberjab_app', :s, 'EXECUTE')"),
                {"s": signature},
            ).scalar_one()
            assert allowed is True, signature
        owned = connection.execute(
            text(
                "SELECT count(*) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = ANY (:schemas) "
                "AND pg_get_userbyid(c.relowner) = 'cyberjab_app'"
            ),
            {"schemas": list(APPLICATION_SCHEMAS)},
        ).scalar_one()
        assert owned == 0


@db
def test_run_events_artifacts_guards_and_idempotency(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        first_id, created = _create_run(runtime)
        assert first_id == RUN and created is True
        second_id, created_again = _create_run(runtime, uuid.uuid4())
        assert second_id == RUN and created_again is False

        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM harness.authorized_runs(:ids)"
                    ),
                    {"ids": [CUSTOMER_A]},
                ).scalar_one()
                == 1
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM harness.authorized_run(:run, :ids)"
                    ),
                    {"run": RUN, "ids": [CUSTOMER_A]},
                ).scalar_one()
                == 1
            )
            assert (
                connection.execute(
                    text("SELECT harness.next_run_event_seq(:c, :r)"),
                    {"c": CUSTOMER_A, "r": RUN},
                ).scalar_one()
                == 2
            )
            for seq, payload in ((3, "{}"), (2, '{"token":"synthetic"}')):
                with pytest.raises(DBAPIError) as bad, connection.begin_nested():
                    connection.execute(
                        text(
                            "SELECT harness.append_run_event("
                            "gen_random_uuid(), :c, :r, :seq, 'S0', 'STAGE_STARTED', "
                            "NULL, :u, 'USER', CAST(:payload AS jsonb))"
                        ),
                        {
                            "c": CUSTOMER_A,
                            "r": RUN,
                            "seq": seq,
                            "u": USER_A,
                            "payload": payload,
                        },
                    )
                assert _sqlstate(bad) == "23514"
            event_id = connection.execute(
                text(
                    "SELECT harness.append_run_event("
                    "gen_random_uuid(), :c, :r, 2, 'S0', 'STAGE_STARTED', "
                    "NULL, :u, 'USER', '{\"stageCode\":\"S0\"}'::jsonb)"
                ),
                {"c": CUSTOMER_A, "r": RUN, "u": USER_A},
            ).scalar_one()
            assert event_id is not None
            assert (
                connection.execute(
                    text("SELECT harness.next_run_event_seq(:c, :r)"),
                    {"c": CUSTOMER_A, "r": RUN},
                ).scalar_one()
                == 3
            )

        created_artifact = _append_artifact(runtime)
        duplicate_artifact = _append_artifact(runtime, uuid.uuid4(), body={"x": 1})
        assert created_artifact == ARTIFACT and duplicate_artifact == ARTIFACT
        with migrator.connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM harness.artifacts "
                        "WHERE customer_id = :c AND run_id = :r"
                    ),
                    {"c": CUSTOMER_A, "r": RUN},
                ).scalar_one()
                == 1
            )
        with pytest.raises(DBAPIError) as cross_report:
            _append_artifact(
                runtime,
                uuid.uuid4(),
                stage="S1",
                artifact_type="INTEL_BRIEF",
                revision=REVISION_A2,
                digest=DIGEST_D,
            )
        assert _sqlstate(cross_report) == "42501"
        with pytest.raises(DBAPIError) as active, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT harness.append_artifact("
                    "gen_random_uuid(), :c, :r, 'S0', 'RUN_CONTEXT', 1, NULL, "
                    "'{}'::jsonb, :digest, NULL, NULL, NULL, NULL, NULL, :u)"
                ),
                {
                    "c": CUSTOMER_A,
                    "r": RUN,
                    "digest": DIGEST_D,
                    "u": USER_A,
                },
            )
        assert _sqlstate(active) == "23505"
        child = _append_artifact(
            runtime, CHILD, parent=ARTIFACT, digest=DIGEST_E, body={"rev": 1}
        )
        assert child == CHILD

        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(text("UPDATE harness.run_events SET payload = '{}'"))
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(text("DELETE FROM harness.run_events"))
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(
                text("UPDATE harness.runs SET status = 'FAILED' WHERE id = :r"),
                {"r": RUN},
            )
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(
                text("SELECT set_config('app.harness_run_cas', 'true', true)")
            )
            connection.execute(
                text("UPDATE harness.runs SET trigger_ref = '{}'::jsonb WHERE id = :r"),
                {"r": RUN},
            )
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(
                text("SELECT set_config('app.harness_run_cas', 'true', true)")
            )
            connection.execute(
                text("DELETE FROM harness.runs WHERE id = :r"), {"r": RUN}
            )
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(
                text("SELECT set_config('app.harness_artifact_cas', 'true', true)")
            )
            connection.execute(
                text(
                    "UPDATE harness.artifacts SET body = '{}'::jsonb WHERE id = :a"
                ),
                {"a": ARTIFACT},
            )

        with pytest.raises(DBAPIError) as budget_error, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT * FROM harness.create_run("
                    ":id, :c, 'REPORT_REVISION', '{}'::jsonb, :u, :key, "
                    "CAST(:budget AS jsonb))"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": CUSTOMER_A,
                    "u": USER_A,
                    "key": "2" * 64,
                    "budget": json.dumps(
                        {"maxTokens": 1, "maxCost": 1, "maxToolCalls": 1}
                    ),
                },
            )
        assert _sqlstate(budget_error) == "23514"
        with pytest.raises(DBAPIError) as digest_error, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT harness.append_artifact("
                    "gen_random_uuid(), :c, :r, 'S1', 'INTEL_BRIEF', 1, NULL, "
                    "'{}'::jsonb, 'not-a-digest', NULL, NULL, NULL, NULL, NULL, :u)"
                ),
                {"c": CUSTOMER_A, "r": RUN, "u": USER_A},
            )
        assert _sqlstate(digest_error) == "23514"
    finally:
        _reset(migrator)


@db
def test_human_gate_self_review_digest_and_duplicate_final_decision(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        _create_run(runtime)
        artifact = _append_artifact(
            runtime,
            ARTIFACT,
            stage="S2",
            artifact_type="HYPOTHESIS_PROPOSAL",
            digest=DIGEST_C,
        )
        assert artifact == ARTIFACT
        with pytest.raises(DBAPIError) as self_review, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, :a, 'H1', 'ACCEPT', 'REVIEWED', "
                    "CAST(:details AS jsonb), :u)"
                ),
                {
                    "c": CUSTOMER_A,
                    "r": RUN,
                    "a": ARTIFACT,
                    "details": json.dumps({"expectedArtifactDigest": DIGEST_C}),
                    "u": USER_A,
                },
            )
        assert _sqlstate(self_review) == "42501"

        with pytest.raises(DBAPIError) as missing_digest, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, REVIEWER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, :a, 'H1', 'ACCEPT', 'REVIEWED', "
                    "'{}'::jsonb, :u)"
                ),
                {"c": CUSTOMER_A, "r": RUN, "a": ARTIFACT, "u": REVIEWER_A},
            )
        assert _sqlstate(missing_digest) == "23514"
        with pytest.raises(DBAPIError) as stale_digest, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, REVIEWER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, :a, 'H1', 'ACCEPT', 'REVIEWED', "
                    "CAST(:details AS jsonb), :u)"
                ),
                {
                    "c": CUSTOMER_A,
                    "r": RUN,
                    "a": ARTIFACT,
                    "details": json.dumps({"expectedArtifactDigest": DIGEST_D}),
                    "u": REVIEWER_A,
                },
            )
        assert _sqlstate(stale_digest) == "40001"
        with pytest.raises(DBAPIError) as forbidden, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, REVIEWER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, :a, 'H1', 'ACCEPT', 'REVIEWED', "
                    "CAST(:details AS jsonb), :u)"
                ),
                {
                    "c": CUSTOMER_A,
                    "r": RUN,
                    "a": ARTIFACT,
                    "details": json.dumps(
                        {"expectedArtifactDigest": DIGEST_C, "password": "x"}
                    ),
                    "u": REVIEWER_A,
                },
            )
        assert _sqlstate(forbidden) == "23514"

        decision_id = _append_gate(
            runtime,
            details={
                "expectedArtifactDigest": DIGEST_C,
                "expectedArtifactId": str(ARTIFACT),
                "round": 1,
            },
        )
        assert decision_id is not None
        with pytest.raises(DBAPIError) as duplicate, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, REVIEWER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, :a, 'H1', 'REJECT', 'REVIEWED', "
                    "CAST(:details AS jsonb), :u)"
                ),
                {
                    "c": CUSTOMER_A,
                    "r": RUN,
                    "a": ARTIFACT,
                    "details": json.dumps({"expectedArtifactDigest": DIGEST_C}),
                    "u": REVIEWER_A,
                },
            )
        assert _sqlstate(duplicate) == "40001"
        with pytest.raises(DBAPIError) as after_final, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, REVIEWER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, :a, 'H1', 'REQUEST_CHANGES', "
                    "'FORMAT_FIX', CAST(:details AS jsonb), :u)"
                ),
                {
                    "c": CUSTOMER_A,
                    "r": RUN,
                    "a": ARTIFACT,
                    "details": json.dumps({"expectedArtifactDigest": DIGEST_C}),
                    "u": REVIEWER_A,
                },
            )
        assert _sqlstate(after_final) == "40001"

        # REQUEST_CHANGES before any final decision is accepted, and a final
        # decision on that second artifact closes it too.
        artifact2 = uuid.uuid4()
        _append_artifact(
            runtime,
            artifact2,
            stage="S1",
            artifact_type="INTEL_BRIEF",
            digest=DIGEST_D,
        )
        request_changes = _append_gate(
            runtime,
            artifact_id=artifact2,
            outcome="REQUEST_CHANGES",
            reason="FORMAT_FIX",
            details={"expectedArtifactDigest": DIGEST_D},
        )
        final_second = _append_gate(
            runtime,
            artifact_id=artifact2,
            outcome="REJECT",
            reason="REVIEWED",
            details={"expectedArtifactDigest": DIGEST_D},
        )
        assert request_changes != decision_id and final_second != request_changes
        with pytest.raises(DBAPIError) as after_final_second, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, REVIEWER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, :a, 'H1', 'REQUEST_CHANGES', "
                    "'FORMAT_FIX', CAST(:details AS jsonb), :u)"
                ),
                {
                    "c": CUSTOMER_A,
                    "r": RUN,
                    "a": artifact2,
                    "details": json.dumps({"expectedArtifactDigest": DIGEST_D}),
                    "u": REVIEWER_A,
                },
            )
        assert _sqlstate(after_final_second) == "40001"
        with migrator.connect() as connection:
            count = connection.execute(
                text(
                    "SELECT count(*) FROM harness.gate_results "
                    "WHERE customer_id = :c AND run_id = :r"
                ),
                {"c": CUSTOMER_A, "r": RUN},
            ).scalar_one()
            audits = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id = :c AND correlation_id = :corr "
                    "AND action = 'HARNESS_GATE_RESULT'"
                ),
                {"c": CUSTOMER_A, "corr": str(RUN)},
            ).scalar_one()
        assert count == 3
        assert audits == 3
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(text("DELETE FROM harness.gate_results"))
    finally:
        _reset(migrator)


@db
def test_cas_run_artifact_cancel_and_tenant_isolation(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        _create_run(runtime)
        _append_artifact(runtime)
        _append_artifact(
            runtime, CHILD, parent=ARTIFACT, digest=DIGEST_E, body={"rev": 1}
        )

        def run_revision() -> uuid.UUID:
            with runtime.begin() as connection:
                _scope(connection, CUSTOMER_A, USER_A)
                return uuid.UUID(
                    str(
                        connection.execute(
                            text(
                                "SELECT revision_id FROM harness.authorized_run("
                                ":r, :ids)"
                            ),
                            {"r": RUN, "ids": [CUSTOMER_A]},
                        ).scalar_one()
                    )
                )

        def artifact_revision(artifact_id: uuid.UUID) -> uuid.UUID:
            with runtime.begin() as connection:
                _scope(connection, CUSTOMER_A, USER_A)
                return uuid.UUID(
                    str(
                        connection.execute(
                            text(
                                "SELECT revision_id FROM harness.authorized_artifact("
                                ":a, :ids)"
                            ),
                            {"a": artifact_id, "ids": [CUSTOMER_A]},
                        ).scalar_one()
                    )
                )

        def cas_run(
            expected: uuid.UUID,
            status: str,
            stage: str,
            *,
            customer: uuid.UUID = CUSTOMER_A,
            user: uuid.UUID = USER_A,
            run_id: uuid.UUID = RUN,
        ) -> uuid.UUID:
            with runtime.begin() as connection:
                _scope(connection, customer, user)
                return uuid.UUID(
                    str(
                        connection.execute(
                            text(
                                "SELECT harness.cas_run_state(:c, :r, :e, :s, :st)"
                            ),
                            {
                                "c": customer,
                                "r": run_id,
                                "e": expected,
                                "s": status,
                                "st": stage,
                            },
                        ).scalar_one()
                    )
                )

        revision = run_revision()
        with pytest.raises(DBAPIError) as stale_run, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text("SELECT harness.cas_run_state(:c, :r, :e, 'RUNNING', 'S1')"),
                {"c": CUSTOMER_A, "r": RUN, "e": uuid.uuid4()},
            )
        assert _sqlstate(stale_run) == "40001"
        revision = cas_run(revision, "RUNNING", "S1")
        assert revision is not None
        with pytest.raises(DBAPIError) as backward, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text("SELECT harness.cas_run_state(:c, :r, :e, 'RUNNING', 'S0')"),
                {"c": CUSTOMER_A, "r": RUN, "e": revision},
            )
        assert _sqlstate(backward) == "23514"
        revision = cas_run(revision, "RUNNING", "S2")
        revision = cas_run(revision, "WAITING_HUMAN", "S2")
        with pytest.raises(DBAPIError) as matrix, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text("SELECT harness.cas_run_state(:c, :r, :e, 'NO_GO', 'S2')"),
                {"c": CUSTOMER_A, "r": RUN, "e": revision},
            )
        assert _sqlstate(matrix) == "23514"
        revision = cas_run(revision, "RUNNING", "S3")

        art_revision = artifact_revision(ARTIFACT)
        with pytest.raises(DBAPIError) as stale_artifact, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text("SELECT harness.cas_artifact_status(:c, :a, :e, 'ACCEPTED')"),
                {"c": CUSTOMER_A, "a": ARTIFACT, "e": uuid.uuid4()},
            )
        assert _sqlstate(stale_artifact) == "40001"
        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            art_revision = uuid.UUID(
                str(
                    connection.execute(
                        text("SELECT harness.cas_artifact_status(:c, :a, :e, 'ACCEPTED')"),
                        {"c": CUSTOMER_A, "a": ARTIFACT, "e": art_revision},
                    ).scalar_one()
                )
            )
            art_revision = uuid.UUID(
                str(
                    connection.execute(
                        text("SELECT harness.cas_artifact_status(:c, :a, :e, 'SUPERSEDED')"),
                        {"c": CUSTOMER_A, "a": ARTIFACT, "e": art_revision},
                    ).scalar_one()
                )
            )

        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_B, USER_B)
            for statement, params in (
                ("SELECT count(*) FROM harness.authorized_runs(:ids)", {"ids": [CUSTOMER_A]}),
                (
                    "SELECT count(*) FROM harness.authorized_run(:r, :ids)",
                    {"r": RUN, "ids": [CUSTOMER_B]},
                ),
                (
                    "SELECT count(*) FROM harness.authorized_run_events(:r, :ids)",
                    {"r": RUN, "ids": [CUSTOMER_B]},
                ),
                (
                    "SELECT count(*) FROM harness.authorized_artifacts(:r, :ids)",
                    {"r": RUN, "ids": [CUSTOMER_B]},
                ),
                (
                    "SELECT count(*) FROM harness.authorized_artifact(:a, :ids)",
                    {"a": ARTIFACT, "ids": [CUSTOMER_B]},
                ),
                (
                    "SELECT count(*) FROM harness.authorized_gate_results(:r, :ids)",
                    {"r": RUN, "ids": [CUSTOMER_B]},
                ),
            ):
                assert connection.execute(text(statement), params).scalar_one() == 0
        with pytest.raises(DBAPIError) as foreign_cas, runtime.begin() as connection:
            _scope(connection, CUSTOMER_B, USER_B)
            connection.execute(
                text("SELECT harness.cas_run_state(:c, :r, :e, 'RUNNING', 'S4')"),
                {"c": CUSTOMER_A, "r": RUN, "e": revision},
            )
        assert _sqlstate(foreign_cas) == "42501"
        with pytest.raises(DBAPIError) as foreign_cancel, runtime.begin() as connection:
            _scope(connection, CUSTOMER_B, USER_B)
            connection.execute(
                text("SELECT harness.cancel_run(:c, :r, :u, 'USER_CANCELLED')"),
                {"c": CUSTOMER_A, "r": RUN, "u": USER_B},
            )
        assert _sqlstate(foreign_cancel) == "42501"

        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text("SELECT harness.cancel_run(:c, :r, :u, 'USER_CANCELLED')"),
                {"c": CUSTOMER_A, "r": RUN, "u": USER_A},
            )
            status, stage = connection.execute(
                text(
                    "SELECT status, current_stage FROM harness.authorized_run(:r, :ids)"
                ),
                {"r": RUN, "ids": [CUSTOMER_A]},
            ).one()
            events = connection.execute(
                text(
                    "SELECT seq, event_type, payload->>'reasonCode' "
                    "FROM harness.authorized_run_events(:r, :ids)"
                ),
                {"r": RUN, "ids": [CUSTOMER_A]},
            ).all()
            audits = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE correlation_id = :corr AND action = 'HARNESS_RUN_CANCELLED'"
                ),
                {"corr": str(RUN)},
            ).scalar_one()
        assert (status, stage) == ("CANCELLED", "DONE")
        assert [row[0] for row in events] == [1, 2]
        assert events[-1][1:] == ("CANCELLED", "USER_CANCELLED")
        assert audits == 1
        with pytest.raises(DBAPIError) as terminal, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text("SELECT harness.cancel_run(:c, :r, :u, 'USER_CANCELLED')"),
                {"c": CUSTOMER_A, "r": RUN, "u": USER_A},
            )
        assert _sqlstate(terminal) == "23514"
        with pytest.raises(DBAPIError) as cancelled, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT harness.append_artifact("
                    "gen_random_uuid(), :c, :r, 'S4', 'QUERY_DRAFT', 1, NULL, "
                    "'{}'::jsonb, :digest, NULL, NULL, NULL, NULL, NULL, :u)"
                ),
                {"c": CUSTOMER_A, "r": RUN, "digest": DIGEST_F, "u": USER_A},
            )
        assert _sqlstate(cancelled) == "23514"
        with pytest.raises(DBAPIError) as cancelled_event, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT harness.append_run_event("
                    "gen_random_uuid(), :c, :r, 3, 'S3', 'KILLED', NULL, :u, "
                    "'USER', '{}'::jsonb)"
                ),
                {"c": CUSTOMER_A, "r": RUN, "u": USER_A},
            )
        assert _sqlstate(cancelled_event) == "23514"
        with pytest.raises(DBAPIError) as cancelled_gate, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT harness.append_gate_result("
                    "gen_random_uuid(), :c, :r, NULL, 'G5', 'PASS', "
                    "'COVERAGE_CONFIRMED', '{}'::jsonb, NULL)"
                ),
                {"c": CUSTOMER_A, "r": RUN},
            )
        assert _sqlstate(cancelled_gate) == "23514"
    finally:
        _reset(migrator)


@db
def test_p3_01_evidence_substring_check_in_database(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            hypothesis_id = connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis("
                    ":id, :c, :report, :digest, 'T1059.001', 'windows_sysmon', "
                    "'Synthetic 0045 harness hypothesis.', CAST(:admiralty AS jsonb), "
                    "CAST(:aql AS jsonb), :content)"
                ),
                {
                    "id": HYPOTHESIS,
                    "c": CUSTOMER_A,
                    "report": REPORT_A,
                    "digest": DIGEST_A,
                    "admiralty": json.dumps(ADMIRALTY),
                    "aql": json.dumps(AQL),
                    "content": DIGEST_CONTENT,
                },
            ).scalar_one()
            assert uuid.UUID(str(hypothesis_id)) == HYPOTHESIS

        bad_quotes = (
            "Fabricated sentence absent from the report.",
            QUOTE.lower(),
            " " + QUOTE,
            "   ",
        )
        for ordinal, quote in enumerate(bad_quotes):
            with pytest.raises(DBAPIError) as bad, runtime.begin() as connection:
                _scope(connection, CUSTOMER_A, USER_A)
                connection.execute(
                    text(
                        "SELECT hunting.insert_hunt_hypothesis_evidence("
                        "gen_random_uuid(), :c, :h, :q, :rev, :ord, true)"
                    ),
                    {
                        "c": CUSTOMER_A,
                        "h": HYPOTHESIS,
                        "q": quote,
                        "rev": REVISION_A,
                        "ord": ordinal,
                    },
                )
            assert _sqlstate(bad) == "23514", quote
        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence("
                        ":ids, :h)"
                    ),
                    {"ids": [CUSTOMER_A], "h": HYPOTHESIS},
                ).scalar_one()
                == 0
            )
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_evidence("
                    "gen_random_uuid(), :c, :h, :q, :rev, 0, true)"
                ),
                {"c": CUSTOMER_A, "h": HYPOTHESIS, "q": QUOTE, "rev": REVISION_A},
            )
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_evidence("
                    "gen_random_uuid(), :c, :h, :q, :rev, 1, false)"
                ),
                {"c": CUSTOMER_A, "h": HYPOTHESIS, "q": QUOTE, "rev": REVISION_A},
            )
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_evidence("
                    "gen_random_uuid(), :c, :h, :q, :rev, 2, NULL)"
                ),
                {"c": CUSTOMER_A, "h": HYPOTHESIS, "q": QUOTE, "rev": REVISION_A},
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence("
                        ":ids, :h)"
                    ),
                    {"ids": [CUSTOMER_A], "h": HYPOTHESIS},
                ).scalar_one()
                == 1
            )
        with pytest.raises(DBAPIError) as foreign, runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_evidence("
                    "gen_random_uuid(), :c, :h, :q, :rev, 3, true)"
                ),
                {"c": CUSTOMER_A, "h": HYPOTHESIS, "q": QUOTE, "rev": REVISION_B},
            )
        assert _sqlstate(foreign) == "42501"
    finally:
        _reset(migrator)


@db
def test_owner_waiver_is_required_to_drop_the_m11_objects(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        _create_run(runtime)
        refused = _alembic("downgrade", "0044")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator) == HEAD_REVISION
        assert _table_exists(migrator, "harness.runs")

        waived = _alembic("downgrade", "0044", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator) == PREVIOUS_REVISION
        for table in TABLES:
            assert not _table_exists(migrator, table)
        with migrator.connect() as connection:
            definition = connection.execute(
                text(
                    "SELECT pg_get_functiondef("
                    "'hunting.insert_hunt_hypothesis_evidence(uuid, uuid, uuid, text, "
                    "uuid, integer, boolean)'::regprocedure)"
                )
            ).scalar_one()
            assert "exact substring of the authorized report revision" not in definition
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM pg_constraint WHERE conname IN ("
                        "'uq_profile_revisions_customer_id',"
                        "'uq_inventory_revisions_customer_id')"
                    )
                ).scalar_one()
                == 0
            )

        restored = _alembic("upgrade", "head")
        assert restored.returncode == 0, restored.stdout + restored.stderr
        assert _version(migrator) == HEAD_REVISION
        for table in TABLES:
            assert _table_exists(migrator, table)
        with migrator.connect() as connection:
            definition = connection.execute(
                text(
                    "SELECT pg_get_functiondef("
                    "'hunting.insert_hunt_hypothesis_evidence(uuid, uuid, uuid, text, "
                    "uuid, integer, boolean)'::regprocedure)"
                )
            ).scalar_one()
            assert "exact substring of the authorized report revision" in definition
    finally:
        _reset(migrator)
