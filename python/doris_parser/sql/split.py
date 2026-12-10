"""Splitting a script on top-level semicolons."""

from __future__ import annotations

from typing import Optional

from .internal import _tokens
from .options import Options


def split_sql(text: str, options: Optional[Options] = None) -> list[str]:
    """Split a script into individual statements.

    Semicolons inside string literals, identifiers, comments or parentheses do
    not split.  The returned statements are trimmed and carry no trailing
    semicolon; pieces without any real token (for example a trailing comment)
    are dropped.

        >>> split_sql("select 1; insert into t values (2);")
        ['select 1', 'insert into t values (2)']
        >>> split_sql("select ';' as s; -- trailing")
        ["select ';' as s"]
    """
    options = options or Options()
    toks = _tokens(text, options)
    parts: list[str] = []
    start = 0
    depth = 0
    seen_token = False
    for token in toks:
        if token.kind == 0:
            break
        if token.channel != 0:
            continue
        if token.text in ("(", "["):
            depth += 1
        elif token.text in (")", "]"):
            depth = max(0, depth - 1)
        elif token.text == ";" and depth == 0:
            if seen_token:
                piece = text[start : token.start].strip()
                if piece:
                    parts.append(piece)
            start = token.end
            seen_token = False
            continue
        seen_token = True
    if seen_token:
        piece = text[start:].strip()
        if piece:
            parts.append(piece)
    return parts
