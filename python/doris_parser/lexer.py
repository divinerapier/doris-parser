"""DFA driven lexer for the Doris SQL dialect."""

from __future__ import annotations

from .errors import DorisError
from .tables import Tables
from .tree import Token

EOF_KIND = 0
DEFAULT_CHANNEL = 0


class LexError(DorisError):
    """Raised for input the lexer cannot classify (should not happen: the
    grammar ends with an ``UNRECOGNIZED`` catch-all rule)."""


def _nested_block_comment(source: str, i: int) -> int:
    """Match a ``/* ... */`` comment starting at ``i`` (length in code points).

    This mirrors the ANTLR lexer semantics of
    ``COMMENT_START ( BRACKETED_COMMENT | . )*? '*/'`` exactly.  The lazy loop
    exits at the first ``*/`` that is not consumed by a *complete* nested
    comment, and a nested comment that cannot be closed degrades to ordinary
    characters::

        /* a /* b */ c */   -> the whole string is one comment
        /* a */ b */        -> the first ``*/`` closes the comment
        /* a /* b */        -> the inner ``/*`` degrades, comment ends at ``*/``

    ``loop[j]`` is the end offset of the loop scanning from ``j`` (``-1`` when
    the loop cannot terminate); computing it right to left keeps this linear.
    """
    n = len(source)
    if not source.startswith("/*", i):
        return 0
    if source.find("*/", i + 2) < 0:
        return 0  # nothing can close this comment
    loop = [-1] * (n + 1)
    for j in range(n - 1, i, -1):
        if source.startswith("*/", j):
            loop[j] = j + 2
        elif source.startswith("/*", j):
            inner = loop[j + 2] if j + 2 <= n else -1
            r = loop[inner] if 0 < inner <= n else -1
            if r < 0:
                r = loop[j + 1]
            loop[j] = r
        else:
            loop[j] = loop[j + 1]
    end = loop[i + 2] if i + 2 <= n else -1
    return 0 if end < 0 else end - i


_SPECIAL_MATCHERS = {"nested_block_comment": _nested_block_comment}


def _upper_cp(cp: int) -> int:
    """Mirror ``Character.toUpperCase`` for a single code point."""
    if 0x61 <= cp <= 0x7A:  # fast ASCII path
        return cp - 32
    up = chr(cp).upper()
    return ord(up) if len(up) == 1 else cp


def _accept_predicate(name: str, source: str, pos: int, fold_case: bool) -> bool:
    """Evaluate a lexer accept-time predicate against the lookahead."""
    n = len(source)
    nxt = (
        _upper_cp(ord(source[pos]))
        if (pos < n and fold_case)
        else (ord(source[pos]) if pos < n else -1)
    )
    if name == "is_valid_decimal":
        # Mirrors DorisLexer.isValidDecimal(): the character following the
        # token must not continue an identifier (uppercase letters, digits and
        # underscores only -- the original Java predicate is case sensitive).
        if nxt >= 0x41 and nxt <= 0x5A:
            return False
        if nxt >= 0x30 and nxt <= 0x39:
            return False
        if nxt == 0x5F:
            return False
        return True
    raise LexError(f"unknown lexer accept predicate {name!r}")


class Lexer:
    """Tokenize Doris SQL.

    ``no_backslash_escapes`` selects the string literal rules used when the
    server runs with ``BACKSLASH_ESCAPES`` disabled (``NO_BACKSLASH_ESCAPES``
    SQL mode).  ``case_sensitive`` disables the keyword case folding Doris
    applies by default (``CaseInsensitiveStream``).  Both flags mirror the
    options of the Go and Rust runtimes.
    """

    def __init__(
        self,
        source: str,
        tables: Tables,
        *,
        no_backslash_escapes: bool = False,
        case_sensitive: bool = False,
    ) -> None:
        self.source = source
        self.tables = tables
        self.tokens_t = tables.tokens
        self.case_sensitive = case_sensitive
        variants = self.tokens_t.variants
        self.dfa = (
            variants[1] if (no_backslash_escapes and len(variants) > 1) else variants[0]
        )
        self.n = len(source)
        self.toks: list[Token] = []

    # -- DFA scan --------------------------------------------------------
    def _scan_dfa(self, pos: int) -> tuple[int, int]:
        dfa = self.dfa
        src = self.source
        n = self.n
        state = 0
        best_kind = 0
        best_len = 0
        p = pos
        accept = dfa.accept
        preds = self.tokens_t.rule_accept_pred
        fold = not self.case_sensitive
        while p < n:
            cp = ord(src[p])
            if fold:
                cp = _upper_cp(cp)
            state = dfa.step(state, cp)
            if state < 0:
                break
            p += 1
            kind = accept[state]
            if kind:
                pred = preds[kind - 1] if kind - 1 < len(preds) else None
                if pred is None or _accept_predicate(pred, src, p, fold):
                    best_kind = kind
                    best_len = p - pos
        return best_kind, best_len

    def _scan_special(self, pos: int) -> tuple[int, int]:
        best_kind = 0
        best_len = 0
        for sp in self.tokens_t.special:
            matcher = _SPECIAL_MATCHERS.get(sp.matcher)
            if matcher is None:
                raise LexError(f"unsupported special lexer rule {sp.matcher!r}")
            ln = matcher(self.source, pos)
            if ln and (ln > best_len or (ln == best_len and sp.kind < best_kind)):
                best_kind = sp.kind
                best_len = ln
        return best_kind, best_len

    # -- public ----------------------------------------------------------
    def tokenize(self) -> list[Token]:
        src = self.source
        n = self.n
        pos = 0
        line = 1
        col = 1
        toks = self.toks
        rule_cmd = self.tokens_t.rule_command
        rule_names = self.tokens_t.token_names
        specials = {sp.kind: sp.command for sp in self.tokens_t.special}
        while pos < n:
            kind, length = self._scan_dfa(pos)
            skind, slen = self._scan_special(pos)
            if slen > length or (slen == length and slen and skind < kind):
                kind, length = skind, slen
            if length == 0:
                raise LexError(f"cannot tokenize input at line {line}, column {col}")
            text = src[pos : pos + length]
            cmd = specials.get(kind)
            if cmd is None:
                cmd = rule_cmd[kind - 1] if kind - 1 < len(rule_cmd) else None
            channel = DEFAULT_CHANNEL
            emit = True
            if cmd:
                ctype = cmd.get("type")
                if ctype == "skip":
                    emit = False
                elif ctype == "channel":
                    channel = int(cmd.get("value") or 0)
                elif ctype == "type":
                    kind = int(cmd.get("value") or kind)
                elif ctype == "more":
                    # not used by the Doris grammar; keep the text flowing
                    emit = False
            if emit:
                name = (
                    rule_names[kind - 1]
                    if 0 < kind <= len(rule_names)
                    else "UNRECOGNIZED"
                )
                toks.append(
                    Token(
                        kind=kind,
                        name=name,
                        text=text,
                        line=line,
                        column=col,
                        channel=channel,
                        start=pos,
                    )
                )
            # advance line/column
            for ch in text:
                if ch == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
            pos += length
        toks.append(
            Token(
                kind=EOF_KIND,
                name="EOF",
                text="",
                line=line,
                column=col,
                channel=DEFAULT_CHANNEL,
                start=n,
            )
        )
        return toks
