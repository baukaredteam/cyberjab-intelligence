"""Deployment policy API; identity is supplied by the application's session resolver."""
import logging
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictStr
try:
    from pydantic import field_validator
except ImportError:
    from pydantic import validator as field_validator

import deployment_config

logger = logging.getLogger("mantis.deployment")


async def audit_deployment_policy(request: Request, call_next):
    if request.method != "POST" or request.url.path != "/api/config/deployment/mode":
        return await call_next(request)
    mode = deployment_config.get_deployment_mode()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        decision = {
            "actor": getattr(request.state, "deployment_actor", None),
            "effective_mode": mode, "configured_mode": mode,
            "decision_status": status,
        }
        logger.info("Deployment policy decision %s", json.dumps(decision, sort_keys=True), extra=decision)


class DeploymentModeRequest(BaseModel):
    mode: StrictStr

    @field_validator("mode")
    @classmethod
    def supported_mode(cls, value):
        return deployment_config.normalize_deployment_mode(value)


def build_router(get_current_user):
    router = APIRouter()

    def deployment_admin(request: Request, user=Depends(get_current_user)):
        request.state.deployment_actor = user.get("id")
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Administrator role required.")
        return user

    @router.post("/api/config/deployment/mode")
    def set_deployment_mode_endpoint(req: DeploymentModeRequest, user=Depends(deployment_admin)):
        current = deployment_config.get_deployment_mode()
        if req.mode != current:
            raise HTTPException(
                status_code=400 if current == "server" else 409,
                detail="Configure MANTIS_MODE using the local launcher or .env and restart MANTIS. Web mode changes are disabled.",
            )
        return deployment_config.get_deployment_summary()

    return router
