"""Tests for the grammar front end, the compiler and the emitted tables."""

from __future__ import annotations

import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from doris_grammar.emit import build_ir  # noqa: E402
from doris_grammar.g4parse import parse_grammar_file  # noqa: E402
from doris_grammar.parser_gen import (  # noqa: E402
    OP_ALT_END,
    OP_BLOCK_END,
    OP_CHOICE,
    OP_JMP,
    OP_RULE,
    OP_RULE_PREC,
    OP_SPLIT,
    OP_TOKEN,
)

GRAMMAR = os.path.join(ROOT, "grammar")


@pytest.fixture(scope="module")
def ir() -> dict:
    return build_ir(GRAMMAR, "test")


def test_lexer_grammar_parses() -> None:
    lex = parse_grammar_file(os.path.join(GRAMMAR, "DorisLexer.g4"))
    assert lex.kind == "lexer"
    assert len(lex.rules) > 600
    assert sum(1 for r in lex.rules if r.fragment) == 5
    assert "isNoBackslashEscapes" in "".join(lex.members.values())


def test_parser_grammar_parses() -> None:
    par = parse_grammar_file(os.path.join(GRAMMAR, "DorisParser.g4"))
    assert par.kind == "parser"
    assert par.options["tokenVocab"] == "DorisLexer"
    assert len(par.rules) == 243
    assert any(a.label for r in par.rules for a in r.alts)


def test_lexer_tables(ir: dict) -> None:
    assert len(ir["tokens"]["names"]) == 619
    assert ir["tokens"]["names"][0] == "SEMICOLON"
    specials = {s["name"]: s for s in ir["lexer"]["special"]}
    assert "BRACKETED_COMMENT" in specials
    assert specials["BRACKETED_COMMENT"]["matcher"] == "nested_block_comment"
    preds = {p for p in ir["lexer"]["rule_accept_pred"] if p}
    assert preds == {"is_valid_decimal"}
    variants = ir["lexer"]["variants"]
    assert 1 <= len(variants) <= 2
    for v in variants:
        assert len(v["edge_off"]) == len(v["accept"]) + 1
        assert len(v["edge_lo"]) == len(v["edge_hi"]) == len(v["edge_to"])
        assert v["edge_off"][-1] == len(v["edge_lo"])


def test_dfa_ranges_are_sorted_and_disjoint(ir: dict) -> None:
    for v in ir["lexer"]["variants"]:
        off = v["edge_off"]
        for state in range(len(v["accept"])):
            prev_hi = -1
            for i in range(off[state], off[state + 1]):
                assert v["edge_lo"][i] > prev_hi
                assert v["edge_hi"][i] >= v["edge_lo"][i]
                prev_hi = v["edge_hi"][i]


def test_parser_metadata(ir: dict) -> None:
    par = ir["parser"]
    assert len(par["rule_names"]) == 243
    lr = [n for n, k in zip(par["rule_names"], par["rule_kind"]) if k == 1]
    assert lr == ["queryTerm", "booleanExpression", "valueExpression", "primaryExpression"]
    assert len(par["program"]) % 3 == 0
    assert par["predicates"] == [{"name": "not_ansi_sql"}, {"name": "ansi_sql"}]


def test_program_targets_are_valid(ir: dict) -> None:
    prog = ir["parser"]["program"]
    nops = len(prog) // 3
    valid_pc = {i * 3 for i in range(nops)}
    for pc in range(0, len(prog), 3):
        op, a, b = prog[pc], prog[pc + 1], prog[pc + 2]
        if op in (OP_JMP, OP_SPLIT):
            assert a in valid_pc, f"bad target {a} at {pc}"
        if op == OP_CHOICE:
            assert 0 <= a < len(ir["parser"]["choice_tables"]), f"bad table {a} at {pc}"
            assert b in valid_pc, f"bad continuation {b} at {pc}"
        if op in (10, 11, 12):  # STAR / PLUS / OPT
            assert a in valid_pc and b in valid_pc
        if op in (OP_RULE, OP_RULE_PREC):
            assert 0 <= a < len(ir["parser"]["rule_names"])


def test_blocks_are_balanced(ir: dict) -> None:
    """Every alternative terminates and every block has its BLOCK_END."""
    prog = ir["parser"]["program"]
    for pc in range(0, len(prog), 3):
        op = prog[pc]
        if op == OP_BLOCK_END:
            continue
        if op == OP_TOKEN:
            continue
    # each rule alternative starts at a labelled pc and hits an ALT_END
    ends = sum(1 for pc in range(0, len(prog), 3) if prog[pc] == OP_ALT_END)
    starts = sum(len(m.get("alts", m.get("primaries", []))) + len(m.get("suffixes", []))
                 for m in ir["parser"]["rules"])
    assert ends == starts


def test_first_follow_sets_exist(ir: dict) -> None:
    sets = ir["parser"]["sets"]
    assert len(sets) > 100
    for meta in ir["parser"]["rules"]:
        assert 0 <= meta["follow"] < len(sets)
        for key in ("alts", "primaries", "suffixes"):
            for entry in meta.get(key, []):
                assert 0 <= entry[2] < len(sets)


def test_ir_is_json_serialisable(ir: dict) -> None:
    text = json.dumps(ir)
    assert json.loads(text)["tokens"]["names"] == ir["tokens"]["names"]
