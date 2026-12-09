"""Provider-neutral MCP source port: one configured MCP server per customer.

The port is the only allowed contact point between the product and an external
MCP source. M7 ships the mock adapter only; a live client and real egress need
the owner's written data-policy GO. Configuration is validated by
`app.integrations.mcp_source.config` and never carries the secret itself: only a
Vault reference is stored.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

AuthMode = Literal["cimd_oauth", "token_header"]
SourceReliability = Literal["A", "B", "C", "D", "E", "F"]

AUTH_MODES: tuple[AuthMode, ...] = ("cimd_oauth", "token_header")
SOURCE_RELIABILITIES: tuple[SourceReliability, ...] = ("A", "B", "C", "D", "E", "F")

# Closed generic verb set: a provider-branded or free-form tool name cannot pass
# the allowlist, so provider vocabulary stays out of the domain.
GENERIC_TOOL_RE = re.compile(r"^(list|get|search|fetch|read)_[a-z][a-z0-9_]{0,40}$")
MAX_TOOL_ALLOWLIST = 32
MAX_URL_LENGTH = 2048
MAX_SECRET_REF_LENGTH = 300
MAX_SYNC_SCHEDULE_LENGTH = 80


class McpSourceError(Exception):
    """Base class for MCP source failures; the message is server-log material."""


class McpSourceDisabledError(McpSourceError):
    """The source is disabled; no call may be made."""


class McpToolNotAllowedError(McpSourceError):
    """The requested tool is outside the configured allowlist."""


class McpAdapterUnavailableError(McpSourceError):
    """The source could not answer; retrying is a scheduler decision."""


@dataclass(frozen=True)
class McpSourceConfig:
    """One server-validated MCP source configuration for a single customer."""

    config_id: uuid.UUID
    customer_id: uuid.UUID
    url: str
    auth_mode: AuthMode
    auth_secret_ref: str
    tool_allowlist: tuple[str, ...]
    sync_schedule: str
    enabled: bool
    source_reliability: SourceReliability


class McpSourcePort(Protocol):
    """Lists and calls allowlisted tools; disabled means zero calls."""

    def list_tools(self, config: McpSourceConfig) -> tuple[str, ...]: ...

    def call_tool(
        self,
        config: McpSourceConfig,
        tool: str,
        args: Mapping[str, object],
    ) -> Mapping[str, object]: ...


def require_allowed_tool(config: McpSourceConfig, tool: str) -> None:
    """Refuse a tool before any adapter code runs."""
    if tool not in config.tool_allowlist:
        raise McpToolNotAllowedError(f"tool {tool!r} is outside the allowlist")


def require_enabled(config: McpSourceConfig) -> None:
    if not config.enabled:
        raise McpSourceDisabledError("the MCP source is disabled")


__all__ = [
    "AUTH_MODES",
    "GENERIC_TOOL_RE",
    "MAX_SECRET_REF_LENGTH",
    "MAX_SYNC_SCHEDULE_LENGTH",
    "MAX_TOOL_ALLOWLIST",
    "MAX_URL_LENGTH",
    "SOURCE_RELIABILITIES",
    "AuthMode",
    "McpAdapterUnavailableError",
    "McpSourceConfig",
    "McpSourceDisabledError",
    "McpSourceError",
    "McpSourcePort",
    "McpToolNotAllowedError",
    "SourceReliability",
    "require_allowed_tool",
    "require_enabled",
]
