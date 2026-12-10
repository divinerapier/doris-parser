"""High-level, sqlglot-style SQL API.

This module is the ergonomic layer built on top of the low-level runtime
(lexer, parser VM, raw parse tree).  It answers the questions an application
usually has: which statement is this, which tables and CTEs does it touch,
which columns does it select, where are its clauses, and what does it look
like formatted.

    >>> from doris_parser import sql
    >>> stmt = sql.parse_one("select a.k from db.t a where a.v > 1 limit 10")
    >>> stmt.category
    'SELECT'
    >>> [(t.database, t.name, t.alias) for t in stmt.tables]
    [('db', 't', 'a')]
    >>> stmt.limit
    'limit 10'

The low-level API (any parser rule, raw nodes, parse tables, lexer) lives in
:mod:`doris_parser` and :mod:`doris_parser.raw`; nothing here changes it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Optional, Union

from .lexer import Lexer
from .parser import ParseError, Parser
from . import tables as _tables_fn
from .tree import Node, Token

__all__ = [
    "ColumnRef",
    "Expression",
    "Hint",
    "Options",
    "RewriteError",
    "SqlNode",
    "Statement",
    "TableRef",
    "clear_hints",
    "format_sql",
    "hint_value",
    "hints",
    "parse",
    "parse_expression",
    "parse_one",
    "remove_hint",
    "rewrite_limit",
    "rewrite_select",
    "rewrite_where",
    "set_hint",
    "set_hint_value",
    "split_sql",
]


@dataclass
class Options:
    """Options accepted by the high-level entry points."""

    ansi_sql_syntax: bool = False
    no_backslash_escapes: bool = False
    case_sensitive: bool = False


# ---------------------------------------------------------------------------
# tokenizing / parsing through the low-level API
# ---------------------------------------------------------------------------


def _tokens(text: str, options: Options) -> list[Token]:
    lexer = Lexer(
        text,
        _tables_fn(),
        no_backslash_escapes=options.no_backslash_escapes,
        case_insensitive=not options.case_sensitive,
    )
    return lexer.tokenize()


def _raw_parse(text: str, rule: str, options: Options) -> tuple[Node, list[Token]]:
    toks = _tokens(text, options)
    parser = Parser(_tables_fn(), toks, ansi_sql_syntax=options.ansi_sql_syntax)
    return parser.parse(rule), toks


def _statement_nodes(root: Node) -> list[Node]:
    return [child for child in root.children if isinstance(child, Node) and child.rule == "statement"]


# ---------------------------------------------------------------------------
# SqlNode: navigable wrapper over the raw tree
# ---------------------------------------------------------------------------


class SqlNode:
    """A navigable view of one raw parse-tree node (with parent links)."""

    __slots__ = ("_raw", "_source", "_parent", "children")

    def __init__(self, raw: Node, source: str, parent: Optional["SqlNode"] = None) -> None:
        self._raw = raw
        self._source = source
        self._parent = parent
        self.children: list[Union["SqlNode", Token]] = [
            SqlNode(child, source, self) if isinstance(child, Node) else child
            for child in raw.children
        ]

    # -- identity --------------------------------------------------------
    @property
    def kind(self) -> str:
        return self._raw.rule

    @property
    def alt(self) -> Optional[str]:
        return self._raw.alt

    def is_kind(self, name: str) -> bool:
        return self._raw.rule == name or self._raw.alt == name

    @property
    def parent(self) -> Optional["SqlNode"]:
        return self._parent

    # -- geometry --------------------------------------------------------
    @property
    def start(self) -> int:
        return self._raw.start

    @property
    def end(self) -> int:
        return self._raw.end

    @property
    def text(self) -> str:
        return self._source[self._raw.start : self._raw.end]

    #: alias of :attr:`text`, mirroring sqlglot's ``Expression.sql()``.
    @property
    def sql(self) -> str:
        return self.text

    @property
    def line(self) -> int:
        return self._source.count("\n", 0, self._raw.start) + 1

    @property
    def column(self) -> int:
        return self._raw.start - self._source.rfind("\n", 0, self._raw.start)

    # -- navigation ------------------------------------------------------
    def nodes(self) -> list["SqlNode"]:
        return [c for c in self.children if isinstance(c, SqlNode)]

    def tokens(self) -> list[Token]:
        return [c for c in self.children if isinstance(c, Token)]

    def find_all(self, name: str) -> list["SqlNode"]:
        """Every node matching a rule name or an alternative label (self included)."""
        out: list[SqlNode] = []
        stack: list[SqlNode] = [self]
        while stack:
            node = stack.pop()
            if node.is_kind(name):
                out.append(node)
            stack.extend(reversed(node.nodes()))
        return out

    def find(self, name: str) -> Optional["SqlNode"]:
        found = self.find_all(name)
        return found[0] if found else None

    def walk(self) -> Iterable["SqlNode"]:
        """Pre-order traversal (self first)."""
        stack: list[SqlNode] = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node.nodes()))

    #: sqlglot spells this ``dfs``; keep both names for familiarity.
    def dfs(self) -> Iterable["SqlNode"]:
        return self.walk()

    def ancestors(self) -> list["SqlNode"]:
        out: list[SqlNode] = []
        node = self._parent
        while node is not None:
            out.append(node)
            node = node._parent
        return out

    def arg(self, label: str) -> Optional[Union["SqlNode", Token]]:
        indices = self._raw.labels.get(label) or ()
        if not indices:
            return None
        return self.children[indices[0]]

    def args(self, label: str) -> list[Union["SqlNode", Token]]:
        return [self.children[i] for i in self._raw.labels.get(label, ())]

    # -- serialization ---------------------------------------------------
    def to_dict(self) -> dict:
        children = []
        for child in self.children:
            if isinstance(child, SqlNode):
                children.append(child.to_dict())
            else:
                children.append({"kind": "token", "token": child.name, "text": child.text})
        return {
            "kind": self.kind,
            "alt": self.alt,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "children": children,
        }

    def to_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        head = self.kind if not self.alt else f"{self.kind}:{self.alt}"
        return f"SqlNode({head})"


# ---------------------------------------------------------------------------
# semantic helpers
# ---------------------------------------------------------------------------


@dataclass
class TableRef:
    """One relation of the FROM/JOIN list (or the whole query)."""

    kind: str  # table | table_function | subquery | relation_list | unnest
    catalog: Optional[str] = None
    database: Optional[str] = None
    name: Optional[str] = None
    alias: Optional[str] = None
    text: str = ""


@dataclass
class ColumnRef:
    """One item of a SELECT list."""

    name: str
    alias: Optional[str] = None
    text: str = ""


_CATEGORY_BY_KEYWORD = {
    "SELECT": "SELECT",
    "WITH": "SELECT",
    "(": "SELECT",
    "VALUES": "VALUES",
    "INSERT": "INSERT",
    "UPDATE": "UPDATE",
    "DELETE": "DELETE",
    "MERGE": "MERGE",
    "COPY": "COPY",
    "TRUNCATE": "TRUNCATE",
    "CREATE": "CREATE",
    "ALTER": "ALTER",
    "DROP": "DROP",
    "SHOW": "SHOW",
    "DESC": "DESCRIBE",
    "DESCRIBE": "DESCRIBE",
    "SET": "SET",
    "UNSET": "UNSET",
    "USE": "USE",
    "LOAD": "LOAD",
    "EXPORT": "EXPORT",
    "ADMIN": "ADMIN",
    "CALL": "CALL",
    "GRANT": "GRANT",
    "REVOKE": "REVOKE",
    "ANALYZE": "ANALYZE",
    "KILL": "KILL",
    "REFRESH": "REFRESH",
    "BACKUP": "BACKUP",
    "RESTORE": "RESTORE",
    "BEGIN": "TRANSACTION",
    "COMMIT": "TRANSACTION",
    "ROLLBACK": "TRANSACTION",
    "START": "TRANSACTION",
}

_QUOTES = ("`", '"', "'")

#: categories of statements that may start with a CTE (``WITH ...``)
_CTE_CATEGORY_BY_KIND = {
    "insertTable": "INSERT",
    "insertIntoTVF": "INSERT",
    "update": "UPDATE",
    "delete": "DELETE",
    "mergeInto": "MERGE",
    "truncateTable": "TRUNCATE",
    "copyInto": "COPY",
}

#: statement kinds whose `name`/`table` labels do not denote a table
_NON_TABLE_KINDS = (
    "Database",
    "Catalog",
    "Role",
    "Policy",
    "Job",
    "Function",
    "Resource",
    "Repository",
    "Integration",
    "Stage",
    "Branch",
    "Cluster",
)


def _table_from_parts(parts: list[str], alias: Optional[str], text: str) -> TableRef:
    catalog = database = name = None
    if len(parts) >= 3:
        catalog, database, name = parts[-3], parts[-2], parts[-1]
    elif len(parts) == 2:
        database, name = parts
    elif len(parts) == 1:
        name = parts[0]
    return TableRef("table", catalog, database, name, alias, text)


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in _QUOTES:
        return text[1:-1]
    return text


def _wrap_statement(raw: Node, source: str) -> "Statement":
    return Statement(raw, source)


class Statement:
    """Semantic view of one statement."""

    def __init__(self, raw: Node, source: str) -> None:
        self._raw = raw
        self._source = source
        self.node = SqlNode(raw, source)
        self.sql = source[raw.start : raw.end]
        self.kind = self._compute_kind()
        self.category = self._compute_category()
        self.tables = self._compute_tables()
        self.output_tables = self._compute_output_tables()
        self.input_tables = self._compute_input_tables()
        self.ctes = self._compute_ctes()
        self.columns = self._compute_columns()
        self.has_where = bool(self.node.find_all("whereClause"))
        self.has_group_by = bool(self.node.find_all("aggClause"))
        self.has_order_by = bool(self.node.find_all("sortClause"))
        self.has_having = bool(self.node.find_all("havingClause"))
        self.has_qualify = bool(self.node.find_all("qualifyClause"))
        self.has_limit = bool(self.node.find_all("limitClause"))
        self.has_join = bool(self.node.find_all("joinRelation"))
        self.where = self._clause_text("whereClause")
        self.group_by = self._clause_text("aggClause")
        self.having = self._clause_text("havingClause")
        self.qualify = self._clause_text("qualifyClause")
        self.limit = self._clause_text("limitClause")
        self.order_by = self._clause_text("sortClause")
        self.formatted = format_sql(self.sql)

    @property
    def hints(self) -> list["Hint"]:
        """Hint statements found in this statement's text."""
        return hints(self.sql)

    # -- construction helpers -------------------------------------------
    def _compute_kind(self) -> str:
        kind = self._raw.alt or ""
        if kind != "statementBaseAlias":
            return kind
        base = next(
            (c for c in self.node.nodes() if c.kind == "statementBase"),
            None,
        )
        if base is None:
            return kind
        base_alt = base.alt or ""
        if base_alt.endswith("Alias"):
            inner = next((c for c in base.nodes() if c.alt), None)
            return (inner.alt if inner and inner.alt else base_alt)
        return base_alt

    def _first_keyword(self) -> str:
        text = self._source[self._raw.start : self._raw.end]
        for token in text.split(None, 1):
            word = token.strip("(;`\"'")
            if word:
                return word.upper()
        return ""

    def _compute_category(self) -> str:
        keyword = self._first_keyword()
        if keyword == "EXPLAIN":
            return "EXPLAIN"
        if keyword == "WITH":
            # a CTE can lead a query or a DML statement; the statement kind
            # decides which one it is.
            return _CTE_CATEGORY_BY_KIND.get(self.kind, "SELECT")
        return _CATEGORY_BY_KEYWORD.get(keyword, "OTHER")

    def _compute_tables(self) -> list[TableRef]:
        out: list[TableRef] = []
        for rel in self.node.find_all("relationPrimary"):
            alias = self._relation_alias(rel)
            alt = rel.alt or ""
            if alt == "tableName":
                mi = next((c for c in rel.nodes() if c.kind == "multipartIdentifier"), None)
                parts: list[str] = []
                if mi is not None:
                    parts = [_unquote(c.text) for c in mi.nodes() if c.kind == "errorCapturingIdentifier"]
                catalog = database = name = None
                if len(parts) >= 3:
                    catalog, database, name = parts[-3], parts[-2], parts[-1]
                elif len(parts) == 2:
                    database, name = parts
                elif len(parts) == 1:
                    name = parts[0]
                out.append(TableRef("table", catalog, database, name, alias, rel.text))
            elif alt == "tableValuedFunction":
                name = None
                tvf = next((c for c in rel.nodes() if c.kind == "identifier"), None)
                if tvf is not None:
                    name = _unquote(tvf.text)
                out.append(TableRef("table_function", None, None, name, alias, rel.text))
            elif alt == "aliasedQuery":
                out.append(TableRef("subquery", None, None, None, alias, rel.text))
            elif alt == "relationList":
                out.append(TableRef("relation_list", None, None, None, None, rel.text))
            elif alt == "unnestFunction":
                out.append(TableRef("unnest", None, None, None, alias, rel.text))
        return out


    # -- read / write tables ---------------------------------------------
    def _spine(self) -> SqlNode:
        """The rule node that carries the statement's own element labels."""
        node = self.node
        if node.alt != "statementBaseAlias":
            return node
        base = next((c for c in node.nodes() if c.kind == "statementBase"), None)
        if base is None:
            return node
        if (base.alt or "").endswith("Alias"):
            inner = next((c for c in base.nodes() if c.alt), None)
            return inner if inner is not None else base
        return base

    def _label_table(self, spine: SqlNode, labels: tuple[str, ...]) -> Optional[TableRef]:
        for label in labels:
            child = spine.arg(label)
            if isinstance(child, SqlNode) and child.kind in ("multipartIdentifier", "identifier"):
                parts = [_unquote(p) for p in child.text.split(".")] if child.kind == "identifier" else [
                    _unquote(c.text) for c in child.nodes() if c.kind == "errorCapturingIdentifier"
                ]
                return _table_from_parts(parts, None, child.text)
        return None

    def _bare_identifier(self) -> Optional[TableRef]:
        """First multipartIdentifier not inside a relation (TRUNCATE and friends)."""
        for node in self.node.walk():
            if node.kind != "multipartIdentifier":
                continue
            if any(a.kind == "relationPrimary" for a in node.ancestors()):
                continue
            parts = [_unquote(c.text) for c in node.nodes() if c.kind == "errorCapturingIdentifier"]
            return _table_from_parts(parts, None, node.text)
        return None

    def _compute_output_tables(self) -> list[TableRef]:
        spine = self._spine()
        kind = self.kind
        category = self.category
        # kinds that name something other than a table
        if any(word in kind for word in _NON_TABLE_KINDS):
            return []
        if kind == "load":
            for node in self.node.walk():
                if node.kind == "dataDesc":
                    table = self._label_table(node, ("targetTableName",))
                    if table is not None:
                        return [table]
            return []
        if category in ("INSERT", "UPDATE", "DELETE"):
            table = self._label_table(spine, ("tableName",))
            return [table] if table else []
        if category == "MERGE":
            table = self._label_table(spine, ("targetTable",))
            return [table] if table else []
        if category == "CREATE":
            table = self._label_table(spine, ("name", "mvName"))
            return [table] if table else []
        if category in ("ALTER", "DROP"):
            table = self._label_table(spine, ("tableName", "table", "name"))
            return [table] if table else []
        if category in ("TRUNCATE", "COPY"):
            table = self._label_table(spine, ("name", "tableName", "table")) or self._bare_identifier()
            return [table] if table else []
        return []

    def _compute_input_tables(self) -> list[TableRef]:
        outputs = {t.text for t in self.output_tables}
        out: list[TableRef] = []
        seen: set[tuple[str, Optional[str], Optional[str], Optional[str]]] = set()

        def add(table: Optional[TableRef]) -> None:
            if table is None or table.text in outputs:
                return
            key = (table.kind, table.catalog, table.database, table.name)
            if key in seen:
                return
            seen.add(key)
            out.append(table)

        for table in self.tables:
            add(table)
        spine = self._spine()
        for node in self.node.walk():
            if node.kind == "dataDesc":
                add(self._label_table(node, ("sourceTableName",)))
        add(self._label_table(spine, ("existedTable", "baseTable", "source", "srcRelation")))
        if self.category in ("EXPORT", "DESCRIBE", "SHOW", "ANALYZE"):
            labeled = self._label_table(spine, ("tableName", "table", "name", "mvName"))
            add(labeled)
            if labeled is None and self.category in ("DESCRIBE", "ANALYZE"):
                # `DESC <table>` and `ANALYZE TABLE <table>` carry no labels
                add(self._bare_identifier())
        return out

    def _relation_alias(self, rel: SqlNode) -> Optional[str]:
        alias = next((c for c in rel.nodes() if c.kind == "tableAlias"), None)
        if alias is None:
            return None
        text = alias.text.strip()
        if text.upper().startswith("AS "):
            text = text[3:].strip()
        return _unquote(text) if text else None

    def _compute_ctes(self) -> list[str]:
        names: list[str] = []
        for cte in self.node.find_all("cte"):
            for alias in cte.nodes():
                if alias.kind != "aliasQuery":
                    continue
                ident = next((c for c in alias.nodes() if c.kind == "identifier"), None)
                if ident is not None:
                    names.append(_unquote(ident.text))
        return names

    def _compute_columns(self) -> list[ColumnRef]:
        select_clauses = self.node.find_all("selectClause")
        if not select_clauses:
            return []
        # only the outermost query's select list (a CTE or a subquery has a
        # deeper selectClause); all clauses at that depth are used so that
        # `SELECT ... UNION SELECT ...` reports both sides.
        depths = [(len(clause.ancestors()), clause) for clause in select_clauses]
        min_depth = min(depth for depth, _ in depths)
        chosen = {(clause.start, clause.end) for depth, clause in depths if depth == min_depth}
        named_nodes: list[SqlNode] = []
        for named in self.node.find_all("namedExpression"):
            # skip items nested inside another item (`* except (a, b)` and
            # scalar subqueries carry their own namedExpression nodes)
            if any(a.kind == "namedExpression" for a in named.ancestors()):
                continue
            clause = next((a for a in named.ancestors() if a.kind == "selectClause"), None)
            if clause is not None and (clause.start, clause.end) in chosen:
                named_nodes.append(named)
        out: list[ColumnRef] = []
        for named in named_nodes:
            alias_child = next((c for c in named.nodes() if c.kind == "identifierOrText"), None)
            expr_child = next((c for c in named.nodes() if c.kind == "expression"), None)
            alias = _unquote(alias_child.text) if alias_child is not None else None
            if alias is not None:
                name = alias
            elif expr_child is not None:
                name = expr_child.text.strip()
            else:
                name = named.text.strip()
            out.append(ColumnRef(name=name, alias=alias, text=named.text))
        return out

    def _clause_text(self, kind: str) -> Optional[str]:
        node = self.node.find(kind)
        return node.text if node is not None else None

    # -- convenience -----------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "category": self.category,
            "tables": [
                {
                    "kind": t.kind,
                    "catalog": t.catalog,
                    "database": t.database,
                    "name": t.name,
                    "alias": t.alias,
                    "text": t.text,
                }
                for t in self.tables
            ],
            "ctes": list(self.ctes),
            "columns": [{"name": c.name, "alias": c.alias, "text": c.text} for c in self.columns],
            "node": self.node.to_dict(),
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Statement({self.category}, {self.kind})"


