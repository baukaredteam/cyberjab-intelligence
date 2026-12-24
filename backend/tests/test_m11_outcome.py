"""H-06 (M11): S6 outcome intake, HuntOutcome, G5 and human gate H2.

The outcome contract is deterministic code: verdict is computed only by the
coverage rule (SUPPORTED on a confirmed TP; REFUTED only when all planned
stories ran inside the planned window with confirmed coverage and no
TP/UNDETERMINED; everything else INCONCLUSIVE). An untriaged hit is
UNDETERMINED, never BENIGN. TP/UNDETERMINED escalates and puts
SUSPICIOUS_SECURITY_EVENT first. The hunting hypothesis status is never
mutated by an outcome; H2 is a REVIEWER-only per-artifact decision bound to
(artifact.id, digest) with self-review refused (403) and a repeat refused
(409). No code on this path performs a network call or SIEM execution.
"""

from __future__ import annotations

import ast
import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Engine, create_engine, text

from app.core.errors import ValidationError
from app.modules.harness.contracts import (
    ArtifactRef,
    H2DecisionRequest,
    HuntOutcome,
    HuntOutcomeIntake,
    HuntPlan,
    OutcomeWindow,
    PlanStory,
    PlanWindow,
    QueryDraft,
    QueryDraftBatch,
    Scope,
    StageArtifactInvalid,
    digest_body,
)
from app.modules.harness.gates import evaluate_g5, parse_hunt_outcome
from app.modules.harness.stages.outcome import (
    canonical_typed_outcomes,
    compute_verdict,
    h2_gate_details,
    h2_transition,
    normalize_note_digest,
)
from tests.m8_llm_spy import socket_guard
from tests.test_m11_s3_s4_h1 import (
    ANALYST_A,
    ANALYST_B,
    CUSTOMER_A,
    HEAD_REVISION,
    MIGRATOR_URL,
    REVIEWER_A,
    RUNTIME_URL,
    SELF_A,
    _alembic_upgrade,
    _audits,
    _client,
    _gate_rows,
    _h1,
    _headers,
    _hypotheses,
    _reset,
    _runs_url,
    _seed,
    _timeline,
    _to_h1,
    _version,
)

db = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATOR_URL),
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

CUSTOMER_ID = uuid.UUID("00000000-0000-4000-8000-0000116c0001")
RUN_ID = uuid.UUID("00000000-0000-4000-8000-0000116c0071")
INVENTORY_ID = uuid.UUID("00000000-0000-4000-8000-0000116c0051")
PLAN_ARTIFACT_ID = uuid.UUID("00000000-0000-4000-8000-0000116c0081")
PLAN_DIGEST = "1a" * 32
CARD_DIGEST = "2b" * 32
OUTCOME_ARTIFACT_ID = uuid.UUID("00000000-0000-4000-8000-0000116c0091")

PLANNED_START = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
PLANNED_END = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
RETENTION_BOUND = PLANNED_END - timedelta(days=90)


def _story(story_id: str, technique: str = "T1059.001") -> PlanStory:
    return PlanStory(
        id=story_id,
        techniqueId=technique,
        proposalContentDigest="a" * 64,
        methodology="Review matching AQL results in the planned window.",
        expectedMalicious="PowerShell loader commands.",
        expectedBenign="Approved administrative PowerShell.",
    )


def _pure_plan() -> HuntPlan:
    return HuntPlan(
        schemaVersion=1,
        customerId=CUSTOMER_ID,
        runId=RUN_ID,
        hypothesisRef=ArtifactRef(artifactId=PLAN_ARTIFACT_ID, digest=PLAN_DIGEST),
        inventoryRevisionId=INVENTORY_ID,
        scope=Scope(assets=("asset-a",), segments=("segment-a",), exclusions=()),
        window=PlanWindow(
            start=PLANNED_START,
            end=PLANNED_END,
            retentionBound=RETENTION_BOUND,
        ),
        requirements=(),
        telemetryGaps=(),
        feasibility="GO",
        conditions=(),
        stories=(_story("story-1"), _story("story-2", "T1053.005")),
        validationPlan="Confirm coverage and triage every hit.",
        intelQuestion="What behavior should be hunted?",
    )


def _pure_batch() -> QueryDraftBatch:
    drafts: list[QueryDraft] = []
    for story_id in ("story-1", "story-2"):
        query = "SELECT * FROM events WHERE CommandLine LIKE '%powershell%'"
        drafts.append(
            QueryDraft(
                schemaVersion=1,
                customerId=CUSTOMER_ID,
                runId=RUN_ID,
                storyId=story_id,
                query=query,
                mapping=(),
                staticCheck="PASS",
                checkDetails=(),
                inventoryRevisionId=INVENTORY_ID,
                queryDigest=hashlib.sha256(query.encode("utf-8")).hexdigest(),
            )
        )
    return QueryDraftBatch(
        schemaVersion=1,
        customerId=CUSTOMER_ID,
        runId=RUN_ID,
        planRef=ArtifactRef(artifactId=uuid.uuid4(), digest="c" * 64),
        drafts=tuple(drafts),
    )


