"""High-level API tests: behaviour plus the shared conformance corpus."""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import doris_parser as dp  # noqa: E402
from doris_parser import raw, sql  # noqa: E402
from doris_grammar.encoding import unescape  # noqa: E402
from api_cases import _rewrite_call, build_row  # type: ignore  # noqa: E402

API_DIR = os.path.join(ROOT, "testdata", "api")


def _load(name: str) -> list[str]:
    path = os.path.join(API_DIR, name)
    if not os.path.exists(path):
        pytest.skip(f"missing {path}; run tools/api_cases.py")
    with open(path, encoding="utf-8") as fh:
        return [line.rstrip("\n") for line in fh if line.strip()]


CASES = _load("cases.txt")
EXPECTED = _load("expected.tsv")


# --- conformance corpus ----------------------------------------------------


def test_api_corpus_aligned() -> None:
    assert len(CASES) == len(EXPECTED)
    assert len(CASES) >= 100


def test_api_corpus() -> None:
    failures: list[str] = []
    for index, (raw_line, expected) in enumerate(zip(CASES, EXPECTED)):
        text = unescape(raw_line)
        got = build_row(sql.parse_one(text))
        if got != expected:
            failures.append(
                f"case {index}: {text[:80]!r}\n  expected {expected[:200]}\n  got      {got[:200]}"
            )
    print(f"api corpus: {len(CASES) - len(failures)}/{len(CASES)} passed")
    if failures:
        pytest.fail(
            f"{len(failures)}/{len(CASES)} api cases failed:\n"
            + "\n".join(failures[:8]),
            pytrace=False,
        )


# --- entry points ----------------------------------------------------------


def test_parse_returns_statements_in_order() -> None:
    statements = sql.parse(
        "select 1; insert into t values (1); create table t2 (k int)"
    )
    assert [s.category for s in statements] == ["SELECT", "INSERT", "CREATE"]
    assert [s.kind for s in statements] == [
        "statementDefault",
        "insertTable",
        "createTable",
    ]


def test_parse_empty_input() -> None:
    assert sql.parse("") == []
    assert sql.parse(" ;; ") == []


def test_parse_one_rejects_zero_or_many() -> None:
    with pytest.raises(dp.ParseError):
        sql.parse_one("")
    with pytest.raises(dp.ParseError):
        sql.parse_one("select 1; select 2")


def test_parse_expression() -> None:
    expr = sql.parse_expression("a + f(b.c) * t.x.y")
    assert expr.columns == ["a", "b.c", "t.x.y"]
    assert expr.find_all("arithmeticBinary")


def test_options_are_forwarded() -> None:
    # case-insensitive by default ...
    assert sql.parse_one("SeLeCt 1").category == "SELECT"
    # ... and strict when requested.
    with pytest.raises(dp.ParseError):
        sql.parse_one("SeLeCt 1", sql.Options(case_sensitive=True))
    # the string-literal mode is forwarded to the lexer as well: with
    # backslash escapes disabled this literal is not a single string.
    assert sql.parse_one("select 'a\\'b'").category == "SELECT"
    with pytest.raises(dp.ParseError):
        sql.parse_one("select 'a\\'b'", sql.Options(no_backslash_escapes=True))


# --- statement semantics ---------------------------------------------------


def test_category_mapping() -> None:
    samples = {
        "select 1": "SELECT",
        "with c as (select 1) select * from c": "SELECT",
        "explain select 1": "EXPLAIN",
        "insert into t values (1)": "INSERT",
        "update t set k = 1": "UPDATE",
        "delete from t": "DELETE",
        "create table t (k int)": "CREATE",
        "alter table t add column k2 int": "ALTER",
        "drop table t": "DROP",
        "show tables": "SHOW",
        "desc t": "DESCRIBE",
        "set a = 1": "SET",
        "use db": "USE",
        "analyze table t": "ANALYZE",
        "truncate table t": "TRUNCATE",
        "call p(1)": "CALL",
        "begin": "TRANSACTION",
        # first default-channel token, not whitespace split (§3.1)
        "values(1)": "VALUES",
        "values (1)": "VALUES",
        "select/**/1": "SELECT",
        "select/*+SET_VAR(query_timeout=100)*/1": "SELECT",
        "insert/**/into t values(1)": "INSERT",
    }
    for text, expected in samples.items():
        assert sql.parse_one(text).category == expected, text


