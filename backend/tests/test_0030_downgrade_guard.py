"""0030 downgrade must not drop approved export artifacts without a waiver."""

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
HEAD_REVISION = "0050"
GUARD_HEAD_REVISION = "0029"
GUARD_MESSAGE = "app.allow_m5_release_drop"

AUTHOR = uuid.UUID("00000000-0000-4000-8000-0000000312a1")
ORG = uuid.UUID("00000000-0000-4000-8000-0000000310a1")
PROFILE = uuid.UUID("00000000-0000-4000-8000-0000000315a1")
REPORT = uuid.UUID("00000000-0000-4000-8000-0000000311a1")
REPORT_REVISION = uuid.UUID("00000000-0000-4000-8000-0000000311a2")
SOURCE_REF = uuid.UUID("00000000-0000-4000-8000-0000000311c1")
MATCH = uuid.UUID("00000000-0000-4000-8000-0000000313a1")
MATCH_REVISION = uuid.UUID("00000000-0000-4000-8000-0000000314a1")
ANALYSIS = uuid.UUID("00000000-0000-4000-8000-0000000316a1")
HYPOTHESIS = uuid.UUID("00000000-0000-4000-8000-0000000317a1")
HYPOTHESIS_REVISION = uuid.UUID("00000000-0000-4000-8000-0000000318a1")
PRODUCT = uuid.UUID("00000000-0000-4000-8000-0000000319a1")
PRODUCT_REVISION = uuid.UUID("00000000-0000-4000-8000-0000000319a2")
ARTIFACT = uuid.UUID("00000000-0000-4000-8000-000000031ea1")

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
    *arguments: str, waiver: bool = False
) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    options = [
        "-c app.allow_m5_delivery_drop=true",
        "-c app.allow_m5_fts_drop=true",
        "-c app.allow_m5_memory_drop=true",
        "-c app.allow_m6_r4_drop=true",
    ]
    if waiver:
        options.insert(0, "-c app.allow_m5_release_drop=true")
    environment["PGOPTIONS"] = " ".join(options)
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


def _cleanup(engine: Engine) -> None:
    """Remove the fixed 0030 guard fixture; immutable rows need their trigger off."""
    with engine.begin() as connection:
        has_artifacts = (
            connection.execute(
                text("SELECT to_regclass('products.export_artifacts')")
            ).scalar_one()
            is not None
        )
        if has_artifacts:
            connection.execute(
                text(
                    "ALTER TABLE products.export_artifacts "
                    "DISABLE TRIGGER trg_products_export_artifacts_immutable"
                )
            )
        connection.execute(
            text(
                "ALTER TABLE products.product_revisions "
                "DISABLE TRIGGER trg_products_product_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE analysis.hypothesis_revisions "
                "DISABLE TRIGGER trg_analysis_hypothesis_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE review.review_decisions "
                "DISABLE TRIGGER trg_review_review_decisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE relevance.match_revisions "
                "DISABLE TRIGGER trg_relevance_match_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions "
                "DISABLE TRIGGER trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.source_refs "
                "DISABLE TRIGGER trg_intelligence_source_refs_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE customers.profile_revisions "
                "DISABLE TRIGGER trg_customers_profile_revisions_immutable"
            )
        )
        if has_artifacts:
            connection.execute(
                text(
                    "DELETE FROM products.export_artifacts "
                    "WHERE product_id = :product"
                ),
                {"product": PRODUCT},
            )
        connection.execute(
            text("DELETE FROM products.product_revisions WHERE product_id = :product"),
            {"product": PRODUCT},
        )
        connection.execute(
            text("DELETE FROM products.products WHERE id = :product"),
            {"product": PRODUCT},
        )
        connection.execute(
            text("DELETE FROM review.review_decisions WHERE hypothesis_id = :id"),
            {"id": HYPOTHESIS},
        )
        connection.execute(
            text(
                "DELETE FROM analysis.hypothesis_revisions WHERE hypothesis_id = :id"
            ),
            {"id": HYPOTHESIS},
        )
        connection.execute(
            text("DELETE FROM analysis.hypotheses WHERE id = :id"), {"id": HYPOTHESIS}
        )
        connection.execute(
            text("DELETE FROM analysis.analyses WHERE id = :id"), {"id": ANALYSIS}
        )
        connection.execute(
            text("DELETE FROM relevance.match_revisions WHERE id = :id"),
            {"id": MATCH_REVISION},
        )
        connection.execute(
            text("DELETE FROM relevance.matches WHERE id = :id"), {"id": MATCH}
        )
        connection.execute(
            text("DELETE FROM intelligence.source_refs WHERE id = :id"),
            {"id": SOURCE_REF},
        )
        connection.execute(
            text("DELETE FROM intelligence.report_revisions WHERE id = :id"),
            {"id": REPORT_REVISION},
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id = :id"), {"id": REPORT}
        )
        connection.execute(
            text("DELETE FROM customers.profile_revisions WHERE id = :id"),
            {"id": PROFILE},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :id"), {"id": ORG}
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = :id"), {"id": AUTHOR}
        )

    # A second transaction re-enables the triggers: PostgreSQL refuses to
    # re-enable a trigger in a transaction with pending trigger events.
    with engine.begin() as connection:
        if (
            connection.execute(
                text("SELECT to_regclass('products.export_artifacts')")
            ).scalar_one()
            is not None
        ):
            connection.execute(
                text(
                    "ALTER TABLE products.export_artifacts "
                    "ENABLE TRIGGER trg_products_export_artifacts_immutable"
                )
            )
        connection.execute(
            text(
                "ALTER TABLE products.product_revisions "
                "ENABLE TRIGGER trg_products_product_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE analysis.hypothesis_revisions "
                "ENABLE TRIGGER trg_analysis_hypothesis_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE review.review_decisions "
                "ENABLE TRIGGER trg_review_review_decisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE relevance.match_revisions "
                "ENABLE TRIGGER trg_relevance_match_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions "
                "ENABLE TRIGGER trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.source_refs "
                "ENABLE TRIGGER trg_intelligence_source_refs_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE customers.profile_revisions "
                "ENABLE TRIGGER trg_customers_profile_revisions_immutable"
            )
        )