def _intake(
    *,
    queries_run: Sequence[str] = ("story-1", "story-2"),
    start: datetime = PLANNED_START,
    end: datetime = PLANNED_END,
    coverage: bool = True,
    hits: Sequence[Mapping[str, Any]] = (),
    typed_outcomes: Sequence[str] = (),
    data: Sequence[str] = ("windows_sysmon",),
    exclusions: Sequence[str] = (),
    notes: str | None = None,
) -> HuntOutcomeIntake:
    return HuntOutcomeIntake.model_validate(
        {
            "hypothesisRef": {
                "artifactId": str(PLAN_ARTIFACT_ID),
                "digest": PLAN_DIGEST,
            },
            "cardDigest": CARD_DIGEST,
            "queriesRun": list(queries_run),
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "dataActuallyQueried": list(data),
            "coverageConfirmed": coverage,
            "hits": [dict(item) for item in hits],
            "exclusions": list(exclusions),
            "notes": notes,
            "typedOutcomes": list(typed_outcomes),
        }
    )


def _compute(
    *,
    coverage: bool = True,
    all_stories: bool = True,
    window_mode: str = "full",
    dispositions: Sequence[str] = (),
    untriaged: bool = False,
) -> Any:
    starts = {
        "full": PLANNED_START,
        "short": PLANNED_START + timedelta(days=2),
        "long_ok": RETENTION_BOUND,
        "before_retention": RETENTION_BOUND - timedelta(days=1),
    }
    ends = {
        "full": PLANNED_END,
        "short": PLANNED_END,
        "long_ok": PLANNED_END,
        "before_retention": PLANNED_END,
    }
    queries_run = ("story-1", "story-2") if all_stories else ("story-1",)
    return compute_verdict(
        planned_story_ids=("story-1", "story-2"),
        queries_run=queries_run,
        planned_start=PLANNED_START,
        planned_end=PLANNED_END,
        retention_bound=RETENTION_BOUND,
        window=OutcomeWindow(start=starts[window_mode], end=ends[window_mode]),
        coverage_confirmed=coverage,
        dispositions=tuple(dispositions),
        untriaged=untriaged,
    )


@pytest.mark.parametrize(
    (
        "coverage",
        "all_stories",
        "window_mode",
        "dispositions",
        "untriaged",
        "verdict",
        "escalate",
        "g5_outcome",
    ),
    [
        (True, True, "full", ("FP", "BENIGN"), False, "REFUTED", False, "PASS"),
        (True, True, "full", (), False, "REFUTED", False, "PASS"),
        (True, True, "long_ok", ("FP",), False, "REFUTED", False, "PASS"),
        (True, True, "full", ("TP",), False, "SUPPORTED", True, "ESCALATE"),
        (
            True,
            True,
            "full",
            ("TP", "UNDETERMINED"),
            False,
            "SUPPORTED",
            True,
            "ESCALATE",
        ),
        (True, True, "full", ("UNDETERMINED",), False, "INCONCLUSIVE", True, "ESCALATE"),
        (True, True, "full", ("UNDETERMINED",), True, "INCONCLUSIVE", True, "ESCALATE"),
        (False, True, "full", ("FP",), False, "INCONCLUSIVE", False, "INCONCLUSIVE"),
        (False, True, "full", (), False, "INCONCLUSIVE", False, "INCONCLUSIVE"),
        (True, False, "full", ("FP",), False, "INCONCLUSIVE", False, "INCONCLUSIVE"),
        (True, True, "short", ("FP",), False, "INCONCLUSIVE", False, "INCONCLUSIVE"),
        (
            True,
            True,
            "before_retention",
            ("FP",),
            False,
            "INCONCLUSIVE",
            False,
            "INCONCLUSIVE",
        ),
        (False, False, "short", ("UNDETERMINED",), False, "INCONCLUSIVE", True, "ESCALATE"),
        (False, True, "short", ("TP",), False, "SUPPORTED", True, "ESCALATE"),
        (False, False, "short", ("TP", "UNDETERMINED"), False, "SUPPORTED", True, "ESCALATE"),
    ],
)
def test_verdict_coverage_matrix(
    coverage: bool,
    all_stories: bool,
    window_mode: str,
    dispositions: tuple[str, ...],
    untriaged: bool,
    verdict: str,
    escalate: bool,
    g5_outcome: str,
) -> None:
    computed = _compute(
        coverage=coverage,
        all_stories=all_stories,
        window_mode=window_mode,
        dispositions=dispositions,
        untriaged=untriaged,
    )
    assert computed.verdict == verdict
    assert computed.escalate is escalate
    assert computed.g5_outcome == g5_outcome
    assert computed.validation.verdict == verdict
    assert computed.validation.escalate is escalate
    assert computed.validation.coverageConfirmed is coverage
    assert computed.validation.allStoriesExecuted is all_stories
    assert computed.validation.plannedWindowCovered is (window_mode in ("full", "long_ok"))


def test_compute_verdict_rejects_unknown_executed_story() -> None:
    with pytest.raises(ValidationError):
        compute_verdict(
            planned_story_ids=("story-1", "story-2"),
            queries_run=("story-1", "story-9"),
            planned_start=PLANNED_START,
            planned_end=PLANNED_END,
            retention_bound=RETENTION_BOUND,
            window=OutcomeWindow(start=PLANNED_START, end=PLANNED_END),
            coverage_confirmed=True,
            dispositions=(),
            untriaged=False,
        )


def test_build_outcome_untriaged_hit_is_undetermined_never_benign() -> None:
    intake = _intake(
        hits=[{"queryId": "story-1"}],
        coverage=False,
        typed_outcomes=("DETECTION_OPPORTUNITY",),
    )
    from app.modules.harness.stages.outcome import build_hunt_outcome

    outcome = build_hunt_outcome(
        intake,
        customer_id=CUSTOMER_ID,
        run_id=RUN_ID,
        plan=_pure_plan(),
        query_batch=_pure_batch(),
    )
    assert outcome.hits[0].disposition == "UNDETERMINED"
    assert outcome.hits[0].disposition != "BENIGN"
    assert outcome.verdict == "INCONCLUSIVE"
    assert outcome.escalate is True
    assert outcome.typedOutcomes[0] == "SUSPICIOUS_SECURITY_EVENT"
    assert outcome.validation.dispositionCounts.UNDETERMINED == 1
    assert outcome.validation.dispositionCounts.BENIGN == 0
    assert outcome.validation.reasonCodes[0] == "UNTRIAGED_HIT"
    assert outcome.notesDigest is None


