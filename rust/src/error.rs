//! Syntax error type shared by the lexer-adjacent public entry points.

use std::error::Error;
use std::fmt;

/// A syntax error with position, expectation set and rule stack.
///
/// Positions are code point based: [`ParseError::offset`] counts code points
/// from the start of the input, [`ParseError::line`] and
/// [`ParseError::column`] are 1-based.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParseError {
    /// Human readable failure description.
    pub message: String,
    /// 1-based line of the failing token (`0` when no token is known).
    pub line: u32,
    /// 1-based column of the failing token (`0` when no token is known).
    pub column: u32,
    /// Code point offset of the failing token.
    pub offset: usize,
    /// Sorted, de-duplicated token display names expected at the failure.
    pub expected: Vec<String>,
    /// Parser rule stack at the furthest failure point, outermost first.
    pub rule_stack: Vec<&'static str>,
}

impl ParseError {
    /// Create an error without position information.
    pub fn new(message: impl Into<String>) -> Self {
        ParseError {
            message: message.into(),
            line: 0,
            column: 0,
            offset: 0,
            expected: Vec::new(),
            rule_stack: Vec::new(),
        }
    }
}

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let location = if self.line != 0 {
            format!("line {}:{}", self.line, self.column)
        } else {
            "input".to_string()
        };
        let expectation = if self.expected.is_empty() {
            String::new()
        } else {
            format!(" expecting {}", self.expected.join(", "))
        };
        write!(f, "syntax error at {location}{expectation}")
    }
}

impl Error for ParseError {}
