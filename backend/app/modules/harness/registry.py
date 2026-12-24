"""Pure stage registry: `StageRegistry.next(state, gate_result)`.

No model, database or clock is consulted: the next state is a deterministic
function of the run's current state and the gate decision. Human gates only
move from `WAITING_HUMAN`, and terminal runs never move.
"""

from __future__ import annotations

from dataclasses import dataclass

STAGES: tuple[str, ...] = (
    "S0", "S1", "S2", "S3", "S4", "H1", "S6", "H2", "S7", "H3", "DONE",
)
TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"COMPLETED", "CANCELLED", "FAILED", "NO_GO"}
)
ACTIVE_STATUSES: frozenset[str] = frozenset({"RUNNING", "WAITING_HUMAN"})


@dataclass(frozen=True)
class RunState:
    status: str
    current_stage: str


@dataclass(frozen=True)
class GateResult:
    gate: str
    outcome: str | None = None
    reason_code: str | None = None


@dataclass(frozen=True)
class RunTransition:
    status: str
    current_stage: str


class InvalidTransition(ValueError):
    """The (state, gate, outcome) triple has no legal transition."""


RunTransitionSpec = tuple[str, str]


def _transition(
    state: RunState, gate: str, outcome: str | None
) -> RunTransition | None:
    status = state.status
    stage = state.current_stage
    key = (gate, outcome)
    if status == "RUNNING" and stage == "S0":
        transitions: dict[tuple[str, str | None], RunTransitionSpec] = {
            ("G0", "PASS"): ("RUNNING", "S1"),
            ("G0", "NEEDS_CONTEXT"): ("WAITING_HUMAN", "S0"),
            ("G0", "SKIP"): ("COMPLETED", "DONE"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "RUNNING" and stage == "S1":
        transitions = {
            ("G1", "PASS"): ("RUNNING", "S2"),
            ("G1", "NEEDS_CONTEXT"): ("WAITING_HUMAN", "S1"),
            ("G1", "FAIL"): ("NO_GO", "DONE"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "RUNNING" and stage == "S2":
        transitions = {
            ("G2", "PASS"): ("RUNNING", "S3"),
            ("G2", "FAIL"): ("NO_GO", "DONE"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "RUNNING" and stage == "S3":
        transitions = {
            ("G3", "GO"): ("RUNNING", "S4"),
            ("G3", "CONDITIONAL"): ("RUNNING", "S4"),
            ("G3", "NO_GO"): ("RUNNING", "S7"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "RUNNING" and stage == "S4":
        transitions = {
            ("G4", "PASS"): ("WAITING_HUMAN", "H1"),
            ("G4", "FAIL"): ("NO_GO", "DONE"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "RUNNING" and stage == "S6":
        transitions = {
            ("G5", "PASS"): ("WAITING_HUMAN", "H2"),
            ("G5", "INCONCLUSIVE"): ("WAITING_HUMAN", "H2"),
            ("G5", "ESCALATE"): ("WAITING_HUMAN", "H2"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "WAITING_HUMAN" and stage == "H1":
        transitions = {
            ("H1", "ACCEPT"): ("RUNNING", "S6"),
            ("H1", "REJECT"): ("COMPLETED", "DONE"),
            ("H1", "REQUEST_CHANGES"): ("RUNNING", "S2"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "WAITING_HUMAN" and stage == "H2":
        transitions = {
            ("H2", "ACCEPT"): ("RUNNING", "S7"),
            ("H2", "REJECT"): ("RUNNING", "S6"),
            ("H2", "REQUEST_CHANGES"): ("RUNNING", "S6"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "RUNNING" and stage == "S7":
        transitions = {
            ("S7", "PROPOSED"): ("WAITING_HUMAN", "H3"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    if status == "WAITING_HUMAN" and stage == "H3":
        transitions = {
            ("H3", "ACCEPT"): ("COMPLETED", "DONE"),
            ("H3", "REJECT"): ("COMPLETED", "DONE"),
        }
        target = transitions.get(key)
        return RunTransition(*target) if target is not None else None
    return None


class StageRegistry:
    """Deterministic orchestrator transition table (no LLM, no I/O)."""

    @staticmethod
    def next(state: RunState, gate_result: GateResult | None) -> RunTransition:
        if state.status not in ACTIVE_STATUSES | TERMINAL_STATUSES:
            raise InvalidTransition(f"unknown run status {state.status!r}")
        if state.current_stage not in STAGES:
            raise InvalidTransition(f"unknown run stage {state.current_stage!r}")
        if state.status in TERMINAL_STATUSES:
            raise InvalidTransition("terminal runs have no outgoing transition")
        if gate_result is None:
            raise InvalidTransition("a gate result is required for a transition")
        transition = _transition(state, gate_result.gate, gate_result.outcome)
        if transition is None:
            raise InvalidTransition(
                f"no transition for {state.status}/{state.current_stage} "
                f"on {gate_result.gate}:{gate_result.outcome}"
            )
        return transition


__all__ = [
    "ACTIVE_STATUSES",
    "STAGES",
    "TERMINAL_STATUSES",
    "GateResult",
    "InvalidTransition",
    "RunState",
    "RunTransition",
    "StageRegistry",
]
