"""The only write path into HashiCorp Vault KV v2 (M9-04).

`SecretResolver` reads a ``vault://`` reference; nothing in the repository
could write one, so an analyst key had no way in. This module adds the missing
half: a port plus one HTTPS-only adapter with a host allowlist and bounded
attempts.

The raw value lives in the caller's frame and in the request body only. It is
never stored on the adapter, never logged, and never part of an error: failures
report the reference and the HTTP status, nothing else.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

VAULT_ADDR_ENV: Final[str] = "VAULT_ADDR"
VAULT_TOKEN_ENV: Final[str] = "VAULT_TOKEN"
VAULT_HOST_ALLOWLIST_ENV: Final[str] = "VAULT_HOST_ALLOWLIST"
VAULT_KV_MOUNTS_ENV: Final[str] = "VAULT_KV_MOUNTS"
VAULT_TIMEOUT_MS_ENV: Final[str] = "VAULT_TIMEOUT_MS"
VAULT_MAX_ATTEMPTS_ENV: Final[str] = "VAULT_MAX_ATTEMPTS"

REF_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^vault://(?P<mount>[a-z0-9][a-z0-9_-]{0,63})/(?P<path>[A-Za-z0-9._/-]{1,200})$"
)
MOUNT_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MIN_VALUE_LENGTH: Final[int] = 8
MAX_VALUE_LENGTH: Final[int] = 512
MIN_TIMEOUT_MS: Final[int] = 500
MAX_TIMEOUT_MS: Final[int] = 10_000
MAX_ATTEMPTS: Final[int] = 3
DEFAULT_MOUNTS: Final[tuple[str, ...]] = ("cyberjab",)
_SUCCESS_THRESHOLD: Final[int] = 300
_RETRYABLE_STATUS: Final[frozenset[int]] = frozenset({429, 500, 502, 503, 504})


class VaultConfigError(ValueError):
    """The deployment configuration cannot produce a writer (fail closed)."""


class VaultWriteError(RuntimeError):
    """A Vault call failed; the message carries the ref and status only."""

    def __init__(self, ref: str, *, status: int | None = None) -> None:
        self.ref = ref
        self.status = status
        super().__init__(f"vault write failed for {ref} (status {status or 'unavailable'})")


@dataclass(frozen=True)
class VaultHttpResponse:
    status_code: int
    body: bytes = b""


class VaultTransport(Protocol):
    """One HTTP call; tests inject a socket-free spy."""

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
    ) -> VaultHttpResponse: ...


class VaultWriter(Protocol):
    """Write a secret out of band; the value is never logged or serialised."""

    def write(self, *, ref: str, value: str) -> None: ...

    def delete(self, *, ref: str) -> None: ...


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
                    status_code=int(response.status), body=response.read()
                )
        except urllib.error.HTTPError as exc:
            return VaultHttpResponse(status_code=int(exc.code))


@dataclass(frozen=True)
class VaultSettings:
    """Deployment-side configuration; never built from a request DTO."""

    addr: str
    host_allowlist: tuple[str, ...]
    mounts: tuple[str, ...]
    token: str = field(repr=False)
    timeout_seconds: float = 5.0
    max_attempts: int = MAX_ATTEMPTS

    def __post_init__(self) -> None:
        parts = urlsplit(self.addr)
        if parts.scheme != "https" or not parts.hostname:
            raise VaultConfigError("VAULT_ADDR must be an absolute https url")
        if parts.username is not None or parts.password is not None:
            raise VaultConfigError("VAULT_ADDR must not embed credentials")
        if parts.query or parts.fragment:
            raise VaultConfigError("VAULT_ADDR must not carry a query or fragment")
        allowed = {
            host.strip().lower() for host in self.host_allowlist if host.strip()
        }
        if not allowed:
            raise VaultConfigError("VAULT_HOST_ALLOWLIST is empty")
        if parts.hostname.lower() not in allowed:
            raise VaultConfigError("VAULT_ADDR host is not allow-listed")
        if not self.token:
            raise VaultConfigError("VAULT_TOKEN is empty")
        if not self.mounts or any(
            not MOUNT_PATTERN.fullmatch(mount) for mount in self.mounts
        ):
            raise VaultConfigError("VAULT_KV_MOUNTS must be a closed list of mounts")
        if not MIN_TIMEOUT_MS / 1000 <= self.timeout_seconds <= MAX_TIMEOUT_MS / 1000:
            raise VaultConfigError("VAULT_TIMEOUT_MS is outside 500-10000")
        if not 1 <= self.max_attempts <= MAX_ATTEMPTS:
            raise VaultConfigError("VAULT_MAX_ATTEMPTS is outside 1-3")

    def __str__(self) -> str:
        return f"VaultSettings(addr={self.addr}, mounts={self.mounts})"


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise VaultConfigError(f"{name} must be an integer") from exc


def load_vault_settings(env: Mapping[str, str]) -> VaultSettings | None:
    """Read the deployment configuration; ``None`` means no writer at all."""
    addr = env.get(VAULT_ADDR_ENV, "").strip()
    token = env.get(VAULT_TOKEN_ENV, "").strip()
    if not addr or not token:
        return None
    allowlist = tuple(
        host.strip().lower()
        for host in env.get(VAULT_HOST_ALLOWLIST_ENV, "").split(",")
        if host.strip()
    )
    mounts = tuple(
        mount.strip()
        for mount in env.get(VAULT_KV_MOUNTS_ENV, ",".join(DEFAULT_MOUNTS)).split(",")
        if mount.strip()
    )
    return VaultSettings(
        addr=addr,
        host_allowlist=allowlist,
        mounts=mounts,
        token=token,
        timeout_seconds=_positive_int(env, VAULT_TIMEOUT_MS_ENV, 5000) / 1000,
        max_attempts=_positive_int(env, VAULT_MAX_ATTEMPTS_ENV, MAX_ATTEMPTS),
    )


def validate_value(value: str) -> str:
    """Bound the value without echoing it: any failure is a generic message."""
    if not MIN_VALUE_LENGTH <= len(value) <= MAX_VALUE_LENGTH:
        raise VaultWriteError("<analyst-key>", status=422)
    if any(character in value for character in "\r\n\t\0"):
        raise VaultWriteError("<analyst-key>", status=422)
    return value


def _split_ref(ref: str) -> tuple[str, str]:
    match = REF_PATTERN.fullmatch(ref)
    if match is None:
        raise VaultWriteError(ref, status=422)
    return match.group("mount"), match.group("path")


class HttpVaultWriter:
    """HTTPS-only KV v2 writer; bounded attempts, no value in any error."""

    def __init__(
        self,
        settings: VaultSettings,
        *,
        transport: VaultTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport: VaultTransport = transport or _UrllibTransport()

    def _url(self, mount: str, kind: str, path: str) -> str:
        return f"{self.settings.addr.rstrip('/')}/v1/{mount}/{kind}/{path}"

    def _send(self, *, method: str, ref: str, url: str, body: bytes | None) -> None:
        headers = {
            "X-Vault-Token": self.settings.token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        last_status: int | None = None
        for attempt in range(1, self.settings.max_attempts + 1):
            try:
                response = self._transport.request(
                    method=method,
                    url=url,
                    headers=headers,
                    body=body,
                    timeout_seconds=self.settings.timeout_seconds,
                )
            except (OSError, TimeoutError):
                if attempt < self.settings.max_attempts:
                    continue
                raise VaultWriteError(ref) from None
            last_status = response.status_code
            if 200 <= response.status_code < _SUCCESS_THRESHOLD:
                return
            if response.status_code not in _RETRYABLE_STATUS:
                raise VaultWriteError(ref, status=response.status_code)
            if attempt < self.settings.max_attempts:
                continue
            raise VaultWriteError(ref, status=response.status_code)
        raise VaultWriteError(ref, status=last_status)

    def _target(self, ref: str) -> tuple[str, str]:
        mount, path = _split_ref(ref)
        if mount not in self.settings.mounts:
            raise VaultWriteError(ref, status=422)
        return mount, path

    def write(self, *, ref: str, value: str) -> None:
        mount, path = self._target(ref)
        validate_value(value)
        body = json.dumps({"data": {"value": value}}).encode("utf-8")
        self._send(
            method="POST",
            ref=ref,
            url=self._url(mount, "data", path),
            body=body,
        )

    def delete(self, *, ref: str) -> None:
        mount, path = self._target(ref)
        self._send(method="DELETE", ref=ref, url=self._url(mount, "metadata", path), body=None)


class InMemoryVaultWriter:
    """Test/reference writer: keeps values in memory and never reprs them."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self.writes: list[str] = []
        self.deletes: list[str] = []

    def write(self, *, ref: str, value: str) -> None:
        _split_ref(ref)
        validate_value(value)
        self._values[ref] = value
        self.writes.append(ref)

    def delete(self, *, ref: str) -> None:
        self._values.pop(ref, None)
        self.deletes.append(ref)

    def resolve(self, ref: str) -> str:
        try:
            return self._values[ref]
        except KeyError as exc:
            raise KeyError(f"no value for {ref}") from exc

    def __repr__(self) -> str:
        return f"InMemoryVaultWriter(refs={len(self._values)})"

    __str__ = __repr__


__all__ = [
    "DEFAULT_MOUNTS",
    "REF_PATTERN",
    "VAULT_ADDR_ENV",
    "VAULT_HOST_ALLOWLIST_ENV",
    "VAULT_KV_MOUNTS_ENV",
    "VAULT_TOKEN_ENV",
    "HttpVaultWriter",
    "InMemoryVaultWriter",
    "VaultConfigError",
    "VaultHttpResponse",
    "VaultSettings",
    "VaultTransport",
    "VaultWriteError",
    "VaultWriter",
    "load_vault_settings",
    "validate_value",
]
