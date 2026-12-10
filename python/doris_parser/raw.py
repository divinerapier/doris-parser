"""Low-level API: lexer, parser VM, raw parse trees and parse tables.

This module exists so the two layers are explicit:

* ``doris_parser`` / ``doris_parser.raw`` — the raw layer.  Parse *any* rule of
  ``DorisParser.g4``, inspect the raw tree (tokens, element labels, spans),
  work with the lexer or the parse tables directly.  Nothing in it is opinionated
  about statements.
* ``doris_parser.sql`` — the high-level, sqlglot-style layer documented in
  ``docs/high-level-api.md``.

Everything here is a re-export of the root package; it is provided so that
imports read as the intended layer::

    from doris_parser import raw
    tree = raw.parse("select 1", "expressionWithEof")

The low-level API is stable and safe to use directly.
"""

from __future__ import annotations

from . import __version__, parse, tables, tokenize
from .errors import DorisError
from .lexer import LexError, Lexer
from .parser import ParseError, Parser
from .tables import (
    OP_ALT_END,
    OP_ANY,
    OP_BLOCK_END,
    OP_CHECK_FOLLOW,
    OP_CHOICE,
    OP_EOF,
    OP_JMP,
    OP_LABEL_ATTACH,
    OP_LABEL_MARK,
    OP_NOTSET,
    OP_OPT,
    OP_PLUS,
    OP_PRED,
    OP_RULE,
    OP_RULE_PREC,
    OP_SET,
    OP_SPLIT,
    OP_STAR,
    OP_TOKEN,
    Tables,
)
from .tree import Node, Token

__all__ = [
    "DorisError",
    "LexError",
    "Lexer",
    "Node",
    "OP_ALT_END",
    "OP_ANY",
    "OP_BLOCK_END",
    "OP_CHECK_FOLLOW",
    "OP_CHOICE",
    "OP_EOF",
    "OP_JMP",
    "OP_LABEL_ATTACH",
    "OP_LABEL_MARK",
    "OP_NOTSET",
    "OP_OPT",
    "OP_PLUS",
    "OP_PRED",
    "OP_RULE",
    "OP_RULE_PREC",
    "OP_SET",
    "OP_SPLIT",
    "OP_STAR",
    "OP_TOKEN",
    "ParseError",
    "Parser",
    "Tables",
    "Token",
    "__version__",
    "parse",
    "tables",
    "tokenize",
]
