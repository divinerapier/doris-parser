"""The query-block view and the staged rewrite builder."""

from __future__ import annotations

import pytest

from doris_parser import sql
from doris_parser.sql.query import Query


# --- query block: which clause does the statement own? ---------------------


@pytest.mark.parametrize(
    "text, kind, expected",
    [
        # the statement's own clause, the ordinary case
        ("select * from t where a = 1", "whereClause", "where a = 1"),
        # a subquery's clause is not the statement's
        ("select * from (select * from t where i = 1) x", "whereClause", None),
        ("select id from (select id from agg where id = 1) t", "whereClause", None),
        # ... but the outer one is, when both exist
        (
            "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2",
            "whereClause",
            "WHERE o = 2",
        ),
        # a window's ORDER BY belongs to the window, not to the statement
        ("select a, rank() over (order by b) from t", "sortClause", None),
        (
            "select a, row_number() over (partition by b order by c) as r from t",
            "sortClause",
            None,
        ),
        # the outer ORDER BY wins over the subquery's
        (
            "select * from (select score from T1 order by id) as t order by score",
            "sortClause",
            "order by score",
        ),
        # a subquery LIMIT is not the statement's
        ("SELECT * FROM (SELECT * FROM t LIMIT 5) x", "limitClause", None),
        (
            "select * from (select * from t limit 5) x limit 10",
            "limitClause",
            "limit 10",
        ),
        # set operations keep the outer clause
        (
            "select a from t union all select a from u order by a limit 5",
            "limitClause",
            "limit 5",
        ),
        # DML carries its clause directly, with no query wrapper
        ("update t set k1 = 1 where k2 = 2", "whereClause", "where k2 = 2"),
        ("delete from t where k = 1", "whereClause", "where k = 1"),
        # ... even when a subquery sits inside the condition
        (
            "update t a set a.k1 = 1 where a.k2 in (select k from u)",
            "whereClause",
            "where a.k2 in (select k from u)",
        ),
        # INSERT ... SELECT owns the select's clause
        (
            "INSERT INTO t SELECT a FROM u WHERE x = 1",
            "whereClause",
            "WHERE x = 1",
        ),
        # WITH: a CTE body's clause is not the statement's
        (
            "with c as (select k from u where k > 1) select x from t",
            "whereClause",
            None,
        ),
        # qualification clauses
        ("select a from t qualify row_number() over (order by a) > 1", "qualifyClause",
         "qualify row_number() over (order by a) > 1"),
        ("select a from t group by a having count(*) > 1", "havingClause",
         "having count(*) > 1"),
        ("select a from t group by a", "aggClause", "group by a"),
    ],
)
def test_query_owned_clause(text: str, kind: str, expected: str | None) -> None:
    assert Query(sql.parse_one(text).node).clause_text(kind) == expected


def test_query_agrees_with_statement_fields() -> None:
    """The two paths to a clause must never disagree."""
    text = "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2"
    statement = sql.parse_one(text)
    query = statement.query
    assert statement.where == query.where == "WHERE o = 2"
    assert statement.has_where is True


def test_query_subqueries_are_explicit() -> None:
    statement = sql.parse_one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x")
    assert statement.where is None
    nested = statement.query.subqueries()
    assert [query.where for query in nested] == ["WHERE i = 1"]


def test_query_subqueries_never_include_itself() -> None:
    for text in (
        "select * from t where a = 1",
        "update t set k = 1 where j = 2",
        "INSERT INTO t SELECT a FROM u WHERE x = 1",
    ):
        query = sql.parse_one(text).query
        assert query.where is not None
        assert all(sub.node is not query.node for sub in query.subqueries())


def test_query_exposes_structure_search() -> None:
    query = sql.parse_one("select a from t where x = 1").query
    assert query.find("whereClause") is not None
    assert len(query.find_all("columnReference")) >= 2


# --- the discrepancy the two implementations used to have ------------------


def test_statement_where_matches_what_rewrite_where_edits() -> None:
    """``Statement.where`` and ``rewrite_where`` must target the same clause."""
    text = "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2"
    rewritten = sql.rewrite_where(text, allow=["o > 0"])
    assert "o > 0" in rewritten
    assert "i = 1" in rewritten  # the inner predicate is untouched


def test_rewrite_limit_targets_the_outer_limit_only() -> None:
    text = "select * from (select * from t limit 5) x limit 10"
    assert sql.rewrite_limit(text, 100) == (
        "select * from (select * from t limit 5) x limit 100"
    )


