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

/// How many expected token names [`ParseError`]'s `Display` prints before it
/// summarises the rest as `(+N more)`.
///
/// The cap keeps the message readable: a failure inside a statement can expect
/// several hundred tokens.  It matches `ParseError.MAX_EXPECTED_IN_MESSAGE` in
/// the Python reference and `MaxExpectedInMessage` in the Go port, so all three
/// render the same text.
pub const MAX_EXPECTED_IN_MESSAGE: usize = 12;

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let location = if self.line != 0 {
            format!("line {}:{}", self.line, self.column)
        } else {
            "input".to_string()
        };
        write!(f, "syntax error at {location}: {}", self.message)?;
        if !self.expected.is_empty() {
            let shown = self.expected.len().min(MAX_EXPECTED_IN_MESSAGE);
            write!(f, " expecting {}", self.expected[..shown].join(", "))?;
            let hidden = self.expected.len() - shown;
            if hidden > 0 {
                write!(f, " (+{hidden} more)")?;
            }
        }
        Ok(())
    }
}

/// Render `value` the way Python's `repr` quotes a string, so that a message
/// carrying token text reads the same in all three runtimes.
///
/// Single quotes are preferred; double quotes are used when the value contains
/// a single quote and no double quote, which is what `repr` does.  Backslashes,
/// the chosen quote and the common control characters are escaped, and any
/// other non-printable character becomes a `\xNN`, `\uNNNN` or `\UNNNNNNNN`
/// escape.
pub(crate) fn py_repr(value: &str) -> String {
    let mut quote = '\'';
    if value.contains('\'') && !value.contains('"') {
        quote = '"';
    }
    let mut out = String::with_capacity(value.len() + 2);
    out.push(quote);
    for ch in value.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if !is_printable(c) => {
                let code = c as u32;
                if code <= 0xFF {
                    out.push_str(&format!("\\x{code:02x}"));
                } else if code <= 0xFFFF {
                    out.push_str(&format!("\\u{code:04x}"));
                } else {
                    out.push_str(&format!("\\U{code:08x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// Whether `ch` is a printable character, mirroring Go's
/// `strconv.IsPrint`: control, format and unassigned characters are not.
fn is_printable(ch: char) -> bool {
    if ch.is_control() {
        return false;
    }
    // Unassigned code points and the format/surrogate categories have no glyph;
    // `char` cannot hold surrogates, so only the remaining non-printing ranges
    // need excluding.
    !matches!(ch as u32,
        0x00AD
        | 0x0600..=0x0605
        | 0x061C
        | 0x06DD
        | 0x070F
        | 0x0890..=0x0891
        | 0x08E2
        | 0x180E
        | 0x200B..=0x200F
        | 0x202A..=0x202E
        | 0x2060..=0x2064
        | 0x2066..=0x206F
        | 0xFEFF
        | 0xFFF9..=0xFFFB
        | 0x110BD
        | 0x110CD
        | 0x13430..=0x1343F
        | 0x1BCA0..=0x1BCA3
        | 0x1D173..=0x1D17A
        | 0xE0000..=0xE0FFF
    )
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
