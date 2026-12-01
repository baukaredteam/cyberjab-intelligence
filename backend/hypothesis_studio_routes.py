"""Additive M5.1 HTTP boundary for the Hypothesis Studio domain service."""
from pathlib import Path
import logging
import sqlite3
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictStr

import auth_service
import deployment_config
from customer_context import CustomerContext, ContextError
from customer_registry import CustomerRegistry, RegistryError
from hypothesis_studio import (HypothesisStudio, AUTHORIZATION_STATUSES,
                               CONFIDENCE_LEVELS, ENVIRONMENT_TYPES, ORIGIN_KINDS,
                               PYRAMID_LEVELS, REVIEW_DECISIONS, STATES, TRIGGER_TYPES)
from shared_intel import REFUSAL_CODES, SharedIntel

logger = logging.getLogger("cyberjab.hypothesis")

BACKEND_DIR = Path(__file__).resolve().parent
INTEL_DB_PATH = BACKEND_DIR / "cyberjab_shared" / "intel.db"
INTEL_FIXTURE_DIR = BACKEND_DIR / "test_data" / "threadlinqs"

M5_REFUSALS = frozenset(set(REFUSAL_CODES) | {
    "FORBIDDEN_ROLE", "DUPLICATE_HYPOTHESIS", "STALE_STATE", "STALE_INPUT", "GATES_BLOCKED",
    "RUBRIC_BELOW_THRESHOLD", "AUTHORIZATION_MISSING", "CAVEAT_UNACKNOWLEDGED",
    "CHALLENGE_REQUIRED", "WAIVER_NOTE_REQUIRED", "EGRESS_POLICY_MISSING",
    "EGRESS_PRODUCTION_FORBIDDEN", "EGRESS_IDENTIFIER_LEAK", "RATE_LIMITED",
    "RUN_IN_PROGRESS", "PROVIDER_UNAVAILABLE", "PAYLOAD_TOO_LARGE", "RUBRIC_ACCEPT_MISMATCH",
    "CAVEAT_CLIENT_SUPPLIED", "CHALLENGE_RUN_TYPE",
})


class AbleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor: Optional[StrictStr] = Field(default=None, max_length=200)
    behavior: StrictStr = Field(max_length=500)
    location: StrictStr = Field(max_length=500)
    evidence: StrictStr = Field(max_length=1000)


class TimeBoundIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: StrictStr = Field(min_length=1, max_length=10)
    end: StrictStr = Field(min_length=1, max_length=10)


class SmartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    specific: StrictStr = Field(max_length=1000)
    measurable: StrictStr = Field(max_length=1000)
    achievable: StrictStr = Field(max_length=1000)
    relevant: StrictStr = Field(max_length=1000)
    time_bound: TimeBoundIn


class ConfidenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Literal[CONFIDENCE_LEVELS]
    rationale: StrictStr = Field(min_length=1, max_length=2000)


class ScopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment: StrictStr = Field(min_length=1, max_length=200)
    exclusions: List[StrictStr] = Field(default_factory=list, max_length=10)


class RevisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: StrictStr = Field(min_length=1, max_length=200)
    statement: StrictStr = Field(min_length=1, max_length=2000)
    able: AbleIn
    smart: SmartIn
    attack_techniques: List[StrictStr] = Field(default_factory=list, max_length=20)
    pyramid_level: Literal[PYRAMID_LEVELS]
    data_components: List[StrictStr] = Field(min_length=1, max_length=20)
    expected_observation: StrictStr = Field(min_length=1, max_length=1000)
    benign_explanation: StrictStr = Field(min_length=1, max_length=1000)
    weakening_conditions: List[StrictStr] = Field(default_factory=list, max_length=10)
    contradiction_conditions: List[StrictStr] = Field(default_factory=list, max_length=10)
    confidence: ConfidenceIn
    scope: ScopeIn
    claim_ids: List[StrictStr] = Field(default_factory=list, max_length=50)
    pir_revision_id: Optional[StrictStr] = None
    research_references: List[StrictStr] = Field(default_factory=list, max_length=20)
    coverage_gap_reason: Optional[StrictStr] = Field(default=None, max_length=500)
    risk_reference: Optional[StrictStr] = Field(default=None, max_length=200)


class RevisionCreateIn(RevisionIn):
    expected_state_version: Optional[int] = Field(default=None, ge=1)


class HypothesisCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin_kind: Literal[ORIGIN_KINDS]
    trigger_type: Literal[TRIGGER_TYPES]
    trigger_ref: StrictStr = Field(min_length=1, max_length=200)
    campaign_label: Optional[StrictStr] = Field(default=None, max_length=200)
    revision: RevisionIn


class TransitionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_state_version: int = Field(ge=1)
    expected_revision_digest: StrictStr = Field(min_length=8, max_length=100)


class ReviewIn(TransitionIn):
    decision: Literal[REVIEW_DECISIONS]
    reason_code: Optional[StrictStr] = Field(default=None, max_length=100)
    note: Optional[StrictStr] = Field(default=None, max_length=2000)
    caveat_acknowledgements: List[StrictStr] = Field(default_factory=list, max_length=50)
    supersedes_hypothesis_id: Optional[StrictStr] = None


class ArchiveIn(TransitionIn):
    reason_code: Optional[StrictStr] = Field(default=None, max_length=100)
    note: Optional[StrictStr] = Field(default=None, max_length=2000)


class DataHandlingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    egress_allowed: bool = False
    allowed_fields: List[StrictStr] = Field(default_factory=list, max_length=50)
    residency: Optional[StrictStr] = Field(default=None, max_length=100)


class EnvironmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment_type: Literal[ENVIRONMENT_TYPES]
    siem_product: Optional[StrictStr] = Field(default=None, max_length=100)
    siem_version: Optional[StrictStr] = Field(default=None, max_length=50)
    edr_product: Optional[StrictStr] = Field(default=None, max_length=100)
    edr_version: Optional[StrictStr] = Field(default=None, max_length=50)
    retention_days: Optional[int] = Field(default=None, ge=0, le=3650)
    telemetry_retention_note: Optional[StrictStr] = Field(default=None, max_length=500)
    roe_reference: StrictStr = Field(min_length=1, max_length=200)
    data_handling: DataHandlingIn
    escalation_owner: StrictStr = Field(min_length=1, max_length=200)
    data_class: Literal["SYNTHETIC", "PRODUCTION"]
    supersedes_id: Optional[StrictStr] = None


class AuthorizationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal[AUTHORIZATION_STATUSES]
    allowed_actions: List[StrictStr] = Field(default_factory=list, max_length=10)
    valid_from: StrictStr = Field(min_length=1, max_length=10)
    valid_until: StrictStr = Field(min_length=1, max_length=10)
    environment_revision_id: StrictStr
    supersedes_id: Optional[StrictStr] = None


class TelemetryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data_component: StrictStr = Field(min_length=1, max_length=200)
    log_source_ref: StrictStr = Field(min_length=1, max_length=200)
    visibility: Literal["0", "1", "2", "3", "4", "5", "UNKNOWN"]
    device_completeness: Literal["0", "1", "2", "3", "4", "5", "UNKNOWN"]
    field_completeness: Literal["0", "1", "2", "3", "4", "5", "UNKNOWN"]
    timeliness: Literal["0", "1", "2", "3", "4", "5", "UNKNOWN"]
    parsing_consistency: Literal["0", "1", "2", "3", "4", "5", "UNKNOWN"]
    retention: Literal["0", "1", "2", "3", "4", "5", "UNKNOWN"]
    retention_days: Optional[int] = Field(default=None, ge=0, le=3650)
    inventory_revision_id: Optional[StrictStr] = None
    evidence_ref: Optional[StrictStr] = Field(default=None, max_length=200)


class RubricIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    specificity: int = Field(ge=1, le=3)
    testability: int = Field(ge=1, le=3)
    falsifiability: int = Field(ge=1, le=3)
    relevance: int = Field(ge=1, le=3)
    pyramid_level_score: int = Field(ge=1, le=3)
    explanation: Dict[StrictStr, StrictStr]
    reviews_assessment_id: Optional[StrictStr] = None


