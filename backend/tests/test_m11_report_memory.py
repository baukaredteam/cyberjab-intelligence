"""S7 HuntReportDraft, MemoryCandidate, H3 gate, HUNT_REPORT product and few-shot.

Deterministic S7 builds a report where every section cites immutable artifacts
by `(artifactId, digest)`, puts escalation first when G5 escalated, and carries
the "external report != local validation" disclaimer. H3 is a REVIEWER-only
decision bound to the report artifact digest: without H3 there is no product
and no memory record; self-review is 403, a repeat decision is 409. Memory is
written only through `memory.accept` and only for an existing manually promoted
analysis hypothesis revision; otherwise the gate result records
MEMORY_CANDIDATE_DEFERRED. The HUNT_REPORT product is a DRAFT with zero
deliveries and zero notifications. H3 ACCEPT/EDIT feedback stays tenant-scoped
in the existing M10 few-shot reader.
"""

from __future__ import annotations

import ast
import hashlib
import json
import uuid
import warnings
from collections.abc import Iterator, Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ValidationError
from app.modules.harness.contracts import (
    REPORT_DISCLAIMER,
    ArtifactRef,
    H3DecisionRequest,
    HuntOutcome,
    HuntReportDraft,
    MemoryCandidate,
    ReportSection,
    digest_body,
)
from app.modules.harness.gates import parse_hunt_report_draft
from app.modules.harness.stages.report import (
    ESCALATION_HEADING,
    ReportCard,
    S7Evidence,
    build_hunt_report_draft,
    build_s7_documents,
    render_report_body,
    validate_candidate_refs,
    validate_report_refs,
)
from app.modules.hunting.few_shot import SqlFewShotFeedback
from app.modules.identity.scope import apply_identity_scope
from app.modules.memory.service import history as memory_history
from app.modules.products import service as products_service
from tests.m8_llm_spy import socket_guard
from tests.test_m11_outcome import (
    _accept_all_cards,
    _h2,
    _intake,
    _outcome_payload,
    _post_outcome,
    _pure_batch,
    _pure_plan,
)
from tests.test_m11_s3_s4_h1 import (
    ANALYST_A,
    ANALYST_B,
    CUSTOMER_A,
    CUSTOMER_B,
    HEAD_REVISION,
    MIGRATOR_URL,
    PROFILE_A,
    REPORT_A,
    REVIEWER_A,
    REVIEWER_B,
    REVISION_A,
    RUNTIME_URL,
    SELF_A,
    _advance,
    _alembic_upgrade,
    _audits,
    _client,
    _context_body,
    _gate_rows,
    _headers,
    _reset,
    _runs_url,
    _seed,
    _timeline,
    _version,
)

db = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATOR_URL),
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

REPORT_ARTIFACT_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0081")
CANDIDATE_ARTIFACT_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0082")
OUTCOME_ARTIFACT_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0083")
OUTCOME_DIGEST = "3c" * 32
CARD_ARTIFACT_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0084")
CARD_REF_DIGEST = "4d" * 32
PLAN_DIGEST_VALUE = "5e" * 32
PLAN_REF_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0085")
QUERY_DIGEST_VALUE = "6f" * 32
QUERY_REF_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0086")
PROPOSAL_DIGEST_VALUE = "7a" * 32
PROPOSAL_REF_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0087")
CONTEXT_DIGEST_VALUE = "8b" * 32
CONTEXT_REF_ID = uuid.UUID("00000000-0000-4000-8000-0000117c0088")


def _ref(artifact_id: uuid.UUID, digest: str) -> ArtifactRef:
    return ArtifactRef(artifactId=artifact_id, digest=digest)


def _pure_outcome(*, hits: Sequence[Mapping[str, Any]] = (), coverage: bool = True) -> HuntOutcome:
    from app.modules.harness.stages.outcome import build_hunt_outcome

    plan = _pure_plan()
    return build_hunt_outcome(
        _intake(
            hits=hits,
            coverage=coverage,
            typed_outcomes=("DETECTION_OPPORTUNITY", "HUNT_OPPORTUNITY"),
        ),
        customer_id=plan.customerId,
        run_id=plan.runId,
        plan=plan,
        query_batch=_pure_batch(),
    )


def _evidence(
    outcome: HuntOutcome | None,
    *,
    visibility_gap: bool = False,
) -> S7Evidence:
    return S7Evidence(
        context_ref=_ref(CONTEXT_REF_ID, CONTEXT_DIGEST_VALUE),
        outcome=outcome,
        outcome_ref=(
            _ref(OUTCOME_ARTIFACT_ID, digest_body(outcome))
            if outcome is not None
            else None
        ),
        plan=_pure_plan(),
        plan_ref=_ref(PLAN_REF_ID, PLAN_DIGEST_VALUE),
        proposal_ref=_ref(PROPOSAL_REF_ID, PROPOSAL_DIGEST_VALUE),
        query_batch=_pure_batch(),
        query_ref=_ref(QUERY_REF_ID, QUERY_DIGEST_VALUE),
        cards=(
            ReportCard(
                ref=_ref(CARD_ARTIFACT_ID, CARD_REF_DIGEST),
                techniqueId="T1059.001",
                statement="Synthetic accepted hunt hypothesis.",
                status="ACCEPTED",
                reason="HUMAN_ACCEPTED",
            ),
        ),
        visibility_gap=visibility_gap,
    )


