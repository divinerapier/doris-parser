//! Recursion guard must return ParseError on the default test-thread stack.
//!
//! Do not wrap these cases in a 64 MiB worker: the public API is what must be
//! safe when called from an ordinary thread.

use doris_parser::{parse, parse_with, Options};

fn deeply_nested_parens(depth: usize) -> String {
    format!("select {}1{}", "(".repeat(depth), ")".repeat(depth))
}

#[test]
fn deep_nesting_returns_parse_error_on_default_stack() {
    // Pathological but syntactically nested input. Before the stack-safe
    // guard, debug builds aborted with "fatal runtime error: stack overflow"
    // on the default thread stack when Options::max_depth was still 2500.
    let sql = deeply_nested_parens(4000);
    let err = parse(&sql).expect_err("deep nesting must not succeed");
    assert!(
        err.message.contains("nested too deeply"),
        "unexpected error: {}",
        err.message
    );
}

#[test]
fn explicit_high_max_depth_still_returns_error_not_abort() {
    let sql = deeply_nested_parens(4000);
    let err = parse_with(
        &sql,
        &Options {
            max_depth: 2500,
            ..Default::default()
        },
    )
    .expect_err("deep nesting must not succeed");
    assert!(
        err.message.contains("nested too deeply"),
        "unexpected error: {}",
        err.message
    );
}

#[test]
fn moderate_nesting_still_parses() {
    let sql = deeply_nested_parens(40);
    parse(&sql).expect("moderate nesting must parse with defaults");
}
