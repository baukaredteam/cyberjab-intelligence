"""Read-only Vault KV v2 resolver for ``vault://`` secret references (V3-01).

Companion of :mod:`app.integrations.vault_writer`: it reuses the same
settings, transport protocol and bounds, and adds no write path. The resolved
value is returned to the caller only; it is never stored on the resolver,
logged, or included in an error message or repr.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any, Final

from app.integrations.vault_writer import (
    REF_PATTERN,
    VaultHttpResponse,
    VaultSettings,
    VaultTransport,
)

_SUCCESS_THRESHOLD = 300
_SERVER_ERROR_FLOOR = 500
_SERVER_ERROR_CEILING = 600
_TOO_MANY_REQUESTS = 429
_INVALID_REF_STATUS = 422
# A KV v2 value is capped at 512 characters and the envelope stays in single-digit
# KiB; 64 KiB leaves over 100x headroom while bounding memory per read without retry.
MAX_VAULT_RESPONSE_BYTES: Final[int] = 64 * 1024


class VaultReadError(RuntimeError):
    """A Vault read failed; the message carries the ref and status only."""

    def __init__(self, ref: str, *, status: int | None = None) -> None:
        self.ref = ref
        self.status = status
        label = status if status is not None else "unavailable"
        super().__init__(f"vault read failed for {ref} (status {label})")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse every 3xx: the Vault token must stay on the configured host."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


class _UrllibTransport:
    """Stdlib HTTPS transport; a redirect is never followed or re-sent."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirectHandler())

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
    ) -> VaultHttpResponse:
        request = urllib.request.Request(
            url, data=body, headers=dict(headers), method=method
        )
        try:
            with self._opener.open(request, timeout=timeout_seconds) as response:
                return VaultHttpResponse(
                    status_code=int(response.status),
                    body=response.read(MAX_VAULT_RESPONSE_BYTES + 1),
                )
        except urllib.error.HTTPError as exc:
            status_code = int(exc.code)
            exc.close()
            return VaultHttpResponse(status_code=status_code)


class VaultSecretResolver:
    """Resolve ``vault://mount/path`` to the KV v2 ``value`` field."""

    def __init__(
        self,
        settings: VaultSettings,
        *,
        transport: VaultTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport: VaultTransport = transport or _UrllibTransport()

    def __repr__(self) -> str:
        return (
            f"VaultSecretResolver(addr={self._settings.addr}, "
            f"mounts={self._settings.mounts})"
        )

    __str__ = __repr__

    def _target(self, ref: str) -> tuple[str, str]:
        match = REF_PATTERN.fullmatch(ref)
        if match is None:
            raise VaultReadError(ref, status=_INVALID_REF_STATUS)
        mount = match.group("mount")
        if mount not in self._settings.mounts:
            raise VaultReadError(ref, status=_INVALID_REF_STATUS)
        return mount, match.group("path")

    def _url(self, mount: str, path: str) -> str:
        return f"{self._settings.addr.rstrip('/')}/v1/{mount}/data/{path}"

    def _read(self, *, ref: str, url: str) -> bytes:
        headers = {
            "X-Vault-Token": self._settings.token,
            "Accept": "application/json",
        }
        attempts = self._settings.max_attempts
        last_status: int | None = None
        for attempt in range(1, attempts + 1):
            try:
                response = self._transport.request(
                    method="GET",
                    url=url,
                    headers=headers,
                    body=None,
                    timeout_seconds=self._settings.timeout_seconds,
                )
            except (OSError, TimeoutError, http.client.HTTPException):
                if attempt < attempts:
                    continue
                raise VaultReadError(ref) from None
            last_status = response.status_code
            if 200 <= response.status_code < _SUCCESS_THRESHOLD:
                if len(response.body) > MAX_VAULT_RESPONSE_BYTES:
                    raise VaultReadError(ref)
                return response.body
            retryable = (
                response.status_code == _TOO_MANY_REQUESTS
                or _SERVER_ERROR_FLOOR <= response.status_code < _SERVER_ERROR_CEILING
            )
            if not retryable or attempt >= attempts:
                raise VaultReadError(ref, status=response.status_code)
        raise VaultReadError(ref, status=last_status)

    @staticmethod
    def _extract(ref: str, body: bytes) -> str:
        try:
            payload: object = json.loads(body.decode("utf-8"))
        except ValueError:
            raise VaultReadError(ref) from None
        if not isinstance(payload, dict):
            raise VaultReadError(ref)
        data = payload.get("data")
        inner = data.get("data") if isinstance(data, dict) else None
        value = inner.get("value") if isinstance(inner, dict) else None
        if not isinstance(value, str) or not value.strip():
            raise VaultReadError(ref)
        return value

    def __call__(self, ref: str) -> str:
        mount, path = self._target(ref)
        body = self._read(ref=ref, url=self._url(mount, path))
        return self._extract(ref, body)


__all__ = [
    "MAX_VAULT_RESPONSE_BYTES",
    "VaultReadError",
    "VaultSecretResolver",
]
