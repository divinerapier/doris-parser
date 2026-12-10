//! The query view and the staged rewrite builder.
//!
//! These are the semantic tests: which clause a statement owns, and whether
//! composing stages equals calling the one-shot functions in sequence.

use doris_parser::sql::{self, Node, Options, RewriteError};

fn opts() -> Options {
    Options::default()
}

fn one(text: &str) -> sql::Statement {
    sql::parse_one(text, &opts()).unwrap_or_else(|error| panic!("{text}: {error}"))
}

// --- the query block: which clause does the statement own? ----------------

#[test]
fn query_owns_its_own_clause() {
    let cases: &[(&str, &str, Option<&str>)] = &[
        // the statement's own clause, the ordinary case
        (
            "select * from t where a = 1",
            "whereClause",
            Some("where a = 1"),
        ),
        // a subquery's clause is not the statement's
        (
            "select * from (select * from t where i = 1) x",
            "whereClause",
            None,
        ),
        (
            "select id from (select id from agg where id = 1) t",
            "whereClause",
            None,
        ),
        // ... but the outer one is, when both exist
        (
            "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2",
            "whereClause",
            Some("WHERE o = 2"),
        ),
        // a window's ORDER BY belongs to the window, not to the statement
        (
            "select a, rank() over (order by b) from t",
            "sortClause",
            None,
        ),
        (
            "select a, row_number() over (partition by b order by c) as r from t",
            "sortClause",
            None,
        ),
        // the outer ORDER BY wins over the subquery's
        (
            "select * from (select score from T1 order by id) as t order by score",
            "sortClause",
            Some("order by score"),
        ),
        // a subquery LIMIT is not the statement's
        (
            "SELECT * FROM (SELECT * FROM t LIMIT 5) x",
            "limitClause",
            None,
        ),
        (
            "select * from (select * from t limit 5) x limit 10",
            "limitClause",
            Some("limit 10"),
        ),
        // set operations keep the outer clause
        (
            "select a from t union all select a from u order by a limit 5",
            "limitClause",
            Some("limit 5"),
        ),
        // DML carries its clause directly, with no query wrapper
        (
            "update t set k1 = 1 where k2 = 2",
            "whereClause",
            Some("where k2 = 2"),
        ),
        (
            "delete from t where k = 1",
            "whereClause",
            Some("where k = 1"),
        ),
        // ... even when a subquery sits inside the condition
        (
            "update t a set a.k1 = 1 where a.k2 in (select k from u)",
            "whereClause",
            Some("where a.k2 in (select k from u)"),
        ),
        // INSERT ... SELECT owns the select's clause
        (
            "INSERT INTO t SELECT a FROM u WHERE x = 1",
            "whereClause",
            Some("WHERE x = 1"),
        ),
        // WITH: a CTE body's clause is not the statement's
        (
            "with c as (select k from u where k > 1) select x from t",
            "whereClause",
            None,
        ),
        // qualification clauses
        (
            "select a from t qualify row_number() over (order by a) > 1",
            "qualifyClause",
            Some("qualify row_number() over (order by a) > 1"),
        ),
        (
            "select a from t group by a having count(*) > 1",
            "havingClause",
            Some("having count(*) > 1"),
        ),
        (
            "select a from t group by a",
            "aggClause",
            Some("group by a"),
        ),
    ];
    for (text, kind, want) in cases {
        let statement = one(text);
        let got = statement.query.clause_text(kind);
        assert_eq!(got.as_deref(), *want, "{text} {kind}");
    }
}

#[test]
fn query_agrees_with_statement_fields() {
    // The two paths to a clause must never disagree.
    let statement = one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2");
    assert_eq!(statement.where_.as_deref(), Some("WHERE o = 2"));
    assert_eq!(statement.query.where_(), statement.where_);
    assert!(statement.has_where);
}

#[test]
fn query_subqueries_are_explicit() {
    let statement = one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x");
    assert!(statement.where_.is_none(), "statement claims a WHERE");
    let subqueries = statement.query.subqueries();
    assert_eq!(subqueries.len(), 1);
    assert_eq!(subqueries[0].where_().as_deref(), Some("WHERE i = 1"));
}

