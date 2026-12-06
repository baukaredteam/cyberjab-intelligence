"""Bounded parsing for imported documents (untrusted input)."""

from __future__ import annotations

import time
from typing import Any

import yaml

MAX_BYTES = 1024 * 1024
MAX_DEPTH = 20
MAX_KEYS = 10_000
# Composition is linear per node; this stops node bombs that stay under the
# byte cap (e.g. one long flow sequence) before they can burn a worker.
MAX_NODES = 25_000
# D-M2-06 default: an import must not occupy a sync worker for longer.
PARSE_BUDGET_SECONDS = 5.0


class BoundedParseError(ValueError):
    """Raised when an imported document violates a parsing limit."""


class _NoAliasesLoader(yaml.SafeLoader):
    """Safe loader without anchors/aliases, with duplicate-key and node limits."""

    def __init__(self, stream: Any) -> None:
        super().__init__(stream)
        self._node_count = 0

    def compose_node(
        self, parent: yaml.nodes.Node | None, index: int
    ) -> yaml.nodes.Node:
        if self.check_event(yaml.events.AliasEvent):
            raise BoundedParseError("YAML aliases are not allowed")
        self._node_count += 1
        if self._node_count > MAX_NODES:
            raise BoundedParseError(f"document has more than {MAX_NODES} nodes")
        node = super().compose_node(parent, index)
        assert node is not None
        return node

    def construct_mapping(
        self, node: yaml.nodes.MappingNode, deep: bool = False
    ) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise BoundedParseError(f"duplicate YAML key: {key!r}")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _check_depth(value: object, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise BoundedParseError(f"YAML nesting exceeds {MAX_DEPTH} levels")
    if isinstance(value, dict):
        for key, item in value.items():
            _check_depth(key, depth + 1)
            _check_depth(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_depth(item, depth + 1)


def check_depth(value: object) -> None:
    """Apply the YAML depth limit to other structures (e.g. a JSON form body)."""
    _check_depth(value)


def _count_keys(value: object) -> int:
    if isinstance(value, dict):
        return len(value) + sum(_count_keys(item) for item in value.values())
    if isinstance(value, list):
        return sum(_count_keys(item) for item in value)
    return 0


def load_bounded_yaml(raw: bytes) -> dict[str, Any]:
    """Parse YAML with size, node, depth, key-count and time limits; reject duplicates."""
    if len(raw) > MAX_BYTES:
        raise BoundedParseError(f"document exceeds {MAX_BYTES} bytes")
    started = time.monotonic()
    try:
        data = yaml.load(raw, Loader=_NoAliasesLoader)
    except BoundedParseError:
        raise
    except RecursionError as exc:
        raise BoundedParseError(f"YAML nesting exceeds {MAX_DEPTH} levels") from exc
    except TypeError as exc:
        raise BoundedParseError(f"unsupported YAML structure: {exc}") from exc
    except yaml.YAMLError as exc:
        raise BoundedParseError(f"invalid YAML: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise BoundedParseError("the document root must be a mapping")
    _check_depth(data)
    if _count_keys(data) > MAX_KEYS:
        raise BoundedParseError(f"document has more than {MAX_KEYS} keys")
    if time.monotonic() - started > PARSE_BUDGET_SECONDS:
        raise BoundedParseError(
            f"YAML parsing exceeded the {PARSE_BUDGET_SECONDS:.0f} s budget"
        )
    return data
