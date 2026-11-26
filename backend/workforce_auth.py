"""Shared upstream workforce session resolver (unchanged behavior)."""
from typing import Any, Dict, Optional
from fastapi import Cookie, Header, HTTPException, Request
import auth_service
import deployment_config


def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(None),
    mantis_session: Optional[str] = Cookie(None),
) -> Dict[str, Any]:
    """Resolve active user. Checks session token; in workstation mode defaults to local analyst."""
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    elif mantis_session:
        token = mantis_session.strip()

    if token:
        user = auth_service.verify_session_token(token)
        if user:
            user["mode"] = "server" if deployment_config.is_server_mode() else "workstation"
            return user

    if not deployment_config.is_server_mode():
        return {
            "id": "workstation_user",
            "username": "local_analyst",
            "role": "admin",
            "mode": "workstation",
        }

    raise HTTPException(status_code=401, detail="Authentication required in Team Server mode.")