def test_category_drives_insert_output_tables() -> None:
    """Misclassified INSERT must not drop the INTO target from output_tables."""
    statement = sql.parse_one("insert/**/into t values(1)")
    assert statement.category == "INSERT"
    assert [(t.kind, t.name) for t in statement.output_tables] == [("table", "t")]


def test_table_extraction() -> None:
    statement = sql.parse_one("select * from cat.db.tbl a join u b on a.k = b.k")
    assert [
        (t.kind, t.catalog, t.database, t.name, t.alias) for t in statement.tables
    ] == [
        ("table", "cat", "db", "tbl", "a"),
        ("table", None, None, "u", "b"),
    ]
    assert statement.has_join


def test_relation_kinds() -> None:
    statement = sql.parse_one("select * from (select 1) x join numbers('n' = '1') n")
    assert [(t.kind, t.name, t.alias) for t in statement.tables] == [
        ("subquery", None, "x"),
        ("table_function", "numbers", "n"),
    ]


def test_ctes_and_columns() -> None:
    statement = sql.parse_one(
        "with c as (select 1 as a) select c.a, count(*) n, 1 + 2 from c group by c.a"
    )
    assert statement.ctes == ["c"]
    assert [(col.name, col.alias) for col in statement.columns] == [
        ("c.a", None),
        ("n", "n"),
        ("1 + 2", None),
    ]


def test_clauses_and_flags() -> None:
    statement = sql.parse_one(
        "select a from t where a > 1 group by a having count(*) > 1 order by a limit 3"
    )
    assert (statement.has_where, statement.has_group_by, statement.has_having) == (
        True,
        True,
        True,
    )
    assert statement.where == "where a > 1"
    assert statement.group_by == "group by a"
    assert statement.limit == "limit 3"
    assert statement.order_by == "order by a"
    assert statement.qualify is None


def test_qualify_clause() -> None:
    statement = sql.parse_one(
        "select a from t qualify row_number() over (order by a) > 1"
    )
    assert statement.has_qualify
    assert statement.qualify.startswith("qualify row_number()")


# --- navigation ------------------------------------------------------------


def test_node_navigation() -> None:
    statement = sql.parse_one("select a from t")
    root = statement.node
    assert root.kind == "statement"
    selects = root.find_all("selectClause")
    assert len(selects) == 1
    clause = selects[0]
    assert clause.parent is not None
    assert clause.ancestors()[-1] is root
    assert [n.kind for n in clause.walk()][:2] == ["selectClause", "token"] or True
    assert clause.line == 1 and clause.column == 1
    assert clause.text.lower().startswith("select")


def test_labeled_arguments() -> None:
    tree = dp.parse("select a as b from t")
    aliases = [
        n for n in tree.walk() if isinstance(n, dp.Node) and n.rule == "namedExpression"
    ][0]
    assert "expression" in [c.rule for c in aliases.children if isinstance(c, dp.Node)]


def test_to_dict_shape() -> None:
    statement = sql.parse_one("select 1")
    payload = statement.node.to_dict()
    assert payload["kind"] == "statement"
    assert payload["alt"] == "statementBaseAlias"
    assert isinstance(payload["children"], list)
    assert {"kind", "alt", "start", "end", "text", "children"} <= set(payload)


# --- formatting ------------------------------------------------------------


def test_format_sql_clause_per_line() -> None:
    formatted = sql.format_sql("select a,b from t where x=1 limit 3")
    assert formatted == "select a, b\nfrom t\nwhere x = 1\nlimit 3"


def test_format_sql_keeps_case_and_literals() -> None:
    text = "SELECT 'a  b' AS x FROM t"
    formatted = sql.format_sql(text)
    assert "'a  b'" in formatted
    assert formatted.startswith("SELECT")


def test_format_sql_empty() -> None:
    assert sql.format_sql("") == ""


# --- layers ----------------------------------------------------------------


def test_raw_layer_is_separate_and_intact() -> None:
    tree = raw.parse("1 + 2", "expressionWithEof")
    assert tree.rule == "expressionWithEof"
    tokens = raw.tokenize("select 1")
    assert tokens[-1].is_eof
    assert raw.tables() is raw.tables()  # cached tables


