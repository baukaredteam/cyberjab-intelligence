"""M15-09: harness entry by env flag and the Copilot handoff.

The S2 source is switched by ``HARNESS_HYPOTHESIS_MULTIAGENT`` plus an explicit
``candidateRunId``: only then is the promoted M15 batch rebuilt at S2 and pushed
through the ordinary S2 -> G2 v2 -> ... -> H1 path. With the flag unset, ``0`` or
unknown, or with no ``candidateRunId``, the deterministic v2 path is byte
identical to ``main``. The source is pinned by the earliest S2 artifact event so a
rework cannot silently change it. All data is synthetic; no live provider is
contacted (pure checks run under ``socket_guard()``).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.integrations.model_port.cloud_model_adapter import InContourHypothesisModel
from app.main import create_app
from app.modules.agents.hypothesis_bridge import SqlMetadataRegistry
from app.modules.harness.contracts import (
    AdvanceArtifact,
    AdvanceRequest,
    HarnessAdvanceBlocked,
    HypothesisProposalBatch,
    seal_hypothesis_proposal,
    seal_hypothesis_proposal_v2,
)
from app.modules.harness.contracts import (
    digest_body as digest_batch,
)
from app.modules.harness.orchestrator import Orchestrator, _append_event
from app.modules.harness.run_service import fetch_artifacts, fetch_events
from app.modules.harness.stages.hypothesis import (
    build_promoted_hypothesis_batch,
    multiagent_enabled,
)
from app.modules.harness.stages.intake import (
    load_intel_brief_artifact,
    load_pinned_report,
    load_run_context_artifact,
)
from app.modules.harness.stages.intel import admiralty_from_codes
from app.modules.identity.scope import apply_identity_scope
from app.modules.multiagent.candidate_promotion import (
    PromotionContext,
    promote_candidates,
)
from tests import test_m14_s2_g2 as s2
from tests import test_m14_s4_g4_h1 as h1mod
from tests.conftest import build_settings
from tests.m8_llm_spy import socket_guard

migrator_engine = pytest.fixture(name="migrator_engine")(s2.migrator_engine.__wrapped__)

CUSTOMER_A = s2.CUSTOMER_A
REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = Path(__file__).parent / "golden" / "m15_promotion"

# Dedicated M15-09 multiagent seed rows (never reused by other suites).
MA_DEF = uuid.UUID("00000000-0000-4000-8000-00000019a010")
MA_PROFILE = uuid.UUID("00000000-0000-4000-8000-00000019a011")
MA_CAND_RUN = uuid.UUID("00000000-0000-4000-8000-00000019a001")
MA_CAND_RUN_OTHER = uuid.UUID("00000000-0000-4000-8000-00000019a002")
MA_TASK = uuid.UUID("00000000-0000-4000-8000-00000019a020")
MA_CAND = uuid.UUID("00000000-0000-4000-8000-00000019a021")
MA_PIR = uuid.UUID("00000000-0000-4000-8000-00000019a030")
MA_PIR_DIGEST = "e1" * 32
MA_CAND_DIGEST = "e2" * 32
_MA_TABLES = (
    "multiagent.hypothesis_candidates",
    "multiagent.worker_tasks",
    "multiagent.candidate_runs",
    "multiagent.agent_profiles",
    "agents.agent_definitions",
    "customers.pir_revisions",
)

# A candidate grounded verbatim in the M14 v2 report body (quoteSpans are exact
# substrings), so the deterministic promotion checkpoint promotes it as PASS.
CANDIDATE_T1059: dict[str, Any] = {
    "techniqueId": "T1059.001",
    "hypothesisClass": "FLAMES",
    "statement": (
        "WINWORD.EXE spawned powershell.exe with -enc from "
        "C:\\Users\\alice\\AppData\\Temp\\dropper.bin to validate the reported "
        "T1059.001 lineage against pinned tenant telemetry."
    ),
    "quoteSpans": [
        "WINWORD.EXE spawned powershell.exe with -enc from "
        "C:\\Users\\alice\\AppData\\Temp\\dropper.bin during T1059.001 and "
        "T1053.005 execution."
    ],
    "requiredLogSourceTypes": ["windows_sysmon"],
    "requiredFieldNames": ["Image", "CommandLine"],
    "able": {
        "behavior": "WINWORD.EXE spawned powershell.exe with -enc",
        "evidenceToLookFor": "C:\\Users\\alice\\AppData\\Temp\\dropper.bin",
    },
    "why": (
        "Observing WINWORD.EXE spawning powershell.exe with an encoded flag and "
        "writing C:\\Users\\alice\\AppData\\Temp\\dropper.bin in the pinned report "
        "gives analysts a concrete T1059.001 lineage to test against tenant "
        "telemetry and falsify with confirmed coverage."
    ),
    "discriminator": {
        "code": "PROCESS_ANCESTRY",
        "statement": (
            "A parent process spawned the child interpreter with an encoded command."
        ),
        "quoteIndexes": [0],
    },
    "legitimateContrast": (
        "Legitimate administrative automation does not produce this combination "
        "outside a documented maintenance window."
    ),
}


# --------------------------------------------------------------------------- #
# Pure checks
# --------------------------------------------------------------------------- #
def test_multiagent_enabled_is_fail_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    run = uuid.uuid4()
    monkeypatch.delenv("HARNESS_HYPOTHESIS_MULTIAGENT", raising=False)
    assert multiagent_enabled(None, run) is False
    for env in (
        {},
        {"HARNESS_HYPOTHESIS_MULTIAGENT": ""},
        {"HARNESS_HYPOTHESIS_MULTIAGENT": "0"},
        {"HARNESS_HYPOTHESIS_MULTIAGENT": "off"},
        {"HARNESS_HYPOTHESIS_MULTIAGENT": "maybe"},
        {"HARNESS_HYPOTHESIS_MULTIAGENT": False},
        {"HARNESS_HYPOTHESIS_MULTIAGENT": 0},
        {"HARNESS_HYPOTHESIS_MULTIAGENT": 2},
    ):
        assert multiagent_enabled(env, run) is False, env
    assert multiagent_enabled({"HARNESS_HYPOTHESIS_MULTIAGENT": "1"}, None) is False
    for value in ("1", "true", "on", "yes", " True ", True, 1):
        assert multiagent_enabled({"HARNESS_HYPOTHESIS_MULTIAGENT": value}, run) is True


def test_promoted_batch_matches_promote_candidates() -> None:
    from tests import test_m15_promotion as promo

    scenario = promo._load_scenario()
    context = promo._promotion_context(scenario)
    candidate = promo._candidate(scenario, "valid-t1059-sysmon")["candidate"]
    report = promo._report(scenario)
    from app.modules.harness.stages.intel import build_intel_brief

    brief = build_intel_brief(context.run_context, report)
    with socket_guard():
        batch, usages = build_promoted_hypothesis_batch(
            context.run_context,
            report,
            brief,
            candidate_run_id=context.candidate_run_id,
            candidates=[candidate],
            inventory_content=scenario["inventory"],
            ledger_rows=(),
            now=context.now,
        )
        expected = promote_candidates(context, [candidate]).batch
    assert usages == ()
    assert batch.schemaVersion == 2
    assert digest_batch(batch) == digest_batch(expected)
    assert [p.contentDigest for p in batch.proposals] == [
        p.contentDigest for p in expected.proposals
    ]


def test_m14_v1_v2_golden_unchanged() -> None:
    golden = json.loads(
        (GOLDEN_DIR / "m14_v1_v2_digest.json").read_text(encoding="utf-8")
    )
    v1 = seal_hypothesis_proposal(golden["v1Payload"])
    assert v1.contentDigest == golden["v1ContentDigest"]
    v2 = seal_hypothesis_proposal_v2(golden["v2Payload"])
    assert v2.schemaVersion == 2
    assert v2.contentDigest == golden["v2ContentDigest"]


# --------------------------------------------------------------------------- #
# Database fixtures and helpers
# --------------------------------------------------------------------------- #
def _toggle(engine: Engine, *, enable: bool) -> None:
    action = "ENABLE" if enable else "DISABLE"
    with engine.begin() as connection:
        for table in _MA_TABLES:
            if connection.execute(
                text(f"SELECT to_regclass('{table}')")
            ).scalar_one() is None:
                continue
            connection.execute(text(f"ALTER TABLE {table} {action} TRIGGER USER"))


def _cleanup(engine: Engine) -> None:
    _toggle(engine, enable=False)
    try:
        with engine.begin() as connection:
            for table in (
                "multiagent.hypothesis_candidates",
                "multiagent.worker_tasks",
                "multiagent.candidate_runs",
                "multiagent.agent_profiles",
                "agents.agent_definitions",
                "customers.pir_revisions",
            ):
                if connection.execute(
                    text(f"SELECT to_regclass('{table}')")
                ).scalar_one() is None:
                    continue
                connection.execute(
                    text(f"DELETE FROM {table} WHERE customer_id IN (:a)"),
                    {"a": CUSTOMER_A},
                )
    finally:
        _toggle(engine, enable=True)


def _seed_multiagent(
    engine: Engine,
    *,
    candidate_run_id: uuid.UUID = MA_CAND_RUN,
    report_revision_id: uuid.UUID = s2.REVISION_V2,
    report_digest: str = s2.V2_DIGEST,
    inventory_revision_id: uuid.UUID = s2.INVENTORY_FULL,
    inventory_digest: str = s2.INVENTORY_FULL_DIGEST,
    candidate_body: Mapping[str, Any] = CANDIDATE_T1059,
    with_candidate: bool = True,
) -> None:
    _toggle(engine, enable=False)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO agents.agent_definitions (revision_id, customer_id, "
                    "definition_id, version, name, role, system_prompt, skills, model, "
                    "tool_allowlist, customer_scope, guardrails, output_schema, status, "
                    "created_by) VALUES (:rev, :a, :def, 1, 'M15-09 definition', "
                    "'hypothesis_generator', 'Synthetic M15-09.', '[]'::jsonb, "
                    "'synthetic-model', ARRAY['propose_hypothesis'], :a, '{}'::jsonb, "
                    "'{}'::jsonb, 'PROPOSED', :analyst) ON CONFLICT DO NOTHING"
                ),
                {
                    "rev": MA_DEF,
                    "a": CUSTOMER_A,
                    "def": MA_DEF,
                    "analyst": s2.ANALYST_A,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO multiagent.agent_profiles (revision_id, customer_id, "
                    "profile_id, version, definition_id, definition_version, "
                    "role_specialty, provider_alias, routing_policy, memory_policy, "
                    "created_by) VALUES (:rev, :a, :profile, 1, :def, 1, 'cti_analyst', "
                    "'in_contour', '{}'::jsonb, '{}'::jsonb, :analyst) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "rev": MA_PROFILE,
                    "a": CUSTOMER_A,
                    "profile": MA_PROFILE,
                    "def": MA_DEF,
                    "analyst": s2.ANALYST_A,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO customers.pir_revisions (id, customer_id, revision_no, "
                    "content, content_digest, schema_marker, created_by) VALUES "
                    "(:id, :a, 1, '{\"priority\":[]}'::jsonb, :digest, 'synthetic-v1', "
                    ":analyst) ON CONFLICT DO NOTHING"
                ),
                {
                    "id": MA_PIR,
                    "a": CUSTOMER_A,
                    "digest": MA_PIR_DIGEST,
                    "analyst": s2.ANALYST_A,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO multiagent.candidate_runs (id, customer_id, analyst_id, "
                    "report_revision_id, report_digest, inventory_revision_id, "
                    "inventory_digest, pir_revision_id, pir_digest, yaml_snapshot_digest, "
                    "status, budget) VALUES (:run, :a, :analyst, :report, :rd, :inv, "
                    ":idig, :pir, :pdig, :yd, 'QUEUED', CAST(:budget AS jsonb)) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "run": candidate_run_id,
                    "a": CUSTOMER_A,
                    "analyst": s2.ANALYST_A,
                    "report": report_revision_id,
                    "rd": report_digest,
                    "inv": inventory_revision_id,
                    "idig": inventory_digest,
                    "pir": MA_PIR,
                    "pdig": MA_PIR_DIGEST,
                    "yd": "0" * 64,
                    "budget": json.dumps(
                        {
                            "maxTokens": 1000,
                            "maxCost": 5,
                            "maxToolCalls": 10,
                            "maxDurationSeconds": 600,
                        }
                    ),
                },
            )
            if not with_candidate:
                return
            connection.execute(
                text(
                    "INSERT INTO multiagent.worker_tasks (id, customer_id, "
                    "candidate_run_id, agent_profile_id, profile_version, role_specialty, "
                    "input_digest, status, attempts) VALUES (:id, :a, :run, :profile, 1, "
                    "'cti_analyst', :digest, 'COMPLETED', 1) ON CONFLICT DO NOTHING"
                ),
                {
                    "id": MA_TASK,
                    "a": CUSTOMER_A,
                    "run": candidate_run_id,
                    "profile": MA_PROFILE,
                    "digest": MA_CAND_DIGEST,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO multiagent.hypothesis_candidates (id, customer_id, "
                    "candidate_run_id, worker_task_id, report_revision_id, report_digest, "
                    "technique_id, hypothesis_class, content_digest, candidate_body, "
                    "validation_status) VALUES (:id, :a, :run, :task, :report, :rd, "
                    ":tech, :cls, :digest, CAST(:body AS jsonb), 'PENDING') "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": MA_CAND,
                    "a": CUSTOMER_A,
                    "run": candidate_run_id,
                    "task": MA_TASK,
                    "report": report_revision_id,
                    "rd": report_digest,
                    "tech": candidate_body["techniqueId"],
                    "cls": candidate_body["hypothesisClass"],
                    "digest": _content_digest(candidate_body),
                    "body": json.dumps(dict(candidate_body)),
                },
            )
    finally:
        _toggle(engine, enable=True)


def _content_digest(body: Mapping[str, Any]) -> str:
    canonical = json.dumps(dict(body), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@contextmanager
def _ma_seeded(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    with contextmanager(s2.v2_seeded.__wrapped__)(migrator_engine) as seeded:
        _seed_multiagent(migrator_engine)
        try:
            yield seeded
        finally:
            _cleanup(migrator_engine)


@pytest.fixture(name="ma_seeded")
def _ma_seeded_fixture(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    with _ma_seeded(migrator_engine) as seeded:
        yield seeded


@pytest.fixture(name="ma_h1_seeded")
def _ma_h1_seeded_fixture(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    with contextmanager(h1mod._m1405_seeded.__wrapped__)(migrator_engine) as seeded:
        migrator, _ = seeded
        h1mod._insert_inventory(migrator)
        h1mod._set_v2_sigma(migrator, h1mod.SIGMA_OK)
        _seed_multiagent(
            migrator,
            inventory_revision_id=h1mod.INVENTORY_REV,
            inventory_digest=h1mod.INVENTORY_DIGEST,
        )
        try:
            yield seeded
        finally:
            _cleanup(migrator)


def _identity() -> Identity:
    return s2.m11._analyst_identity()


def _advance(
    session: Session,
    *,
    identity: Identity,
    run_id: uuid.UUID,
    expected: uuid.UUID,
    key: str,
    env: Mapping[str, str] | None = None,
    model: Any | None = None,
    body: Mapping[str, Any] | None = None,
    candidate_run_id: uuid.UUID | None = None,
) -> Any:
    artifact = None
    if body is not None:
        artifact = AdvanceArtifact.model_validate(
            {"stage": "S0", "artifactType": "RUN_CONTEXT", "body": dict(body)}
        )
    return Orchestrator(session, env=env, model=model).advance(
        identity,
        customer_id=CUSTOMER_A,
        run_id=run_id,
        request=AdvanceRequest(
            expectedRevisionId=expected, idempotencyKey=key, artifact=artifact
        ),
        candidate_run_id=candidate_run_id,
    )


def _start_run(runtime: Engine) -> Any:
    return s2.m11._service_run(
        runtime,
        _identity(),
        trigger_ref={
            "reportId": str(s2.REPORT_V2),
            "reportRevisionId": str(s2.REVISION_V2),
            "reportDigest": s2.V2_DIGEST,
        },
    )


def _drive_to_s2(
    runtime: Engine,
    run: Any,
    *,
    env: Mapping[str, str] | None,
    candidate_run_id: uuid.UUID | None = None,
    key_prefix: str = "m1509",
    context_body: Mapping[str, Any] | None = None,
) -> Any:
    identity = _identity()
    body = context_body if context_body is not None else s2._v2_context_body(run)
    with Session(runtime) as session, session.begin():
        out = _advance(
            session,
            identity=identity,
            run_id=run.id,
            expected=run.revisionId,
            key=f"{key_prefix}-s0",
            env=env,
            body=body,
        )
    with Session(runtime) as session, session.begin():
        out = _advance(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key=f"{key_prefix}-s1",
            env=env,
        )
    with Session(runtime) as session, session.begin():
        out = _advance(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key=f"{key_prefix}-s2",
            env=env,
            candidate_run_id=candidate_run_id,
        )
    return out


def _s2_row(runtime: Engine, run_id: uuid.UUID) -> dict[str, Any]:
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, _identity())
        artifacts = fetch_artifacts(session, CUSTOMER_A, run_id)
    rows = [
        row for row in artifacts if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"
    ]
    return rows[-1]


def _s2_event_payload(runtime: Engine, run_id: uuid.UUID) -> dict[str, Any]:
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, _identity())
        events = fetch_events(session, CUSTOMER_A, run_id)
    for event in reversed(events):
        if (
            event.get("event_type") == "ARTIFACT_APPENDED"
            and isinstance(event.get("payload"), Mapping)
            and event["payload"].get("artifactType") == "HYPOTHESIS_PROPOSAL"
        ):
            return dict(event["payload"])
    raise AssertionError("no S2 artifact event")


_MAIN_PAYLOAD_KEYS = frozenset(
    {"artifactId", "digest", "artifactType", "stage", "advanceKey"}
)


# --------------------------------------------------------------------------- #
# Database checks
# --------------------------------------------------------------------------- #
@s2.m11.db
def test_flag_off_path_is_byte_identical(ma_seeded: tuple[Engine, Engine]) -> None:
    _, runtime = ma_seeded
    identity = _identity()
    run = _start_run(runtime)
    # candidateRunId supplied, but the flag is off: the deterministic v2 path.
    out = _drive_to_s2(
        runtime, run, env={}, candidate_run_id=uuid.uuid4(), key_prefix="m1509-off"
    )
    assert (out.gateResult.outcome, out.run.currentStage) == ("PASS", "S3")
    s2_row = _s2_row(runtime, run.id)
    body = HypothesisProposalBatch.model_validate(s2_row["body"])
    assert body.schemaVersion == 2
    assert body.proposals

    # The stored batch equals the untouched deterministic v2 builder for the
    # same pinned context (main path), and carries no multiagent marker.
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
        _row, context = load_run_context_artifact(artifacts)
        _brow, brief = load_intel_brief_artifact(artifacts)
        report = load_pinned_report(
            session, customer_id=CUSTOMER_A, run_id=run.id, context=context
        )
        inventory_content = s2._inventory()
        from app.modules.harness.hypothesis_v2 import build_hypothesis_batch_v2

        expected, _ = build_hypothesis_batch_v2(
            context,
            report,
            brief,
            inventory_content=inventory_content,
            inventory_revision_id=context.inventoryRevisionId,
            inventory_digest=context.inventoryDigest,
            ledger_rows=(),
            now=datetime.now(UTC),
            model=InContourHypothesisModel(),
            metadata_registry=SqlMetadataRegistry(session),
            admiralty_proposal=admiralty_from_codes(None),
        )
    assert digest_batch(body) == digest_batch(expected)

    payload = _s2_event_payload(runtime, run.id)
    assert set(payload) == _MAIN_PAYLOAD_KEYS
    assert "hypothesisSource" not in payload
    assert multiagent_enabled({}, uuid.uuid4()) is False


@s2.m11.db
def test_flag_on_promoted_batch_reaches_g2_v2(ma_seeded: tuple[Engine, Engine]) -> None:
    _, runtime = ma_seeded
    identity = _identity()
    run = _start_run(runtime)
    out = _drive_to_s2(
        runtime,
        run,
        env={"HARNESS_HYPOTHESIS_MULTIAGENT": "1"},
        candidate_run_id=MA_CAND_RUN,
        key_prefix="m1509-on",
    )
    assert out.gateResult.outcome == "PASS"
    assert out.gateResult.reasonCode == "HYPOTHESIS_QUALITY_OK"
    assert out.run.currentStage == "S3"
    s2_row = _s2_row(runtime, run.id)
    stored = HypothesisProposalBatch.model_validate(s2_row["body"])
    assert stored.schemaVersion == 2
    assert [p.techniqueId for p in stored.proposals] == ["T1059.001"]
    assert all(p.assessment.quality.status == "PASS" for p in stored.proposals)

    # The promoted batch is exactly what the pure M15-06 checkpoint builds from
    # the same candidates and the harness-pinned context.
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
        _row, context = load_run_context_artifact(artifacts)
        _brow, brief = load_intel_brief_artifact(artifacts)
        report = load_pinned_report(
            session, customer_id=CUSTOMER_A, run_id=run.id, context=context
        )
    promo = PromotionContext(
        run_context=context,
        candidate_run_id=MA_CAND_RUN,
        report=report,
        allowed_techniques=tuple(t.id for t in brief.techniques),
        inventory_content=s2._inventory(),
        now=datetime.now(UTC),
    )
    expected = promote_candidates(promo, [CANDIDATE_T1059]).batch
    assert digest_batch(stored) == digest_batch(expected)

    payload = _s2_event_payload(runtime, run.id)
    assert payload["hypothesisSource"] == "MULTIAGENT"
    assert payload["candidateRunId"] == str(MA_CAND_RUN)


@s2.m11.db
def test_pin_mismatch_is_fail_closed(ma_seeded: tuple[Engine, Engine]) -> None:
    migrator, runtime = ma_seeded
    # A candidate run whose report pin differs from the harness run's pin.
    _seed_multiagent(
        migrator,
        candidate_run_id=MA_CAND_RUN_OTHER,
        report_revision_id=s2.m11.REVISION_A,
        report_digest=s2.m11.DIGEST_A,
        with_candidate=False,
    )
    identity = _identity()
    run = _start_run(runtime)
    with pytest.raises(HarnessAdvanceBlocked) as exc:
        _drive_to_s2(
            runtime,
            run,
            env={"HARNESS_HYPOTHESIS_MULTIAGENT": "1"},
            candidate_run_id=MA_CAND_RUN_OTHER,
            key_prefix="m1509-pin",
        )
    assert exc.value.reason_code == "CANDIDATE_RUN_PIN_MISMATCH"
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
    assert not [
        row for row in artifacts if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"
    ]


@s2.m11.db
def test_rework_keeps_source_flag(ma_seeded: tuple[Engine, Engine]) -> None:
    _, runtime = ma_seeded
    identity = _identity()
    run = _start_run(runtime)
    # S0 -> S1 (the run is now at S2); pin the source with a marker event, as the
    # first multiagent S2 append would.
    with Session(runtime) as session, session.begin():
        out = _advance(
            session,
            identity=identity,
            run_id=run.id,
            expected=run.revisionId,
            key="m1509-rework-s0",
            env={"HARNESS_HYPOTHESIS_MULTIAGENT": "1"},
            body=s2._v2_context_body(run),
        )
    with Session(runtime) as session, session.begin():
        out = _advance(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key="m1509-rework-s1",
            env={"HARNESS_HYPOTHESIS_MULTIAGENT": "1"},
        )
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        _append_event(
            session,
            customer_id=CUSTOMER_A,
            run_id=run.id,
            stage="S2",
            event_type="ARTIFACT_APPENDED",
            payload={
                "artifactId": str(uuid.uuid4()),
                "digest": "f1" * 32,
                "artifactType": "HYPOTHESIS_PROPOSAL",
                "stage": "S2",
                "advanceKey": "m1509-prior",
                "candidateRunId": str(MA_CAND_RUN),
                "hypothesisSource": "MULTIAGENT",
            },
        )

    # A different candidateRunId on the rework is refused.
    with (
        Session(runtime) as session,
        session.begin(),
        pytest.raises(HarnessAdvanceBlocked) as exc,
    ):
        _advance(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key="m1509-rework-s2-bad",
            env={"HARNESS_HYPOTHESIS_MULTIAGENT": "1"},
            candidate_run_id=MA_CAND_RUN_OTHER,
        )
    assert exc.value.reason_code == "HYPOTHESIS_SOURCE_IMMUTABLE"

    # No argument (flag off) still rebuilds the pinned multiagent source.
    with Session(runtime) as session, session.begin():
        out = _advance(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key="m1509-rework-s2-ok",
            env={},
        )
    assert (out.gateResult.outcome, out.run.currentStage) == ("PASS", "S3")
    stored = HypothesisProposalBatch.model_validate(_s2_row(runtime, run.id)["body"])
    assert [p.techniqueId for p in stored.proposals] == ["T1059.001"]
    payload = _s2_event_payload(runtime, run.id)
    assert payload["hypothesisSource"] == "MULTIAGENT"


@s2.m11.db
def test_h1_accept_writes_no_publish_memory_products_siem(
    ma_h1_seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = ma_h1_seeded
    identity = _identity()
    run = _start_run(runtime)
    context_body = s2._v2_context_body(run)
    context_body["inventoryRevisionId"] = str(h1mod.INVENTORY_REV)
    context_body["inventoryDigest"] = h1mod.INVENTORY_DIGEST
    env = {"HARNESS_HYPOTHESIS_MULTIAGENT": "1"}

    with socket_guard():
        out = _drive_to_s2(
            runtime,
            run,
            env=env,
            candidate_run_id=MA_CAND_RUN,
            key_prefix="m1509-h1",
            context_body=context_body,
        )
        assert out.gateResult.outcome == "PASS"
        # S3 -> G3 -> S4 -> G4 -> H1 through the existing harness.
        with Session(runtime) as session, session.begin():
            s3 = _advance(
                session,
                identity=identity,
                run_id=run.id,
                expected=out.run.revisionId,
                key="m1509-h1-s3",
                env=env,
            )
        assert s3.gateResult.outcome in {"GO", "CONDITIONAL"}
        with Session(runtime) as session, session.begin():
            s4 = _advance(
                session,
                identity=identity,
                run_id=run.id,
                expected=s3.run.revisionId,
                key="m1509-h1-s4",
                env=env,
            )
        assert (s4.gateResult.outcome, s4.run.currentStage) == ("PASS", "H1")

        cards = h1mod._cards(runtime, run.id)
        assert cards
        before = _schema_row_counts(migrator)
        accepted = h1mod._decide_h1(
            migrator, runtime, run_id=run.id, card=cards[0], decision="ACCEPT"
        )
        after = _schema_row_counts(migrator)
    assert accepted.decision == "ACCEPT"
    assert accepted.hypothesisStatus == "ACCEPTED"
    assert before == after
    assert (
        _count(
            migrator,
            "SELECT count(*) FROM governance.audit_events WHERE action IN "
            "('HUNT_REPORT_PUBLISHED', 'MEMORY_ENTRY_WRITTEN', 'SIEM_EXECUTE')",
        )
        == 0
    )


def _schema_row_counts(engine: Engine) -> dict[str, int]:
    counts: dict[str, int] = {}
    with engine.connect() as connection:
        for schema in ("products", "memory"):
            tables = [
                str(row[0])
                for row in connection.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = :schema ORDER BY table_name"
                    ),
                    {"schema": schema},
                )
            ]
            for table in tables:
                counts[f"{schema}.{table}"] = int(
                    connection.execute(
                        text(f"SELECT count(*) FROM {schema}.{table}")
                    ).scalar_one()
                )
    return counts


def _count(engine: Engine, query: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(query)).scalar_one())


# --------------------------------------------------------------------------- #
# Contract / route
# --------------------------------------------------------------------------- #
def test_route_reads_candidate_run_id_without_contract_change() -> None:
    snapshot = json.loads(
        (REPO_ROOT / "contracts" / "analyst" / "openapi.json").read_text(
            encoding="utf-8"
        )
    )
    assert create_app(build_settings()).openapi() == snapshot
    advance = snapshot["paths"][
        "/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/advance"
    ]["post"]
    assert all(
        parameter["name"] != "candidateRunId"
        for parameter in advance.get("parameters", [])
    )
    assert "candidate_run_id" in Orchestrator.advance.__code__.co_varnames


@s2.m11.db
def test_route_parses_candidate_run_id(ma_seeded: tuple[Engine, Engine]) -> None:
    from fastapi.testclient import TestClient

    app = create_app(
        build_settings(
            app_env=s2.m11.AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=s2.m11.RUNTIME_URL,
        )
    )
    headers = {"X-Dev-User": s2.m11._user_email(s2.m11.ANALYST_A)}
    with TestClient(app) as client:
        bad = client.post(
            f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/runs/"
            f"{uuid.uuid4()}/advance?candidateRunId=not-a-uuid",
            headers=headers,
            json={"expectedRevisionId": str(uuid.uuid4()), "idempotencyKey": "k"},
        )
        assert bad.status_code == 422, bad.text
        good = client.post(
            f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/runs/"
            f"{uuid.uuid4()}/advance?candidateRunId={uuid.uuid4()}",
            headers=headers,
            json={"expectedRevisionId": str(uuid.uuid4()), "idempotencyKey": "k"},
        )
        assert good.status_code == 404, good.text