def build_router(get_current_user, context=None, registry=None, bundle_lookup=None):
    router = APIRouter(prefix="/api/mssp", tags=["Hypothesis Studio"])
    store, registry_store = context, registry
    studio = None
    intel = None

    def shared_bundle():
        nonlocal intel
        if bundle_lookup is not None:
            return bundle_lookup
        if intel is None:
            intel = SharedIntel(INTEL_DB_PATH, fixture_dir=INTEL_FIXTURE_DIR, read_only=True)
        return intel.assessment_bundle

    def workforce(request: Request, user=Depends(get_current_user)):
        if not deployment_config.is_server_mode():
            raise HTTPException(403, "Hypothesis Studio requires Team Server mode")
        if not user or user.get("id") == "workstation_user" or user.get("mode") != "server":
            raise HTTPException(401, "Verified workforce session required")
        request.state.registry_actor = user["id"]
        return user["id"]

    def service():
        nonlocal store, registry_store, studio
        if studio is None:
            if store is None:
                private = Path(__file__).resolve().parent / "customer_private"
                if registry_store is None:
                    registry_store = CustomerRegistry(private / "registry.db", auth_service.get_user_by_id)
                store = CustomerContext(private / "context.db", auth_service.get_user_by_id,
                                        registry_store.open, grant_lookup=registry_store.administration)
            studio = HypothesisStudio(store, bundle_lookup=bundle_lookup or shared_bundle())
        return studio

    def invoke(request, method, *args):
        try:
            return getattr(service(), method)(*args,
                                              request_id=getattr(request.state, "registry_request_id", None))
        except (ContextError, RegistryError) as error:
            reason = getattr(error, "reason", None)
            if isinstance(error, ContextError) and reason in M5_REFUSALS:
                content = {"detail": error.detail, "reason_code": reason,
                           "field": error.field,
                           "request_id": getattr(request.state, "registry_request_id", None)}
                gate_codes = getattr(error, "gate_codes", None)
                if gate_codes is not None:
                    content["gate_codes"] = gate_codes
                gate_run_id = getattr(error, "gate_run_id", None)
                if gate_run_id is not None:
                    content["gate_run_id"] = gate_run_id
                return JSONResponse(status_code=error.status, content=content)
            raise HTTPException(error.status, error.detail) from error
        except (sqlite3.Error, OSError, RuntimeError) as error:
            logger.error("Hypothesis storage unavailable type=%s", type(error).__name__)
            raise HTTPException(503, "Hypothesis Studio unavailable") from error

    @router.get("/customers/{customer_id}/hypotheses")
    def list_hypotheses(customer_id: str, request: Request,
                        state: Optional[Literal[STATES]] = Query(None),
                        origin_kind: Optional[Literal[ORIGIN_KINDS]] = Query(None),
                        trigger_type: Optional[Literal[TRIGGER_TYPES]] = Query(None),
                        campaign_group_id: Optional[str] = Query(None),
                        q: Optional[str] = Query(None, max_length=200),
                        since: Optional[str] = Query(None), until: Optional[str] = Query(None),
                        limit: int = Query(50, ge=1, le=100),
                        offset: int = Query(0, ge=0, le=5000),
                        actor=Depends(workforce)):
        return invoke(request, "list_hypotheses", actor, customer_id, state, origin_kind,
                      trigger_type, campaign_group_id, q, since, until, limit, offset)

    @router.post("/customers/{customer_id}/hypotheses", status_code=201)
    def create_hypothesis(customer_id: str, request: Request, body: HypothesisCreateIn,
                          actor=Depends(workforce)):
        return invoke(request, "create_hypothesis", actor, customer_id, body.model_dump())

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}")
    def get_hypothesis(customer_id: str, hypothesis_id: str, request: Request,
                       actor=Depends(workforce)):
        return invoke(request, "get_hypothesis", actor, customer_id, hypothesis_id)

    @router.post("/customers/{customer_id}/hypotheses/{hypothesis_id}/revisions", status_code=201)
    def create_revision(customer_id: str, hypothesis_id: str, request: Request,
                        body: RevisionCreateIn, actor=Depends(workforce)):
        return invoke(request, "create_revision", actor, customer_id, hypothesis_id,
                      body.model_dump(exclude_unset=True))

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}/revisions")
    def list_revisions(customer_id: str, hypothesis_id: str, request: Request,
                       limit: int = Query(50, ge=1, le=100),
                       offset: int = Query(0, ge=0),
                       actor=Depends(workforce)):
        return invoke(request, "list_revisions", actor, customer_id, hypothesis_id, limit, offset)

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}/revisions/{revision_id}")
    def get_revision(customer_id: str, hypothesis_id: str, revision_id: str, request: Request,
                     actor=Depends(workforce)):
        return invoke(request, "get_revision", actor, customer_id, hypothesis_id, revision_id)

    @router.post("/customers/{customer_id}/hypotheses/{hypothesis_id}/revisions/{revision_id}/submit")
    def submit(customer_id: str, hypothesis_id: str, revision_id: str, request: Request,
               body: TransitionIn, actor=Depends(workforce)):
        return invoke(request, "submit", actor, customer_id, hypothesis_id, revision_id,
                      body.model_dump())

    @router.post("/customers/{customer_id}/hypotheses/{hypothesis_id}/revisions/{revision_id}/review")
    def review(customer_id: str, hypothesis_id: str, revision_id: str, request: Request,
               body: ReviewIn, actor=Depends(workforce)):
        return invoke(request, "review", actor, customer_id, hypothesis_id, revision_id,
                      body.model_dump())

    @router.post("/customers/{customer_id}/hypotheses/{hypothesis_id}/archive")
    def archive(customer_id: str, hypothesis_id: str, request: Request, body: ArchiveIn,
                actor=Depends(workforce)):
        return invoke(request, "archive", actor, customer_id, hypothesis_id, body.model_dump())

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}/transitions")
    def transitions(customer_id: str, hypothesis_id: str, request: Request,
                    limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0),
                    actor=Depends(workforce)):
        return invoke(request, "transitions", actor, customer_id, hypothesis_id, limit, offset)

    @router.get("/customers/{customer_id}/hypothesis-review-queue")
    def review_queue(customer_id: str, request: Request,
                     limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                     actor=Depends(workforce)):
        return invoke(request, "review_queue", actor, customer_id, limit, offset)

    @router.get("/customers/{customer_id}/hypothesis-audit")
    def audit_history(customer_id: str, request: Request,
                      hypothesis_id: Optional[str] = Query(None),
                      limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0),
                      actor=Depends(workforce)):
        return invoke(request, "audit_history", actor, customer_id, hypothesis_id, limit, offset)

    @router.get("/customers/{customer_id}/campaign-groups")
    def campaign_groups(customer_id: str, request: Request,
                        limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                        actor=Depends(workforce)):
        return invoke(request, "campaign_groups", actor, customer_id, limit, offset)

    @router.get("/customers/{customer_id}/environment-records")
    def list_environments(customer_id: str, request: Request,
                          limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                          actor=Depends(workforce)):
        return invoke(request, "list_environments", actor, customer_id, limit, offset)

    @router.post("/customers/{customer_id}/environment-records", status_code=201)
    def create_environment(customer_id: str, request: Request, body: EnvironmentIn,
                           actor=Depends(workforce)):
        return invoke(request, "create_environment", actor, customer_id, body.model_dump())

    @router.get("/customers/{customer_id}/environment-records/{environment_id}")
    def get_environment(customer_id: str, environment_id: str, request: Request,
                        actor=Depends(workforce)):
        return invoke(request, "get_environment", actor, customer_id, environment_id)

    @router.get("/customers/{customer_id}/authorization-records")
    def list_authorizations(customer_id: str, request: Request,
                            limit: int = Query(50, ge=1, le=100),
                            offset: int = Query(0, ge=0), actor=Depends(workforce)):
        return invoke(request, "list_authorizations", actor, customer_id, limit, offset)

    @router.post("/customers/{customer_id}/authorization-records", status_code=201)
    def create_authorization(customer_id: str, request: Request, body: AuthorizationIn,
                             actor=Depends(workforce)):
        return invoke(request, "create_authorization", actor, customer_id, body.model_dump())

    @router.get("/customers/{customer_id}/authorization-records/{record_id}")
    def get_authorization(customer_id: str, record_id: str, request: Request,
                          actor=Depends(workforce)):
        return invoke(request, "get_authorization", actor, customer_id, record_id)

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}/telemetry")
    def list_telemetry(customer_id: str, hypothesis_id: str, request: Request,
                       actor=Depends(workforce)):
        return invoke(request, "list_telemetry", actor, customer_id, hypothesis_id)

    @router.post("/customers/{customer_id}/hypotheses/{hypothesis_id}/telemetry",
                 status_code=201)
    def create_telemetry(customer_id: str, hypothesis_id: str, request: Request,
                         body: TelemetryIn, actor=Depends(workforce)):
        return invoke(request, "create_telemetry", actor, customer_id, hypothesis_id, None,
                      body.model_dump())

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}/rubric")
    def list_rubric(customer_id: str, hypothesis_id: str, request: Request,
                    actor=Depends(workforce)):
        return invoke(request, "list_rubric", actor, customer_id, hypothesis_id)

    @router.post("/customers/{customer_id}/hypotheses/{hypothesis_id}/rubric", status_code=201)
    def create_rubric(customer_id: str, hypothesis_id: str, request: Request,
                      body: RubricIn, actor=Depends(workforce)):
        return invoke(request, "create_rubric", actor, customer_id, hypothesis_id, None,
                      body.model_dump())

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}/gates")
    def list_gates(customer_id: str, hypothesis_id: str, request: Request,
                   actor=Depends(workforce)):
        return invoke(request, "list_gates", actor, customer_id, hypothesis_id)

    @router.get("/customers/{customer_id}/hypotheses/{hypothesis_id}/gates/{run_id}")
    def get_gate_run(customer_id: str, hypothesis_id: str, run_id: str, request: Request,
                     actor=Depends(workforce)):
        return invoke(request, "list_gates", actor, customer_id, hypothesis_id, run_id)

    return router
