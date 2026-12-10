"""Reading and editing ``/*+ ... */`` hint blocks (text level)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple, Optional

from ..tree import Token
from .internal import _tokens, _unquote
from .options import Options


class HintAssignment(NamedTuple):
    """One assignment of a hint's argument list.

    ``key`` is the name without quotes and ``value`` the raw source text of
    the right-hand side (``None`` when the assignment has none).
    """

    key: str
    value: Optional[str]


@dataclass
class Hint:
    """One hint statement inside a ``/*+ ... */`` block."""

    name: str
    args: Optional[str]
    assignments: list[HintAssignment]
    text: str


@dataclass
class _Hint:
    name: str
    args: Optional[str]
    assignments: list[HintAssignment]
    text: str
    block_start: int
    block_end: int
    stmt_start: int
    stmt_end: int
    args_start: int  # offset just after '(' (or -1)
    args_end: int  # offset of ')' (or -1)
    assignments_spans: list[tuple[str, Optional[str], int, int, int]]


def _is_identifier_token(token: Token) -> bool:
    if token.channel != 0:
        return False
    if token.name in ("IDENTIFIER", "BACKQUOTED_IDENTIFIER"):
        return True
    return all(ch.isalnum() or ch == "_" for ch in token.text) and token.text[:1].isalpha()


def _parse_hint_args(args: str, base: int, options: Options) -> list[tuple[str, Optional[str], int, int, int]]:
    """Parse ``k=v`` assignments; returns (key, value, key_start, value_start, end)."""
    toks = [t for t in _tokens(args, options) if t.kind != 0 and t.channel == 0]
    out: list[tuple[str, Optional[str], int, int, int]] = []
    i = 0
    while i < len(toks):
        token = toks[i]
        if not _is_identifier_token(token):
            i += 1
            continue
        if i + 1 >= len(toks) or toks[i + 1].text != "=":
            i += 1
            continue
        key_start = base + token.start
        value_start = base + toks[i + 1].end
        depth = 0
        j = i + 2
        value_end = base + len(args)
        while j < len(toks):
            text_ = toks[j].text
            if text_ in ("(", "[", "{"):
                depth += 1
            elif text_ in (")", "]", "}"):
                depth = max(0, depth - 1)
            if depth == 0 and text_ == ",":
                value_end = base + toks[j].start
                break
            if (
                depth == 0
                and _is_identifier_token(toks[j])
                and j + 1 < len(toks)
                and toks[j + 1].text == "="
            ):
                value_end = base + toks[j].start
                break
            j += 1
        value = args[value_start - base : value_end - base].strip()
        end = value_end
        while end > value_start and args[end - base - 1 : end - base] in (" ", "\t", ","):
            end -= 1
        out.append((_unquote(token.text), value, key_start, value_start, end))
        i = j
    return out


def _hint_statements(text: str, options: Options) -> list[_Hint]:
    out: list[_Hint] = []
    for token in _tokens(text, options):
        if token.name != "BRACKETED_COMMENT" or not token.text.startswith("/*+"):
            continue
        inner_start = token.start + 3
        inner_end = token.end
        if text[max(inner_start, inner_end - 2) : inner_end] == "*/":
            inner_end -= 2
        inner = text[inner_start:inner_end]
        toks = [t for t in _tokens(inner, options) if t.kind != 0 and t.channel == 0]
        i = 0
        while i < len(toks):
            if toks[i].text == ",":
                i += 1
                continue
            name_token = toks[i]
            if not _is_identifier_token(name_token):
                i += 1
                continue
            stmt_start = inner_start + name_token.start
            stmt_end = inner_start + name_token.end
            args: Optional[str] = None
            args_start = args_end = -1
            i += 1
            if i < len(toks) and toks[i].text == "(":
                depth = 0
                j = i
                while j < len(toks):
                    if toks[j].text == "(":
                        depth += 1
                    elif toks[j].text == ")":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                if j >= len(toks):
                    break
                args_start = inner_start + toks[i].end
                args_end = inner_start + toks[j].start
                args = text[args_start:args_end]
                stmt_end = inner_start + toks[j].end
                i = j + 1
            assignments = (
                _parse_hint_args(args, args_start, options) if args is not None else []
            )
            public = [HintAssignment(_unquote(k), v) for k, v, _ks, _vs, _e in assignments]
            out.append(
                _Hint(
                    name=_unquote(name_token.text),
                    args=args,
                    assignments=public,
                    text=text[stmt_start:stmt_end],
                    block_start=token.start,
                    block_end=token.end,
                    stmt_start=stmt_start,
                    stmt_end=stmt_end,
                    args_start=args_start,
                    args_end=args_end,
                    assignments_spans=assignments,
                )
            )
    return out


def hints(text: str, options: Optional[Options] = None) -> list[Hint]:
    """Every hint statement of ``text``, in source order.

        >>> hints("select /*+ SET_VAR(a=1), leading(t1 t2) */ 1")
        [Hint(name='SET_VAR', ...), Hint(name='leading', ...)]
    """
    options = options or Options()
    return [
        Hint(h.name, h.args, list(h.assignments), h.text)
        for h in _hint_statements(text, options)
    ]


def hint_value(text: str, key: str, options: Optional[Options] = None) -> Optional[str]:
    """Value of a hint assignment key, or the raw args of a hint with that name.

    Assignment keys win over hint names; the comparison is case insensitive.
    Returns ``None`` when nothing matches.
    """
    options = options or Options()
    wanted = key.lower()
    parsed = _hint_statements(text, options)
    for hint in parsed:
        for name, value, _ks, _vs, _end in hint.assignments_spans:
            if name.lower() == wanted:
                return value or ""
    for hint in parsed:
        if hint.name.lower() == wanted:
            return hint.args or ""
    return None


def _render_block(statements: list[tuple[str, Optional[str]]]) -> str:
    rendered = ", ".join(
        name if args is None else f"{name}({args})" for name, args in statements
    )
    return f"/*+ {rendered} */"


def _block_statements(text: str, block_start: int, options: Options) -> list[_Hint]:
    return [
        h for h in _hint_statements(text, options) if h.block_start == block_start
    ]


def _hint_anchor(text: str, options: Options) -> int:
    """Offset where a new hint block belongs (after SELECT, else after token 1)."""
    toks = [t for t in _tokens(text, options) if t.kind != 0 and t.channel == 0]
    if not toks:
        return 0
    for token in toks:
        if token.name == "SELECT":
            return token.end
    return toks[0].end


def _insert_block(text: str, block: str, options: Options) -> str:
    """Put a fresh hint block right after the query's leading keyword."""
    if not text.strip():
        return block
    anchor = _hint_anchor(text, options)
    after = text[anchor:].lstrip(" ")
    if after:
        return text[:anchor] + " " + block + " " + after
    return text[:anchor] + " " + block


