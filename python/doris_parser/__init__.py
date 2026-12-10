"""Doris SQL parser for Python.

The parser is generated from the Apache Doris Nereids grammar
(``DorisLexer.g4`` / ``DorisParser.g4``) by the Doris Parser Toolkit.  It has
no third party dependencies.

>>> import doris_parser
>>> tree = doris_parser.parse("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a")
>>> tree.rule
'multiStatements'
>>> len(tree.find_all("querySpecification"))
1

This module is the **low-level** layer: it exposes the lexer, the parser VM,
the raw parse tree and the parse tables, and it can start parsing at any rule
of ``DorisParser.g4``.

For the ergonomic, sqlglot-style layer (statements, tables/CTEs/columns,
clause access and formatting) use :mod:`doris_parser.sql`; see
``docs/high-level-api.md``.

Use :func:`tokenize` to only run the lexer, :func:`parse` to run the full
grammar against any parser rule, and :func:`parse_statement` /
:func:`parse_expression` for the common entry points.
"""

from __future__ import annotations

from typing import Optional

from .errors import DorisError
from .lexer import LexError, Lexer
from .parser import ParseError, Parser
from .tables import Tables
from .tree import Node, Token

__version__ = "0.1.0"
__all__ = [
    "DorisError",
    "LexError",
    "Lexer",
    "Node",
    "ParseError",
    "Parser",
    "Tables",
    "Token",
    "parse",
    "parse_expression",
    "parse_statement",
    "tables",
    "tokenize",
    "__version__",
]

_TABLES: Optional[Tables] = None


def tables() -> Tables:
    """Return the process wide parse tables (loaded once)."""
    global _TABLES
    if _TABLES is None:
        from . import _tables  # type: ignore[attr-defined]

        _TABLES = Tables.from_ir(_tables.IR)
    return _TABLES


def tokenize(
    sql: str,
    *,
    no_backslash_escapes: bool = False,
    case_sensitive: bool = False,
    include_hidden: bool = True,
) -> list[Token]:
    """Tokenize ``sql``.

    Hidden tokens (whitespace and comments) are included by default; the
    parser itself only sees the default channel.
    """
    lx = Lexer(
        sql,
        tables(),
        no_backslash_escapes=no_backslash_escapes,
        case_sensitive=case_sensitive,
    )
    toks = lx.tokenize()
    if include_hidden:
        return toks
    return [t for t in toks if t.channel == 0]


def parse(
    sql: str,
    rule: str = "multiStatements",
    *,
    ansi_sql_syntax: bool = False,
    no_backslash_escapes: bool = False,
    case_sensitive: bool = False,
    max_steps: Optional[int] = None,
) -> Node:
    """Parse ``sql`` with an explicit entry rule.

    ``rule`` is any parser rule name from ``DorisParser.g4`` (``statement``,
    ``query``, ``expression``, ...).  The default entry point accepts several
    semicolon separated statements.
    """
    t = tables()
    toks = Lexer(
        sql,
        t,
        no_backslash_escapes=no_backslash_escapes,
        case_sensitive=case_sensitive,
    ).tokenize()
    parser = Parser(t, toks, ansi_sql_syntax=ansi_sql_syntax, max_steps=max_steps)
    return parser.parse(rule)


def parse_statement(
    sql: str,
    *,
    ansi_sql_syntax: bool = False,
    no_backslash_escapes: bool = False,
    max_steps: Optional[int] = None,
) -> Node:
    """Parse exactly one (possibly trailing ``;``) statement."""
    return parse(
        sql,
        "singleStatement",
        ansi_sql_syntax=ansi_sql_syntax,
        no_backslash_escapes=no_backslash_escapes,
        max_steps=max_steps,
    )


def parse_expression(
    sql: str,
    *,
    ansi_sql_syntax: bool = False,
    no_backslash_escapes: bool = False,
    max_steps: Optional[int] = None,
) -> Node:
    """Parse a standalone expression, e.g. ``a + 1 * f(b)``."""
    return parse(
        sql,
        "expressionWithEof",
        ansi_sql_syntax=ansi_sql_syntax,
        no_backslash_escapes=no_backslash_escapes,
        max_steps=max_steps,
    )
