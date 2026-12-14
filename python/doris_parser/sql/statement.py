"""Statement semantics: categories, tables, columns and clauses."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..tree import Node, Token
from .format import format_sql
from .hints import Hint, hints
from .internal import _unquote
from .nodes import SqlNode
from .query import Query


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

_CTE_CATEGORY_BY_KIND = {
    "insertTable": "INSERT",
    "insertIntoTVF": "INSERT",
    "update": "UPDATE",
    "delete": "DELETE",
    "mergeInto": "MERGE",
    "truncateTable": "TRUNCATE",
    "copyInto": "COPY",
}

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
        self.has_join = bool(self.node.find_all("joinRelation"))
        self.query = Query(self.node)
        self.where = self.query.where
        self.group_by = self.query.group_by
        self.having = self.query.having
        self.qualify = self.query.qualify
        self.limit = self.query.limit
        self.order_by = self.query.order_by

    #: ``format_sql(self.sql)``; kept as a property so the text is formatted
    #: on demand instead of being duplicated in the object.
    @property
    def formatted(self) -> str:
        return format_sql(self.sql)

    # The presence flags are views over the clause texts: one piece of state,
    # two ways to ask about it.
    @property
    def has_where(self) -> bool:
        return self.where is not None

    @property
    def has_group_by(self) -> bool:
        return self.group_by is not None

    @property
    def has_having(self) -> bool:
        return self.having is not None

    @property
    def has_qualify(self) -> bool:
        return self.qualify is not None

    @property
    def has_limit(self) -> bool:
        return self.limit is not None

    @property
    def has_order_by(self) -> bool:
        return self.order_by is not None

    @property
    def hints(self) -> list[Hint]:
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
        # Contract §3.1: first default-channel token inside the statement span.
        # The parse tree only retains default-channel tokens, so the first
        # token leaf is exactly that keyword (comments / whitespace skipped).
        for item in self._raw.walk():
            if isinstance(item, Token) and item.kind != 0:
                return item.text.upper()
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
