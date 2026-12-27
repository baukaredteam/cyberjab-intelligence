"""Reject oversized HTTP bodies before Starlette decodes JSON (M2-02).

The YAML cap in `app.core.parsing` only sees the decoded document. This guard
runs earlier: a declared `Content-Length` over the limit is refused without
reading the body, and a missing or dishonest length is enforced while the
stream is consumed, so no more than the cap is buffered.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_body
from app.core.parsing import MAX_BYTES

# A 1 MiB YAML document needs a little room for the JSON envelope and escapes.
MAX_JSON_OVERHEAD = 64 * 1024
MAX_JSON_BODY_BYTES = MAX_BYTES + MAX_JSON_OVERHEAD

RouteMatcher = tuple[str, re.Pattern[str]]

LIMITED_ROUTES: tuple[RouteMatcher, ...] = (
    ("POST", re.compile(r"^/api/analyst/v1/customers/[^/]+/profile-imports:preview$")),
    ("POST", re.compile(r"^/api/analyst/v1/customers/[^/]+/profile-imports$")),
    ("PATCH", re.compile(r"^/api/analyst/v1/customers/[^/]+/profile$")),
    (
        "POST",
        re.compile(
            r"^/api/analyst/v1/customers/[^/]+/feed-sources/[^/]+/imports$"
        ),
    ),
)


class BodySizeLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int = MAX_JSON_BODY_BYTES,
        routes: Sequence[RouteMatcher] = LIMITED_ROUTES,
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.routes = tuple(routes)

    def _limited(self, scope: Scope) -> bool:
        method = scope.get("method", "")
        path = scope.get("path", "")
        return any(
            method == allowed and pattern.match(path) for allowed, pattern in self.routes
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._limited(scope):
            await self.app(scope, receive, send)
            return

        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            try:
                length = int(declared)
            except ValueError:
                length = None
            if length is not None and length > self.max_bytes:
                await self._reject(scope, receive, send)
                return

        # Read under the cap. A missing or dishonest Content-Length still cannot
        # make the server buffer more than `max_bytes`; the overflowing chunk is
        # discarded and never passed to the JSON decoder.
        chunks: list[bytes] = []
        consumed = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body = message.get("body", b"")
            consumed += len(body)
            if consumed > self.max_bytes:
                await self._reject(scope, receive, send)
                return
            chunks.append(body)
            if not message.get("more_body"):
                break

        payload = b"".join(chunks)
        replayed = False

        async def replay_receive() -> Message:
            nonlocal replayed
            if replayed:
                return {"type": "http.request", "body": b"", "more_body": False}
            replayed = True
            return {"type": "http.request", "body": payload, "more_body": False}

        await self.app(scope, replay_receive, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        state = scope.get("state") or {}
        correlation = state.get("correlation_id", "")
        if not isinstance(correlation, str):
            correlation = ""
        response = JSONResponse(
            status_code=422,
            content=error_body("VALIDATION", "Request body is too large", correlation),
        )
        await response(scope, receive, send)