def test_report_contract_requires_artifact_refs_and_disclaimer() -> None:
    outcome = _pure_outcome()
    docs = build_s7_documents(
        customer_id=outcome.customerId,
        run_id=outcome.runId,
        evidence=_evidence(outcome),
    )
    report = docs.report
    assert report.status == "DRAFT"
    assert report.disclaimer == REPORT_DISCLAIMER
    assert "внешний отчёт ≠ локальная валидация" in report.disclaimer
    assert report.sections
    assert all(section.artifactRefs for section in report.sections)
    assert ReportSection.model_validate(report.sections[0].model_dump(mode="json"))

    body = report.model_dump(mode="json")
    broken = dict(body)
    broken["sections"] = [
        {"heading": "Summary", "body": "no refs", "artifactRefs": []}
    ]
    with pytest.raises(PydanticValidationError):
        HuntReportDraft.model_validate(broken)

    no_disclaimer = dict(body)
    no_disclaimer["disclaimer"] = "something else"
    with pytest.raises(PydanticValidationError):
        HuntReportDraft.model_validate(no_disclaimer)

    no_sections = dict(body)
    no_sections["sections"] = []
    with pytest.raises(PydanticValidationError):
        HuntReportDraft.model_validate(no_sections)


def test_report_validator_requires_escalation_first_when_escalating() -> None:
    outcome = _pure_outcome(hits=[{"queryId": "story-1", "disposition": "TP"}])
    assert outcome.escalate is True
    report = build_hunt_report_draft(
        customer_id=outcome.customerId,
        run_id=outcome.runId,
        evidence=_evidence(outcome),
    )
    assert report.escalation is True
    assert report.sections[0].heading == ESCALATION_HEADING
    assert report.sections[0].body.startswith("ESCALATION:")
    assert report.typedOutcomes[0] == "SUSPICIOUS_SECURITY_EVENT"

    body = report.model_dump(mode="json")
    moved = dict(body)
    sections = list(body["sections"])
    moved["sections"] = [*sections[1:], sections[0]]
    with pytest.raises(PydanticValidationError):
        HuntReportDraft.model_validate(moved)

    no_escalation = dict(body)
    no_escalation["escalation"] = False
    with pytest.raises(PydanticValidationError):
        HuntReportDraft.model_validate(no_escalation)


def test_refuted_report_disclaims_and_memory_candidate_uses_not_observed_wording() -> None:
    outcome = _pure_outcome()
    assert outcome.verdict == "REFUTED"
    docs = build_s7_documents(
        customer_id=outcome.customerId,
        run_id=outcome.runId,
        evidence=_evidence(outcome),
    )
    report = docs.report
    assert report.verdict == "REFUTED"
    assert report.escalation is False
    assert report.typedOutcomes == ("DETECTION_OPPORTUNITY", "HUNT_OPPORTUNITY")
    assert "не наблюдалось в окне" in render_report_body(report).lower()
    assert "внешний отчёт ≠ локальная валидация" in render_report_body(report)
    batch = docs.memory_candidates
    assert len(batch.candidates) == 2
    assert {item.epistemicClass for item in batch.candidates} == {
        "DECISION",
        "OBSERVATION",
    }
    observation = next(
        item for item in batch.candidates if item.epistemicClass == "OBSERVATION"
    )
    assert "не наблюдалось в окне" in observation.statement.lower()
    assert observation.retentionDays == 1826
    assert all(item.sourceRefs for item in batch.candidates)
    assert all(item.entityType == "HYPOTHESIS" for item in batch.candidates)


def test_visibility_gap_report_builds_without_outcome() -> None:
    docs = build_s7_documents(
        customer_id=CUSTOMER_A,
        run_id=uuid.UUID("00000000-0000-4000-8000-0000117c0071"),
        evidence=_evidence(None, visibility_gap=True),
    )
    report = docs.report
    assert report.verdict == "INCONCLUSIVE"
    assert report.escalation is False
    assert report.typedOutcomes == ("VISIBILITY_GAP",)
    assert report.coverage.coverageConfirmed is False
    assert len(docs.memory_candidates.candidates) == 1
    candidate = docs.memory_candidates.candidates[0]
    assert candidate.epistemicClass == "DECISION"
    assert "visibility gap" in candidate.statement.lower()
    assert candidate.sourceRefs == (_ref(PLAN_REF_ID, PLAN_DIGEST_VALUE),)


def test_memory_candidate_and_request_contracts_are_strict() -> None:
    ref = _ref(PLAN_REF_ID, PLAN_DIGEST_VALUE)
    candidate = MemoryCandidate(
        entityType="HYPOTHESIS",
        statement="synthetic observation",
        uncertainty="MODERATE",
        epistemicClass="OBSERVATION",
        sourceRefs=(ref,),
        retentionDays=1826,
    )
    assert candidate.retentionDays == 1826
    with pytest.raises(PydanticValidationError):
        MemoryCandidate.model_validate(
            {**candidate.model_dump(mode="json"), "retentionDays": 365}
        )
    with pytest.raises(PydanticValidationError):
        MemoryCandidate.model_validate(
            {**candidate.model_dump(mode="json"), "entityType": "HUNT_OUTCOME"}
        )
    with pytest.raises(PydanticValidationError):
        MemoryCandidate.model_validate(
            {**candidate.model_dump(mode="json"), "sourceRefs": []}
        )
    with pytest.raises(PydanticValidationError):
        MemoryCandidate.model_validate(
            {
                **candidate.model_dump(mode="json"),
                "linkCandidates": [
                    {
                        "type": "INVENTED_LINK",
                        "toRecordId": str(uuid.uuid4()),
                        "toRevisionId": str(uuid.uuid4()),
                    }
                ],
            }
        )

    with pytest.raises(PydanticValidationError):
        H3DecisionRequest.model_validate(
            {
                "artifactId": str(REPORT_ARTIFACT_ID),
                "expectedArtifactDigest": "a" * 64,
                "decision": "REQUEST_CHANGES",
            }
        )
    with pytest.raises(PydanticValidationError):
        H3DecisionRequest.model_validate(
            {
                "artifactId": str(REPORT_ARTIFACT_ID),
                "expectedArtifactDigest": "a" * 64,
                "decision": "REJECT",
                "editedStatement": "cannot edit a reject",
            }
        )
    request = H3DecisionRequest.model_validate(
        {
            "artifactId": str(REPORT_ARTIFACT_ID),
            "expectedArtifactDigest": "a" * 64,
            "decision": "ACCEPT",
            "editedStatement": "  edited statement  ",
            "memoryRevisionId": str(uuid.uuid4()),
        }
    )
    assert request.editedStatement == "edited statement"