def test_tp_always_escalates_and_puts_suspicious_security_event_first() -> None:
    from app.modules.harness.stages.outcome import build_hunt_outcome

    intake = _intake(
        coverage=False,
        queries_run=("story-1",),
        hits=[
            {"queryId": "story-1", "disposition": "TP", "note": "  confirmed  "},
            {"queryId": "story-1", "disposition": "BENIGN"},
        ],
        typed_outcomes=("HUNT_OPPORTUNITY", "VISIBILITY_GAP"),
    )
    outcome = build_hunt_outcome(
        intake,
        customer_id=CUSTOMER_ID,
        run_id=RUN_ID,
        plan=_pure_plan(),
        query_batch=_pure_batch(),
    )
    assert outcome.verdict == "SUPPORTED"
    assert outcome.escalate is True
    assert outcome.typedOutcomes == (
        "SUSPICIOUS_SECURITY_EVENT",
        "VISIBILITY_GAP",
        "HUNT_OPPORTUNITY",
    )
    assert outcome.validation.reasonCodes[0] == "TRUE_POSITIVE"
    assert outcome.hits[0].noteDigest == hashlib.sha256(b"confirmed").hexdigest()
    artifact, run = _outcome_artifact(outcome)
    gate = evaluate_g5(
        run,
        artifact,
        plan=_pure_plan(),
        query_batch=_pure_batch(),
        accepted_card_digests=(CARD_DIGEST,),
    )
    assert gate.outcome == "ESCALATE"
    assert gate.reason_code == "TRUE_POSITIVE"
    assert gate.details["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"


def test_typed_outcomes_mvp_four_accepts_only_the_four_and_rejects_the_rest() -> None:
    for valid in (
        "VISIBILITY_GAP",
        "DETECTION_OPPORTUNITY",
        "SUSPICIOUS_SECURITY_EVENT",
        "HUNT_OPPORTUNITY",
    ):
        intake = _intake(typed_outcomes=(valid,))
        assert valid in intake.typedOutcomes
    for invalid in (
        "SECURITY_CONTROL_ISSUE",
        "THREAT_INTELLIGENCE_OBSERVABLE",
        "SIXTH_CATEGORY",
    ):
        with pytest.raises(PydanticValidationError):
            _intake(typed_outcomes=(invalid,))
    assert canonical_typed_outcomes(
        ("DETECTION_OPPORTUNITY", "VISIBILITY_GAP"), escalate=False
    ) == ("VISIBILITY_GAP", "DETECTION_OPPORTUNITY")
    assert canonical_typed_outcomes((), escalate=True) == (
        "SUSPICIOUS_SECURITY_EVENT",
    )


def test_outcome_contract_nests_validation_and_binds_refs() -> None:
    from app.modules.harness.stages.outcome import build_hunt_outcome

    outcome = build_hunt_outcome(
        _intake(notes="  human  notes  "),
        customer_id=CUSTOMER_ID,
        run_id=RUN_ID,
        plan=_pure_plan(),
        query_batch=_pure_batch(),
    )
    body = outcome.model_dump(mode="json")
    assert body["schemaVersion"] == 1
    assert body["customerId"] == str(CUSTOMER_ID)
    assert body["runId"] == str(RUN_ID)
    assert body["hypothesisRef"]["artifactId"] == str(PLAN_ARTIFACT_ID)
    assert body["cardDigest"] == CARD_DIGEST
    assert body["queriesRun"] == ["story-1", "story-2"]
    assert datetime.fromisoformat(body["window"]["start"]) == PLANNED_START
    assert datetime.fromisoformat(body["window"]["end"]) == PLANNED_END
    assert body["dataActuallyQueried"] == ["windows_sysmon"]
    assert body["validation"]["schemaVersion"] == 1
    assert body["validation"]["computedBy"] == "CODE"
    assert body["notesDigest"] == hashlib.sha256(b"human notes").hexdigest()
    assert "notes" not in body
    assert normalize_note_digest("   ") is None
    parsed = HuntOutcome.model_validate(body)
    assert parsed.verdict == "REFUTED"
    assert digest_body(body) == digest_body(parsed)


def test_g5_rejects_tampered_verdict_or_escalation() -> None:
    from app.modules.harness.stages.outcome import build_hunt_outcome

    outcome = build_hunt_outcome(
        _intake(coverage=False, hits=[{"queryId": "story-1", "disposition": "FP"}]),
        customer_id=CUSTOMER_ID,
        run_id=RUN_ID,
        plan=_pure_plan(),
        query_batch=_pure_batch(),
    )
    assert outcome.verdict == "INCONCLUSIVE"
    tampered_body = outcome.model_dump(mode="json")
    tampered_body["verdict"] = "REFUTED"
    artifact, run = _artifact_from_body(tampered_body)
    with pytest.raises(StageArtifactInvalid):
        evaluate_g5(
            run,
            artifact,
            plan=_pure_plan(),
            query_batch=_pure_batch(),
            accepted_card_digests=(CARD_DIGEST,),
        )

    tp = build_hunt_outcome(
        _intake(hits=[{"queryId": "story-1", "disposition": "TP"}]),
        customer_id=CUSTOMER_ID,
        run_id=RUN_ID,
        plan=_pure_plan(),
        query_batch=_pure_batch(),
    )
    no_escalation = tp.model_dump(mode="json")
    no_escalation["escalate"] = False
    artifact, run = _artifact_from_body(no_escalation)
    with pytest.raises(StageArtifactInvalid):
        evaluate_g5(
            run,
            artifact,
            plan=_pure_plan(),
            query_batch=_pure_batch(),
            accepted_card_digests=(CARD_DIGEST,),
        )

    mismatch_body = outcome.model_dump(mode="json")
    mismatch_body["cardDigest"] = "f" * 64
    artifact, run = _artifact_from_body(mismatch_body)
    with pytest.raises(StageArtifactInvalid):
        evaluate_g5(
            run,
            artifact,
            plan=_pure_plan(),
            query_batch=_pure_batch(),
            accepted_card_digests=(CARD_DIGEST,),
        )


def test_outcome_rejects_hit_for_unexecuted_query_and_unknown_story() -> None:
    from app.modules.harness.stages.outcome import build_hunt_outcome

    with pytest.raises(ValidationError):
        build_hunt_outcome(
            _intake(
                queries_run=("story-1",),
                hits=[{"queryId": "story-2", "disposition": "FP"}],
            ),
            customer_id=CUSTOMER_ID,
            run_id=RUN_ID,
            plan=_pure_plan(),
            query_batch=_pure_batch(),
        )
    with pytest.raises(ValidationError):
        build_hunt_outcome(
            _intake(queries_run=("story-1", "story-9")),
            customer_id=CUSTOMER_ID,
            run_id=RUN_ID,
            plan=_pure_plan(),
            query_batch=_pure_batch(),
        )


def test_outcome_modules_have_no_network_or_siem_imports() -> None:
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
        harness_dir / "stages" / "outcome.py",
        harness_dir / "gates.py",
        harness_dir / "human_gates.py",
        harness_dir / "contracts.py",
        app_dir / "interfaces" / "analyst_api" / "harness_routes.py",
    )
    for path in targets:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_imports, path.name
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in forbidden_imports, path.name
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                owner = node.func.value
                assert not (
                    isinstance(owner, ast.Name)
                    and owner.id in ("requests", "httpx", "urllib")
                ), path.name
        lowered = source.lower()
        assert "requests.post" not in lowered and "requests.get" not in lowered
        assert "siem.execute" not in lowered

    from app.modules.harness.stages.outcome import build_hunt_outcome

    with socket_guard():
        outcome = build_hunt_outcome(
            _intake(),
            customer_id=CUSTOMER_ID,
            run_id=RUN_ID,
            plan=_pure_plan(),
            query_batch=_pure_batch(),
        )
        artifact, run = _outcome_artifact(outcome)
        gate = evaluate_g5(
            run,
            artifact,
            plan=_pure_plan(),
            query_batch=_pure_batch(),
            accepted_card_digests=(CARD_DIGEST,),
        )
        assert gate.outcome == "PASS"


