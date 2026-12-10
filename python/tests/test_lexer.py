"""Lexer tests: channels, predicates, case folding and string literal modes."""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))

import doris_parser as dp  # noqa: E402


def toks(sql: str, **opts):
    return dp.tokenize(sql, **opts)


def test_keywords_and_identifiers() -> None:
    out = toks("SELECT a FROM t")
    names = [t.name for t in out if t.channel == 0]
    assert names == ["SELECT", "IDENTIFIER", "FROM", "IDENTIFIER", "EOF"]


def test_hidden_channels() -> None:
    out = toks("select 1 -- c\n/* block */ , 2")
    by_name = {t.name: t for t in out}
    assert by_name["WS"].channel == 1
    assert by_name["SIMPLE_COMMENT"].channel == 1
    assert by_name["BRACKETED_COMMENT"].channel == 2
    assert by_name["SIMPLE_COMMENT"].text == "-- c\n"


def test_include_hidden_false() -> None:
    out = toks("select /* x */ 1", include_hidden=False)
    assert [t.name for t in out] == ["SELECT", "INTEGER_VALUE", "EOF"]


def test_case_folding_default() -> None:
    out = toks("SeLeCt 1")
    assert out[0].name == "SELECT"
    assert out[0].text == "SeLeCt"  # text keeps the original spelling


def test_case_sensitive_option() -> None:
    out = toks("SeLeCt 1", case_insensitive=False)
    assert out[0].name == "IDENTIFIER"


def test_decimal_predicate() -> None:
    # Mirrors DorisLexer.isValidDecimal(): `2.3ABC` is not a decimal.
    out = [t for t in toks("2.3ABC") if t.channel == 0]
    assert [(t.name, t.text) for t in out] == [
        ("INTEGER_VALUE", "2"),
        ("DOT", "."),
        ("IDENTIFIER", "3ABC"),
        ("EOF", ""),
    ]
    out = [t for t in toks("2.3") if t.channel == 0]
    assert [(t.name, t.text) for t in out] == [("DECIMAL_VALUE", "2.3"), ("EOF", "")]


def test_string_literal_backslash_mode() -> None:
    default = [t.name for t in toks("select 'a\\'b'") if t.channel == 0]
    assert default == ["SELECT", "STRING_LITERAL", "EOF"]
    ansi = [
        t.name
        for t in toks("select 'a\\'b'", no_backslash_escapes=True)
        if t.channel == 0
    ]
    assert ansi == ["SELECT", "STRING_LITERAL", "IDENTIFIER", "UNRECOGNIZED", "EOF"]


def test_quoted_identifiers_and_dollar_strings() -> None:
    names = [t.name for t in toks("`a b` $$x$$ x'0a'") if t.channel == 0]
    assert names == ["BACKQUOTED_IDENTIFIER", "DOLLAR_QUOTED_STRING", "VARBINARY_LITERAL", "EOF"]


def test_positions_are_code_points() -> None:
    out = toks("é = 1\nnext")
    eq = out[2]
    assert eq.name == "EQ"
    assert eq.line == 1
    assert eq.column == 3
    nxt = [t for t in out if t.text == "next"][0]
    assert (nxt.line, nxt.column) == (2, 1)


def test_nested_block_comment() -> None:
    out = [t for t in toks("/* a /* b */ c */ 1") if t.channel == 0]
    assert out[0].name == "INTEGER_VALUE"
    comment = [t for t in toks("/* a /* b */ c */ 1") if t.name == "BRACKETED_COMMENT"][0]
    assert comment.text == "/* a /* b */ c */"


def test_eof_token() -> None:
    out = toks("")
    assert len(out) == 1
    assert out[0].kind == 0
    assert out[0].line == 1 and out[0].column == 1


@pytest.mark.parametrize(
    "sql,name",
    [
        ("x", "IDENTIFIER"),
        ("1", "INTEGER_VALUE"),
        ("1.5", "DECIMAL_VALUE"),
        ("'s'", "STRING_LITERAL"),
        ("-", "SUBTRACT"),
        ("||", "DOUBLEPIPES"),
        ("->", "ARROW"),
        ("/*+ hint */", "BRACKETED_COMMENT"),
    ],
)
def test_single_token(sql: str, name: str) -> None:
    assert toks(sql)[0].name == name
