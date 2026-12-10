"""Tier 1 official corpus: SQL from the Apache Doris FE parser unit tests.

The corpus in ``testdata/official`` is extracted from
``fe/fe-core/src/test/java/org/apache/doris/nereids/**`` and the expected
results come from the ANTLR reference parser (``tools/oracle``).  Every
statement must either parse to the exact same tree or be rejected, matching the
reference.
"""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import doris_parser as dp  # noqa: E402
from doris_grammar.encoding import unescape  # noqa: E402

OFFICIAL = os.path.join(ROOT, "testdata", "official")


def _load(name: str) -> list[str]:
    path = os.path.join(OFFICIAL, name)
    if not os.path.exists(path):
        pytest.skip(f"missing {path}; run tools/official_cases.py build")
    with open(path, encoding="utf-8") as fh:
        return [line.rstrip("\n") for line in fh if line.strip()]


CASES = _load("fe-cases.txt")
EXPECTED = _load("fe-expected.txt")


def test_official_corpus_aligned() -> None:
    assert len(CASES) == len(EXPECTED)
    assert len(CASES) > 2000


def test_official_fe_corpus() -> None:
    failures: list[str] = []
    for index, (raw, expected) in enumerate(zip(CASES, EXPECTED)):
        sql = unescape(raw)
        try:
            tree = dp.parse(sql)
        except dp.ParseError:
            got = "FAIL"
        else:
            got = "OK\t" + tree.sexpr(include_alt=False)
        if got != expected:
            failures.append(
                f"case {index}: {sql[:120]!r}\n  expected {expected[:160]}\n  got      {got[:160]}"
            )
    print(f"official fe corpus: {len(CASES) - len(failures)}/{len(CASES)} passed")
    if failures:
        pytest.fail(
            f"{len(failures)}/{len(CASES)} official cases failed:\n" + "\n".join(failures[:10]),
            pytrace=False,
        )
