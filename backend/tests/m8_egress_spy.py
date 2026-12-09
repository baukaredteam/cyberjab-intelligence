"""Reusable M8 egress spy.

Counts transport connects, ``call_tool`` calls and persisted audit rows. It
never opens a socket: ``call_tool`` answers in memory. This module is the
read-only spy contract shared by M8-B and M8-D; those tickets import it and do
not edit it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.integrations.mcp_source.egress_policy import EgressQueryWire


class EgressSpy:
    """In-memory transport that records every attempted connect and tool call."""

    def __init__(
        self,
        *,
        fail_connects: int = 0,
        fail_calls: int = 0,
        response: Mapping[str, Any] | None = None,
    ) -> None:
        self.connects = 0
        self.calls = 0
        self.payloads: list[EgressQueryWire] = []
        self._fail_connects = fail_connects
        self._fail_calls = fail_calls
        self._response: dict[str, Any] = (
            dict(response) if response is not None else {"items": []}
        )

    @property
    def sockets(self) -> int:
        return self.connects

    def factory(self) -> EgressSpy:
        """Pass as ``transport_factory``; the spy is its own transport."""
        return self

    def connect(self) -> None:
        self.connects += 1
        if self.connects <= self._fail_connects:
            raise OSError("synthetic connect failure")

    def call_tool(self, wire: EgressQueryWire) -> Mapping[str, Any]:
        self.calls += 1
        self.payloads.append(wire)
        if self.calls <= self._fail_calls:
            raise RuntimeError("synthetic tool failure")
        return dict(self._response)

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
