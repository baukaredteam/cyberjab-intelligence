"""Additive Customer Registry HTTP boundary; workforce identity stays upstream."""
import logging
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StrictBool, StrictStr

import auth_service
import deployment_config
from customer_registry import CustomerRegistry, RegistryError

logger = logging.getLogger("cyberjab.registry")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


class ProfileIn(BaseModel):
    display_name: StrictStr = Field(min_length=1, max_length=200)
    description: StrictStr = Field(default="", max_length=2000)

    class Config:
        extra = "forbid"


class PermissionIn(BaseModel):
    enabled: StrictBool

    class Config:
        extra = "forbid"


async def registry_response_policy(request, call_next):
    registry_path = request.url.path.startswith("/api/mssp/")
    if registry_path:
        supplied = request.headers.get("x-request-id", "")
        request.state.registry_request_id = supplied if _REQUEST_ID.fullmatch(supplied) else str(uuid4())
    response = await call_next(request)
    if registry_path:
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = request.state.registry_request_id
        logger.info("Registry HTTP decision request_id=%s actor=%s status=%s",
                    request.state.registry_request_id,
                    getattr(request.state, "registry_actor", None), response.status_code)
    return response


def build_router(get_current_user, registry=None):
    router = APIRouter(prefix="/api/mssp", tags=["Customer Registry"])
    store = registry

    def workforce(request: Request, user=Depends(get_current_user)):
        if not deployment_config.is_server_mode():
            raise HTTPException(403, "Customer Registry requires Team Server mode")
        if not user or user.get("id") == "workstation_user" or user.get("mode") != "server":
            raise HTTPException(401, "Verified workforce session required")
        request.state.registry_actor = user["id"]
        return user["id"]

    def invoke(request, method, *args, **kwargs):
        nonlocal store
        try:
            if store is None:
                store = CustomerRegistry(Path(__file__).resolve().parent / "customer_private" / "registry.db", auth_service.get_user_by_id)
            return getattr(store, method)(*args, request_id=getattr(request.state, "registry_request_id", None), **kwargs)
        except RegistryError as error:
            raise HTTPException(error.status, error.detail) from error
        except (sqlite3.Error, OSError, RuntimeError) as error:
            logger.error("Registry storage unavailable type=%s", type(error).__name__)
            raise HTTPException(503, "Customer Registry unavailable") from error

    @router.get("/registry/context")
    def context(request: Request, actor=Depends(workforce)):
        return invoke(request, "context", actor)

    @router.post("/customers", status_code=201)
    def create(request: Request, body: ProfileIn, response: Response, actor=Depends(workforce)):
        result = invoke(request, "create", actor, body.display_name, body.description)
        response.headers["Location"] = "/api/mssp/customers/" + result["id"]
        return result

    @router.get("/customers")
    def listing(request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), actor=Depends(workforce)):
        return invoke(request, "list", actor, limit, offset)

    @router.get("/customers/{customer_id}")
    def opening(customer_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "open", actor, customer_id)

    @router.put("/admin/create-permissions/{user_id}")
    def permission(user_id: str, request: Request, body: PermissionIn, actor=Depends(workforce)):
        return invoke(request, "set_create_permission", actor, user_id, body.enabled)

    @router.get("/admin/customers")
    def administration(request: Request, actor=Depends(workforce)):
        return invoke(request, "administration", actor)

    @router.put("/admin/customers/{customer_id}/grants/{user_id}")
    def grant(customer_id: str, user_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "set_grant", actor, customer_id, user_id, True)

    @router.delete("/admin/customers/{customer_id}/grants/{user_id}")
    def revoke(customer_id: str, user_id: str, request: Request, actor=Depends(workforce)):
        return invoke(request, "set_grant", actor, customer_id, user_id, False)

    @router.get("/admin/audit")
    def audit(request: Request, limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0), actor=Depends(workforce)):
        return invoke(request, "audit_events", actor, limit, offset)

    return router