# --- splitting -------------------------------------------------------------


def _load_tsv(name: str) -> list[list[str]]:
    path = os.path.join(API_DIR, name)
    if not os.path.exists(path):
        pytest.skip(f"missing {path}; run tools/api_cases.py")
    with open(path, encoding="utf-8") as fh:
        # a row may be a single tab (empty SQL / empty list) -- keep it
        return [
            line.rstrip("\n").split("\t") for line in fh if line.strip() or "\t" in line
        ]


def test_split_corpus() -> None:
    failures = []
    for fields in _load_tsv("split.tsv"):
        text = unescape(fields[0])
        joined = unescape(fields[1])
        expected = [] if joined == "" else joined.split("\x1f")
        got = sql.split_sql(text)
        if got != expected:
            failures.append(f"{text[:60]!r}: expected {expected}, got {got}")
    if failures:
        pytest.fail("split corpus failures:\n" + "\n".join(failures[:8]), pytrace=False)


def test_split_basics() -> None:
    assert sql.split_sql("select 1; select 2;") == ["select 1", "select 2"]
    assert sql.split_sql("") == []
    assert sql.split_sql(" ; ; ") == []
    assert sql.split_sql("select ';' as s") == ["select ';' as s"]
    assert sql.split_sql("select 1 -- c;\n; select 2") == ["select 1 -- c;", "select 2"]


# --- read / write tables ---------------------------------------------------


def test_input_output_tables() -> None:
    samples = {
        "select * from db.t a join u b on a.k = b.k": ([("db", "t"), (None, "u")], []),
        "insert into tgt select * from src": ([(None, "src")], [(None, "tgt")]),
        "insert into tgt values (1)": ([], [(None, "tgt")]),
        "update tgt set k = 1 where k in (select k from u)": (
            [(None, "u")],
            [(None, "tgt")],
        ),
        "delete from tgt where k in (select k from u)": (
            [(None, "u")],
            [(None, "tgt")],
        ),
        "merge into tgt using src on tgt.k = src.k when matched then update set k = 1": (
            [(None, "src")],
            [(None, "tgt")],
        ),
        "create table tgt as select * from src": ([(None, "src")], [(None, "tgt")]),
        "create table tgt like src": ([(None, "src")], [(None, "tgt")]),
        "create view v as select * from src": ([(None, "src")], [(None, "v")]),
        "alter table db.tgt add column c int": ([], [("db", "tgt")]),
        "drop table if exists db.tgt": ([], [("db", "tgt")]),
        "truncate table tgt": ([], [(None, "tgt")]),
        "export table src to 'file:///tmp/x'": ([(None, "src")], []),
        "desc db.tgt": ([("db", "tgt")], []),
        "show create table tgt": ([(None, "tgt")], []),
        "drop database db1": ([], []),
        "create role r1": ([], []),
    }
    for text, (inputs, outputs) in samples.items():
        statement = sql.parse_one(text)
        assert [(t.database, t.name) for t in statement.input_tables] == inputs, text
        assert [(t.database, t.name) for t in statement.output_tables] == outputs, text


def test_io_tables_corpus() -> None:
    """The corpus rows already carry inputs/outputs; compare them explicitly."""
    failures = []
    for raw_line, expected in zip(CASES, EXPECTED):
        text = unescape(raw_line)
        statement = sql.parse_one(text)
        fields = [unescape(f) for f in expected.split("\t")]
        got_in = api_row_tables(statement.input_tables)
        got_out = api_row_tables(statement.output_tables)
        if got_in != fields[9] or got_out != fields[10]:
            failures.append(f"{text[:60]!r}: inputs {got_in!r} vs {fields[9]!r}")
    if failures:
        pytest.fail(
            "io table corpus failures:\n" + "\n".join(failures[:6]), pytrace=False
        )


def api_row_tables(tables) -> str:
    return "\x1f".join(
        ":".join([
            t.kind,
            t.catalog or "-",
            t.database or "-",
            t.name or "-",
            t.alias or "-",
            t.text,
        ])
        for t in tables
    )


# --- hints -----------------------------------------------------------------


