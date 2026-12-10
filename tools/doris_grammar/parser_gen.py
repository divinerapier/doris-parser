"""Compile ANTLR parser grammar rules into a compact bytecode program.

The Doris parser grammar is an ANTLR4 grammar with 243 rules, alternative
labels, element labels, EBNF operators and a handful of semantic predicates.
Instead of shipping an ANTLR runtime in three languages, the toolkit compiles
every rule into a small program for a backtracking virtual machine.  The same
program executes in Python, Go and Rust, which keeps the three libraries
behaviourally identical.

Design
------

* Rules are tried alternative by alternative (ANTLR's priority order: the
  first alternative that parses wins).
* Directly left-recursive rules (``valueExpression``, ``booleanExpression``,
  ``primaryExpression``) are rewritten into a *Pratt* parser: the
  non-recursive alternatives become the "primary" set and the recursive ones
  become ordered operator suffixes with explicit precedence derived from the
  alternative order, exactly like ANTLR derives it.
* EBNF operators become structured blocks (``STAR``/``PLUS``/``OPT`` with an
  explicit ``BLOCK_END``), choices become ``SPLIT``/``JMP`` pairs.
* Labels become explicit marker instructions so that the runtime can attach
  matched children to a field, including ``+=`` list labels.

Instruction encoding is fixed width: ``[opcode, a, b]`` triples.  That keeps
the runtime trivial in three languages at a small memory cost.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .analysis import Analysis, analyze, compute_follow, first_of_seq
from .g4parse import (
    Action,
    Alt,
    CharSet,
    Grammar,
    Group,
    Labeled,
    Lit,
    Neg,
    Predicate,
    Quant,
    Ref,
    Wildcard,
)

# opcodes -------------------------------------------------------------------
OP_TOKEN = 1
OP_SET = 2
OP_NOTSET = 3
OP_ANY = 4
OP_EOF = 5
OP_RULE = 6
OP_RULE_PREC = 7
OP_SPLIT = 8
OP_JMP = 9
OP_STAR = 10
OP_PLUS = 11
OP_OPT = 12
OP_BLOCK_END = 13
OP_LABEL_MARK = 14
OP_LABEL_ATTACH = 15
OP_PRED = 16
OP_ALT_END = 17
OP_CHOICE = 18
OP_CHECK_FOLLOW = 19

OP_NAMES = {
    OP_TOKEN: "TOKEN",
    OP_SET: "SET",
    OP_NOTSET: "NOTSET",
    OP_ANY: "ANY",
    OP_EOF: "EOF",
    OP_RULE: "RULE",
    OP_RULE_PREC: "RULE_PREC",
    OP_SPLIT: "SPLIT",
    OP_JMP: "JMP",
    OP_STAR: "STAR",
    OP_PLUS: "PLUS",
    OP_OPT: "OPT",
    OP_BLOCK_END: "BLOCK_END",
    OP_LABEL_MARK: "LABEL_MARK",
    OP_LABEL_ATTACH: "LABEL_ATTACH",
    OP_PRED: "PRED",
    OP_ALT_END: "ALT_END",
    OP_CHOICE: "CHOICE",
    OP_CHECK_FOLLOW: "CHECK_FOLLOW",
}

#: Parser semantic predicates.  The Doris grammar only uses the ANSI SQL
#: syntax switch; anything else must be added here explicitly (never silently
#: ignored).
PREDICATES = {
    "ansiSQLSyntax": {"name": "ansi_sql"},
    "!ansiSQLSyntax": {"name": "not_ansi_sql"},
}


class ParserGenError(Exception):
    pass


@dataclass
class AltIR:
    label: int
    pc: int
    prec: int = 0
    first_set: int = 0
    nullable: int = 0


@dataclass
class RuleIR:
    name: str
    kind: int  # 0 normal, 1 left recursive
    follow_set: int = 0
    alts: list[AltIR] = field(default_factory=list)
    primaries: list[AltIR] = field(default_factory=list)
    suffixes: list[AltIR] = field(default_factory=list)
    suffix_head_label: list[int] = field(default_factory=list)


@dataclass
class ParserIR:
    rule_names: list[str]
    rules: list[RuleIR]
    alt_labels: list[str]
    program: list[int]
    sets: list[list[int]]
    predicates: list[dict]
    choice_tables: list[list[tuple[int, int, int]]] = field(default_factory=list)


class Compiler:
    def __init__(self, grammar: Grammar, token_kinds: dict[str, int], token_names: list[str]):
        self.g = grammar
        self.token_kinds = token_kinds
        self.token_names = token_names
        self.rules = grammar.rules
        self.rule_index = {r.name: i for i, r in enumerate(self.rules)}
        self.program: list[int] = []
        self.sets: list[list[int]] = []
        self.set_index: dict[tuple[int, ...], int] = {}
        self.label_names: list[str] = [""]
        self.label_index: dict[str, int] = {}
        self.pred_names: list[dict] = []
        self.pred_index: dict[str, int] = {}
        self.lr_rules: set[int] = set()
        self.choice_tables: list[list[tuple[int, int, int]]] = []
        self.choice_index: dict[tuple, int] = {}
        self.analysis: Optional[Analysis] = None
        self.follow: dict[str, set[int]] = {}
        # current compilation context
        self.cur_rule = -1
        self.cur_min_prec: Optional[int] = None
        self.cur_self_prec: Optional[int] = None

    # -- helpers ---------------------------------------------------------
    def label_id(self, name: str) -> int:
        if name not in self.label_index:
            self.label_index[name] = len(self.label_names)
            self.label_names.append(name)
        return self.label_index[name]

    def set_id(self, kinds: list[int]) -> int:
        key = tuple(sorted(set(kinds)))
        if key not in self.set_index:
            self.set_index[key] = len(self.sets)
            self.sets.append(list(key))
        return self.set_index[key]

    def choice_id(self, entries: list[tuple[int, int, int]]) -> int:
        key = tuple(entries)
        if key not in self.choice_index:
            self.choice_index[key] = len(self.choice_tables)
            self.choice_tables.append(list(entries))
        return self.choice_index[key]

    def first_set_id(self, elements) -> int:
        f, _n = self.first_info(elements)
        return self.set_id(sorted(f))

    def first_info(self, elements) -> tuple[set[int], bool]:
        assert self.analysis is not None
        return first_of_seq(elements, self.analysis)

    def pred_id(self, code: str) -> int:
        if code not in PREDICATES:
            raise ParserGenError(f"unsupported parser predicate {{{code}}}?")
        if code not in self.pred_index:
            self.pred_index[code] = len(self.pred_names)
            self.pred_names.append(PREDICATES[code])
        return self.pred_index[code]

    def emit(self, op: int, a: int = 0, b: int = 0) -> int:
        pc = len(self.program)
        self.program.extend((op, a, b))
        return pc

    # -- analysis --------------------------------------------------------
    def detect_left_recursion(self) -> dict[int, dict]:
        """Return ``{rule index: info}`` for directly left-recursive rules."""
        info: dict[int, dict] = {}
        for ri, rule in enumerate(self.rules):
            lr_alts = []
            other_alts = []
            for ai, alt in enumerate(rule.alts):
                head = self._head_ref(alt)
                if head is not None and head.name == rule.name:
                    lr_alts.append(ai)
                else:
                    other_alts.append(ai)
            if lr_alts:
                if not other_alts:
                    raise ParserGenError(f"rule {rule.name!r} is purely left recursive")
                info[ri] = {"lr": lr_alts, "other": other_alts}
        return info

    def _head_ref(self, alt: Alt):
        """Return the leading rule reference of an alternative, if any.

        Leading labels (``left=...``) and single-element groups are unwrapped.
        Optional/starred prefixes are treated as nullable and skipped, which
        would be indirect left recursion; ANTLR forbids that, so we do too.
        """
        for elem in alt.elements:
            if isinstance(elem, Labeled):
                elem = elem.sub
            if isinstance(elem, (Quant,)) and elem.kind in ("?", "*"):
                continue
            if isinstance(elem, Ref) and not elem.is_token:
                return elem
            if isinstance(elem, Group) and len(elem.alts) == 1:
                sub = self._head_ref(elem.alts[0])
                return sub
            return None
        return None

    def _has_self_ref(self, elements) -> bool:
        found = False

        def walk(e):
            nonlocal found
            if isinstance(e, Ref) and not e.is_token and e.name == self.rules[self.cur_rule].name:
                found = True
            elif isinstance(e, Labeled):
                walk(e.sub)
            elif isinstance(e, Quant):
                walk(e.sub)
            elif isinstance(e, Neg):
                walk(e.sub)
            elif isinstance(e, Group):
                for a in e.alts:
                    for x in a.elements:
                        walk(x)

        for x in elements:
            walk(x)
        return found

    # -- compilation -----------------------------------------------------
    def compile(self) -> ParserIR:
        lr_info = self.detect_left_recursion()
        self.lr_rules = set(lr_info)
        self.analysis = analyze(
            self.rules, self.token_kinds, {self.rules[ri].name for ri in self.lr_rules}
        )
        self.follow = compute_follow(self.rules, self.analysis)
        rule_irs: list[RuleIR] = []
        # First pass: assign precedence meta and compile programs rule by rule
        for ri, rule in enumerate(self.rules):
            self.cur_rule = ri
            if ri in lr_info:
                rule_irs.append(self.compile_lr_rule(ri, lr_info[ri]))
            else:
                rule_irs.append(self.compile_normal_rule(ri))
        return ParserIR(
            rule_names=[r.name for r in self.rules],
            rules=rule_irs,
            alt_labels=self.label_names,
            program=self.program,
            sets=self.sets,
            predicates=self.pred_names,
            choice_tables=self.choice_tables,
        )

    def compile_normal_rule(self, ri: int) -> RuleIR:
        rule = self.rules[ri]
        out = RuleIR(name=rule.name, kind=0)
        out.follow_set = self.set_id(sorted(self.follow.get(rule.name, set())))
        follow = self.rule_follow(ri)
        for alt in rule.alts:
            label = self.label_id(alt.label) if alt.label else 0
            start = len(self.program)
            self.compile_seq(alt.elements, follow)
            self.emit(OP_CHECK_FOLLOW, follow)
            self.emit(OP_ALT_END)
            f, n = self.first_info(alt.elements)
            out.alts.append(
                AltIR(
                    label=label,
                    pc=start,
                    first_set=self.set_id(sorted(f)),
                    nullable=1 if n else 0,
                )
            )
        return out

    def compile_lr_rule(self, ri: int, info: dict) -> RuleIR:
        rule = self.rules[ri]
        out = RuleIR(name=rule.name, kind=1)
        out.follow_set = self.set_id(sorted(self.follow.get(rule.name, set())))
        lr_alts = info["lr"]
        other_alts = info["other"]
        # precedence: suffixes are numbered in grammar order, first == highest
        n_suffix = len(lr_alts)
        suffix_prec: dict[int, int] = {ai: n_suffix - k for k, ai in enumerate(lr_alts)}

        self.cur_self_prec = None
        # recursive primaries (prefix operators) need a precedence above all
        rec_primaries = []
        for ai in other_alts:
            alt = rule.alts[ai]
            self.cur_rule = ri
            if self._has_self_ref(alt.elements):
                rec_primaries.append(ai)
        prefix_prec: dict[int, int] = {}
        for k, ai in enumerate(rec_primaries):
            prefix_prec[ai] = n_suffix + (len(rec_primaries) - k)

        for ai in other_alts:
            alt = rule.alts[ai]
            label = self.label_id(alt.label) if alt.label else 0
            self.cur_min_prec = None
            self.cur_self_prec = prefix_prec.get(ai)
            start = len(self.program)
            self.compile_seq(alt.elements, self.rule_follow(ri))
            self.emit(OP_CHECK_FOLLOW, self.rule_follow(ri))
            self.emit(OP_ALT_END)
            self.cur_self_prec = None
            f, n = self.first_info(alt.elements)
            out.primaries.append(
                AltIR(
                    label=label,
                    pc=start,
                    prec=prefix_prec.get(ai, 0),
                    first_set=self.set_id(sorted(f)),
                    nullable=1 if n else 0,
                )
            )

        for ai in lr_alts:
            alt = rule.alts[ai]
            label = self.label_id(alt.label) if alt.label else 0
            prec = suffix_prec[ai]
            head_label = 0
            elements = list(alt.elements)
            # drop the leading self reference (LR head); remember its label
            if elements:
                first = elements[0]
                if isinstance(first, Labeled):
                    head_label = self.label_id(first.label)
                    head = first.sub
                    if not (isinstance(head, Ref) and head.name == rule.name):
                        raise ParserGenError(f"unexpected left recursive head in {rule.name}")
                    elements = elements[1:]
                elif isinstance(first, Ref) and first.name == rule.name:
                    elements = elements[1:]
                else:
                    raise ParserGenError(f"unexpected left recursive head in {rule.name}")
            self.cur_rule = ri
            self.cur_self_prec = prec + 1
            start = len(self.program)
            self.compile_seq(elements)
            self.emit(OP_ALT_END)
            self.cur_self_prec = None
            f, n = self.first_info(elements)
            out.suffixes.append(
                AltIR(
                    label=label,
                    pc=start,
                    prec=prec,
                    first_set=self.set_id(sorted(f)),
                    nullable=1 if n else 0,
                )
            )
            out.suffix_head_label.append(head_label)
        return out

    # -- element compilation --------------------------------------------
    def rule_follow(self, ri: int) -> int:
        names = self.rules[ri].name
        f = set(self.follow.get(names, set()))
        f.add(0)  # any rule may be used as an entry point
        return self.set_id(sorted(f))

    def seq_follow(self, follow_id: int, elements, i: int) -> int:
        """Follow set for element ``i`` given the enclosing follow."""
        rest = elements[i + 1 :]
        if not rest:
            return follow_id
        f, n = first_of_seq(rest, self.analysis)
        if n:
            f = set(f) | set(self.sets[follow_id])
        return self.set_id(sorted(f))

    def compile_seq(self, elements, follow_id: int = -1) -> None:
        for i, elem in enumerate(elements):
            sub_follow = self.seq_follow(follow_id, elements, i) if follow_id >= 0 else -1
            self.compile_elem(elem, sub_follow)

    def compile_elem(self, elem, follow_id: int = -1) -> None:
        if isinstance(elem, Lit):
            kind = self.token_kinds.get(elem.value)
            if kind is None:
                raise ParserGenError(f"parser literal {elem.value!r} has no token kind")
            self.emit(OP_TOKEN, kind)
            return
        if isinstance(elem, Ref):
            if elem.name == "EOF":
                self.emit(OP_EOF)
                return
            if elem.is_token:
                kind = self.token_kinds.get(elem.name)
                if kind is None:
                    raise ParserGenError(f"unknown token {elem.name!r} referenced by the parser")
                self.emit(OP_TOKEN, kind)
                return
            ri = self.rule_index.get(elem.name)
            if ri is None:
                raise ParserGenError(f"unknown rule {elem.name!r}")
            if self.cur_self_prec is not None and ri == self.cur_rule:
                self.emit(OP_RULE_PREC, ri, self.cur_self_prec)
            else:
                self.emit(OP_RULE, ri)
            return
        if isinstance(elem, Labeled):
            lid = self.label_id(elem.label)
            self.emit(OP_LABEL_MARK, lid)
            self.compile_elem(elem.sub, follow_id)
            self.emit(OP_LABEL_ATTACH, lid)
            return
        if isinstance(elem, Group):
            self.compile_choice(elem.alts, follow_id)
            return
        if isinstance(elem, Quant):
            start = self.emit(0)  # placeholder
            body = len(self.program)
            body_follow = follow_id
            if follow_id >= 0:
                inner, _n = first_of_seq([elem.sub], self.analysis)
                if inner:
                    body_follow = self.set_id(
                        sorted(set(inner) | set(self.sets[follow_id]))
                    )
            self.compile_elem(elem.sub, body_follow)
            # An optional body that succeeds but leaves a token which cannot
            # follow the optional has taken the wrong branch (ANTLR's adaptive
            # prediction would have skipped it), e.g. `(AS? alias)?` swallowing
            # `QUALIFY`.  Fail the body so the optional matches empty instead.
            if elem.kind == "?" and follow_id >= 0:
                self.emit(OP_CHECK_FOLLOW, follow_id)
            self.emit(OP_BLOCK_END)
            after = len(self.program)
            op = {"?": OP_OPT, "*": OP_STAR, "+": OP_PLUS}[elem.kind]
            self.program[start] = op
            self.program[start + 1] = body
            self.program[start + 2] = after
            return
        if isinstance(elem, Predicate):
            self.emit(OP_PRED, self.pred_id(elem.code))
            return
        if isinstance(elem, Action):
            # The Doris parser grammar has no embedded actions; ignore none.
            raise ParserGenError("embedded parser actions are not supported")
        if isinstance(elem, CharSet):
            # token sets are only valid in lexers; ANTLR parser grammars use
            # token names instead.  Kept for completeness with explicit error.
            kinds = []
            for it in elem.items:
                if it[0] != "c":
                    raise ParserGenError("char ranges are not valid in parser rules")
                kinds.append(it[1])
            raise ParserGenError("character sets are not valid in parser rules")
        if isinstance(elem, Neg) or isinstance(elem, Wildcard):
            raise ParserGenError("wildcard/negation is not valid in parser rules")
        raise ParserGenError(f"unsupported parser element {type(elem).__name__}")

    def compile_choice(self, alts: list[Alt], follow_id: int = -1) -> None:
        if len(alts) == 1:
            self.compile_seq(alts[0].elements, follow_id)
            if follow_id >= 0:
                self.emit(OP_CHECK_FOLLOW, follow_id)
            return
        choice_pc = self.emit(OP_CHOICE, 0, 0)
        entries: list[tuple[int, int, int]] = []
        jumps: list[int] = []
        for i, alt in enumerate(alts):
            f, n = first_of_seq(alt.elements, self.analysis)
            start = len(self.program)
            self.compile_seq(alt.elements, follow_id)
            if follow_id >= 0:
                self.emit(OP_CHECK_FOLLOW, follow_id)
            if i != len(alts) - 1:
                jumps.append(self.emit(OP_JMP, 0))
            entries.append((start, self.set_id(sorted(f)), 1 if n else 0))
        after = len(self.program)
        for jmp in jumps:
            self.program[jmp + 1] = after
        table_id = self.choice_id(entries)
        self.program[choice_pc + 1] = table_id
        self.program[choice_pc + 2] = after


def build_parser(grammar: Grammar, token_kinds: dict[str, int], token_names: list[str]) -> ParserIR:
    return Compiler(grammar, token_kinds, token_names).compile()
