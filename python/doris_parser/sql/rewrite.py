"""SQL rewriting: limits, select lists and where conditions.

Rewrites parse the statement once and splice the source text, so every
character outside the rewritten range (case, comments, whitespace) is kept.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..errors import DorisError
from .entry import parse
from .internal import _normalize_column, _tokens, _unquote
from .nodes import SqlNode
from .options import Options


class RewriteError(DorisError):
    """Raised when a rewrite cannot be applied to the given SQL."""

_FOLLOWING_CLAUSES = (
    "aggClause",
    "havingClause",
    "qualifyClause",
    "sortClause",
    "limitClause",
    "queryOrganization",
)

_WHERE_HOST_KINDS = ("querySpecification", "delete", "update")


def _is_where_host(node: SqlNode) -> bool:
    return node.kind in _WHERE_HOST_KINDS or (
        node.kind == "supportedDmlStatement" and node.alt in ("delete", "update")
    )


def _splice(text: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply (start, end, replacement) edits from the end of the text."""
    return apply_edits(text, [Edit(*edit) for edit in edits])


#: Clause ordering, used only to break ties when two edits insert at the same
#: offset: a later clause must land to the right of an earlier one.
_CLAUSE_RANK = {
    "selectClause": 0,
    "whereClause": 1,
    "aggClause": 2,
    "havingClause": 3,
    "qualifyClause": 4,
    "sortClause": 5,
    "limitClause": 6,
    "queryOrganization": 6,
}


@dataclass(frozen=True)
class Edit:
    """One replacement of ``text[start:end]`` with ``replacement``.

    ``rank`` only decides the order of two *insertions* at the same offset
    (``start == end``); edits that replace real text never overlap by
    construction.
    """

    start: int
    end: int
    replacement: str
    rank: int = 0


def apply_edits(text: str, edits: list[Edit]) -> str:
    """Apply every edit against the original offsets, from the end backwards."""
    out = text
    for edit in sorted(edits, key=lambda e: (-e.start, -e.rank)):
        out = out[: edit.start] + edit.replacement + out[edit.end :]
    return out



def _single_statement(text: str, options: Options) -> "Statement":
    statements = parse(text, options)
    if len(statements) != 1:
        raise RewriteError(f"expected exactly one statement, found {len(statements)}")
    return statements[0]


def _tail_offset(text: str, options: Options, node: SqlNode) -> int:
    """Offset just after the last default-channel token of ``node``."""
    tail = node.start
    for token in _tokens(text, options):
        if token.kind == 0 or token.channel != 0:
            continue
        if node.start <= token.start and token.end <= node.end:
            tail = max(tail, token.end)
    return tail


def _outer_of(node: SqlNode, predicate, deep: bool) -> list[SqlNode]:
    found = [item for item in node.walk() if predicate(item)]
    if deep or not found:
        return found
    outermost = [item for item in found if not any(predicate(a) for a in item.ancestors())]
    return outermost or found


def _select_list_region(clause: SqlNode) -> tuple[Optional[SqlNode], list[SqlNode]]:
    seq = next((n for n in clause.walk() if n.kind == "namedExpressionSeq"), None)
    if seq is None:
        return None, []
    return seq, [c for c in seq.nodes() if c.kind == "namedExpression"]


def _star_of(named: SqlNode) -> Optional[SqlNode]:
    for child in named.nodes():
        if child.kind != "expression":
            continue
        for node in child.walk():
            if node.alt == "star":
                return node
    return None


def _item_columns(named: SqlNode) -> list[str]:
    out: list[str] = []
    for node in named.walk():
        if node.kind != "primaryExpression" or node.alt not in (
            "columnReference",
            "dereference",
        ):
            continue
        parent = node.parent
        if (
            parent is not None
            and parent.kind == "primaryExpression"
            and parent.alt in ("columnReference", "dereference")
        ):
            continue
        key = _normalize_column(node.text)
        if key and key not in out:
            out.append(key)
    return out


def rewrite_limit(
    text: str,
    limit: int,
    offset: Optional[int] = None,
    mode: str = "set",
    deep: bool = False,
    options: Optional[Options] = None,
) -> str:
    """Set or shrink the ``LIMIT`` of a statement.

    ``mode="set"`` replaces the limit with ``limit`` (and ``offset`` when
    given); ``mode="min"`` keeps the smaller of the existing and the new limit,
    preserving an existing offset.  A statement without a limit gets one.
    """
    options = options or Options()
    statement = _single_statement(text, options)
    return apply_edits(
        text, _plan_limit(text, options, statement.node, limit, offset, mode, deep)
    )


