"""Reusable M8 egress spy.

Counts transport connects, ``call_tool`` calls, closes, audit rows and the peak
number of concurrent calls. It never opens a socket: ``call_tool`` answers in
memory. This module is the read-only spy contract shared by M8-B and M8-D;
those tickets import it and do not edit it.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.integrations.mcp_source.egress_policy import (
    EgressPolicy,
    EgressQueryWire,
)


class EgressSpy:
    """In-memory transport that records every attempted connect and tool call."""

    def __init__(
        self,
        *,
        fail_connects: int = 0,
        fail_calls: int = 0,
        timeout_calls: int = 0,
        response: Mapping[str, Any] | None = None,
        call_delay: float = 0.0,
    ) -> None:
        self.connects = 0
        self.calls = 0
        self.closes = 0
        self.max_active_calls = 0
        self.payloads: list[EgressQueryWire] = []
        self.policy: EgressPolicy | None = None
        self._active_calls = 0
        self._lock = threading.Lock()
        self._fail_connects = fail_connects
        self._fail_calls = fail_calls
        self._timeout_calls = timeout_calls
        self._call_delay = call_delay
        self._response: dict[str, Any] = (
            dict(response) if response is not None else {"items": []}
        )

    @property
    def sockets(self) -> int:
        return self.connects

    def factory(self, policy: EgressPolicy) -> EgressSpy:
        """Pass as ``transport_factory``; the spy is its own transport."""
        self.policy = policy
        return self

    def connect(self, timeout_ms: int) -> None:
        self.connects += 1
        if self.connects <= self._fail_connects:
            raise OSError("synthetic connect failure")

    def call_tool(
        self, wire: EgressQueryWire, timeout_ms: int
    ) -> Mapping[str, Any]:
        with self._lock:
            self.calls += 1
            call_index = self.calls
            self._active_calls += 1
            self.max_active_calls = max(self.max_active_calls, self._active_calls)
        try:
            self.payloads.append(wire)
            if call_index <= self._timeout_calls:
                raise TimeoutError("synthetic timeout")
            if self._call_delay:
                time.sleep(self._call_delay)
            if call_index <= self._fail_calls:
                raise RuntimeError("synthetic tool failure")
            return dict(self._response)
        finally:
            with self._lock:
                self._active_calls -= 1

    def close(self) -> None:
        self.closes += 1

    def __enter__(self) -> EgressSpy:
        return self

    def __exit__(self, *exc: object) -> bool:
        self.close()
        return False

    def audit_rows(self, engine: Engine, customer_id: uuid.UUID) -> int:
        """Count persisted audit rows for a tenant through the raw table."""
        with engine.connect() as connection:
            return int(
                connection.execute(
                    text(
                        "SELECT count(*) FROM intel.mcp_egress_audit "
                        "WHERE customer_id = :customer"
                    ),
                    {"customer": customer_id},
                ).scalar_one()
            )

    def wire_keys(self) -> set[str]:
        keys: set[str] = set()
        for wire in self.payloads:
            keys.update(wire.model_dump().keys())
            keys.update(wire.arguments.model_dump().keys())
        return keys


__all__ = ["EgressSpy"]