#[test]
fn query_subqueries_exclude_itself() {
    for text in [
        "select * from t where a = 1",
        "update t set k = 1 where j = 2",
        "INSERT INTO t SELECT a FROM u WHERE x = 1",
    ] {
        let statement = one(text);
        assert!(statement.query.where_().is_some(), "{text}: no WHERE");
        for sub in statement.query.subqueries() {
            assert_ne!(
                sub.node, statement.query.node,
                "{text}: subqueries include the query itself"
            );
        }
    }
}

#[test]
fn statement_where_matches_what_rewrite_where_edits() {
    let rewritten = sql::rewrite_where(
        "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2",
        Some(&["o > 0"]),
        None,
        false,
        &opts(),
    )
    .unwrap();
    assert!(
        rewritten.contains("o > 0"),
        "outer predicate not rewritten: {rewritten}"
    );
    assert!(
        rewritten.contains("i = 1"),
        "inner predicate was touched: {rewritten}"
    );
}

#[test]
fn rewrite_limit_targets_the_outer_limit_only() {
    let got = sql::rewrite_limit(
        "select * from (select * from t limit 5) x limit 10",
        100,
        None,
        "set",
        false,
        &opts(),
    )
    .unwrap();
    assert_eq!(got, "select * from (select * from t limit 5) x limit 100");
}

// --- the builder: composition equals sequential calls ---------------------

const COMBINE_CASES: &[&str] = &[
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
];

#[test]
fn builder_matches_sequential_rewrites() {
    for text in COMBINE_CASES {
        // three parses
        let sequential = sql::rewrite_limit(text, 100, None, "set", false, &opts())
            .and_then(|out| sql::rewrite_select(&out, Some(&["a", "b"]), None, false, &opts()));
        let sequential = sequential
            .and_then(|out| sql::rewrite_where(&out, Some(&["c = 1"]), None, false, &opts()));

        // one parse
        let combined = sql::rewrite(text, &opts())
            .select()
            .allow(&["a", "b"])
            .where_()
            .allow(&["c = 1"])
            .limit(100)
            .set(None)
            .sql();

        match (sequential, combined) {
            (Ok(want), Ok(got)) => assert_eq!(got, want, "{text}"),
            (Err(seq), Err(comb)) => assert_eq!(comb.to_string(), seq.to_string(), "{text}"),
            (Ok(want), Err(error)) => {
                panic!("{text}: builder failed ({error}), sequential gave {want}")
            }
            (Err(error), Ok(got)) => {
                panic!("{text}: builder gave {got}, sequential failed ({error})")
            }
        }
    }
}

#[test]
fn builder_inserts_clauses_in_grammar_order() {
    // Three insertions at one offset must not produce "from t limit 100 where".
    let want = "select * from t where (a > 0) limit 100";
    let got = sql::rewrite("select * from t", &opts())
        .where_()
        .allow(&["a > 0"])
        .limit(100)
        .set(None)
        .sql()
        .unwrap();
    assert_eq!(got, want);

    // the reverse call order yields the same SQL
    let reversed = sql::rewrite("select * from t", &opts())
        .limit(100)
        .set(None)
        .where_()
        .allow(&["a > 0"])
        .sql()
        .unwrap();
    assert_eq!(reversed, want);
}

// --- the builder: single stages -------------------------------------------

#[test]
fn builder_limit_stages() {
    let cases: &[(&str, i64, Option<i64>, &str, &str)] = &[
        (
            "select * from t",
            100,
            None,
            "set",
            "select * from t limit 100",
        ),
        (
            "select * from t limit 5",
            100,
            None,
            "set",
            "select * from t limit 100",
        ),
        (
            "select * from t limit 500",
            100,
            None,
            "min",
            "select * from t limit 100",
        ),
        (
            "select * from t limit 50",
            100,
            None,
            "min",
            "select * from t limit 50",
        ),
        (
            "select * from t",
            10,
            Some(5),
            "set",
            "select * from t limit 5, 10",
        ),
    ];
    for (text, value, offset, mode, want) in cases {
        let got = if *mode == "min" {
            sql::rewrite(text, &opts()).limit(*value).min().sql()
        } else {
            sql::rewrite(text, &opts()).limit(*value).set(*offset).sql()
        }
        .unwrap();
        assert_eq!(&got, want, "{text} {mode}");
    }
}