def _plan_limit(
    text: str,
    options: Options,
    root: SqlNode,
    limit: int,
    offset: Optional[int],
    mode: str,
    deep: bool,
) -> list[Edit]:
    """The edits :func:`rewrite_limit` would apply to an already parsed tree."""
    if mode not in ("set", "min"):
        raise RewriteError(f"unknown mode {mode!r}; expected 'set' or 'min'")
    if not isinstance(limit, int) or limit < 0:
        raise RewriteError("limit must be a non-negative integer")
    if offset is not None and (not isinstance(offset, int) or offset < 0):
        raise RewriteError("offset must be a non-negative integer")
    clauses = [n for n in root.walk() if n.kind == "limitClause"]
    chosen: list[SqlNode] = []
    if clauses:
        depths = [(len(clause.ancestors()), clause) for clause in clauses]
        min_depth = min(depth for depth, _ in depths)
        chosen = [c for d, c in depths if deep or d == min_depth]
    edits: list[Edit] = []
    for clause in chosen:
        tokens = [
            t
            for t in _tokens(text, options)
            if t.kind != 0 and t.channel == 0 and clause.start <= t.start and t.end <= clause.end
        ]
        keyword = tokens[0].text if tokens else "limit"
        integers = [t for t in tokens if t.name == "INTEGER_VALUE"]
        upper = [t.text.upper() for t in tokens]
        has_offset_kw = "OFFSET" in upper
        has_comma = any(t.text == "," for t in tokens)
        offset_keyword = "offset"
        existing_count: Optional[int] = None
        existing_offset: Optional[int] = None
        if has_offset_kw:
            offset_keyword = tokens[upper.index("OFFSET")].text
            existing_count = int(integers[0].text) if integers else None
            existing_offset = int(integers[1].text) if len(integers) > 1 else None
        elif has_comma:
            existing_offset = int(integers[0].text) if integers else None
            existing_count = int(integers[1].text) if len(integers) > 1 else None
        elif integers:
            existing_count = int(integers[0].text)
        if mode == "min":
            if existing_count is None:
                raise RewriteError("the existing LIMIT is not an integer literal")
            new_count = min(existing_count, limit)
            if has_offset_kw:
                replacement = f"{keyword} {new_count} {offset_keyword} {existing_offset}"
            elif has_comma:
                replacement = f"{keyword} {existing_offset}, {new_count}"
            else:
                replacement = f"{keyword} {new_count}"
        elif offset is not None:
            replacement = f"{keyword} {offset}, {limit}"
        else:
            replacement = f"{keyword} {limit}"
        edits.append(Edit(clause.start, clause.end, replacement, _CLAUSE_RANK["limitClause"]))
    if not chosen:
        if not any(n.kind == "queryOrganization" for n in root.walk()):
            raise RewriteError("this statement does not support LIMIT")
        insert_at = _tail_offset(text, options, root)
        addition = f" limit {offset}, {limit}" if offset is not None else f" limit {limit}"
        edits.append(Edit(insert_at, insert_at, addition, _CLAUSE_RANK["limitClause"]))
    return edits


def _rewrite_star(
    text: str,
    item: SqlNode,
    star: SqlNode,
    allow: Optional[list[str]],
    deny: Optional[list[str]],
) -> str:
    qualifier = next((c for c in star.nodes() if c.kind == "qualifiedName"), None)
    prefix = f"{qualifier.text}." if qualifier is not None else ""
    if allow is not None:
        names = [_unquote(name) for name in allow]
        if not names:
            raise RewriteError("the allow list is empty, the wildcard cannot be expanded")
        # A name that already carries a qualifier is used verbatim; only bare
        # names inherit the wildcard's qualifier, so "e.*" + "e.id" stays
        # "e.id" instead of becoming "e.e.id".
        return ", ".join(name if "." in name else prefix + name for name in names)
    assert deny is not None
    # Inside "except (...)" the qualifier is implied by the wildcard, so it must
    # not be repeated ("e.* except (e.salary)" is not valid Doris).
    denied = [
        name[len(prefix) :] if prefix and name.startswith(prefix) else name
        for name in (_unquote(item) for item in deny)
    ]
    if not denied:
        return item.text
    existing = next(
        (c for c in star.nodes() if c.kind == "exceptOrReplace" and c.alt == "except"),
        None,
    )
    if existing is not None:
        seq = next((n for n in existing.walk() if n.kind == "namedExpressionSeq"), None)
        current = seq.text if seq is not None else ""
        replacement = f"except ({current}, {', '.join(denied)})"
        return text[item.start : existing.start] + replacement + text[existing.end : item.end]
    return f"{item.text} except ({', '.join(denied)})"


def rewrite_select(
    text: str,
    allow: Optional[list[str]] = None,
    deny: Optional[list[str]] = None,
    deep: bool = False,
    options: Optional[Options] = None,
) -> str:
    """Filter the select list by column permissions.

    ``allow`` keeps only items whose columns are all allowed (an intersection);
    ``deny`` removes items touching a denied column (a difference).  A wildcard
    is expanded to the allow list, or becomes ``* except (denied...)``.
    """
    options = options or Options()
    statement = _single_statement(text, options)
    return apply_edits(
        text, _plan_select(text, statement.node, allow, deny, deep)
    )


