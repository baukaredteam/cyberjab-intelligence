"""Additive M3 HTTP boundary for shared Threadlinqs evidence."""
from datetime import date
import logging
from pathlib import Path
import sqlite3
from typing import Annotated, Any, Dict, List, Literal, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import (BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr,
                      StringConstraints, model_validator)

import deployment_config
from shared_intel import (ASSESSMENT_BUNDLE_VERSION, ORIGIN_KEY_PATTERN, REFUSAL_CODES, SharedIntel,
                          SharedIntelError)

logger = logging.getLogger("cyberjab.intel")


class SelectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fixture: Optional[StrictStr] = None
    threat_ids: Optional[List[StrictStr]] = None
    query: Optional[Dict[str, Any]] = None


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["FIXTURE", "LIVE"]
    selection: SelectionIn
    max_calls: StrictInt = Field(default=20, ge=1, le=20)
    max_records: StrictInt = Field(default=200, ge=1, le=200)
    confirm_live: StrictBool = False


class AssessmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_record_id: Optional[StrictStr] = Field(default=None, max_length=200)
    claim_id: Optional[StrictStr] = Field(default=None, max_length=36)
    source_reliability: Literal["A", "B", "C", "D", "E", "F"]
    information_credibility: Literal["1", "2", "3", "4", "5", "6"]
    analyst_confidence: Literal["LOW", "MODERATE", "HIGH"]
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                                 max_length=2000)]
    supersedes_id: Optional[UUID] = None

    @model_validator(mode="after")
    def exactly_one_target(self):
        if (self.evidence_record_id is None) == (self.claim_id is None):
            raise ValueError("exactly one assessment target is required")
        return self


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject_type: Literal["ADMIRALTY", "CLAIM", "ORIGIN"]
    subject_id: StrictStr = Field(min_length=1, max_length=36)
    decision: Literal["ACCEPT", "REJECT", "REQUEST_EVIDENCE"]
    reason_code: Optional[Literal["INSUFFICIENT_SOURCE", "SINGLE_ORIGIN", "CONTRADICTED",
                                  "OUTDATED", "NOT_RELEVANT"]] = None
    note: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                                    max_length=2000)]] = None

    @model_validator(mode="after")
    def note_required(self):
        if self.decision in ("REJECT", "REQUEST_EVIDENCE") and self.note is None:
            raise ValueError("a note is required for this decision")
        return self


class OriginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin_key: StrictStr
    origin_kind: Literal["PROVIDER", "PRIMARY_SOURCE", "VENDOR_REPORT", "COMMUNITY", "UNKNOWN"]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                            max_length=300)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                           max_length=1000)]
    supersedes_id: Optional[UUID] = None

    @model_validator(mode="after")
    def normalised_key(self):
        key = self.origin_key.strip().lower()
        if not ORIGIN_KEY_PATTERN.fullmatch(key):
            raise ValueError("invalid origin key")
        self.origin_key = key
        return self


