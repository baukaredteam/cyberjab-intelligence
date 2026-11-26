"""Deployment policy API; identity is supplied by the application's session resolver."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StrictStr, field_validator

import deployment_config

logger = logging.getLogger("mantis.deployment")


class DeploymentModeRequest(BaseModel):
    mode: StrictStr

    @field_validator("mode")
    @classmethod
    def supported_mode(cls, value):
        return deployment_config.normalize_deployment_mode(value)


def build_router(get_current_user):
    router = APIRouter()

    @router.post("/api/config/deployment/mode")
    def set_deployment_mode(req: DeploymentModeRequest, user=Depends(get_current_user)):
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Administrator role required.")
        current = deployment_config.get_deployment_mode()
        if req.mode != current:
            logger.warning("Deployment transition denied actor=%s mode=%s", user.get("id"), current)
            raise HTTPException(
                status_code=400 if current == "server" else 409,
                detail="Configure MANTIS_MODE using the local launcher or .env and restart MANTIS. Web mode changes are disabled.",
            )
        logger.info("Deployment policy unchanged actor=%s mode=%s", user.get("id"), current)
        return deployment_config.get_deployment_summary()

    return router
