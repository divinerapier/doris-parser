//! Token-based, clause-per-line SQL formatter.
//!
//! `format_sql` only normalises whitespace: keyword case is preserved and
//! expressions are not reordered.  Line breaks are inserted before clause
//! keywords, indented by the current parenthesis depth.

use crate::Token;

/// Keywords that start a new line (uppercase comparison).
const BREAK_BEFORE: [&str; 17] = [
    "SELECT",
    "FROM",
    "WHERE",
    "GROUP",
    "HAVING",
    "QUALIFY",
    "ORDER",
    "LIMIT",
    "OFFSET",
    "UNION",
    "INTERSECT",
    "EXCEPT",
    "JOIN",
    "ON",
    "VALUES",
    "SET",
    "WITH",
];

/// Tokens that never get a space before them.
const NO_SPACE_BEFORE: [&str; 5] = [",", ")", ";", "]", "."];

/// Tokens that never get a space after them.
const NO_SPACE_AFTER: [&str; 3] = ["(", "[", "."];

/// Format `text` using `indent` spaces per parenthesis level.
///
/// The token stream is the low-level lexer's default + comment channels with
/// whitespace skipped; empty input returns an empty string.
pub fn format_sql(text: &str, indent: usize) -> String {
    let tokens = crate::tokenize_with(text, &crate::Options::default());
    let kept: Vec<&Token> = tokens.iter().filter(|token| keep(token)).collect();
    format_tokens(&kept, indent)
}

fn keep(token: &Token) -> bool {
    if token.kind == 0 {
        return false;
    }
    token.channel == 0 || (matches!(token.channel, 1 | 2) && token.name != "WS")
}

fn format_tokens(tokens: &[&Token], indent: usize) -> String {
    let mut out = String::new();
    let mut depth = 0usize;
    let mut previous: Option<&str> = None;
    for token in tokens {
        let text = token.text.as_str();
        match previous {
            None => out.push_str(text),
            Some(prev) => {
                let upper = text.to_uppercase();
                if BREAK_BEFORE.contains(&upper.as_str()) && !NO_SPACE_AFTER.contains(&prev) {
                    out.push('\n');
                    for _ in 0..indent.saturating_mul(depth) {
                        out.push(' ');
                    }
                    out.push_str(text);
                } else if NO_SPACE_BEFORE.contains(&text) || NO_SPACE_AFTER.contains(&prev) {
                    out.push_str(text);
                } else {
                    out.push(' ');
                    out.push_str(text);
                }
            }
        }
        if matches!(text, "(" | "[") {
            depth += 1;
        } else if matches!(text, ")" | "]") {
            depth = depth.saturating_sub(1);
        }
        previous = Some(text);
    }
    out
}
