//! Statement splitting driven by the lexer only.
//!
//! [`split_sql`] never parses SQL: it splits a script on **top-level**
//! semicolons (a `;` inside a string, a quoted identifier, a comment or a
//! parenthesis does not split), trims every piece, drops the trailing
//! semicolon and drops pieces without any default-channel token.

use super::text::{chars, slice};
use super::Options;

/// Split `text` into statements, on top-level semicolons only.
///
/// ```
/// use doris_parser::sql::{split_sql, Options};
///
/// assert_eq!(split_sql("select 1; select 2;", &Options::default()), ["select 1", "select 2"]);
/// assert!(split_sql("", &Options::default()).is_empty());
/// ```
pub fn split_sql(text: &str, opts: &Options) -> Vec<String> {
    let tokens = super::lex_tokens(text, opts);
    let chars = chars(text);
    let mut parts = Vec::new();
    let mut start = 0usize;
    let mut depth = 0usize;
    let mut seen_token = false;
    for token in &tokens {
        if token.kind == 0 {
            break;
        }
        if token.channel != 0 {
            continue;
        }
        if token.text == "(" || token.text == "[" {
            depth += 1;
        } else if token.text == ")" || token.text == "]" {
            depth = depth.saturating_sub(1);
        } else if token.text == ";" && depth == 0 {
            if seen_token {
                let piece = slice(&chars, start, token.start);
                let piece = piece.trim();
                if !piece.is_empty() {
                    parts.push(piece.to_string());
                }
            }
            start = token.end();
            seen_token = false;
            continue;
        }
        seen_token = true;
    }
    if seen_token {
        let piece = slice(&chars, start, chars.len());
        let piece = piece.trim();
        if !piece.is_empty() {
            parts.push(piece.to_string());
        }
    }
    parts
}
