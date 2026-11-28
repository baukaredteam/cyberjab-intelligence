"""Stdlib-only Threadlinqs MCP adapter.

The transport callable is the only network boundary:

    transport(url: str, body: bytes, headers: dict, timeout: float)
        -> (status: int, headers: dict, body: bytes)

The default transport refuses redirects, environment proxies, non-https,
foreign hosts and oversized bodies. No secret is logged or written.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import http.client
import json
import math
import re
import ssl
import time
from typing import Any, Dict, Optional
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_ENDPOINT = "https://intel.threadlinqs.com/mcp"
PINNED_HOST = "intel.threadlinqs.com"
PINNED_PATH = "/mcp"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_RUN_BYTES = 5 * 1024 * 1024
MAX_RUN_SECONDS = 300.0
RETRY_PAUSE_LIMIT = 30.0
CALL_TIMEOUT_SECONDS = 30.0
REQUESTED_PROTOCOL = "2026-07-28"
SUPPORTED_PROTOCOLS = (
    "2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05",
)
TOOL_NAMES = (
    "status", "account", "search_threats", "resolve_entity", "get_threat",
    "search_iocs", "get_ioc", "get_detection", "get_actor", "get_entity", "get_cve",
)
ALLOWED_TOOLS = frozenset(TOOL_NAMES)

_THREAT_ID = re.compile(r"^TL-\d{4}-\d{4}$", re.IGNORECASE)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_THREAT_SECTIONS = frozenset({
    "overview", "description", "attribution", "assessment", "techniques", "iocs",
    "detections", "timeline", "remediation", "references", "tags", "updates", "flow",
    "similar", "defense", "enrichment", "infrastructure",
})
_CVE_SECTIONS = frozenset({
    "exploitation", "products", "references", "threats", "detections", "actors", "techniques",
})
_ACTOR_INCLUDE = frozenset({
    "threats", "techniques", "cves", "arsenal", "targets", "relationships", "attribution",
})
_IOC_INCLUDE = frozenset({"threats", "radius", "dns", "osint"})
_STATUS_INCLUDE = frozenset({
    "engines", "breakdown", "top", "changelog", "roadmap", "categories", "attribution",
    "enrichment", "flows",
})
_SEARCH_THREAT_FILTERS = frozenset({
    "q", "severity", "category", "actor", "nation", "malware", "tool", "campaign",
    "cve", "technique", "sector", "region", "product", "tag", "status", "motivation",
    "os", "since", "until", "mode", "limit", "cursor",
})
_SEARCH_IOC_KEYS = frozenset({"value", "match", "type", "source", "limit", "cursor"})


class ThreadlinqsError(Exception):
    """Normalized adapter or provider failure. Never contains request headers."""

    def __init__(self, code, message="", status=None, retryable=False,
                 retry_after_s=None, reset_at=None, challenge=None, details=None):
        self.code = code
        self.message = message
        self.status = status
        self.retryable = bool(retryable)
        self.retry_after_s = retry_after_s
        self.reset_at = reset_at
        self.challenge = challenge
        self.details = details or {}
        super().__init__(code)

    def __str__(self):
        return self.code + (": " + self.message if self.message else "")


@dataclass(frozen=True)
class ContractInfo:
    protocol_version: str
    server_name: Optional[str]
    server_version: Optional[str]
    raw: Dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    structured: Dict[str, Any]
    content: list
    text: str
    is_error: bool
    protocol_version: Optional[str] = None


def _redact(value, key):
    text = str(value)
    if key and key in text:
        text = text.replace(key, "[redacted]")
    return text


def _redact_value(value, key):
    if not key:
        return value
    if isinstance(value, str):
        return _redact(value, key)
    if isinstance(value, dict):
        return {name: _redact_value(item, key) for name, item in value.items()}
    if isinstance(value, list):
        return [_redact_value(item, key) for item in value]
    return value


def _require_string(arguments, name, maximum=500, required=True):
    value = arguments.get(name)
    if value is None:
        if required:
            raise ValueError("Missing argument: " + name)
        return None
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise ValueError("Invalid argument: " + name)
    return value.strip()


def _optional_string(arguments, name, maximum=500):
    value = arguments.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError("Invalid argument: " + name)
    return value


def _integer(arguments, name, maximum, default=None):
    value = arguments.get(name, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError("Invalid argument: " + name)
    return value


def _choice(arguments, name, allowed, required=False):
    value = arguments.get(name)
    if value is None:
        if required:
            raise ValueError("Missing argument: " + name)
        return None
    if value not in allowed:
        raise ValueError("Invalid argument: " + name)
    return value


def _string_list(arguments, name, allowed, maximum=None):
    value = arguments.get(name)
    if value is None:
        return None
    if not isinstance(value, list) or not value or (maximum and len(value) > maximum):
        raise ValueError("Invalid argument: " + name)
    if any(not isinstance(item, str) or item not in allowed for item in value):
        raise ValueError("Invalid argument: " + name)
    return list(value)


def _validate_threat_id(arguments):
    value = _require_string(arguments, "id", 64)
    if not _THREAT_ID.fullmatch(value):
        raise ValueError("Invalid threat id")
    return value


def _validate_cve_id(arguments):
    value = _require_string(arguments, "id", 32).upper()
    if not re.fullmatch(r"CVE-\d{4}-\d{4,7}", value):
        raise ValueError("Invalid CVE id")
    return value


def _no_arguments(arguments, allowed=()):
    unknown = set(arguments) - set(allowed)
    if unknown:
        raise ValueError("Unknown tool arguments")


def _check_unknown(arguments, allowed):
    unknown = set(arguments) - set(allowed)
    if unknown:
        raise ValueError("Unknown tool arguments")


class ThreadlinqsClient:
    def __init__(self, endpoint=DEFAULT_ENDPOINT, api_key=None, transport=None,
                 clock=None, sleeper=None, max_calls=None,
                 max_run_seconds=MAX_RUN_SECONDS, max_run_bytes=MAX_RUN_BYTES):
        self.endpoint = endpoint
        self._api_key = api_key or None
        self._transport = transport or UrllibTransport()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._sleeper = sleeper or time.sleep
        self.max_calls = max_calls
        self.max_run_seconds = max_run_seconds
        self.max_run_bytes = max_run_bytes
        self._request_id = 0
        self._started = None
        self.protocol_version = None
        self.server_info = {}
        self.calls_made = 0
        self.bytes_received = 0

    def now(self):
        return self._clock()

    def _redact_error(self, error):
        error.message = _redact(error.message, self._api_key)
        if error.challenge is not None:
            error.challenge = _redact(error.challenge, self._api_key)
        error.details = _redact_value(error.details, self._api_key)
        return error

    def initialize(self):
        try:
            result = self._request("initialize", {
                "protocolVersion": REQUESTED_PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "cyberjab-m3", "version": "1.0"},
            }, authenticate=False)
            if not isinstance(result, dict):
                raise ThreadlinqsError("FAILED_CONTRACT", "Initialize result is not an object")
            protocol = result.get("protocolVersion")
            if protocol not in SUPPORTED_PROTOCOLS:
                raise ThreadlinqsError("FAILED_CONTRACT", "Unsupported protocol version")
        except ThreadlinqsError as error:
            raise self._redact_error(error) from None
        server = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        self.protocol_version = protocol
        self.server_info = server
        return ContractInfo(protocol, server.get("name"), server.get("version"), result)

    def list_tools(self):
        try:
            return self._request("tools/list", {}, authenticate=True)
        except ThreadlinqsError as error:
            raise self._redact_error(error) from None

    def call_tool(self, name, arguments=None):
        if name not in ALLOWED_TOOLS:
            raise ValueError("Tool not allowed: " + str(name))
        arguments = dict(arguments or {})
        validator = _VALIDATORS[name]
        validator(arguments)
        attempt = 0
        while True:
            try:
                result = self._request("tools/call", {"name": name, "arguments": arguments},
                                       authenticate=True)
                if not isinstance(result, dict):
                    raise ThreadlinqsError("FAILED_CONTRACT", "Tool result is not an object")
                structured = result.get("structuredContent")
                if structured is None:
                    structured = {}
                if not isinstance(structured, dict):
                    raise ThreadlinqsError("FAILED_CONTRACT", "structuredContent is not an object")
                error = structured.get("error")
                if result.get("isError") or error is not None:
                    raise _tool_error(error, result)
                break
            except ThreadlinqsError as error:
                self._redact_error(error)
                if attempt == 0 and error.retryable:
                    attempt = 1
                    delay = min(max(_retry_delay(error.retry_after_s), 0.0), RETRY_PAUSE_LIMIT)
                    if self._remaining_seconds() <= delay:
                        raise ThreadlinqsError(
                            "RUN_DEADLINE_EXCEEDED", "Import run deadline exceeded") from None
                    self._sleeper(delay)
                    continue
                raise
        content = result.get("content") if isinstance(result.get("content"), list) else []
        text = ""
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                text = item["text"]
                break
        return ToolResult(structured, content, text, False, self.protocol_version)

    # -- transport boundary -------------------------------------------------

    def _validate_endpoint(self):
        try:
            parts = urllib.parse.urlsplit(self.endpoint)
            port = parts.port
        except (TypeError, ValueError) as error:
            raise ThreadlinqsError("FAILED_CONTRACT", "Invalid provider endpoint") from error
        if (parts.scheme != "https" or parts.hostname != PINNED_HOST or
                parts.path != PINNED_PATH or parts.username or parts.password or
                parts.query or parts.fragment or port not in (None, 443)):
            raise ThreadlinqsError("FAILED_CONTRACT", "Provider endpoint is not pinned")

    def _remaining_seconds(self):
        if self._started is None:
            return self.max_run_seconds
        return self.max_run_seconds - (self._clock() - self._started).total_seconds()

    def _check_run_limits(self, counted):
        now = self._clock()
        if self._started is None:
            self._started = now
        elif (now - self._started).total_seconds() >= self.max_run_seconds:
            raise ThreadlinqsError("RUN_DEADLINE_EXCEEDED", "Import run deadline exceeded")
        if counted and self.max_calls is not None and self.calls_made >= self.max_calls:
            raise ThreadlinqsError("MAX_CALLS", "Tool call limit reached")

    def _request(self, method, params, authenticate):
        try:
            return self._request_impl(method, params, authenticate)
        except ThreadlinqsError as error:
            raise self._redact_error(error) from None

    def _request_impl(self, method, params, authenticate):
        self._validate_endpoint()
        counted = method == "tools/call"
        self._check_run_limits(counted)
        self._request_id += 1
        request_id = self._request_id
        body = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method,
                           "params": params}, separators=(",", ":")).encode("utf-8")
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "User-Agent": "cyberjab-m3/1.0",
        }
        if authenticate and self._api_key:
            headers["Authorization"] = "Bearer " + self._api_key
        if counted:
            self.calls_made += 1
        try:
            status, response_headers, payload = self._transport(
                self.endpoint, body, headers, CALL_TIMEOUT_SECONDS)
        except ThreadlinqsError:
            raise
        except (TimeoutError, urllib.error.URLError, ConnectionError, OSError,
                http.client.HTTPException) as error:
            raise ThreadlinqsError("TRANSPORT_ERROR", "Provider connection failed",
                                   retryable=True) from None
        response_headers = {str(key).lower(): value for key, value in dict(response_headers).items()}
        payload = payload or b""
        self.bytes_received += len(payload)
        if self.bytes_received > self.max_run_bytes:
            raise ThreadlinqsError("FAILED_RESPONSE_TOO_LARGE", "Run response budget exceeded")
        if status == 401:
            raise ThreadlinqsError("REFUSED_AUTH", "Authentication refused", status=status,
                                   challenge=response_headers.get("www-authenticate"))
        if status == 403:
            raise ThreadlinqsError("REFUSED_TIER", "Access tier refused", status=status)
        if status == 429:
            retry_after = _retry_after(response_headers.get("retry-after"))
            raise ThreadlinqsError("RATE_LIMITED", "Provider rate limit", status=status,
                                   retryable=True, retry_after_s=retry_after)
        if 500 <= status <= 599:
            raise ThreadlinqsError("TRANSPORT_ERROR", "Provider server error", status=status,
                                   retryable=True)
        if status != 200:
            raise ThreadlinqsError("FAILED_CONTRACT", "Unexpected HTTP status", status=status)
        if len(payload or b"") > MAX_RESPONSE_BYTES:
            raise ThreadlinqsError("FAILED_RESPONSE_TOO_LARGE", "Provider response too large")
        content_type = str(response_headers.get("content-type", "")).split(";")[0].strip().lower()
        if content_type not in ("application/json", "text/event-stream"):
            raise ThreadlinqsError("FAILED_CONTRACT", "Unsupported response content type")
        envelope = _parse_body(payload or b"", content_type, request_id)
        if not isinstance(envelope, dict) or envelope.get("jsonrpc") != "2.0":
            raise ThreadlinqsError("FAILED_CONTRACT", "Invalid JSON-RPC envelope")
        if envelope.get("id") != request_id:
            raise ThreadlinqsError("FAILED_CONTRACT", "JSON-RPC id mismatch")
        if "error" in envelope and "result" not in envelope:
            raise _jsonrpc_error(envelope.get("error"))
        if "result" not in envelope:
            raise ThreadlinqsError("FAILED_CONTRACT", "JSON-RPC result missing")
        return envelope["result"]


def _retry_after(value):
    if value is None:
        return None
    try:
        return max(0.0, float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _retry_delay(value):
    """Bounded delay from an untrusted provider value; unusable means 1 s."""
    if isinstance(value, bool) or value is None:
        return 1.0
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return 1.0
    if not isinstance(value, (int, float)):
        return 1.0
    try:
        delay = float(value)
    except OverflowError:
        return 1.0
    return delay if math.isfinite(delay) else 1.0


def _jsonrpc_error(error):
    if not isinstance(error, dict):
        return ThreadlinqsError("FAILED_CONTRACT", "Invalid JSON-RPC error")
    code = error.get("code")
    message = _redact(error.get("message", ""), None)[:300]
    if code == -32001:
        return ThreadlinqsError("REFUSED_AUTH", "Authentication refused")
    if code == -32002:
        return ThreadlinqsError("REFUSED_TIER", "Required tier unavailable")
    return ThreadlinqsError("FAILED_CONTRACT", message or "JSON-RPC error")


def _tool_error(error, result):
    if isinstance(error, str):
        code = error
        message = ""
        details = {}
        retryable = False
        retry_after = None
        reset_at = None
    elif isinstance(error, dict):
        code = error.get("code")
        message = _redact(error.get("message", ""), None)[:300]
        details = error.get("details") if isinstance(error.get("details"), dict) else {}
        raw_retryable = error.get("retryable")
        if raw_retryable is None:
            retryable = False
        elif isinstance(raw_retryable, bool):
            retryable = raw_retryable
        else:
            retryable = None
        retry_after = error.get("retry_after_s")
        reset_at = error.get("reset_at") or details.get("reset_at")
    else:
        return ThreadlinqsError("FAILED_CONTRACT", "Unrecognized provider error")
    if not isinstance(code, str) or not code:
        return ThreadlinqsError("FAILED_CONTRACT", "Unrecognized provider error code")
    if code == "credits_required":
        return ThreadlinqsError("REFUSED_BUDGET", message or "TL Creds required",
                                reset_at=reset_at, details=details)
    if code == "api_cap_reached":
        return ThreadlinqsError("REFUSED_BUDGET", message or "Daily cap reached",
                                retry_after_s=retry_after, reset_at=reset_at, details=details)
    if code in ("free_mcp_tool_excluded", "free_mcp_limit_reached"):
        return ThreadlinqsError("REFUSED_PLAN", message or "Plan does not include this call",
                                details=details)
    if code == "confirmation_required":
        return ThreadlinqsError("REFUSED_CONFIRMATION", message or "Spend confirmation required",
                                details=details)
    if code == "tier_required":
        return ThreadlinqsError("REFUSED_TIER", message or "Required tier unavailable",
                                details=details)
    if code == "unauthenticated":
        return ThreadlinqsError("REFUSED_AUTH", message or "Authentication refused")
    if code == "not_found":
        return ThreadlinqsError("NOT_FOUND", message or "Object not found", details=details)
    if code == "invalid_argument":
        return ThreadlinqsError("FAILED_CONTRACT", message or "Invalid provider argument",
                                details=details)
    if code == "rate_limited":
        return ThreadlinqsError("RATE_LIMITED", message or "Provider rate limit",
                                retryable=True, retry_after_s=retry_after, details=details)
    if code == "upstream_overloaded":
        return ThreadlinqsError("UPSTREAM_OVERLOADED", message or "Provider overloaded",
                                retryable=True, retry_after_s=retry_after, details=details)
    if retryable is None:
        return ThreadlinqsError("FAILED_CONTRACT", "Invalid retryable flag", details=details)
    if retryable:
        return ThreadlinqsError("TRANSIENT_ERROR", message or "Transient provider error",
                                retryable=True, retry_after_s=retry_after, details=details)
    return ThreadlinqsError("FAILED_CONTRACT", message or "Unrecognized provider error",
                            details=details)


def _parse_body(payload, content_type, request_id):
    try:
        text = payload.decode("utf-8", "strict")
    except UnicodeDecodeError as error:
        raise ThreadlinqsError("FAILED_CONTRACT", "Malformed response encoding") from error
    if content_type == "application/json":
        try:
            return json.loads(text)
        except (TypeError, ValueError) as error:
            raise ThreadlinqsError("FAILED_CONTRACT", "Malformed JSON response") from error
    events = []
    data_lines = []
    for line in text.splitlines():
        line = line.rstrip("\r")
        if line.startswith(":"):
            continue
        if not line:
            if data_lines:
                events.append("\n".join(data_lines))
                data_lines = []
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        events.append("\n".join(data_lines))
    if not events:
        raise ThreadlinqsError("FAILED_CONTRACT", "Empty SSE response")
    parsed = []
    for event in events:
        try:
            parsed.append(json.loads(event))
        except (TypeError, ValueError) as error:
            raise ThreadlinqsError("FAILED_CONTRACT", "Malformed SSE response") from error
    for item in parsed:
        if isinstance(item, dict) and item.get("id") == request_id:
            return item
    return parsed[-1]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UrllibTransport:
    """Default network boundary: fixed host, no proxy, no redirect, capped read."""

    def __call__(self, url, body, headers, timeout):
        context = ssl.create_default_context()
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirect(),
            urllib.request.HTTPSHandler(context=context),
        )
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            response = opener.open(request, timeout=timeout)
            status = response.status
            response_headers = dict(response.headers.items())
            payload = _read_capped(response)
        except urllib.error.HTTPError as error:
            status = error.code
            response_headers = dict(error.headers.items()) if error.headers else {}
            payload = _read_capped(error)
        return status, response_headers, payload


def _read_capped(stream):
    chunks = []
    total = 0
    while True:
        chunk = stream.read(min(65536, MAX_RESPONSE_BYTES + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            return b"x" * (MAX_RESPONSE_BYTES + 1)
    return b"".join(chunks)


def _validate_status(arguments):
    _check_unknown(arguments, {"include"})
    _string_list(arguments, "include", _STATUS_INCLUDE, 9)


def _validate_account(arguments):
    _no_arguments(arguments)


def _validate_search_threats(arguments):
    _check_unknown(arguments, _SEARCH_THREAT_FILTERS)
    for name in ("q", "category", "actor", "nation", "malware", "tool", "campaign", "cve",
                 "technique", "sector", "region", "product", "tag", "status", "motivation",
                 "os", "cursor"):
        _optional_string(arguments, name, 500)
    _choice(arguments, "severity", {"critical", "high", "medium", "low"})
    _choice(arguments, "mode", {"keyword"}, required=False)
    for name in ("since", "until"):
        value = arguments.get(name)
        if value is not None and (not isinstance(value, str) or not _DATE.fullmatch(value)):
            raise ValueError("Invalid argument: " + name)
    _integer(arguments, "limit", 50, 10)


def _validate_resolve_entity(arguments):
    _check_unknown(arguments, {"name", "type", "aliases"})
    _require_string(arguments, "name", 200)
    _choice(arguments, "type", {"actor", "malware", "tool", "sector", "region",
                                "technique", "campaign"})
    if "aliases" in arguments and not isinstance(arguments["aliases"], bool):
        raise ValueError("Invalid argument: aliases")


def _validate_get_threat(arguments):
    _check_unknown(arguments, {"id", "sections", "limit"})
    _validate_threat_id(arguments)
    _string_list(arguments, "sections", _THREAT_SECTIONS, 17)
    _integer(arguments, "limit", 100, 15)


def _validate_search_iocs(arguments):
    _check_unknown(arguments, _SEARCH_IOC_KEYS)
    _require_string(arguments, "value", 2048)
    _choice(arguments, "match", {"prefix", "exact", "substring"})
    _optional_string(arguments, "type", 40)
    _choice(arguments, "source", {"corpus"})
    _integer(arguments, "limit", 100, 15)
    _optional_string(arguments, "cursor", 500)


def _validate_get_ioc(arguments):
    _check_unknown(arguments, {"value", "include", "depth", "limit"})
    _require_string(arguments, "value", 2048)
    _string_list(arguments, "include", _IOC_INCLUDE, 4)
    _integer(arguments, "depth", 3, 3)
    _integer(arguments, "limit", 50, 10)


def _validate_get_detection(arguments):
    _check_unknown(arguments, {"id", "format"})
    _require_string(arguments, "id", 64)
    _choice(arguments, "format", {"spl", "kql", "sigma", "cql", "all"})


def _validate_get_actor(arguments):
    _check_unknown(arguments, {"name", "include", "limit"})
    _require_string(arguments, "name", 200)
    _string_list(arguments, "include", _ACTOR_INCLUDE, 7)
    _integer(arguments, "limit", 50, 10)


def _validate_get_entity(arguments):
    _check_unknown(arguments, {"kind", "name", "limit"})
    _choice(arguments, "kind", {"malware", "tool", "campaign"}, required=True)
    _require_string(arguments, "name", 200)
    _integer(arguments, "limit", 40, 10)


def _validate_get_cve(arguments):
    _check_unknown(arguments, {"id", "sections", "limit"})
    _validate_cve_id(arguments)
    _string_list(arguments, "sections", _CVE_SECTIONS, 7)
    _integer(arguments, "limit", 30, 8)


_VALIDATORS = {
    "status": _validate_status,
    "account": _validate_account,
    "search_threats": _validate_search_threats,
    "resolve_entity": _validate_resolve_entity,
    "get_threat": _validate_get_threat,
    "search_iocs": _validate_search_iocs,
    "get_ioc": _validate_get_ioc,
    "get_detection": _validate_get_detection,
    "get_actor": _validate_get_actor,
    "get_entity": _validate_get_entity,
    "get_cve": _validate_get_cve,
}