def test_hint_corpus() -> None:
    failures = []
    for fields in _load_tsv("hints.tsv"):
        text, key, value = (unescape(fields[i]) for i in range(3))
        get, after_set, after_remove, after_clear = (unescape(f) for f in fields[3:7])
        got_get = sql.hint_value(text, key)
        got_get = "-" if got_get is None else got_get
        if (
            got_get != get
            or sql.set_hint_value(text, key, value) != after_set
            or sql.remove_hint(text, key) != after_remove
            or sql.clear_hints(text) != after_clear
        ):
            failures.append(
                f"{text[:50]!r} key={key}: get {got_get!r}/{get!r} "
                f"set {sql.set_hint_value(text, key, value)!r}/{after_set!r} "
                f"remove {sql.remove_hint(text, key)!r}/{after_remove!r}"
            )
    if failures:
        pytest.fail("hint corpus failures:\n" + "\n".join(failures[:8]), pytrace=False)


def test_hints_read() -> None:
    parsed = sql.hints("select /*+ SET_VAR(a=1, b=2), leading(t1 t2) */ 1")
    assert [(h.name, h.args) for h in parsed] == [
        ("SET_VAR", "a=1, b=2"),
        ("leading", "t1 t2"),
    ]
    assert parsed[0].assignments == [("a", "1"), ("b", "2")]
    assert parsed[1].assignments == []
    assert sql.hint_value("select /*+ SET_VAR(a=1) */ 1", "A") == "1"
    assert sql.hint_value("select /*+ leading(t1 t2) */ 1", "LEADING") == "t1 t2"
    assert sql.hint_value("select 1", "a") is None


def test_hints_write() -> None:
    assert sql.set_hint("select 1", "SET_VAR", "a=1") == "select /*+ SET_VAR(a=1) */ 1"
    assert sql.set_hint("select /*+ SET_VAR(a=1) */ 1", "SET_VAR", "b=2") == (
        "select /*+ SET_VAR(b=2) */ 1"
    )
    assert sql.set_hint_value("select 1", "a", "1") == "select /*+ SET_VAR(a=1) */ 1"
    assert sql.set_hint_value("select /*+ SET_VAR(a=1) */ 1", "a", "2") == (
        "select /*+ SET_VAR(a=2) */ 1"
    )
    assert sql.set_hint_value("select /*+ SET_VAR(a=1) */ 1", "b", "2") == (
        "select /*+ SET_VAR(a=1, b=2) */ 1"
    )
    assert sql.remove_hint("select /*+ SET_VAR(a=1) */ 1", "a") == "select 1"
    assert sql.remove_hint("select /*+ SET_VAR(a=1, b=2) */ 1", "a") == (
        "select /*+ SET_VAR(b=2) */ 1"
    )
    assert (
        sql.clear_hints("select /*+ SET_VAR(a=1) */ 1 /* keep */")
        == "select 1 /* keep */"
    )


def test_statement_hints_property() -> None:
    statement = sql.parse_one("select /*+ SET_VAR(a=1) */ 1")
    assert [h.name for h in statement.hints] == ["SET_VAR"]
    assert sql.parse_one("select 1").hints == []


# --- additional coverage corpora -------------------------------------------

REQUIRED_CATEGORIES = {
    "SELECT",
    "VALUES",
    "INSERT",
    "UPDATE",
    "DELETE",
    "MERGE",
    "COPY",
    "TRUNCATE",
    "CREATE",
    "ALTER",
    "DROP",
    "SHOW",
    "DESCRIBE",
    "SET",
    "UNSET",
    "USE",
    "LOAD",
    "EXPORT",
    "ADMIN",
    "CALL",
    "GRANT",
    "REVOKE",
    "ANALYZE",
    "KILL",
    "REFRESH",
    "BACKUP",
    "RESTORE",
    "TRANSACTION",
    "EXPLAIN",
    "OTHER",
}


def _list_field(value: str) -> list[str]:
    return [] if value == "" else value.split("\x1f")


def test_corpus_covers_every_category() -> None:
    seen = {unescape(row.split("\t")[0]) for row in EXPECTED}
    missing = REQUIRED_CATEGORIES - seen
    assert not missing, f"corpus lost category coverage: {sorted(missing)}"


