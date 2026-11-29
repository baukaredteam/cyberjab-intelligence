"""Additive M2 HTTP boundary for the QRadar context store and inventory."""
from datetime import date
import logging
from pathlib import Path
import sqlite3
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

import auth_service
import deployment_config
from customer_context import CustomerContext, ContextError
from customer_registry import CustomerRegistry, RegistryError
from shared_intel import REFUSAL_CODES, SharedIntel

logger = logging.getLogger("cyberjab.context")

BusinessImpact = Literal["MATCHED", "PARTIALLY_MATCHED", "NOT_MATCHED", "UNKNOWN"]
BusinessElement = Literal["ASSET_CLASS", "PROCESS", "REVENUE", "OBLIGATION", "SAFETY", "NONE"]


class InstanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: StrictStr = Field(min_length=1, max_length=200)
    deployment_label: StrictStr = Field(min_length=1, max_length=200)
    console_version: Optional[StrictStr] = Field(default=None, max_length=80)


class InstanceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    deployment_label: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    console_version: Optional[StrictStr] = Field(default=None, max_length=80)
    status: Optional[Literal["ACTIVE", "RETIRED"]] = None


class DomainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr = Field(min_length=1, max_length=200)
    description: StrictStr = Field(default="", max_length=1000)
    retention_days: Optional[StrictInt] = Field(default=None, ge=0)


class DomainUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    description: Optional[StrictStr] = Field(default=None, max_length=1000)
    retention_days: Optional[StrictInt] = Field(default=None, ge=0)
    status: Optional[Literal["ACTIVE", "RETIRED"]] = None


class LogSourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr = Field(min_length=1, max_length=200)
    dsm_name: StrictStr = Field(min_length=1, max_length=200)
    dsm_version: Optional[StrictStr] = Field(default=None, max_length=80)
    vendor: Optional[StrictStr] = Field(default=None, max_length=120)
    product: Optional[StrictStr] = Field(default=None, max_length=120)


class LogSourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    dsm_name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    dsm_version: Optional[StrictStr] = Field(default=None, max_length=80)
    vendor: Optional[StrictStr] = Field(default=None, max_length=120)
    product: Optional[StrictStr] = Field(default=None, max_length=120)
    status: Optional[Literal["ACTIVE", "RETIRED"]] = None


class EventCategoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_key: StrictStr = Field(min_length=1, max_length=120)
    name: StrictStr = Field(min_length=1, max_length=200)
    parent_key: Optional[StrictStr] = Field(default=None, max_length=120)


class EventCategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_key: Optional[StrictStr] = Field(default=None, min_length=1, max_length=120)
    name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    parent_key: Optional[StrictStr] = Field(default=None, max_length=120)
    status: Optional[Literal["ACTIVE", "RETIRED"]] = None


class CustomPropertyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr = Field(min_length=1, max_length=200)
    description: StrictStr = Field(default="", max_length=1000)


class CustomPropertyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    description: Optional[StrictStr] = Field(default=None, max_length=1000)
    status: Optional[Literal["ACTIVE", "RETIRED"]] = None


class DraftBindingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: StrictStr
    domain_id: StrictStr


class DraftLogSourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    log_source_type_id: StrictStr


class DraftEventCategoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_category_id: StrictStr


class DraftFieldMappingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: StrictStr
    concept: StrictStr
    qradar_field: StrictStr = Field(min_length=1, max_length=200)
    field_kind: Literal["EVENT_FIELD", "CUSTOM_PROPERTY"]


class DraftTelemetryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: StrictStr
    domain_id: StrictStr
    log_source_type_id: StrictStr
    event_category_id: Optional[StrictStr] = None
    state: Literal["AVAILABLE", "PARTIAL", "UNAVAILABLE", "UNKNOWN"]
    retention_days: Optional[StrictInt] = Field(default=None, ge=0)
    observed_from: Optional[date] = None
    observed_to: Optional[date] = None
    note: StrictStr = Field(default="", max_length=2000)


class RevisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_note: StrictStr = Field(min_length=1, max_length=2000)
    bindings: List[DraftBindingIn] = Field(default_factory=list)
    log_sources: List[DraftLogSourceIn] = Field(default_factory=list)
    event_categories: List[DraftEventCategoryIn] = Field(default_factory=list)
    field_mappings: List[DraftFieldMappingIn] = Field(default_factory=list)
    telemetry: List[DraftTelemetryIn] = Field(default_factory=list)


class MappingDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: StrictStr
    concept: StrictStr
    qradar_field: StrictStr = Field(min_length=1, max_length=200)


class RejectedMappingIn(MappingDecisionIn):
    note: StrictStr = Field(min_length=1, max_length=2000)


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["VERIFIED", "REJECTED"]
    note: StrictStr = Field(min_length=1, max_length=2000)
    verified_mappings: List[MappingDecisionIn] = Field(default_factory=list)
    rejected_mappings: List[RejectedMappingIn] = Field(default_factory=list)


class PermissionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class PIRIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: StrictStr = Field(min_length=1, max_length=500)
    question: StrictStr = Field(min_length=1, max_length=2000)
    owner_user_id: Optional[StrictStr] = None
    priority: Literal["P1", "P2", "P3"]
    valid_from: date
    valid_until: date
    review_interval_days: StrictInt = Field(ge=1, le=365)
    rationale: StrictStr = Field(min_length=1, max_length=2000)


class ActivateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approval_note: Optional[StrictStr] = Field(default=None, max_length=2000)


class TelemetryScopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: StrictStr
    domain_id: StrictStr
    log_source_type_id: StrictStr
    event_category_id: Optional[StrictStr] = None


class RelevanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim_id: Optional[StrictStr] = None
    evidence_record_id: Optional[StrictStr] = None
    pir_revision_id: Optional[StrictStr] = None
    applicability: Literal["MATCHED", "PARTIALLY_MATCHED", "NOT_MATCHED", "UNKNOWN"]
    pir_alignment: Literal["ALIGNED", "PARTIAL", "NOT_ALIGNED", "UNKNOWN"]
    telemetry_feasibility: Literal["AVAILABLE", "PARTIAL", "UNAVAILABLE", "UNKNOWN"]
    rationale: StrictStr = Field(min_length=1, max_length=2000)
    supersedes_id: Optional[StrictStr] = None
    telemetry_scope: Optional[TelemetryScopeIn] = None
    business_impact: Optional[BusinessImpact] = None
    business_element: Optional[BusinessElement] = None
    business_impact_rationale: Optional[StrictStr] = Field(default=None, max_length=2000)


class EvidenceRelevanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pir_id: StrictStr
    pir_revision_id: Optional[StrictStr] = None
    applicability: Literal["MATCHED", "PARTIALLY_MATCHED", "NOT_MATCHED", "UNKNOWN"]
    pir_alignment: Literal["ALIGNED", "PARTIAL", "NOT_ALIGNED", "UNKNOWN"]
    telemetry_feasibility: Literal["AVAILABLE", "PARTIAL", "UNAVAILABLE", "UNKNOWN"]
    rationale: StrictStr = Field(min_length=1, max_length=2000)
    supersedes_id: Optional[StrictStr] = None
    telemetry_scope: Optional[TelemetryScopeIn] = None
    business_impact: Optional[BusinessImpact] = None
    business_element: Optional[BusinessElement] = None
    business_impact_rationale: Optional[StrictStr] = Field(default=None, max_length=2000)


Capability = Literal["INVENTORY_MANAGE", "INVENTORY_VERIFY", "PIR_MANAGE", "PIR_APPROVE"]
PIRStatus = Literal["DRAFT", "SCHEDULED", "ACTIVE", "EXPIRED", "RETIRED"]


