"""V3-01 discovery preflight for the Threadlinqs Intelligence MCP server.

Read-only operator probe: resolves the Bearer key from Vault KV v2 or, when
``--secret-ref`` is omitted, from the discovery-only ``THREADLINQS_API_KEY``
override; an explicit ``--secret-ref`` always wins over the environment key.
It then runs exactly the MCP handshake ``initialize`` -> optional
``notifications/initialized`` (only when the server issued ``Mcp-Session-Id``)
-> ``tools/list``. It never calls ``tools/call`` and writes only HTTP statuses,
tool names and the sanitized inputSchema of ``search_threats``/``get_threat`` -
never headers or the token.

Exit codes:
  0  tools/list succeeded, lists ``search_threats`` and its schema has ``q``
  1  configuration, network, HTTP or protocol failure
  2  ``THREADLINQS_DISCOVERY`` is not enabled (no network touched)
  3  tools/list succeeded but does not list ``search_threats``
  4  the server rejected the credential (-32001/-32002 or HTTP 401/403) -> STOP
  5  ``search_threats`` lacks ``inputSchema.properties.q`` -> STOP / NEEDS INPUT
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.integrations.vault_reader import VaultReadError, VaultSecretResolver  # noqa: E402
from app.integrations.vault_writer import (  # noqa: E402
    VaultConfigError,
    VaultSettings,
    VaultTransport,
    load_vault_settings,
)

DISCOVERY_FLAG_ENV = "THREADLINQS_DISCOVERY"
API_KEY_ENV = "THREADLINQS_API_KEY"
MCP_URL = "https://intel.threadlinqs.com/mcp"
PROTOCOL_VERSION = "2025-06-18"
DEFAULT_SECRET_REF = "vault://cyberjab/threadlinqs/mcp"
REQUEST_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 1024 * 1024
ENABLED_VALUES = frozenset({"1", "true", "yes", "on"})
REQUIRED_TOOL = "search_threats"
INSPECTED_TOOLS = ("search_threats", "get_threat")
HTTP_OK_FLOOR = 200
HTTP_OK_CEILING = 300
AUTH_REJECTED_HTTP = frozenset({401, 403})
AUTH_REJECTED_RPC_CODES = frozenset({-32001, -32002})
REDACTED_SCHEMA_KEYS = frozenset({"description", "examples"})
CLIENT_INFO = {"name": "cyberjab-v3-01-discovery", "version": "0.1.0"}
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_DISABLED = 2
EXIT_MISSING_TOOL = 3
EXIT_AUTH_REJECTED = 4
EXIT_NEEDS_INPUT = 5

Opener = Callable[[urllib.request.Request, float], Any]


class _DiscoveryFailure(RuntimeError):
    """A configuration or protocol failure; the message never holds a secret."""

    def __init__(self, message: str, *, exit_code: int = EXIT_FAILED) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never re-send the Bearer header to another location."""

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


class _HttpErrorResponse:
    """Response-shaped view over ``HTTPError`` so statuses stay plain data."""

    def __init__(self, error: urllib.error.HTTPError) -> None:
        self._error = error
        self.status = int(error.code)
        self.headers = error.headers
        self._body = error.read(MAX_RESPONSE_BYTES + 1)

    def read(self, amount: int | None = None) -> bytes:
        if amount is None:
            return self._body
        return self._body[:amount]

    def __enter__(self) -> _HttpErrorResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        self._error.close()
        return False


def _default_opener() -> Opener:
    opener = urllib.request.build_opener(_NoRedirectHandler())

    def _open(request: urllib.request.Request, timeout: float) -> Any:
        try:
            return opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            return _HttpErrorResponse(exc)

    return _open


def _is_enabled(environ: Mapping[str, str]) -> bool:
    return environ.get(DISCOVERY_FLAG_ENV, "").strip().lower() in ENABLED_VALUES


def _resolve_vault_token(
    secret_ref: str,
    environ: Mapping[str, str],
    vault_transport: VaultTransport | None,
) -> str:
    try:
        settings: VaultSettings | None = load_vault_settings(environ)
    except VaultConfigError as exc:
        raise _DiscoveryFailure(f"Vault configuration is invalid: {exc}") from None
    if settings is None:
        raise _DiscoveryFailure(
            "Vault settings are incomplete (VAULT_ADDR/VAULT_TOKEN/"
            "VAULT_HOST_ALLOWLIST/VAULT_KV_MOUNTS)"
        )
    resolver = VaultSecretResolver(settings, transport=vault_transport)
    try:
        return resolver(secret_ref)
    except VaultReadError as exc:
        raise _DiscoveryFailure(str(exc)) from None