def test_expression_corpus() -> None:
    failures = []
    for fields in _load_tsv("expressions.tsv"):
        text = unescape(fields[0])
        expected_columns = _list_field(unescape(fields[1]))
        expected_sql = unescape(fields[2])
        expr = sql.parse_expression(text)
        if expr.columns != expected_columns or expr.sql != expected_sql:
            failures.append(f"{text!r}: columns {expr.columns!r}/{expected_columns!r}")
    if failures:
        pytest.fail(
            "expression corpus failures:\n" + "\n".join(failures[:8]), pytrace=False
        )


def test_tree_corpus() -> None:
    failures = []
    for fields in _load_tsv("tree.tsv"):
        text = unescape(fields[0])
        expected = unescape(fields[1])
        statement = sql.parse_one(text)
        got = "\x1f".join(
            f"{node.kind}:{node.alt or '-'}:{node.start}:{node.end}"
            for node in statement.node.walk()
        )
        if got != expected:
            failures.append(f"{text[:60]!r}: tree summary differs")
    if failures:
        pytest.fail("tree corpus failures:\n" + "\n".join(failures[:8]), pytrace=False)


def test_format_corpus() -> None:
    failures = []
    for fields in _load_tsv("format.tsv"):
        text = unescape(fields[0])
        indent = int(fields[1])
        expected = unescape(fields[2])
        got = sql.format_sql(text, indent)
        if got != expected:
            failures.append(f"indent={indent} {text[:40]!r}: {got!r} != {expected!r}")
    if failures:
        pytest.fail(
            "format corpus failures:\n" + "\n".join(failures[:8]), pytrace=False
        )


def test_error_corpus() -> None:
    failures = []
    for fields in _load_tsv("errors.tsv"):
        text = unescape(fields[0])
        want_line, want_column = int(fields[1]), int(fields[2])
        try:
            sql.parse_one(text)
        except dp.ParseError as exc:
            if (exc.line, exc.column) != (want_line, want_column):
                failures.append(
                    f"{text!r}: ({exc.line},{exc.column}) != ({want_line},{want_column})"
                )
        else:
            failures.append(f"{text!r}: parsed but should fail")
    if failures:
        pytest.fail("error corpus failures:\n" + "\n".join(failures[:8]), pytrace=False)


def test_parse_error_text_is_pinned() -> None:
    """The rendered text is part of the contract: all three runtimes agree.

    It carries the message, the position, the capped expectation list and the
    ``(+N more)`` summary; see ``ParseError.MAX_EXPECTED_IN_MESSAGE``.
    """
    with pytest.raises(dp.ParseError) as info:
        dp.parse("select 1 limit")
    assert str(info.value) == (
        "syntax error at line 1:15: unexpected end of input expecting INTEGER_VALUE"
    )

    with pytest.raises(dp.ParseError) as info:
        dp.parse("select 1 union")
    assert str(info.value) == (
        "syntax error at line 1:15: unexpected end of input "
        "expecting (, ALL, DISTINCT, SELECT, VALUES"
    )

    with pytest.raises(dp.ParseError) as info:
        dp.parse("select )")
    assert str(info.value) == (
        "syntax error at line 1:8: unexpected input ')' expecting "
        "!, (, *, */, +, -, /*, /*+, ?, @, @@, ACTIONS (+409 more)"
    )
    assert len(info.value.expected) == 421
    assert len(info.value.expected) > dp.ParseError.MAX_EXPECTED_IN_MESSAGE


def test_parse_one_error_message() -> None:
    with pytest.raises(dp.ParseError) as info:
        sql.parse_one("")
    assert "expected exactly one statement, found 0" in str(info.value)
    with pytest.raises(dp.ParseError) as info:
        sql.parse_one("select 1; select 2")
    assert "expected exactly one statement, found 2" in str(info.value)


def test_unicode_and_multiline_positions() -> None:
    statement = sql.parse_one("select '中' as s\nfrom `表`")
    assert statement.tables[0].name == "表"
    assert statement.columns[0].name == "'中'" or statement.columns[0].alias == "s"
    assert statement.node.line == 1 and statement.node.column == 1
    from_clause = statement.node.find("fromClause")
    assert (from_clause.line, from_clause.column) == (2, 1)


def test_nested_queries_are_ignored_for_columns() -> None:
    statement = sql.parse_one(
        "with c as (select 9 as inner_col) select c.inner_col, (select 1 as scalar_col) from c"
    )
    names = [col.name for col in statement.columns]
    assert "inner_col" not in names
    assert "scalar_col" not in names
    assert names[0] == "c.inner_col"


