//! Tests for the high-level, sqlglot-style `doris_parser::sql` API.
//!
//! Two groups:
//!
//! 1. the shared conformance corpus (`../testdata/api`), rebuilt exactly like
//!    `tools/api_cases.py::build_row`, which pins the Rust layer to the Python
//!    reference implementation;
//! 2. behaviour tests mirroring `python/tests/test_api.py`.

use std::fs;
use std::path::PathBuf;

use doris_parser::sql::{
    self, clear_hints, format_sql, hint_value, hints, parse, parse_expression, parse_one,
    remove_hint, rewrite_limit, rewrite_select, rewrite_where, set_hint, set_hint_value, split_sql,
    Child, Json, Node, Options, RewriteError, Statement, TableRef,
};
use doris_parser::DorisError;

// ---------------------------------------------------------------------------
// the shared escape codec (tools/doris_grammar/encoding.py)
// ---------------------------------------------------------------------------

/// Encode `text` the way the fixtures do (`\\`, `\n`, `\r`, `\t`).
fn escape(text: &str) -> String {
    text.replace('\\', "\\\\")
        .replace('\n', "\\n")
        .replace('\r', "\\r")
        .replace('\t', "\\t")
}

/// Decode one line of the fixture escape codec.
fn unescape(line: &str) -> String {
    let mut out = String::with_capacity(line.len());
    let mut chars = line.chars();
    while let Some(ch) = chars.next() {
        if ch != '\\' {
            out.push(ch);
            continue;
        }
        match chars.next() {
            Some('n') => out.push('\n'),
            Some('t') => out.push('\t'),
            Some('r') => out.push('\r'),
            Some(other) => out.push(other),
            None => out.push('\\'),
        }
    }
    out
}

// ---------------------------------------------------------------------------
// corpus plumbing
// ---------------------------------------------------------------------------

fn api_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../testdata/api")
}

fn load(name: &str) -> Vec<String> {
    let path = api_dir().join(name);
    let text =
        fs::read_to_string(&path).unwrap_or_else(|err| panic!("read {}: {err}", path.display()));
    text.lines()
        .filter(|line| !line.trim().is_empty())
        .map(str::to_string)
        .collect()
}

/// Load every line that carries content.
///
/// `split.tsv` contains one row that is just a tab (`sql=""` -> `parts=[]`), so
/// whitespace-only lines must be kept; the trailing newline is not a line.
fn load_all_lines(name: &str) -> Vec<String> {
    let path = api_dir().join(name);
    let text =
        fs::read_to_string(&path).unwrap_or_else(|err| panic!("read {}: {err}", path.display()));
    text.lines().map(str::to_string).collect()
}

/// Split one corpus line into tab-separated fields (missing fields are empty).
fn tab_fields(line: &str) -> Vec<&str> {
    line.split('\t').collect()
}

fn field_at<'a>(fields: &[&'a str], index: usize) -> &'a str {
    fields.get(index).copied().unwrap_or("")
}

/// Serialize tables exactly like field 3 of the corpus (`kind:catalog:...`).
fn serialize_tables(tables: &[TableRef]) -> String {
    tables
        .iter()
        .map(|table| {
            [
                table.kind.as_str(),
                table.catalog.as_deref().unwrap_or("-"),
                table.database.as_deref().unwrap_or("-"),
                table.name.as_deref().unwrap_or("-"),
                table.alias.as_deref().unwrap_or("-"),
                table.text.as_str(),
            ]
            .join(":")
        })
        .collect::<Vec<_>>()
        .join("\x1f")
}

/// Serialize one statement into the twelve fields of a corpus row.
fn build_row(statement: &Statement) -> String {
    let tables = serialize_tables(&statement.tables);
    let columns = statement
        .columns
        .iter()
        .map(|column| {
            [
                column.name.as_str(),
                column.alias.as_deref().unwrap_or("-"),
                column.text.as_str(),
            ]
            .join(":")
        })
        .collect::<Vec<_>>()
        .join("\x1f");
    let flags = [
        statement.has_where,
        statement.has_group_by,
        statement.has_order_by,
        statement.has_having,
        statement.has_qualify,
        statement.has_limit,
        statement.has_join,
    ]
    .iter()
    .map(|flag| if *flag { "1" } else { "0" })
    .collect::<Vec<_>>()
    .join(",");
    let clauses = [
        statement.where_.as_deref(),
        statement.group_by.as_deref(),
        statement.having.as_deref(),
        statement.qualify.as_deref(),
        statement.limit.as_deref(),
        statement.order_by.as_deref(),
    ]
    .iter()
    .map(|clause| clause.unwrap_or("-"))
    .collect::<Vec<_>>()
    .join("\x1f");
    let ctes = statement.ctes.join("\x1f");
    let inputs = serialize_tables(&statement.input_tables);
    let outputs = serialize_tables(&statement.output_tables);
    let hints = statement
        .hints
        .iter()
        .map(|hint| hint.text.as_str())
        .collect::<Vec<_>>()
        .join("\x1f");
    let fields = [
        statement.category.as_str(),
        statement.kind.as_str(),
        tables.as_str(),
        ctes.as_str(),
        columns.as_str(),
        flags.as_str(),
        clauses.as_str(),
        statement.sql.as_str(),
        statement.formatted.as_str(),
        inputs.as_str(),
        outputs.as_str(),
        hints.as_str(),
    ];
    fields
        .iter()
        .map(|field| escape(field))
        .collect::<Vec<_>>()
        .join("\t")
}

/// Run the corpus; returns `(passed, total, readable failures)`.
fn run_corpus() -> (usize, usize, Vec<String>) {
    let cases = load("cases.txt");
    let expected = load("expected.tsv");
    assert_eq!(
        cases.len(),
        expected.len(),
        "corpus files are not line aligned"
    );
    assert!(cases.len() >= 100, "corpus is unexpectedly small");

    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, (raw_case, want)) in cases.iter().zip(&expected).enumerate() {
        let text = unescape(raw_case);
        match parse_one(&text, &Options::default()) {
            Ok(statement) => {
                let got = build_row(&statement);
                if &got == want {
                    passed += 1;
                } else {
                    failures.push(format!(
                        "case {}: {}\n  expected: {}\n  got:      {}",
                        index + 1,
                        escape(&text),
                        want,
                        got
                    ));
                }
            }
            Err(err) => failures.push(format!(
                "case {}: {} failed to parse: {err}",
                index + 1,
                escape(&text)
            )),
        }
    }
    (passed, cases.len(), failures)
}

