"""Bounded YAML limits for untrusted imported documents (AC-17)."""

from __future__ import annotations

import time

import pytest

from app.core.parsing import BoundedParseError, load_bounded_yaml


def test_valid_document_is_loaded() -> None:
    assert load_bounded_yaml(b"a: 1\nb: [x, y]\n") == {"a": 1, "b": ["x", "y"]}


def test_key_count_boundary_still_loads() -> None:
    document = ("profile:\n" + "".join(f"  k{i}: v\n" for i in range(9997))).encode()
    assert len(load_bounded_yaml(document)["profile"]) == 9997


def test_node_bomb_is_rejected_within_the_budget() -> None:
    # Valid YAML, 925 009 B / 185 000 lines: over the node cap, not the byte cap.
    document = ("profile:\n" + "- ab\n" * 185_000).encode()
    started = time.monotonic()
    with pytest.raises(BoundedParseError, match="nodes"):
        load_bounded_yaml(document)
    assert time.monotonic() - started < 5.0


def test_single_line_flow_bomb_is_rejected_within_the_budget() -> None:
    document = ("profile: [" + ", ".join(["a"] * 100_000) + "]").encode()
    started = time.monotonic()
    with pytest.raises(BoundedParseError, match="nodes"):
        load_bounded_yaml(document)
    assert time.monotonic() - started < 5.0


def test_parse_budget_tripwire(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([0.0, 6.0])
    monkeypatch.setattr("app.core.parsing.time.monotonic", lambda: next(ticks))
    with pytest.raises(BoundedParseError, match="budget"):
        load_bounded_yaml(b"a: 1\n")


def test_oversized_document_is_rejected() -> None:
    with pytest.raises(BoundedParseError, match="exceeds"):
        load_bounded_yaml(b"a: " + b"x" * (1024 * 1024))


def test_deep_nesting_is_rejected() -> None:
    depth = 30
    document = "".join(f"{'  ' * index}k{index}:\n" for index in range(depth)) + "leaf: 1\n"
    with pytest.raises(BoundedParseError, match="nesting"):
        load_bounded_yaml(document.encode())


def test_alias_bomb_is_rejected() -> None:
    document = b"a: &a [x, x, x]\nb: &b [*a, *a, *a]\nc: [*b, *b, *b]\n"
    with pytest.raises(BoundedParseError, match="aliases"):
        load_bounded_yaml(document)


def test_duplicate_keys_are_rejected() -> None:
    with pytest.raises(BoundedParseError, match="duplicate"):
        load_bounded_yaml(b"a: 1\na: 2\n")


def test_extreme_flow_nesting_is_rejected() -> None:
    document = "a: " + "[" * 1500 + "]" * 1500 + "\n"
    with pytest.raises(BoundedParseError):
        load_bounded_yaml(document.encode())


def test_unhashable_key_is_rejected() -> None:
    with pytest.raises(BoundedParseError):
        load_bounded_yaml(b"? [a, b]: 1\n")


def test_non_mapping_root_is_rejected() -> None:
    with pytest.raises(BoundedParseError, match="mapping"):
        load_bounded_yaml(b"- 1\n- 2\n")