# --- builder: composition equals sequential calls --------------------------


COMBINE_CASES = [
    "select a, b from t",
    "select * from t",
    "select * from t where c = 1",
    "select * from t order by a limit 5",
    "select a, b from t where c = 1 order by a",
    "select t.* from t where t.x > 0",
    "SELECT e.* FROM emp e",
    "select a from t where b in (select k from u)",
    "select a, b from t group by a having count(*) > 1",
    "select * from t1 join t2 on t1.a = t2.a",
    "select a, b from t limit 10 offset 5",
    "insert into t select * from u where u.x = 1",
    "update t set k = 1 where j = 2",
    "delete from t where k = 1",
    "select a from t qualify row_number() over (order by a) > 1",
    "select * from (select a from t where x = 1) s",
]


def _sequential(text: str) -> str:
    return sql.rewrite_where(
        sql.rewrite_select(sql.rewrite_limit(text, 100), allow=["a", "b"]),
        allow=["c = 1"],
    )


def _combined(text: str) -> str:
    return (
        sql.rewrite(text)
        .select()
        .allow("a", "b")
        .where()
        .allow("c = 1")
        .limit(100)
        .set()
        .sql()
    )


@pytest.mark.parametrize("text", COMBINE_CASES)
def test_builder_matches_sequential_rewrites(text: str) -> None:
    """One parse must produce exactly what three parses produce — including
    failing the same way when a stage does not apply (DML has no select list)."""
    try:
        expected: str | None = _sequential(text)
    except sql.RewriteError as error:
        expected = None
        with pytest.raises(sql.RewriteError) as raised:
            _combined(text)
        assert str(raised.value) == str(error)
        return
    assert _combined(text) == expected


def test_builder_inserts_clauses_in_grammar_order() -> None:
    """Three insertions at one offset must not produce "from t limit 100 where"."""
    got = sql.rewrite("select * from t").where().allow("a > 0").limit(100).set().sql()
    assert got == "select * from t where (a > 0) limit 100"
    # the reverse call order yields the same SQL
    assert sql.rewrite("select * from t").limit(100).set().where().allow("a > 0").sql() == got


# --- builder: single stages ------------------------------------------------


def test_builder_limit_set() -> None:
    assert sql.rewrite("select * from t").limit(100).set().sql() == "select * from t limit 100"
    assert (
        sql.rewrite("select * from t limit 5").limit(100).set().sql()
        == "select * from t limit 100"
    )


def test_builder_limit_offset() -> None:
    assert (
        sql.rewrite("select * from t").limit(10).set(offset=5).sql()
        == "select * from t limit 5, 10"
    )


def test_builder_limit_min() -> None:
    assert (
        sql.rewrite("select * from t limit 500").limit(100).min().sql()
        == "select * from t limit 100"
    )
    assert (
        sql.rewrite("select * from t limit 50").limit(100).min().sql()
        == "select * from t limit 50"
    )


def test_builder_select_allow_disjoins() -> None:
    assert sql.rewrite("select a, b, c from t").select().allow("a", "c").sql() == (
        "select a, c from t"
    )


def test_builder_select_deny() -> None:
    assert sql.rewrite("select a, b, c from t").select().deny("b").sql() == (
        "select a, c from t"
    )


def test_builder_select_expands_wildcard() -> None:
    assert sql.rewrite("select * from t").select().allow("a", "b").sql() == (
        "select a, b from t"
    )


def test_builder_where_allow() -> None:
    assert sql.rewrite("select a from t").where().allow("a > 0").sql() == (
        "select a from t where (a > 0)"
    )


def test_builder_where_deny() -> None:
    assert sql.rewrite("select a from t").where().deny("a > 0").sql() == (
        "select a from t where not (a > 0)"
    )


def test_builder_where_combines_with_existing() -> None:
    """The parenthesised form matches what ``rewrite_where`` already emits."""
    got = sql.rewrite("select a from t where b = 1").where().allow("c = 2").sql()
    assert got == sql.rewrite_where("select a from t where b = 1", allow=["c = 2"])
    assert got == "select a from t where (b = 1) and ((c = 2))"


def test_builder_preserves_unrelated_text() -> None:
    text = "select  a ,  b  from  t  -- keep me\nwhere  c = 1"
    got = sql.rewrite(text).select().allow("a").sql()
    assert got == "select  a  from  t  -- keep me\nwhere  c = 1"


# --- builder: guards -------------------------------------------------------