class Expression:
    """Semantic view of a standalone expression."""

    def __init__(self, raw: Node, source: str) -> None:
        self._raw = raw
        self._source = source
        self.node = SqlNode(raw, source)
        self.sql = source[raw.start : raw.end]
        self.columns = self._collect_columns()

    def _collect_columns(self) -> list[str]:
        """Outermost column references, in document order.

        The grammar represents ``a.k`` as ``primaryExpression:dereference``
        around ``primaryExpression:columnReference`` nodes, so only the
        outermost dereference/columnReference of a chain is reported.
        """
        out: list[str] = []
        for node in self.node.walk():
            if node.kind != "primaryExpression" or node.alt not in ("columnReference", "dereference"):
                continue
            parent = node.parent
            if (
                parent is not None
                and parent.kind == "primaryExpression"
                and parent.alt in ("columnReference", "dereference")
            ):
                continue
            out.append(node.text)
        return out

    def find_all(self, name: str) -> list[SqlNode]:
        return self.node.find_all(name)

    def find(self, name: str) -> Optional[SqlNode]:
        return self.node.find(name)

    def walk(self) -> Iterable[SqlNode]:
        return self.node.walk()

    def to_dict(self) -> dict:
        return {"columns": list(self.columns), "node": self.node.to_dict()}

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Expression({self.sql!r})"


