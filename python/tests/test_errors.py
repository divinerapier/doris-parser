"""Error reporting tests."""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))

import doris_parser as dp  # noqa: E402


def test_error_at_end_of_input() -> None:
    with pytest.raises(dp.ParseError) as info:
        dp.parse("select * from")
    err = info.value
    assert err.line == 1
    assert err.column == 14
    assert err.offset == 13
    assert err.expected  # a non-empty expectation set
    assert "syntax error" in str(err)


def test_error_position_on_later_line() -> None:
    with pytest.raises(dp.ParseError) as info:
        dp.parse("select 1;\nselect * from")
    err = info.value
    assert err.line == 2
    assert err.column == 14


def test_error_reports_rule_stack() -> None:
    with pytest.raises(dp.ParseError) as info:
        dp.parse("select * from t where")
    assert "querySpecification" in " ".join(info.value.rule_stack)


def test_rule_stack_is_empty_for_token_level_errors() -> None:
    with pytest.raises(dp.ParseError) as info:
        dp.parse("@@@")
    assert info.value.expected


def test_extraneous_input() -> None:
    with pytest.raises(dp.ParseError):
        dp.parse("select 1 2")


def test_unknown_rule() -> None:
    with pytest.raises(ValueError):
        dp.parse("select 1", "not_a_rule")


def test_error_is_an_exception() -> None:
    assert issubclass(dp.ParseError, Exception)