def test_builder_rejects_double_select_stage() -> None:
    """Entering a stage twice is an error only when it emits twice."""
    rewriter = sql.rewrite("select a, b from t").select().allow("a")
    with pytest.raises(sql.RewriteError, match="already been configured"):
        rewriter.select().allow("b")


def test_builder_rejects_double_where_stage() -> None:
    rewriter = sql.rewrite("select a from t").where().allow("a > 0")
    with pytest.raises(sql.RewriteError, match="already been configured"):
        rewriter.where().deny("b > 0")


def test_builder_allows_revisiting_a_stage_without_emitting() -> None:
    rewriter = sql.rewrite("select a from t")
    rewriter.select()
    rewriter.where()
    assert rewriter.sql() == "select a from t"


def test_builder_rejects_bad_limit() -> None:
    with pytest.raises(sql.RewriteError):
        sql.rewrite("select * from t").limit(-1).set()


def test_builder_rejects_unknown_mode() -> None:
    with pytest.raises(sql.RewriteError, match="unknown mode"):
        sql.rewrite("select * from t").limit(1)._apply(None, "nope")


def test_builder_surfaces_parse_errors() -> None:
    with pytest.raises(sql.DorisError):
        sql.rewrite("select 1 limit")


def test_builder_requires_a_single_statement() -> None:
    with pytest.raises(sql.RewriteError, match="exactly one statement"):
        sql.rewrite("select 1; select 2")


def test_builder_without_any_stage_is_identity() -> None:
    text = "select a  from  t"
    assert sql.rewrite(text).sql() == text


def test_readme_snippets() -> None:
    """The Python README examples, kept executable so they cannot rot."""
    statement = sql.parse_one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2")
    assert statement.where == "WHERE o = 2"
    assert len(statement.node.find_all("whereClause")) == 2
    assert len(statement.query.subqueries()) == 1
    assert statement.query.subqueries()[0].where == "WHERE i = 1"

    out = (
        sql.rewrite("select a, b, c from t")
        .select()
        .allow("a", "b")
        .where()
        .deny("region = 'x'")
        .limit(100)
        .set()
        .sql()
    )
    assert out == "select a, b from t where not (region = 'x') limit 100"


def test_readme_block_values() -> None:
    """Every value the README's Python block claims, checked."""
    src = "select a, b, secret from t where region = 'x'"
    hinted = "select /*+ SET_VAR(query_timeout=100) */ 1"

    assert sql.hint_value(hinted, "query_timeout") == "100"
    assert sql.set_hint_value(hinted, "query_timeout", "200") == (
        "select /*+ SET_VAR(query_timeout=200) */ 1"
    )
    assert sql.remove_hint(hinted, "query_timeout") == "select 1"
    assert sql.clear_hints(hinted) == "select 1"

    statement = sql.parse_one("select a.k from db.t a where a.v > 1 limit 10")
    assert statement.category == "SELECT"
    assert [(t.database, t.name, t.alias) for t in statement.tables] == [("db", "t", "a")]
    assert (statement.columns[0].name, statement.limit) == ("a.k", "limit 10")
    assert sql.format_sql("select a,b from t where x=1") == "select a, b\nfrom t\nwhere x = 1"
    assert sql.split_sql("select 1; insert into t values (2);") == [
        "select 1",
        "insert into t values (2)",
    ]

    assert sql.rewrite_limit(src, 100) == src + " limit 100"
    assert sql.rewrite_limit(src, 100, mode="min") == src + " limit 100"
    assert sql.rewrite_select(src, allow=["a", "b"]) == "select a, b from t where region = 'x'"
    assert sql.rewrite_select("select * from t", deny=["secret"]) == "select * except (secret) from t"
    assert sql.rewrite_where(src, deny=["country = 'x'"]) == (
        "select a, b, secret from t where (region = 'x') and (not (country = 'x'))"
    )
    assert (
        sql.rewrite(src)
        .select()
        .allow("a", "b")
        .where()
        .deny("country = 'x'")
        .limit(100)
        .set()
        .sql()
    ) == "select a, b from t where (region = 'x') and (not (country = 'x')) limit 100"


def test_cross_language_readme_snippets() -> None:
    """The Go and Rust README lines, checked against the Python reference."""
    from doris_parser import raw

    tree = raw.parse("1 + 2", "expressionWithEof")
    assert tree.rule == "expressionWithEof"
    assert raw.tokenize("select 1")  # non-empty

    statement = raw.parse("select 1", "query")
    assert statement.rule == "query"
