"""Correlation IDs and structured logging."""

from __future__ import annotations

import contextvars
import logging
import re
import uuid

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CORRELATION_HEADER = "X-Request-ID"
_ALLOWED_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id", default=""
)


def get_correlation_id() -> str:
    """Return the correlation ID of the current request, if any."""
    return correlation_id.get()


class CorrelationIdFilter(logging.Filter):
    """Attach the current correlation ID to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = get_correlation_id() or "-"
        return True


class CorrelationIdMiddleware:
    """Accept or generate a correlation ID and echo it on the response.

    The ID is stored on the ASGI scope so that error handlers running outside
    this middleware (the server error middleware) can still report it.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get(CORRELATION_HEADER)
        cid = (
            incoming
            if incoming and _ALLOWED_CORRELATION_ID.fullmatch(incoming)
            else str(uuid.uuid4())
        )
        state = scope.setdefault("state", {})
        state["correlation_id"] = cid
        token = correlation_id.set(cid)

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != CORRELATION_HEADER.lower().encode()
                ]
                headers.append((CORRELATION_HEADER.lower().encode(), cid.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        finally:
            correlation_id.reset(token)


def configure_logging(level: str) -> None:
    """Configure process-wide logging once, with correlation IDs."""
    root = logging.getLogger()
    if not any(getattr(handler, "_cyberjab", False) for handler in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s [%(correlation_id)s] %(message)s"
            )
        )
        handler.addFilter(CorrelationIdFilter())
        setattr(handler, "_cyberjab", True)  # noqa: B010 - marker attribute
        root.addHandler(handler)
    root.setLevel(level.upper())