def test_report_ref_validation_rejects_missing_or_wrong_digest() -> None:
    outcome = _pure_outcome()
    docs = build_s7_documents(
        customer_id=outcome.customerId,
        run_id=outcome.runId,
        evidence=_evidence(outcome),
    )
    known = {
        OUTCOME_ARTIFACT_ID: digest_body(outcome),
        PLAN_REF_ID: PLAN_DIGEST_VALUE,
        PROPOSAL_REF_ID: PROPOSAL_DIGEST_VALUE,
        QUERY_REF_ID: QUERY_DIGEST_VALUE,
        CONTEXT_REF_ID: CONTEXT_DIGEST_VALUE,
        CARD_ARTIFACT_ID: CARD_REF_DIGEST,
    }
    validate_report_refs(docs.report, known)
    validate_candidate_refs(docs.memory_candidates, known)
    with pytest.raises(ValidationError):
        validate_report_refs(
            docs.report, {k: v for k, v in known.items() if k != PLAN_REF_ID}
        )
    with pytest.raises(ValidationError):
        validate_report_refs(docs.report, {**known, PLAN_REF_ID: "f" * 64})
    with pytest.raises(ValidationError):
        validate_candidate_refs(
            docs.memory_candidates,
            {k: v for k, v in known.items() if k != OUTCOME_ARTIFACT_ID},
        )


def test_report_memory_modules_are_socket_free_and_parse_contract() -> None:
    app_dir = Path(__file__).resolve().parents[1] / "app"
    harness_dir = app_dir / "modules" / "harness"
    forbidden_imports = {
        "socket",
        "requests",
        "httpx",
        "urllib",
        "urllib3",
        "aiohttp",
        "http",
        "subprocess",
    }
    targets = (
        harness_dir / "stages" / "report.py",
        harness_dir / "human_gates.py",
        harness_dir / "contracts.py",
        app_dir / "modules" / "products" / "service.py",
        app_dir / "interfaces" / "analyst_api" / "harness_routes.py",
    )
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_imports, path.name
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in forbidden_imports, path.name

    with socket_guard():
        outcome = _pure_outcome()
        docs = build_s7_documents(
            customer_id=outcome.customerId,
            run_id=outcome.runId,
            evidence=_evidence(outcome),
        )
        assert docs.report.verdict == "REFUTED"


_PROMOTED = {
    "match_revision": uuid.UUID("00000000-0000-4000-8000-0000117f0001"),
    "analysis": uuid.UUID("00000000-0000-4000-8000-0000117f0002"),
    "hypothesis": uuid.UUID("00000000-0000-4000-8000-0000117f0003"),
    "revision": uuid.UUID("00000000-0000-4000-8000-0000117f0004"),
    "statement": "Manually promoted analysis hypothesis for harness memory.",
}
_PROMOTED_B = {
    "match_revision": uuid.UUID("00000000-0000-4000-8000-0000117f0101"),
    "analysis": uuid.UUID("00000000-0000-4000-8000-0000117f0102"),
    "hypothesis": uuid.UUID("00000000-0000-4000-8000-0000117f0103"),
    "revision": uuid.UUID("00000000-0000-4000-8000-0000117f0104"),
    "statement": "Manually promoted analysis hypothesis for the other tenant.",
}


def _cleanup_extras(engine: Engine) -> None:
    params = {"a": CUSTOMER_A, "b": CUSTOMER_B}
    triggers = (
        ("products.product_revisions", "trg_products_product_revisions_immutable"),
        ("products.deliveries", "trg_products_deliveries_immutable"),
        ("analysis.hypothesis_revisions", "trg_analysis_hypothesis_revisions_immutable"),
        ("relevance.match_revisions", "trg_relevance_match_revisions_immutable"),
        ("memory.records", "trg_memory_records_immutable"),
        ("memory.relationships", "trg_memory_relationships_immutable"),
    )
    with engine.begin() as connection:
        for table, trigger in triggers:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
        for table in ("products.export_artifacts", "products.deliveries"):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params
            )
        connection.execute(
            text("DELETE FROM products.product_revisions WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM products.products WHERE customer_id IN (:a, :b)"), params
        )
        connection.execute(
            text("DELETE FROM memory.relationships WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM memory.records WHERE customer_id IN (:a, :b)"), params
        )
        connection.execute(
            text("DELETE FROM analysis.hypothesis_revisions WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM analysis.hypotheses WHERE customer_id IN (:a, :b)"), params
        )
        connection.execute(
            text("DELETE FROM analysis.analyses WHERE customer_id IN (:a, :b)"), params
        )
        connection.execute(
            text("DELETE FROM relevance.match_revisions WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        for table, trigger in triggers:
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))


