"""High-level, sqlglot-style SQL API.

This package is the ergonomic layer built on the low-level runtime; the raw
layer (any ``DorisParser.g4`` rule, the raw tree, the lexer and the parse
tables) stays available in :mod:`doris_parser` and :mod:`doris_parser.raw`.

API index — every public name, grouped by concern
-------------------------------------------------

Parsing
    :func:`parse` (a script), :func:`parse_one` (exactly one statement),
    :func:`parse_expression`, with :class:`Options`.
Statement model
    :class:`Statement` (:attr:`~Statement.category`, :attr:`~Statement.kind`,
    read/write tables, CTEs, columns, clause texts and flags),
    :class:`TableRef`, :class:`ColumnRef`, :class:`Expression`.
Navigation
    :class:`SqlNode`: parent links, ``find``/``find_all`` by rule or
    alternative label, ``walk``/``ancestors``, labelled args, spans,
    line/column and JSON dumping.
Text helpers
    :func:`split_sql` (top-level semicolons only) and :func:`format_sql`
    (clause-per-line).
Hints
    :class:`Hint`, :class:`HintAssignment`, :func:`hints`,
    :func:`hint_value`, :func:`set_hint`, :func:`set_hint_value`,
    :func:`remove_hint`, :func:`clear_hints` — text level, so they work on
    SQL that does not parse.
Rewriting
    :func:`rewrite` — a staged builder over one parse
    (``rewrite(text).select().allow(...).where().deny(...).sql()``), plus the
    one-shot :func:`rewrite_limit`, :func:`rewrite_select`,
    :func:`rewrite_where`.  All are span splices that keep everything else
    byte-identical.
Query blocks
    :class:`Query` — which clause the statement itself owns, and its
    subqueries.
Errors
    :class:`DorisError` is the base of every library error;
    :class:`RewriteError` is specific to rewriting and
    :class:`~doris_parser.parser.ParseError` (low-level) reports syntax
    errors with line, column and the expected tokens.

Implementation map (one concern per module): ``options``, ``internal``,
``nodes``, ``statement``, ``expression``, ``entry``, ``split``, ``hints``,
``rewrite``, ``format``.  The contract with the Go and Rust ports lives in
``docs/high-level-api.md``.
"""

from __future__ import annotations

from ..errors import DorisError
from .entry import parse, parse_expression, parse_one
from .expression import Expression
from .format import format_sql
from .hints import (
    Hint,
    HintAssignment,
    clear_hints,
    hint_value,
    hints,
    remove_hint,
    set_hint,
    set_hint_value,
)
from .nodes import SqlNode
from .options import Options
from .query import Query
from .rewrite import RewriteError, rewrite_limit, rewrite_select, rewrite_where
from .rewriter import LimitStage, Rewriter, SelectStage, WhereStage, rewrite
from .split import split_sql
from .statement import ColumnRef, Statement, TableRef

__all__ = [
    "ColumnRef",
    "DorisError",
    "Expression",
    "Hint",
    "HintAssignment",
    "LimitStage",
    "Options",
    "Query",
    "RewriteError",
    "Rewriter",
    "SelectStage",
    "SqlNode",
    "Statement",
    "TableRef",
    "clear_hints",
    "format_sql",
    "hint_value",
    "hints",
    "parse",
    "parse_expression",
    "parse_one",
    "remove_hint",
    "rewrite",
    "rewrite_limit",
    "rewrite_select",
    "rewrite_where",
    "set_hint",
    "set_hint_value",
    "split_sql",
    "WhereStage",
]
