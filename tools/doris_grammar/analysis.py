"""Grammar analysis used by the compiler: FIRST sets and nullability.

ANTLR predicts alternatives with adaptive LL(*), which takes the *enclosing*
context into account; a naive ordered-choice parser accepts a nullable
alternative even when the input clearly belongs to a later one.  Doris'
grammar hits that pattern (``((ctasCols=identifierList)? | (LEFT_PAREN
columnDefs ...))``), so the compiler computes FIRST sets for every alternative
and the runtime uses them to dispatch before falling back to ordered trial.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from .g4parse import (
    Action,
    Alt,
    CharSet,
    Group,
    Labeled,
    Lit,
    Neg,
    Predicate,
    Quant,
    Ref,
    Rule,
    Wildcard,
)


@dataclass
class Analysis:
    first: dict[str, set[int]] = field(default_factory=dict)
    nullable: dict[str, bool] = field(default_factory=dict)
    token_kinds: dict[str, int] = field(default_factory=dict)


def analyze(rules: list[Rule], token_kinds: dict[str, int], lr_rules: set[str]) -> Analysis:
    """Compute FIRST/nullable for every rule with a monotone fixpoint."""
    first: dict[str, set[int]] = {r.name: set() for r in rules}
    nullable: dict[str, bool] = {r.name: False for r in rules}
    a = Analysis(first=first, nullable=nullable, token_kinds=token_kinds)
    changed = True
    while changed:
        changed = False
        for rule in rules:
            new_first: set[int] = set()
            new_null = False
            alts: list[Alt]
            if rule.name in lr_rules:
                # A left recursive rule starts with its primary alternatives.
                alts = [alt for alt in rule.alts if not _is_lr_alt(alt, rule.name)]
            else:
                alts = rule.alts
            for alt in alts:
                f, n = first_of_seq(alt.elements, a)
                new_first |= f
                new_null = new_null or n
            if not new_first <= first[rule.name] or (new_null and not nullable[rule.name]):
                first[rule.name] |= new_first
                nullable[rule.name] = nullable[rule.name] or new_null
                changed = True
    return a


def _is_lr_alt(alt: Alt, rule_name: str) -> bool:
    for elem in alt.elements:
        if isinstance(elem, Labeled):
            elem = elem.sub
        if isinstance(elem, Quant) and elem.kind in ("?", "*"):
            continue
        if isinstance(elem, Ref) and not elem.is_token:
            return elem.name == rule_name
        return False
    return False


def first_of_seq(elements: list, a: Analysis) -> tuple[set[int], bool]:
    """FIRST of an element sequence plus its nullability."""
    out: set[int] = set()
    for elem in elements:
        f, n = first_of_elem(elem, a)
        out |= f
        if not n:
            return out, False
    return out, True


def first_of_elem(elem, a: Analysis) -> tuple[set[int], bool]:
    if isinstance(elem, Lit):
        kind = a.token_kinds.get(elem.value)
        return ({kind} if kind is not None else set()), False
    if isinstance(elem, Ref):
        if elem.name == "EOF":
            return {0}, False
        if elem.is_token:
            kind = a.token_kinds.get(elem.name)
            return ({kind} if kind is not None else set()), False
        return set(a.first.get(elem.name, ())), a.nullable.get(elem.name, False)
    if isinstance(elem, Labeled):
        return first_of_elem(elem.sub, a)
    if isinstance(elem, Group):
        out: set[int] = set()
        nullable = False
        for alt in elem.alts:
            f, n = first_of_seq(alt.elements, a)
            out |= f
            nullable = nullable or n
        return out, nullable
    if isinstance(elem, Quant):
        f, n = first_of_elem(elem.sub, a)
        if elem.kind == "+":
            return f, n
        return f, True
    if isinstance(elem, Predicate):
        return set(), True
    if isinstance(elem, Action):
        return set(), True
    if isinstance(elem, (CharSet, Neg, Wildcard)):
        return set(), False
    return set(), True


def compute_follow(rules: list[Rule], a: Analysis) -> dict[str, set[int]]:
    """Classic FOLLOW computation over the grammar AST."""
    follow: dict[str, set[int]] = {r.name: set() for r in rules}
    rule_names = {r.name for r in rules}
    changed = True
    while changed:
        changed = False
        for rule in rules:
            for alt in rule.alts:
                changed |= _propagate(alt.elements, follow[rule.name], follow, a)
    return follow


def _propagate(elements: list, tail: set[int], follow: dict[str, set[int]], a: Analysis) -> bool:
    changed = False
    for i, elem in enumerate(elements):
        rest = elements[i + 1 :]
        f, n = first_of_seq(rest, a)
        following = set(f) | (set(tail) if n else set())
        changed |= _propagate_elem(elem, following, follow, a)
    return changed


def _propagate_elem(elem, following: set[int], follow: dict[str, set[int]], a: Analysis) -> bool:
    changed = False
    if isinstance(elem, Ref) and not elem.is_token:
        target = follow.get(elem.name)
        if target is not None and not following <= target:
            target |= following
            changed = True
        return changed
    if isinstance(elem, Labeled):
        return _propagate_elem(elem.sub, following, follow, a)
    if isinstance(elem, Group):
        for alt in elem.alts:
            changed |= _propagate(alt.elements, following, follow, a)
        return changed
    if isinstance(elem, Quant):
        if elem.kind in ("*", "+"):
            inner_first, _ = first_of_elem(elem.sub, a)
            following = set(following) | set(inner_first)
        return _propagate_elem(elem.sub, following, follow, a)
    return changed
