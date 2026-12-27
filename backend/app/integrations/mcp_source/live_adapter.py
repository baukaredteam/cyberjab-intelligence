"""M8-B live MCP source adapter: exactly one gated ``tools/call`` per cycle.

The control plane (M8-A) owns the flags, the destination allowlist, the query
taxonomy, timeouts, retries, rate limits and the audit row. This module only
turns an already-authorized :class:`EgressQueryWire` into one MCP JSON-RPC
request and normalizes the tool result for the feed port. It never re-pins the
URL and never reads a secret until ``connect`` runs; ``auth_secret_ref`` stays a
``vault://`` reference and the resolved value is never logged or serialized.
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from typing import Any, Protocol, cast

from app.integrations.mcp_source.config import VAULT_PREFIX
from app.integrations.mcp_source.egress_policy import EgressQueryWire
from app.integrations.mcp_source.port import (
    McpAdapterUnavailableError,
    McpSourceConfig,
    McpSourceError,
    McpSourcePort,
    McpToolNotAllowedError,
    require_allowed_tool,
    require_enabled,
)

MAX_MCP_RESPONSE_BYTES = 64 * 1024
MCP_PROTOCOL_VERSION = "2025-06-18"

SecretResolver = Callable[[str], str]
LiveCallRunner = Callable[[], Mapping[str, object] | None]


class TransportLike(Protocol):
    """The three-method transport shape ``run_egress`` drives."""

    def connect(self, timeout_ms: int) -> None: ...

    def call_tool(
        self, wire: EgressQueryWire, timeout_ms: int
    ) -> Mapping[str, object]: ...

    def close(self) -> None: ...


class LiveMcpTransport:
    """One MCP ``tools/call`` over HTTPS; no other request is ever sent.

    ``connect`` only resolves the Vault reference into an in-memory token. A
    missing resolver keeps the adapter inert on purpose: the live path cannot
    run until the owner wires the vault (gate G-3).
    """

    def __init__(
        self,
        *,
        destination_url: str,
        auth_mode: str,
        auth_secret_ref: str,
        secret_resolver: SecretResolver | None = None,
        opener: Callable[[urllib.request.Request, float], Any] | None = None,
    ) -> None:
        self._destination_url = destination_url
        self._auth_mode = auth_mode
        self._auth_secret_ref = auth_secret_ref
        self._secret_resolver = secret_resolver
        self._opener = opener or _open
        self._token: str | None = None

    def connect(self, timeout_ms: int) -> None:
        if self._auth_mode not in ("cimd_oauth", "token_header"):
            raise McpSourceError("auth mode is outside the closed set")
        if not self._auth_secret_ref.startswith(VAULT_PREFIX):
            raise McpSourceError("the secret is not a Vault reference")
        if self._secret_resolver is None:
            raise McpAdapterUnavailableError("no Vault resolver is configured")
        secret = self._secret_resolver(self._auth_secret_ref)
        if not secret:
            raise McpAdapterUnavailableError("the Vault reference resolved empty")
        if timeout_ms < 1:
            raise McpSourceError("timeout must be positive")
        self._token = secret

    def call_tool(
        self, wire: EgressQueryWire, timeout_ms: int
    ) -> Mapping[str, object]:
        if self._token is None:
            raise McpAdapterUnavailableError("the live transport is not connected")
        envelope = {
            # Service framing only: the id is an opaque correlation value and is
            # never derived from customer data.
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {
                "name": wire.name,
                "arguments": wire.arguments.model_dump(exclude_none=True),
            },
        }
        body = json.dumps(
            envelope, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
            "Authorization": f"Bearer {self._token}",
        }
        request = urllib.request.Request(
            self._destination_url, data=body, method="POST", headers=headers
        )
        try:
            with self._opener(request, timeout_ms / 1000.0) as response:
                status = int(getattr(response, "status", 200))
                raw = response.read(MAX_MCP_RESPONSE_BYTES + 1)
        except TimeoutError:
            raise
        except OSError as exc:
            raise McpAdapterUnavailableError("the MCP request failed") from exc
        if status >= 400:
            raise McpAdapterUnavailableError("the MCP source rejected the request")
        return _decode_tool_result(raw)

    def close(self) -> None:
        self._token = None


def _open(
    request: urllib.request.Request, timeout: float
) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)


def _json_payload(raw: bytes) -> object:
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except ValueError:
        # Streamable HTTP may answer as SSE; the JSON is on the ``data:`` line.
        for line in reversed(text.splitlines()):
            if line.startswith("data:"):
                try:
                    return json.loads(line[len("data:") :].strip())
                except ValueError:
                    continue
        raise McpAdapterUnavailableError("the MCP response is not JSON") from None


def _decode_tool_result(raw: bytes) -> Mapping[str, object]:
    if len(raw) > MAX_MCP_RESPONSE_BYTES:
        # Let the control plane measure and report ``response_too_large`` without
        # holding an unbounded body in memory.
        return {"items": [raw[:MAX_MCP_RESPONSE_BYTES].decode("utf-8", "replace")]}
    payload = _json_payload(raw)
    if not isinstance(payload, Mapping):
        raise McpAdapterUnavailableError("the MCP response is not an object")
    if "error" in payload:
        raise McpAdapterUnavailableError("the MCP source returned a JSON-RPC error")
    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise McpAdapterUnavailableError("the MCP response has no result object")
    if result.get("isError") is True:
        raise McpAdapterUnavailableError("the MCP tool reported an error")
    structured = result.get("structuredContent")
    if isinstance(structured, Mapping):
        return {str(key): value for key, value in structured.items()}
    content = result.get("content")
    if isinstance(content, list):
        parts = [
            part["text"]
            for part in content
            if isinstance(part, Mapping) and isinstance(part.get("text"), str)
        ]
        decoded: object = None
        if parts:
            try:
                decoded = json.loads("".join(cast(list[str], parts)))
            except ValueError:
                decoded = None
        if isinstance(decoded, Mapping):
            return {str(key): value for key, value in decoded.items()}
        if isinstance(decoded, list):
            return {"items": decoded}
    raise McpAdapterUnavailableError("the MCP tool result has no object payload")


class CapturingTransport:
    """Record the last tool response while delegating to the real transport."""

    def __init__(
        self, inner: TransportLike, sink: list[Mapping[str, object]]
    ) -> None:
        self._inner = inner
        self._sink = sink

    def connect(self, timeout_ms: int) -> None:
        self._inner.connect(timeout_ms)

    def call_tool(
        self, wire: EgressQueryWire, timeout_ms: int
    ) -> Mapping[str, object]:
        response = self._inner.call_tool(wire, timeout_ms)
        self._sink.append(dict(response))
        return response

    def close(self) -> None:
        self._inner.close()


class LiveMcpSourcePort(McpSourcePort):
    """``McpSourcePort`` that runs one gated cycle and returns its response.

    ``runner`` is supplied by ``live_fetch``: it calls M8-A's ``run_egress`` so
    the flags, allowlist, retry and audit stay in the frozen control plane. A
    caller cannot widen the outbound payload: only the server-side query terms
    built by A's ``authorize`` ever leave.
    """

    def __init__(
        self,
        config: McpSourceConfig,
        *,
        tool: str,
        runner: LiveCallRunner,
    ) -> None:
        require_allowed_tool(config, tool)
        self._config = config
        self._tool = tool
        self._runner = runner

    def list_tools(self, config: McpSourceConfig) -> tuple[str, ...]:
        require_enabled(config)
        if self._tool not in config.tool_allowlist:
            raise McpToolNotAllowedError("the configured tool left the allowlist")
        return (self._tool,)

    def call_tool(
        self,
        config: McpSourceConfig,
        tool: str,
        args: Mapping[str, object],
    ) -> Mapping[str, object]:
        require_enabled(config)
        require_allowed_tool(config, tool)
        if tool != self._tool:
            raise McpToolNotAllowedError("only the configured tool may be called")
        if args:
            raise McpSourceError("the live query is built server-side only")
        response = self._runner()
        return dict(response) if response is not None else {"items": []}


__all__ = [
    "MAX_MCP_RESPONSE_BYTES",
    "MCP_PROTOCOL_VERSION",
    "CapturingTransport",
    "LiveCallRunner",
    "LiveMcpSourcePort",
    "LiveMcpTransport",
    "SecretResolver",
    "TransportLike",
]