def test_h2_pure_helpers_and_request_contract() -> None:
    accept = h2_transition("ACCEPT")
    assert (accept.status, accept.current_stage) == ("RUNNING", "S7")
    reject = h2_transition("REJECT")
    assert (reject.status, reject.current_stage) == ("RUNNING", "S6")
    changes = h2_transition("REQUEST_CHANGES")
    assert (changes.status, changes.current_stage) == ("RUNNING", "S6")
    details = h2_gate_details(
        artifact_id=OUTCOME_ARTIFACT_ID,
        artifact_digest="a" * 64,
        expected_revision_id=uuid.uuid4(),
        decision="ACCEPT",
        round_number=1,
        verdict="REFUTED",
        escalate=False,
        note="  accepted outcome  ",
    )
    assert details["expectedArtifactDigest"] == "a" * 64
    assert details["noteDigest"] == hashlib.sha256(b"accepted outcome").hexdigest()
    assert details["verdict"] == "REFUTED"
    assert "vault://" not in json.dumps(details)
    request = H2DecisionRequest.model_validate(
        {
            "artifactId": str(OUTCOME_ARTIFACT_ID),
            "expectedArtifactDigest": "a" * 64,
            "decision": "ACCEPT",
        }
    )
    assert request.decision == "ACCEPT"
    with pytest.raises(PydanticValidationError):
        H2DecisionRequest.model_validate(
            {
                "artifactId": str(OUTCOME_ARTIFACT_ID),
                "decision": "ACCEPT",
            }
        )
    with pytest.raises(PydanticValidationError):
        H2DecisionRequest.model_validate(
            {
                "artifactId": str(OUTCOME_ARTIFACT_ID),
                "expectedArtifactDigest": "a" * 64,
                "decision": "APPROVE",
            }
        )


def _outcome_artifact(outcome: HuntOutcome) -> tuple[dict[str, Any], dict[str, Any]]:
    return _artifact_from_body(
        outcome.model_dump(mode="json"),
        artifact_id=OUTCOME_ARTIFACT_ID,
        digest=digest_body(outcome),
    )


