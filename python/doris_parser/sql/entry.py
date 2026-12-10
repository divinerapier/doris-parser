"""Entry points: parse scripts, one statement or a bare expression."""

from __future__ import annotations

from typing import Optional

from ..parser import ParseError
from ..tree import Node
from .expression import Expression
from .internal import _raw_parse
from .options import Options
from .statement import Statement


def _statement_nodes(root: Node) -> list[Node]:
    return [child for child in root.children if isinstance(child, Node) and child.rule == "statement"]


def parse(text: str, options: Optional[Options] = None) -> list[Statement]:
    """Parse every statement of ``text`` (sqlglot's ``sqlglot.parse``)."""
    options = options or Options()
    root, _tokens = _raw_parse(text, "multiStatements", options)
    return [Statement(node, text) for node in _statement_nodes(root)]


def parse_one(text: str, options: Optional[Options] = None) -> Statement:
    """Parse exactly one statement; fail on zero or several."""
    statements = parse(text, options)
    if len(statements) != 1:
        raise ParseError(
            f"expected exactly one statement, found {len(statements)}",
            line=1,
            column=1,
            offset=0,
        )
    return statements[0]


def parse_expression(text: str, options: Optional[Options] = None) -> Expression:
    """Parse a standalone expression (e.g. ``a + 1``)."""
    options = options or Options()
    root, _tokens = _raw_parse(text, "expressionWithEof", options)
    expr = next((c for c in root.children if isinstance(c, Node) and c.rule == "expression"), None)
    if expr is None:  # pragma: no cover - the grammar always produces one
        raise ParseError("expected an expression", line=1, column=1, offset=0)
    return Expression(expr, text)
