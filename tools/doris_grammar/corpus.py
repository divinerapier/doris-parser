"""Extract SQL statements from the Apache Doris regression test suite.

The Doris repository ships ~8000 Groovy suites that execute SQL through
``sql("...")`` calls.  They are an excellent acceptance corpus for the parser:
real statements written by Doris developers over many years.

The extractor unwraps Groovy string literals (including triple quoted ones),
drops ``${...}`` interpolations (replaced by a neutral identifier or numeric
literal), and splits multi statement strings.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Iterator, Optional

SQL_CALL = re.compile(r"(?<![\w.])sql\s*[({\s]")


@dataclass
class Statement:
    sql: str
    suite: str
    line: int


def _decode_groovy_string(text: str, i: int) -> tuple[Optional[str], int]:
    """Decode a Groovy string literal starting at ``text[i]``."""
    n = len(text)
    if i >= n:
        return None, i
    quote = text[i]
    if quote not in "\"'":
        return None, i
    triple = text.startswith(quote * 3, i)
    if triple:
        j = i + 3
        end = quote * 3
    else:
        j = i + 1
        end = quote
    out: list[str] = []
    while j < n:
        if text.startswith(end, j):
            return "".join(out), j + len(end)
        ch = text[j]
        if ch == "\\" and j + 1 < n:
            nxt = text[j + 1]
            mapping = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "'": "'", "\\": "\\", "$": "$"}
            out.append(mapping.get(nxt, nxt))
            j += 2
            continue
        out.append(ch)
        j += 1
    return None, i


def _substitute_interpolation(sql: str) -> str:
    """Replace Groovy ``${...}`` interpolations with neutral placeholders."""

    def repl(m: re.Match) -> str:
        inner = m.group(1)
        if inner.strip().isdigit():
            return inner.strip()
        return "_sub"

    sql = re.sub(r"\$\{([^{}]*)\}", repl, sql)
    sql = sql.replace("$", "")
    return sql


def iter_suite_statements(path: str, suite: str) -> Iterator[Statement]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return
    for m in SQL_CALL.finditer(text):
        # ignore calls that appear inside a // line comment or /* */ block
        line_start = text.rfind("\n", 0, m.start()) + 1
        prefix = text[line_start : m.start()]
        if "//" in prefix:
            continue
        last_block = text.rfind("/*", 0, m.start())
        if last_block >= 0 and text.find("*/", last_block) > m.start():
            continue
        i = m.end()
        while i < len(text) and text[i] in " \t":
            i += 1
        if i >= len(text) or text[i] not in "\"'":
            continue
        literal, end = _decode_groovy_string(text, i)
        if literal is None:
            continue
        line = text.count("\n", 0, m.start()) + 1
        for stmt in split_statements(_substitute_interpolation(literal)):
            if stmt.strip():
                yield Statement(sql=stmt.strip(), suite=suite, line=line)


def split_statements(sql: str) -> list[str]:
    """Split a script on top level semicolons, respecting quotes/comments."""
    out: list[str] = []
    cur: list[str] = []
    i = 0
    n = len(sql)
    quote: Optional[str] = None
    while i < n:
        ch = sql[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                cur.append(sql[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
            cur.append(ch)
            i += 1
            continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch == ";":
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def iter_doris_corpus(doris_root: str, limit: Optional[int] = None) -> Iterator[Statement]:
    """Yield statements from every Groovy suite below ``doris_root``."""
    suites_dir = os.path.join(doris_root, "regression-test", "suites")
    count = 0
    for dirpath, _dirnames, filenames in os.walk(suites_dir):
        for fn in sorted(filenames):
            if not fn.endswith(".groovy"):
                continue
            path = os.path.join(dirpath, fn)
            suite = os.path.relpath(path, suites_dir)
            for stmt in iter_suite_statements(path, suite):
                yield stmt
                count += 1
                if limit is not None and count >= limit:
                    return