def set_hint(
    text: str,
    name: str,
    args: Optional[str] = None,
    options: Optional[Options] = None,
) -> str:
    """Set or replace one hint statement (by name).

        >>> set_hint("select 1", "SET_VAR", "a=1")
        'select /*+ SET_VAR(a=1) */ 1'
    """
    options = options or Options()
    parsed = _hint_statements(text, options)
    for hint in parsed:
        if hint.name.lower() != name.lower():
            continue
        replacement = name if args is None else f"{name}({args})"
        return text[: hint.stmt_start] + replacement + text[hint.stmt_end :]
    if parsed:
        block_start = parsed[0].block_start
        block = _block_statements(text, block_start, options)
        statements = [(h.name, h.args) for h in block]
        statements.append((name, args))
        return text[:block_start] + _render_block(statements) + text[block[-1].block_end :]
    return _insert_block(text, _render_block([(name, args)]), options)


def set_hint_value(
    text: str,
    key: str,
    value: str,
    hint_name: str = "SET_VAR",
    options: Optional[Options] = None,
) -> str:
    """Add or update a ``key=value`` assignment.

    An existing assignment with that key is updated in place; otherwise the
    assignment is appended to an existing hint named ``hint_name``, or a new
    ``/*+ hint_name(key=value) */`` block is created.
    """
    options = options or Options()
    parsed = _hint_statements(text, options)
    for hint in parsed:
        for name, _value, _ks, value_start, value_end in hint.assignments_spans:
            if name.lower() != key.lower():
                continue
            return text[:value_start] + value + text[value_end:]
    for hint in parsed:
        if hint.name.lower() != hint_name.lower():
            continue
        if hint.args is None:
            replacement = f"{hint.name}({key}={value})"
        else:
            replacement = f"{hint.name}({hint.args.rstrip()}, {key}={value})"
        return text[: hint.stmt_start] + replacement + text[hint.stmt_end :]
    if parsed:
        block_start = parsed[0].block_start
        block = _block_statements(text, block_start, options)
        statements = [(h.name, h.args) for h in block]
        for index, (name, args) in enumerate(statements):
            if name.lower() == hint_name.lower():
                statements[index] = (name, f"{args}, {key}={value}" if args else f"{key}={value}")
                break
        else:
            statements.append((hint_name, f"{key}={value}"))
        return text[:block_start] + _render_block(statements) + text[block[-1].block_end :]
    return _insert_block(text, _render_block([(hint_name, f"{key}={value}")]), options)


