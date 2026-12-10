"""Conformance tests: the shared fixture corpus must parse to the exact tree."""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))

import doris_parser as dp  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "tools"))

from doris_grammar.encoding import escape, unescape  # noqa: E402


def _load(name: str) -> list[str]:
    path = os.path.join(ROOT, "testdata", name)
    if not os.path.exists(path):
        pytest.skip(f"missing fixture {path}; run tools/gen_fixtures.py")
    with open(path, encoding="utf-8") as fh:
        return [line.rstrip("\n") for line in fh if line.strip()]


STATEMENTS = _load("statements.txt")
EXPECTED = _load("expected.txt")


def test_fixture_files_are_aligned() -> None:
    assert len(STATEMENTS) == len(EXPECTED)
    assert len(STATEMENTS) > 100


@pytest.mark.parametrize("index", range(len(STATEMENTS)), ids=lambda i: f"stmt{ i }")
def test_conformance(index: int) -> None:
    sql = unescape(STATEMENTS[index])
    tree = dp.parse(sql)
    assert tree.sexpr() == EXPECTED[index]


def test_escape_roundtrip() -> None:
    sql = "select 'a\nb'\t-- x\\"
    assert unescape(escape(sql)) == sql
