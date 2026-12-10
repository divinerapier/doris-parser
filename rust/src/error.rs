//! Error types shared by the public entry points.
//!
//! [`ParseError`] is the syntax error of the lexer/parser.  [`DorisError`] is
//! the common identity it shares with [`crate::sql::RewriteError`], so a caller
//! can keep either behind one `Box<dyn DorisError>` at its boundary.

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

/// Common identity of every error returned by this crate.
///
/// Both [`ParseError`] (syntax errors from parsing) and
/// [`crate::sql::RewriteError`] (rewrite failures) implement this trait, so
/// application code can keep one error type at its boundary instead of matching
/// on every concrete type it calls through:
///
/// ```
/// use doris_parser::{parse, DorisError};
///
/// fn validate(sql: &str) -> Result<(), Box<dyn DorisError>> {
///     parse(sql).map_err(|error| Box::new(error) as Box<dyn DorisError>)?;
///     Ok(())
/// }
///
/// let error = validate("select").expect_err("invalid SQL");
/// assert!(error.to_string().starts_with("syntax error at"));
/// ```
///
/// The trait adds no methods: it only names the family.  `Display`,
/// [`Error::source`] and the concrete variants stay exactly what their own
/// types document, so downcasting a `Box<dyn DorisError>` (via `downcast_ref`)
/// keeps working.  Functions that rewrite SQL prefer their dedicated
/// [`crate::sql::RewriteError`], which is more precise than the boxed trait
/// object; see the [`crate::sql`] module docs for that side.
pub trait DorisError: std::error::Error {}

impl DorisError for ParseError {}
