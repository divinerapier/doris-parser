"""Example 3 - rewriting: limits, column permissions, row permissions.

    python3 examples/python/03_rewrite.py

Every rewrite parses the statement once and then splices the source text, so
everything outside the rewritten range - keyword case, comments, whitespace -
survives byte for byte.  The functions raise ``RewriteError`` when the rewrite
cannot be applied (and ``ParseError`` when the input does not parse); both
derive from ``DorisError``, so one except clause covers the library.

The other two ports print the same text; see ``examples/README.md``.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "python"))

import doris_parser  # noqa: E402
from doris_parser import sql  # noqa: E402


def section(title: str) -> None:
    print()
    print(f"## {title}")


def show(label: str, text: str) -> None:
    print(f"{label:<22} {text}")


def show_rewrite(label: str, call) -> None:
    """Print one rewrite result, or the error, without aborting the script."""
    try:
        show(label, call())
    except sql.DorisError as exc:
        show(label, f"!! {exc}")


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit]


# ---------------------------------------------------------------------------
section("rewrite_limit: set a new limit")

show_rewrite("no limit", lambda: sql.rewrite_limit("SELECT * FROM t", 10))
show_rewrite("replace", lambda: sql.rewrite_limit("SELECT * FROM t LIMIT 100", 10))
show_rewrite("with offset", lambda: sql.rewrite_limit("SELECT * FROM t LIMIT 100", 10, offset=20))

# "min" keeps the tighter of the existing and the requested limit - useful when
# a quota must never be loosened by the statement itself.
show_rewrite("min (tighter)", lambda: sql.rewrite_limit("SELECT * FROM t LIMIT 5", 100, mode="min"))
show_rewrite("min (looser)", lambda: sql.rewrite_limit("SELECT * FROM t LIMIT 500", 10, mode="min"))

# deep=True also rewrites nested queries; shallow stops at the outermost LIMIT.
nested = "SELECT * FROM (SELECT * FROM t LIMIT 100) x LIMIT 200"
show_rewrite("shallow", lambda: sql.rewrite_limit(nested, 10))
show_rewrite("deep", lambda: sql.rewrite_limit(nested, 10, deep=True))

# ---------------------------------------------------------------------------
section("rewrite_select: column level access control")

# An allow list keeps what the user may see.  A wildcard is expanded, so the
# result is explicit and downstream tools see exactly what is read.
show_rewrite("allow, explicit", lambda: sql.rewrite_select("SELECT id, name, salary FROM emp", allow=["id", "name"]))
show_rewrite("allow, wildcard", lambda: sql.rewrite_select("SELECT * FROM emp", allow=["id", "name"]))
show_rewrite("allow, qualified", lambda: sql.rewrite_select("SELECT e.* FROM emp e", allow=["e.id", "e.name"]))

# A deny list removes what the user must not see; a surviving wildcard keeps its
# shape as "except (...)":
show_rewrite("deny, explicit", lambda: sql.rewrite_select("SELECT id, name, salary FROM emp", deny=["salary"]))
show_rewrite("deny, wildcard", lambda: sql.rewrite_select("SELECT * FROM emp", deny=["salary"]))
show_rewrite("deny, nested", lambda: sql.rewrite_select("SELECT * FROM (SELECT * FROM emp) x", deny=["salary"], deep=True))

# ---------------------------------------------------------------------------
section("rewrite_where: row level access control")

# An allow list is OR-ed into the predicate; a deny list is AND-ed as "not ...".
# The original condition is preserved inside parentheses.
show_rewrite("allow", lambda: sql.rewrite_where("SELECT * FROM orders", allow=["region = 'EU'"]))
show_rewrite("allow + existing", lambda: sql.rewrite_where("SELECT * FROM orders WHERE amount > 100", allow=["region = 'EU'"]))
show_rewrite("deny", lambda: sql.rewrite_where("SELECT * FROM orders", deny=["tenant_id <> 7"]))
show_rewrite("deny + existing", lambda: sql.rewrite_where("SELECT * FROM orders WHERE amount > 100", deny=["tenant_id <> 7"]))
show_rewrite("allow + deny", lambda: sql.rewrite_where("SELECT * FROM orders", allow=["region = 'EU'"], deny=["tenant_id <> 7"]))

# ---------------------------------------------------------------------------
section("the staged builder: one parse, many rewrites")

# rewrite_limit, rewrite_select and rewrite_where each parse their input, so
# calling the three of them parses the same SQL three times.  rewrite() parses
# once, collects every edit against that one tree, and splices them in one go.
text = "SELECT id, name, salary FROM emp"
sequential = sql.rewrite_where(
    sql.rewrite_select(sql.rewrite_limit(text, 100), allow=["id", "name"]),
    allow=["dept = 3"],
)
built = (
    sql.rewrite(text)
    .select()
    .allow("id", "name")
    .where()
    .allow("dept = 3")
    .limit(100)
    .set()
    .sql()
)
show("sequential", sequential)
show("builder", built)
show("identical", "yes" if built == sequential else "no")

# Stage order does not matter for the result: clauses are inserted in the order
# the grammar defines, not in the order the stages were called.
reordered = (
    sql.rewrite(text)
    .limit(100)
    .set()
    .where()
    .allow("dept = 3")
    .select()
    .allow("id", "name")
    .sql()
)
show("reordered stages", reordered)
show("same result", "yes" if reordered == built else "no")

# Re-entering a stage is refused instead of silently rewriting twice.
try:
    sql.rewrite("SELECT a, b FROM t").select().allow("a").select().allow("b").sql()
except sql.RewriteError as exc:
    show("double select", truncate(str(exc), 60))

# ---------------------------------------------------------------------------
section("errors")

# A rewrite that would remove every column is refused instead of producing
# "SELECT FROM emp".
try:
    sql.rewrite_select("SELECT a FROM emp", allow=["b"])
except sql.RewriteError as exc:
    print(f"rewrite_select -> RewriteError | {truncate(str(exc), 60)}")

# Both parse failures and rewrite failures derive from DorisError, so one except
# clause covers the whole library.
try:
    sql.rewrite_limit("SELECT FROM", 10)
except doris_parser.DorisError as exc:
    print(f"rewrite_limit  -> {type(exc).__name__:<13} | {truncate(str(exc), 60)}")
    print("                  (line/column/expected are fields of ParseError)")
    print(f"IsDorisError   -> true")