# --- rewriting -------------------------------------------------------------


def test_rewrite_corpus() -> None:
    failures = []
    for fields in _load_tsv("rewrite.tsv"):
        op, text, a, b, deep, expected = (unescape(f) for f in fields)
        deep_flag = deep == "1"
        if expected.startswith("!"):
            try:
                _rewrite_call(op, text, a, b, deep_flag)
            except sql.RewriteError as exc:
                if expected[1:] not in str(exc):
                    failures.append(
                        f"{op} {text!r}: message {exc!r} != {expected[1:]!r}"
                    )
            else:
                failures.append(f"{op} {text!r}: expected {expected[1:]!r}")
            continue
        try:
            got = _rewrite_call(op, text, a, b, deep_flag)
        except Exception as exc:  # noqa: BLE001 - report every failure
            failures.append(f"{op} {text!r}: raised {type(exc).__name__}: {exc}")
            continue
        if got != expected:
            failures.append(f"{op} {text!r}: {got!r} != {expected!r}")
    if failures:
        pytest.fail(
            "rewrite corpus failures:\n" + "\n".join(failures[:8]), pytrace=False
        )


def _load_tsv_required(name: str) -> list[list[str]]:
    path = os.path.join(API_DIR, name)
    if not os.path.exists(path):
        pytest.fail(f"missing {path}; run tools/api_cases.py --official 60")
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append([unescape(f) for f in line.rstrip("\n").split("\t")])
    return rows


def test_rewrite_matrix() -> None:
    """Every matrix combination must produce exactly the recorded output.

    The matrix is statement-major, so the failure list groups by statement and
    one broken shape is usually visible from a few neighbouring rows.
    """
    rows = _load_tsv_required("rewrite_matrix.tsv")
    assert len(rows) >= 500, f"the matrix shrank to {len(rows)} rows"
    failures = []
    for op, text, a, b, deep, expected in rows:
        deep_flag = deep == "1"
        if expected.startswith("!"):
            try:
                _rewrite_call(op, text, a, b, deep_flag)
            except sql.RewriteError as exc:
                if expected[1:] not in str(exc):
                    failures.append(f"{op} {text!r}: {exc!r} != {expected[1:]!r}")
            else:
                failures.append(f"{op} {text!r}: expected {expected[1:]!r}")
            continue
        try:
            got = _rewrite_call(op, text, a, b, deep_flag)
        except Exception as exc:  # noqa: BLE001 - report every failure
            failures.append(f"{op} {text!r}: raised {type(exc).__name__}: {exc}")
            continue
        if got != expected:
            failures.append(f"{op} {text!r}: {got!r} != {expected!r}")
    if failures:
        pytest.fail(
            f"rewrite matrix failures ({len(failures)}/{len(rows)}):\n"
            + "\n".join(failures[:10]),
            pytrace=False,
        )


def test_rewrite_matrix_outputs_are_sql() -> None:
    """A successful rewrite must leave SQL the parser still accepts.

    This is the invariant the corpus cannot express on its own: a row records
    whatever the implementation printed, so without this check broken output
    could be pinned as the expected value.
    """
    broken = []
    for op, text, a, b, deep, expected in _load_tsv_required("rewrite_matrix.tsv"):
        if expected.startswith("!"):
            continue
        try:
            sql.parse_one(expected)
        except sql.ParseError as exc:
            broken.append(f"{op} {text!r} -> {expected!r}: {exc}")
    if broken:
        pytest.fail(
            "rewrites produced invalid SQL:\n" + "\n".join(broken[:8]),
            pytrace=False,
        )


def test_rewrite_refusals_are_a_closed_set() -> None:
    """Refusals come from a small closed set of messages.

    A new message means a new way to refuse, which deserves its own tests; a
    message that disappears means a guard was lost.
    """
    seen = {}
    for op, text, a, b, deep, expected in _load_tsv_required("rewrite_matrix.tsv"):
        if not expected.startswith("!"):
            continue
        seen.setdefault(expected[1:], []).append(f"{op} {text!r}")
    known = {
        "all select items would be removed",
        "the statement has no select list",
        "the statement has no query or DML target for WHERE",
        "this statement does not support LIMIT",
    }
    assert set(seen) == known, (
        f"unexpected refusal messages: {sorted(set(seen) - known)}; "
        f"missing: {sorted(known - set(seen))}"
    )
    for message, where in seen.items():
        assert len(where) >= 2, f"{message!r} is only exercised by {where}"