def _artifact_from_body(
    body: Mapping[str, Any],
    *,
    artifact_id: uuid.UUID = OUTCOME_ARTIFACT_ID,
    digest: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    artifact = {
        "id": artifact_id,
        "customer_id": CUSTOMER_ID,
        "run_id": RUN_ID,
        "artifact_type": "HUNT_OUTCOME",
        "stage": "S6",
        "body": dict(body),
        "digest": digest or digest_body(body),
    }
    run = {"id": RUN_ID, "customer_id": CUSTOMER_ID}
    return artifact, run


# ---------------------------------------------------------------------------
# DB tests (cyberjab_test @ 0045)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def outcome_migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    if _version(migrator) != HEAD_REVISION:
        _alembic_upgrade()
    assert _version(migrator) == HEAD_REVISION
    yield migrator
    migrator.dispose()


@pytest.fixture
def seeded(outcome_migrator: Engine) -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _reset(outcome_migrator)
    _seed(outcome_migrator)
    try:
        yield outcome_migrator, runtime
    finally:
        _reset(outcome_migrator)
        runtime.dispose()


def _accept_existing_run(
    client: TestClient,
    migrator: Engine,
    run: Mapping[str, Any],
    *,
    analyst: Mapping[str, str],
    reviewer: Mapping[str, str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    timeline = _timeline(client, analyst, run["id"])
    cards = [
        artifact
        for artifact in timeline["artifacts"]
        if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        and artifact["status"] == "PROPOSED"
    ]
    hypotheses = {str(row["id"]): row for row in _hypotheses(migrator)}
    last: dict[str, Any] = {}
    for card in cards:
        card_id = card["body"]["card"]["id"]
        hypothesis = hypotheses[str(card_id)]
        response = _h1(
            client,
            reviewer,
            run["id"],
            card,
            card_id,
            hypothesis["revision_id"],
            "ACCEPT",
        )
        assert response.status_code == 200, response.text
        last = response.json()
    assert last["run"]["status"] == "RUNNING"
    assert last["run"]["currentStage"] == "S6"
    timeline = _timeline(client, analyst, run["id"])
    accepted = [
        artifact
        for artifact in timeline["artifacts"]
        if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        and artifact["status"] == "ACCEPTED"
    ]
    plan = next(
        artifact
        for artifact in timeline["artifacts"]
        if artifact["artifactType"] == "HUNT_PLAN"
    )
    queries = next(
        artifact
        for artifact in timeline["artifacts"]
        if artifact["artifactType"] == "QUERY_DRAFT"
    )
    return last["run"], accepted[0], plan, queries


def _accept_all_cards(
    client: TestClient,
    migrator: Engine,
    *,
    analyst: Mapping[str, str],
    reviewer: Mapping[str, str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    run, _s4_body = _to_h1(client, analyst)
    return _accept_existing_run(
        client, migrator, run, analyst=analyst, reviewer=reviewer
    )


def _outcome_payload(
    card: Mapping[str, Any],
    plan: Mapping[str, Any],
    *,
    story_ids: Sequence[str] | None = None,
    start: str | None = None,
    end: str | None = None,
    coverage: bool = True,
    hits: Sequence[Mapping[str, Any]] = (),
    typed_outcomes: Sequence[str] = (),
    notes: str | None = None,
    data: Sequence[str] = ("windows_sysmon",),
    exclusions: Sequence[str] = (),
    card_digest: str | None = None,
) -> dict[str, Any]:
    plan_body = plan["body"]
    planned_ids = [story["id"] for story in plan_body["stories"]]
    window = plan_body["window"]
    return {
        "hypothesisRef": plan_body["hypothesisRef"],
        "cardDigest": card_digest or card["digest"],
        "queriesRun": list(story_ids if story_ids is not None else planned_ids),
        "window": {
            "start": start or window["start"],
            "end": end or window["end"],
        },
        "dataActuallyQueried": list(data),
        "coverageConfirmed": coverage,
        "hits": [dict(item) for item in hits],
        "exclusions": list(exclusions),
        "notes": notes,
        "typedOutcomes": list(typed_outcomes),
    }


def _post_outcome(
    client: TestClient,
    headers: Mapping[str, str],
    run_id: str,
    body: Mapping[str, Any],
    *,
    customer: uuid.UUID = CUSTOMER_A,
) -> Any:
    return client.post(
        f"{_runs_url(customer)}/{run_id}/outcome",
        headers=dict(headers),
        json=dict(body),
    )


def _h2(
    client: TestClient,
    headers: Mapping[str, str],
    run_id: str,
    artifact: Mapping[str, Any],
    decision: str,
    *,
    note: str | None = None,
    customer: uuid.UUID = CUSTOMER_A,
) -> Any:
    body: dict[str, Any] = {
        "artifactId": str(artifact["id"]),
        "expectedArtifactDigest": str(artifact["digest"]),
        "decision": decision,
    }
    if note is not None:
        body["note"] = note
    return client.post(
        f"{_runs_url(customer)}/{run_id}/h2/decisions",
        headers=dict(headers),
        json=body,
    )


@db
def test_db_outcome_refuted_h2_accept_full_flow_and_hypothesis_untouched(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, card, plan, _queries = _accept_all_cards(
            client, migrator, analyst=analyst, reviewer=reviewer
        )
        before_hypotheses = _hypotheses(migrator)
        body = _outcome_payload(
            card,
            plan,
            hits=[
                {"queryId": "story-1", "disposition": "FP", "note": "  benign scanner "},
                {"queryId": "story-2", "disposition": "BENIGN"},
            ],
            typed_outcomes=["DETECTION_OPPORTUNITY"],
            notes="  manual hunt notes  ",
            exclusions=["scheduled backup"],
        )
        response = _post_outcome(client, analyst, run["id"], body)
        assert response.status_code == 200, response.text
        recorded = response.json()
        outcome = recorded["outcome"]
        assert outcome["verdict"] == "REFUTED"
        assert outcome["escalate"] is False
        assert outcome["typedOutcomes"] == ["DETECTION_OPPORTUNITY"]
        assert outcome["queriesRun"] == ["story-1", "story-2"]
        assert outcome["coverageConfirmed"] is True
        assert outcome["dataActuallyQueried"] == ["windows_sysmon"]
        assert outcome["exclusions"] == ["scheduled backup"]
        assert outcome["notesDigest"] == hashlib.sha256(b"manual hunt notes").hexdigest()
        assert outcome["validation"]["verdict"] == "REFUTED"
        assert outcome["validation"]["plannedWindowCovered"] is True
        assert outcome["validation"]["allStoriesExecuted"] is True
        assert outcome["validation"]["dispositionCounts"] == {
            "TP": 0,
            "FP": 1,
            "BENIGN": 1,
            "UNDETERMINED": 0,
        }
        assert outcome["hits"][0]["noteDigest"] == hashlib.sha256(
            b"benign scanner"
        ).hexdigest()
        assert "manual hunt notes" not in response.text
        assert "benign scanner" not in response.text
        assert "vault://" not in response.text
        assert recorded["gateResult"]["gate"] == "G5"
        assert recorded["gateResult"]["outcome"] == "PASS"
        assert recorded["gateResult"]["reasonCode"] == "COVERAGE_CONFIRMED"
        assert recorded["artifact"]["artifactType"] == "HUNT_OUTCOME"
        assert recorded["artifact"]["stage"] == "S6"
        assert recorded["artifact"]["status"] == "PROPOSED"
        assert recorded["artifact"]["digest"] == digest_body(outcome)
        assert parse_hunt_outcome(recorded["artifact"]).verdict == "REFUTED"
        assert (recorded["run"]["status"], recorded["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H2",
        )
        artifact = recorded["artifact"]

        after_outcome = _hypotheses(migrator)
        assert [(r["id"], r["status"], r["revision_id"]) for r in after_outcome] == [
            (r["id"], r["status"], r["revision_id"]) for r in before_hypotheses
        ]
        assert all(row["status"] == "ACCEPTED" for row in after_outcome)

        timeline = _timeline(client, analyst, run["id"])
        assert [
            a["artifactType"]
            for a in timeline["artifacts"]
            if a["artifactType"] == "HUNT_OUTCOME"
        ] == ["HUNT_OUTCOME"]
        gate_pairs = [(g["gate"], g["outcome"]) for g in timeline["gateResults"]]
        assert gate_pairs[-1] == ("G5", "PASS")
        assert any(
            event["eventType"] == "ARTIFACT_APPENDED"
            and event["payload"]["artifactType"] == "HUNT_OUTCOME"
            for event in timeline["events"]
        )
        assert any(
            event["eventType"] == "GATE_RESULT"
            and event["payload"]["gate"] == "G5"
            and event["payload"]["outcome"] == "PASS"
            for event in timeline["events"]
        )
        assert any(
            row["action"] == "HARNESS_GATE_RESULT"
            and row["payload"]["gate"] == "G5"
            for row in _audits(migrator, run_id=run["id"])
        )

        accepted = _h2(client, reviewer, run["id"], artifact, "ACCEPT", note=" ok ")
        assert accepted.status_code == 200, accepted.text
        decision = accepted.json()
        assert decision["decision"] == "ACCEPT"
        assert decision["verdict"] == "REFUTED"
        assert decision["escalate"] is False
        assert decision["artifactId"] == artifact["id"]
        assert decision["artifactDigest"] == artifact["digest"]
        assert decision["gateResult"]["gate"] == "H2"
        assert decision["gateResult"]["outcome"] == "ACCEPT"
        assert decision["gateResult"]["decidedBy"] == str(REVIEWER_A)
        assert (decision["run"]["status"], decision["run"]["currentStage"]) == (
            "RUNNING",
            "S7",
        )
        timeline = _timeline(client, analyst, run["id"])
        stored_artifact = next(
            a for a in timeline["artifacts"] if a["id"] == artifact["id"]
        )
        assert stored_artifact["status"] == "ACCEPTED"
        h2_rows = [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H2"]
        assert len(h2_rows) == 1
        assert h2_rows[0]["outcome"] == "ACCEPT"
        assert h2_rows[0]["decided_by"] == REVIEWER_A
        assert h2_rows[0]["details"]["expectedArtifactDigest"] == artifact["digest"]
        assert h2_rows[0]["details"]["verdict"] == "REFUTED"
        assert any(
            event["eventType"] == "HUMAN_DECISION"
            and event["payload"]["decision"] == "ACCEPT"
            for event in timeline["events"]
        )
        assert any(
            row["action"] == "HARNESS_GATE_RESULT"
            and row["payload"]["gate"] == "H2"
            for row in _audits(migrator, run_id=run["id"])
        )

        repeat = _h2(client, reviewer, run["id"], artifact, "ACCEPT")
        assert repeat.status_code == 409, repeat.text
        assert len([g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H2"]) == 1

        final_hypotheses = _hypotheses(migrator)
        assert [(r["id"], r["status"], r["revision_id"]) for r in final_hypotheses] == [
            (r["id"], r["status"], r["revision_id"]) for r in before_hypotheses
        ]


@db
def test_db_outcome_tp_escalates_and_untriaged_hit_is_undetermined_after_reject(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, card, plan, _queries = _accept_all_cards(
            client, migrator, analyst=analyst, reviewer=reviewer
        )
        before = _hypotheses(migrator)
        tp_body = _outcome_payload(
            card,
            plan,
            hits=[{"queryId": "story-1", "disposition": "TP"}],
            typed_outcomes=["HUNT_OPPORTUNITY"],
        )
        tp_response = _post_outcome(client, analyst, run["id"], tp_body)
        assert tp_response.status_code == 200, tp_response.text
        tp = tp_response.json()
        assert tp["outcome"]["verdict"] == "SUPPORTED"
        assert tp["outcome"]["escalate"] is True
        assert tp["outcome"]["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"
        assert tp["outcome"]["typedOutcomes"] == [
            "SUSPICIOUS_SECURITY_EVENT",
            "HUNT_OPPORTUNITY",
        ]
        assert tp["gateResult"]["outcome"] == "ESCALATE"
        assert tp["gateResult"]["reasonCode"] == "TRUE_POSITIVE"
        assert tp["gateResult"]["details"]["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"
        assert tp["gateResult"]["details"]["escalate"] is True
        first_artifact = tp["artifact"]

        rejected = _h2(client, reviewer, run["id"], first_artifact, "REJECT", note="redo")
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["decision"] == "REJECT"
        assert rejected.json()["run"]["status"] == "RUNNING"
        assert rejected.json()["run"]["currentStage"] == "S6"
        old_artifact = next(
            a
            for a in _timeline(client, analyst, run["id"])["artifacts"]
            if a["id"] == first_artifact["id"]
        )
        assert old_artifact["status"] == "REJECTED"

        untriaged_body = _outcome_payload(
            card,
            plan,
            coverage=False,
            hits=[{"queryId": "story-1"}],
        )
        untriaged_response = _post_outcome(client, analyst, run["id"], untriaged_body)
        assert untriaged_response.status_code == 200, untriaged_response.text
        second = untriaged_response.json()
        assert second["outcome"]["verdict"] == "INCONCLUSIVE"
        assert second["outcome"]["escalate"] is True
        assert second["outcome"]["hits"][0]["disposition"] == "UNDETERMINED"
        assert second["outcome"]["hits"][0]["disposition"] != "BENIGN"
        assert second["outcome"]["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"
        assert second["outcome"]["validation"]["reasonCodes"] == ["UNTRIAGED_HIT"]
        assert second["gateResult"]["outcome"] == "ESCALATE"
        assert second["gateResult"]["reasonCode"] == "UNTRIAGED_HIT"
        assert second["artifact"]["parentArtifactId"] == first_artifact["id"]
        assert (second["run"]["status"], second["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H2",
        )
        assert _hypotheses(migrator) == before


@db
def test_db_outcome_inconclusive_never_refutes_and_revisions_keep_hypothesis(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, card, plan, _queries = _accept_all_cards(
            client, migrator, analyst=analyst, reviewer=reviewer
        )
        before = _hypotheses(migrator)
        plan_window = plan["body"]["window"]
        plan_start = datetime.fromisoformat(plan_window["start"])
        short_start = (plan_start + timedelta(days=2)).isoformat()
        short_body = _outcome_payload(
            card,
            plan,
            start=short_start,
            hits=[{"queryId": "story-1", "disposition": "FP"}],
        )
        short = _post_outcome(client, analyst, run["id"], short_body)
        assert short.status_code == 200, short.text
        short_json = short.json()
        assert short_json["outcome"]["verdict"] == "INCONCLUSIVE"
        assert short_json["outcome"]["escalate"] is False
        assert short_json["outcome"]["validation"]["plannedWindowCovered"] is False
        assert short_json["gateResult"]["outcome"] == "INCONCLUSIVE"
        assert short_json["gateResult"]["reasonCode"] == "WINDOW_SHORTENED"

        changes = _h2(client, reviewer, run["id"], short_json["artifact"], "REQUEST_CHANGES")
        assert changes.status_code == 200, changes.text
        assert changes.json()["run"]["currentStage"] == "S6"
        superseded = next(
            a
            for a in _timeline(client, analyst, run["id"])["artifacts"]
            if a["id"] == short_json["artifact"]["id"]
        )
        assert superseded["status"] == "SUPERSEDED"

        uncovered_body = _outcome_payload(
            card, plan, coverage=False, hits=[{"queryId": "story-1", "disposition": "FP"}]
        )
        uncovered = _post_outcome(client, analyst, run["id"], uncovered_body)
        assert uncovered.status_code == 200, uncovered.text
        uncovered_json = uncovered.json()
        assert uncovered_json["outcome"]["verdict"] == "INCONCLUSIVE"
        assert uncovered_json["artifact"]["parentArtifactId"] == short_json["artifact"]["id"]
        assert uncovered_json["gateResult"]["outcome"] == "INCONCLUSIVE"
        assert uncovered_json["gateResult"]["reasonCode"] == "COVERAGE_UNCONFIRMED"

        rejected = _h2(client, reviewer, run["id"], uncovered_json["artifact"], "REJECT")
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["run"]["currentStage"] == "S6"

        refuted_body = _outcome_payload(card, plan, hits=[])
        refuted = _post_outcome(client, analyst, run["id"], refuted_body)
        assert refuted.status_code == 200, refuted.text
        refuted_json = refuted.json()
        assert refuted_json["outcome"]["verdict"] == "REFUTED"
        assert refuted_json["outcome"]["escalate"] is False
        assert refuted_json["artifact"]["parentArtifactId"] == uncovered_json["artifact"]["id"]
        assert refuted_json["gateResult"]["outcome"] == "PASS"

        accepted = _h2(client, reviewer, run["id"], refuted_json["artifact"], "ACCEPT")
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["run"]["currentStage"] == "S7"
        assert _hypotheses(migrator) == before
        assert all(row["status"] == "ACCEPTED" for row in _hypotheses(migrator))


@db
def test_db_h2_self_review_403_audited_and_repeat_409(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        author_reviewer = _headers(SELF_A)
        reviewer = _headers(REVIEWER_A)
        run, card, plan, _queries = _accept_all_cards(
            client, migrator, analyst=author_reviewer, reviewer=reviewer
        )
        response = _post_outcome(
            client,
            author_reviewer,
            run["id"],
            _outcome_payload(card, plan, hits=[]),
        )
        assert response.status_code == 200, response.text
        artifact = response.json()["artifact"]
        assert artifact["createdBy"] == str(SELF_A)

        denied = _h2(client, author_reviewer, run["id"], artifact, "ACCEPT")
        assert denied.status_code == 403, denied.text
        denial_audits = _audits(
            migrator, run_id=run["id"], action="HARNESS_SELF_REVIEW_DENIED"
        )
        assert len(denial_audits) == 1
        assert denial_audits[0]["actor_id"] == SELF_A
        assert denial_audits[0]["payload"]["reason"] == "SELF_REVIEW"
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H2"] == []
        still_waiting = _timeline(client, reviewer, run["id"])
        assert (still_waiting["run"]["status"], still_waiting["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H2",
        )

        accepted = _h2(client, reviewer, run["id"], artifact, "ACCEPT")
        assert accepted.status_code == 200, accepted.text
        repeat = _h2(client, reviewer, run["id"], artifact, "ACCEPT")
        assert repeat.status_code == 409, repeat.text
        assert len([g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H2"]) == 1


@db
def test_db_outcome_authorization_binding_and_stage_checks(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        other_analyst = _headers(ANALYST_B)
        run_at_h1, _s4 = _to_h1(client, analyst)
        timeline = _timeline(client, analyst, run_at_h1["id"])
        card = next(
            a
            for a in timeline["artifacts"]
            if a["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        plan = next(
            a for a in timeline["artifacts"] if a["artifactType"] == "HUNT_PLAN"
        )
        early_body = _outcome_payload(card, plan, hits=[])
        early = _post_outcome(client, analyst, run_at_h1["id"], early_body)
        assert early.status_code == 409, early.text
        assert [
            a
            for a in _timeline(client, analyst, run_at_h1["id"])["artifacts"]
            if a["artifactType"] == "HUNT_OUTCOME"
        ] == []

        run, card, plan, _queries = _accept_existing_run(
            client,
            migrator,
            run_at_h1,
            analyst=analyst,
            reviewer=reviewer,
        )
        valid = _outcome_payload(card, plan, hits=[])

        wrong_role = _post_outcome(client, reviewer, run["id"], valid)
        assert wrong_role.status_code == 403, wrong_role.text
        assert any(
            row["action"] == "HARNESS_ACCESS_DENIED"
            and row["payload"]["reason"] == "ROLE_DENIED"
            for row in _audits(migrator, run_id=run["id"])
        )

        foreign = _post_outcome(client, other_analyst, run["id"], valid)
        assert foreign.status_code == 404, foreign.text
        with migrator.connect() as connection:
            foreign_denials = list(
                connection.execute(
                    text(
                        "SELECT actor_id, action, attempted_customer_id, payload "
                        "FROM governance.audit_events "
                        "WHERE action = 'HARNESS_ACCESS_DENIED' "
                        "AND attempted_customer_id = :customer"
                    ),
                    {"customer": CUSTOMER_A},
                ).mappings()
            )
        assert any(row["actor_id"] == ANALYST_B for row in foreign_denials)

        bad_card = _outcome_payload(card, plan, hits=[], card_digest="f" * 64)
        bad_card_response = _post_outcome(client, analyst, run["id"], bad_card)
        assert bad_card_response.status_code == 409, bad_card_response.text

        unknown_story = _outcome_payload(
            card, plan, story_ids=["story-1", "story-9"], hits=[]
        )
        unknown_story_response = _post_outcome(client, analyst, run["id"], unknown_story)
        assert unknown_story_response.status_code == 422, unknown_story_response.text

        unexecuted_hit = _outcome_payload(
            card,
            plan,
            story_ids=["story-1"],
            hits=[{"queryId": "story-2", "disposition": "FP"}],
        )
        unexecuted_response = _post_outcome(client, analyst, run["id"], unexecuted_hit)
        assert unexecuted_response.status_code == 422, unexecuted_response.text

        sixth = _outcome_payload(card, plan, typed_outcomes=["SIXTH_CATEGORY"], hits=[])
        sixth_response = _post_outcome(client, analyst, run["id"], sixth)
        assert sixth_response.status_code == 422, sixth_response.text

        still_clean = _timeline(client, analyst, run["id"])
        assert [
            a for a in still_clean["artifacts"] if a["artifactType"] == "HUNT_OUTCOME"
        ] == []
        assert (still_clean["run"]["status"], still_clean["run"]["currentStage"]) == (
            "RUNNING",
            "S6",
        )

        ok = _post_outcome(client, analyst, run["id"], valid)
        assert ok.status_code == 200, ok.text
        assert ok.json()["outcome"]["verdict"] == "REFUTED"

        # H2 is per-artifact and digest-bound: wrong digest/artifact and wrong stage.
        artifact = ok.json()["artifact"]
        wrong_digest = client.post(
            f"{_runs_url(CUSTOMER_A)}/{run['id']}/h2/decisions",
            headers=reviewer,
            json={
                "artifactId": artifact["id"],
                "expectedArtifactDigest": "0" * 64,
                "decision": "ACCEPT",
            },
        )
        assert wrong_digest.status_code == 409, wrong_digest.text
        after = _h2(client, analyst, run["id"], artifact, "ACCEPT")
        assert after.status_code == 403, after.text
