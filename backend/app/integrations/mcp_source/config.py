"""Server-side validation for a per-customer MCP source configuration.

These checks are the boundary the API depends on: a bad mode, a raw secret, a
plain-HTTP URL, a free-form tool name or an unbounded schedule is refused before
any row is written or any adapter is built.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Final
from urllib.parse import urlsplit

from app.integrations.mcp_source.port import (
    AUTH_MODES,
    GENERIC_TOOL_RE,
    MAX_SECRET_REF_LENGTH,
    MAX_SYNC_SCHEDULE_LENGTH,
    MAX_TOOL_ALLOWLIST,
    MAX_URL_LENGTH,
    SOURCE_RELIABILITIES,
)

VAULT_PREFIX = "vault://"
_INTERVAL_RE = re.compile(r"^interval:[1-9][0-9]{0,3}(s|m|h)$")
_CRON_FIELDS = 5
# Single-label internal suffixes and the classic metadata names. A public DNS
# name cannot end in these, so refusing them costs no legitimate source.
_INTERNAL_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".lan",
    ".corp",
    ".intranet",
)
_NUMERIC_HOST_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9.]+)$")


def _is_forbidden_host(host: str) -> bool:
    """Loopback, link-local, private, reserved and internal names are SSRF."""
    cleaned = host.rstrip(".").lower()
    if not cleaned:
        return True
    if cleaned == "localhost" or cleaned.endswith(_INTERNAL_SUFFIXES):
        return True
    try:
        address = ipaddress.ip_address(cleaned)
    except ValueError:
        # Decimal/hex integer forms (`2130706433`, `0x7f000001`) resolve to
        # loopback in browsers even though ipaddress refuses them.
        return bool(_NUMERIC_HOST_RE.fullmatch(cleaned))
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return not address.is_global


class McpConfigError(ValueError):
    """A configuration value that cannot be accepted."""


def validate_url(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_URL_LENGTH:
        raise McpConfigError("source url is empty or too long")
    parts = urlsplit(cleaned)
    if parts.scheme != "https" or not parts.hostname:
        raise McpConfigError("source url must be an absolute https url")
    if parts.username or parts.password:
        raise McpConfigError("source url must not embed credentials")
    if _is_forbidden_host(parts.hostname):
        raise McpConfigError(
            "source url must not target a loopback, link-local, private or "
            "internal host"
        )
    return cleaned


def validate_auth_mode(value: str) -> str:
    if value not in AUTH_MODES:
        raise McpConfigError("auth mode is outside cimd_oauth/token_header")
    return value


def validate_auth_secret_ref(value: str) -> str:
    cleaned = value.strip()
    if not cleaned.startswith(VAULT_PREFIX):
        raise McpConfigError("auth secret must be a Vault reference")
    if not cleaned[len(VAULT_PREFIX) :]:
        raise McpConfigError("auth secret reference has no path")
    if len(cleaned) > MAX_SECRET_REF_LENGTH:
        raise McpConfigError("auth secret reference is too long")
    return cleaned


def validate_tool_allowlist(values: Sequence[str]) -> tuple[str, ...]:
    if not values:
        raise McpConfigError("tool allowlist must not be empty")
    if len(values) > MAX_TOOL_ALLOWLIST:
        raise McpConfigError("tool allowlist is too long")
    cleaned: list[str] = []
    for value in values:
        name = value.strip()
        if not GENERIC_TOOL_RE.fullmatch(name):
            raise McpConfigError(
                "tool names must use the closed generic verb vocabulary"
            )
        if name in cleaned:
            raise McpConfigError("tool names must be unique")
        cleaned.append(name)
    return tuple(cleaned)


def validate_sync_schedule(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_SYNC_SCHEDULE_LENGTH:
        raise McpConfigError("sync schedule is empty or too long")
    if _INTERVAL_RE.fullmatch(cleaned):
        return cleaned
    fields = cleaned.split()
    if len(fields) != _CRON_FIELDS or any(not field for field in fields):
        raise McpConfigError("sync schedule must be a five-field cron or interval")
    return cleaned


def validate_source_reliability(value: str) -> str:
    if value not in SOURCE_RELIABILITIES:
        raise McpConfigError("source reliability must be one of A-F")
    return value


# Read-only Sigma/Splunk field vocabulary shared with the M10-05 AQL draft
# transpiler. Keys are compared case-insensitively; values are the canonical
# QRadar field names checked against the approved customer inventory.
KNOWN_SIGMA_TO_QRADAR_MAPPINGS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "CommandLine": "CommandLine",
        "Image": "Image",
        "ParentImage": "ParentImage",
        "ParentCommandLine": "ParentCommandLine",
        "ProcessId": "ProcessId",
        "ProcessGuid": "ProcessGuid",
        "ParentProcessId": "ParentProcessId",
        "EventID": "EventID",
        "EventCode": "EventID",
        "User": "Username",
        "Username": "Username",
        "TargetUserName": "Username",
        "SubjectUserName": "Username",
        "AccountName": "Username",
        "SourceIP": "SourceIP",
        "src_ip": "SourceIP",
        "DestinationIP": "DestinationIP",
        "dest_ip": "DestinationIP",
        "Computer": "Hostname",
        "ComputerName": "Hostname",
        "Hostname": "Hostname",
        "WorkstationName": "Hostname",
        "Domain": "Domain",
        "AccountDomain": "Domain",
        "DestinationPort": "DestinationPort",
        "dest_port": "DestinationPort",
        "SourcePort": "SourcePort",
        "src_port": "SourcePort",
        "Protocol": "Protocol",
        "TargetObject": "RegistryKey",
        "TargetObjectName": "RegistryKey",
        "Details": "RegistryValue",
        "QueryName": "DNSQuery",
        "QueryType": "DNSQueryType",
        "OriginalFileName": "OriginalFileName",
        "CurrentDirectory": "CurrentDirectory",
        "LogonType": "LogonType",
        "TargetLogonId": "LogonId",
        "SubjectLogonId": "LogonId",
        "IntegrityLevel": "IntegrityLevel",
    }
)


__all__ = [
    "KNOWN_SIGMA_TO_QRADAR_MAPPINGS",
    "VAULT_PREFIX",
    "McpConfigError",
    "validate_auth_mode",
    "validate_auth_secret_ref",
    "validate_source_reliability",
    "validate_sync_schedule",
    "validate_tool_allowlist",
    "validate_url",
]