# ---------------------------------------------------------------------------
# public entry points
# ---------------------------------------------------------------------------


def parse(text: str, options: Optional[Options] = None) -> list[Statement]:
    """Parse every statement of ``text`` (sqlglot's ``sqlglot.parse``)."""
    options = options or Options()
    root, _tokens = _raw_parse(text, "multiStatements", options)
    return [Statement(node, text) for node in _statement_nodes(root)]


def parse_one(text: str, options: Optional[Options] = None) -> Statement:
    """Parse exactly one statement; fail on zero or several."""
    statements = parse(text, options)
    if len(statements) != 1:
        raise ParseError(
            f"expected exactly one statement, found {len(statements)}",
            line=1,
            column=1,
            offset=0,
        )
    return statements[0]


def parse_expression(text: str, options: Optional[Options] = None) -> Expression:
    """Parse a standalone expression (e.g. ``a + 1``)."""
    options = options or Options()
    root, _tokens = _raw_parse(text, "expressionWithEof", options)
    expr = next((c for c in root.children if isinstance(c, Node) and c.rule == "expression"), None)
    if expr is None:  # pragma: no cover - the grammar always produces one
        raise ParseError("expected an expression", line=1, column=1, offset=0)
    return Expression(expr, text)


# ---------------------------------------------------------------------------
# SQL rewriting
# ---------------------------------------------------------------------------


