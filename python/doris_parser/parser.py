"""Backtracking virtual machine that executes compiled Doris grammar programs.

The generated program is a flat array of ``[opcode, a, b]`` triples.  Rules are
executed by trying their alternatives in grammar order; directly
left-recursive rules are executed as Pratt parsers using the precedence
information compiled into their suffix alternatives.

The VM keeps every choice point restorable, so the full parse tree is built
incrementally and thrown away on backtracking.  Only failures are recorded for
error reporting: the furthest token position reached and the token names that
were expected there.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Optional

from .errors import DorisError
from .tables import (
    OP_ALT_END,
    OP_CHECK_FOLLOW,
    OP_CHOICE,
    OP_ANY,
    OP_BLOCK_END,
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

DEFAULT_MAX_DEPTH = 2500


class ParseError(DorisError):
    """A syntax error with position, expectation set and rule stack."""

    def __init__(
        self,
        message: str,
        *,
        line: int = 0,
        column: int = 0,
        offset: int = 0,
        expected: tuple[str, ...] = (),
        rule_stack: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column
        self.offset = offset
        self.expected = expected
        self.rule_stack = rule_stack

    #: how many expected tokens ``str()`` prints before summarising
    MAX_EXPECTED_IN_MESSAGE = 12

    def __str__(self) -> str:  # pragma: no cover - formatting helper
        loc = f"line {self.line}:{self.column}" if self.line else "input"
        extra = ""
        if self.expected:
            shown = self.expected[: self.MAX_EXPECTED_IN_MESSAGE]
            extra = " expecting " + ", ".join(shown)
            if len(self.expected) > len(shown):
                extra += f" (+{len(self.expected) - len(shown)} more)"
        return f"syntax error at {loc}: {self.message}{extra}"


@dataclass(slots=True)
class _Snap:
    pos: int
    nchildren: int
    nevents: int
    nmarks: int


class Parser:
    def __init__(
        self,
        tables: Tables,
        tokens: list[Token],
        *,
        ansi_sql_syntax: bool = False,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_steps: Optional[int] = None,
    ) -> None:
        self.tables = tables
        self.t = tables.parser
        self.source_tokens = tokens
        self.toks = [t for t in tokens if t.channel == 0]
        if not self.toks or self.toks[-1].kind != 0:
            raise ValueError("token stream must end with EOF")
        self.pos = 0
        self.ansi_sql_syntax = ansi_sql_syntax
        self.max_depth = max_depth
        self.max_steps = max_steps
        self.steps = 0
        self.depth = 0
        self.marks: list[tuple[Node, int]] = []
        self.max_pos = -1
        self.expected: set[int] = set()
        self.rule_stack: list[str] = []
        self.fail_stack: list[str] = []
        self.pred_values = {
            "ansi_sql": ansi_sql_syntax,
            "not_ansi_sql": not ansi_sql_syntax,
        }
        # each grammar nesting level costs a handful of Python frames
        wanted = max(10000, max_depth * 8)
        if wanted > sys.getrecursionlimit():
            sys.setrecursionlimit(wanted)

    # -- public ----------------------------------------------------------
    def parse(self, rule_name: str) -> Node:
        ri = self.tables.rule_by_name.get(rule_name)
        if ri is None:
            raise ValueError(f"unknown parser rule {rule_name!r}")
        node = self._parse_rule(ri, 0)
        if node is None:
            raise self._syntax_error()
        tok = self._peek()
        if tok.kind != 0:
            self.max_pos = self.pos
            self.expected = set()
            raise self._syntax_error(f"extraneous input {tok.text!r} after {rule_name}")
        from .tree import finalize

        finalize(node)
        return node

    # -- error reporting -------------------------------------------------
    def _peek(self) -> Token:
        if self.pos < len(self.toks):
            return self.toks[self.pos]
        return self.toks[-1]

    def _fail(self, kind: int) -> None:
        if self.pos > self.max_pos:
            self.max_pos = self.pos
            self.expected = {kind}
            self.fail_stack = list(self.rule_stack)
        elif self.pos == self.max_pos:
            self.expected.add(kind)

    def _syntax_error(self, message: Optional[str] = None) -> ParseError:
        tok = (
            self.toks[self.max_pos]
            if 0 <= self.max_pos < len(self.toks)
            else self._peek()
        )
        expected = tuple(
            sorted({self.tables.token_display(k) for k in self.expected}),
        )
        if message is None:
            message = (
                f"unexpected input {tok.text!r}"
                if tok.text
                else "unexpected end of input"
            )
        return ParseError(
            message,
            line=tok.line,
            column=tok.column,
            offset=tok.start,
            expected=expected,
            rule_stack=tuple(self.fail_stack),
        )

    # -- state handling --------------------------------------------------
    def _save(self, node: Node) -> _Snap:
        return _Snap(self.pos, len(node.children), len(node._events), len(self.marks))

    def _restore(self, node: Node, snap: _Snap) -> None:
        self.pos = snap.pos
        del node.children[snap.nchildren :]
        del node._events[snap.nevents :]
        del self.marks[snap.nmarks :]

    # -- alternative prediction ------------------------------------------
    def _prefer(self, alts: list, tok_kind: int) -> list:
        """Order alternatives like ANTLR's adaptive prediction.

        Alternatives whose FIRST set contains the lookahead are tried first
        (in grammar order), the remaining ones afterwards.  This makes a
        nullable alternative stop shadowing a sibling that actually matches
        the input.
        """
        if len(alts) <= 1:
            return alts
        sets = self.t.sets
        definite: list = []
        optional: list = []
        rest: list = []
        for alt in alts:
            fs = alt.first_set
            if 0 <= fs < len(sets) and tok_kind in sets[fs]:
                if getattr(alt, "nullable", False):
                    optional.append(alt)
                else:
                    definite.append(alt)
            else:
                rest.append(alt)
        if not definite and not optional:
            return alts
        return definite + optional + rest

    # -- rule execution --------------------------------------------------
    def _parse_rule(self, ri: int, min_prec: int) -> Optional[Node]:
        self.depth += 1
        self.rule_stack.append(self.t.rules[ri].name)
        if self.depth > self.max_depth:
            raise ParseError("expression is nested too deeply")
        try:
            rule = self.t.rules[ri]
            if rule.kind == 0:
                for alt in self._prefer(rule.alts, self._peek().kind):
                    start_tok = self.pos
                    nmarks = len(self.marks)
                    node = Node(rule.name, alt.label, self.toks[start_tok].start)
                    r = self._run(alt.pc, node)
                    if r is not None:
                        self._finish_node(node, start_tok)
                        return node
                    self.pos = start_tok
                    del self.marks[nmarks:]
                return None
            return self._parse_lr(rule, min_prec)
        finally:
            self.rule_stack.pop()
            self.depth -= 1

    def _finish_node(self, node: Node, start_tok: int) -> None:
        if start_tok < len(self.toks):
            # left recursive suffix nodes already carry the left operand start
            node.start = min(node.start, self.toks[start_tok].start)
        if self.pos > start_tok:
            last = self.toks[self.pos - 1]
            node.end = last.start + len(last.text)
        else:
            node.end = node.start

    def _parse_lr(self, rule, min_prec: int) -> Optional[Node]:
        base: Optional[Node] = None
        for alt in self._prefer(rule.primaries, self._peek().kind):
            start_tok = self.pos
            nmarks = len(self.marks)
            node = Node(rule.name, alt.label, self.toks[start_tok].start)
            r = self._run(alt.pc, node)
            if r is not None:
                self._finish_node(node, start_tok)
                base = node
                break
            self.pos = start_tok
            del self.marks[nmarks:]
        if base is None:
            return None
        cur = base
        while True:
            chosen = None
            suffix_list = [
                (si, sf) for si, sf in enumerate(rule.suffixes) if sf.prec >= min_prec
            ]
            tok_kind = self._peek().kind
            suffix_list = self._prefer([sf for _si, sf in suffix_list], tok_kind)
            index_of = {id(sf): si for si, sf in enumerate(rule.suffixes)}
            for sf in suffix_list:
                si = index_of[id(sf)]
                start_tok = self.pos
                nmarks = len(self.marks)
                node = Node(rule.name, sf.label, cur.start)
                node.children.append(cur)
                head_label = (
                    rule.suffix_head_label[si]
                    if si < len(rule.suffix_head_label)
                    else ""
                )
                if head_label:
                    node._events.append((head_label, 0))
                r = self._run(sf.pc, node)
                if r is not None:
                    self._finish_node(node, start_tok)
                    chosen = node
                    break
                self.pos = start_tok
                del self.marks[nmarks:]
            if chosen is None:
                break
            cur = chosen
        return cur

    def _run(self, pc: int, node: Node) -> Optional[int]:
        """Execute until an ALT_END/BLOCK_END terminator; return its pc."""
        prog = self.t.program
        while True:
            self.steps += 1
            if self.max_steps is not None and self.steps > self.max_steps:
                raise ParseError("parser step budget exceeded")
            op = prog[pc]
            a = prog[pc + 1]
            b = prog[pc + 2]
            pc += 3
            if op == OP_TOKEN:
                tok = (
                    self.toks[self.pos] if self.pos < len(self.toks) else self.toks[-1]
                )
                if tok.kind != a:
                    self._fail(a)
                    return None
                node.children.append(tok)
                self.pos += 1
            elif op == OP_SET:
                tok = (
                    self.toks[self.pos] if self.pos < len(self.toks) else self.toks[-1]
                )
                if tok.kind not in self.t.sets[a]:
                    for k in self.t.sets[a]:
                        self._fail(k)
                    return None
                node.children.append(tok)
                self.pos += 1
            elif op == OP_NOTSET:
                tok = (
                    self.toks[self.pos] if self.pos < len(self.toks) else self.toks[-1]
                )
                if tok.kind in self.t.sets[a]:
                    self._fail(tok.kind)
                    return None
                node.children.append(tok)
                self.pos += 1
            elif op == OP_ANY:
                tok = (
                    self.toks[self.pos] if self.pos < len(self.toks) else self.toks[-1]
                )
                if tok.kind == 0:
                    self._fail(tok.kind)
                    return None
                node.children.append(tok)
                self.pos += 1
            elif op == OP_EOF:
                tok = (
                    self.toks[self.pos] if self.pos < len(self.toks) else self.toks[-1]
                )
                if tok.kind != 0:
                    self._fail(0)
                    return None
                node.children.append(tok)
                self.pos += 1
            elif op == OP_RULE or op == OP_RULE_PREC:
                child = self._parse_rule(a, b if op == OP_RULE_PREC else 0)
                if child is None:
                    return None
                node.children.append(child)
            elif op == OP_CHOICE:
                table = self.t.choice_tables[a]
                tok_kind = self._peek().kind
                sets = self.t.sets
                tried: set[int] = set()
                order: list[int] = []
                for want_nullable in (False, True):
                    for idx, (bpc, setid, nullable) in enumerate(table):
                        if idx in tried:
                            continue
                        if bool(nullable) is not want_nullable:
                            continue
                        if 0 <= setid < len(sets) and tok_kind in sets[setid]:
                            order.append(idx)
                            tried.add(idx)
                for idx in range(len(table)):
                    if idx not in tried:
                        order.append(idx)
                for idx in order:
                    bpc = table[idx][0]
                    snap = self._save(node)
                    r = self._run(bpc, node)
                    if r is not None:
                        return r
                    self._restore(node, snap)
                return None
            elif op == OP_SPLIT:
                snap = self._save(node)
                r = self._run(pc, node)
                if r is not None:
                    return r
                self._restore(node, snap)
                pc = a
            elif op == OP_JMP:
                pc = a
            elif op == OP_STAR:
                body, after = a, b
                while True:
                    snap = self._save(node)
                    before = self.pos
                    r = self._run(body, node)
                    if r is None:
                        self._restore(node, snap)
                        break
                    if self.pos == before:
                        break
                pc = after
            elif op == OP_PLUS:
                body, after = a, b
                snap = self._save(node)
                r = self._run(body, node)
                if r is None:
                    self._restore(node, snap)
                    return None
                while True:
                    snap = self._save(node)
                    before = self.pos
                    r = self._run(body, node)
                    if r is None:
                        self._restore(node, snap)
                        break
                    if self.pos == before:
                        break
                pc = after
            elif op == OP_OPT:
                body, after = a, b
                snap = self._save(node)
                r = self._run(body, node)
                if r is None:
                    self._restore(node, snap)
                pc = after
            elif op == OP_BLOCK_END or op == OP_ALT_END:
                return pc - 3
            elif op == OP_CHECK_FOLLOW:
                pos = self.pos
                if pos < len(self.toks) - 1:
                    fs = a
                    if (
                        0 <= fs < len(self.t.sets)
                        and self.toks[pos].kind not in self.t.sets[fs]
                    ):
                        return None
            elif op == OP_LABEL_MARK:
                self.marks.append((node, len(node.children)))
            elif op == OP_LABEL_ATTACH:
                if not self.marks:
                    raise RuntimeError("label attach without mark")
                mark_node, start = self.marks.pop()
                label = self.t.alt_labels[a] if a < len(self.t.alt_labels) else ""
                if mark_node is not node:
                    raise RuntimeError("label mark/attach crossed a rule boundary")
                for idx in range(start, len(node.children)):
                    node._events.append((label, idx))
            elif op == OP_PRED:
                name = (
                    self.t.predicates[a]["name"] if a < len(self.t.predicates) else ""
                )
                if not self.pred_values.get(name, False):
                    return None
            else:
                raise RuntimeError(f"bad opcode {op}")
