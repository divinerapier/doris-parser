"""The query block: "which clause belongs to this query?".

A parse tree is flat by nature: ``SELECT * FROM (SELECT 1 WHERE a) x WHERE b``
holds two ``whereClause`` nodes as siblings in document order, and the answer to
"what is this statement's WHERE?" depends on which of them the *statement* owns.

That question is answered here, once, so that :class:`Statement` and the rewrite
API cannot disagree about it.
"""

from __future__ import annotations

from typing import Iterable, Optional

from .nodes import SqlNode

#: Clause kinds that a ``querySpecification`` (or a DML target) owns.
_SPEC_KINDS = ("whereClause", "aggClause", "havingClause", "qualifyClause")

#: Clause kinds that a ``queryOrganization`` owns.
_ORG_KINDS = ("sortClause", "limitClause")

#: Every clause kind :func:`owned_clause` understands.
CLAUSE_KINDS = _SPEC_KINDS + _ORG_KINDS

#: Nodes that open a new scope: a clause below one belongs to that inner query.
_SCOPE_BARRIERS = ("relationPrimary", "cte", "insertTable", "insertValues")

#: The only rules that may sit between a statement and its *own* query.  A
#: ``query`` whose path also crosses an expression or a clause is a subquery, so
#: ``update t set a = 1 where b in (select …)`` has no own query at all.
_QUERY_PATH = ("statement", "statementBase", "supportedDmlStatement")


def _ancestors_within(node: SqlNode, root: SqlNode) -> list[SqlNode]:
    """Ancestors of ``node`` strictly below ``root``."""
    out: list[SqlNode] = []
    for ancestor in node.ancestors():
        if ancestor is root:
            break
        out.append(ancestor)
    return out


def _is_owner(node: SqlNode, kind: str) -> bool:
    """Whether ``node`` is the semantic owner of a ``kind`` clause."""
    if kind in _SPEC_KINDS:
        if node.kind == "querySpecification":
            return True
        # UPDATE / DELETE carry their WHERE directly, with no query above them
        if node.kind in ("delete", "update"):
            return True
        return node.kind == "supportedDmlStatement" and node.alt in ("delete", "update")
    if kind in _ORG_KINDS:
        return node.kind == "queryOrganization"
    return False


def owned_clause(scope: SqlNode, kind: str) -> Optional[SqlNode]:
    """The clause of ``kind`` that ``scope``'s own query owns.

    The *shallowest* owner wins, so an outer ``WHERE`` beats a subquery's; a
    ``sortClause`` inside ``OVER (...)`` has no ``queryOrganization`` above it
    inside the window, so it is never reported as the statement's ``ORDER BY``.
    """
    best: Optional[tuple[int, int, SqlNode]] = None
    for node in scope.walk():
        if not _is_owner(node, kind):
            continue
        ancestors = _ancestors_within(node, scope)
        if any(a.kind in _SCOPE_BARRIERS for a in ancestors):
            continue
        clause = next((c for c in node.nodes() if c.kind == kind), None)
        if clause is None:
            continue
        rank = (len(ancestors), clause.start)
        if best is None or rank < best[:2]:
            best = (rank[0], rank[1], clause)
    return best[2] if best is not None else None


def own_query(scope: SqlNode) -> Optional[SqlNode]:
    """The ``query`` node the statement itself is, ignoring subqueries and CTEs."""
    best: Optional[tuple[int, SqlNode]] = None
    for node in scope.walk():
        if node.kind != "query":
            continue
        ancestors = _ancestors_within(node, scope)
        if any(a.kind not in _QUERY_PATH for a in ancestors):
            continue
        if best is None or len(ancestors) < best[0]:
            best = (len(ancestors), node)
    return best[1] if best is not None else None


class Query:
    """The query block of a statement: its own clauses, and its subqueries.

    ``Statement.query`` is one of these. It answers with the clauses the
    statement itself owns, so a vendored subquery cannot answer for it::

        >>> parse_one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2").where
        'WHERE o = 2'

    Drill into a subquery explicitly through :attr:`subqueries`.
    """

    __slots__ = ("node",)

    def __init__(self, node: SqlNode) -> None:
        #: the statement's own ``query`` node, or the statement root for DML
        #: statements, which carry their clauses without a ``query`` wrapper.
        self.node = own_query(node) or node

    # -- clauses ---------------------------------------------------------
    def clause(self, kind: str) -> Optional[SqlNode]:
        """The node of the clause this query owns, or ``None``."""
        return owned_clause(self.node, kind)

    def clause_text(self, kind: str) -> Optional[str]:
        """The raw text of the clause this query owns, or ``None``."""
        node = self.clause(kind)
        return node.text if node is not None else None

    def has(self, kind: str) -> bool:
        return self.clause(kind) is not None

    @property
    def where(self) -> Optional[str]:
        return self.clause_text("whereClause")

    @property
    def group_by(self) -> Optional[str]:
        return self.clause_text("aggClause")

    @property
    def having(self) -> Optional[str]:
        return self.clause_text("havingClause")

    @property
    def qualify(self) -> Optional[str]:
        return self.clause_text("qualifyClause")

    @property
    def order_by(self) -> Optional[str]:
        return self.clause_text("sortClause")

    @property
    def limit(self) -> Optional[str]:
        return self.clause_text("limitClause")

    # -- nesting ---------------------------------------------------------
    def subqueries(self) -> list["Query"]:
        """Every nested query (FROM subquery, CTE body, ``IN (SELECT ...)``)."""
        out: list[Query] = []
        for node in self.node.walk():
            if node.kind != "query" or node is self.node:
                continue
            out.append(Query(node))
        return out

    def find_all(self, name: str) -> list[SqlNode]:
        """Structural search across the whole subtree (subqueries included)."""
        return self.node.find_all(name)

    def find(self, name: str) -> Optional[SqlNode]:
        return self.node.find(name)

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        clauses: Iterable[str] = (
            name
            for name, value in (
                ("where", self.where),
                ("group_by", self.group_by),
                ("having", self.having),
                ("qualify", self.qualify),
                ("order_by", self.order_by),
                ("limit", self.limit),
            )
            if value is not None
        )
        return "Query(" + ", ".join(clauses) + ")"
