"""V3-01: VaultSecretResolver and the Threadlinqs discovery preflight.

Every test is socket-free: the Vault transport and the MCP opener are
in-memory fakes, and ``socket_guard`` fails on any real connection. No live
Vault, no live Threadlinqs request and no ``tools/call`` is ever issued.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import logging
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.integrations.vault_reader import (
    MAX_VAULT_RESPONSE_BYTES,
    VaultReadError,
    VaultSecretResolver,
)
from app.integrations.vault_writer import (
    VAULT_ADDR_ENV,
    VAULT_HOST_ALLOWLIST_ENV,
    VAULT_KV_MOUNTS_ENV,
    VAULT_TOKEN_ENV,
    VaultHttpResponse,
    VaultSettings,
    load_vault_settings,
)
from tests.m8_llm_spy import socket_guard

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND_DIR / "scripts" / "threadlinqs_discover.py"
MCP_URL = "https://intel.threadlinqs.com/mcp"
PROTOCOL_VERSION = "2025-06-18"
VAULT_REF = "vault://cyberjab/threadlinqs/mcp"
SECRET_VALUE = "tl_v301_SYNTHETIC_TOKEN_0123456789abcdef"
VAULT_TOKEN_VALUE = "hvs.v301-synthetic-vault-token"
SESSION_ID = "sess-v301-synthetic"
PROSE_CANARIES = (
    "PROSE-CANARY-search-tool-description-9f1a",
    "PROSE-CANARY-search-q-description-9f1a",
    "PROSE-CANARY-get-tool-description-9f1a",
    "PROSE-CANARY-get-id-description-9f1a",
    "PROSE-CANARY-hunt-tool-description-9f1a",
    "PROSE-CANARY-auth-error-message-9f1a",
)


@dataclass(frozen=True)
class _VaultCall:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None
    timeout_seconds: float


class _VaultSpy:
    """In-memory VaultTransport; never opens a socket."""

    def __init__(
        self,
        *,
        responses: Sequence[tuple[int, bytes]] | None = None,
        network_failures: int = 0,
    ) -> None:
        self.calls: list[_VaultCall] = []
        self._responses = list(responses) if responses is not None else []
        self._network_failures = network_failures

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
    ) -> VaultHttpResponse:
        self.calls.append(_VaultCall(method, url, dict(headers), body, timeout_seconds))
        if len(self.calls) <= self._network_failures:
            raise OSError("synthetic network failure")
        if not self._responses:
            return VaultHttpResponse(status_code=200, body=_kv_body(SECRET_VALUE))
        index = min(len(self.calls) - 1, len(self._responses) - 1)
        status_code, response_body = self._responses[index]
        return VaultHttpResponse(status_code=status_code, body=response_body)


class _ExceptionTransport:
    """Raises a scripted exception per call, then succeeds; never opens a socket."""

    def __init__(self, failures: Sequence[BaseException]) -> None:
        self.calls = 0
        self._failures = list(failures)

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
    ) -> VaultHttpResponse:
        index = self.calls
        self.calls += 1
        if index < len(self._failures):
            raise self._failures[index]
        return VaultHttpResponse(status_code=200, body=_kv_body(SECRET_VALUE))


def _kv_body(value: object) -> bytes:
    return json.dumps({"data": {"data": {"value": value}}}).encode("utf-8")


def _padded_kv_body(target_size: int) -> bytes:
    base = _kv_body(SECRET_VALUE)
    assert len(base) <= target_size
    return base + b" " * (target_size - len(base))


def _settings(**overrides: Any) -> VaultSettings:
    values: dict[str, Any] = {
        "addr": "https://vault.example.test",
        "host_allowlist": ("vault.example.test",),
        "mounts": ("cyberjab",),
        "token": VAULT_TOKEN_VALUE,
        "timeout_seconds": 2.0,
        "max_attempts": 3,
    }
    values.update(overrides)
    return VaultSettings(**values)


def test_resolver_gets_kv2_value_with_token_and_hides_value_and_token() -> None:
    spy = _VaultSpy()
    resolver = VaultSecretResolver(_settings(), transport=spy)
    with socket_guard():
        assert resolver(VAULT_REF) == SECRET_VALUE

    assert len(spy.calls) == 1
    call = spy.calls[0]
    assert call.method == "GET"
    assert call.url == "https://vault.example.test/v1/cyberjab/data/threadlinqs/mcp"
    assert call.headers["X-Vault-Token"] == VAULT_TOKEN_VALUE
    assert call.body is None
    assert call.timeout_seconds == 2.0
    for rendered in (repr(resolver), str(resolver)):
        assert SECRET_VALUE not in rendered
        assert VAULT_TOKEN_VALUE not in rendered


def test_resolver_accepts_settings_from_the_shared_loader() -> None:
    loaded = load_vault_settings(
        {
            VAULT_ADDR_ENV: "https://vault.example.test",
            VAULT_TOKEN_ENV: VAULT_TOKEN_VALUE,
            VAULT_HOST_ALLOWLIST_ENV: "vault.example.test",
            VAULT_KV_MOUNTS_ENV: "cyberjab",
        }
    )
    assert loaded is not None
    spy = _VaultSpy()
    assert VaultSecretResolver(loaded, transport=spy)(VAULT_REF) == SECRET_VALUE
    assert len(spy.calls) == 1


def test_resolver_maps_404_and_non_retryable_4xx_to_vault_read_error() -> None:
    for status in (404, 403):
        spy = _VaultSpy(responses=[(status, b"")])
        resolver = VaultSecretResolver(_settings(), transport=spy)
        with pytest.raises(VaultReadError) as error:
            resolver(VAULT_REF)
        assert error.value.ref == VAULT_REF
        assert error.value.status == status
        assert len(spy.calls) == 1
        rendered = f"{error.value!s} {error.value!r}"
        assert SECRET_VALUE not in rendered
        assert VAULT_TOKEN_VALUE not in rendered
        assert "404" in rendered or "403" in rendered


def test_resolver_rejects_redirect_status_without_following() -> None:
    spy = _VaultSpy(responses=[(302, b"")])
    with pytest.raises(VaultReadError) as error:
        VaultSecretResolver(_settings(), transport=spy)(VAULT_REF)
    assert error.value.status == 302
    assert len(spy.calls) == 1


@pytest.mark.parametrize(
    "body",
    [
        b"{}",
        b'{"data": {}}',
        b'{"data": {"data": {}}}',
        b'{"data": {"data": {"value": ""}}}',
        b'{"data": {"data": {"value": "   "}}}',
        b'{"data": {"data": {"value": 123}}}',
        b'{"data": {"data": {"value": null}}}',
        b"not json",
        b"\xff\xfe",
    ],
)
def test_resolver_rejects_missing_empty_or_malformed_value(body: bytes) -> None:
    spy = _VaultSpy(responses=[(200, body)])
    resolver = VaultSecretResolver(_settings(), transport=spy)
    with pytest.raises(VaultReadError) as error:
        resolver(VAULT_REF)
    assert error.value.ref == VAULT_REF
    assert error.value.status is None
    assert len(spy.calls) == 1
    assert SECRET_VALUE not in str(error.value)
    assert VAULT_TOKEN_VALUE not in str(error.value)


@pytest.mark.parametrize(
    "bad_ref",
    [
        "https://vault.example.test/cyberjab/x",
        "vault://",
        "vault://cyberjab/",
        "vault://cyberjab/threadlinqs/mcp with space",
        "vault://othermount/threadlinqs/mcp",
        "vault://cyberjab/" + "a" * 201,
    ],
)
def test_resolver_rejects_bad_ref_and_unknown_mount_before_network(
    bad_ref: str,
) -> None:
    spy = _VaultSpy()
    resolver = VaultSecretResolver(_settings(), transport=spy)
    with socket_guard(), pytest.raises(VaultReadError) as error:
        resolver(bad_ref)
    assert error.value.ref == bad_ref
    assert error.value.status == 422
    assert spy.calls == []
    assert SECRET_VALUE not in str(error.value)
    assert VAULT_TOKEN_VALUE not in str(error.value)


def test_resolver_retries_503_and_network_error_until_success() -> None:
    flaky = _VaultSpy(responses=[(503, b""), (200, _kv_body(SECRET_VALUE))])
    assert VaultSecretResolver(_settings(), transport=flaky)(VAULT_REF) == SECRET_VALUE
    assert len(flaky.calls) == 2

    rate_limited = _VaultSpy(responses=[(429, b""), (200, _kv_body(SECRET_VALUE))])
    assert (
        VaultSecretResolver(_settings(), transport=rate_limited)(VAULT_REF)
        == SECRET_VALUE
    )
    assert len(rate_limited.calls) == 2

    recovered = _VaultSpy(network_failures=1)
    assert VaultSecretResolver(_settings(), transport=recovered)(VAULT_REF) == SECRET_VALUE
    assert len(recovered.calls) == 2


def test_resolver_exhausts_max_attempts_on_5xx_429_and_network() -> None:
    exhausted = _VaultSpy(responses=[(503, b"")])
    with pytest.raises(VaultReadError) as error:
        VaultSecretResolver(_settings(max_attempts=3), transport=exhausted)(VAULT_REF)
    assert error.value.status == 503
    assert len(exhausted.calls) == 3

    bounded = _VaultSpy(responses=[(429, b"")])
    with pytest.raises(VaultReadError) as bounded_error:
        VaultSecretResolver(_settings(max_attempts=2), transport=bounded)(VAULT_REF)
    assert bounded_error.value.status == 429
    assert len(bounded.calls) == 2

    network = _VaultSpy(network_failures=3)
    with pytest.raises(VaultReadError) as network_error:
        VaultSecretResolver(_settings(max_attempts=3), transport=network)(VAULT_REF)
    assert network_error.value.status is None
    assert len(network.calls) == 3
    assert SECRET_VALUE not in str(network_error.value)
    assert VAULT_TOKEN_VALUE not in str(network_error.value)

    denied = _VaultSpy(responses=[(400, b"")])
    with pytest.raises(VaultReadError) as denied_error:
        VaultSecretResolver(_settings(max_attempts=3), transport=denied)(VAULT_REF)
    assert denied_error.value.status == 400
    assert len(denied.calls) == 1


def test_resolver_retries_partial_http_responses_and_connection_aborts() -> None:
    for failure in (
        http.client.IncompleteRead(b"partial-body"),
        http.client.BadStatusLine("garbage"),
        ConnectionResetError("synthetic reset"),
        TimeoutError("synthetic timeout"),
    ):
        failing = _ExceptionTransport([failure, failure, failure])
        with socket_guard(), pytest.raises(VaultReadError) as error:
            VaultSecretResolver(_settings(max_attempts=3), transport=failing)(VAULT_REF)
        assert error.value.ref == VAULT_REF
        assert error.value.status is None
        assert failing.calls == 3
        assert SECRET_VALUE not in str(error.value)
        assert VAULT_TOKEN_VALUE not in str(error.value)

    recovered = _ExceptionTransport(
        [http.client.IncompleteRead(b"partial"), http.client.BadStatusLine("bad")]
    )
    assert (
        VaultSecretResolver(_settings(max_attempts=3), transport=recovered)(VAULT_REF)
        == SECRET_VALUE
    )
    assert recovered.calls == 3


def test_stdlib_transport_retries_bad_status_line(monkeypatch: pytest.MonkeyPatch) -> None:
    class _BadStatusOpener:
        def __init__(self) -> None:
            self.calls = 0

        def open(self, request: urllib.request.Request, timeout: float) -> Any:
            self.calls += 1
            raise http.client.BadStatusLine("garbage")

    opener = _BadStatusOpener()
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: opener)
    with socket_guard(), pytest.raises(VaultReadError) as error:
        VaultSecretResolver(_settings(max_attempts=3))(VAULT_REF)
    assert error.value.status is None
    assert opener.calls == 3


def test_stdlib_transport_retries_incomplete_read_with_bounded_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    amounts: list[int | None] = []

    class _IncompleteResponse:
        status = 200

        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def read(self, amount: int | None = None) -> bytes:
            amounts.append(amount)
            raise http.client.IncompleteRead(b"partial-body")

        def __enter__(self) -> _IncompleteResponse:
            return self

        def __exit__(self, *exc_info: object) -> bool:
            return False

    class _Opener:
        def __init__(self) -> None:
            self.calls = 0

        def open(self, request: urllib.request.Request, timeout: float) -> _IncompleteResponse:
            self.calls += 1
            return _IncompleteResponse()

    opener = _Opener()
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: opener)
    with socket_guard(), pytest.raises(VaultReadError) as error:
        VaultSecretResolver(_settings(max_attempts=3))(VAULT_REF)
    assert error.value.status is None
    assert opener.calls == 3
    assert amounts == [MAX_VAULT_RESPONSE_BYTES + 1] * 3


def test_stdlib_transport_closes_http_error_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _TrackingBody:
        def __init__(self) -> None:
            self.closed = False

        def read(self, amount: int | None = None) -> bytes:
            return b""

        def close(self) -> None:
            self.closed = True

    body = _TrackingBody()
    calls: list[str] = []

    class _Opener:
        def open(self, request: urllib.request.Request, timeout: float) -> Any:
            calls.append(request.full_url)
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, body)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: _Opener())
    with socket_guard(), pytest.raises(VaultReadError) as error:
        VaultSecretResolver(_settings())(VAULT_REF)
    assert error.value.status == 404
    assert len(calls) == 1
    assert body.closed is True


def test_resolver_enforces_vault_response_size_limit() -> None:
    assert MAX_VAULT_RESPONSE_BYTES >= 8 * 1024
    for size in (
        len(_kv_body(SECRET_VALUE)),
        MAX_VAULT_RESPONSE_BYTES - 1,
        MAX_VAULT_RESPONSE_BYTES,
    ):
        spy = _VaultSpy(responses=[(200, _padded_kv_body(size))])
        assert VaultSecretResolver(_settings(), transport=spy)(VAULT_REF) == SECRET_VALUE
        assert len(spy.calls) == 1

    oversized = _VaultSpy(
        responses=[(200, _padded_kv_body(MAX_VAULT_RESPONSE_BYTES + 1))]
    )
    with socket_guard(), pytest.raises(VaultReadError) as error:
        VaultSecretResolver(_settings(max_attempts=3), transport=oversized)(VAULT_REF)
    assert error.value.ref == VAULT_REF
    assert error.value.status is None
    assert len(oversized.calls) == 1
    assert SECRET_VALUE not in str(error.value)
    assert VAULT_TOKEN_VALUE not in str(error.value)


def test_stdlib_transport_reads_at_most_limit_plus_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    amounts: list[int | None] = []
    body = _padded_kv_body(MAX_VAULT_RESPONSE_BYTES + 1)

    class _Response:
        status = 200

        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def read(self, amount: int | None = None) -> bytes:
            amounts.append(amount)
            assert amount is not None
            return body[:amount]

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *exc_info: object) -> bool:
            return False

    class _Opener:
        def open(self, request: urllib.request.Request, timeout: float) -> _Response:
            return _Response()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: _Opener())
    with socket_guard(), pytest.raises(VaultReadError) as error:
        VaultSecretResolver(_settings())(VAULT_REF)
    assert error.value.status is None
    assert amounts == [MAX_VAULT_RESPONSE_BYTES + 1]


def test_resolver_never_logs_secret_or_token(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        VaultSecretResolver(_settings(), transport=_VaultSpy())(VAULT_REF)
        failing = VaultSecretResolver(
            _settings(), transport=_VaultSpy(responses=[(500, SECRET_VALUE.encode())])
        )
        with pytest.raises(VaultReadError):
            failing(VAULT_REF)
    assert SECRET_VALUE not in caplog.text
    assert VAULT_TOKEN_VALUE not in caplog.text


@dataclass
class _McpResponse:
    status: int
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)

    def read(self, amount: int | None = None) -> bytes:
        if amount is None:
            return self.body
        return self.body[:amount]

    def __enter__(self) -> _McpResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


class _ReadFailureResponse:
    status = 200

    def __init__(self, failure: BaseException) -> None:
        self._failure = failure
        self.headers: dict[str, str] = {}

    def read(self, amount: int | None = None) -> bytes:
        raise self._failure

    def __enter__(self) -> _ReadFailureResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


class _Opener:
    """In-memory MCP opener recording every request; never opens a socket."""

    def __init__(
        self, responses: Sequence[_McpResponse | _ReadFailureResponse | Exception]
    ) -> None:
        self._responses = list(responses)
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def __call__(
        self, request: urllib.request.Request, timeout: float
    ) -> _McpResponse | _ReadFailureResponse:
        self.requests.append((request, timeout))
        response = self._responses[len(self.requests) - 1]
        if isinstance(response, Exception):
            raise response
        return response

    @property
    def methods(self) -> list[object]:
        return [_json_body(request).get("method") for request, _ in self.requests]

    @property
    def sent_headers(self) -> str:
        return json.dumps(
            [dict(request.header_items()) for request, _ in self.requests],
            sort_keys=True,
        )


def _json_body(request: urllib.request.Request) -> dict[str, Any]:
    raw = json.loads((request.data or b"{}").decode("utf-8"))
    assert isinstance(raw, dict)
    return raw


def _header(request: urllib.request.Request, name: str) -> str | None:
    lowered = name.lower()
    for key, value in request.header_items():
        if key.lower() == lowered:
            return str(value)
    return None


def _json_response(
    payload: Mapping[str, object],
    *,
    status: int = 200,
    headers: Mapping[str, str] | None = None,
) -> _McpResponse:
    merged = {"Content-Type": "application/json", **(dict(headers or {}))}
    return _McpResponse(
        status=status, body=json.dumps(payload).encode("utf-8"), headers=merged
    )


def _initialize_response(
    *, status: int = 200, headers: Mapping[str, str] | None = None
) -> _McpResponse:
    return _json_response(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "serverInfo": {"name": "threadlinqs", "version": "9.0.2"},
            },
        },
        status=status,
        headers=headers,
    )


def _tool(
    name: str,
    *,
    properties: Mapping[str, object],
    required: Sequence[str] | None = None,
    description: str = "",
) -> dict[str, object]:
    schema: dict[str, object] = {
        "type": "object",
        "properties": dict(properties),
        "additionalProperties": False,
    }
    if required is not None:
        schema["required"] = list(required)
    return {"name": name, "description": description, "inputSchema": schema}


def _tools() -> list[dict[str, object]]:
    return [
        _tool(
            "search_threats",
            properties={
                "q": {
                    "type": "string",
                    "description": PROSE_CANARIES[1],
                },
                "severity": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            description=PROSE_CANARIES[0],
        ),
        _tool(
            "get_threat",
            properties={
                "id": {"type": "string", "description": PROSE_CANARIES[3]},
                "sections": {"type": "array", "items": {"type": "string"}},
            },
            required=["id"],
            description=PROSE_CANARIES[2],
        ),
        _tool(
            "hunt",
            properties={"prompt": {"type": "string"}},
            description=PROSE_CANARIES[4],
        ),
    ]


def _tools_response(
    tools: Sequence[Mapping[str, object]] | None = None,
    *,
    headers: Mapping[str, str] | None = None,
) -> _McpResponse:
    selected = list(_tools() if tools is None else tools)
    return _json_response(
        {"jsonrpc": "2.0", "id": 2, "result": {"tools": selected}},
        headers=headers,
    )


def _stateful_responses(
    tools: Sequence[Mapping[str, object]] | None = None,
) -> list[_McpResponse]:
    return [
        _initialize_response(headers={"Mcp-Session-Id": SESSION_ID}),
        _McpResponse(status=202),
        _tools_response(tools),
    ]


def _discovery_env(**overrides: str) -> dict[str, str]:
    environment = {"THREADLINQS_DISCOVERY": "1", "THREADLINQS_API_KEY": SECRET_VALUE}
    environment.update(overrides)
    return environment


def _vault_env(**overrides: str) -> dict[str, str]:
    environment = {
        "THREADLINQS_DISCOVERY": "1",
        VAULT_ADDR_ENV: "https://vault.example.test",
        VAULT_TOKEN_ENV: VAULT_TOKEN_VALUE,
        VAULT_HOST_ALLOWLIST_ENV: "vault.example.test",
        VAULT_KV_MOUNTS_ENV: "cyberjab",
    }
    environment.update(overrides)
    return environment


def _load_script() -> ModuleType:
    assert SCRIPT.exists(), f"missing {SCRIPT}"
    spec = importlib.util.spec_from_file_location("threadlinqs_discover", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("flag", ["", "0", "false", "no", "off", "2"])
def test_discovery_without_env_flag_exits_2_and_opens_nothing(
    flag: str, tmp_path: Path
) -> None:
    module = _load_script()
    opener = _Opener([])
    out = tmp_path / "discovery.json"
    environment = {"THREADLINQS_DISCOVERY": flag, "THREADLINQS_API_KEY": SECRET_VALUE}
    with socket_guard():
        code = module.main(["--out", str(out)], environ=environment, opener=opener)
    assert code == 2
    assert opener.requests == []
    assert not out.exists()


def test_discovery_cli_without_flag_exits_2_as_a_process(tmp_path: Path) -> None:
    environment = os.environ.copy()
    for name in (
        "THREADLINQS_DISCOVERY",
        "THREADLINQS_API_KEY",
        VAULT_ADDR_ENV,
        VAULT_TOKEN_ENV,
        VAULT_HOST_ALLOWLIST_ENV,
        VAULT_KV_MOUNTS_ENV,
    ):
        environment.pop(name, None)
    out = tmp_path / "discovery.json"
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 2
    assert not out.exists()
    assert SECRET_VALUE not in completed.stdout + completed.stderr


def test_discovery_stateful_sequence_outputs_only_names_statuses_and_schemas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    opener = _Opener(_stateful_responses())
    out = tmp_path / "nested" / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)], environ=_discovery_env(), opener=opener
        )
    captured = capsys.readouterr()

    assert code == 0
    assert opener.methods == ["initialize", "notifications/initialized", "tools/list"]
    assert len(opener.requests) == 3
    for request, timeout in opener.requests:
        assert request.full_url == MCP_URL
        assert request.get_method() == "POST"
        assert _header(request, "Authorization") == f"Bearer {SECRET_VALUE}"
        assert _header(request, "MCP-Protocol-Version") == PROTOCOL_VERSION
        assert _header(request, "Content-Type") == "application/json"
        assert timeout == 15.0

    initialize_body = _json_body(opener.requests[0][0])
    assert initialize_body["jsonrpc"] == "2.0"
    assert initialize_body["method"] == "initialize"
    assert initialize_body["params"]["protocolVersion"] == PROTOCOL_VERSION
    assert initialize_body["params"]["capabilities"] == {}
    assert isinstance(initialize_body["params"]["clientInfo"]["name"], str)
    assert isinstance(initialize_body["params"]["clientInfo"]["version"], str)
    assert _header(opener.requests[0][0], "Mcp-Session-Id") is None

    notification_body = _json_body(opener.requests[1][0])
    assert notification_body["jsonrpc"] == "2.0"
    assert notification_body["method"] == "notifications/initialized"
    assert "id" not in notification_body
    assert _header(opener.requests[1][0], "Mcp-Session-Id") == SESSION_ID

    tools_body = _json_body(opener.requests[2][0])
    assert tools_body["jsonrpc"] == "2.0"
    assert tools_body["method"] == "tools/list"
    assert "id" in tools_body
    assert _header(opener.requests[2][0], "Mcp-Session-Id") == SESSION_ID

    assert out.exists()
    raw_json = out.read_text(encoding="utf-8")
    written = json.loads(raw_json)
    assert set(written) == {
        "protocolVersion",
        "statuses",
        "sessionIdPresent",
        "toolNames",
        "tools",
    }
    assert written["protocolVersion"] == PROTOCOL_VERSION
    assert written["statuses"] == {
        "initialize": 200,
        "notifications/initialized": 202,
        "tools/list": 200,
    }
    assert written["sessionIdPresent"] is True
    assert written["toolNames"] == ["search_threats", "get_threat", "hunt"]
    assert set(written["tools"]) == {"search_threats", "get_threat"}
    search_schema = written["tools"]["search_threats"]["inputSchema"]
    assert search_schema["properties"]["q"]["type"] == "string"
    assert search_schema["properties"]["limit"] == {"type": "integer", "default": 10}
    get_schema = written["tools"]["get_threat"]["inputSchema"]
    assert get_schema["required"] == ["id"]
    assert get_schema["properties"]["id"]["type"] == "string"

    for rendered in (raw_json, captured.out, captured.err):
        assert SECRET_VALUE not in rendered
        assert VAULT_TOKEN_VALUE not in rendered
        assert "Authorization" not in rendered
        assert "Bearer" not in rendered
        assert SESSION_ID not in rendered
        for canary in PROSE_CANARIES:
            assert canary not in rendered
    assert '"description"' not in raw_json


def test_discovery_stateless_without_session_id_skips_initialized(tmp_path: Path) -> None:
    module = _load_script()
    opener = _Opener([_initialize_response(), _tools_response()])
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)], environ=_discovery_env(), opener=opener
        )
    assert code == 0
    assert opener.methods == ["initialize", "tools/list"]
    assert _header(opener.requests[1][0], "Mcp-Session-Id") is None
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["statuses"] == {
        "initialize": 200,
        "notifications/initialized": None,
        "tools/list": 200,
    }
    assert written["sessionIdPresent"] is False
    assert "search_threats" in written["toolNames"]


def test_discovery_resolves_token_through_vault_resolver_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    vault_spy = _VaultSpy()
    opener = _Opener(_stateful_responses())
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)],
            environ=_vault_env(),
            opener=opener,
            vault_transport=vault_spy,
        )
    captured = capsys.readouterr()
    assert code == 0
    assert len(vault_spy.calls) == 1
    vault_call = vault_spy.calls[0]
    assert vault_call.method == "GET"
    assert vault_call.url == "https://vault.example.test/v1/cyberjab/data/threadlinqs/mcp"
    assert vault_call.headers["X-Vault-Token"] == VAULT_TOKEN_VALUE
    assert _header(opener.requests[0][0], "Authorization") == f"Bearer {SECRET_VALUE}"
    assert opener.methods == ["initialize", "notifications/initialized", "tools/list"]
    for rendered in (
        out.read_text(encoding="utf-8"),
        captured.out,
        captured.err,
        vault_spy.calls[0].url,
    ):
        assert SECRET_VALUE not in rendered
        assert VAULT_TOKEN_VALUE not in rendered


def test_discovery_honours_explicit_secret_ref(tmp_path: Path) -> None:
    module = _load_script()
    vault_spy = _VaultSpy()
    opener = _Opener(_stateful_responses())
    with socket_guard():
        code = module.main(
            [
                "--secret-ref",
                "vault://cyberjab/team/threadlinqs-key",
                "--out",
                str(tmp_path / "discovery.json"),
            ],
            environ=_vault_env(),
            opener=opener,
            vault_transport=vault_spy,
        )
    assert code == 0
    assert (
        vault_spy.calls[0].url
        == "https://vault.example.test/v1/cyberjab/data/team/threadlinqs-key"
    )


def test_discovery_without_key_or_vault_settings_fails_before_network(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    opener = _Opener([])
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)],
            environ={"THREADLINQS_DISCOVERY": "1"},
            opener=opener,
        )
    captured = capsys.readouterr()
    assert code == 1
    assert opener.requests == []
    assert not out.exists()
    assert "Vault" in captured.err
    assert SECRET_VALUE not in captured.out + captured.err


def test_discovery_invalid_vault_config_fails_before_network(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    opener = _Opener([])
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)],
            environ=_vault_env(**{VAULT_ADDR_ENV: "http://vault.example.test"}),
            opener=opener,
        )
    captured = capsys.readouterr()
    assert code == 1
    assert opener.requests == []
    assert not out.exists()
    assert captured.err.startswith("error: Vault configuration is invalid")
    assert SECRET_VALUE not in captured.out + captured.err
    assert VAULT_TOKEN_VALUE not in captured.out + captured.err


def test_discovery_missing_search_threats_exits_3_and_keeps_schema(
    tmp_path: Path,
) -> None:
    module = _load_script()
    tools = [tool for tool in _tools() if tool["name"] != "search_threats"]
    opener = _Opener(
        [
            _initialize_response(headers={"Mcp-Session-Id": SESSION_ID}),
            _McpResponse(status=202),
            _tools_response(tools),
        ]
    )
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)], environ=_discovery_env(), opener=opener
        )
    assert code == 3
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["toolNames"] == ["get_threat", "hunt"]
    assert set(written["tools"]) == {"get_threat"}
    assert written["tools"]["get_threat"]["inputSchema"]["required"] == ["id"]


def test_discovery_rpc_auth_rejection_is_stop_needs_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    opener = _Opener(
        [
            _initialize_response(headers={"Mcp-Session-Id": SESSION_ID}),
            _McpResponse(status=202),
            _json_response(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "error": {
                        "code": -32001,
                        "message": PROSE_CANARIES[5],
                    },
                }
            ),
        ]
    )
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)], environ=_discovery_env(), opener=opener
        )
    captured = capsys.readouterr()
    assert code == 4
    assert opener.methods == ["initialize", "notifications/initialized", "tools/list"]
    assert "NEEDS INPUT" in captured.err
    assert "-32001" in captured.err
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["statuses"]["tools/list"] == 200
    assert written["toolNames"] == []
    for rendered in (
        out.read_text(encoding="utf-8"),
        captured.out,
        captured.err,
        opener.sent_headers,
    ):
        assert PROSE_CANARIES[5] not in rendered
    for rendered in (out.read_text(encoding="utf-8"), captured.out, captured.err):
        assert SECRET_VALUE not in rendered
        assert "Authorization" not in rendered


def test_discovery_http_401_on_initialize_is_stop_needs_input(tmp_path: Path) -> None:
    module = _load_script()
    opener = _Opener([_McpResponse(status=401)])
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)], environ=_discovery_env(), opener=opener
        )
    assert code == 4
    assert opener.methods == ["initialize"]
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["statuses"] == {
        "initialize": 401,
        "notifications/initialized": None,
        "tools/list": None,
    }
    assert written["sessionIdPresent"] is False
    assert SECRET_VALUE not in out.read_text(encoding="utf-8")


def test_discovery_missing_q_exits_5_needs_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    tools = [
        _tool("search_threats", properties={"query": {"type": "string"}}),
        _tool("get_threat", properties={"id": {"type": "string"}}, required=["id"]),
    ]
    opener = _Opener(_stateful_responses(tools))
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)], environ=_discovery_env(), opener=opener
        )
    captured = capsys.readouterr()
    assert code == 5
    assert "NEEDS INPUT" in captured.err
    assert "q" in captured.err
    assert "exit=5" in captured.out
    written = json.loads(out.read_text(encoding="utf-8"))
    properties = written["tools"]["search_threats"]["inputSchema"]["properties"]
    assert "q" not in properties
    assert "query" in properties


def test_discovery_explicit_secret_ref_wins_over_env_api_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    env_key = "tl_env_v301_SHOULD_NOT_BE_USED_0123456789"
    vault_spy = _VaultSpy()
    opener = _Opener(_stateful_responses())
    environment = _discovery_env(THREADLINQS_API_KEY=env_key)
    environment.update(_vault_env())
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            [
                "--secret-ref",
                "vault://cyberjab/team/threadlinqs-key",
                "--out",
                str(out),
            ],
            environ=environment,
            opener=opener,
            vault_transport=vault_spy,
        )
    captured = capsys.readouterr()
    assert code == 0
    assert len(vault_spy.calls) == 1
    assert (
        vault_spy.calls[0].url
        == "https://vault.example.test/v1/cyberjab/data/team/threadlinqs-key"
    )
    assert _header(opener.requests[0][0], "Authorization") == f"Bearer {SECRET_VALUE}"
    for rendered in (out.read_text(encoding="utf-8"), captured.out, captured.err):
        assert env_key not in rendered
        assert SECRET_VALUE not in rendered
        assert VAULT_TOKEN_VALUE not in rendered


def test_discovery_env_key_used_when_secret_ref_flag_is_omitted(
    tmp_path: Path,
) -> None:
    module = _load_script()
    env_key = "tl_env_v301_DISCOVERY_KEY_0123456789abcdef"
    vault_spy = _VaultSpy()
    opener = _Opener(_stateful_responses())
    environment = _vault_env()
    environment["THREADLINQS_API_KEY"] = env_key
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)],
            environ=environment,
            opener=opener,
            vault_transport=vault_spy,
        )
    assert code == 0
    assert vault_spy.calls == []
    assert _header(opener.requests[0][0], "Authorization") == f"Bearer {env_key}"


def test_discovery_partial_http_response_exits_1_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    cases: list[tuple[str, _McpResponse | _ReadFailureResponse | Exception]] = [
        ("opener-incomplete", http.client.IncompleteRead(b"partial")),
        ("opener-bad-status", http.client.BadStatusLine("garbage")),
        (
            "read-incomplete",
            _ReadFailureResponse(http.client.IncompleteRead(b"partial")),
        ),
        ("read-bad-status", _ReadFailureResponse(http.client.BadStatusLine("garbage"))),
    ]
    for label, failure in cases:
        out = tmp_path / f"{label}.json"
        with socket_guard():
            code = module.main(
                ["--out", str(out)],
                environ=_discovery_env(),
                opener=_Opener([failure]),
            )
        captured = capsys.readouterr()
        assert code == 1
        assert "Traceback" not in captured.err
        assert "Traceback" not in captured.out
        assert captured.err.startswith("error: MCP initialize failed")
        assert SECRET_VALUE not in captured.out + captured.err
        assert VAULT_TOKEN_VALUE not in captured.out + captured.err
        written = json.loads(out.read_text(encoding="utf-8"))
        assert written["statuses"]["initialize"] is None


def test_discovery_parses_sse_tools_list_response(tmp_path: Path) -> None:
    module = _load_script()
    sse_payload = {
        "jsonrpc": "2.0",
        "id": 2,
        "result": {"tools": _tools()},
    }
    sse_body = (
        "event: message\ndata: "
        + json.dumps(sse_payload, separators=(",", ":"))
        + "\n\n"
    ).encode("utf-8")
    opener = _Opener(
        [
            _initialize_response(),
            _McpResponse(
                status=200,
                body=sse_body,
                headers={"Content-Type": "text/event-stream"},
            ),
        ]
    )
    out = tmp_path / "discovery.json"
    with socket_guard():
        code = module.main(
            ["--out", str(out)], environ=_discovery_env(), opener=opener
        )
    assert code == 0
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["toolNames"] == ["search_threats", "get_threat", "hunt"]


def test_discovery_network_error_and_malformed_list_fail_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load_script()
    network_out = tmp_path / "network.json"
    with socket_guard():
        code = module.main(
            ["--out", str(network_out)],
            environ=_discovery_env(),
            opener=_Opener([OSError("synthetic network failure")]),
        )
    captured = capsys.readouterr()
    assert code == 1
    assert "synthetic network failure" not in captured.err
    assert SECRET_VALUE not in captured.out + captured.err
    written = json.loads(network_out.read_text(encoding="utf-8"))
    assert written["statuses"]["initialize"] is None

    bad_out = tmp_path / "bad.json"
    with socket_guard():
        code = module.main(
            ["--out", str(bad_out)],
            environ=_discovery_env(),
            opener=_Opener(
                [
                    _initialize_response(),
                    _McpResponse(status=202),
                    _McpResponse(status=200, body=b"{}"),
                ]
            ),
        )
    assert code == 1
    assert json.loads(bad_out.read_text(encoding="utf-8"))["toolNames"] == []
