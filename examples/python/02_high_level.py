"""Example 2 - the high-level layer: statements, tables, columns, hints.

    python3 examples/python/02_high_level.py

``doris_parser.sql`` is the sqlglot-style layer.  Instead of a parse tree you get
a ``Statement`` with the things an application actually asks about: its
category, the tables it reads and writes, its CTEs, its select list, its clause
texts, its hints - plus a navigable ``node`` when you need to go deeper.

The other two ports print the same text; see ``examples/README.md`` for the
three commands and the diff.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "python"))

from doris_parser import sql  # noqa: E402


def section(title: str) -> None:
    print()
    print(f"## {title}")


def opt(value, default: str = "-") -> str:
    """Render an optional value the same way in all three languages."""
    return default if value is None else str(value)


def visible(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")


def quote(value) -> str:
    """Render an optional string in one language-neutral form."""
    return '"-"' if value is None else '"' + visible(value) + '"'


def flag(value: bool) -> str:
    return "1" if value else "0"


def table_line(table) -> str:
    return f"{table.kind}:{opt(table.catalog)}:{opt(table.database)}:{opt(table.name)}:{opt(table.alias)}"


def column_line(column) -> str:
    return column.name if column.alias is None else f"{column.name}[{column.alias}]"


# ---------------------------------------------------------------------------
section("parse: a script becomes a list of statements")

for index, statement in enumerate(sql.parse("SELECT 1; INSERT INTO t VALUES (1); SELECT 2")):
    print(f"[{index}] {statement.category:<7} {statement.kind:<18} {statement.sql}")

# parse_one() insists on exactly one statement; parse_expression() takes a bare
# expression instead of a statement.
one = sql.parse_one("select 1")
print(f"parse_one        category={one.category} sql={one.sql}")
expression = sql.parse_expression("a + 1")
print(f"parse_expression sql={expression.sql} columns=[{', '.join(expression.columns)}]")

# ---------------------------------------------------------------------------
section("the statement model")

statement = sql.parse_one(
    "SELECT u.id, count(*) AS n FROM users u "
    "WHERE u.age > 18 GROUP BY u.id HAVING count(*) > 2 "
    "ORDER BY n DESC LIMIT 10"
)
print(f"category = {statement.category}")
print(f"kind     = {statement.kind}")
print(f"tables   = [{', '.join(table_line(t) for t in statement.tables)}]")
print(f"columns  = [{', '.join(column_line(c) for c in statement.columns)}]")
print(f"ctes     = [{', '.join(statement.ctes)}]")
for name in ("where", "group_by", "having", "order_by", "limit"):
    print(f"{name:<9}= {opt(getattr(statement, name))}")
for name in ("has_where", "has_group_by", "has_having", "has_order_by", "has_limit", "has_join"):
    print(f"{name:<13}= {flag(getattr(statement, name))}")

# ---------------------------------------------------------------------------
section("input / output tables")

# The read/write split comes from the statement's own element labels, so it also
# covers targets that never appear in a FROM list.
for text in [
    "INSERT INTO db.target SELECT * FROM staging",
    "CREATE TABLE db.t (id int)",
    "WITH x AS (SELECT 1) DELETE FROM db.t WHERE id > 0",
    "SELECT * FROM a JOIN b ON a.id = b.id",
]:
    s = sql.parse_one(text)
    ins = ", ".join(t.text for t in s.input_tables) or "-"
    outs = ", ".join(t.text for t in s.output_tables) or "-"
    print(f"{s.category:<7} in={ins:<24} out={outs}")

# ---------------------------------------------------------------------------
section("CTEs")

cte = sql.parse_one(
    "WITH base AS (SELECT * FROM raw), agg AS (SELECT count(*) FROM base) SELECT * FROM agg"
)
print(f"ctes     = [{', '.join(cte.ctes)}]")
print(f"tables   = [{', '.join(t.text for t in cte.tables)}]")
print(f"category = {cte.category}")

# ---------------------------------------------------------------------------
section("navigating the node")

node = statement.node
where = node.find("whereClause")
print(f"find('whereClause')      text={where.text}")
print(f"                          line={where.line} column={where.column}")
print(f"find_all('limitClause')  count={len(node.find_all('limitClause'))}")
print(f"ancestors of whereClause {', '.join(a.kind for a in where.ancestors())}")

# The grammar's "label=" bindings are exposed as arg/args.
insert_node = sql.parse_one("INSERT INTO db.t (a, b) SELECT a, b FROM src").node
insert = insert_node.find("insertTable")
print(f"insertTable arg('tableName') = {insert.arg('tableName').text}")
print(f"insertTable arg('cols')      = {insert.arg('cols').text}")
print(f"insertTable args('cols')     = {len(insert.args('cols'))}")

# to_dict()/to_json() give the documented JSON shape; the pretty form is the
# same text in all three ports.
select_node = sql.parse_one("SELECT a FROM t WHERE b > 1").node
print(f"to_json lines            = {len(select_node.to_json(indent=2).splitlines())}")
print(f"to_json first two lines  = {visible(chr(10).join(select_node.to_json(indent=2).splitlines()[:2]))}")

# ---------------------------------------------------------------------------
section("the query block: which clause is the statement's own")

# A parse tree is flat: in the next statement both WHERE clauses are siblings in
# document order.  `statement.query` answers "which of them belongs to this
# statement?" so that `statement.where` and rewrite_where never disagree.
nested = sql.parse_one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2")
print(f"statement.where          = {opt(nested.where)}")
print(f"node.find_all('whereClause') = {len(nested.node.find_all('whereClause'))}")
print(f"query.subqueries()       = {len(nested.query.subqueries())}")
print(f"subquery.where           = {opt(nested.query.subqueries()[0].where)}")

# A window's ORDER BY belongs to the window, not to the statement.
window = sql.parse_one("SELECT a, rank() OVER (ORDER BY b) AS r FROM t")
print(f"window  order_by         = {opt(window.order_by)}  has_order_by={flag(window.has_order_by)}")
print(f"window  find_all('sortClause') = {len(window.node.find_all('sortClause'))}")

# UPDATE and DELETE carry their clause directly, with no `query` wrapper.
update = sql.parse_one("UPDATE t SET k1 = 1 WHERE k2 = 2")
print(f"update  where            = {opt(update.where)}  query.node.kind={update.query.node.kind}")

# find()/find_all() stay structural: they search the whole subtree, subqueries
# included, and ignore ownership entirely.
print(f"query.where / find()     = {opt(nested.query.where)} / {nested.query.find('whereClause').text}")

# ---------------------------------------------------------------------------
section("splitting a script")

for index, part in enumerate(sql.split_sql("SELECT 1; SELECT ';'; -- trailing comment\nSELECT 3")):
    print(f"part[{index}] = {visible(part.strip())}")
print("(a ';' inside a string literal or a comment does not split)")

# ---------------------------------------------------------------------------
section("formatting")

print(visible(sql.format_sql("select a,b from t where a>1 and b<2 order by a limit 5", indent=2)))

# ---------------------------------------------------------------------------
section("hints")

hinted = "SELECT /*+ SET_VAR(enable_profile=true), BROADCAST(t) */ * FROM t"
for hint in sql.hints(hinted):
    assignments = ", ".join(f"{a.key}={opt(a.value, '')}" for a in hint.assignments)
    print(f"hint {hint.name:<10} args={quote(hint.args):<24} assignments=[{assignments}]")
print(f"hint_value      = {opt(sql.hint_value(hinted, 'enable_profile'))}")
print(f"hint_value miss = {opt(sql.hint_value(hinted, 'no_such_key'))}")
print(f"set_hint_value  = {sql.set_hint_value('SELECT * FROM t', 'exec_mem_limit', '8G')}")
print(f"set_hint(args)  = {sql.set_hint('SELECT * FROM t', 'BROADCAST', 't')}")
print(f"set_hint(bare)  = {sql.set_hint('SELECT * FROM t', 'BROADCAST')}")
print(f"remove_hint     = {sql.remove_hint(hinted, 'enable_profile')}")
print(f"clear_hints     = {sql.clear_hints(hinted)}")