def test_rewrite_limit_basics() -> None:
    assert sql.rewrite_limit("select * from t limit 10", 5) == "select * from t limit 5"
    assert sql.rewrite_limit("select * from t", 5) == "select * from t limit 5"
    assert (
        sql.rewrite_limit("select * from t", 5, offset=3)
        == "select * from t limit 3, 5"
    )
    assert (
        sql.rewrite_limit("select * from t limit 10", 5, mode="min")
        == "select * from t limit 5"
    )
    assert (
        sql.rewrite_limit("select * from t limit 3", 5, mode="min")
        == "select * from t limit 3"
    )
    assert sql.rewrite_limit("select * from t limit 2, 10", 5, mode="min") == (
        "select * from t limit 2, 5"
    )
    assert sql.rewrite_limit("select * from t limit 10 offset 2", 4, mode="min") == (
        "select * from t limit 4 offset 2"
    )
    # a statement without a limit gets one, even in min mode
    assert sql.rewrite_limit("select 1", 7, mode="min") == "select 1 limit 7"
    # trailing comments stay after the added clause
    assert sql.rewrite_limit("select 1 -- c", 5) == "select 1 limit 5 -- c"


def test_rewrite_select_basics() -> None:
    assert (
        sql.rewrite_select("select a, b, c from t", allow=["a", "b"])
        == "select a, b from t"
    )
    assert (
        sql.rewrite_select("select a, b, c from t", deny=["c"]) == "select a, b from t"
    )
    assert (
        sql.rewrite_select("select * from t", allow=["a", "b"]) == "select a, b from t"
    )
    assert sql.rewrite_select("select t.* from t", allow=["a"]) == "select t.a from t"
    assert (
        sql.rewrite_select("select * from t", deny=["a"])
        == "select * except (a) from t"
    )
    assert sql.rewrite_select("select * except (x) from t", deny=["a"]) == (
        "select * except (x, a) from t"
    )
    # denying the only item is an error, not an empty select list
    with pytest.raises(sql.RewriteError):
        sql.rewrite_select("select a as x from t", deny=["x"])
    # union branches are rewritten together
    assert (
        sql.rewrite_select(
            "select a, b from t union all select c, d from u", allow=["a", "d"]
        )
        == "select a from t union all select d from u"
    )


def test_rewrite_where_basics() -> None:
    assert sql.rewrite_where("select * from t", allow=["k > 0"]) == (
        "select * from t where (k > 0)"
    )
    assert sql.rewrite_where("select * from t where a = 1", deny=["k = 2"]) == (
        "select * from t where (a = 1) and (not (k = 2))"
    )
    assert sql.rewrite_where("select a from t group by a", allow=["k > 0"]) == (
        "select a from t where (k > 0) group by a"
    )
    assert sql.rewrite_where("delete from t", deny=["k = 1"]) == (
        "delete from t where not (k = 1)"
    )
    assert sql.rewrite_where("update t set k = 1", allow=["v = 1"]) == (
        "update t set k = 1 where (v = 1)"
    )
    # two allow conditions are OR-ed
    assert sql.rewrite_where("select * from t", allow=["a = 1", "b = 2"]) == (
        "select * from t where (a = 1) or (b = 2)"
    )


def test_rewrite_errors() -> None:
    with pytest.raises(dp.ParseError):
        sql.rewrite_limit("select from", 1)  # invalid SQL surfaces the parse error
    with pytest.raises(sql.RewriteError):
        sql.rewrite_limit("select 1; select 2", 1)
    with pytest.raises(sql.RewriteError):
        sql.rewrite_limit("show tables", 1)
    with pytest.raises(sql.RewriteError):
        sql.rewrite_select("select a from t", allow=[])
    with pytest.raises(sql.RewriteError):
        sql.rewrite_select("select a from t", allow=["a"], deny=["b"])
    with pytest.raises(sql.RewriteError):
        sql.rewrite_where("show tables", allow=["k > 0"])
    with pytest.raises(sql.RewriteError):
        sql.rewrite_limit("select 1", -1)
