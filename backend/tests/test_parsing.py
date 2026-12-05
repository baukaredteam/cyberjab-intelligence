"""Bounded YAML limits for untrusted imported documents (AC-17)."""

from __future__ import annotations

import pytest

from app.core.parsing import BoundedParseError, load_bounded_yaml


def test_valid_document_is_loaded() -> None:
    assert load_bounded_yaml(b"a: 1\nb: [x, y]\n") == {"a": 1, "b": ["x", "y"]}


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
