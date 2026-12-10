"""Regression tests for grammar corners that shaped the prediction machinery.

Each case here once failed (or would fail) with a naive ordered-choice parser;
they guard the FIRST-set dispatch, the FOLLOW checks and the special lexer
rules.
"""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))

import doris_parser as dp  # noqa: E402


def test_nullable_alternative_does_not_shadow_column_definitions() -> None:
    # supportedCreateStatement: ((ctasCols=identifierList)? | (LEFT_PAREN columnDefs ...))
    # The optional identifier list matches empty; the column list must win.
    tree = dp.parse("CREATE TABLE t (k1 int(11) NULL COMMENT '', k2 varchar(20) NOT NULL)")
    assert len(tree.find_all("columnDef")) == 2


def test_table_valued_function_beats_table_reference() -> None:
    # relationPrimary: multipartIdentifier vs tvfName=identifier LEFT_PAREN ...
    tree = dp.parse('select * from numbers("number" = "10")')
    tvf = tree.find_all("tableValuedFunction")
    assert tvf and tvf[0].child("tvfName") is not None


def test_function_call_beats_identifier_in_partition_list() -> None:
    sql = "create table t (k0 datetime not null) auto partition by range (date_trunc(k0, 'day')) () " \
          "distributed by hash(k0) buckets 1 properties('replication_num'='1')"
    tree = dp.parse(sql)
    assert tree.find_all("functionCallExpression")


def test_nested_block_comment_is_one_token() -> None:
    toks = [t for t in dp.tokenize("/* a /* b */ c */ select 1")]
    assert toks[0].name == "BRACKETED_COMMENT"
    assert toks[0].text == "/* a /* b */ c */"
    assert dp.parse("/* a */ select 1").find_all("querySpecification")


def test_reserved_keyword_is_not_an_identifier() -> None:
    # `table` is reserved, so both this parser and the ANTLR reference reject it.
    with pytest.raises(dp.ParseError):
        dp.parse("show column stats table")


def test_match_predicates() -> None:
    tree = dp.parse("select k from t where k match_any 'a' and k match_phrase 'b'")
    assert tree.find_all("predicate")


def test_interval_and_lambda() -> None:
    assert dp.parse("select date_add(d, interval 1 day) from t")
    assert dp.parse("select array_map(x -> x + 1, arr) from t")


def test_unnest_relation() -> None:
    # relationPrimary: unnest is a relation of its own, not a postfix of a table
    assert dp.parse("select * from unnest([1, 2, 3]) as x")
    with pytest.raises(dp.ParseError):
        dp.parse("select * from t unnest([1, 2, 3]) as x")


def test_lateral_view_view() -> None:
    assert dp.parse("select * from t lateral view explode(a) tmp as b")


def test_max_steps_budget() -> None:
    with pytest.raises(dp.ParseError):
        dp.parse("select " + " + ".join(["1"] * 500), max_steps=500)


def test_deep_nesting_guard() -> None:
    sql = "select " + "(" * 4000 + "1" + ")" * 4000
    with pytest.raises(dp.ParseError):
        dp.parse(sql)


def test_cte_and_window() -> None:
    sql = "with c as (select 1 a) select a, row_number() over (partition by a order by a) from c"
    tree = dp.parse(sql)
    assert tree.find_all("cte")
    assert tree.find_all("windowSpec")


def test_multi_statement_semicolons() -> None:
    tree = dp.parse(";;select 1;;select 2;")
    assert len(tree.find_all("statement")) == 2


def test_dollar_quoted_string_rule() -> None:
    # The grammar defines dollarQuotedString but never references it from the
    # expression rules, so the reference parser rejects it inside a query too.
    assert dp.parse("$$a 'quoted' b$$", "dollarQuotedString")
    with pytest.raises(dp.ParseError):
        dp.parse("select $$a 'quoted' b$$")


# --- nested block comment semantics (validated against the ANTLR lexer) -----

COMMENT_CASES = [
    ("/* a /* b */ c */", "/* a /* b */ c */"),
    ("/* a */ b */", "/* a */"),
    ("/* a /* b */", "/* a /* b */"),
    ("/* this is comment /* */", "/* this is comment /* */"),
    ("/* /* */ */", "/* /* */ */"),
    ("/* /* /* */ */", "/* /* /* */ */"),
    ("/* 1 /* 2 /* 3 */ 4 */ 5 */", "/* 1 /* 2 /* 3 */ 4 */ 5 */"),
    ("/*c*/ select 1", "/*c*/"),
    ("/**/ select 1", "/**/"),
    ("/***/ select 1", "/***/"),
    ("/* unterminated", None),
    ("/* /*", None),
    ("/*/", None),
]


@pytest.mark.parametrize("sql,expected", COMMENT_CASES)
def test_block_comment_semantics(sql: str, expected: str | None) -> None:
    comment = next((t for t in dp.tokenize(sql) if t.name == "BRACKETED_COMMENT"), None)
    if expected is None:
        assert comment is None
    else:
        assert comment is not None and comment.text == expected


def test_nested_comment_inside_statement() -> None:
    # Official FE parser test case: the inner ``/*`` degrades to plain text.
    sql = "SELECT 1 as a /* this is comment /* */, 1"
    tree = dp.parse(sql)
    assert len(tree.find_all("namedExpression")) == 2


# --- optional branches must not shadow a following clause --------------------


def test_qualify_is_not_swallowed_as_table_alias() -> None:
    sql = (
        "select distinct year + 1,country from sales "
        "qualify row_number() over (order by profit + 1) > 1"
    )
    tree = dp.parse(sql)
    assert tree.find_all("qualifyClause")
    # the table really has no alias here: the element is empty
    alias = tree.find_all("tableAlias")[0]
    assert alias.children == []


def test_table_alias_still_works() -> None:
    tree = dp.parse("select * from t x where x.a = 1")
    alias = tree.find_all("tableAlias")[0]
    assert alias.children and alias.children[0].rule == "strictIdentifier"
