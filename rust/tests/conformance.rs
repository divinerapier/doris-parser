//! Conformance and behaviour tests for the Rust Doris parser.
//!
//! The fixture corpus (`../testdata`) is shared with the Python and Go ports;
//! every statement must produce the exact same canonical s-expression.

use std::fs;
use std::path::PathBuf;

use doris_parser::{
    parse, parse_expression, parse_statement, tokenize, tokenize_with, Options, ParseError,
};

/// Decode the line-oriented escape format used by the fixtures.
fn unescape(escaped: &str) -> String {
    let mut out = String::new();
    let mut chars = escaped.chars();
    while let Some(ch) = chars.next() {
        if ch == '\\' {
            match chars.next() {
                Some('n') => out.push('\n'),
                Some('t') => out.push('\t'),
                Some('r') => out.push('\r'),
                Some('\\') => out.push('\\'),
                Some(other) => out.push(other),
                None => out.push('\\'),
            }
        } else {
            out.push(ch);
        }
    }
    out
}

fn fixture(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("testdata")
        .join(name)
}

fn load(name: &str) -> Vec<String> {
    let path = fixture(name);
    let text = fs::read_to_string(&path)
        .unwrap_or_else(|err| panic!("cannot read {}: {err}", path.display()));
    text.lines().map(str::to_string).collect()
}

/// Run the full fixture corpus; returns `(passed, total)`.
fn run_fixtures() -> (usize, usize) {
    let statements = load("statements.txt");
    let expected = load("expected.txt");
    assert_eq!(
        statements.len(),
        expected.len(),
        "fixture files are not line aligned"
    );
    assert!(
        statements.len() >= 651,
        "fixture corpus is unexpectedly small"
    );

    let mut passed = 0usize;
    let mut failures = Vec::new();
    for (index, (escaped, want)) in statements.iter().zip(&expected).enumerate() {
        let sql = unescape(escaped);
        match parse(&sql) {
            Ok(tree) => {
                let got = tree.sexpr();
                if &got == want {
                    passed += 1;
                } else {
                    failures.push(format!(
                        "stmt {}: sexpr mismatch\n  sql: {}\n  want: {}\n  got:  {}",
                        index + 1,
                        esc(escaped),
                        want,
                        got
                    ));
                }
            }
            Err(err) => failures.push(format!(
                "stmt {}: {err}\n  sql: {}\n  message: {}",
                index + 1,
                esc(escaped),
                err.message
            )),
        }
    }
    if !failures.is_empty() {
        let shown = failures
            .iter()
            .take(5)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n\n");
        panic!(
            "{}/{} fixtures passed; {} failed\n\n{}",
            passed,
            statements.len(),
            failures.len(),
            shown
        );
    }
    (passed, statements.len())
}

fn esc(sql: &str) -> String {
    sql.replace('\\', "\\\\")
        .replace('\n', "\\n")
        .replace('\r', "\\r")
        .replace('\t', "\\t")
}

#[test]
fn conformance_fixtures() {
    // The backtracking VM is recursive, so give deeply nested statements a
    // generous stack instead of relying on the harness default.
    let handle = std::thread::Builder::new()
        .name("conformance".to_string())
        .stack_size(64 * 1024 * 1024)
        .spawn(run_fixtures)
        .expect("spawn conformance thread");
    let (passed, total) = handle.join().expect("conformance thread panicked");
    eprintln!("conformance: {passed}/{total} fixtures passed");
    assert_eq!(
        passed, total,
        "not every fixture produced the expected tree"
    );
}

#[test]
fn token_stream_channels_and_positions() {
    let sql = "select 1 -- c\n/* block */ , 2";
    let tokens = tokenize(sql);

    let by_name = |name: &str| {
        tokens
            .iter()
            .find(|token| token.name == name)
            .unwrap_or_else(|| panic!("missing token {name}"))
    };

    assert_eq!(by_name("WS").channel, 1);
    assert_eq!(by_name("SIMPLE_COMMENT").channel, 1);
    assert_eq!(by_name("SIMPLE_COMMENT").text, "-- c\n");
    assert_eq!(by_name("BRACKETED_COMMENT").channel, 2);
    assert_eq!(by_name("BRACKETED_COMMENT").text, "/* block */");

    let visible: Vec<&str> = tokens
        .iter()
        .filter(|token| token.channel == 0)
        .map(|token| token.name)
        .collect();
    assert_eq!(
        visible,
        ["SELECT", "INTEGER_VALUE", "COMMA", "INTEGER_VALUE", "EOF"]
    );

    assert_eq!(tokens[0].start, 0);
    assert_eq!(tokens[0].line, 1);
    assert_eq!(tokens[0].column, 1);

    let block = by_name("BRACKETED_COMMENT");
    assert_eq!(block.line, 2);
    assert_eq!(block.column, 1);
    assert_eq!(block.start, 14);
    assert_eq!(block.end(), 25);
}

