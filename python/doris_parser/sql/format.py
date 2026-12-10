"""Lightweight clause-per-line formatting."""

from __future__ import annotations

from typing import Optional

from ..tree import Token
from .internal import _tokens
from .options import Options


_BREAK_BEFORE = {
    "SELECT",
    "FROM",
    "WHERE",
    "GROUP",
    "HAVING",
    "QUALIFY",
    "ORDER",
    "LIMIT",
    "OFFSET",
    "UNION",
    "INTERSECT",
    "EXCEPT",
    "JOIN",
    "ON",
    "VALUES",
    "SET",
    "WITH",
}

_NO_SPACE_BEFORE = {",", ")", ";", "]", "."}

_NO_SPACE_AFTER = {"(", "[", "."}

_COMMENT_TOKENS = {"SIMPLE_COMMENT", "BRACKETED_COMMENT"}


def _format_tokens(tokens: list[Token], indent: int) -> str:
    out: list[str] = []
    depth = 0
    prev: Optional[str] = None
    for token in tokens:
        text = token.text
        upper = text.upper()
        if prev is None:
            out.append(text)
        elif upper in _BREAK_BEFORE and prev not in _NO_SPACE_AFTER:
            out.append("\n" + " " * (indent * depth))
            out.append(text)
        elif text in _NO_SPACE_BEFORE or prev in _NO_SPACE_AFTER:
            out.append(text)
        else:
            out.append(" ")
            out.append(text)
        if text in ("(", "["):
            depth += 1
        elif text in (")", "]"):
            depth = max(0, depth - 1)
        prev = text
    return "".join(out)


def format_sql(text: str, indent: int = 2) -> str:
    """Lightweight clause-per-line formatting of a SQL string.

    It only normalises whitespace: keywords keep their case, expressions are
    not reordered.  Line breaks are inserted before top-level and nested
    clause keywords (``SELECT``, ``FROM``, ``WHERE``, ...), indented by the
    parenthesis depth.
    """
    toks = _tokens(text, Options())
    kept = [
        t
        for t in toks
        if t.kind != 0 and (t.channel == 0 or (t.channel in (1, 2) and t.name != "WS"))
    ]
    return _format_tokens(kept, indent)