class RewriteError(Exception):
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
    for start, end, replacement in sorted(edits, key=lambda edit: -edit[0]):
        text = text[:start] + replacement + text[end:]
    return text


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


def _normalize_column(name: str) -> str:
    parts = [_unquote(part) for part in name.strip().split(".")]
    return parts[-1].lower() if parts else ""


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
    if mode not in ("set", "min"):
        raise RewriteError(f"unknown mode {mode!r}; expected 'set' or 'min'")
    if not isinstance(limit, int) or limit < 0:
        raise RewriteError("limit must be a non-negative integer")
    if offset is not None and (not isinstance(offset, int) or offset < 0):
        raise RewriteError("offset must be a non-negative integer")
    statement = _single_statement(text, options)
    clauses = [n for n in statement.node.walk() if n.kind == "limitClause"]
    chosen: list[SqlNode] = []
    if clauses:
        depths = [(len(clause.ancestors()), clause) for clause in clauses]
        min_depth = min(depth for depth, _ in depths)
        chosen = [c for d, c in depths if deep or d == min_depth]
    edits: list[tuple[int, int, str]] = []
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
        edits.append((clause.start, clause.end, replacement))
    if not chosen:
        if not any(n.kind == "queryOrganization" for n in statement.node.walk()):
            raise RewriteError("this statement does not support LIMIT")
        insert_at = _tail_offset(text, options, statement.node)
        addition = f" limit {offset}, {limit}" if offset is not None else f" limit {limit}"
        edits.append((insert_at, insert_at, addition))
    return _splice(text, edits)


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
        return ", ".join(prefix + name for name in names)
    assert deny is not None
    denied = [_unquote(name) for name in deny]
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
    if (allow is None) == (deny is None):
        raise RewriteError("pass exactly one of allow= or deny=")
    allow_norm = [_unquote(name) for name in allow] if allow is not None else None
    deny_norm = [_unquote(name) for name in deny] if deny is not None else None
    allow_set = {_normalize_column(name) for name in allow_norm} if allow_norm is not None else None
    deny_set = {_normalize_column(name) for name in deny_norm} if deny_norm is not None else None
    statement = _single_statement(text, options)
    clauses = [n for n in statement.node.walk() if n.kind == "selectClause"]
    if not clauses:
        raise RewriteError("the statement has no select list")
    if not deep:
        depths = [(len(clause.ancestors()), clause) for clause in clauses]
        min_depth = min(depth for depth, _ in depths)
        clauses = [c for d, c in depths if d == min_depth]
    edits: list[tuple[int, int, str]] = []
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
        edits.append((seq.start, seq.end, ", ".join(rendered)))
    if not edits:
        raise RewriteError("no select list to rewrite")
    return _splice(text, edits)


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
    statement = _single_statement(text, options)
    hosts = _outer_of(statement.node, _is_where_host, deep)
    if not hosts:
        raise RewriteError("the statement has no query or DML target for WHERE")
    edits: list[tuple[int, int, str]] = []
    for host in hosts:
        where = next((c for c in host.nodes() if c.kind == "whereClause"), None)
        if where is not None:
            keyword = where.text.split(None, 1)[0]
            expression = next(
                (c for c in where.nodes() if c.kind == "booleanExpression"), None
            )
            old = expression.text if expression is not None else where.text[len(keyword) :].strip()
            edits.append((where.start, where.end, f"{keyword} ({old}) and ({extra})"))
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
            edits.append((insert_at, insert_at, f"{lead}where {extra}{trail}"))
    return _splice(text, edits)