def _seed_promoted_revision(
    engine: Engine,
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
    match_id: uuid.UUID,
    profile_id: uuid.UUID,
    author_id: uuid.UUID,
    spec: Mapping[str, Any],
) -> None:
    digest = hashlib.sha256(str(spec["statement"]).encode("utf-8")).hexdigest()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO relevance.match_revisions "
                "(id, match_id, customer_id, report_id, report_revision_id, "
                "profile_revision_id, revision_no, rule_version, outcome, rationale, "
                "factors, content_digest) VALUES "
                "(:id, :match, :customer, :report, :report_rev, :profile, 1, 'v1', "
                "'MATCH', 'synthetic promoted row', '[]'::jsonb, :digest)"
            ),
            {
                "id": spec["match_revision"],
                "match": match_id,
                "customer": customer_id,
                "report": report_id,
                "report_rev": report_revision_id,
                "profile": profile_id,
                "digest": hashlib.sha256(b"match-revision").hexdigest(),
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.analyses "
                "(id, customer_id, report_id, match_revision_id, profile_revision_id, "
                "title, created_by) VALUES "
                "(:id, :customer, :report, :match_rev, :profile, '0046 promoted', :author)"
            ),
            {
                "id": spec["analysis"],
                "customer": customer_id,
                "report": report_id,
                "match_rev": spec["match_revision"],
                "profile": profile_id,
                "author": author_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypotheses "
                "(id, analysis_id, customer_id, author_id, status, current_revision_id) "
                "VALUES (:id, :analysis, :customer, :author, 'APPROVED', NULL)"
            ),
            {
                "id": spec["hypothesis"],
                "analysis": spec["analysis"],
                "customer": customer_id,
                "author": author_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypothesis_revisions "
                "(id, hypothesis_id, customer_id, revision_no, statement, rationale, "
                "alternatives, criteria, content_digest, author_id) VALUES "
                "(:id, :hypothesis, :customer, 1, :statement, 'synthetic rationale', "
                "'none', 'scope', :digest, :author)"
            ),
            {
                "id": spec["revision"],
                "hypothesis": spec["hypothesis"],
                "customer": customer_id,
                "statement": spec["statement"],
                "digest": digest,
                "author": author_id,
            },
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = :rev WHERE id = :id"
            ),
            {"rev": spec["revision"], "id": spec["hypothesis"]},
        )


def _seed_promoted_a(engine: Engine) -> None:
    _seed_promoted_revision(
        engine,
        customer_id=CUSTOMER_A,
        report_id=REPORT_A,
        report_revision_id=REVISION_A,
        match_id=uuid.UUID("00000000-0000-4000-8000-0000115c0031"),
        profile_id=PROFILE_A,
        author_id=ANALYST_A,
        spec=_PROMOTED,
    )


def _product_rows(engine: Engine, customer_id: uuid.UUID) -> list[Mapping[str, Any]]:
    with engine.connect() as connection:
        return [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT p.id, p.customer_id, p.hypothesis_id, p.product_type, "
                    "p.harness_run_id, p.current_revision_id, r.revision_no, "
                    "r.title, r.body, r.source_refs, r.content_digest, r.created_by "
                    "FROM products.products p "
                    "LEFT JOIN products.product_revisions r "
                    "ON r.id = p.current_revision_id "
                    "WHERE p.customer_id = :customer ORDER BY p.id"
                ),
                {"customer": customer_id},
            ).mappings()
        ]


def _memory_rows(engine: Engine, customer_id: uuid.UUID) -> list[Mapping[str, Any]]:
    with engine.connect() as connection:
        return [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT id, entity_type, entity_id, revision_id, epistemic_class, "
                    "status, statement, uncertainty, source_refs, scope_key, "
                    "occurred_at, retention_until FROM memory.records "
                    "WHERE customer_id = :customer ORDER BY occurred_at, id"
                ),
                {"customer": customer_id},
            ).mappings()
        ]


def _feedback_rows(engine: Engine, customer_id: uuid.UUID) -> list[Mapping[str, Any]]:
    with engine.connect() as connection:
        return [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT id, hypothesis_id, kind, sector, technique_id, "
                    "accepted_statement, reviewer_id FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id = :customer ORDER BY created_at, id"
                ),
                {"customer": customer_id},
            ).mappings()
        ]


def _deliveries(engine: Engine, customer_id: uuid.UUID) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT count(*) FROM products.deliveries WHERE customer_id = :customer"
                ),
                {"customer": customer_id},
            ).scalar_one()
        )


def _exports(engine: Engine, customer_id: uuid.UUID) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT count(*) FROM products.export_artifacts "
                    "WHERE customer_id = :customer"
                ),
                {"customer": customer_id},
            ).scalar_one()
        )


def _h3(
    client: TestClient,
    headers: Mapping[str, str],
    run_id: str,
    artifact: Mapping[str, Any],
    decision: str,
    *,
    note: str | None = None,
    edited: str | None = None,
    memory_revision_id: uuid.UUID | None = None,
    customer: uuid.UUID = CUSTOMER_A,
    digest: str | None = None,
) -> Any:
    body: dict[str, Any] = {
        "artifactId": str(artifact["id"]),
        "expectedArtifactDigest": digest or str(artifact["digest"]),
        "decision": decision,
    }
    if note is not None:
        body["note"] = note
    if edited is not None:
        body["editedStatement"] = edited
    if memory_revision_id is not None:
        body["memoryRevisionId"] = str(memory_revision_id)
    return client.post(
        f"{_runs_url(customer)}/{run_id}/h3/decisions",
        headers=dict(headers),
        json=body,
    )