def remove_hint(text: str, key: str, options: Optional[Options] = None) -> str:
    """Remove a hint assignment by key, or a whole hint statement by name."""
    options = options or Options()
    wanted = key.lower()
    parsed = _hint_statements(text, options)
    if not parsed:
        return text
    edits: list[tuple[int, int, str]] = []
    blocks: dict[int, list[_Hint]] = {}
    for hint in parsed:
        blocks.setdefault(hint.block_start, []).append(hint)
    for block_start, block in blocks.items():
        kept: list[tuple[str, Optional[str]]] = []
        changed = False
        for hint in block:
            if hint.name.lower() == wanted:
                changed = True
                continue
            args = hint.args
            if args is not None:
                dropped = [s for s in hint.assignments_spans if s[0].lower() == wanted]
                if dropped:
                    changed = True
                    new_args = args
                    for _name, _value, key_start, _vs, end in sorted(dropped, reverse=True):
                        rel_start = key_start - hint.args_start
                        rel_end = end - hint.args_start
                        new_args = new_args[:rel_start] + new_args[rel_end:]
                    new_args = _tidy_args(new_args)
                    if not new_args:
                        # the statement only carried the removed assignment
                        continue
                    args = new_args
            kept.append((hint.name, args))
        if not changed:
            continue
        if kept:
            edits.append((block[0].block_start, block[-1].block_end, _render_block(kept)))
        else:
            start = block[0].block_start
            if start > 0 and text[start - 1] == " ":
                start -= 1
            edits.append((start, block[-1].block_end, ""))
    for start, end, replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def _tidy_args(args: str) -> str:
    out = args.strip()
    while "  " in out:
        out = out.replace("  ", " ")
    while ", ," in out:
        out = out.replace(", ,", ",")
    while ",," in out:
        out = out.replace(",,", ",")
    out = out.strip()
    while out.startswith(","):
        out = out[1:].strip()
    while out.endswith(","):
        out = out[:-1].strip()
    while ", )" in out:
        out = out.replace(", )", ")")
    out = out.replace(" ,", ",")
    return out


def clear_hints(text: str, options: Optional[Options] = None) -> str:
    """Remove every ``/*+ ... */`` hint block from ``text``."""
    options = options or Options()
    spans = [
        (token.start, token.end)
        for token in _tokens(text, options)
        if token.name == "BRACKETED_COMMENT" and token.text.startswith("/*+")
    ]
    for start, end in sorted(spans, reverse=True):
        if start > 0 and text[start - 1] == " ":
            start -= 1
        text = text[:start] + text[end:]
    return text