# ---------------------------------------------------------------------------
# formatting
# ---------------------------------------------------------------------------

_BREAK_BEFORE = {
    "SELECT",
    "FROM",
    "WHERE",
    "GROUP",
    "HAVING",
    "QUALIFY",
    "ORDER",
    "LIMIT",
    "OFFSET",
    "UNION",
    "INTERSECT",
    "EXCEPT",
    "JOIN",
    "ON",
    "VALUES",
    "SET",
    "WITH",
}
_NO_SPACE_BEFORE = {",", ")", ";", "]", "."}
_NO_SPACE_AFTER = {"(", "[", "."}
_COMMENT_TOKENS = {"SIMPLE_COMMENT", "BRACKETED_COMMENT"}


def _format_tokens(tokens: list[Token], indent: int) -> str:
    out: list[str] = []
    depth = 0
    prev: Optional[str] = None
    for token in tokens:
        text = token.text
        upper = text.upper()
        if prev is None:
            out.append(text)
        elif upper in _BREAK_BEFORE and prev not in _NO_SPACE_AFTER:
            out.append("\n" + " " * (indent * depth))
            out.append(text)
        elif text in _NO_SPACE_BEFORE or prev in _NO_SPACE_AFTER:
            out.append(text)
        else:
            out.append(" ")
            out.append(text)
        if text in ("(", "["):
            depth += 1
        elif text in (")", "]"):
            depth = max(0, depth - 1)
        prev = text
    return "".join(out)