#[test]
fn token_positions_are_code_points() {
    let tokens = tokenize("é = 1\nnext");
    let eq = tokens
        .iter()
        .find(|token| token.name == "EQ")
        .expect("EQ token");
    assert_eq!((eq.line, eq.column), (1, 3));
    assert_eq!(eq.start, 2);

    let next = tokens
        .iter()
        .find(|token| token.text == "next")
        .expect("identifier");
    assert_eq!((next.line, next.column), (2, 1));

    let eof = tokens.last().expect("EOF");
    assert!(eof.is_eof());
    assert_eq!(eof.start, 10);
    assert_eq!((eof.line, eof.column), (2, 5));
}

#[test]
fn decimal_predicate_matches_reference() {
    let names = |sql: &str| -> Vec<(&'static str, String)> {
        tokenize(sql)
            .into_iter()
            .filter(|token| token.channel == 0)
            .map(|token| (token.name, token.text))
            .collect()
    };

    assert_eq!(
        names("2.3ABC"),
        vec![
            ("INTEGER_VALUE", "2".to_string()),
            ("DOT", ".".to_string()),
            ("IDENTIFIER", "3ABC".to_string()),
            ("EOF", String::new()),
        ]
    );
    assert_eq!(
        names("2.3"),
        vec![("DECIMAL_VALUE", "2.3".to_string()), ("EOF", String::new()),]
    );
}

#[test]
fn syntax_error_reports_position_and_expectations() {
    let err = parse("select * from").expect_err("must fail");
    assert_eq!(err.line, 1);
    assert_eq!(err.column, 14);
    assert_eq!(err.offset, 13);
    assert!(!err.expected.is_empty(), "expected set must be reported");
    assert!(!err.rule_stack.is_empty(), "rule stack must be reported");
    assert!(err.to_string().contains("syntax error"));
    assert!(err.message.contains("unexpected end of input"));

    let err = parse("select 1;\nselect * from").expect_err("must fail");
    assert_eq!(err.line, 2);
    assert_eq!(err.column, 14);

    let err = parse("@@@").expect_err("must fail");
    assert!(!err.expected.is_empty());

    // ParseError is a std::error::Error with a Display implementation.
    let as_error: &dyn std::error::Error = &err;
    assert!(as_error.to_string().contains("syntax error"));
}

#[test]
fn syntax_error_text_is_pinned() {
    // The rendered text is part of the contract: the Python, Go and Rust
    // runtimes all produce it, including the capped expectation list and the
    // "(+N more)" summary.
    for (sql, want) in [
        (
            "select 1 limit",
            "syntax error at line 1:15: unexpected end of input expecting INTEGER_VALUE",
        ),
        (
            "select 1 union",
            "syntax error at line 1:15: unexpected end of input expecting (, ALL, DISTINCT, SELECT, VALUES",
        ),
        (
            "select )",
            "syntax error at line 1:8: unexpected input ')' expecting !, (, *, */, +, -, /*, /*+, ?, @, @@, ACTIONS (+409 more)",
        ),
    ] {
        let err = parse(sql).expect_err("must fail");
        assert_eq!(err.to_string(), want, "{sql}");
    }

    let err = parse("select )").expect_err("must fail");
    assert_eq!(err.expected.len(), 421);
    assert!(err.expected.len() > doris_parser::MAX_EXPECTED_IN_MESSAGE);
}

#[test]
fn trailing_input_is_rejected() {
    // Two statements without a separator, and a bare keyword, both fail.
    assert!(parse("select 1 2").is_err());
    assert!(parse("select").is_err());
}

