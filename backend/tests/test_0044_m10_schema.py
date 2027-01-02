"""The 0044 hunt-hypotheses schema, its guard, the contract and head pins.

Pure tests pin the migration contract, head pins and Pydantic card contract;
database tests prove RLS/definer isolation, idempotency, append-only
enforcement, the CAS status path and the owner-waived downgrade.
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
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError

from app.modules.hunting.contracts import (
    HuntAqlDraft,
    HuntEvidenceQuote,
    HuntFieldMapping,
    HuntHypothesisCard,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
MIGRATION = BACKEND_DIR / "alembic" / "versions" / "0044_m10_hunt_hypotheses.py"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

HEAD_REVISION = "0051"
GUARD_MESSAGE = "0044 downgrade drops the M10 hunt hypotheses objects"
TABLES = (
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypothesis_feedback",
)
FUNCTIONS = (
    "authorized_hunt_hypotheses",
    "authorized_hunt_hypothesis",
    "authorized_hunt_hypothesis_evidence",
    "authorized_hunt_hypothesis_feedback",
    "insert_hunt_hypothesis",
    "insert_hunt_hypothesis_evidence",
    "insert_hunt_hypothesis_feedback",
    "cas_hunt_hypothesis",
)

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000114a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000114b00")
USER_A = uuid.UUID("00000000-0000-4000-8000-000000114a01")
USER_B = uuid.UUID("00000000-0000-4000-8000-000000114b01")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000114101")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000114102")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-000000114201")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-000000114202")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000114301")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000114302")
HYPOTHESIS = uuid.UUID("00000000-0000-4000-8000-000000114401")
QUOTE = "Synthetic sentence used as a verbatim hunt evidence quote."
DIGEST_A = "1" * 64
DIGEST_B = "2" * 64
CONTENT_DIGEST = "3" * 64
ADMIRALTY = {
    "sourceReliability": "B",
    "informationCredibility": "2",
    "confidence": "MODERATE",
}
AQL = {
    "query": "SELECT * FROM events WHERE eventname = 'Synthetic'",
    "mapping": [
        {"sigmaField": "EventID", "qradarField": "event_id", "source": "DETERMINISTIC"}
    ],
    "staticCheck": "PASS",
    "note": "static mapping",
}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def test_migration_chain_is_additive() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert 'revision = "0044"' in source
    assert 'down_revision = "0043"' in source
    assert "CREATE SCHEMA hunting" in source
    # 0043's tables are never altered or rewritten by this migration.
    assert "ALTER TABLE agents" not in source
    assert "UPDATE agents" not in source
    assert "DROP TABLE IF EXISTS agents" not in source


def test_rls_definer_append_only_and_cas_are_declared() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    assert "TABLES = (HYPOTHESES, EVIDENCE, FEEDBACK)" in source
    assert "ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in source
    assert "ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in source
    assert "SECURITY DEFINER" in source
    assert "SET search_path = pg_catalog" in source
    assert "app.forbid_mutation()" in source
    assert "app.allow_m10_drop" in source
    assert "uq_hunting_hypotheses_content" in source
    assert "^T[0-9]{4}([.][0-9]{3})?$" in source
    assert "char_length(quote) BETWEEN 1 AND 2000" in source
    assert "PROPOSED" in source and "IN_REVIEW" in source
    assert "ACCEPTED" in source and "REJECTED" in source
    assert "fk_hunting_hypotheses_match" in source


def test_downgrade_guard_is_the_first_statement() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    downgrade = source[source.index("def downgrade") :]
    assert downgrade.index("app.allow_m10_drop") < downgrade.index("DROP TABLE")
    assert downgrade.index("app.allow_m10_drop") < downgrade.index("DROP FUNCTION")
    assert "EXISTS (SELECT 1 FROM hunting.hunt_hypotheses)" in downgrade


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
    assert (
        "IN ('0042', '0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')"
        in seed_0042
    )
    assert (
        "IN ('0043', '0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')"
        in seed_0043
    )
    assert "IN ('0044', '0045', '0046', '0047', '0048', '0049', '0050', '0051')" in seed_0044
    gate = (REPO_ROOT / "scripts" / "test.ps1").read_text(encoding="utf-8")
    for probe in (
        "0044_hunt_seed.sql",
        "0044_hunt_probe.sql",
        "0044_hunt_cleanup.sql",
        "0045_harness_seed.sql",
        "0045_harness_probe.sql",
        "0045_harness_cleanup.sql",
        "0046_hunt_report_seed.sql",
        "0046_hunt_report_probe.sql",
        "0046_hunt_report_cleanup.sql",
    ):
        assert probe in gate


def _quote(**overrides: object) -> HuntEvidenceQuote:
    data: dict[str, object] = {
        "quote": QUOTE,
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
        "verified": True,
    }
    data.update(overrides)
    return HuntEvidenceQuote.model_validate(data)


def _card(**overrides: object) -> HuntHypothesisCard:
    data: dict[str, object] = {
        "id": str(HYPOTHESIS),
        "customerId": str(CUSTOMER_A),
        "reportId": str(REPORT_A),
        "reportDigest": DIGEST_A,
        "techniqueId": "T1059.001",
        "logSourceType": "windows_sysmon",
        "statement": "Synthetic hunt hypothesis statement.",
        "evidence": [_quote()],
        "admiralty": ADMIRALTY,
        "aqlDraft": AQL,
        "status": "PROPOSED",
        "note": None,
        "linkedCustomerId": None,
        "linkedAsset": None,
        "contentDigest": CONTENT_DIGEST,
        "createdAt": "2026-12-17T00:00:00Z",
    }
    data.update(overrides)
    return HuntHypothesisCard.model_validate(data)


def test_contract_rejects_extra_fields_and_unverified_quotes() -> None:
    with pytest.raises(ValidationError):
        _quote(verified=False)
    with pytest.raises(ValidationError):
        _quote(extra="forbidden")
    with pytest.raises(ValidationError):
        _card(extraField="forbidden")
    with pytest.raises(ValidationError):
        _card(techniqueId="T123")
    with pytest.raises(ValidationError):
        _card(evidence=[])


def test_contract_bounds_lengths() -> None:
    with pytest.raises(ValidationError):
        _quote(quote="q" * 2001)
    with pytest.raises(ValidationError):
        _card(statement="s" * 2001)
    with pytest.raises(ValidationError):
        _card(note="n" * 4001)
    with pytest.raises(ValidationError):
        _card(aqlDraft={**AQL, "note": "n" * 4001})


def test_contract_normalizes_mapping_and_evidence_sorted_unique() -> None:
    mapping = [
        HuntFieldMapping(
            sigmaField="ZField", qradarField="z_field", source="DETERMINISTIC"
        ),
        HuntFieldMapping(
            sigmaField="AField", qradarField="a_field", source="LLM_PROPOSED"
        ),
        HuntFieldMapping(
            sigmaField="AField", qradarField="a_field", source="LLM_PROPOSED"
        ),
    ]
    draft = HuntAqlDraft(query=AQL["query"], mapping=mapping, staticCheck="PASS", note="n")
    assert [(m.sigmaField, m.qradarField, m.source) for m in draft.mapping] == [
        ("AField", "a_field", "LLM_PROPOSED"),
        ("ZField", "z_field", "DETERMINISTIC"),
    ]

    first = _quote(quote="Second sentence.")
    second = _quote(quote="First sentence.")
    card = _card(evidence=[first, second, first])
    assert [item.quote for item in card.evidence] == [
        "First sentence.",
        "Second sentence.",
    ]


def test_contract_rejects_unknown_aql_mapping_source() -> None:
    with pytest.raises(ValidationError):
        HuntAqlDraft(
            query="SELECT 1",
            mapping=[
                {
                    "sigmaField": "EventID",
                    "qradarField": "event_id",
                    "source": "GUESS",
                }
            ],
            staticCheck="PASS",
            note="n",
        )


def _alembic_environment() -> dict[str, str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return environment


def _alembic(
    *arguments: str, waiver: bool = False
) -> subprocess.CompletedProcess[str]:
    environment = _alembic_environment()
    if waiver:
        environment["PGOPTIONS"] = (
            "-c app.allow_m10_drop=true -c app.allow_m11_drop=true"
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


def _table_exists(engine: Engine, name: str) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(text(f"SELECT to_regclass('{name}')")).scalar_one()
            is not None
        )


def _seed_reference_rows(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, '0044 hunt tenant A', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar'), "
                "(:b, '0044 hunt tenant B', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users "
                "(id, email, display_name, is_synthetic) VALUES "
                "(:a, '0044-reviewer-a@example.test', '0044 reviewer A', true), "
                "(:b, '0044-reviewer-b@example.test', '0044 reviewer B', true) "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": USER_A, "b": USER_B},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:0044-schema-report-a'), "
                "(:b, 'feed:0044-schema-report-b') "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:ra, :a, 1, '0044 report A', :summary, ARRAY['synthetic-vpn'], "
                "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :da), "
                "(:rb, :b, 1, '0044 report B', :summary, ARRAY['synthetic-vpn'], "
                "'partial', ARRAY['aviation'], ARRAY['Kazakhstan'], :db) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "ra": REVISION_A,
                "rb": REVISION_B,
                "a": REPORT_A,
                "b": REPORT_B,
                "summary": QUOTE,
                "da": DIGEST_A,
                "db": DIGEST_B,
            },
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches "
                "(id, customer_id, report_id, current_revision_id) VALUES "
                "(:ma, :ca, :ra, NULL), (:mb, :cb, :rb, NULL) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "ma": MATCH_A,
                "mb": MATCH_B,
                "ca": CUSTOMER_A,
                "cb": CUSTOMER_B,
                "ra": REPORT_A,
                "rb": REPORT_B,
            },
        )


def _reset(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    with engine.begin() as connection:
        if _table_exists(engine, "hunting.hunt_hypotheses"):
            for table in TABLES:
                connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            connection.execute(
                text(
                    "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                    "WHERE customer_id IN (:a, :b)"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text(
                    "DELETE FROM hunting.hunt_hypothesis_evidence "
                    "WHERE customer_id IN (:a, :b)"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text(
                    "DELETE FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id IN (:a, :b)"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text(
                    "DELETE FROM hunting.hunt_hypotheses "
                    "WHERE customer_id IN (:a, :b)"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            for table in TABLES:
                connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        connection.execute(
            text(
                "DELETE FROM relevance.matches "
                "WHERE customer_id IN (:a, :b)"
            ),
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
                "DELETE FROM intelligence.report_revisions WHERE id IN (:a, :b)"
            ),
            {"a": REVISION_A, "b": REVISION_B},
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
            text("DELETE FROM identity.users WHERE id IN (:a, :b)"),
            {"a": USER_A, "b": USER_B},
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


def _insert_hypothesis(
    runtime: Engine,
    hypothesis_id: uuid.UUID = HYPOTHESIS,
    *,
    customer: uuid.UUID = CUSTOMER_A,
    report: uuid.UUID = REPORT_A,
    digest: str = DIGEST_A,
    technique: str = "T1059.001",
    content_digest: str = CONTENT_DIGEST,
) -> uuid.UUID:
    with runtime.begin() as connection:
        _scope(connection, customer, USER_A)
        value = connection.execute(
            text(
                "SELECT hunting.insert_hunt_hypothesis("
                ":id, :customer, :report, :report_digest, :technique, "
                "'windows_sysmon', 'Synthetic hunt hypothesis statement.', "
                "CAST(:admiralty AS jsonb), CAST(:aql AS jsonb), :content_digest)"
            ),
            {
                "id": hypothesis_id,
                "customer": customer,
                "report": report,
                "report_digest": digest,
                "technique": technique,
                "admiralty": json.dumps(ADMIRALTY),
                "aql": json.dumps(AQL),
                "content_digest": content_digest,
            },
        ).scalar_one()
    return uuid.UUID(str(value))


def _insert_feedback(
    runtime: Engine,
    *,
    kind: str = "ACCEPT",
    accepted_statement: str | None = "Synthetic accepted statement.",
) -> uuid.UUID:
    with runtime.begin() as connection:
        _scope(connection, CUSTOMER_A, USER_A)
        value = connection.execute(
            text(
                "SELECT hunting.insert_hunt_hypothesis_feedback("
                ":id, :customer, :hypothesis, :kind, 'aviation', "
                "'T1059.001', :accepted, :reviewer)"
            ),
            {
                "id": uuid.uuid4(),
                "customer": CUSTOMER_A,
                "hypothesis": HYPOTHESIS,
                "kind": kind,
                "accepted": accepted_statement,
                "reviewer": USER_A,
            },
        ).scalar_one()
    return uuid.UUID(str(value))


@db
def test_head_is_0045_and_rls_is_enabled_and_forced(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, _ = engines
    _ensure_head(migrator)
    with migrator.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE oid IN ('hunting.hunt_hypotheses'::regclass, "
                "'hunting.hunt_hypothesis_evidence'::regclass, "
                "'hunting.hunt_hypothesis_feedback'::regclass)"
            )
        ).all()
    assert {row[0] for row in rows} == {
        "hunt_hypotheses",
        "hunt_hypothesis_evidence",
        "hunt_hypothesis_feedback",
    }
    assert all(row[1] and row[2] for row in rows)


@db
def test_definer_functions_and_privileges(engines: tuple[Engine, Engine]) -> None:
    migrator, _ = engines
    with migrator.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT proname, prosecdef, proconfig FROM pg_proc "
                "WHERE proname = ANY (:names)"
            ),
            {"names": list(FUNCTIONS)},
        ).all()
        assert {row[0] for row in rows} == set(FUNCTIONS)
        for name, is_definer, config in rows:
            assert is_definer, name
            assert config is not None and "search_path=pg_catalog" in config, name
        for table in TABLES:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                allowed = connection.execute(
                    text("SELECT has_table_privilege('cyberjab_app', :t, :p)"),
                    {"t": table, "p": privilege},
                ).scalar_one()
                assert allowed is False, f"{table} grants {privilege} to cyberjab_app"


@db
def test_tenant_isolation_idempotency_append_only_and_cas(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        second_id = uuid.uuid4()
        created = _insert_hypothesis(runtime)
        duplicate = _insert_hypothesis(runtime, second_id)
        assert created == HYPOTHESIS
        assert duplicate == HYPOTHESIS
        with migrator.connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM hunting.hunt_hypotheses "
                        "WHERE customer_id = :c"
                    ),
                    {"c": CUSTOMER_A},
                ).scalar_one()
                == 1
            )

        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_evidence("
                    ":id, :customer, :hypothesis, :quote, :revision, 0, true)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "hypothesis": HYPOTHESIS,
                    "quote": QUOTE,
                    "revision": REVISION_A,
                },
            )
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_evidence("
                    ":id, :customer, :hypothesis, :quote, :revision, 1, false)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "hypothesis": HYPOTHESIS,
                    "quote": "Not verified yet.",
                    "revision": REVISION_A,
                },
            )
            own = connection.execute(
                text(
                    "SELECT id FROM hunting.authorized_hunt_hypothesis_evidence("
                    ":ids, :hypothesis)"
                ),
                {"ids": [CUSTOMER_A], "hypothesis": HYPOTHESIS},
            ).all()
            assert len(own) == 1
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM hunting.authorized_hunt_hypothesis("
                        ":hypothesis, :ids)"
                    ),
                    {"hypothesis": HYPOTHESIS, "ids": [CUSTOMER_A]},
                ).scalar_one()
                == 1
            )

        _insert_feedback(runtime)
        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_B, USER_B)
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM hunting.authorized_hunt_hypothesis_evidence("
                        ":ids, :hypothesis)"
                    ),
                    {"ids": [CUSTOMER_A], "hypothesis": HYPOTHESIS},
                ).scalar_one()
                == 0
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM hunting.authorized_hunt_hypotheses(:ids)"
                    ),
                    {"ids": [CUSTOMER_A]},
                ).scalar_one()
                == 0
            )

        # Foreign tenant write is refused before any model/report read.
        with pytest.raises(DBAPIError), runtime.begin() as connection:
            _scope(connection, CUSTOMER_B, USER_B)
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis("
                    ":id, :customer, :report, :report_digest, 'T1059.001', "
                    "'windows_sysmon', 'Synthetic statement.', "
                    "CAST(:admiralty AS jsonb), CAST(:aql AS jsonb), :content_digest)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "report": REPORT_A,
                    "report_digest": DIGEST_A,
                    "admiralty": json.dumps(ADMIRALTY),
                    "aql": json.dumps(AQL),
                    "content_digest": CONTENT_DIGEST,
                },
            )

        # Append-only evidence and feedback reject UPDATE and DELETE.
        for statement in (
            "UPDATE hunting.hunt_hypothesis_evidence SET verified = false",
            "DELETE FROM hunting.hunt_hypothesis_feedback",
        ):
            with pytest.raises(DBAPIError), migrator.begin() as connection:
                connection.execute(text(statement))

        # Direct mutation of a hypothesis without the CAS flag is refused.
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(
                text(
                    "UPDATE hunting.hunt_hypotheses SET status = 'ACCEPTED' "
                    "WHERE id = :id"
                ),
                {"id": HYPOTHESIS},
            )

        # CAS: stale revision fails; the matching revision rotates the token.
        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            current_revision = connection.execute(
                text(
                    "SELECT revision_id FROM hunting.authorized_hunt_hypothesis("
                    ":hypothesis, :ids)"
                ),
                {"hypothesis": HYPOTHESIS, "ids": [CUSTOMER_A]},
            ).scalar_one()
        with pytest.raises(DBAPIError), runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT hunting.cas_hunt_hypothesis("
                    ":id, :customer, :expected, 'IN_REVIEW', NULL, NULL, NULL, NULL)"
                ),
                {
                    "id": HYPOTHESIS,
                    "customer": CUSTOMER_A,
                    "expected": uuid.uuid4(),
                },
            )
        with runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            new_revision = connection.execute(
                text(
                    "SELECT hunting.cas_hunt_hypothesis("
                    ":id, :customer, :expected, 'IN_REVIEW', 'look at this', NULL, NULL, NULL)"
                ),
                {
                    "id": HYPOTHESIS,
                    "customer": CUSTOMER_A,
                    "expected": current_revision,
                },
            ).scalar_one()
            status, stored_revision = connection.execute(
                text(
                    "SELECT status, revision_id FROM hunting.authorized_hunt_hypothesis("
                    ":hypothesis, :ids)"
                ),
                {"hypothesis": HYPOTHESIS, "ids": [CUSTOMER_A]},
            ).one()
            assert status == "IN_REVIEW"
            assert stored_revision == new_revision
            assert stored_revision != current_revision

        # Unique/CHECK invariants.
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO hunting.hunt_hypotheses ("
                    "id, customer_id, report_id, report_digest, technique_id, "
                    "log_source_type, statement, admiralty, aql, status, "
                    "content_digest) VALUES ("
                    ":id, :customer, :report, :digest, 'T123', 'windows_sysmon', "
                    "'bad technique', CAST(:admiralty AS jsonb), "
                    "CAST(:aql AS jsonb), 'PROPOSED', :content)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "report": REPORT_A,
                    "digest": DIGEST_A,
                    "admiralty": json.dumps(ADMIRALTY),
                    "aql": json.dumps(AQL),
                    "content": "4" * 64,
                },
            )
        with pytest.raises(DBAPIError), runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis_evidence("
                    ":id, :customer, :hypothesis, :quote, :revision, 9, true)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "hypothesis": HYPOTHESIS,
                    "quote": "x" * 2001,
                    "revision": REVISION_A,
                },
            )
    finally:
        _reset(migrator)


@db
def test_composite_fk_and_definition_block_foreign_report_pairing(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        with pytest.raises(DBAPIError), runtime.begin() as connection:
            _scope(connection, CUSTOMER_A, USER_A)
            connection.execute(
                text(
                    "SELECT hunting.insert_hunt_hypothesis("
                    ":id, :customer, :report, :report_digest, 'T1059.001', "
                    "'windows_sysmon', 'Foreign report attempt.', "
                    "CAST(:admiralty AS jsonb), CAST(:aql AS jsonb), :content_digest)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "report": REPORT_B,
                    "report_digest": DIGEST_B,
                    "admiralty": json.dumps(ADMIRALTY),
                    "aql": json.dumps(AQL),
                    "content_digest": "5" * 64,
                },
            )
        # Even the migrator cannot pair tenant A with tenant B's report: the
        # composite foreign keys require (customer_id, report_id) and digest.
        with pytest.raises(DBAPIError), migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO hunting.hunt_hypotheses ("
                    "id, customer_id, report_id, report_digest, technique_id, "
                    "log_source_type, statement, admiralty, aql, status, "
                    "content_digest) VALUES ("
                    ":id, :customer, :report, :digest, 'T1059.001', "
                    "'windows_sysmon', 'Foreign pair.', CAST(:admiralty AS jsonb), "
                    "CAST(:aql AS jsonb), 'PROPOSED', :content)"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer": CUSTOMER_A,
                    "report": REPORT_B,
                    "digest": DIGEST_B,
                    "admiralty": json.dumps(ADMIRALTY),
                    "aql": json.dumps(AQL),
                    "content": "6" * 64,
                },
            )
    finally:
        _reset(migrator)


@db
def test_owner_waiver_is_required_to_drop_the_m10_objects(
    engines: tuple[Engine, Engine],
) -> None:
    migrator, runtime = engines
    _reset(migrator)
    _seed_reference_rows(migrator)
    try:
        _insert_hypothesis(runtime)
        refused = _alembic("downgrade", "0043")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator) == HEAD_REVISION
        assert _table_exists(migrator, "hunting.hunt_hypotheses")

        waived = _alembic("downgrade", "0043", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator) == "0043"
        for table in TABLES:
            assert not _table_exists(migrator, table)
        restored = _alembic("upgrade", "head")
        assert restored.returncode == 0, restored.stdout + restored.stderr
        assert _version(migrator) == HEAD_REVISION
        assert _table_exists(migrator, "hunting.hunt_hypotheses")
    finally:
        _reset(migrator)