#[test]
fn builder_select_stages() {
    let cases: &[(&str, &[&str], bool, &str)] = &[
        (
            "select a, b, c from t",
            &["a", "c"],
            false,
            "select a, c from t",
        ),
        ("select a, b, c from t", &["b"], true, "select a, c from t"),
        ("select * from t", &["a", "b"], false, "select a, b from t"),
    ];
    for (text, names, deny, want) in cases {
        let mut rewriter = sql::rewrite(text, &opts());
        let got = if *deny {
            rewriter.select().deny(names).sql()
        } else {
            rewriter.select().allow(names).sql()
        }
        .unwrap();
        assert_eq!(&got, want, "{text}");
    }
}

#[test]
fn builder_where_stages() {
    let got = sql::rewrite("select a from t", &opts())
        .where_()
        .allow(&["a > 0"])
        .sql()
        .unwrap();
    assert_eq!(got, "select a from t where (a > 0)");

    let got = sql::rewrite("select a from t", &opts())
        .where_()
        .deny(&["a > 0"])
        .sql()
        .unwrap();
    assert_eq!(got, "select a from t where not (a > 0)");
}

#[test]
fn builder_where_combines_with_existing() {
    // The result must match the one-shot function, parenthesisation included.
    let want = sql::rewrite_where(
        "select a from t where b = 1",
        Some(&["c = 2"]),
        None,
        false,
        &opts(),
    )
    .unwrap();
    let got = sql::rewrite("select a from t where b = 1", &opts())
        .where_()
        .allow(&["c = 2"])
        .sql()
        .unwrap();
    assert_eq!(got, want);
}

#[test]
fn builder_preserves_unrelated_text() {
    let text = "select  a ,  b  from  t  -- keep me\nwhere  c = 1";
    let got = sql::rewrite(text, &opts())
        .select()
        .allow(&["a"])
        .sql()
        .unwrap();
    assert_eq!(got, "select  a  from  t  -- keep me\nwhere  c = 1");
}

// --- the builder: guards --------------------------------------------------

#[test]
fn builder_rejects_double_select_stage() {
    let mut rewriter = sql::rewrite("select a, b from t", &opts());
    let error = {
        let stage = rewriter.select().allow(&["a"]);
        stage.select().allow(&["b"]).sql().unwrap_err()
    };
    assert!(
        error.to_string().contains("already been configured"),
        "{error}"
    );
}

#[test]
fn builder_rejects_double_where_stage() {
    let mut rewriter = sql::rewrite("select a from t", &opts());
    let error = {
        let stage = rewriter.where_().allow(&["a > 0"]);
        stage.where_().deny(&["b > 0"]).sql().unwrap_err()
    };
    assert!(
        error.to_string().contains("already been configured"),
        "{error}"
    );
}

#[test]
fn builder_rejects_bad_limit() {
    let error = sql::rewrite("select * from t", &opts())
        .limit(-1)
        .set(None)
        .sql()
        .unwrap_err();
    assert!(matches!(error, RewriteError::Invalid(_)), "{error}");
}

#[test]
fn builder_surfaces_parse_errors() {
    assert!(sql::rewrite("select 1 limit", &opts()).sql().is_err());
}

#[test]
fn builder_requires_a_single_statement() {
    let error = sql::rewrite("select 1; select 2", &opts())
        .sql()
        .unwrap_err();
    assert!(
        error.to_string().contains("exactly one statement"),
        "{error}"
    );
}

#[test]
fn builder_without_any_stage_is_identity() {
    let text = "select a  from  t";
    let got = sql::rewrite(text, &opts()).sql().unwrap();
    assert_eq!(got, text);
}

#[test]
fn query_find_is_structural() {
    // `find` ignores ownership on purpose: it is the escape hatch.
    let statement = one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x");
    assert!(statement.where_.is_none());
    assert!(!statement.query.find_all("whereClause").is_empty());
    let found: Vec<Node> = statement.query.find_all("whereClause");
    assert_eq!(found[0].text(), "WHERE i = 1");
}