#[test]
fn unknown_rule_is_an_error() {
    let err = doris_parser::parse_rule("select 1", "not_a_rule").expect_err("must fail");
    assert_eq!(err.line, 0);
    assert!(err.message.contains("unknown parser rule"));
}

#[test]
fn case_sensitive_option() {
    let tokens = tokenize("SeLeCt 1");
    assert_eq!(tokens[0].name, "SELECT");
    assert_eq!(tokens[0].text, "SeLeCt");

    let opts = Options {
        case_sensitive: true,
        ..Options::default()
    };
    let tokens = tokenize_with("SeLeCt 1", &opts);
    assert_eq!(tokens[0].name, "IDENTIFIER");

    // Keywords are still accepted when spelled exactly as in the grammar.
    assert!(parse("SELECT 1").is_ok());
    // Lowercase keywords are not folded in case-sensitive mode.
    let err = doris_parser::parse_with("select 1", &opts).expect_err("must fail");
    assert!(err.line >= 1);
    // The default mode folds English keywords.
    assert!(parse("select 1").is_ok());
    assert!(parse_statement("SeLeCt 1").is_ok());
}

#[test]
fn no_backslash_escapes_string_literals() {
    let names = |tokens: Vec<doris_parser::Token>| -> Vec<&'static str> {
        tokens
            .into_iter()
            .filter(|token| token.channel == 0)
            .map(|token| token.name)
            .collect()
    };

    let default = tokenize("select 'a\\'b'");
    assert_eq!(names(default), ["SELECT", "STRING_LITERAL", "EOF"]);
    assert!(parse_statement("select 'a\\'b'").is_ok());

    let opts = Options {
        no_backslash_escapes: true,
        ..Options::default()
    };
    let ansi = tokenize_with("select 'a\\'b'", &opts);
    assert_eq!(
        names(ansi),
        [
            "SELECT",
            "STRING_LITERAL",
            "IDENTIFIER",
            "UNRECOGNIZED",
            "EOF"
        ]
    );
    assert!(doris_parser::parse_with("select 'a\\'b'", &opts).is_err());
}

#[test]
fn find_all_matches_rules_and_alternative_labels() {
    let tree = parse_statement("select 1 + 2").expect("parse");
    let values = tree.find_all("valueExpression");
    assert!(!values.is_empty(), "valueExpression rule must be found");
    let arithmetic = tree.find_all("arithmeticBinary");
    assert!(
        !arithmetic.is_empty(),
        "arithmeticBinary alternative label must be found"
    );
    assert!(
        tree.find_all("notARealRuleName").is_empty(),
        "unknown names must not match"
    );

    // Document order: the first arithmetic node covers the whole expression.
    assert_eq!(arithmetic[0].rule, "valueExpression");
    assert_eq!(arithmetic[0].alt, Some("arithmeticBinary"));
}

#[test]
fn tree_text_child_and_walk() {
    let source = "a + 1";
    let tree = parse_expression(source).expect("parse");
    assert_eq!(tree.rule, "expressionWithEof");
    assert_eq!(tree.text(source), source);

    let walked: Vec<&'static str> = tree.walk().map(|item| item.name()).collect();
    assert_eq!(walked.first().copied(), Some("expressionWithEof"));
    assert!(walked.contains(&"valueExpression"));

    let mut child_count = 0;
    for node in tree.walk().filter_map(|item| item.as_node()) {
        for label in node.labels.keys() {
            child_count += node.children_of(label).len();
        }
    }
    assert!(child_count > 0, "expected at least one labelled child");
}

#[test]
fn parse_rule_entry_points() {
    assert_eq!(
        parse_statement("select 1;").expect("statement").rule,
        "singleStatement"
    );
    assert_eq!(
        parse_expression("1 + 2").expect("expression").rule,
        "expressionWithEof"
    );
    assert_eq!(
        doris_parser::parse_rule("select 1", "statement")
            .expect("rule")
            .rule,
        "statement"
    );
    // `multiStatements` is nullable: the empty program is a valid tree.
    assert_eq!(parse("").expect("empty program").rule, "multiStatements");
    // A trailing keyword is not a statement.
    let err: ParseError = parse("select").expect_err("must fail");
    assert!(!err.expected.is_empty());
}