def _resolve_token(
    secret_ref: str | None,
    environ: Mapping[str, str],
    vault_transport: VaultTransport | None,
) -> str:
    if secret_ref is not None:
        return _resolve_vault_token(secret_ref, environ, vault_transport)
    api_key = environ.get(API_KEY_ENV, "").strip()
    if api_key:
        return api_key
    return _resolve_vault_token(DEFAULT_SECRET_REF, environ, vault_transport)


def _header_get(headers: object, name: str) -> str | None:
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return None
    value: object = getter(name)
    if value is None and isinstance(headers, Mapping):
        lowered = name.lower()
        for key, candidate in headers.items():
            if str(key).lower() == lowered:
                value = candidate
                break
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _post(
    opener: Opener,
    payload: Mapping[str, object],
    *,
    token: str,
    session_id: str | None,
) -> tuple[int, bytes, str | None]:
    body = json.dumps(
        payload, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "Authorization": f"Bearer {token}",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    request = urllib.request.Request(MCP_URL, data=body, method="POST", headers=headers)
    with opener(request, REQUEST_TIMEOUT_SECONDS) as response:
        status = int(getattr(response, "status", 200))
        raw = bytes(response.read(MAX_RESPONSE_BYTES + 1))
        issued_session = _header_get(getattr(response, "headers", None), "Mcp-Session-Id")
    if len(raw) > MAX_RESPONSE_BYTES:
        raise _DiscoveryFailure("MCP response exceeds the size limit")
    return status, raw, issued_session


def _decode_json(raw: bytes) -> dict[str, object]:
    text = raw.decode("utf-8", errors="replace")
    try:
        payload: object = json.loads(text)
    except ValueError:
        payload = None
        for line in reversed(text.splitlines()):
            if not line.startswith("data:"):
                continue
            try:
                payload = json.loads(line[len("data:") :].strip())
            except ValueError:
                continue
            break
        if payload is None:
            raise _DiscoveryFailure("MCP response is not JSON") from None
    if not isinstance(payload, dict):
        raise _DiscoveryFailure("MCP response is not a JSON object")
    return {str(key): value for key, value in payload.items()}


def _check_rpc_error(payload: Mapping[str, object], step: str) -> None:
    if "error" not in payload:
        return
    error = payload.get("error")
    code = error.get("code") if isinstance(error, Mapping) else None
    if isinstance(code, int) and code in AUTH_REJECTED_RPC_CODES:
        raise _DiscoveryFailure(
            f"STOP: {step} rejected the Bearer credential (JSON-RPC {code})"
            " -> NEEDS INPUT",
            exit_code=EXIT_AUTH_REJECTED,
        )
    label = str(code) if isinstance(code, int) else "unknown"
    raise _DiscoveryFailure(f"MCP {step} returned JSON-RPC error {label}")


def _sanitize_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            str(key): _sanitize_value(item)
            for key, item in value.items()
            if str(key) not in REDACTED_SCHEMA_KEYS
        }
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _sanitize_schema(schema: object) -> dict[str, object]:
    if not isinstance(schema, Mapping):
        return {"properties": {}}
    sanitized = _sanitize_value(schema)
    assert isinstance(sanitized, dict)
    return sanitized


def _new_result() -> dict[str, object]:
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "statuses": {
            "initialize": None,
            "notifications/initialized": None,
            "tools/list": None,
        },
        "sessionIdPresent": False,
        "toolNames": [],
        "tools": {},
    }


def _status_or_raise(status: int, step: str) -> None:
    if status in AUTH_REJECTED_HTTP:
        raise _DiscoveryFailure(
            f"STOP: {step} rejected the Bearer credential (HTTP {status})"
            " -> NEEDS INPUT",
            exit_code=EXIT_AUTH_REJECTED,
        )
    if not HTTP_OK_FLOOR <= status < HTTP_OK_CEILING:
        raise _DiscoveryFailure(f"MCP {step} returned HTTP {status}")


