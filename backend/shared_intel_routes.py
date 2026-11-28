"""Additive M3 HTTP boundary for shared Threadlinqs evidence."""
import logging
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

import deployment_config
from shared_intel import SharedIntel, SharedIntelError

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

    return router