def _plan_select(
    text: str,
    root: SqlNode,
    allow: Optional[list[str]],
    deny: Optional[list[str]],
    deep: bool,
) -> list[Edit]:
    """The edits :func:`rewrite_select` would apply to an already parsed tree."""
    if (allow is None) == (deny is None):
        raise RewriteError("pass exactly one of allow= or deny=")
    allow_norm = [_unquote(name) for name in allow] if allow is not None else None
    deny_norm = [_unquote(name) for name in deny] if deny is not None else None
    allow_set = {_normalize_column(name) for name in allow_norm} if allow_norm is not None else None
    deny_set = {_normalize_column(name) for name in deny_norm} if deny_norm is not None else None
    clauses = [n for n in root.walk() if n.kind == "selectClause"]
    if not clauses:
        raise RewriteError("the statement has no select list")
    if not deep:
        depths = [(len(clause.ancestors()), clause) for clause in clauses]
        min_depth = min(depth for depth, _ in depths)
        clauses = [c for d, c in depths if d == min_depth]
    edits: list[Edit] = []
    for clause in clauses:
        seq, items = _select_list_region(clause)
        if seq is None or not items:
            continue
        rendered: list[str] = []
        for item in items:
            star = _star_of(item)
            if star is not None:
                rendered.append(_rewrite_star(text, item, star, allow_norm, deny_norm))
                continue
            columns = _item_columns(item)
            alias_child = next(
                (c for c in item.nodes() if c.kind == "identifierOrText"), None
            )
            alias = _normalize_column(alias_child.text) if alias_child is not None else None
            if allow_set is not None:
                # an item is readable when its alias is allowed or every column
                # it references is allowed (literals reference nothing)
                by_alias = alias is not None and alias in allow_set
                by_columns = all(column in allow_set for column in columns)
                if not by_alias and not by_columns:
                    continue
                rendered.append(item.text)
            else:
                assert deny_set is not None
                denied = (alias is not None and alias in deny_set) or any(
                    column in deny_set for column in columns
                )
                if denied:
                    continue
                rendered.append(item.text)
        if not rendered:
            raise RewriteError("all select items would be removed")
        edits.append(Edit(seq.start, seq.end, ", ".join(rendered), _CLAUSE_RANK["selectClause"]))
    if not edits:
        raise RewriteError("no select list to rewrite")
    return edits


def rewrite_where(
    text: str,
    allow: Optional[list[str]] = None,
    deny: Optional[list[str]] = None,
    deep: bool = False,
    options: Optional[Options] = None,
) -> str:
    """And a row-permission predicate into every target ``WHERE``.

    ``allow`` conditions are OR-ed together (the rows the user may see), ``deny``
    conditions are AND-ed as negations (the rows the user may not see); both are
    combined with the existing condition.  Targets without a ``WHERE`` get one.
    """
    options = options or Options()
    statement = _single_statement(text, options)
    return apply_edits(
        text, _plan_where(text, options, statement.node, allow, deny, deep)
    )


def _plan_where(
    text: str,
    options: Options,
    root: SqlNode,
    allow: Optional[list[str]],
    deny: Optional[list[str]],
    deep: bool,
) -> list[Edit]:
    """The edits :func:`rewrite_where` would apply to an already parsed tree."""
    if allow is None and deny is None:
        raise RewriteError("pass allow= or deny=")
    allow_list = [c for c in (allow or []) if c.strip()]
    deny_list = [c for c in (deny or []) if c.strip()]
    if not allow_list and not deny_list:
        raise RewriteError("the condition list is empty")
    parts: list[str] = []
    if allow_list:
        parts.append("(" + ") or (".join(allow_list) + ")")
    if deny_list:
        parts.append(" and ".join(f"not ({condition})" for condition in deny_list))
    extra = " and ".join(parts)
    hosts = _outer_of(root, _is_where_host, deep)
    if not hosts:
        raise RewriteError("the statement has no query or DML target for WHERE")
    edits: list[Edit] = []
    for host in hosts:
        where = next((c for c in host.nodes() if c.kind == "whereClause"), None)
        if where is not None:
            keyword = where.text.split(None, 1)[0]
            expression = next(
                (c for c in where.nodes() if c.kind == "booleanExpression"), None
            )
            old = expression.text if expression is not None else where.text[len(keyword) :].strip()
            edits.append(
                Edit(
                    where.start,
                    where.end,
                    f"{keyword} ({old}) and ({extra})",
                    _CLAUSE_RANK["whereClause"],
                )
            )
        else:
            insert_at = _tail_offset(text, options, host)
            before_clause = False
            following = [
                child.start
                for child in host.nodes()
                if child.kind in _FOLLOWING_CLAUSES and child.start < child.end
            ]
            if following:
                insert_at = min(following)
                before_clause = True
            lead = "" if insert_at > 0 and text[insert_at - 1] == " " else " "
            trail = " " if before_clause else ""
            edits.append(
                Edit(
                    insert_at,
                    insert_at,
                    f"{lead}where {extra}{trail}",
                    _CLAUSE_RANK["whereClause"],
                )
            )
    return edits
