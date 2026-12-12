"""Cloud provider configuration for the metadata-only M8-D channel.

The provider, model and endpoint are **server-side configuration**, never a
literal in the domain. ``apiKeyRef`` is a ``vault://`` reference; the key itself
is read only by the transport when both flags are on and the kill-switch is off,
and it never enters a DTO, an audit row or an artifact.

``enabled`` and ``egressEnabled`` are independent and both default to ``false``.
An unknown provider alias, a non-HTTPS endpoint, embedded credentials or a
non-vault key reference is a ``422`` before any transport exists.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import ValidationError

CLOUD_PROVIDER_ALIASES: Final[tuple[str, ...]] = (
    "openai",
    "anthropic",
    "openrouter",
)
CloudProviderAlias = Literal["openai", "anthropic", "openrouter"]

KILL_SWITCH_ENV: Final[str] = "MODEL_EGRESS_KILL_SWITCH"
ENDPOINT_HOST_ALLOWLIST_ENV: Final[str] = "MODEL_ENDPOINT_HOST_ALLOWLIST"
# One reference shape for the server config and every per-analyst key (M9-04).
API_KEY_REF_PATTERN: Final[str] = r"^vault://[A-Za-z0-9._/-]{1,200}$"
_API_KEY_REF = re.compile(API_KEY_REF_PATTERN)
_TRUTHY: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})


class SecretUnavailable(RuntimeError):
    """The vault reference could not be resolved; the value never reaches a log."""


class SecretResolver(Protocol):
    """Resolve a ``vault://`` reference to a key, out of band."""

    def resolve(self, ref: str) -> str: ...


def validate_api_key_ref(ref: str) -> str:
    """One ``vault://`` reference shape, shared by config and per-call keys."""
    if not isinstance(ref, str) or _API_KEY_REF.fullmatch(ref) is None:
        raise ValidationError("API key reference must be a vault:// path")
    return ref


class CloudModelProviderConfig(BaseModel):
    """One server-side provider configuration; secrets stay as references."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    alias: CloudProviderAlias
    modelRef: str = Field(
        min_length=1, max_length=120, pattern=r"^[a-z0-9][a-z0-9._-]{0,119}$"
    )
    apiKeyRef: str = Field(pattern=API_KEY_REF_PATTERN)
    endpointRef: str = Field(min_length=8, max_length=300)
    allowedHosts: tuple[str, ...] = ()
    enabled: bool = False
    egressEnabled: bool = False
    maxAttempts: int = Field(default=1, ge=1, le=3)
    timeoutMs: int = Field(default=10_000, ge=1_000, le=60_000)
    ratePerMinute: int = Field(default=10, ge=1, le=60)
    maxConcurrency: Literal[1] = 1

    @model_validator(mode="after")
    def _server_side_endpoint(self) -> CloudModelProviderConfig:
        parts = urlsplit(self.endpointRef)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("endpointRef must be an https URL with a host")
        if parts.username is not None or parts.password is not None:
            raise ValueError("endpointRef must not embed credentials")
        if parts.fragment:
            raise ValueError("endpointRef must not contain a fragment")
        allowed = {
            host.strip().lower() for host in self.allowedHosts if host.strip()
        }
        if not allowed:
            raise ValueError("endpoint host allowlist is empty")
        if parts.hostname.lower() not in allowed:
            raise ValueError("endpoint host is not allow-listed")
        return self


def kill_switch_enabled(env: Mapping[str, str]) -> bool:
    """The kill-switch overrides both feature flags."""
    return env.get(KILL_SWITCH_ENV, "").strip().lower() in _TRUTHY


def _flag(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    value = env.get(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in _TRUTHY


def load_cloud_model_config(
    env: Mapping[str, str],
) -> CloudModelProviderConfig | None:
    """Read the cloud configuration; ``None`` when no alias is configured.

    Any malformed value is returned as a bounded ``422`` (``ValidationError``)
    and never as a provider SDK exception.
    """
    alias = env.get("CLOUD_MODEL_ALIAS", "").strip()
    if not alias:
        return None
    allowed_hosts = tuple(
        host.strip().lower()
        for host in env.get(ENDPOINT_HOST_ALLOWLIST_ENV, "").split(",")
        if host.strip()
    )
    values: dict[str, object] = {
        "alias": alias,
        "modelRef": env.get("CLOUD_MODEL_REF", "neutral-cloud-hypothesis"),
        "apiKeyRef": env.get("CLOUD_MODEL_API_KEY_REF", "vault://unconfigured/m8d"),
        "endpointRef": env.get(
            "CLOUD_MODEL_ENDPOINT_REF", "https://provider.invalid/v1/hypothesis"
        ),
        "allowedHosts": allowed_hosts,
        "enabled": _flag(env, "CLOUD_MODEL_ENABLED"),
        "egressEnabled": _flag(env, "CLOUD_MODEL_EGRESS_ENABLED"),
        "maxAttempts": env.get("CLOUD_MODEL_MAX_ATTEMPTS", "1"),
        "timeoutMs": env.get("CLOUD_MODEL_TIMEOUT_MS", "10000"),
        "ratePerMinute": env.get("CLOUD_MODEL_RATE_PER_MINUTE", "10"),
        "maxConcurrency": 1,
    }
    try:
        return CloudModelProviderConfig.model_validate(values)
    except PydanticValidationError as exc:
        raise ValidationError("Cloud model configuration is invalid") from exc


class CloudModelProviderConfigOut(BaseModel):
    """A safe, read-only projection for M8-E; no secret or endpoint literal."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    alias: CloudProviderAlias
    modelRef: str
    enabled: bool
    egressEnabled: bool


__all__ = [
    "API_KEY_REF_PATTERN",
    "CLOUD_PROVIDER_ALIASES",
    "ENDPOINT_HOST_ALLOWLIST_ENV",
    "KILL_SWITCH_ENV",
    "CloudModelProviderConfig",
    "CloudModelProviderConfigOut",
    "CloudProviderAlias",
    "SecretResolver",
    "SecretUnavailable",
    "kill_switch_enabled",
    "load_cloud_model_config",
    "validate_api_key_ref",
]