def _discover(token: str, *, opener: Opener, result: dict[str, object]) -> int:
    statuses = result["statuses"]
    assert isinstance(statuses, dict)
    session_id: str | None = None

    try:
        status, raw, issued_session = _post(
            opener,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": dict(CLIENT_INFO),
                },
            },
            token=token,
            session_id=None,
        )
    except (OSError, http.client.HTTPException):
        raise _DiscoveryFailure("MCP initialize failed: network error") from None
    statuses["initialize"] = status
    _status_or_raise(status, "initialize")
    initialize_payload = _decode_json(raw)
    _check_rpc_error(initialize_payload, "initialize")
    if not isinstance(initialize_payload.get("result"), dict):
        raise _DiscoveryFailure("MCP initialize response has no result object")
    session_id = issued_session
    result["sessionIdPresent"] = session_id is not None

    if session_id is not None:
        try:
            status, _raw, _issued = _post(
                opener,
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                token=token,
                session_id=session_id,
            )
        except (OSError, http.client.HTTPException):
            raise _DiscoveryFailure(
                "MCP notifications/initialized failed: network error"
            ) from None
        statuses["notifications/initialized"] = status
        _status_or_raise(status, "notifications/initialized")

    try:
        status, raw, _issued = _post(
            opener,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            token=token,
            session_id=session_id,
        )
    except (OSError, http.client.HTTPException):
        raise _DiscoveryFailure("MCP tools/list failed: network error") from None
    statuses["tools/list"] = status
    _status_or_raise(status, "tools/list")
    tools_payload = _decode_json(raw)
    _check_rpc_error(tools_payload, "tools/list")
    result_object = tools_payload.get("result")
    tools = result_object.get("tools") if isinstance(result_object, dict) else None
    if not isinstance(tools, list):
        raise _DiscoveryFailure("MCP tools/list response has no tools array")

    tool_names: list[str] = []
    schemas: dict[str, object] = {}
    for raw_tool in tools:
        if not isinstance(raw_tool, dict):
            continue
        name = raw_tool.get("name")
        if not isinstance(name, str) or not name:
            continue
        tool_names.append(name)
        if name in INSPECTED_TOOLS:
            schemas[name] = {
                "inputSchema": _sanitize_schema(raw_tool.get("inputSchema"))
            }
    result["toolNames"] = tool_names
    result["tools"] = schemas
    if REQUIRED_TOOL not in tool_names:
        return EXIT_MISSING_TOOL
    return EXIT_OK


def _search_threats_has_q(result: Mapping[str, object]) -> bool:
    tools = result.get("tools")
    if not isinstance(tools, Mapping):
        return False
    entry = tools.get(REQUIRED_TOOL)
    if not isinstance(entry, Mapping):
        return False
    schema = entry.get("inputSchema")
    if not isinstance(schema, Mapping):
        return False
    properties = schema.get("properties")
    return isinstance(properties, Mapping) and "q" in properties


def _write_output(path: str, result: Mapping[str, object]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _print_summary(result: Mapping[str, object], exit_code: int) -> None:
    statuses = result.get("statuses")
    names = result.get("toolNames")
    count = len(names) if isinstance(names, list) else 0
    print(
        f"exit={exit_code} statuses={json.dumps(statuses, sort_keys=True)} "
        f"sessionIdPresent={result.get('sessionIdPresent')} toolCount={count}"
    )
    if isinstance(names, list) and names:
        print("tools: " + ", ".join(str(name) for name in names))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="threadlinqs_discover.py",
        description=(
            "Read-only Threadlinqs MCP discovery (initialize -> optional "
            "notifications/initialized -> tools/list); never calls tools/call."
        ),
    )
    parser.add_argument(
        "--secret-ref",
        default=None,
        metavar="VAULT_REF",
        help=(
            "Vault KV v2 reference for the Threadlinqs key "
            f"(default when omitted: {DEFAULT_SECRET_REF}; an explicit value "
            "overrides THREADLINQS_API_KEY)."
        ),
    )
    parser.add_argument(
        "--out",
        default=None,
        metavar="PATH",
        help="Write the sanitized discovery JSON (statuses, names, schemas) to PATH.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    opener: Opener | None = None,
    vault_transport: VaultTransport | None = None,
) -> int:
    environment = os.environ if environ is None else environ
    args = build_parser().parse_args(argv)
    if not _is_enabled(environment):
        print(
            f"STOP: {DISCOVERY_FLAG_ENV} is not enabled "
            "(expected one of 1,true,yes,on)",
            file=sys.stderr,
        )
        return EXIT_DISABLED
    try:
        token = _resolve_token(args.secret_ref, environment, vault_transport)
    except _DiscoveryFailure as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code

    result = _new_result()
    try:
        exit_code = _discover(
            token, opener=opener or _default_opener(), result=result
        )
    except _DiscoveryFailure as exc:
        print(f"error: {exc}", file=sys.stderr)
        exit_code = exc.exit_code
    except (OSError, http.client.HTTPException) as exc:
        print(f"error: MCP request failed ({type(exc).__name__})", file=sys.stderr)
        exit_code = EXIT_FAILED

    if args.out:
        try:
            _write_output(args.out, result)
        except OSError as exc:
            print(f"error: cannot write --out ({type(exc).__name__})", file=sys.stderr)
            return EXIT_FAILED
    if exit_code == EXIT_OK and not _search_threats_has_q(result):
        print(
            "STOP: search_threats.inputSchema.properties.q is missing -> NEEDS INPUT",
            file=sys.stderr,
        )
        exit_code = EXIT_NEEDS_INPUT
    _print_summary(result, exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
