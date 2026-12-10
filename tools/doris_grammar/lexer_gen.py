"""Compile ANTLR lexer grammar rules into a deterministic finite automaton.

The Doris lexer is an ANTLR4 lexer grammar with ~620 token rules, a handful of
fragments, embedded Java predicates and two "special" rules that cannot be
expressed as a DFA (nested block comments are context free).  This module
turns the whole thing into tables that any language runtime can execute:

* ``nfa`` construction (Thompson) with rule references inlined,
* predicate handling: configuration flags are folded at build time, accept
  predicates are recorded per rule,
* subset construction over code point ranges, producing a compact
  deterministic automaton with interval-labelled transitions.

The generated automaton is language neutral; ``emit`` renders it to Python,
Go and Rust source.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .g4parse import (
    Action,
    Alt,
    CharSet,
    Grammar,
    Group,
    Lit,
    Neg,
    Predicate,
    Quant,
    Ref,
    Rule,
    Wildcard,
)

MAX_CP = 0x10FFFF

#: Predicates that depend only on a lexer configuration flag.  The value maps
#: to ``(flag_name, polarity)``.
FLAG_PREDICATES = {
    "isNoBackslashEscapes": ("no_backslash_escapes", True),
    "!isNoBackslashEscapes": ("no_backslash_escapes", False),
}

#: Predicates evaluated at match time against the input lookahead.
ACCEPT_PREDICATES = {
    "isValidDecimal()": "is_valid_decimal",
}

#: Lexer rules whose language is not regular.  They are matched by a
#: hand-written scanner in every runtime.  Keep this list tiny and documented.
SPECIAL_RULES = {
    # Nested ``/* .. /* .. */ .. */`` comments: context free, and the lazy
    # subrule makes it impossible to express as a DFA.
    "BRACKETED_COMMENT": "nested_block_comment",
}


class LexerGenError(Exception):
    pass


# --------------------------------------------------------------------------
# NFA
# --------------------------------------------------------------------------


@dataclass
class NFAState:
    eps: list[int] = field(default_factory=list)
    trans: list[tuple[int, int, int]] = field(default_factory=list)
    accept: Optional[int] = None  # token kind


class NFABuilder:
    def __init__(self) -> None:
        self.states: list[NFAState] = []
        self.rules: dict[str, Rule] = {}
        self.kinds: dict[str, int] = {}
        self.accept_predicates: dict[int, str] = {}
        self.stack: list[str] = []
        #: rule name -> (nfa path) collected actions during build
        self.build_actions: list[str] = []

    def new_state(self) -> int:
        self.states.append(NFAState())
        return len(self.states) - 1

    def add_eps(self, src: int, dst: int) -> None:
        self.states[src].eps.append(dst)

    def fragment(self, name: str) -> tuple[int, int]:
        rule = self.rules[name]
        if name in self.stack:
            raise LexerGenError(
                f"recursive lexer rule {name!r} cannot be compiled to a DFA; "
                "add it to SPECIAL_RULES and implement a matcher in the runtime"
            )
        self.stack.append(name)
        try:
            start = self.new_state()
            alt_starts = []
            for alt in rule.alts:
                s, e = self.build_alt(alt)
                alt_starts.append((s, e))
            end = self.new_state()
            for s, e in alt_starts:
                self.add_eps(start, s)
                self.add_eps(e, end)
            return start, end
        finally:
            self.stack.pop()

    def build_alt(self, alt: Alt) -> tuple[int, int]:
        start = self.new_state()
        cur = start
        for elem in alt.elements:
            s, e = self.build_elem(elem)
            self.add_eps(cur, s)
            cur = e
        return start, cur

    def build_elem(self, elem) -> tuple[int, int]:
        if isinstance(elem, Lit):
            return self.build_literal(elem.value)
        if isinstance(elem, CharSet):
            s = self.new_state()
            e = self.new_state()
            if elem.negated:
                ranges = _complement(_normalize(elem.items))
            else:
                ranges = _normalize(elem.items)
            for lo, hi in ranges:
                if lo <= hi:
                    self.states[s].trans.append((lo, hi, e))
            return s, e
        if isinstance(elem, Wildcard):
            s = self.new_state()
            e = self.new_state()
            self.states[s].trans.append((0, MAX_CP, e))
            return s, e
        if isinstance(elem, Neg):
            sub = elem.sub
            if isinstance(sub, CharSet):
                ranges = _normalize(sub.items)
            elif isinstance(sub, Lit):
                ranges = _normalize(_literal_items(sub.value))
            elif isinstance(sub, Group):
                raw: list[tuple] = []
                for alt in sub.alts:
                    if len(alt.elements) != 1:
                        raise LexerGenError("unsupported negated group")
                    x = alt.elements[0]
                    if isinstance(x, Lit):
                        raw.extend(_literal_items(x.value))
                    elif isinstance(x, CharSet):
                        raw.extend(x.items)
                    else:
                        raise LexerGenError("unsupported negated element")
                ranges = _normalize(raw)
            else:
                raise LexerGenError(f"unsupported negation of {type(elem.sub).__name__}")
            s = self.new_state()
            e = self.new_state()
            for lo, hi in _complement(ranges):
                self.states[s].trans.append((lo, hi, e))
            return s, e
        if isinstance(elem, Ref):
            if elem.name not in self.rules:
                raise LexerGenError(f"unknown lexer rule reference {elem.name!r}")
            return self.fragment(elem.name)
        if isinstance(elem, Group):
            start = self.new_state()
            end = self.new_state()
            for alt in elem.alts:
                s, e = self.build_alt(alt)
                self.add_eps(start, s)
                self.add_eps(e, end)
            return start, end
        if isinstance(elem, Quant):
            sub_s, sub_e = self.build_elem(elem.sub)
            if elem.kind == "?":
                start = self.new_state()
                end = self.new_state()
                self.add_eps(start, sub_s)
                self.add_eps(start, end)
                self.add_eps(sub_e, end)
                return start, end
            if elem.kind == "*":
                start = self.new_state()
                end = self.new_state()
                self.add_eps(start, end)
                self.add_eps(start, sub_s)
                self.add_eps(sub_e, end)
                self.add_eps(sub_e, sub_s)
                return start, end
            if elem.kind == "+":
                start = self.new_state()
                end = self.new_state()
                self.add_eps(start, sub_s)
                self.add_eps(sub_e, sub_s)
                self.add_eps(sub_e, end)
                return start, end
            raise LexerGenError(f"bad quantifier {elem.kind}")
        if isinstance(elem, Predicate):
            if elem.code in FLAG_PREDICATES:
                flag, polarity = FLAG_PREDICATES[elem.code]
                if _flag_value(flag) == polarity:
                    s = self.new_state()
                    e = self.new_state()
                    self.add_eps(s, e)
                    return s, e
                # Path disabled for this configuration.
                return self.new_state(), self.new_state()
            if elem.code in ACCEPT_PREDICATES:
                # Recorded per rule; the accept state is validated at runtime.
                self.build_actions.append(ACCEPT_PREDICATES[elem.code])
                s = self.new_state()
                e = self.new_state()
                self.add_eps(s, e)
                return s, e
            raise LexerGenError(f"unsupported lexer predicate {{{elem.code}}}?")
        if isinstance(elem, Action):
            s = self.new_state()
            e = self.new_state()
            self.add_eps(s, e)
            return s, e
        raise LexerGenError(f"unsupported lexer element {type(elem).__name__}")

    def build_literal(self, value: str) -> tuple[int, int]:
        start = self.new_state()
        cur = start
        for ch in value:
            nxt = self.new_state()
            self.states[cur].trans.append((ord(ch), ord(ch), nxt))
            cur = nxt
        if cur == start:  # empty literal
            nxt = self.new_state()
            self.add_eps(cur, nxt)
            cur = nxt
        return start, cur


def _literal_items(value: str) -> list[tuple]:
    return [("c", ord(ch)) for ch in value]


def _normalize(items: list[tuple]) -> list[tuple[int, int]]:
    ranges = [(lo, hi) for it in items for (lo, hi) in [(it[1], it[1])] if it[0] == "c"] + [
        (it[1], it[2]) for it in items if it[0] == "r"
    ]
    ranges.sort()
    out: list[tuple[int, int]] = []
    for lo, hi in ranges:
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def _complement(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    prev = 0
    for lo, hi in ranges:
        if lo > prev:
            out.append((prev, lo - 1))
        prev = max(prev, hi + 1)
    if prev <= MAX_CP:
        out.append((prev, MAX_CP))
    return out


_FLAGS: dict[str, bool] = {}


def _flag_value(name: str) -> bool:
    return _FLAGS.get(name, False)


# --------------------------------------------------------------------------
# DFA
# --------------------------------------------------------------------------


@dataclass
class DFA:
    start: int
    accept: list[int]
    edge_off: list[int]
    edge_lo: list[int]
    edge_hi: list[int]
    edge_to: list[int]


def determinize(nfa: NFABuilder, start: int, rules_by_kind: dict[int, str]) -> DFA:
    from collections import deque

    states = nfa.states

    def closure(seed: set[int]) -> frozenset[int]:
        stack = list(seed)
        seen = set(seed)
        while stack:
            s = stack.pop()
            for t in states[s].eps:
                if t not in seen:
                    seen.add(t)
                    stack.append(t)
        return frozenset(seen)

    start_set = closure({start})
    index: dict[frozenset[int], int] = {start_set: 0}
    order: list[frozenset[int]] = [start_set]
    work = deque([0])
    accept: list[int] = []
    transitions: list[list[tuple[int, int, int]]] = []

    while work:
        si = work.popleft()
        st = order[si]
        while len(accept) <= si:
            accept.append(0)
        while len(transitions) <= si:
            transitions.append([])
        best = 0
        for n in st:
            if states[n].accept is not None:
                k = states[n].accept
                if best == 0 or k < best:
                    best = k
        accept[si] = best
        # collect boundaries
        pieces: list[tuple[int, int, int]] = []
        for n in st:
            for lo, hi, to in states[n].trans:
                pieces.append((lo, hi, to))
        if not pieces:
            continue
        bounds: set[int] = set()
        for lo, hi, _ in pieces:
            bounds.add(lo)
            bounds.add(hi + 1)
        pts = sorted(bounds)
        for a, b in zip(pts, pts[1:]):
            lo, hi = a, b - 1
            target: set[int] = set()
            for plo, phi, to in pieces:
                if plo <= lo <= phi:
                    target.add(to)
            if not target:
                continue
            tgt_set = closure(target)
            ti = index.get(tgt_set)
            if ti is None:
                ti = len(order)
                index[tgt_set] = ti
                order.append(tgt_set)
                work.append(ti)
            # merge adjacent identical ranges
            trs = transitions[si]
            if trs and trs[-1][2] == ti and trs[-1][1] + 1 == lo:
                trs[-1] = (trs[-1][0], hi, ti)
            else:
                trs.append((lo, hi, ti))

    edge_off = [0]
    edge_lo: list[int] = []
    edge_hi: list[int] = []
    edge_to: list[int] = []
    for trs in transitions:
        for lo, hi, to in trs:
            edge_lo.append(lo)
            edge_hi.append(hi)
            edge_to.append(to)
        edge_off.append(len(edge_lo))
    return DFA(
        start=0,
        accept=accept,
        edge_off=edge_off,
        edge_lo=edge_lo,
        edge_hi=edge_hi,
        edge_to=edge_to,
    )


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


@dataclass
class LexerIR:
    token_names: list[str]  # index = kind-1
    rule_names: list[str]
    rule_kind: list[int]
    rule_command: list[Optional[dict]]
    rule_lazy: list[int]
    rule_accept_pred: list[Optional[str]]
    special: list[dict]
    variants: list[DFA]
    variant_rule: dict[str, list[int]]  # not serialized; convenience


def build_lexer(lex: Grammar) -> LexerIR:
    rules = [r for r in lex.rules]
    token_rules = [r for r in rules if not r.fragment]
    names = [r.name for r in token_rules]
    kinds = {r.name: i + 1 for i, r in enumerate(token_rules)}

    # find recursive rules that need a hand written scanner
    refs: dict[str, set[str]] = {}
    for r in rules:
        refs[r.name] = _rule_refs(r)

    special_names = set(SPECIAL_RULES) & set(r.name for r in rules)
    # transitively mark rules that reference a special rule
    changed = True
    while changed:
        changed = False
        for name, rs in refs.items():
            if name not in special_names and rs & special_names:
                special_names.add(name)
                changed = True
    for name in special_names:
        if name not in SPECIAL_RULES:
            raise LexerGenError(
                f"lexer rule {name!r} depends on a special rule; implement a matcher for it too"
            )

    global _FLAGS
    variants: list[DFA] = []
    all_accept: dict[int, str] = {}
    for flag in (False, True):
        _FLAGS = {"no_backslash_escapes": flag}
        builder = NFABuilder()
        builder.rules = {r.name: r for r in rules}
        builder.kinds = kinds
        start = builder.new_state()
        for r in token_rules:
            if r.name in special_names:
                continue
            builder.build_actions = []
            s, e = builder.fragment(r.name)
            builder.add_eps(start, s)
            builder.states[e].accept = kinds[r.name]
            if builder.build_actions:
                all_accept[kinds[r.name]] = builder.build_actions[0]
        variants.append(determinize(builder, start, kinds))
    _FLAGS = {}

    # if both variants are byte for byte identical keep one
    if _dfa_equal(variants[0], variants[1]):
        variants = [variants[0]]

    rule_cmd: list[Optional[dict]] = []
    rule_lazy: list[int] = []
    for r in token_rules:
        cmd = None
        lazy = 0
        for alt in r.alts:
            for c in alt.commands:
                name, arg = c
                if name == "skip":
                    cmd = {"type": "skip"}
                elif name == "more":
                    cmd = {"type": "more"}
                elif name == "channel":
                    cmd = {"type": "channel", "value": _channel(arg)}
                elif name == "type":
                    cmd = {"type": "type", "value": kinds.get(str(arg), 0)}
                else:
                    raise LexerGenError(f"unsupported lexer command {name} in rule {r.name}")
            lazy = lazy or _has_nongreedy(r)
        rule_cmd.append(cmd)
        rule_lazy.append(lazy)

    special_list = []
    for name in sorted(special_names):
        rule = next(r for r in rules if r.name == name)
        cmd = None
        for alt in rule.alts:
            for c in alt.commands:
                cname, carg = c
                if cname == "skip":
                    cmd = {"type": "skip"}
                elif cname == "channel":
                    cmd = {"type": "channel", "value": _channel(carg)}
        special_list.append(
            {
                "name": name,
                "kind": kinds[name],
                "matcher": SPECIAL_RULES[name],
                "command": cmd or {"type": "channel", "value": 0},
            }
        )

    return LexerIR(
        token_names=[_display(r) for r in token_rules],
        rule_names=[r.name for r in token_rules],
        rule_kind=[kinds[r.name] for r in token_rules],
        rule_command=rule_cmd,
        rule_lazy=rule_lazy,
        rule_accept_pred=[all_accept.get(kinds[r.name]) for r in token_rules],
        special=special_list,
        variants=variants,
        variant_rule={"no_backslash_escapes": [i for i in range(len(variants))]},
    )


CHANNEL_NAMES = {"DEFAULT_CHANNEL": 0, "HIDDEN": 1, "COMMENTS": 2}


def _channel(arg) -> int:
    if isinstance(arg, int):
        return arg
    if isinstance(arg, str) and arg.isdigit():
        return int(arg)
    if arg in CHANNEL_NAMES:
        return CHANNEL_NAMES[arg]
    raise LexerGenError(f"unknown lexer channel {arg!r}")


def _default_command(lex: Grammar) -> dict:
    return {"type": "channel", "value": 0}


def _display(rule: Rule) -> str:
    """Human readable token display name (used for error messages)."""
    if len(rule.alts) == 1 and len(rule.alts[0].elements) == 1:
        e = rule.alts[0].elements[0]
        if isinstance(e, Lit) and e.value:
            return e.value
    return rule.name


def _rule_refs(rule: Rule) -> set[str]:
    out: set[str] = set()

    def walk(e) -> None:
        if isinstance(e, Ref):
            if not e.is_token:
                out.add(e.name)
        elif isinstance(e, Neg):
            walk(e.sub)
        elif isinstance(e, Quant):
            walk(e.sub)
        elif isinstance(e, Group):
            for a in e.alts:
                for x in a.elements:
                    walk(x)
        elif hasattr(e, "elements"):
            for x in e.elements:
                walk(x)

    for a in rule.alts:
        for x in a.elements:
            walk(x)
    return out


def _has_nongreedy(rule: Rule) -> int:
    found = 0

    def walk(e) -> None:
        nonlocal found
        if isinstance(e, Quant):
            if not e.greedy:
                found = 1
            walk(e.sub)
        elif isinstance(e, Neg):
            walk(e.sub)
        elif isinstance(e, Group):
            for a in e.alts:
                for x in a.elements:
                    walk(x)

    for a in rule.alts:
        for x in a.elements:
            walk(x)
    return found


def _dfa_equal(a: DFA, b: DFA) -> bool:
    return (
        a.accept == b.accept
        and a.edge_off == b.edge_off
        and a.edge_lo == b.edge_lo
        and a.edge_hi == b.edge_hi
        and a.edge_to == b.edge_to
    )