def _create_artifact(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name) VALUES "
                "(:id, '0030-guard-author@example.test', '0030 guard author')"
            ),
            {"id": AUTHOR},
        )
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:id, '0030 guard tenant', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['0030-synthetic'], 'qradar')"
            ),
            {"id": ORG},
        )
        connection.execute(
            text(
                "INSERT INTO customers.profile_revisions "
                "(id, customer_id, revision_no, content, content_digest) VALUES "
                "(:id, :org, 1, '{}'::jsonb, :digest)"
            ),
            {"id": PROFILE, "org": ORG, "digest": "p" * 64},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:id, '0030-guard-report')"
            ),
            {"id": REPORT},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions "
                "(id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:id, :report, 1, '0030 guard', 'synthetic', "
                "ARRAY['0030-synthetic'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :digest)"
            ),
            {"id": REPORT_REVISION, "report": REPORT, "digest": "a" * 64},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.source_refs "
                "(id, report_revision_id, source_kind, source_key) VALUES "
                "(:id, :revision, 'synthetic-advisory', '0030-guard-report')"
            ),
            {"id": SOURCE_REF, "revision": REPORT_REVISION},
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches (id, customer_id, report_id) VALUES "
                "(:id, :org, :report)"
            ),
            {"id": MATCH, "org": ORG, "report": REPORT},
        )
        connection.execute(
            text(
                "INSERT INTO relevance.match_revisions "
                "(id, match_id, customer_id, report_id, report_revision_id, "
                "profile_revision_id, revision_no, rule_version, outcome, "
                "rationale, factors, content_digest, actor) VALUES "
                "(:id, :match, :org, :report, :revision, :profile, 1, "
                "'relevance-v2', 'MATCH', 'guard', '[]'::jsonb, :digest, 'system')"
            ),
            {
                "id": MATCH_REVISION,
                "match": MATCH,
                "org": ORG,
                "report": REPORT,
                "revision": REPORT_REVISION,
                "profile": PROFILE,
                "digest": "d" * 64,
            },
        )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = :revision, "
                "effective_revision_id = :revision WHERE id = :id"
            ),
            {"revision": MATCH_REVISION, "id": MATCH},
        )
        connection.execute(
            text(
                "INSERT INTO analysis.analyses "
                "(id, customer_id, report_id, match_revision_id, "
                "profile_revision_id, title, created_by) VALUES "
                "(:id, :org, :report, :match_revision, :profile, 'guard', :author)"
            ),
            {
                "id": ANALYSIS,
                "org": ORG,
                "report": REPORT,
                "match_revision": MATCH_REVISION,
                "profile": PROFILE,
                "author": AUTHOR,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypotheses "
                "(id, analysis_id, customer_id, author_id, status, "
                "current_revision_id) VALUES "
                "(:id, :analysis, :org, :author, 'APPROVED', NULL)"
            ),
            {"id": HYPOTHESIS, "analysis": ANALYSIS, "org": ORG, "author": AUTHOR},
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypothesis_revisions "
                "(id, hypothesis_id, customer_id, revision_no, statement, "
                "rationale, alternatives, criteria, content_digest, author_id) "
                "VALUES (:id, :hypothesis, :org, 1, 'guard', 'guard', 'none', "
                "'scope', :digest, :author)"
            ),
            {
                "id": HYPOTHESIS_REVISION,
                "hypothesis": HYPOTHESIS,
                "org": ORG,
                "digest": "1" * 64,
                "author": AUTHOR,
            },
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = :revision "
                "WHERE id = :id"
            ),
            {"revision": HYPOTHESIS_REVISION, "id": HYPOTHESIS},
        )
        connection.execute(
            text(
                "INSERT INTO review.review_decisions "
                "(id, hypothesis_id, hypothesis_revision_id, reviewer_id, "
                "decision, rationale) VALUES "
                "(gen_random_uuid(), :hypothesis, :revision, :author, "
                "'APPROVE', 'guard')"
            ),
            {
                "hypothesis": HYPOTHESIS,
                "revision": HYPOTHESIS_REVISION,
                "author": AUTHOR,
            },
        )
        connection.execute(
            text(
                "INSERT INTO products.products "
                "(id, customer_id, hypothesis_id, created_by, current_revision_id) "
                "VALUES (:id, :org, :hypothesis, :author, NULL)"
            ),
            {"id": PRODUCT, "org": ORG, "hypothesis": HYPOTHESIS, "author": AUTHOR},
        )
        source_refs = (
            '[{"entity":"report","revision_id":"' + str(REPORT_REVISION) + '",'
            '"digest":"' + "a" * 64 + '"},'
            '{"entity":"profile","revision_id":"' + str(PROFILE) + '",'
            '"digest":"' + "p" * 64 + '"},'
            '{"entity":"match","revision_id":"' + str(MATCH_REVISION) + '",'
            '"digest":"' + "d" * 64 + '"},'
            '{"entity":"hypothesis","revision_id":"' + str(HYPOTHESIS_REVISION) + '",'
            '"digest":"' + "1" * 64 + '"}]'
        )
        connection.execute(
            text(
                "INSERT INTO products.product_revisions "
                "(id, product_id, customer_id, revision_no, title, body, "
                "source_refs, content_digest, created_by) VALUES "
                "(:id, :product, :org, 1, 'guard', 'guard', "
                "CAST(:refs AS jsonb), :digest, :author)"
            ),
            {
                "id": PRODUCT_REVISION,
                "product": PRODUCT,
                "org": ORG,
                "refs": source_refs,
                "digest": "c" * 64,
                "author": AUTHOR,
            },
        )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = :revision "
                "WHERE id = :id"
            ),
            {"revision": PRODUCT_REVISION, "id": PRODUCT},
        )
        connection.execute(
            text(
                "INSERT INTO products.export_artifacts "
                "(id, customer_id, product_id, revision_id, content_digest, "
                "format, actor_id, payload) VALUES "
                "(:id, :org, :product, :revision, :digest, 'md', :author, "
                "'{}'::jsonb)"
            ),
            {
                "id": ARTIFACT,
                "org": ORG,
                "product": PRODUCT,
                "revision": PRODUCT_REVISION,
                "digest": "c" * 64,
                "author": AUTHOR,
            },
        )


def test_downgrade_0030_requires_the_release_waiver(
    migrator_engine: Engine,
) -> None:
    if _version(migrator_engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION

    _cleanup(migrator_engine)
    try:
        _create_artifact(migrator_engine)

        refused = _alembic("downgrade", GUARD_HEAD_REVISION)
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == HEAD_REVISION
        with migrator_engine.connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM products.export_artifacts "
                        "WHERE product_id = :product"
                    ),
                    {"product": PRODUCT},
                ).scalar_one()
                == 1
            )

        waived = _alembic("downgrade", GUARD_HEAD_REVISION, waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) == GUARD_HEAD_REVISION
        with migrator_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regclass('products.export_artifacts')")
                ).scalar_one()
                is None
            )

        restored = _alembic("upgrade", "head")
        assert restored.returncode == 0, restored.stdout + restored.stderr
        assert _version(migrator_engine) == HEAD_REVISION
        with migrator_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regclass('products.export_artifacts')")
                ).scalar_one()
                is not None
            )
    finally:
        _cleanup(migrator_engine)