def build_router(get_current_user, context=None, registry=None):
    router = APIRouter(prefix="/api/mssp", tags=["Customer Context"])
    store, registry_store = context, registry
    intel = None

    def shared_evidence(evidence_id):
        nonlocal intel
        if intel is None:
            backend = Path(__file__).resolve().parent
            intel = SharedIntel(backend / "cyberjab_shared" / "intel.db",
                                fixture_dir=backend / "test_data" / "threadlinqs")
        return intel.evidence_provenance(evidence_id)

    def workforce(request: Request, user=Depends(get_current_user)):
        if not deployment_config.is_server_mode():
            raise HTTPException(403, "Customer context requires Team Server mode")
        if not user or user.get("id") == "workstation_user" or user.get("mode") != "server":
            raise HTTPException(401, "Verified workforce session required")
        request.state.registry_actor = user["id"]
        return user["id"]

    def invoke(request, method, *args, reason_codes=False):
        nonlocal store, registry_store
        try:
            if store is None:
                private = Path(__file__).resolve().parent / "customer_private"
                if registry_store is None:
                    registry_store = CustomerRegistry(private / "registry.db", auth_service.get_user_by_id)
                store = CustomerContext(private / "context.db", auth_service.get_user_by_id,
                                        registry_store.open, grant_lookup=registry_store.administration,
                                        evidence_lookup=shared_evidence)
            return getattr(store, method)(*args, request_id=getattr(request.state, "registry_request_id", None))
        except (ContextError, RegistryError) as error:
            if (reason_codes and isinstance(error, ContextError)
                    and error.reason in REFUSAL_CODES):
                return JSONResponse(status_code=error.status,
                                    content={"detail": error.detail,
                                             "reason_code": error.reason})
            raise HTTPException(error.status, error.detail) from error
        except (sqlite3.Error, OSError, RuntimeError) as error:
            logger.error("Context storage unavailable type=%s", type(error).__name__)
            raise HTTPException(503, "Customer context unavailable") from error

    @router.get("/qradar/instances")
    def instances(request: Request, actor=Depends(workforce)):
        return invoke(request, "list_instances", actor)

    @router.post("/qradar/instances", status_code=201)
    def create_instance(request: Request, body: InstanceIn, actor=Depends(workforce)):
        return invoke(request, "create_instance", actor, body.display_name,
                      body.deployment_label, body.console_version)

    @router.put("/qradar/instances/{instance_id}")
    def update_instance(instance_id: str, request: Request, body: InstanceUpdate, actor=Depends(workforce)):
        return invoke(request, "update_instance", actor, instance_id, body.model_dump(exclude_unset=True))

    @router.post("/qradar/instances/{instance_id}/domains", status_code=201)
    def create_domain(instance_id: str, request: Request, body: DomainIn, actor=Depends(workforce)):
        return invoke(request, "create_domain", actor, instance_id, body.name,
                      body.description, body.retention_days)

    @router.put("/qradar/instances/{instance_id}/domains/{domain_id}")
    def update_domain(instance_id: str, domain_id: str, request: Request, body: DomainUpdate,
                      actor=Depends(workforce)):
        return invoke(request, "update_domain", actor, instance_id, domain_id,
                      body.model_dump(exclude_unset=True))

    @router.post("/qradar/instances/{instance_id}/log-sources", status_code=201)
    def create_log_source(instance_id: str, request: Request, body: LogSourceIn, actor=Depends(workforce)):
        return invoke(request, "create_log_source", actor, instance_id, body.name, body.dsm_name,
                      body.dsm_version, body.vendor, body.product)

    @router.put("/qradar/instances/{instance_id}/log-sources/{log_source_type_id}")
    def update_log_source(instance_id: str, log_source_type_id: str, request: Request,
                          body: LogSourceUpdate, actor=Depends(workforce)):
        return invoke(request, "update_log_source", actor, instance_id, log_source_type_id,
                      body.model_dump(exclude_unset=True))

    @router.post("/qradar/instances/{instance_id}/event-categories", status_code=201)
    def create_event_category(instance_id: str, request: Request, body: EventCategoryIn,
                              actor=Depends(workforce)):
        return invoke(request, "create_event_category", actor, instance_id, body.category_key,
                      body.name, body.parent_key)

    @router.put("/qradar/instances/{instance_id}/event-categories/{event_category_id}")
    def update_event_category(instance_id: str, event_category_id: str, request: Request,
                              body: EventCategoryUpdate, actor=Depends(workforce)):
        return invoke(request, "update_event_category", actor, instance_id, event_category_id,
                      body.model_dump(exclude_unset=True))

    @router.post("/qradar/instances/{instance_id}/custom-properties", status_code=201)
    def create_custom_property(instance_id: str, request: Request, body: CustomPropertyIn,
                               actor=Depends(workforce)):
        return invoke(request, "create_custom_property", actor, instance_id, body.name, body.description)

    @router.put("/qradar/instances/{instance_id}/custom-properties/{custom_property_id}")
    def update_custom_property(instance_id: str, custom_property_id: str, request: Request,
                               body: CustomPropertyUpdate, actor=Depends(workforce)):
        return invoke(request, "update_custom_property", actor, instance_id, custom_property_id,
                      body.model_dump(exclude_unset=True))

    @router.get("/customers/{customer_id}/inventory")
    def inventory(customer_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "get_inventory", actor, customer_id)

    @router.post("/customers/{customer_id}/inventory/revisions", status_code=201)
    def create_revision(customer_id: str, request: Request, body: RevisionIn, actor=Depends(workforce)):
        return invoke(request, "create_inventory_revision", actor, customer_id, body.model_dump())

    @router.get("/customers/{customer_id}/inventory/revisions")
    def list_revisions(customer_id: str, request: Request,
                       limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                       actor=Depends(workforce)):
        return invoke(request, "list_inventory_revisions", actor, customer_id, limit, offset)

    @router.get("/customers/{customer_id}/inventory/revisions/{revision_id}")
    def read_revision(customer_id: str, revision_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "get_inventory_revision", actor, customer_id, revision_id)

    @router.post("/customers/{customer_id}/inventory/revisions/{revision_id}/verify")
    def verify_revision(customer_id: str, revision_id: str, request: Request, body: VerifyIn,
                        actor=Depends(workforce)):
        return invoke(request, "verify_inventory_revision", actor, customer_id, revision_id,
                      body.decision, body.note,
                      [entry.model_dump() for entry in body.verified_mappings],
                      [entry.model_dump() for entry in body.rejected_mappings])

    @router.get("/customers/{customer_id}/pirs")
    def list_pirs(customer_id: str, request: Request, status: Optional[PIRStatus] = Query(None),
                  limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                  actor=Depends(workforce)):
        return invoke(request, "list_pirs", actor, customer_id, status, limit, offset)

    @router.post("/customers/{customer_id}/pirs", status_code=201)
    def create_pir(customer_id: str, request: Request, body: PIRIn, response: Response,
                   actor=Depends(workforce)):
        result = invoke(request, "create_pir", actor, customer_id, body.model_dump())
        response.headers["Location"] = "/api/mssp/customers/%s/pirs/%s" % (result["customer_id"], result["id"])
        return result

    @router.get("/customers/{customer_id}/pirs/{pir_id}")
    def read_pir(customer_id: str, pir_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "get_pir", actor, customer_id, pir_id)

    @router.post("/customers/{customer_id}/pirs/{pir_id}/revisions", status_code=201)
    def create_pir_revision(customer_id: str, pir_id: str, request: Request, body: PIRIn,
                            actor=Depends(workforce)):
        return invoke(request, "create_pir_revision", actor, customer_id, pir_id, body.model_dump())

    @router.post("/customers/{customer_id}/pirs/{pir_id}/revisions/{revision_id}/activate")
    def activate_pir_revision(customer_id: str, pir_id: str, revision_id: str, request: Request,
                              body: Optional[ActivateIn] = None, actor=Depends(workforce)):
        return invoke(request, "activate_pir_revision", actor, customer_id, pir_id, revision_id,
                      body.approval_note if body else None)

    @router.post("/customers/{customer_id}/pirs/{pir_id}/retire")
    def retire_pir(customer_id: str, pir_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "retire_pir", actor, customer_id, pir_id)

    @router.get("/customers/{customer_id}/pirs/{pir_id}/revisions")
    def list_pir_revisions(customer_id: str, pir_id: str, request: Request,
                           limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                           actor=Depends(workforce)):
        return invoke(request, "list_pir_revisions", actor, customer_id, pir_id, limit, offset)

    @router.post("/customers/{customer_id}/pirs/{pir_id}/relevance", status_code=201)
    def create_relevance(customer_id: str, pir_id: str, request: Request, body: RelevanceIn,
                         actor=Depends(workforce)):
        return invoke(request, "create_relevance_assessment", actor, customer_id, pir_id,
                      body.model_dump(), reason_codes=True)

    @router.get("/customers/{customer_id}/pirs/{pir_id}/relevance")
    def list_relevance(customer_id: str, pir_id: str, request: Request,
                       limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                       actor=Depends(workforce)):
        return invoke(request, "list_relevance_assessments", actor, customer_id, pir_id, limit, offset)

    @router.get("/customers/{customer_id}/evidence/{evidence_id}/relevance")
    def list_evidence_relevance(customer_id: str, evidence_id: str, request: Request,
                                limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                                actor=Depends(workforce)):
        return invoke(request, "list_evidence_relevance", actor, customer_id, evidence_id, limit, offset)

    @router.get("/customers/{customer_id}/assessments")
    def list_assessments(customer_id: str, request: Request,
                         since: Optional[date] = Query(None), until: Optional[date] = Query(None),
                         business_impact_recorded: Optional[BusinessImpact] = Query(None),
                         business_impact_effective: Optional[BusinessImpact] = Query(None),
                         limit: int = Query(50, ge=1, le=100),
                         offset: int = Query(0, ge=0, le=5000),
                         actor=Depends(workforce)):
        return invoke(request, "list_customer_assessments", actor, customer_id, since, until,
                      business_impact_recorded, business_impact_effective, limit, offset,
                      reason_codes=True)

    @router.post("/customers/{customer_id}/evidence/{evidence_id}/relevance", status_code=201)
    def create_evidence_relevance(customer_id: str, evidence_id: str, request: Request,
                                  body: EvidenceRelevanceIn, actor=Depends(workforce)):
        return invoke(request, "create_evidence_relevance_assessment", actor, customer_id,
                      evidence_id, body.model_dump(), reason_codes=True)

    @router.put("/admin/context-permissions/{user_id}/{capability}")
    def set_capability(user_id: str, capability: Capability, request: Request, body: PermissionIn,
                       actor=Depends(workforce)):
        return invoke(request, "set_capability", actor, user_id, capability, body.enabled)

    @router.get("/admin/context-permissions")
    def list_capabilities(request: Request, actor=Depends(workforce)):
        return invoke(request, "list_capabilities", actor)

    @router.get("/admin/context-audit")
    def audit(request: Request, customer_id: Optional[str] = Query(None),
              limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0),
              actor=Depends(workforce)):
        return invoke(request, "audit_events", actor, customer_id, limit, offset)

    return router
