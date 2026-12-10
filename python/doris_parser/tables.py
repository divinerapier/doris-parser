"""Parse tables shared by the Doris parser runtime.

The Doris Parser Toolkit compiles ``DorisLexer.g4`` and ``DorisParser.g4`` into
a language neutral intermediate representation (``doris.ir.json``) and renders
it as native tables for each target language.  This module wraps those tables
in typed views; the generated ``_tables.py`` module next to it contains the raw
``IR`` dictionary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# Parser VM opcodes (must match ``tools/doris_grammar/parser_gen.py``).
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

CHANNEL_DEFAULT = 0
CHANNEL_HIDDEN = 1


@dataclass
class DFA:
    accept: list[int]
    edge_off: list[int]
    edge_lo: list[int]
    edge_hi: list[int]
    edge_to: list[int]

    def step(self, state: int, cp: int) -> int:
        lo = self.edge_off[state]
        hi = self.edge_off[state + 1]
        while lo < hi:
            mid = (lo + hi) // 2
            if cp < self.edge_lo[mid]:
                hi = mid
            elif cp > self.edge_hi[mid]:
                lo = mid + 1
            else:
                return self.edge_to[mid]
        return -1


@dataclass
class SpecialRule:
    name: str
    kind: int
    matcher: str
    command: Optional[dict]


@dataclass
class LexerTables:
    token_names: list[str]
    token_display: list[str]
    rule_names: list[str]
    rule_command: list[Optional[dict]]
    rule_accept_pred: list[Optional[str]]
    special: list[SpecialRule]
    variants: list[DFA]


@dataclass
class Alt:
    label: str
    pc: int
    prec: int = 0
    first_set: int = -1
    nullable: bool = False


@dataclass
class Rule:
    name: str
    kind: int  # 0 = normal, 1 = left recursive
    alts: list[Alt] = field(default_factory=list)
    primaries: list[Alt] = field(default_factory=list)
    suffixes: list[Alt] = field(default_factory=list)
    suffix_head_label: list[str] = field(default_factory=list)
    follow_set: int = -1


@dataclass
class ParserTables:
    rule_names: list[str]
    rules: list[Rule]
    alt_labels: list[str]
    program: list[int]
    sets: list[list[int]]
    predicates: list[dict]
    choice_tables: list[list[tuple[int, int, int]]]


@dataclass
class Tables:
    tokens: LexerTables
    parser: ParserTables
    kind_by_name: dict[str, int]
    rule_by_name: dict[str, int]
    source: dict

    def token_display(self, kind: int) -> str:
        if kind == 0:
            return "end of input"
        if 1 <= kind <= len(self.tokens.token_display):
            return self.tokens.token_display[kind - 1]
        return f"token({kind})"

    @staticmethod
    def from_ir(ir: dict) -> "Tables":
        lex = ir["lexer"]
        variants = [
            DFA(
                accept=v["accept"],
                edge_off=v["edge_off"],
                edge_lo=v["edge_lo"],
                edge_hi=v["edge_hi"],
                edge_to=v["edge_to"],
            )
            for v in lex["variants"]
        ]
        lexer = LexerTables(
            token_names=list(ir["tokens"]["names"]),
            token_display=list(ir["tokens"].get("display") or ir["tokens"]["names"]),
            rule_names=list(lex["rule_names"]),
            rule_command=list(lex["rule_command"]),
            rule_accept_pred=list(lex["rule_accept_pred"]),
            special=[SpecialRule(**s) for s in lex.get("special", [])],
            variants=variants,
        )
        par = ir["parser"]
        alt_labels = list(par["alt_labels"])

        def lname(label_id: int) -> Optional[str]:
            if not label_id:
                return None
            return alt_labels[label_id] if label_id < len(alt_labels) else None

        rules: list[Rule] = []
        for name, kind, meta in zip(par["rule_names"], par["rule_kind"], par["rules"]):
            rule = Rule(name=name, kind=kind, follow_set=meta.get("follow", -1))
            if kind == 0:
                for entry in meta.get("alts", []):
                    rule.alts.append(
                        Alt(
                            label=lname(entry[0]),
                            pc=entry[1],
                            prec=0,
                            first_set=entry[2],
                            nullable=bool(entry[3]),
                        )
                    )
            else:
                for entry in meta.get("primaries", []):
                    rule.primaries.append(
                        Alt(
                            label=lname(entry[0]),
                            pc=entry[1],
                            prec=entry[2],
                            first_set=entry[3],
                            nullable=bool(entry[4]),
                        )
                    )
                for entry in meta.get("suffixes", []):
                    rule.suffixes.append(
                        Alt(
                            label=lname(entry[0]),
                            pc=entry[1],
                            prec=entry[2],
                            first_set=entry[3],
                            nullable=bool(entry[4]),
                        )
                    )
                rule.suffix_head_label = [
                    lname(x) or "" for x in meta.get("suffix_head_label", [])
                ]
            rules.append(rule)
        parser = ParserTables(
            rule_names=list(par["rule_names"]),
            rules=rules,
            alt_labels=alt_labels,
            program=list(par["program"]),
            sets=[list(s) for s in par.get("sets", [])],
            predicates=list(par.get("predicates", [])),
            choice_tables=[
                [tuple(e) for e in table] for table in par.get("choice_tables", [])
            ],
        )
        kind_by_name = {name: i + 1 for i, name in enumerate(lexer.token_names)}
        kind_by_name["EOF"] = 0
        return Tables(
            tokens=lexer,
            parser=parser,
            kind_by_name=kind_by_name,
            rule_by_name={name: i for i, name in enumerate(parser.rule_names)},
            source=ir.get("source", {}),
        )
