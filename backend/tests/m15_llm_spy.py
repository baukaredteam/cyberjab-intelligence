"""Socket-free spies for M15-03 (in-contour LLM gateway).

The in-contour gateway talks to an injected ``HttpTransport`` and an injected
``SecretResolver``. Both are replaced here by in-memory doubles that count their
calls, capture the exact outbound body/prompt and mask secret-bearing headers
*before* a captured call is stored. ``socket_guard()`` fails a test the moment
any code opens a real socket, so a stray egress cannot pass silently.

The same doubles back a real ``CloudModelAdapter`` so the egress spy proves the
new in-contour path never reaches the frozen cloud adapter.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from app.integrations.model_port.cloud_model_adapter import HttpResponse

MASK = "<MASKED>"
PLACEHOLDER = "<PLACEHOLDER>"
SECRET_HEADERS = frozenset(
    {"authorization", "api-key", "x-api-key", "proxy-authorization"}
)


def mask_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Mask secret-bearing headers *before* a captured call is stored."""
    return {
        key: (MASK if key.lower() in SECRET_HEADERS else value)
        for key, value in headers.items()
    }


@contextmanager
def socket_guard() -> Iterator[None]:
    """Fail the test if any code opens a real socket."""

    original_connect = socket.socket.connect
    original_create = socket.create_connection
    original_getaddrinfo = socket.getaddrinfo

    def _fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("a real socket was opened during a stub-only test")

    socket.socket.connect = _fail  # type: ignore[method-assign]
    socket.create_connection = _fail  # type: ignore[assignment]
    socket.getaddrinfo = _fail  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect = original_connect  # type: ignore[method-assign]
        socket.create_connection = original_create  # type: ignore[assignment]
        socket.getaddrinfo = original_getaddrinfo  # type: ignore[assignment]


@dataclass(frozen=True)
class CapturedCall:
    """One outbound attempt as the transport spy saw it."""

    url: str
    headers: dict[str, str]
    body: dict[str, Any]
    body_bytes: bytes
    prompt: str
    timeout_ms: int


class LlmTransportSpy:
    """In-memory ``HttpTransport``: it counts calls and never opens a socket."""

    def __init__(
        self,
        *,
        response: Mapping[str, Any] | None = None,
        status_code: int = 200,
    ) -> None:
        self.calls = 0
        self.captured: list[CapturedCall] = []
        self._response = dict(response) if response is not None else None
        self._status_code = status_code

    def post_json(
        self,
        *,
        url: str,
        headers: Mapping[str, str],
        body: bytes,
        prompt: str,
        timeout_ms: int,
    ) -> HttpResponse:
        self.calls += 1
        parsed = json.loads(body.decode("utf-8"))
        assert isinstance(parsed, dict), "the outbound body must be one JSON object"
        self.captured.append(
            CapturedCall(
                url=url,
                headers=mask_headers(headers),
                body=parsed,
                body_bytes=body,
                prompt=prompt,
                timeout_ms=timeout_ms,
            )
        )
        return HttpResponse(
            status_code=self._status_code,
            payload=dict(self._response) if self._response is not None else {},
        )

    def sent_text(self) -> str:
        """Everything the endpoint stub would have seen, for regex scanning."""
        return "\n".join(
            call.body_bytes.decode("utf-8") + "\n" + call.prompt
            for call in self.captured
        )


class SecretResolverSpy:
    """In-memory ``SecretResolver``; it counts resolutions and keeps the value."""

    def __init__(self, *, key: str = "sk-m15-CANARY-0123456789abcdef") -> None:
        self.calls = 0
        self.refs: list[str] = []
        self._key = key

    def resolve(self, ref: str) -> str:
        self.calls += 1
        self.refs.append(ref)
        assert ref.startswith("vault://"), "a provider key must come from a vault ref"
        return self._key


__all__ = [
    "MASK",
    "PLACEHOLDER",
    "SECRET_HEADERS",
    "CapturedCall",
    "LlmTransportSpy",
    "SecretResolverSpy",
    "mask_headers",
    "socket_guard",
]
