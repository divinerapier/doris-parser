"""Parser, tree and API tests."""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))

import doris_parser as dp  # noqa: E402


def test_default_entry_point() -> None:
    tree = dp.parse("select 1")
    assert tree.rule == "multiStatements"
    assert len(tree.find_all("querySpecification")) == 1
    assert tree.children[-1].name == "EOF"


def test_multiple_statements() -> None:
    tree = dp.parse("select 1; select 2;")
    assert len(tree.find_all("statement")) == 2


def test_parse_statement_and_expression() -> None:
    assert dp.parse_statement("select 1").rule == "singleStatement"
    expr = dp.parse_expression("a + 1 * f(b)")
    assert expr.find_all("arithmeticBinary")


def test_explicit_rule() -> None:
    tree = dp.parse("k1", "identifier")
    assert tree.rule == "identifier"
    with pytest.raises(ValueError):
        dp.parse("select 1", "no_such_rule")


def test_operator_precedence() -> None:
    tree = dp.parse_expression("1 + 2 * 3")
    top = tree.find_all("arithmeticBinary")[0]
    assert top.child("operator").name == "PLUS"
    right = tree.find_all("arithmeticBinary")[1]
    assert right.child("operator").name == "ASTERISK"


def test_left_associativity() -> None:
    tree = dp.parse_expression("1 - 2 - 3")
    nodes = tree.find_all("arithmeticBinary")
    assert len(nodes) == 2
    assert nodes[0].child("operator").name == "SUBTRACT"
    # (1 - 2) - 3: the left operand of the outer node is the inner one
    assert nodes[0].child("left").alt == "arithmeticBinary"


def test_unary_binds_tighter_than_multiplication() -> None:
    tree = dp.parse_expression("-a * b")
    outer = tree.find_all("arithmeticBinary")[0]
    assert outer.child("left").alt == "arithmeticUnary"


def test_logical_precedence() -> None:
    tree = dp.parse_expression("a and b or c")
    outer = tree.find_all("logicalBinary")[0]
    assert outer.child("operator").name == "OR"
    inner = tree.find_all("logicalBinary")[1]
    assert inner.child("operator").name == "AND"


def test_labels_and_children() -> None:
    tree = dp.parse("create table t (k1 int not null)")
    col = tree.find_all("columnDef")[0]
    assert col.child("colName").sexpr() == "(identifier (strictIdentifier:unquotedIdentifier IDENTIFIER))"
    assert col.labels["colName"] == [0]
    assert [type(c).__name__ for c in col.children].count("Node") >= 2


def test_repeated_labels() -> None:
    tree = dp.parse_expression("f(a, b, c)")
    call = tree.find_all("functionCallExpression")[0]
    args = call.children_of("arguments")
    assert len(args) >= 1


def test_find_all_matches_rule_and_alt_label() -> None:
    tree = dp.parse_expression("1 + 2")
    assert len(tree.find_all("valueExpression")) == 3
    assert len(tree.find_all("arithmeticBinary")) == 1


def test_text_span() -> None:
    sql = "select a + b from t"
    tree = dp.parse(sql)
    expr = tree.find_all("valueExpression")[0]
    assert expr.text(sql) == "a + b"


def test_walk_and_dict() -> None:
    tree = dp.parse("select 1")
    rules = [n.rule for n in tree.walk() if isinstance(n, dp.Node)]
    assert "querySpecification" in rules
    d = tree.to_dict(tokens=False)
    assert d["rule"] == "multiStatements"


def test_tokenize_api() -> None:
    out = dp.tokenize("select 1")
    assert out[-1].is_eof
    assert out[0].name == "SELECT"


def test_table_valued_function() -> None:
    tree = dp.parse('select * from numbers("number" = "10")')
    assert tree.find_all("tableValuedFunction")


def test_ansi_sql_syntax_predicate() -> None:
    # The grammar guards queryOrganization with the ansiSQLSyntax predicate.
    ansi = dp.parse("select 1 order by 1 limit 1", ansi_sql_syntax=True)
    assert ansi.find_all("sortClause")
    default = dp.parse("select 1 order by 1 limit 1")
    assert default.find_all("sortClause")


def test_deep_expression_does_not_crash() -> None:
    sql = "select " + " + ".join(str(i) for i in range(200))
    tree = dp.parse(sql)
    assert len(tree.find_all("arithmeticBinary")) == 199


def test_many_statements() -> None:
    sql = ";".join("select %d" % i for i in range(50))
    tree = dp.parse(sql)
    assert len(tree.find_all("statement")) == 50


@pytest.mark.parametrize(
    "sql,rule",
    [
        ("select 1", "query"),
        ("a + b", "expression"),
        ("a", "identifier"),
        ("int", "dataType"),
        ("k1 int not null", "columnDef"),
        ("select 1", "statement"),
        ("select 1;", "singleStatement"),
        ("1", "constant"),
        ("db.t", "multipartIdentifier"),
        ("select * from t", "querySpecification"),
    ],
)
def test_entry_rules(sql: str, rule: str) -> None:
    tree = dp.parse(sql, rule)
    assert tree.rule == rule