def build_router(get_current_user, require_admin_user, store=None, fixture_dir=None):
    router = APIRouter(prefix="/api/mssp", tags=["Shared Intel"])
    backend = Path(__file__).resolve().parent
    store_path = backend / "cyberjab_shared" / "intel.db"
    fixtures = Path(fixture_dir) if fixture_dir else backend / "test_data" / "threadlinqs"

    def response_headers(request, response):
        request_id = getattr(request.state, "registry_request_id", None) or str(uuid4())
        try:
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Request-ID"] = request_id
        except (AttributeError, TypeError):
            pass

    def workforce(request: Request, response: Response, user=Depends(get_current_user)):
        if not deployment_config.is_server_mode():
            raise HTTPException(403, "Shared intel requires Team Server mode")
        if not user or user.get("id") == "workstation_user" or user.get("mode") != "server":
            raise HTTPException(401, "Verified workforce session required")
        response_headers(request, response)
        request.state.intel_actor = user["id"]
        return user["id"]

    def admin_actor(request: Request, response: Response, user=Depends(require_admin_user)):
        return workforce(request, response, user)

    def invoke(request, method, *args):
        nonlocal store
        try:
            if store is None:
                store = SharedIntel(store_path, fixture_dir=fixtures)
            return getattr(store, method)(*args,
                                          request_id=getattr(request.state, "registry_request_id", None))
        except SharedIntelError as error:
            raise HTTPException(error.status, error.reason or error.detail) from error
        except (sqlite3.Error, OSError, RuntimeError) as error:
            logger.error("Shared intel storage unavailable type=%s", type(error).__name__)
            raise HTTPException(503, "STORE_UNAVAILABLE") from error

    @router.post("/intel/imports", status_code=201)
    def create_import(request: Request, response: Response, body: ImportIn,
                      actor=Depends(admin_actor)):
        selection = body.selection.model_dump(exclude_none=True)
        try:
            SharedIntel.validate_selection(body.mode, selection)
        except SharedIntelError as error:
            raise HTTPException(error.status, error.reason or error.detail) from error
        if body.mode == "LIVE":
            if not body.confirm_live:
                raise HTTPException(409, "LIVE_IMPORT_DISABLED")
            try:
                if store is not None and not store.live_enabled():
                    raise HTTPException(409, "LIVE_IMPORT_DISABLED")
            except (sqlite3.Error, OSError, RuntimeError) as error:
                raise HTTPException(503, "STORE_UNAVAILABLE") from error
        result = invoke(request, "import_run", actor, body.mode, selection,
                        body.max_calls, body.max_records)
        response.headers["Location"] = "/api/mssp/intel/imports/" + result["id"]
        return result

    @router.get("/intel/imports")
    def list_imports(request: Request, limit: int = Query(50, ge=1, le=100),
                     offset: int = Query(0, ge=0), actor=Depends(admin_actor)):
        return invoke(request, "list_runs", actor, limit, offset)

    @router.get("/intel/imports/{run_id}")
    def read_import(run_id: str, request: Request, actor=Depends(admin_actor)):
        return invoke(request, "get_run", actor, run_id)

    @router.get("/intel/evidence")
    def list_evidence(request: Request,
                      type: Optional[Literal["THREAT", "IOC", "DETECTION", "ACTOR", "CVE", "ENTITY"]] = None,
                      q: Optional[str] = Query(None, max_length=200),
                      limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                      actor=Depends(workforce)):
        return invoke(request, "list_evidence", actor, type, q, limit, offset)

    @router.get("/intel/evidence/{evidence_id}")
    def read_evidence(evidence_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "get_evidence", actor, evidence_id)

    @router.get("/intel/evidence/{evidence_id}/versions")
    def read_evidence_versions(evidence_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "list_evidence_versions", actor, evidence_id)

    @router.delete("/intel/evidence/{evidence_id}")
    def delete_evidence(evidence_id: str, request: Request, actor=Depends(admin_actor)):
        return invoke(request, "tombstone", actor, evidence_id)

    @router.get("/admin/intel-audit")
    def intel_audit(request: Request, limit: int = Query(100, ge=1, le=100),
                    offset: int = Query(0, ge=0), actor=Depends(admin_actor)):
        return invoke(request, "audit_events", actor, limit, offset)

    def refusal(error):
        body = {"detail": error.detail}
        if error.reason in REFUSAL_CODES:
            body["reason_code"] = error.reason
        return JSONResponse(status_code=error.status, content=body)

    def m4_actor(request: Request, user=Depends(get_current_user)):
        if not deployment_config.is_server_mode():
            request.state.m4_refusal = (403, "Shared intel requires Team Server mode",
                                        "DEPLOYMENT_MODE")
        elif not user or user.get("id") == "workstation_user" or user.get("mode") != "server":
            request.state.m4_refusal = (401, "Verified workforce session required", None)
        else:
            request.state.intel_actor = user["id"]
            return user["id"]
        return None

    def m4_authorized(request, actor):
        if actor is not None:
            return None
        status, detail, reason = request.state.m4_refusal
        return refusal(SharedIntelError(status, detail, reason))

    def m4_invoke(request, method, *args):
        nonlocal store
        try:
            target_store = store
            if target_store is None:
                target_store = SharedIntel(store_path, fixture_dir=fixtures,
                                           read_only=method == "assessment_bundle")
                if method != "assessment_bundle":
                    store = target_store
            return getattr(target_store, method)(
                *args, request_id=getattr(request.state, "registry_request_id", None)), None
        except SharedIntelError as error:
            return None, refusal(error)
        except (sqlite3.Error, OSError, RuntimeError) as error:
            logger.error("Shared intel storage unavailable type=%s", type(error).__name__)
            return None, refusal(SharedIntelError(503, "STORE_UNAVAILABLE", "STORE_UNAVAILABLE"))

    @router.get("/intel/assessment-bundles")
    def read_assessment_bundle(request: Request,
                               claim_id: List[str] = Query(...),
                               schema_version: str = ASSESSMENT_BUNDLE_VERSION,
                               actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        result, error = m4_invoke(request, "assessment_bundle", claim_id, schema_version)
        return error if error is not None else result

    @router.post("/intel/assessments")
    def create_assessment(request: Request, body: AssessmentIn, actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        data = body.model_dump()
        if data["supersedes_id"] is not None:
            data["supersedes_id"] = str(data["supersedes_id"])
        result, error = m4_invoke(request, "create_assessment", actor, data)
        if error is not None:
            return error
        payload, created = result
        return JSONResponse(status_code=201 if created else 200, content=payload)

    @router.get("/intel/assessments")
    def list_assessments(request: Request, evidence_id: Optional[str] = None,
                         claim_id: Optional[str] = Query(None, max_length=36),
                         state: Optional[Literal["PROPOSED", "ACCEPTED", "REJECTED",
                                                "NEEDS_EVIDENCE"]] = None,
                         limit: int = Query(50, ge=1, le=100),
                         offset: int = Query(0, ge=0, le=5000),
                         actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        if (evidence_id is None) == (claim_id is None):
            return refusal(SharedIntelError(
                422, "Exactly one assessment target filter is required", "VALIDATION"))
        filters = {"evidence_record_id": evidence_id, "claim_id": claim_id, "state": state,
                   "limit": limit, "offset": offset}
        result, error = m4_invoke(request, "list_assessments", actor, filters)
        return error if error is not None else result

    @router.get("/intel/assessments/{assessment_id}")
    def read_assessment(assessment_id: str, request: Request, actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        result, error = m4_invoke(request, "get_assessment", actor, assessment_id)
        return error if error is not None else result

    @router.get("/intel/reviews")
    def list_reviews(request: Request,
                     state: Optional[Literal["PROPOSED", "ACCEPTED", "REJECTED",
                                            "NEEDS_EVIDENCE"]] = None,
                     subject_type: Optional[Literal["ADMIRALTY", "CLAIM", "ORIGIN"]] = None,
                     since: Optional[date] = None, until: Optional[date] = None,
                     evidence_id: Optional[str] = None,
                     origin: Optional[str] = Query(
                         None, pattern=r"^[a-z0-9][a-z0-9._:-]{2,199}$"),
                     limit: int = Query(50, ge=1, le=100),
                     offset: int = Query(0, ge=0, le=5000),
                     actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        if since and until and (until < since or (until - since).days > 366):
            raise RequestValidationError([{
                "type": "value_error", "loc": ("query", "until"),
                "msg": "Value error, date range must be within 366 days",
                "input": until.isoformat()}])
        filters = {"state": state or "PROPOSED", "subject_type": subject_type,
                   "since": since.isoformat() if since else None,
                   "until": until.isoformat() if until else None,
                   "evidence_record_id": evidence_id, "origin": origin,
                   "limit": limit, "offset": offset}
        result, error = m4_invoke(request, "list_reviews", actor, filters)
        return error if error is not None else result

    @router.post("/intel/reviews")
    def create_review(request: Request, body: ReviewIn, actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        result, error = m4_invoke(request, "review_subject", actor, body.model_dump())
        if error is not None:
            return error
        return JSONResponse(status_code=201, content=result)

    @router.post("/intel/evidence/{evidence_id}/origins")
    def create_origin(evidence_id: str, request: Request, body: OriginIn,
                      actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        data = body.model_dump()
        if data["supersedes_id"] is not None:
            data["supersedes_id"] = str(data["supersedes_id"])
        result, error = m4_invoke(request, "create_origin_assignment", actor,
                                  evidence_id, data)
        if error is not None:
            return error
        return JSONResponse(status_code=201, content=result)

    @router.get("/intel/evidence/{evidence_id}/origins")
    def read_origins(evidence_id: str, request: Request, actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        result, error = m4_invoke(request, "list_evidence_origins", actor, evidence_id)
        return error if error is not None else result

    @router.get("/intel/claims/{claim_id}/corroboration")
    def read_corroboration(claim_id: str, request: Request, actor=Depends(m4_actor)):
        denied = m4_authorized(request, actor)
        if denied is not None:
            return denied
        result, error = m4_invoke(request, "claim_corroboration", actor, claim_id)
        return error if error is not None else result

    return router
