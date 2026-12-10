//! The README snippets, compiled. Kept in sync with rust/README.md by hand.

use doris_parser::sql::{parse_one, rewrite, Options};

#[test]
fn readme_query_view() {
    let statement = parse_one(
        "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2",
        &Options::default(),
    )
    .unwrap();
    assert_eq!(statement.where_.as_deref(), Some("WHERE o = 2"));
    assert_eq!(statement.node.find_all("whereClause").len(), 2);
    assert_eq!(statement.query.subqueries().len(), 1);
    assert_eq!(
        statement.query.subqueries()[0].where_().as_deref(),
        Some("WHERE i = 1")
    );
}

#[test]
fn readme_rewriter() {
    let out = rewrite("select a, b, c from t", &Options::default())
        .select()
        .allow(&["a", "b"])
        .where_()
        .deny(&["region = 'x'"])
        .limit(100)
        .set(None)
        .sql()
        .unwrap();
    assert_eq!(out, "select a, b from t where not (region = 'x') limit 100");
}

#[test]
fn readme_low_level() {
    let tree = doris_parser::parse_rule("1 + 2", "expressionWithEof").unwrap();
    assert_eq!(tree.rule, "expressionWithEof");

    let statement = doris_parser::parse_rule("select 1", "query").unwrap();
    assert_eq!(statement.rule, "query");
}