# ---------------------------------------------------------------------------
# splitting
# ---------------------------------------------------------------------------


def split_sql(text: str, options: Optional[Options] = None) -> list[str]:
    """Split a script into individual statements.

    Semicolons inside string literals, identifiers, comments or parentheses do
    not split.  The returned statements are trimmed and carry no trailing
    semicolon; pieces without any real token (for example a trailing comment)
    are dropped.

        >>> split_sql("select 1; insert into t values (2);")
        ['select 1', 'insert into t values (2)']
        >>> split_sql("select ';' as s; -- trailing")
        ["select ';' as s"]
    """
    options = options or Options()
    toks = _tokens(text, options)
    parts: list[str] = []
    start = 0
    depth = 0
    seen_token = False
    for token in toks:
        if token.kind == 0:
            break
        if token.channel != 0:
            continue
        if token.text in ("(", "["):
            depth += 1
        elif token.text in (")", "]"):
            depth = max(0, depth - 1)
        elif token.text == ";" and depth == 0:
            if seen_token:
                piece = text[start : token.start].strip()
                if piece:
                    parts.append(piece)
            start = token.end
            seen_token = False
            continue
        seen_token = True
    if seen_token:
        piece = text[start:].strip()
        if piece:
            parts.append(piece)
    return parts


# ---------------------------------------------------------------------------
# hints (/*+ ... */)
# ---------------------------------------------------------------------------


@dataclass
class Hint:
    """One hint statement inside a ``/*+ ... */`` block."""

    name: str
    args: Optional[str]
    assignments: list[tuple[str, Optional[str]]]
    text: str


@dataclass
class _Hint:
    name: str
    args: Optional[str]
    assignments: list[tuple[str, Optional[str]]]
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
            public = [(_unquote(k), v) for k, v, _ks, _vs, _e in assignments]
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


def format_sql(text: str, indent: int = 2) -> str:
    """Lightweight clause-per-line formatting of a SQL string.

    It only normalises whitespace: keywords keep their case, expressions are
    not reordered.  Line breaks are inserted before top-level and nested
    clause keywords (``SELECT``, ``FROM``, ``WHERE``, ...), indented by the
    parenthesis depth.
    """
    toks = _tokens(text, Options())
    kept = [
        t
        for t in toks
        if t.kind != 0 and (t.channel == 0 or (t.channel in (1, 2) and t.name != "WS"))
    ]
    return _format_tokens(kept, indent)
