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
from app.core.errors import ErrorEnvelope, ForbiddenError
from app.core.logging import get_correlation_id
from app.interfaces.analyst_api.deps import IdentityDep, SessionDep
from app.modules.agents import definitions, runs, skills, workers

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


# The toggle endpoints stay out of the frozen OpenAPI snapshot until M9-06
# publishes them; the contract file is owned by that ticket.
@router.get(
    "/customers/{customer_id}/agents/definitions/{definition_id}/enabled",
    response_model=definitions.AgentEnabledOut,
    responses=RESPONSES,
    include_in_schema=False,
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
    include_in_schema=False,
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
