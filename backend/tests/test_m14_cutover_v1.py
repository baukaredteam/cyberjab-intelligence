"""M14-07 cutover: v2 default, env kill-switch, v1 replay and rework pinning.

All identifiers, quotes, inventory records and ledger rows are synthetic.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.modules.harness.contracts import (
    H2DecisionRequest,
    H3DecisionRequest,
    HuntOutcomeIntake,
    RunContext,
    digest_body,
)
from app.modules.harness.human_gates import decide_h2, decide_h3, record_outcome
from app.modules.harness.hypothesis_v2 import hypothesis_schema_version
from app.modules.harness.run_service import fetch_artifacts
from app.modules.identity.scope import apply_identity_scope
from tests import test_m11_s0_s2 as m110
from tests import test_m14_s2_g2 as s2
from tests import test_m14_s3_g3 as s3
from tests import test_m14_s4_g4_h1 as m1405
from tests.m8_llm_spy import socket_guard

migrator_engine = pytest.fixture(name="migrator_engine")(
    s2.migrator_engine.__wrapped__
)
def _cleanup_products(engine: Engine) -> None:
    params = {"c": CUSTOMER_A}
    guarded = ("products.deliveries", "products.product_revisions")
    with engine.begin() as connection:
        for table in guarded:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM products.deliveries WHERE customer_id = :c"), params
        )
        connection.execute(
            text("DELETE FROM products.product_revisions WHERE customer_id = :c"),
            params,
        )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = NULL "
                "WHERE customer_id = :c"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM products.products WHERE customer_id = :c"), params
        )
    with engine.begin() as connection:
        for table in guarded:
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


@pytest.fixture(name="cutover_seeded")
def _cutover_seeded(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    _cleanup_products(migrator_engine)
    with contextmanager(m1405._m1405_seeded.__wrapped__)(migrator_engine) as seeded:
        try:
            yield seeded
        finally:
            _cleanup_products(migrator_engine)

CUSTOMER_A = m1405.CUSTOMER_A
INVENTORY_REV = m1405.INVENTORY_REV
INVENTORY_DIGEST = m1405.INVENTORY_DIGEST
SIGMA_OK = m1405.SIGMA_OK
ENV_V2 = {"HARNESS_HYPOTHESIS_V2": "1"}
ENV_V1 = {"HARNESS_HYPOTHESIS_V2": "0"}

# Normalized timeline SHA from the same fixed-seed S0->H1 v1 flow on f896be9:
# artifacts (type, stage, status, digest, body) + gate (gate, outcome, reasonCode).
BASELINE_F896BE9_H1_SHA = "c457f815f22e4d53be5b4b8f4335984917ca8e8c68fc34d41edbebfac0a478da"
BASELINE_F896BE9_S2_DIGEST = "c1d43b6f327e0620f5ac1767b47a202add440e29ec78b029800c53e93240c49d"
_TS_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
)
_DIGEST_RE = re.compile(r"\b[0-9a-f]{64}\b")


@contextmanager
def _fixed_uuids() -> Iterator[None]:
    counter = itertools.count(1)

    def fixed_uuid4() -> uuid.UUID:
        return uuid.UUID(int=0x9A000000000040008000000000000000 + next(counter))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(uuid, "uuid4", fixed_uuid4)
        yield


def _norm_sha(artifacts: list[dict[str, Any]], gates: list[dict[str, Any]]) -> str:
    """Canonical SHA over v1 artifact payloads and gate triples; clock stamps masked."""
    payload = {
        "artifacts": [
            {
                "artifactType": row["artifact_type"],
                "stage": row["stage"],
                "status": row["status"],
                "body": _DIGEST_RE.sub(
                    "<DIGEST>",
                    _TS_RE.sub("<TS>", json.dumps(row["body"], sort_keys=True)),
                ),
            }
            for row in artifacts
        ],
        "gates": [
            {key: row[key] for key in ("gate", "outcome", "reason_code")}
            for row in gates
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _env(flag: str | None) -> dict[str, str] | None:
    return None if flag is None else {"HARNESS_HYPOTHESIS_V2": flag}


def _advance(
    runtime: Engine,
    run_id: uuid.UUID,
    expected: uuid.UUID,
    key: str,
    *,
    env: Mapping[str, str] | None = None,
    body: Mapping[str, Any] | None = None,
) -> Any:
    identity = m110._analyst_identity()
    artifact = None
    if body is not None:
        from app.modules.harness.contracts import AdvanceArtifact, AdvanceRequest

        artifact = AdvanceArtifact.model_validate(
            {"stage": "S0", "artifactType": "RUN_CONTEXT", "body": dict(body)}
        )
        request = AdvanceRequest(
            expectedRevisionId=expected, idempotencyKey=key, artifact=artifact
        )
    else:
        from app.modules.harness.contracts import AdvanceRequest

        request = AdvanceRequest(expectedRevisionId=expected, idempotencyKey=key)
    with Session(runtime) as session, session.begin():
        from app.modules.harness.orchestrator import Orchestrator

        return Orchestrator(session, env=env).advance(
            identity, customer_id=CUSTOMER_A, run_id=run_id, request=request
        )


def _artifacts(runtime: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        return fetch_artifacts(session, CUSTOMER_A, run_id)


def _by_type(
    runtime: Engine, run_id: uuid.UUID, artifact_type: str
) -> list[dict[str, Any]]:
    return [
        row for row in _artifacts(runtime, run_id) if row["artifact_type"] == artifact_type
    ]


def _cards(runtime: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        row
        for row in _artifacts(runtime, run_id)
        if row["artifact_type"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        and row["stage"] == "S4_VIEW"
        and row["status"] == "PROPOSED"
    ]


def _start_s2(
    runtime: Engine,
    *,
    key_prefix: str,
    env: Mapping[str, str] | None,
) -> tuple[Any, Any]:
    identity = m110._analyst_identity()
    run = m110._service_run(
        runtime,
        identity,
        trigger_ref={
            "reportId": str(s2.REPORT_V2),
            "reportRevisionId": str(s2.REVISION_V2),
            "reportDigest": s2.V2_DIGEST,
        },
        budget={"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 60, "maxStages": 20},
    )
    context = s3._v2_context_body(run, INVENTORY_REV, INVENTORY_DIGEST)
    RunContext.model_validate(context)
    out = _advance(
        runtime, run.id, run.revisionId, f"{key_prefix}-s0", env=env, body=context
    )
    out = _advance(runtime, run.id, out.run.revisionId, f"{key_prefix}-s1", env=env)
    out = _advance(runtime, run.id, out.run.revisionId, f"{key_prefix}-s2", env=env)
    return run, out


def _to_h1(
    runtime: Engine,
    run_id: uuid.UUID,
    revision: uuid.UUID,
    key_prefix: str,
    *,
    env: Mapping[str, str] | None,
) -> Any:
    out_s3 = _advance(runtime, run_id, revision, f"{key_prefix}-s3", env=env)
    assert (out_s3.gateResult.outcome, out_s3.run.currentStage) == ("GO", "S4")
    with socket_guard():
        out_s4 = _advance(runtime, run_id, out_s3.run.revisionId, f"{key_prefix}-s4", env=env)
    assert (out_s4.gateResult.outcome, out_s4.run.currentStage) == (
        "PASS",
        "H1",
    )
    assert out_s4.run.status == "WAITING_HUMAN"
    return out_s4


def _decide(
    migrator: Engine,
    runtime: Engine,
    *,
    run_id: uuid.UUID,
    card: Mapping[str, Any],
    decision: str,
    identity: Identity | None = None,
    note: str | None = None,
) -> Any:
    return m1405._decide_h1(
        migrator,
        runtime,
        run_id=run_id,
        card=card,
        decision=decision,
        identity=identity,
        note=note,
    )


def _complete_h1(
    migrator: Engine,
    runtime: Engine,
    *,
    run_id: uuid.UUID,
    cards: list[dict[str, Any]],
) -> Any:
    # Reviewer != author; self-review stays forbidden (CAS via digest + revision).
    from app.modules.harness.contracts import HarnessRoleDenied

    with pytest.raises(HarnessRoleDenied):
        _decide(
            migrator,
            runtime,
            run_id=run_id,
            card=cards[0],
            decision="ACCEPT",
            identity=m110._analyst_identity(),
        )
    last: Any = None
    for card in cards:
        last = _decide(
            migrator, runtime, run_id=run_id, card=card, decision="ACCEPT"
        )
    assert (last.run.status, last.run.currentStage) == ("RUNNING", "S6")
    return last


def test_env_matrix_default_v2_fail_safe_and_pure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HARNESS_HYPOTHESIS_V2", raising=False)
    with socket_guard():
        assert hypothesis_schema_version() == 2
        assert hypothesis_schema_version({}) == 2
        for value in ("1", "true", "ON", "YES", "  True  ", "\ton\n", " true"):
            assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": value}) == 2
        assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": True}) == 2
        assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": 1}) == 2
        for value in ("0", "false", "OFF", "no", "  No ", "", "2", "maybe", " "):
            assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": value}) == 1
        assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": False}) == 1
        assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": 0}) == 1
        assert hypothesis_schema_version({"HARNESS_HYPOTHESIS_V2": None}) == 1
    for kill in ("0", "off", "FALSE", "no", "unknown", ""):
        monkeypatch.setenv("HARNESS_HYPOTHESIS_V2", kill)
        assert hypothesis_schema_version() == 1
    for enable in ("1", "true", "ON", "yes", " Yes "):
        monkeypatch.setenv("HARNESS_HYPOTHESIS_V2", enable)
        assert hypothesis_schema_version() == 2


@m110.db
def test_db_default_cutover_full_path_v2_draft_and_zero_deliveries(
    cutover_seeded: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HARNESS_HYPOTHESIS_V2", raising=False)
    migrator, runtime = cutover_seeded
    m1405._insert_inventory(migrator)
    m1405._set_v2_sigma(migrator, SIGMA_OK)
    run, out_s2 = _start_s2(runtime, key_prefix="m1407-default", env=None)
    assert (out_s2.gateResult.outcome, out_s2.run.currentStage) == ("PASS", "S3")
    s2_row = _by_type(runtime, run.id, "HYPOTHESIS_PROPOSAL")[-1]
    assert s2_row["body"]["schemaVersion"] == 2
    assert s2_row["digest"] == digest_body(s2_row["body"])
    _to_h1(runtime, run.id, out_s2.run.revisionId, "m1407-default", env=None)
    cards = _cards(runtime, run.id)
    assert len(cards) == 3
    for card in cards:
        view = m1405.parse_card_view(card)
        assert type(view) is m1405.HuntCardViewV2
        assert view.schemaVersion == 2
    after_h1 = _complete_h1(migrator, runtime, run_id=run.id, cards=cards)
    _drive_to_h3(migrator, runtime, run_id=run.id, run_row=after_h1.run)
    assert (
        _count(
            migrator,
            "SELECT count(*) FROM products.deliveries WHERE product_id IN "
            "(SELECT id FROM products.products WHERE harness_run_id = :run)",
            {"run": run.id},
        )
        == 0
    )
    assert (
        _count(
            migrator,
            "SELECT count(*) FROM products.products "
            "WHERE product_type = 'HUNT_REPORT' AND harness_run_id = :run",
            {"run": run.id},
        )
        == 1
    )
    with migrator.connect() as connection:
        revision_body = connection.execute(
            text(
                "SELECT body FROM products.product_revisions "
                "ORDER BY created_at DESC LIMIT 1"
            )
        ).scalar_one()
    assert "Status: DRAFT" in str(revision_body)


def _drive_to_h3(
    migrator: Engine, runtime: Engine, *, run_id: uuid.UUID, run_row: Any
) -> Any:
    from app.modules.harness.gates import parse_hunt_plan, parse_query_draft_batch

    artifacts = _artifacts(runtime, run_id)
    plan_row = next(row for row in artifacts if row["artifact_type"] == "HUNT_PLAN")
    plan = parse_hunt_plan(plan_row)
    parse_query_draft_batch(
        next(row for row in artifacts if row["artifact_type"] == "QUERY_DRAFT")
    )
    story_ids = [story.id for story in plan.stories]
    accepted = [
        row
        for row in artifacts
        if row["artifact_type"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        and row["status"] == "ACCEPTED"
    ]
    reviewer = m1405._reviewer_identity()
    analyst = m110._analyst_identity()
    intake = HuntOutcomeIntake.model_validate(
        {
            "hypothesisRef": plan_row["body"]["hypothesisRef"],
            "cardDigest": str(accepted[0]["digest"]),
            "queriesRun": story_ids,
            "window": {
                "start": plan_row["body"]["window"]["start"],
                "end": plan_row["body"]["window"]["end"],
            },
            "dataActuallyQueried": ["synthetic_vpn"],
            "coverageConfirmed": True,
            "hits": [{"queryId": story_ids[0], "disposition": "BENIGN"}],
            "exclusions": [],
        }
    )
    with Session(runtime) as session, session.begin():
        outcome_out = record_outcome(
            session, analyst, customer_id=CUSTOMER_A, run_id=run_id, intake=intake
        )
    assert (outcome_out.run.status, outcome_out.run.currentStage) == ("WAITING_HUMAN", "H2")
    h2_request = H2DecisionRequest.model_validate(
        {
            "artifactId": str(outcome_out.artifact.id),
            "expectedArtifactDigest": str(outcome_out.artifact.digest),
            "decision": "ACCEPT",
        }
    )
    with Session(runtime) as session, session.begin():
        h2_out = decide_h2(
            session, reviewer, customer_id=CUSTOMER_A, run_id=run_id, request=h2_request
        )
    assert (h2_out.run.status, h2_out.run.currentStage) == ("RUNNING", "S7")
    s7_out = _advance(runtime, run_id, h2_out.run.revisionId, "m1407-s7", env=None)
    assert (s7_out.run.status, s7_out.run.currentStage) == ("WAITING_HUMAN", "H3")
    assert s7_out.artifact.artifactType == "HUNT_REPORT_DRAFT"
    assert s7_out.artifact.body["status"] == "DRAFT"
    h3_request = H3DecisionRequest.model_validate(
        {
            "artifactId": str(s7_out.artifact.id),
            "expectedArtifactDigest": str(s7_out.artifact.digest),
            "decision": "ACCEPT",
        }
    )
    with Session(runtime) as session, session.begin():
        h3_out = decide_h3(
            session, reviewer, customer_id=CUSTOMER_A, run_id=run_id, request=h3_request
        )
    assert (h3_out.run.status, h3_out.run.currentStage) == ("COMPLETED", "DONE")
    assert h3_out.gateResult.gate == "H3"
    assert h3_out.productId is not None
    return h3_out


def _count(
    engine: Engine, query: str, params: Mapping[str, Any] | None = None
) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(query), params or {}).scalar_one())


@m110.db
@pytest.mark.parametrize("flag", ["0", "off", "FALSE", "no", "", "2", "maybe"])
def test_db_kill_switch_v1_parity_with_f896be9(
    cutover_seeded: tuple[Engine, Engine], *, flag: str
) -> None:
    migrator, runtime = cutover_seeded
    m1405._insert_inventory(migrator)
    m1405._set_v2_sigma(migrator, SIGMA_OK)
    env = _env(flag)
    with _fixed_uuids():
        run, out_s2 = _start_s2(
            runtime, key_prefix=f"m1407-kill-{flag or 'empty'}", env=env
        )
        s2_row = _by_type(runtime, run.id, "HYPOTHESIS_PROPOSAL")[-1]
        assert s2_row["body"]["schemaVersion"] == 1
        assert s2_row["digest"] == BASELINE_F896BE9_S2_DIGEST
        assert all("assessment" not in p for p in s2_row["body"]["proposals"])
        out_s4 = _to_h1(runtime, run.id, out_s2.run.revisionId, "m1407-kill", env=env)
        cards = _cards(runtime, run.id)
        assert len(cards) == 3
        for card in cards:
            view = m1405.parse_card_view(card)
            assert type(view) is m1405.HuntCardView
            assert view.schemaVersion == 1
        assert (
            _norm_sha(_artifacts(runtime, run.id), _gate_rows(runtime, run.id))
            == BASELINE_F896BE9_H1_SHA
        )
    assert out_s4.gateResult.reasonCode == "QUERY_SAFETY_OK"


def _gate_rows(runtime: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    from app.modules.harness.run_service import fetch_gate_results

    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        return fetch_gate_results(session, CUSTOMER_A, run_id)


@m110.db
def test_db_v1_replay_at_default_v2_h1_decisions_and_digest_unchanged(
    cutover_seeded: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HARNESS_HYPOTHESIS_V2", raising=False)
    migrator, runtime = cutover_seeded
    m1405._insert_inventory(migrator)
    m1405._set_v2_sigma(migrator, SIGMA_OK)
    run, out_s2 = _start_s2(runtime, key_prefix="m1407-replay", env=ENV_V1)
    s2_row = _by_type(runtime, run.id, "HYPOTHESIS_PROPOSAL")[-1]
    before_digest = str(s2_row["digest"])
    before_body = json.dumps(s2_row["body"], sort_keys=True)
    out_s4 = _to_h1(runtime, run.id, out_s2.run.revisionId, "m1407-replay", env=None)
    assert (out_s4.gateResult.outcome, out_s4.run.currentStage) == ("PASS", "H1")
    cards = _cards(runtime, run.id)
    assert all(type(m1405.parse_card_view(row)) is m1405.HuntCardView for row in cards)
    assert all("assessment" not in row["body"] for row in cards)
    s2_after = _by_type(runtime, run.id, "HYPOTHESIS_PROPOSAL")[-1]
    assert str(s2_after["digest"]) == before_digest
    assert json.dumps(s2_after["body"], sort_keys=True) == before_body
    accepted = _decide(
        migrator, runtime, run_id=run.id, card=cards[0], decision="ACCEPT"
    )
    assert accepted.hypothesisStatus == "ACCEPTED"
    rejected = _decide(
        migrator, runtime, run_id=run.id, card=cards[1], decision="REJECT"
    )
    assert rejected.decision == "REJECT"
    changes = _decide(
        migrator,
        runtime,
        run_id=run.id,
        card=cards[2],
        decision="REQUEST_CHANGES",
        note="v1 replay rework",
    )
    assert (changes.run.status, changes.run.currentStage) == ("RUNNING", "S2")


@m110.db
def test_db_inflight_v2_with_env_off_continues_as_v2(
    cutover_seeded: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    migrator, runtime = cutover_seeded
    m1405._insert_inventory(migrator)
    m1405._set_v2_sigma(migrator, SIGMA_OK)
    monkeypatch.delenv("HARNESS_HYPOTHESIS_V2", raising=False)
    run, out_s2 = _start_s2(runtime, key_prefix="m1407-inflight", env=None)
    assert _by_type(runtime, run.id, "HYPOTHESIS_PROPOSAL")[-1]["body"]["schemaVersion"] == 2
    monkeypatch.setenv("HARNESS_HYPOTHESIS_V2", "off")
    out_s4 = _to_h1(runtime, run.id, out_s2.run.revisionId, "m1407-inflight", env=None)
    assert (out_s4.gateResult.outcome, out_s4.run.currentStage) == ("PASS", "H1")
    cards = _cards(runtime, run.id)
    assert all(
        type(m1405.parse_card_view(row)) is m1405.HuntCardViewV2 for row in cards
    )
    assert all("assessment" in row["body"] for row in cards)
    last = _complete_h1(migrator, runtime, run_id=run.id, cards=cards)
    assert (last.run.status, last.run.currentStage) == ("RUNNING", "S6")


@m110.db
@pytest.mark.parametrize(
    ("initial_env", "flipped_env", "expected_version", "expected_card"),
    (
        (ENV_V1, None, 1, m1405.HuntCardView),
        (None, ENV_V1, 2, m1405.HuntCardViewV2),
    ),
)
def test_db_rework_pins_version_across_env_flip(
    cutover_seeded: tuple[Engine, Engine],
    monkeypatch: pytest.MonkeyPatch,
    *,
    initial_env: Mapping[str, str] | None,
    flipped_env: Mapping[str, str] | None,
    expected_version: int,
    expected_card: type,
) -> None:
    migrator, runtime = cutover_seeded
    m1405._insert_inventory(migrator)
    m1405._set_v2_sigma(migrator, SIGMA_OK)
    monkeypatch.delenv("HARNESS_HYPOTHESIS_V2", raising=False)

    prefix = f"m1407-rework-v{expected_version}"
    run, out_s2 = _start_s2(runtime, key_prefix=prefix, env=initial_env)
    assert (
        _by_type(runtime, run.id, "HYPOTHESIS_PROPOSAL")[-1]["body"]["schemaVersion"]
        == expected_version
    )
    _to_h1(runtime, run.id, out_s2.run.revisionId, prefix, env=initial_env)
    card = _cards(runtime, run.id)[0]
    changes = _decide(
        migrator,
        runtime,
        run_id=run.id,
        card=card,
        decision="REQUEST_CHANGES",
        note="pin version",
    )
    assert (changes.run.status, changes.run.currentStage) == ("RUNNING", "S2")
    s2_again = _advance(
        runtime, run.id, changes.run.revisionId, f"{prefix}-s2b", env=flipped_env
    )
    assert s2_again.gateResult.outcome == "PASS"
    s2_b = _by_type(runtime, run.id, "HYPOTHESIS_PROPOSAL")[-1]
    assert s2_b["body"]["schemaVersion"] == expected_version
    s3_again = _advance(
        runtime, run.id, s2_again.run.revisionId, f"{prefix}-s3b", env=flipped_env
    )
    out_s4_b = _advance(
        runtime, run.id, s3_again.run.revisionId, f"{prefix}-s4b", env=flipped_env
    )
    assert (out_s4_b.gateResult.outcome, out_s4_b.run.currentStage) == ("PASS", "H1")
    reworked = [
        row
        for row in _cards(runtime, run.id)
        if m1405.parse_card_view(row).reworkRound == 1
    ]
    assert len(reworked) == 1
    view = m1405.parse_card_view(reworked[0])
    assert type(view) is expected_card
    assert view.schemaVersion == expected_version
    last = _complete_h1(
        migrator, runtime, run_id=run.id, cards=_cards(runtime, run.id)
    )
    assert (last.run.status, last.run.currentStage) == ("RUNNING", "S6")
    h1_gates = [row for row in _gate_rows(runtime, run.id) if row["gate"] == "H1"]
    assert len([row for row in h1_gates if row["outcome"] == "REQUEST_CHANGES"]) == 1
