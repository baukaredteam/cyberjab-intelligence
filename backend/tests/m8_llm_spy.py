"""Metadata-only egress spy for M8-D (read-only contract, never a socket).

The spy is an in-memory ``HttpTransport`` plus a ``SecretResolver``: an adapter
under test calls it exactly as it would call a provider, and the test can then
assert the exact JSON body, the masked headers, the rendered prompt and the
number of attempts. ``detect_forbidden`` scans a serialized body or a prompt for
IPv4/IPv6, email, domain-like values, URLs, private keys, provider tokens and
the synthetic canaries used by fixtures. A real socket opened during a guarded
test fails immediately.
"""

from __future__ import annotations

import json
import re
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from app.integrations.model_port.cloud_model_adapter import (
    HttpResponse,
    TransportError,
)

MASK = "<MASKED>"
PLACEHOLDER = "<PLACEHOLDER>"
_SECRET_HEADERS = frozenset(
    {"authorization", "api-key", "x-api-key", "proxy-authorization"}
)

FORBIDDEN_PATTERNS: dict[str, re.Pattern[str]] = {
    "ipv4": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    "ipv6": re.compile(r"\b(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{0,4}\b"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "domain": re.compile(r"\b(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b"),
    "url": re.compile(r"https?://"),
    "private_key": re.compile(r"BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY"),
    "openai_token": re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    "github_token": re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"),
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\."),
    "raw_canary": re.compile(r"SYNTHETIC_RAW_LOG_"),
    "report_canary": re.compile(r"SYNTHETIC_REPORT_BODY_"),
    "generic_canary": re.compile(r"CANARY[-_]"),
}


def mask_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Mask secret-bearing headers *before* a captured call is stored."""
    return {
        key: (MASK if key.lower() in _SECRET_HEADERS else value)
        for key, value in headers.items()
    }


def detect_forbidden(text: str) -> dict[str, list[str]]:
    """Return every forbidden detector that matches ``text``."""
    found: dict[str, list[str]] = {}
    for label, pattern in FORBIDDEN_PATTERNS.items():
        matches = pattern.findall(text)
        if matches:
            found[label] = [str(match) for match in matches]
    return found


def assert_no_forbidden(text: str) -> None:
    found = detect_forbidden(text)
    assert not found, f"forbidden value(s) in outbound text: {found}"


@dataclass(frozen=True)
class CapturedCall:
    """One provider attempt as the spy saw it."""

    alias: str
    url: str
    headers: dict[str, str]
    body: dict[str, Any]
    body_bytes: bytes
    prompt: str
    attempt: int


class LLMSpy:
    """In-memory transport + secret resolver for one aliased provider stub."""

    def __init__(
        self,
        alias: str = "openai",
        *,
        response: Mapping[str, Any] | None = None,
        fail_attempts: int = 0,
        key: str = PLACEHOLDER,
        http_status: int = 200,
    ) -> None:
        self.alias = alias
        self.attempts = 0
        self.captured: list[CapturedCall] = []
        self.resolves = 0
        self.sockets = 0
        self._response: dict[str, Any] = dict(
            response
            if response is not None
            else {
                "text": "Synthetic metadata-only hypothesis.",
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            }
        )
        self._fail_attempts = fail_attempts
        self._key = key
        self._http_status = http_status

    # SecretResolver -------------------------------------------------------
    def resolve(self, ref: str) -> str:
        self.resolves += 1
        assert ref.startswith("vault://"), "a provider key must come from a vault ref"
        return self._key

    # HttpTransport --------------------------------------------------------
    def post_json(
        self,
        *,
        url: str,
        headers: Mapping[str, str],
        body: bytes,
        prompt: str,
        timeout_ms: int,
    ) -> HttpResponse:
        self.attempts += 1
        parsed = json.loads(body.decode("utf-8"))
        assert isinstance(parsed, dict), "the outbound body must be one JSON object"
        self.captured.append(
            CapturedCall(
                alias=self.alias,
                url=url,
                headers=mask_headers(headers),
                body=parsed,
                body_bytes=body,
                prompt=prompt,
                attempt=self.attempts,
            )
        )
        if self.attempts <= self._fail_attempts:
            raise TransportError("synthetic transport failure")
        return HttpResponse(status_code=self._http_status, payload=dict(self._response))

    def sent_text(self) -> str:
        """Everything the provider stub would have seen, for regex scanning."""
        return "\n".join(
            call.body_bytes.decode("utf-8") + "\n" + call.prompt
            for call in self.captured
        )


def provider_stub(alias: str = "openai", **kwargs: Any) -> LLMSpy:
    """Build a deterministic, socket-free provider stub."""
    return LLMSpy(alias, **kwargs)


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


__all__ = [
    "FORBIDDEN_PATTERNS",
    "MASK",
    "CapturedCall",
    "LLMSpy",
    "assert_no_forbidden",
    "detect_forbidden",
    "mask_headers",
    "provider_stub",
    "socket_guard",
]