def _to_h3(
    client: TestClient,
    migrator: Engine,
    *,
    analyst: Mapping[str, str],
    reviewer: Mapping[str, str],
    outcome_kwargs: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    run, card, plan, _queries = _accept_all_cards(
        client, migrator, analyst=analyst, reviewer=reviewer
    )
    outcome = _post_outcome(
        client,
        analyst,
        run["id"],
        _outcome_payload(card, plan, **dict(outcome_kwargs or {})),
    )
    assert outcome.status_code == 200, outcome.text
    outcome_json = outcome.json()
    h2 = _h2(client, reviewer, run["id"], outcome_json["artifact"], "ACCEPT")
    assert h2.status_code == 200, h2.text
    h2_json = h2.json()
    assert (h2_json["run"]["status"], h2_json["run"]["currentStage"]) == (
        "RUNNING",
        "S7",
    )
    advanced = _advance(client, analyst, h2_json["run"], key="s7")
    assert advanced.status_code == 200, advanced.text
    s7 = advanced.json()
    assert s7["artifact"]["artifactType"] == "HUNT_REPORT_DRAFT"
    assert s7["artifact"]["status"] == "PROPOSED"
    assert (s7["run"]["status"], s7["run"]["currentStage"]) == (
        "WAITING_HUMAN",
        "H3",
    )
    timeline = _timeline(client, analyst, run["id"])
    report = next(
        a for a in timeline["artifacts"] if a["artifactType"] == "HUNT_REPORT_DRAFT"
    )
    candidates = next(
        a for a in timeline["artifacts"] if a["artifactType"] == "MEMORY_CANDIDATE"
    )
    return s7["run"], report, candidates, outcome_json["artifact"]


@pytest.fixture(scope="module")
def report_migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    engine = create_engine(MIGRATOR_URL)
    if _version(engine) != HEAD_REVISION:
        _alembic_upgrade()
    assert _version(engine) == HEAD_REVISION
    yield engine
    engine.dispose()


@pytest.fixture
def seeded(report_migrator: Engine) -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _reset(report_migrator)
    _cleanup_extras(report_migrator)
    _seed(report_migrator)
    try:
        yield report_migrator, runtime
    finally:
        _cleanup_extras(report_migrator)
        _reset(report_migrator)
        runtime.dispose()


@db
def test_db_s7_h3_accept_without_promoted_revision_defers_memory_and_publishes_draft(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, report, candidates, _outcome_artifact = _to_h3(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            outcome_kwargs={
                "hits": [{"queryId": "story-1", "disposition": "FP"}],
                "typed_outcomes": ["DETECTION_OPPORTUNITY"],
            },
        )
        # Before H3 there is no product and no memory record.
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _memory_rows(migrator, CUSTOMER_A) == []
        body = report["body"]
        assert body["status"] == "DRAFT"
        assert body["verdict"] == "REFUTED"
        assert body["escalation"] is False
        assert body["disclaimer"] == REPORT_DISCLAIMER
        assert all(section["artifactRefs"] for section in body["sections"])
        assert "внешний отчёт ≠ локальная валидация" in render_report_body(
            parse_hunt_report_draft(report)
        )
        candidate_body = candidates["body"]
        assert candidate_body["candidates"]
        assert all(item["retentionDays"] == 1826 for item in candidate_body["candidates"])
        assert report["createdBy"] == str(ANALYST_A)

        # A repeat advance at H3 is blocked (run is waiting for the human).
        again = _advance(client, analyst, run, key="s7-again")
        assert again.status_code == 409, again.text

        accepted = _h3(client, reviewer, run["id"], report, "ACCEPT", note=" ok ")
        assert accepted.status_code == 200, accepted.text
        decision = accepted.json()
        assert decision["decision"] == "ACCEPT"
        assert decision["verdict"] == "REFUTED"
        assert decision["escalation"] is False
        assert decision["memoryDeferred"] is True
        assert decision["memoryRecordIds"] == []
        assert decision["productId"]
        assert decision["productRevisionId"]
        assert decision["gateResult"]["gate"] == "H3"
        assert decision["gateResult"]["outcome"] == "ACCEPT"
        assert decision["gateResult"]["reasonCode"] == "MEMORY_CANDIDATE_DEFERRED"
        assert decision["gateResult"]["decidedBy"] == str(REVIEWER_A)
        assert (decision["run"]["status"], decision["run"]["currentStage"]) == (
            "COMPLETED",
            "DONE",
        )
        gate_rows = [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H3"]
        assert len(gate_rows) == 1
        assert gate_rows[0]["reason_code"] == "MEMORY_CANDIDATE_DEFERRED"
        assert gate_rows[0]["details"]["memoryDeferred"] is True
        assert gate_rows[0]["details"]["expectedArtifactDigest"] == report["digest"]

        products = _product_rows(migrator, CUSTOMER_A)
        assert len(products) == 1
        product = products[0]
        assert product["product_type"] == "HUNT_REPORT"
        assert product["hypothesis_id"] is None
        assert str(product["harness_run_id"]) == run["id"]
        assert product["revision_no"] == 1
        assert product["title"] == body["title"] or product["title"]
        refs = product["source_refs"]
        assert isinstance(refs, list) and refs
        section_refs = [
            ref
            for section in body["sections"]
            for ref in section["artifactRefs"]
        ]
        assert {json.dumps(ref, sort_keys=True) for ref in refs} == {
            json.dumps(ref, sort_keys=True) for ref in section_refs
        }
        assert all(ref.get("digest") for ref in refs)
        assert product["content_digest"] == product["content_digest"][:64]
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0
        assert not any(
            "DELIVER" in str(row["action"]).upper() or "NOTIF" in str(row["action"]).upper()
            for row in _audits(migrator, run_id=run["id"])
        )
        assert any(
            event["eventType"] == "HUMAN_DECISION"
            and event["payload"]["decision"] == "ACCEPT"
            for event in _timeline(client, analyst, run["id"])["events"]
        )
        assert any(
            row["action"] == "HARNESS_GATE_RESULT"
            and row["payload"]["gate"] == "H3"
            for row in _audits(migrator, run_id=run["id"])
        )

        repeat = _h3(client, reviewer, run["id"], report, "ACCEPT")
        assert repeat.status_code == 409, repeat.text
        assert len([g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H3"]) == 1
        assert len(_product_rows(migrator, CUSTOMER_A)) == 1
        assert _memory_rows(migrator, CUSTOMER_A) == []


@db
def test_db_h3_accept_with_promoted_revision_accepts_memory_and_edit_feedback(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    _seed_promoted_a(migrator)
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, report, _candidates, _outcome = _to_h3(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            outcome_kwargs={
                "hits": [{"queryId": "story-1", "disposition": "TP"}],
                "typed_outcomes": ["HUNT_OPPORTUNITY"],
            },
        )
        assert report["body"]["escalation"] is True
        assert report["body"]["sections"][0]["heading"] == ESCALATION_HEADING
        assert report["body"]["sections"][0]["body"].startswith("ESCALATION:")
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _product_rows(migrator, CUSTOMER_A) == []

        accepted = _h3(
            client,
            reviewer,
            run["id"],
            report,
            "ACCEPT",
            note="publish accepted",
            edited="  Synthetic accepted hunt hypothesis, edited for few-shot.  ",
            memory_revision_id=_PROMOTED["revision"],
        )
        assert accepted.status_code == 200, accepted.text
        decision = accepted.json()
        assert decision["decision"] == "ACCEPT"
        assert decision["verdict"] == "SUPPORTED"
        assert decision["escalation"] is True
        assert decision["memoryDeferred"] is False
        assert len(decision["memoryRecordIds"]) == 2
        assert decision["productId"]
        assert decision["gateResult"]["reasonCode"] == "HUNT_PUBLISHED"
        assert decision["run"]["status"] == "COMPLETED"
        assert decision["run"]["currentStage"] == "DONE"

        memory = _memory_rows(migrator, CUSTOMER_A)
        assert len(memory) == 2
        assert {row["epistemic_class"] for row in memory} == {"DECISION", "OBSERVATION"}
        for row in memory:
            assert row["entity_type"] == "HYPOTHESIS"
            assert row["entity_id"] == _PROMOTED["hypothesis"]
            assert row["revision_id"] == _PROMOTED["revision"]
            assert row["status"] == "ACCEPTED"
            assert row["scope_key"] == f"harness:{run['id']}"
            assert row["statement"]
            assert row["uncertainty"] in ("LOW", "MODERATE", "HIGH")
            assert row["source_refs"]
            assert row["retention_until"] - row["occurred_at"] == timedelta(days=1826)
        observation = next(
            row for row in memory if row["epistemic_class"] == "OBSERVATION"
        )
        assert "SUPPORTED" in observation["statement"]

        # The report's body is rendered with escalation first.
        product = _product_rows(migrator, CUSTOMER_A)[0]
        assert product["product_type"] == "HUNT_REPORT"
        assert product["body"].splitlines()[0].startswith("ESCALATION:")
        assert "внешний отчёт ≠ локальная валидация" in product["body"]
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0

        feedback = _feedback_rows(migrator, CUSTOMER_A)
        assert any(row["kind"] == "EDIT" for row in feedback)
        edit_row = next(row for row in feedback if row["kind"] == "EDIT")
        assert edit_row["accepted_statement"] == (
            "Synthetic accepted hunt hypothesis, edited for few-shot."
        )
        assert edit_row["reviewer_id"] == REVIEWER_A
        assert edit_row["sector"] == "aviation"

        with runtime.connect() as connection:
            apply_identity_scope(
                connection,
                Identity(
                    user_id=ANALYST_B,
                    email="0046-b@example.test",
                    display_name="other tenant",
                    roles=("ANALYST",),
                    customer_ids=(CUSTOMER_B,),
                ),
            )
            other_examples = SqlFewShotFeedback(connection).examples_for(
                customer_id=CUSTOMER_B,
                sector="aviation",
                technique_id="T1059.001",
            )
            assert all(
                "edited for few-shot" not in example.statement
                for example in other_examples
            )
        with runtime.connect() as connection:
            apply_identity_scope(
                connection,
                Identity(
                    user_id=ANALYST_A,
                    email="0046-a@example.test",
                    display_name="analyst a",
                    roles=("ANALYST",),
                    customer_ids=(CUSTOMER_A,),
                ),
            )
            own_examples = SqlFewShotFeedback(connection).examples_for(
                customer_id=CUSTOMER_A,
                sector="aviation",
                technique_id="T1059.001",
            )
            assert any(
                example.statement
                == "Synthetic accepted hunt hypothesis, edited for few-shot."
                for example in own_examples
            )
        with runtime.connect() as connection:
            history = memory_history(
                connection,
                Identity(
                    user_id=REVIEWER_A,
                    email="0046-r@example.test",
                    display_name="reviewer",
                    roles=("REVIEWER",),
                    customer_ids=(CUSTOMER_A,),
                ),
                scope_key=f"harness:{run['id']}",
            )
            assert len(history) == 2
            assert {view.epistemic_class for view in history} == {
                "DECISION",
                "OBSERVATION",
            }


@db
def test_db_h3_reject_writes_nothing(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    _seed_promoted_a(migrator)
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, report, _candidates, _outcome = _to_h3(
            client, migrator, analyst=analyst, reviewer=reviewer
        )
        rejected = _h3(
            client,
            reviewer,
            run["id"],
            report,
            "REJECT",
            note="not enough coverage",
            memory_revision_id=_PROMOTED["revision"],
        )
        assert rejected.status_code == 200, rejected.text
        decision = rejected.json()
        assert decision["decision"] == "REJECT"
        assert decision["memoryRecordIds"] == []
        assert decision["memoryDeferred"] is False
        assert decision["productId"] is None
        assert decision["productRevisionId"] is None
        assert decision["gateResult"]["reasonCode"] == "HUMAN_REJECTED"
        assert (decision["run"]["status"], decision["run"]["currentStage"]) == (
            "COMPLETED",
            "DONE",
        )
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _memory_rows(migrator, CUSTOMER_A) == []
        artifact = next(
            a
            for a in _timeline(client, analyst, run["id"])["artifacts"]
            if a["id"] == report["id"]
        )
        assert artifact["status"] == "REJECTED"
        repeat = _h3(client, reviewer, run["id"], report, "REJECT")
        assert repeat.status_code == 409, repeat.text


@db
def test_db_h3_self_review_is_403_audited_and_writes_nothing(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        self_user = _headers(SELF_A)
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        # SELF_A has ANALYST+REVIEWER: author the S7 draft in its own run.
        run, report, _candidates, _outcome = _to_h3(
            client, migrator, analyst=self_user, reviewer=reviewer
        )
        assert report["createdBy"] == str(SELF_A)
        denied = _h3(client, self_user, run["id"], report, "ACCEPT")
        assert denied.status_code == 403, denied.text
        denials = _audits(
            migrator, run_id=run["id"], action="HARNESS_SELF_REVIEW_DENIED"
        )
        assert len(denials) == 1
        assert denials[0]["payload"]["reason"] == "SELF_REVIEW"
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H3"] == []
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _memory_rows(migrator, CUSTOMER_A) == []
        still_waiting = _timeline(client, analyst, run["id"])
        assert (still_waiting["run"]["status"], still_waiting["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H3",
        )


@db
def test_db_h3_before_s7_is_409(
    seeded: tuple[Engine, Engine],
) -> None:
    _migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        created = client.post(
            _runs_url(CUSTOMER_A),
            headers=analyst,
            json={
                "triggerKind": "REPORT_REVISION",
                "triggerRef": {
                    "reportId": str(REPORT_A),
                    "reportRevisionId": str(REVISION_A),
                    "reportDigest": "a5" * 32,
                },
                "budgetLimits": {
                    "maxTokens": 2000,
                    "maxCost": 1,
                    "maxToolCalls": 60,
                    "maxStages": 20,
                },
            },
        )
        assert created.status_code == 201, created.text
        early = _h3(
            client,
            reviewer,
            created.json()["id"],
            {"id": str(uuid.uuid4()), "digest": "a" * 64},
            "ACCEPT",
        )
        assert early.status_code == 409, early.text


def _runtime_denial_audits(
    engine: Engine,
    *,
    customer_ids: tuple[uuid.UUID, ...],
    run_id: uuid.UUID,
) -> list[Mapping[str, Any]]:
    identity = Identity(
        user_id=REVIEWER_A,
        email="h07-runtime-audit@example.test",
        display_name="h07 runtime audit",
        roles=("REVIEWER",),
        customer_ids=customer_ids,
    )
    with Session(engine) as session, session.begin():
        apply_identity_scope(session, identity)
        rows = session.execute(
            text(
                "SELECT actor_id, action, object_type, object_id, customer_id, "
                "attempted_customer_id, correlation_id, payload "
                "FROM governance.audit_events "
                "WHERE action = 'HARNESS_ACCESS_DENIED' AND correlation_id = :corr"
            ),
            {"corr": str(run_id)},
        ).mappings()
        return [
            dict(row)
            for row in rows
            if row["payload"].get("reason") == "MEMORY_REVISION_SCOPE"
        ]


@db
def test_db_h3_tenant_role_binding_and_foreign_memory_revision_are_refused(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    _seed_promoted_revision(
        migrator,
        customer_id=CUSTOMER_B,
        report_id=uuid.UUID("00000000-0000-4000-8000-0000115c0023"),
        report_revision_id=uuid.UUID("00000000-0000-4000-8000-0000115c0024"),
        match_id=uuid.UUID("00000000-0000-4000-8000-0000115c0032"),
        profile_id=uuid.UUID("00000000-0000-4000-8000-0000115c0042"),
        author_id=ANALYST_B,
        spec=_PROMOTED_B,
    )
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, report, _candidates, _outcome = _to_h3(
            client, migrator, analyst=analyst, reviewer=reviewer
        )
        analyst_only = _h3(client, analyst, run["id"], report, "ACCEPT")
        assert analyst_only.status_code == 403, analyst_only.text
        other_tenant = _h3(client, _headers(REVIEWER_B), run["id"], report, "ACCEPT")
        assert other_tenant.status_code == 404, other_tenant.text
        stale = _h3(
            client, reviewer, run["id"], report, "ACCEPT", digest="f" * 64
        )
        assert stale.status_code == 409, stale.text
        foreign_memory = _h3(
            client,
            reviewer,
            run["id"],
            report,
            "ACCEPT",
            memory_revision_id=_PROMOTED_B["revision"],
        )
        assert foreign_memory.status_code == 404, foreign_memory.text
        scope_denials = [
            row
            for row in _audits(migrator, run_id=run["id"])
            if row["action"] == "HARNESS_ACCESS_DENIED"
            and row["payload"].get("reason") == "MEMORY_REVISION_SCOPE"
        ]
        assert len(scope_denials) == 1
        assert scope_denials[0]["actor_id"] == REVIEWER_A
        missing_memory = _h3(
            client,
            reviewer,
            run["id"],
            report,
            "ACCEPT",
            memory_revision_id=uuid.uuid4(),
        )
        assert missing_memory.status_code == 404, missing_memory.text
        scope_denials = [
            row
            for row in _audits(migrator, run_id=run["id"])
            if row["action"] == "HARNESS_ACCESS_DENIED"
            and row["payload"].get("reason") == "MEMORY_REVISION_SCOPE"
        ]
        assert len(scope_denials) == 2
        # The denial audit is visible to the runtime role for this tenant only,
        # with customer_id/correlation_id/object_id all bound to the run.
        visible_to_a = _runtime_denial_audits(
            runtime,
            customer_ids=(CUSTOMER_A,),
            run_id=uuid.UUID(str(run["id"])),
        )
        assert len(visible_to_a) == 2
        for row in visible_to_a:
            assert str(row["actor_id"]) == str(REVIEWER_A)
            assert str(row["customer_id"]) == str(CUSTOMER_A)
            assert str(row["object_id"]) == str(run["id"])
            assert str(row["correlation_id"]) == str(run["id"])
            assert row["attempted_customer_id"] is None
            assert row["payload"].get("reason") == "MEMORY_REVISION_SCOPE"
        assert (
            _runtime_denial_audits(
                runtime,
                customer_ids=(CUSTOMER_B,),
                run_id=uuid.UUID(str(run["id"])),
            )
            == []
        )
        # A failed decision rolls back the product and memory writes.
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H3"] == []

        # The real reviewer still succeeds with the tenant's own revision.
        _seed_promoted_a(migrator)
        ok = _h3(
            client,
            reviewer,
            run["id"],
            report,
            "ACCEPT",
            memory_revision_id=_PROMOTED["revision"],
        )
        assert ok.status_code == 200, ok.text
        assert len(_memory_rows(migrator, CUSTOMER_A)) == 2
        assert len(_product_rows(migrator, CUSTOMER_A)) == 1
        assert _memory_rows(migrator, CUSTOMER_B) == []
        assert _product_rows(migrator, CUSTOMER_B) == []


@db
def test_db_h3_accept_keeps_legacy_products_routes_200_and_404_not_500(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    _seed_promoted_a(migrator)
    analyst_identity = Identity(
        user_id=ANALYST_A,
        email="h07-brief@example.test",
        display_name="analyst a",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, analyst_identity)
        legacy_revision = products_service.create_draft(
            session,
            analyst_identity,
            analysis_id=_PROMOTED["analysis"],
            title="Legacy analysis brief",
            body="Legacy analysis brief body.",
        )
        legacy_product_id = legacy_revision.product_id
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        before = client.get("/api/analyst/v1/products", headers=analyst)
        assert before.status_code == 200, before.text
        assert [item["id"] for item in before.json()] == [str(legacy_product_id)]

        run, report, _candidates, _outcome = _to_h3(
            client, migrator, analyst=analyst, reviewer=reviewer
        )
        accepted = _h3(client, reviewer, run["id"], report, "ACCEPT")
        assert accepted.status_code == 200, accepted.text
        hunt_product_id = accepted.json()["productId"]
        hunt_revision_id = accepted.json()["productRevisionId"]
        assert hunt_product_id is not None
        assert hunt_revision_id is not None
        hunt_rows = [
            row
            for row in _product_rows(migrator, CUSTOMER_A)
            if row["product_type"] == "HUNT_REPORT"
        ]
        assert len(hunt_rows) == 1
        assert str(hunt_rows[0]["created_by"]) == str(REVIEWER_A)

        listing = client.get("/api/analyst/v1/products", headers=analyst)
        assert listing.status_code == 200, listing.text
        listed_ids = [item["id"] for item in listing.json()]
        assert listed_ids == [str(legacy_product_id)]
        assert str(hunt_product_id) not in listed_ids

        legacy_get = client.get(
            f"/api/analyst/v1/products/{legacy_product_id}", headers=analyst
        )
        assert legacy_get.status_code == 200, legacy_get.text
        hunt_get = client.get(
            f"/api/analyst/v1/products/{hunt_product_id}", headers=analyst
        )
        assert hunt_get.status_code == 404, hunt_get.text

        # H-05/OQ-05: a valid H3 ACCEPT is the export gate for HUNT_REPORT,
        # while two-person export still holds. The revision author (the H3
        # reviewer) passes the gate but is refused 403 before any artifact
        # is created; no SAWarning for a NULL hypothesis pointer.
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            hunt_export = client.post(
                f"/api/analyst/v1/products/{hunt_product_id}/exports",
                headers=reviewer,
                json={
                    "revision_id": hunt_revision_id,
                    "expected_revision_id": hunt_revision_id,
                    "format": "md",
                },
            )
        assert hunt_export.status_code == 403, hunt_export.text
        assert hunt_export.json()["code"] == "FORBIDDEN"
        assert not [item for item in caught if issubclass(item.category, SAWarning)]
        hunt_exports = client.get(
            f"/api/analyst/v1/products/{hunt_product_id}/exports", headers=analyst
        )
        assert hunt_exports.status_code == 200
        assert hunt_exports.json() == []


@db
def test_db_h3_visibility_gap_report_from_s7_accepts_draft_without_memory(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_B)
        reviewer = _headers(REVIEWER_B)
        created = client.post(
            _runs_url(CUSTOMER_B),
            headers=analyst,
            json={
                "triggerKind": "REPORT_REVISION",
                "triggerRef": {
                    "reportId": "00000000-0000-4000-8000-0000115c0023",
                    "reportRevisionId": "00000000-0000-4000-8000-0000115c0024",
                    "reportDigest": "b5" * 32,
                },
                "budgetLimits": {
                    "maxTokens": 2000,
                    "maxCost": 1,
                    "maxToolCalls": 60,
                    "maxStages": 20,
                },
            },
        )
        assert created.status_code == 201, created.text
        run = created.json()
        s0 = _advance(
            client, analyst, run, key="s0", body=_context_body(run), customer=CUSTOMER_B
        )
        assert s0.status_code == 200, s0.text
        run = s0.json()["run"]
        s1 = _advance(client, analyst, run, key="s1", customer=CUSTOMER_B)
        assert s1.status_code == 200, s1.text
        run = s1.json()["run"]
        s2 = _advance(client, analyst, run, key="s2", customer=CUSTOMER_B)
        assert s2.status_code == 200, s2.text
        run = s2.json()["run"]
        s3 = _advance(client, analyst, run, key="s3", customer=CUSTOMER_B)
        assert s3.status_code == 200, s3.text
        assert s3.json()["gateResult"]["outcome"] == "NO_GO"
        assert (s3.json()["run"]["status"], s3.json()["run"]["currentStage"]) == (
            "RUNNING",
            "S7",
        )
        s7 = _advance(client, analyst, s3.json()["run"], key="s7", customer=CUSTOMER_B)
        assert s7.status_code == 200, s7.text
        body = s7.json()
        assert body["artifact"]["artifactType"] == "HUNT_REPORT_DRAFT"
        assert (body["run"]["status"], body["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H3",
        )
        report = body["artifact"]
        assert report["body"]["verdict"] == "INCONCLUSIVE"
        assert report["body"]["typedOutcomes"] == ["VISIBILITY_GAP"]
        assert report["body"]["escalation"] is False
        timeline = _timeline(client, analyst, run["id"], customer=CUSTOMER_B)
        assert any(
            a["artifactType"] == "MEMORY_CANDIDATE" for a in timeline["artifacts"]
        )
        accepted = _h3(
            client,
            reviewer,
            run["id"],
            report,
            "ACCEPT",
            customer=CUSTOMER_B,
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["memoryDeferred"] is True
        assert accepted.json()["gateResult"]["reasonCode"] == "MEMORY_CANDIDATE_DEFERRED"
        products = _product_rows(migrator, CUSTOMER_B)
        assert len(products) == 1
        assert products[0]["product_type"] == "HUNT_REPORT"
        assert _memory_rows(migrator, CUSTOMER_B) == []