#[test]
fn api_corpus() {
    // The backtracking VM is recursive, so give the corpus a generous stack.
    let handle = std::thread::Builder::new()
        .name("api-corpus".to_string())
        .stack_size(64 * 1024 * 1024)
        .spawn(run_corpus)
        .expect("spawn corpus thread");
    let (passed, total, failures) = handle.join().expect("corpus thread panicked");
    // stdout, like the Python reference test (`cargo test -- --nocapture`).
    println!("api corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} api cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

// ---------------------------------------------------------------------------
// split / hint corpora
// ---------------------------------------------------------------------------

/// Run the split corpus; returns `(passed, total, readable failures)`.
fn run_split_corpus() -> (usize, usize, Vec<String>) {
    let rows = load_all_lines("split.tsv");
    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let parts = tab_fields(line);
        let text = unescape(field_at(&parts, 0));
        let joined = unescape(field_at(&parts, 1));
        let expected: Vec<String> = if joined.is_empty() {
            Vec::new()
        } else {
            joined.split('\x1f').map(str::to_string).collect()
        };
        let got = split_sql(&text, &Options::default());
        if got == expected {
            passed += 1;
        } else {
            failures.push(format!(
                "case {}: {}\n  expected: {expected:?}\n  got:      {got:?}",
                index + 1,
                escape(&text)
            ));
        }
    }
    (passed, rows.len(), failures)
}

#[test]
fn split_corpus() {
    let handle = std::thread::Builder::new()
        .name("split-corpus".to_string())
        .stack_size(64 * 1024 * 1024)
        .spawn(run_split_corpus)
        .expect("spawn split corpus thread");
    let (passed, total, failures) = handle.join().expect("split corpus thread panicked");
    println!("split corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} split cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

/// Run the hint corpus; returns `(passed, total, readable failures)`.
fn run_hint_corpus() -> (usize, usize, Vec<String>) {
    let rows = load_all_lines("hints.tsv");
    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let parts = tab_fields(line);
        let text = unescape(field_at(&parts, 0));
        let key = unescape(field_at(&parts, 1));
        let value = unescape(field_at(&parts, 2));
        let want_get = unescape(field_at(&parts, 3));
        let want_set = unescape(field_at(&parts, 4));
        let want_remove = unescape(field_at(&parts, 5));
        let want_clear = unescape(field_at(&parts, 6));
        let got_get =
            hint_value(&text, &key, &Options::default()).unwrap_or_else(|| "-".to_string());
        let got_set = set_hint_value(&text, &key, &value, "SET_VAR", &Options::default());
        let got_remove = remove_hint(&text, &key, &Options::default());
        let got_clear = clear_hints(&text, &Options::default());
        if got_get == want_get
            && got_set == want_set
            && got_remove == want_remove
            && got_clear == want_clear
        {
            passed += 1;
        } else {
            failures.push(format!(
                "case {}: {} key={key}\n  get:    {got_get:?} vs {want_get:?}\
                 \n  set:    {got_set:?} vs {want_set:?}\
                 \n  remove: {got_remove:?} vs {want_remove:?}\
                 \n  clear:  {got_clear:?} vs {want_clear:?}",
                index + 1,
                escape(&text)
            ));
        }
    }
    (passed, rows.len(), failures)
}

#[test]
fn hint_corpus() {
    let handle = std::thread::Builder::new()
        .name("hint-corpus".to_string())
        .stack_size(64 * 1024 * 1024)
        .spawn(run_hint_corpus)
        .expect("spawn hint corpus thread");
    let (passed, total, failures) = handle.join().expect("hint corpus thread panicked");
    println!("hint corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} hint cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

// ---------------------------------------------------------------------------
// expression / tree / format / error corpora
// ---------------------------------------------------------------------------

/// Parse a `\x1f` list field; an empty field is the empty list.
fn list_field(value: &str) -> Vec<String> {
    if value.is_empty() {
        Vec::new()
    } else {
        value.split('\x1f').map(str::to_string).collect()
    }
}

/// Spawn `run` on a 64 MiB stack and join it.
///
/// The corpora tests share the same stack budget as `api_corpus`: the
/// backtracking VM is recursive and deeply nested statements need it.
fn run_on_big_stack<T, F>(name: &str, run: F) -> T
where
    T: Send + 'static,
    F: FnOnce() -> T + Send + 'static,
{
    std::thread::Builder::new()
        .name(name.to_string())
        .stack_size(64 * 1024 * 1024)
        .spawn(run)
        .expect("spawn corpus thread")
        .join()
        .expect("corpus thread panicked")
}

/// Run the expression corpus; returns `(passed, total, readable failures)`.
fn run_expression_corpus() -> (usize, usize, Vec<String>) {
    let rows = load_all_lines("expressions.tsv");
    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let fields = tab_fields(line);
        let text = unescape(field_at(&fields, 0));
        let expected_columns = list_field(&unescape(field_at(&fields, 1)));
        let expected_sql = unescape(field_at(&fields, 2));
        match parse_expression(&text, &Options::default()) {
            Ok(expression) => {
                if expression.columns == expected_columns && expression.sql == expected_sql {
                    passed += 1;
                } else {
                    failures.push(format!(
                        "case {}: {}\n  columns: expected {expected_columns:?}, got {:?}\
                         \n  sql:     expected {expected_sql:?}, got {:?}",
                        index + 1,
                        escape(&text),
                        expression.columns,
                        expression.sql
                    ));
                }
            }
            Err(err) => failures.push(format!(
                "case {}: {} failed to parse: {err}",
                index + 1,
                escape(&text)
            )),
        }
    }
    (passed, rows.len(), failures)
}

#[test]
fn expression_corpus() {
    let (passed, total, failures) = run_on_big_stack("expression-corpus", run_expression_corpus);
    println!("expression corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} expression cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

/// The pre-order summary of one statement tree: `kind:alt:start:end` per node,
/// joined by `\x1f` (the `tree.tsv` shape).
fn tree_summary(node: &Node) -> String {
    node.walk()
        .iter()
        .map(|visited| {
            let alt = visited.alt().filter(|alt| !alt.is_empty()).unwrap_or("-");
            format!(
                "{}:{}:{}:{}",
                visited.kind(),
                alt,
                visited.start(),
                visited.end()
            )
        })
        .collect::<Vec<_>>()
        .join("\x1f")
}

/// Describe the first differing node of two tree summaries.
fn tree_diff(expected: &str, got: &str) -> String {
    let expected_nodes: Vec<&str> = expected.split('\x1f').collect();
    let got_nodes: Vec<&str> = got.split('\x1f').collect();
    for (index, (want, have)) in expected_nodes.iter().zip(&got_nodes).enumerate() {
        if want != have {
            return format!("first difference at node {index}: expected {want}, got {have}");
        }
    }
    format!(
        "node counts differ: expected {}, got {}",
        expected_nodes.len(),
        got_nodes.len()
    )
}

/// Run the tree corpus; returns `(passed, total, readable failures)`.
fn run_tree_corpus() -> (usize, usize, Vec<String>) {
    let rows = load_all_lines("tree.tsv");
    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let fields = tab_fields(line);
        let text = unescape(field_at(&fields, 0));
        let expected = unescape(field_at(&fields, 1));
        match parse_one(&text, &Options::default()) {
            Ok(statement) => {
                let got = tree_summary(&statement.node);
                if got == expected {
                    passed += 1;
                } else {
                    failures.push(format!(
                        "case {}: {}\n  {}",
                        index + 1,
                        escape(&text),
                        tree_diff(&expected, &got)
                    ));
                }
            }
            Err(err) => failures.push(format!(
                "case {}: {} failed to parse: {err}",
                index + 1,
                escape(&text)
            )),
        }
    }
    (passed, rows.len(), failures)
}

#[test]
fn tree_corpus() {
    let (passed, total, failures) = run_on_big_stack("tree-corpus", run_tree_corpus);
    println!("tree corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} tree cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

/// Run the format corpus; returns `(passed, total, readable failures)`.
fn run_format_corpus() -> (usize, usize, Vec<String>) {
    let rows = load_all_lines("format.tsv");
    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let fields = tab_fields(line);
        let text = unescape(field_at(&fields, 0));
        let indent: usize = field_at(&fields, 1).parse().unwrap_or_else(|_| {
            panic!("case {}: bad indent {:?}", index + 1, field_at(&fields, 1))
        });
        let expected = unescape(field_at(&fields, 2));
        let got = format_sql(&text, indent);
        if got == expected {
            passed += 1;
        } else {
            failures.push(format!(
                "case {}: indent={indent} {}\n  expected: {expected:?}\n  got:      {got:?}",
                index + 1,
                escape(&text)
            ));
        }
    }
    (passed, rows.len(), failures)
}

#[test]
fn format_corpus() {
    let (passed, total, failures) = run_on_big_stack("format-corpus", run_format_corpus);
    println!("format corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} format cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

/// Run the error corpus; returns `(passed, total, readable failures)`.
fn run_error_corpus() -> (usize, usize, Vec<String>) {
    let rows = load_all_lines("errors.tsv");
    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let fields = tab_fields(line);
        let text = unescape(field_at(&fields, 0));
        let want_line: u32 = field_at(&fields, 1)
            .parse()
            .unwrap_or_else(|_| panic!("case {}: bad line {:?}", index + 1, field_at(&fields, 1)));
        let want_column: u32 = field_at(&fields, 2).parse().unwrap_or_else(|_| {
            panic!("case {}: bad column {:?}", index + 1, field_at(&fields, 2))
        });
        match parse_one(&text, &Options::default()) {
            Ok(_) => failures.push(format!(
                "case {}: {} parsed but should be rejected ({want_line}:{want_column})",
                index + 1,
                escape(&text)
            )),
            Err(err) => {
                if (err.line, err.column) == (want_line, want_column) {
                    passed += 1;
                } else {
                    failures.push(format!(
                        "case {}: {}\n  expected position {want_line}:{want_column}, got {}:{} ({err})",
                        index + 1,
                        escape(&text),
                        err.line,
                        err.column
                    ));
                }
            }
        }
    }
    (passed, rows.len(), failures)
}

#[test]
fn error_corpus() {
    let (passed, total, failures) = run_on_big_stack("error-corpus", run_error_corpus);
    println!("error corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} error cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

/// Every category of contract §3.1 that the statement corpus must exercise.
const REQUIRED_CATEGORIES: [&str; 30] = [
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
];

#[test]
fn corpus_covers_every_category() {
    let expected = load("expected.tsv");
    let seen: std::collections::HashSet<String> = expected
        .iter()
        .map(|row| unescape(field_at(&tab_fields(row), 0)))
        .collect();
    let missing: Vec<&str> = REQUIRED_CATEGORIES
        .into_iter()
        .filter(|category| !seen.contains(*category))
        .collect();
    assert!(
        missing.is_empty(),
        "corpus lost category coverage: {} (seen {} of {} categories)",
        missing.join(", "),
        seen.len(),
        REQUIRED_CATEGORIES.len()
    );
}

// ---------------------------------------------------------------------------
// entry points
// ---------------------------------------------------------------------------

#[test]
fn parse_returns_statements_in_order() {
    let statements = parse(
        "select 1; insert into t values (1); create table t2 (k int)",
        &Options::default(),
    )
    .expect("parse");
    let categories = statements
        .iter()
        .map(|statement| statement.category.as_str())
        .collect::<Vec<_>>();
    assert_eq!(categories, ["SELECT", "INSERT", "CREATE"]);
    let kinds = statements
        .iter()
        .map(|statement| statement.kind.as_str())
        .collect::<Vec<_>>();
    assert_eq!(kinds, ["statementDefault", "insertTable", "createTable"]);
}

#[test]
fn parse_empty_input() {
    assert!(parse("", &Options::default()).expect("empty").is_empty());
    assert!(parse(" ;; ", &Options::default())
        .expect("semicolons")
        .is_empty());
}

#[test]
fn parse_one_rejects_zero_or_many() {
    let empty = parse_one("", &Options::default()).expect_err("zero statements");
    assert_eq!(empty.message, "expected exactly one statement, found 0");
    let many = parse_one("select 1; select 2", &Options::default()).expect_err("two statements");
    assert_eq!(many.message, "expected exactly one statement, found 2");

    let one = parse_one("select 1;", &Options::default()).expect("trailing semicolon");
    assert_eq!(one.category, "SELECT");
}

#[test]
fn parse_expression_columns() {
    let expression =
        parse_expression("a + f(b.c) * t.x.y", &Options::default()).expect("expression");
    assert_eq!(expression.columns, ["a", "b.c", "t.x.y"]);
    assert!(!expression.find_all("arithmeticBinary").is_empty());
    assert_eq!(expression.sql, "a + f(b.c) * t.x.y");
    assert_eq!(expression.node.kind(), "expression");
    // A chain only reports its outermost dereference.
    let chain = parse_expression("t.x", &Options::default()).expect("chain");
    assert_eq!(chain.columns, ["t.x"]);
    // The expression view reuses the node navigation helpers.
    assert!(expression.is_kind("expression"));
    assert!(expression.arg("missing").is_none());
    assert!(expression.args("missing").is_empty());
    assert_eq!(expression.walk()[0].kind(), "expression");
}

#[test]
fn options_are_forwarded() {
    // case-insensitive by default ...
    assert_eq!(
        parse_one("SeLeCt 1", &Options::default())
            .expect("case insensitive")
            .category,
        "SELECT"
    );
    // ... and strict when requested.
    assert!(parse_one(
        "SeLeCt 1",
        &Options {
            case_sensitive: true,
            ..Options::default()
        }
    )
    .is_err());
    // The string-literal mode reaches the lexer as well: with backslash escapes
    // disabled this literal is not a single string.
    assert_eq!(
        parse_one("select 'a\\'b'", &Options::default())
            .expect("backslash escapes")
            .category,
        "SELECT"
    );
    assert!(parse_one(
        "select 'a\\'b'",
        &Options {
            no_backslash_escapes: true,
            ..Options::default()
        }
    )
    .is_err());
    // The ANSI predicate is forwarded too.
    assert!(parse_one(
        "select 1",
        &Options {
            ansi_sql_syntax: true,
            ..Options::default()
        }
    )
    .is_ok());
}

// ---------------------------------------------------------------------------
// statement semantics
// ---------------------------------------------------------------------------

#[test]
fn category_mapping() {
    let samples = [
        ("select 1", "SELECT"),
        ("with c as (select 1) select * from c", "SELECT"),
        ("explain select 1", "EXPLAIN"),
        ("insert into t values (1)", "INSERT"),
        ("update t set k = 1", "UPDATE"),
        ("delete from t", "DELETE"),
        ("create table t (k int)", "CREATE"),
        ("alter table t add column k2 int", "ALTER"),
        ("drop table t", "DROP"),
        ("show tables", "SHOW"),
        ("desc t", "DESCRIBE"),
        ("set a = 1", "SET"),
        ("use db", "USE"),
        ("analyze table t", "ANALYZE"),
        ("truncate table t", "TRUNCATE"),
        ("call p(1)", "CALL"),
        ("begin", "TRANSACTION"),
        // first default-channel token, not whitespace split (§3.1)
        ("values(1)", "VALUES"),
        ("values (1)", "VALUES"),
        ("select/**/1", "SELECT"),
        ("select/*+SET_VAR(query_timeout=100)*/1", "SELECT"),
        ("insert/**/into t values(1)", "INSERT"),
    ];
    for (text, expected) in samples {
        let statement = parse_one(text, &Options::default())
            .unwrap_or_else(|err| panic!("{text} should parse: {err}"));
        assert_eq!(statement.category, expected, "{text}");
    }
}

#[test]
fn category_drives_insert_output_tables() {
    let statement = parse_one("insert/**/into t values(1)", &Options::default()).expect("parse");
    assert_eq!(statement.category, "INSERT");
    assert_eq!(
        statement
            .output_tables
            .iter()
            .map(|t| (t.kind.as_str(), t.name.as_deref()))
            .collect::<Vec<_>>(),
        vec![("table", Some("t"))]
    );
}

#[test]
fn table_extraction() {
    let statement = parse_one(
        "select * from cat.db.tbl a join u b on a.k = b.k",
        &Options::default(),
    )
    .expect("parse");
    let tables = statement
        .tables
        .iter()
        .map(|table| {
            (
                table.kind.as_str(),
                table.catalog.as_deref(),
                table.database.as_deref(),
                table.name.as_deref(),
                table.alias.as_deref(),
            )
        })
        .collect::<Vec<_>>();
    assert_eq!(
        tables,
        [
            ("table", Some("cat"), Some("db"), Some("tbl"), Some("a")),
            ("table", None, None, Some("u"), Some("b")),
        ]
    );
    assert!(statement.has_join);
    assert_eq!(statement.tables[0].text, "cat.db.tbl a");
}

#[test]
fn relation_kinds() {
    let statement = parse_one(
        "select * from (select 1) x join numbers('n' = '1') n",
        &Options::default(),
    )
    .expect("parse");
    let relations = statement
        .tables
        .iter()
        .map(|table| {
            (
                table.kind.as_str(),
                table.name.as_deref(),
                table.alias.as_deref(),
            )
        })
        .collect::<Vec<_>>();
    assert_eq!(
        relations,
        [
            ("subquery", None, Some("x")),
            ("table_function", Some("numbers"), Some("n")),
        ]
    );
}

#[test]
fn ctes_and_columns() {
    let statement = parse_one(
        "with c as (select 1 as a) select c.a, count(*) n, 1 + 2 from c group by c.a",
        &Options::default(),
    )
    .expect("parse");
    assert_eq!(statement.ctes, ["c"]);
    let columns = statement
        .columns
        .iter()
        .map(|column| (column.name.as_str(), column.alias.as_deref()))
        .collect::<Vec<_>>();
    assert_eq!(columns, [("c.a", None), ("n", Some("n")), ("1 + 2", None)]);
}

#[test]
fn clauses_and_flags() {
    let statement = parse_one(
        "select a from t where a > 1 group by a having count(*) > 1 order by a limit 3",
        &Options::default(),
    )
    .expect("parse");
    assert!(statement.has_where);
    assert!(statement.has_group_by);
    assert!(statement.has_having);
    assert_eq!(statement.where_.as_deref(), Some("where a > 1"));
    assert_eq!(statement.group_by.as_deref(), Some("group by a"));
    assert_eq!(statement.limit.as_deref(), Some("limit 3"));
    assert_eq!(statement.order_by.as_deref(), Some("order by a"));
    assert_eq!(statement.qualify, None);
}

#[test]
fn qualify_clause() {
    let statement = parse_one(
        "select a from t qualify row_number() over (order by a) > 1",
        &Options::default(),
    )
    .expect("parse");
    assert!(statement.has_qualify);
    let qualify = statement.qualify.expect("qualify clause");
    assert!(
        qualify.starts_with("qualify row_number()"),
        "unexpected qualify text: {qualify}"
    );
}

// ---------------------------------------------------------------------------
// navigation
// ---------------------------------------------------------------------------

#[test]
fn node_navigation() {
    let statement = parse_one("select a from t", &Options::default()).expect("parse");
    let root = &statement.node;
    assert_eq!(root.kind(), "statement");
    assert_eq!(root.alt(), Some("statementBaseAlias"));
    assert!(root.parent().is_none());

    let selects = root.find_all("selectClause");
    assert_eq!(selects.len(), 1);
    let clause = &selects[0];
    assert_eq!(
        clause.parent().map(|parent| parent.kind()),
        Some("querySpecification")
    );
    assert_eq!(clause.ancestors().last(), Some(root));
    assert_eq!(clause.walk()[0].kind(), "selectClause");
    assert_eq!((clause.line(), clause.column()), (1, 1));
    assert!(clause.text().to_lowercase().starts_with("select"));
    assert!(clause.is_kind("selectClause"));
    assert!(!clause.is_kind("whereClause"));
    assert!(root.find("nope").is_none());
    assert_eq!(root.find("selectClause"), Some(clause.clone()));

    // A second statement has its own tree, so equality is snapshot identity.
    let other = parse_one("select a from t", &Options::default()).expect("parse");
    assert_ne!(other.node, statement.node);
}

#[test]
fn labeled_arguments() {
    let statement = parse_one(
        "select * from t1 join t2 on t1.a = t2.b",
        &Options::default(),
    )
    .expect("parse");
    let join = statement.node.find("joinRelation").expect("join relation");
    match join.arg("right") {
        Some(Child::Node(node)) => assert_eq!(node.kind(), "relationPrimary"),
        other => panic!("expected a node for `right`, got {other:?}"),
    }
    assert!(join.arg("missing").is_none());
    assert_eq!(join.args("missing").len(), 0);
    assert_eq!(join.args("right").len(), 1);

    let create = parse_one(
        "create table t (k int) order by (k1, k2)",
        &Options::default(),
    )
    .expect("parse");
    let body = create
        .node
        .find("supportedCreateStatement")
        .expect("create body");
    let sort_items = body.args("sortItems");
    assert_eq!(sort_items.len(), 2);
    assert_eq!(
        sort_items[0].as_node().map(doris_parser::sql::Node::text),
        Some("k1".to_string())
    );
    let name = body.arg("name").expect("name label");
    assert_eq!(name.name(), "multipartIdentifier");

    // Mirrors the Python test: `name` children are the semantic children.
    let aliased = parse_one("select a as b from t", &Options::default()).expect("parse");
    let named = aliased
        .node
        .find("namedExpression")
        .expect("namedExpression");
    assert!(named
        .nodes()
        .iter()
        .any(|child| child.kind() == "expression"));
}

// ---------------------------------------------------------------------------
// serialization
// ---------------------------------------------------------------------------

#[test]
fn to_dict_and_json_shape() {
    let statement = parse_one("select 1", &Options::default()).expect("parse");
    let payload = statement.node.to_dict();
    assert_eq!(
        payload.get("kind").and_then(Json::as_str),
        Some("statement")
    );
    assert_eq!(
        payload.get("alt").and_then(Json::as_str),
        Some("statementBaseAlias")
    );
    for key in ["kind", "alt", "start", "end", "text", "children"] {
        assert!(payload.get(key).is_some(), "missing key {key}");
    }
    assert_eq!(payload.get("start").and_then(Json::as_i128), Some(0));
    assert_eq!(payload.get("end").and_then(Json::as_i128), Some(8));
    assert_eq!(payload.get("text").and_then(Json::as_str), Some("select 1"));
    let children = payload
        .get("children")
        .and_then(Json::as_array)
        .expect("children array");
    assert!(!children.is_empty());

    // Token leaves (possibly below the statement spine) carry their symbolic
    // name and text.
    fn contains_token(value: &Json) -> bool {
        match value {
            Json::Object(members) => {
                if value.get("kind").and_then(Json::as_str) == Some("token") {
                    assert!(value.get("token").and_then(Json::as_str).is_some());
                    assert!(value.get("text").and_then(Json::as_str).is_some());
                    return true;
                }
                members.iter().any(|(_, member)| contains_token(member))
            }
            Json::Array(items) => items.iter().any(contains_token),
            _ => false,
        }
    }
    assert!(
        contains_token(&payload),
        "expected at least one token child"
    );

    let json = statement.node.to_json();
    assert!(json.starts_with("{\"kind\": \"statement\", \"alt\": \"statementBaseAlias\""));
    assert!(json.contains("\"kind\": \"token\""));
    assert!(json.ends_with("]}"));
    let pretty = statement.node.to_json_pretty(2);
    assert!(pretty.contains("\n  \"kind\": \"statement\""));

    // Statement and expression views expose their own documented shapes.
    let statement_payload = statement.to_dict();
    for key in ["kind", "category", "tables", "ctes", "columns", "node"] {
        assert!(statement_payload.get(key).is_some(), "missing {key}");
    }
    let expression = parse_expression("a + 1", &Options::default()).expect("expression");
    let expression_payload = expression.to_dict();
    assert_eq!(
        expression_payload
            .get("columns")
            .and_then(Json::as_array)
            .map(|columns| columns.len()),
        Some(1)
    );
    assert!(expression_payload.get("node").is_some());
}

// ---------------------------------------------------------------------------
// formatting
// ---------------------------------------------------------------------------

#[test]
fn format_clause_per_line() {
    assert_eq!(
        format_sql("select a,b from t where x=1 limit 3", 2),
        "select a, b\nfrom t\nwhere x = 1\nlimit 3"
    );
    // Nested clauses are indented by the parenthesis depth.
    assert_eq!(
        format_sql("select a from (select b from u where c = 1) x", 2),
        "select a\nfrom (select b\n  from u\n  where c = 1) x"
    );
}

#[test]
fn format_keeps_case_and_literals() {
    let formatted = format_sql("SELECT 'a  b' AS x FROM t", 2);
    assert!(formatted.contains("'a  b'"), "got {formatted}");
    assert!(formatted.starts_with("SELECT"), "got {formatted}");
}

#[test]
fn format_empty_and_default_indent() {
    assert_eq!(format_sql("", 2), "");
    assert_eq!(sql::format_sql("select 1", 0), "select 1");
}

// ---------------------------------------------------------------------------
// splitting
// ---------------------------------------------------------------------------

#[test]
fn split_basics() {
    let opts = Options::default();
    assert_eq!(
        split_sql("select 1; select 2;", &opts),
        ["select 1", "select 2"]
    );
    assert!(split_sql("", &opts).is_empty());
    assert!(split_sql(" ; ; ", &opts).is_empty());
    assert_eq!(split_sql("select ';' as s", &opts), ["select ';' as s"]);
    assert_eq!(
        split_sql("select 1 -- c;\n; select 2", &opts),
        ["select 1 -- c;", "select 2"]
    );
    // Semicolons inside parentheses do not split.
    assert_eq!(
        split_sql("select (select 1); select 2", &opts),
        ["select (select 1)", "select 2"]
    );
    // A piece without any default-channel token is dropped.
    assert_eq!(split_sql("-- only a comment", &opts), Vec::<String>::new());
}

// ---------------------------------------------------------------------------
// read / write tables
// ---------------------------------------------------------------------------

#[test]
fn input_output_tables() {
    type Pairs = &'static [(Option<&'static str>, Option<&'static str>)];
    let samples: &[(&str, Pairs, Pairs)] = &[
        (
            "select * from db.t a join u b on a.k = b.k",
            &[(Some("db"), Some("t")), (None, Some("u"))],
            &[],
        ),
        (
            "insert into tgt select * from src",
            &[(None, Some("src"))],
            &[(None, Some("tgt"))],
        ),
        ("insert into tgt values (1)", &[], &[(None, Some("tgt"))]),
        (
            "update tgt set k = 1 where k in (select k from u)",
            &[(None, Some("u"))],
            &[(None, Some("tgt"))],
        ),
        (
            "delete from tgt where k in (select k from u)",
            &[(None, Some("u"))],
            &[(None, Some("tgt"))],
        ),
        (
            "merge into tgt using src on tgt.k = src.k when matched then update set k = 1",
            &[(None, Some("src"))],
            &[(None, Some("tgt"))],
        ),
        (
            "create table tgt as select * from src",
            &[(None, Some("src"))],
            &[(None, Some("tgt"))],
        ),
        (
            "create table tgt like src",
            &[(None, Some("src"))],
            &[(None, Some("tgt"))],
        ),
        (
            "create view v as select * from src",
            &[(None, Some("src"))],
            &[(None, Some("v"))],
        ),
        (
            "alter table db.tgt add column c int",
            &[],
            &[(Some("db"), Some("tgt"))],
        ),
        (
            "drop table if exists db.tgt",
            &[],
            &[(Some("db"), Some("tgt"))],
        ),
        ("truncate table tgt", &[], &[(None, Some("tgt"))]),
        (
            "export table src to 'file:///tmp/x'",
            &[(None, Some("src"))],
            &[],
        ),
        ("desc db.tgt", &[(Some("db"), Some("tgt"))], &[]),
        ("show create table tgt", &[(None, Some("tgt"))], &[]),
        ("drop database db1", &[], &[]),
        ("create role r1", &[], &[]),
    ];
    for (text, inputs, outputs) in samples {
        let statement = parse_one(text, &Options::default())
            .unwrap_or_else(|err| panic!("{text} should parse: {err}"));
        let got_inputs = statement
            .input_tables
            .iter()
            .map(|table| (table.database.as_deref(), table.name.as_deref()))
            .collect::<Vec<_>>();
        let got_outputs = statement
            .output_tables
            .iter()
            .map(|table| (table.database.as_deref(), table.name.as_deref()))
            .collect::<Vec<_>>();
        assert_eq!(got_inputs, *inputs, "{text} inputs");
        assert_eq!(got_outputs, *outputs, "{text} outputs");
    }
}

// ---------------------------------------------------------------------------
// hints
// ---------------------------------------------------------------------------

#[test]
fn hints_read() {
    let opts = Options::default();
    let parsed = hints("select /*+ SET_VAR(a=1, b=2), leading(t1 t2) */ 1", &opts);
    let heads = parsed
        .iter()
        .map(|hint| (hint.name.as_str(), hint.args.as_deref()))
        .collect::<Vec<_>>();
    assert_eq!(
        heads,
        vec![("SET_VAR", Some("a=1, b=2")), ("leading", Some("t1 t2"))]
    );
    let assignments = parsed[0]
        .assignments
        .iter()
        .map(|assignment| (assignment.key.as_str(), assignment.value.as_deref()))
        .collect::<Vec<_>>();
    assert_eq!(assignments, vec![("a", Some("1")), ("b", Some("2"))]);
    assert!(parsed[1].assignments.is_empty());
    assert_eq!(
        hint_value("select /*+ SET_VAR(a=1) */ 1", "A", &opts),
        Some("1".to_string())
    );
    assert_eq!(
        hint_value("select /*+ leading(t1 t2) */ 1", "LEADING", &opts),
        Some("t1 t2".to_string())
    );
    assert_eq!(hint_value("select 1", "a", &opts), None);
}

#[test]
fn hints_write() {
    let opts = Options::default();
    assert_eq!(
        set_hint("select 1", "SET_VAR", Some("a=1"), &opts),
        "select /*+ SET_VAR(a=1) */ 1"
    );
    assert_eq!(
        set_hint(
            "select /*+ SET_VAR(a=1) */ 1",
            "SET_VAR",
            Some("b=2"),
            &opts
        ),
        "select /*+ SET_VAR(b=2) */ 1"
    );
    assert_eq!(
        set_hint_value("select 1", "a", "1", "SET_VAR", &opts),
        "select /*+ SET_VAR(a=1) */ 1"
    );
    assert_eq!(
        set_hint_value("select /*+ SET_VAR(a=1) */ 1", "a", "2", "SET_VAR", &opts),
        "select /*+ SET_VAR(a=2) */ 1"
    );
    assert_eq!(
        set_hint_value("select /*+ SET_VAR(a=1) */ 1", "b", "2", "SET_VAR", &opts),
        "select /*+ SET_VAR(a=1, b=2) */ 1"
    );
    assert_eq!(
        remove_hint("select /*+ SET_VAR(a=1) */ 1", "a", &opts),
        "select 1"
    );
    assert_eq!(
        remove_hint("select /*+ SET_VAR(a=1, b=2) */ 1", "a", &opts),
        "select /*+ SET_VAR(b=2) */ 1"
    );
    assert_eq!(
        clear_hints("select /*+ SET_VAR(a=1) */ 1 /* keep */", &opts),
        "select 1 /* keep */"
    );
}

#[test]
fn statement_hints_property() {
    let statement = parse_one("select /*+ SET_VAR(a=1) */ 1", &Options::default()).expect("parse");
    let names = statement
        .hints
        .iter()
        .map(|hint| hint.name.as_str())
        .collect::<Vec<_>>();
    assert_eq!(names, ["SET_VAR"]);
    assert!(parse_one("select 1", &Options::default())
        .expect("parse")
        .hints
        .is_empty());
}

// ---------------------------------------------------------------------------
// rewrite corpus and behaviour
// ---------------------------------------------------------------------------

/// Apply one corpus row exactly like `tools/api_cases.py::_rewrite_call`.
fn rewrite_call(
    op: &str,
    text: &str,
    a: &str,
    b: &str,
    deep: bool,
    opts: &Options,
) -> Result<String, RewriteError> {
    let values: Vec<&str> = a.split('\x1f').filter(|value| !value.is_empty()).collect();
    match op {
        "limit-set" => rewrite_limit(text, a.parse().expect("limit"), None, "set", deep, opts),
        "limit-offset" => rewrite_limit(
            text,
            a.parse().expect("limit"),
            Some(b.parse().expect("offset")),
            "set",
            deep,
            opts,
        ),
        "limit-min" => rewrite_limit(text, a.parse().expect("limit"), None, "min", deep, opts),
        "select-allow" => rewrite_select(text, Some(values.as_slice()), None, deep, opts),
        "select-deny" => rewrite_select(text, None, Some(values.as_slice()), deep, opts),
        "where-allow" => rewrite_where(text, Some(values.as_slice()), None, deep, opts),
        "where-deny" => rewrite_where(text, None, Some(values.as_slice()), deep, opts),
        other => panic!("unknown rewrite op {other:?}"),
    }
}

/// Run the rewrite corpus; returns `(passed, total, readable failures)`.
fn run_rewrite_corpus() -> (usize, usize, Vec<String>) {
    let rows = load_all_lines("rewrite.tsv");
    let opts = Options::default();
    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let fields = tab_fields(line);
        let op = unescape(field_at(&fields, 0));
        let text = unescape(field_at(&fields, 1));
        let a = unescape(field_at(&fields, 2));
        let b = unescape(field_at(&fields, 3));
        let deep = field_at(&fields, 4) == "1";
        let expected = unescape(field_at(&fields, 5));
        let label = format!("row {}: {op} {}", index + 1, escape(&text));
        match expected.strip_prefix('!') {
            Some(message) => match rewrite_call(&op, &text, &a, &b, deep, &opts) {
                Ok(got) => failures.push(format!(
                    "{label}\n  expected failure containing {message:?}\n  got:      {got:?}"
                )),
                Err(err) => {
                    let err = err.to_string();
                    if err.contains(message) {
                        passed += 1;
                    } else {
                        failures.push(format!(
                            "{label}\n  expected failure containing {message:?}\n  got:      {err:?}"
                        ));
                    }
                }
            },
            None => match rewrite_call(&op, &text, &a, &b, deep, &opts) {
                Ok(got) => {
                    if got == expected {
                        passed += 1;
                    } else {
                        failures.push(format!(
                            "{label}\n  expected: {expected:?}\n  got:      {got:?}"
                        ));
                    }
                }
                Err(err) => failures.push(format!("{label}\n  raised:   {err}")),
            },
        }
    }
    (passed, rows.len(), failures)
}

#[test]
fn rewrite_corpus() {
    let (passed, total, failures) = run_on_big_stack("rewrite-corpus", run_rewrite_corpus);
    println!("rewrite corpus: {passed}/{total} passed");
    assert_eq!(
        passed,
        total,
        "{} of {total} rewrite cases failed:\n{}",
        total - passed,
        failures
            .iter()
            .take(8)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

/// Run the generated statement x operation matrix; returns readable failures.
fn run_rewrite_matrix(rows: &[String]) -> Vec<String> {
    let opts = Options::default();
    let mut failures = Vec::new();
    for (index, line) in rows.iter().enumerate() {
        let fields = tab_fields(line);
        let op = unescape(field_at(&fields, 0));
        let text = unescape(field_at(&fields, 1));
        let a = unescape(field_at(&fields, 2));
        let b = unescape(field_at(&fields, 3));
        let deep = field_at(&fields, 4) == "1";
        let expected = unescape(field_at(&fields, 5));
        let label = format!("row {}: {op} {}", index + 1, escape(&text));
        if failures.len() >= 10 {
            break;
        }
        match expected.strip_prefix('!') {
            Some(message) => match rewrite_call(&op, &text, &a, &b, deep, &opts) {
                Ok(got) => failures.push(format!(
                    "{label}\n  expected failure containing {message:?}\n  got:      {got:?}"
                )),
                Err(err) => {
                    let err = err.to_string();
                    if !err.contains(message) {
                        failures.push(format!(
                            "{label}\n  expected failure containing {message:?}\n  got:      {err:?}"
                        ));
                    }
                }
            },
            None => match rewrite_call(&op, &text, &a, &b, deep, &opts) {
                Ok(got) => {
                    if got != expected {
                        failures.push(format!(
                            "{label}\n  expected: {expected:?}\n  got:      {got:?}"
                        ));
                    }
                }
                Err(err) => failures.push(format!("{label}\n  raised:   {err}")),
            },
        }
    }
    failures
}

#[test]
fn rewrite_matrix() {
    let rows = load_all_lines("rewrite_matrix.tsv");
    assert!(
        rows.len() >= 500,
        "the matrix shrank to {} rows",
        rows.len()
    );
    let failures = run_on_big_stack("rewrite-matrix", move || run_rewrite_matrix(&rows));
    assert!(
        failures.is_empty(),
        "{} matrix rows failed:\n{}",
        failures.len(),
        failures.join("\n")
    );
}

/// Every successful rewrite must leave SQL the parser still accepts.  Without
/// this a corpus row could pin broken output as the expected value.
#[test]
fn rewrite_matrix_outputs_are_sql() {
    let rows = load_all_lines("rewrite_matrix.tsv");
    let opts = Options::default();
    let broken: Vec<String> = rows
        .iter()
        .filter_map(|line| {
            let fields = tab_fields(line);
            let op = unescape(field_at(&fields, 0));
            let text = unescape(field_at(&fields, 1));
            let expected = unescape(field_at(&fields, 5));
            if expected.starts_with('!') {
                return None;
            }
            match parse_one(&expected, &opts) {
                Ok(_) => None,
                Err(err) => Some(format!("{op} {} -> {expected:?}: {err}", escape(&text))),
            }
        })
        .take(8)
        .collect();
    assert!(
        broken.is_empty(),
        "rewrites produced invalid SQL:\n{}",
        broken.join("\n")
    );
}

/// The refusal messages stay the four known ones, so a new guard (or a lost one)
/// is visible here.
#[test]
fn rewrite_refusals_are_a_closed_set() {
    let rows = load_all_lines("rewrite_matrix.tsv");
    let mut seen: std::collections::BTreeMap<String, usize> = std::collections::BTreeMap::new();
    for line in &rows {
        let fields = tab_fields(line);
        let expected = unescape(field_at(&fields, 5));
        if let Some(message) = expected.strip_prefix('!') {
            *seen.entry(message.to_string()).or_insert(0) += 1;
        }
    }
    let known = [
        "all select items would be removed",
        "the statement has no select list",
        "the statement has no query or DML target for WHERE",
        "this statement does not support LIMIT",
    ];
    for message in seen.keys() {
        assert!(
            known.contains(&message.as_str()),
            "unexpected refusal message {message:?}"
        );
    }
    for message in known {
        assert!(
            seen.get(message).is_some_and(|count| *count >= 2),
            "refusal message {message:?} is no longer exercised"
        );
    }
}

#[test]
fn rewrite_limit_basics() {
    run_on_big_stack("rewrite-limit", || {
        let opts = Options::default();
        assert_eq!(
            rewrite_limit("select * from t limit 10", 5, None, "set", false, &opts).unwrap(),
            "select * from t limit 5"
        );
        assert_eq!(
            rewrite_limit("select * from t", 5, None, "set", false, &opts).unwrap(),
            "select * from t limit 5"
        );
        assert_eq!(
            rewrite_limit("select * from t", 5, Some(3), "set", false, &opts).unwrap(),
            "select * from t limit 3, 5"
        );
        assert_eq!(
            rewrite_limit("select * from t limit 10", 5, None, "min", false, &opts).unwrap(),
            "select * from t limit 5"
        );
        assert_eq!(
            rewrite_limit("select * from t limit 3", 5, None, "min", false, &opts).unwrap(),
            "select * from t limit 3"
        );
        assert_eq!(
            rewrite_limit("select * from t limit 2, 10", 5, None, "min", false, &opts).unwrap(),
            "select * from t limit 2, 5"
        );
        assert_eq!(
            rewrite_limit(
                "select * from t limit 10 offset 2",
                4,
                None,
                "min",
                false,
                &opts
            )
            .unwrap(),
            "select * from t limit 4 offset 2"
        );
        // a statement without a limit gets one, even in min mode
        assert_eq!(
            rewrite_limit("select 1", 7, None, "min", false, &opts).unwrap(),
            "select 1 limit 7"
        );
        // trailing comments stay after the added clause
        assert_eq!(
            rewrite_limit("select 1 -- c", 5, None, "set", false, &opts).unwrap(),
            "select 1 limit 5 -- c"
        );
    });
}

#[test]
fn rewrite_select_basics() {
    run_on_big_stack("rewrite-select", || {
        let opts = Options::default();
        assert_eq!(
            rewrite_select(
                "select a, b, c from t",
                Some(&["a", "b"][..]),
                None,
                false,
                &opts
            )
            .unwrap(),
            "select a, b from t"
        );
        assert_eq!(
            rewrite_select(
                "select a, b, c from t",
                None,
                Some(&["c"][..]),
                false,
                &opts
            )
            .unwrap(),
            "select a, b from t"
        );
        assert_eq!(
            rewrite_select("select * from t", Some(&["a", "b"][..]), None, false, &opts).unwrap(),
            "select a, b from t"
        );
        assert_eq!(
            rewrite_select("select t.* from t", Some(&["a"][..]), None, false, &opts).unwrap(),
            "select t.a from t"
        );
        assert_eq!(
            rewrite_select("select * from t", None, Some(&["a"][..]), false, &opts).unwrap(),
            "select * except (a) from t"
        );
        assert_eq!(
            rewrite_select(
                "select * except (x) from t",
                None,
                Some(&["a"][..]),
                false,
                &opts
            )
            .unwrap(),
            "select * except (x, a) from t"
        );
        // denying the only item is an error, not an empty select list
        assert!(
            rewrite_select("select a as x from t", None, Some(&["x"][..]), false, &opts).is_err()
        );
        // union branches are rewritten together
        assert_eq!(
            rewrite_select(
                "select a, b from t union all select c, d from u",
                Some(&["a", "d"][..]),
                None,
                false,
                &opts
            )
            .unwrap(),
            "select a from t union all select d from u"
        );
    });
}

#[test]
fn rewrite_where_basics() {
    run_on_big_stack("rewrite-where", || {
        let opts = Options::default();
        assert_eq!(
            rewrite_where("select * from t", Some(&["k > 0"][..]), None, false, &opts).unwrap(),
            "select * from t where (k > 0)"
        );
        assert_eq!(
            rewrite_where(
                "select * from t where a = 1",
                None,
                Some(&["k = 2"][..]),
                false,
                &opts
            )
            .unwrap(),
            "select * from t where (a = 1) and (not (k = 2))"
        );
        assert_eq!(
            rewrite_where(
                "select a from t group by a",
                Some(&["k > 0"][..]),
                None,
                false,
                &opts
            )
            .unwrap(),
            "select a from t where (k > 0) group by a"
        );
        assert_eq!(
            rewrite_where("delete from t", None, Some(&["k = 1"][..]), false, &opts).unwrap(),
            "delete from t where not (k = 1)"
        );
        assert_eq!(
            rewrite_where(
                "update t set k = 1",
                Some(&["v = 1"][..]),
                None,
                false,
                &opts
            )
            .unwrap(),
            "update t set k = 1 where (v = 1)"
        );
        // two allow conditions are OR-ed
        assert_eq!(
            rewrite_where(
                "select * from t",
                Some(&["a = 1", "b = 2"][..]),
                None,
                false,
                &opts
            )
            .unwrap(),
            "select * from t where (a = 1) or (b = 2)"
        );
    });
}

#[test]
fn rewrite_errors() {
    run_on_big_stack("rewrite-errors", || {
        let opts = Options::default();
        // invalid SQL surfaces the parse error
        assert!(matches!(
            rewrite_limit("select from", 1, None, "set", false, &opts),
            Err(RewriteError::Parse(_))
        ));
        assert!(rewrite_limit("select 1; select 2", 1, None, "set", false, &opts).is_err());
        assert!(rewrite_limit("show tables", 1, None, "set", false, &opts).is_err());
        assert!(rewrite_select("select a from t", Some(&[][..]), None, false, &opts).is_err());
        assert!(rewrite_select(
            "select a from t",
            Some(&["a"][..]),
            Some(&["b"][..]),
            false,
            &opts
        )
        .is_err());
        assert!(rewrite_where("show tables", Some(&["k > 0"][..]), None, false, &opts).is_err());
        assert!(rewrite_limit("select 1", -1, None, "set", false, &opts).is_err());
    });
}

#[test]
fn error_identity_is_shared() {
    // Both error families implement the common trait, and boxing does not
    // change their own Display/source behaviour.
    let parse_error = parse_one("select", &Options::default()).expect_err("must fail");
    let boxed: Box<dyn DorisError> = Box::new(parse_error.clone());
    assert_eq!(boxed.to_string(), parse_error.to_string());

    let rewrite_error = rewrite_limit("show tables", 1, None, "set", false, &Options::default())
        .expect_err("must fail");
    let boxed: Box<dyn DorisError> = Box::new(rewrite_error.clone());
    assert_eq!(boxed.to_string(), rewrite_error.to_string());

    // A RewriteError::Parse keeps the parse error as its source().
    let invalid = rewrite_limit("select from", 1, None, "set", false, &Options::default())
        .expect_err("must fail");
    let source = std::error::Error::source(&invalid).expect("source");
    assert!(source.to_string().contains("syntax error"));
}

#[test]
fn rewrite_code_points() {
    // Offsets are code point offsets: multi-byte characters before an edit
    // must not shift the splice (byte indexing would corrupt the text).
    run_on_big_stack("rewrite-code-points", || {
        let opts = Options::default();
        assert_eq!(
            rewrite_limit("select '中文' as s from t", 5, None, "set", false, &opts).unwrap(),
            "select '中文' as s from t limit 5"
        );
        assert_eq!(
            rewrite_limit(
                "select '中文' as s from t limit 10",
                5,
                None,
                "set",
                false,
                &opts
            )
            .unwrap(),
            "select '中文' as s from t limit 5"
        );
        assert_eq!(
            rewrite_where(
                "select '中文' as s from t",
                Some(&["k > 0"][..]),
                None,
                false,
                &opts
            )
            .unwrap(),
            "select '中文' as s from t where (k > 0)"
        );
        assert_eq!(
            rewrite_select(
                "select '中' as a, b from t",
                None,
                Some(&["b"][..]),
                false,
                &opts
            )
            .unwrap(),
            "select '中' as a from t"
        );
    });
}
