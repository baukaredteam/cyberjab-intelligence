"""Thin analyst routes for the agent studio and runner (M7-C).

The router carries absolute customer paths and no `/api/analyst/v1` prefix: the
join ticket (M7-D) registers it on the shared analyst router. All policy,
human-gate, budget and idempotency logic lives in `app.modules.agents`; these
handlers translate HTTP only. The executor factory is resolved lazily from app
state, so no shared `main.py` edit is needed and an unconfigured deployment
always gets the in-process mock runner.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ConflictError,
    ErrorEnvelope,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
)
from app.core.logging import get_correlation_id
from app.integrations.vault_writer import VaultWriter
from app.interfaces.analyst_api.cloud_deps import build_analyst_hypothesis_model
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.agents import (
    agent_pool,
    analyst_keys,
    definitions,
    hypothesis_bridge,
    runs,
    sessions,
    skills,
    workers,
)
from app.modules.identity.scope import apply_identity_scope
from app.modules.intel.feed_ingestion import scope_key as feed_scope_key

router = APIRouter(tags=["agents"])

RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope},
    403: {"model": ErrorEnvelope},
    404: {"model": ErrorEnvelope},
    409: {"model": ErrorEnvelope},
    422: {"model": ErrorEnvelope},
    500: {"model": ErrorEnvelope},
    503: {"model": ErrorEnvelope},
}


def get_executor_factory(request: Request) -> runs.ExecutorFactory | None:
    configured = getattr(request.app.state, "agent_executor_factory", None)
    return cast(runs.ExecutorFactory | None, configured)


ExecutorFactoryDep = Annotated[
    runs.ExecutorFactory | None, Depends(get_executor_factory)
]


def get_vault_writer(request: Request) -> VaultWriter | None:
    """The deployment writer, or ``None``: never a database fallback."""
    return cast(
        VaultWriter | None, getattr(request.app.state, "vault_writer", None)
    )


VaultWriterDep = Annotated[VaultWriter | None, Depends(get_vault_writer)]


def _record_self_review_denial(
    request: Request,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
) -> None:
    """Persist the denial on its own connection; the request transaction rolls back."""
    engine = request.app.state.denial_engine
    if engine is None:
        return
    with Session(engine) as denial, denial.begin():
        denial.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer_id)},
        )
        denial.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "correlation_id, payload) VALUES "
                "(:id, :actor_id, :action, 'agent_definition', :object_id, "
                ":customer_id, :correlation_id, CAST(:payload AS jsonb))"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": identity.user_id,
                "action": definitions.DENIED_ACTION,
                "object_id": definition_id,
                "customer_id": customer_id,
                "correlation_id": get_correlation_id() or "-",
                "payload": '{"reason": "author_self_review_denied"}',
            },
        )


@router.post(
    "/customers/{customer_id}/agents/definitions",
    response_model=definitions.AgentDefinitionOut,
    status_code=201,
    responses=RESPONSES,
)
def create_definition(
    customer_id: uuid.UUID,
    body: definitions.AgentDefinitionIn,
    identity: IdentityDep,
    session: SessionDep,
) -> definitions.AgentDefinitionOut:
    out = definitions.create_definition(
        session, identity, customer_id=customer_id, body=body
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/agents/definitions/{definition_id}/versions",
    response_model=definitions.AgentDefinitionOut,
    status_code=201,
    responses=RESPONSES,
)
def create_definition_version(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    body: definitions.AgentDefinitionIn,
    identity: IdentityDep,
    session: SessionDep,
) -> definitions.AgentDefinitionOut:
    out = definitions.create_version(
        session,
        identity,
        customer_id=customer_id,
        definition_id=definition_id,
        body=body,
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/agents/definitions",
    response_model=list[definitions.AgentDefinitionOut],
    responses=RESPONSES,
)
def list_definitions(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[definitions.AgentDefinitionOut]:
    return definitions.list_definitions(session, identity, customer_id=customer_id)


@router.get(
    "/customers/{customer_id}/agents/definitions/{definition_id}",
    response_model=definitions.AgentDefinitionOut,
    responses=RESPONSES,
)
def get_definition(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    version: int | None = None,
) -> definitions.AgentDefinitionOut:
    return definitions.get_definition(
        session,
        identity,
        customer_id=customer_id,
        definition_id=definition_id,
        version=version,
    )


@router.get(
    "/customers/{customer_id}/agents/definitions/{definition_id}/enabled",
    response_model=definitions.AgentEnabledOut,
    responses=RESPONSES,
)
def get_definition_enabled(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> definitions.AgentEnabledOut:
    return definitions.definition_enabled(
        session,
        identity,
        customer_id=customer_id,
        definition_id=definition_id,
    )


@router.post(
    "/customers/{customer_id}/agents/definitions/{definition_id}/enabled",
    response_model=definitions.AgentEnabledOut,
    responses=RESPONSES,
)
def set_definition_enabled(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    body: definitions.AgentEnabledIn,
    identity: IdentityDep,
    session: SessionDep,
) -> definitions.AgentEnabledOut:
    out = definitions.set_definition_enabled(
        session,
        identity,
        customer_id=customer_id,
        definition_id=definition_id,
        body=body,
    )
    session.commit()
    return out


@router.put(
    "/customers/{customer_id}/agents/definitions/{definition_id}",
    responses=RESPONSES,
    include_in_schema=False,
)
def replace_definition(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> None:
    """A definition version is immutable: a change is a new version."""
    raise ForbiddenError("Agent definitions are immutable; create a new version")


@router.patch(
    "/customers/{customer_id}/agents/definitions/{definition_id}",
    responses=RESPONSES,
    include_in_schema=False,
)
def update_definition(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> None:
    raise ForbiddenError("Agent definitions are immutable; create a new version")


@router.delete(
    "/customers/{customer_id}/agents/definitions/{definition_id}",
    responses=RESPONSES,
    include_in_schema=False,
)
def delete_definition(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> None:
    raise ForbiddenError("Agent definitions are immutable; disable the agent instead")


@router.post(
    "/customers/{customer_id}/agents/definitions/{definition_id}/decisions",
    response_model=definitions.AgentDefinitionOut,
    responses=RESPONSES,
)
def decide_definition(
    customer_id: uuid.UUID,
    definition_id: uuid.UUID,
    body: definitions.DefinitionDecisionRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> definitions.AgentDefinitionOut:
    try:
        out = definitions.decide_definition(
            session,
            identity,
            customer_id=customer_id,
            definition_id=definition_id,
            request=body,
        )
    except ForbiddenError:
        _record_self_review_denial(
            request, identity, customer_id=customer_id, definition_id=definition_id
        )
        raise
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/agents/skills",
    response_model=skills.SkillOut,
    status_code=201,
    responses=RESPONSES,
)
def import_skill(
    customer_id: uuid.UUID,
    body: skills.SkillIn,
    identity: IdentityDep,
    session: SessionDep,
) -> skills.SkillOut:
    out = skills.import_skill(session, identity, customer_id=customer_id, body=body)
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/agents/skills/{skill_id}/versions",
    response_model=skills.SkillOut,
    status_code=201,
    responses=RESPONSES,
)
def create_skill_version(
    customer_id: uuid.UUID,
    skill_id: uuid.UUID,
    body: skills.SkillIn,
    identity: IdentityDep,
    session: SessionDep,
) -> skills.SkillOut:
    out = skills.create_skill_version(
        session,
        identity,
        customer_id=customer_id,
        skill_id=skill_id,
        body=body,
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/agents/skills",
    response_model=list[skills.SkillOut],
    responses=RESPONSES,
)
def list_skills(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[skills.SkillOut]:
    return skills.list_skills(session, identity, customer_id=customer_id)


@router.get(
    "/customers/{customer_id}/agents/skills/{skill_id}",
    response_model=skills.SkillOut,
    responses=RESPONSES,
)
def get_skill(
    customer_id: uuid.UUID,
    skill_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
    version: int | None = None,
) -> skills.SkillOut:
    return skills.get_skill(
        session,
        identity,
        customer_id=customer_id,
        skill_id=skill_id,
        version=version,
    )


@router.post(
    "/customers/{customer_id}/agents/workers",
    response_model=workers.WorkerOut,
    status_code=201,
    responses=RESPONSES,
)
def create_worker(
    customer_id: uuid.UUID,
    body: workers.WorkerIn,
    identity: IdentityDep,
    session: SessionDep,
) -> workers.WorkerOut:
    out = workers.create_worker(session, identity, customer_id=customer_id, body=body)
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/agents/workers",
    response_model=list[workers.WorkerOut],
    responses=RESPONSES,
)
def list_workers(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[workers.WorkerOut]:
    return workers.list_workers(session, identity, customer_id=customer_id)


@router.get(
    "/customers/{customer_id}/agents/workers/{worker_id}",
    response_model=workers.WorkerOut,
    responses=RESPONSES,
)
def get_worker(
    customer_id: uuid.UUID,
    worker_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> workers.WorkerOut:
    return workers.get_worker(
        session, identity, customer_id=customer_id, worker_id=worker_id
    )


@router.post(
    "/customers/{customer_id}/agents/runs",
    response_model=runs.AgentRunOut,
    status_code=201,
    responses=RESPONSES,
)
def request_run(
    customer_id: uuid.UUID,
    body: runs.RunRequest,
    identity: IdentityDep,
    session: SessionDep,
    executor_factory: ExecutorFactoryDep,
) -> runs.AgentRunOut:
    out = runs.request_run(
        session,
        identity,
        customer_id=customer_id,
        body=body,
        executor_factory=executor_factory,
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/agents/runs/pooled",
    response_model=runs.AgentRunOut,
    status_code=201,
    responses=RESPONSES,
)
async def request_pooled_run(
    customer_id: uuid.UUID,
    body: runs.RunRequest,
    request: Request,
    identity: IdentityDep,
) -> runs.AgentRunOut:
    """Admission-controlled run: its own database session in a pool thread.

    The synchronous run contract is untouched; only a new additive endpoint
    routes the same `runs.request_run` through `app.state.agent_pool`.
    """
    pool = cast(agent_pool.AgentPool | None, getattr(request.app.state, "agent_pool", None))
    session_factory = cast(Any, getattr(request.app.state, "session_factory", None))
    if pool is None or session_factory is None:
        raise ServiceUnavailableError("Agent pool is not configured")
    factory = get_executor_factory(request)

    def _execute() -> runs.AgentRunOut:
        with session_factory() as worker_session:
            # A pool thread has no request transaction, so the RLS scope is set
            # here from the resolved identity. It is transaction-local, so the
            # commit below drops it and a pooled connection never carries it on.
            apply_identity_scope(worker_session, identity)
            out = runs.request_run(
                worker_session,
                identity,
                customer_id=customer_id,
                body=body,
                executor_factory=factory,
            )
            worker_session.commit()
            return out

    try:
        return await pool.submit(_execute)
    except agent_pool.AgentPoolFull as exc:
        raise ServiceUnavailableError("Agent pool is saturated") from exc
    except agent_pool.AgentPoolClosed as exc:
        raise ServiceUnavailableError("Agent pool is shutting down") from exc


@router.post(
    "/customers/{customer_id}/analyst-keys",
    response_model=analyst_keys.AnalystKeyWriteOut,
    status_code=201,
    responses=RESPONSES,
)
def write_analyst_key(
    customer_id: uuid.UUID,
    body: analyst_keys.AnalystKeyIn,
    identity: IdentityDep,
    session: SessionDep,
    vault: VaultWriterDep,
) -> analyst_keys.AnalystKeyWriteOut:
    if vault is None:
        raise ServiceUnavailableError("Vault is not configured")
    out = analyst_keys.write_key(
        session, identity, customer_id=customer_id, vault=vault, body=body
    )
    session.commit()
    return out


@router.post(
    "/customers/{customer_id}/analyst-keys/rotate",
    response_model=analyst_keys.AnalystKeyWriteOut,
    status_code=201,
    responses=RESPONSES,
)
def rotate_analyst_key(
    customer_id: uuid.UUID,
    body: analyst_keys.AnalystKeyIn,
    identity: IdentityDep,
    session: SessionDep,
    vault: VaultWriterDep,
) -> analyst_keys.AnalystKeyWriteOut:
    if vault is None:
        raise ServiceUnavailableError("Vault is not configured")
    out = analyst_keys.rotate_key(
        session, identity, customer_id=customer_id, vault=vault, body=body
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/analyst-keys/me",
    response_model=analyst_keys.AnalystKeyOut,
    responses=RESPONSES,
)
def get_analyst_key(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> analyst_keys.AnalystKeyOut:
    return analyst_keys.get_key(session, identity, customer_id=customer_id)


@router.post(
    "/customers/{customer_id}/agents/sessions",
    response_model=sessions.AgentSessionOut,
    status_code=201,
    responses=RESPONSES,
)
def create_agent_session(
    customer_id: uuid.UUID,
    body: runs.RunRequest,
    identity: IdentityDep,
    session: SessionDep,
    executor_factory: ExecutorFactoryDep,
) -> sessions.AgentSessionOut:
    """One run and one session in one transaction, on the analyst's own key."""
    api_key_ref = analyst_keys.key_ref_for_run(
        session, identity, customer_id=customer_id
    )

    def _persist(inner: Session, run: runs.AgentRunOut) -> None:
        sessions.record_run_session(
            inner, identity, run, api_key_ref=api_key_ref
        )

    run = runs.request_run(
        session,
        identity,
        customer_id=customer_id,
        body=body,
        executor_factory=executor_factory,
        api_key_ref=api_key_ref,
        on_persisted=_persist,
    )
    out = sessions.session_for_run(
        session, identity, customer_id=customer_id, run_id=run.id
    )
    if out is None:
        # `request_run` is idempotent tenant-wide, so a run may belong to
        # another analyst, or be a legacy row with no session. Neither may be
        # adopted under this caller's user id: that would forge attribution and
        # a second insert would violate uq_agents_sessions_run. Fail closed.
        raise ConflictError(
            message=(
                "Run is already recorded and is not attributable to this "
                "analyst; it cannot be reused or adopted"
            )
        )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/agents/sessions",
    response_model=list[sessions.AgentSessionOut],
    responses=RESPONSES,
)
def list_agent_sessions(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[sessions.AgentSessionOut]:
    return sessions.list_sessions(session, identity, customer_id=customer_id)


@router.get(
    "/customers/{customer_id}/agents/sessions/{session_id}",
    response_model=sessions.AgentSessionOut,
    responses=RESPONSES,
)
def get_agent_session(
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> sessions.AgentSessionOut:
    return sessions.get_session(
        session, identity, customer_id=customer_id, session_id=session_id
    )


def build_hypothesis_bridge(
    request: Request,
    identity: Identity,
    session: Session,
    *,
    api_key_ref: str,
    budget: workers.BudgetLimits | None = None,
) -> hypothesis_bridge.HypothesisBridge:
    """Wire the bridge to the caller's per-call key and tenant-safe readers."""
    return hypothesis_bridge.HypothesisBridge(
        feed_reader=hypothesis_bridge.SqlAuthorizedFeedReader(session),
        report_reader=hypothesis_bridge.SqlTenantReportReader(session),
        registry=hypothesis_bridge.SqlMetadataRegistry(session),
        model_factory=lambda ref: build_analyst_hypothesis_model(
            request, identity, session, api_key_ref=ref
        ),
        store=hypothesis_bridge.SqlHypothesisStore(session),
        budget=budget,
    )


@router.post(
    "/customers/{customer_id}/agents/hypotheses/from-feed",
    response_model=hypothesis_bridge.HypothesisProposalOut,
    status_code=201,
    responses=RESPONSES,
)
def propose_hypothesis_from_feed(
    customer_id: uuid.UUID,
    body: hypothesis_bridge.HypothesisProposalRequest,
    request: Request,
    identity: IdentityDep,
    session: SessionDep,
) -> hypothesis_bridge.HypothesisProposalOut:
    """One PROPOSED hypothesis on the analyst's own Vault reference.

    The bridge reads the linked report only through the tenant-scoped
    projection and the model only through `build_analyst_hypothesis_model`;
    a missing key is a closed 403 before anything is read.
    """
    api_key_ref = analyst_keys.key_ref_for_run(
        session, identity, customer_id=customer_id
    )
    worker = workers.worker_row(session, customer_id, body.workerId)
    if worker is None:
        raise NotFoundError("Worker not found")
    if int(worker["definition_version"]) != body.expectedDefinitionVersion:
        raise ConflictError(message="Stale definition version")
    limits = workers.BudgetLimits.model_validate(
        dict(cast(Any, worker["limits"]))
    )
    bridge = build_hypothesis_bridge(
        request, identity, session, api_key_ref=api_key_ref, budget=limits
    )
    out = bridge.propose(
        customer_id=customer_id,
        author_id=identity.user_id,
        worker_id=body.workerId,
        feed_item_id=body.feedItemId,
        expected_definition_version=body.expectedDefinitionVersion,
        input_digest=body.inputDigest,
        scope_key=feed_scope_key(customer_id),
        api_key_ref=api_key_ref,
    )
    session.commit()
    return out


@router.get(
    "/customers/{customer_id}/agents/runs",
    response_model=list[runs.AgentRunOut],
    responses=RESPONSES,
)
def list_runs(
    customer_id: uuid.UUID, identity: IdentityDep, session: SessionDep
) -> list[runs.AgentRunOut]:
    return runs.list_runs(session, identity, customer_id=customer_id)


@router.get(
    "/customers/{customer_id}/agents/runs/{run_id}",
    response_model=runs.AgentRunOut,
    responses=RESPONSES,
)
def get_run(
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    identity: IdentityDep,
    session: SessionDep,
) -> runs.AgentRunOut:
    return runs.get_run(session, identity, customer_id=customer_id, run_id=run_id)


@router.post(
    "/customers/{customer_id}/agents/workers/{worker_id}/test-run",
    response_model=runs.AgentRunOut,
    responses=RESPONSES,
)
def test_run(
    customer_id: uuid.UUID,
    worker_id: uuid.UUID,
    body: runs.RunRequest,
    identity: IdentityDep,
    session: SessionDep,
    executor_factory: ExecutorFactoryDep,
) -> runs.AgentRunOut:
    """A dry run against the mock runner; it leaves no append-only row."""
    return runs.request_run(
        session,
        identity,
        customer_id=customer_id,
        body=body.model_copy(update={"workerId": worker_id}),
        executor_factory=executor_factory,
        persist=False,
    )
