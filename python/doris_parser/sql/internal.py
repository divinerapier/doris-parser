"""Internal plumbing of the high-level layer (not public API).

Tokenising, parsing one rule and the small text helpers shared by the
concern modules live here so that ``nodes``, ``statement``, ``hints``,
``rewrite`` and ``format`` stay independent of each other.
"""

from __future__ import annotations

from .. import tables as _tables_fn
from ..lexer import Lexer
from ..parser import Parser
from ..tree import Node, Token
from .options import Options


def _tokens(text: str, options: Options) -> list[Token]:
    lexer = Lexer(
        text,
        _tables_fn(),
        no_backslash_escapes=options.no_backslash_escapes,
        case_sensitive=options.case_sensitive,
    )
    return lexer.tokenize()


def _raw_parse(text: str, rule: str, options: Options) -> tuple[Node, list[Token]]:
    toks = _tokens(text, options)
    parser = Parser(_tables_fn(), toks, ansi_sql_syntax=options.ansi_sql_syntax)
    return parser.parse(rule), toks


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in _QUOTES:
        return text[1:-1]
    return text

_QUOTES = ("`", '"', "'")


def _normalize_column(name: str) -> str:
    parts = [_unquote(part) for part in name.strip().split(".")]
    return parts[-1].lower() if parts else ""
