//! A dependency-free Apache Doris SQL parser.
//!
//! The parser is generated from the Apache Doris Nereids grammar
//! (`grammar/DorisLexer.g4` / `grammar/DorisParser.g4`) by
//! `tools/doris_grammar`; this crate is the Rust runtime for the resulting
//! tables.  It is a faithful port of the Python reference implementation and
//! produces byte identical canonical s-expressions.
//!
//! ```
//! let tree = doris_parser::parse("SELECT a, count(*) FROM t WHERE b > 1").unwrap();
//! assert_eq!(tree.rule, "multiStatements");
//! assert_eq!(tree.find_all("querySpecification").len(), 1);
//! ```
//!
//! Use [`tokenize`] to run only the lexer, [`parse`] for the default
//! multi-statement entry point, [`parse_rule`] for any grammar rule, and
//! [`parse_statement`] / [`parse_expression`] for the common single constructs.
//!
//! # Errors
//!
//! Syntax errors are [`ParseError`].  Rewrite failures in the high-level API
//! are [`sql::RewriteError`].  Both implement [`DorisError`], the trait to use
//! when a function may fail either way:
//!
//! ```
//! use doris_parser::{parse, DorisError};
//!
//! fn validate(sql: &str) -> Result<(), Box<dyn DorisError>> {
//!     parse(sql).map_err(|error| Box::new(error) as Box<dyn DorisError>)?;
//!     Ok(())
//! }
//! assert!(validate("select 1").is_ok());
//! ```
//!
//! All offsets exposed by this crate are **code point** offsets, matching the
//! Python and Go runtimes.

#![forbid(unsafe_code)]
#![warn(missing_docs)]

mod error;
mod lexer;
mod parser;
mod tables;
// `tables_gen.rs` is generated code that refers to the table item types by
// bare name, so it is included into a module scope that imports them.  The
// generated file itself is never edited.
mod tables_gen {
    use crate::tables::{AltEntry, Automaton, ChoiceEntry, RuleMeta, SpecialRule, TokenCommand};

    include!("tables_gen.rs");
}
mod tree;

pub mod sql;

pub use error::{DorisError, ParseError, MAX_EXPECTED_IN_MESSAGE};
pub use tree::{Child, Node, Token, Walk, WalkItem};

/// Parser and lexer options.
#[derive(Debug, Clone)]
pub struct Options {
    /// Entry rule for [`parse`] / [`parse_with`]; defaults to
    /// `"multiStatements"`.
    pub entry: &'static str,
    /// Value of the `ansiSQLSyntax` parser predicate.
    pub ansi_sql_syntax: bool,
    /// Select the `NO_BACKSLASH_ESCAPES` string-literal lexer variant.
    pub no_backslash_escapes: bool,
    /// Disable keyword case folding (English keywords become case sensitive).
    pub case_sensitive: bool,
    /// Recursion guard for nested rules.
    ///
    /// Exceeding the budget returns a [`ParseError`] (`expression is nested
    /// too deeply`). The runtime never aborts the process for over-deep input:
    /// on a typical thread stack the first attempt is capped at a stack-safe
    /// depth, and a higher requested budget is retried on a sized worker.
    pub max_depth: usize,
    /// Optional instruction budget; `None` means unlimited.
    pub max_steps: Option<usize>,
}

impl Default for Options {
    fn default() -> Self {
        Options {
            entry: "multiStatements",
            ansi_sql_syntax: false,
            no_backslash_escapes: false,
            case_sensitive: false,
            max_depth: 2500,
            max_steps: None,
        }
    }
}

fn lex(sql: &str, options: &Options) -> Vec<Token> {
    lexer::lex(sql, !options.case_sensitive, options.no_backslash_escapes)
}

/// Tokenize `sql` with the default options.
///
/// Hidden tokens (whitespace and comments) are included; the parser itself
/// only consumes channel `0`.
pub fn tokenize(sql: &str) -> Vec<Token> {
    tokenize_with(sql, &Options::default())
}

/// Tokenize `sql` with explicit options.
///
/// Hidden tokens are included; filter on [`Token::channel`] to keep only the
/// default channel.
pub fn tokenize_with(sql: &str, options: &Options) -> Vec<Token> {
    lex(sql, options)
}

/// Parse `sql` with the default options (`multiStatements` entry rule).
pub fn parse(sql: &str) -> Result<Node, ParseError> {
    parse_with(sql, &Options::default())
}

/// Parse `sql` with explicit options, starting from [`Options::entry`].
pub fn parse_with(sql: &str, options: &Options) -> Result<Node, ParseError> {
    let tokens = lex(sql, options);
    parser::parse(tokens, options, options.entry)
}

/// Parse `sql` starting from an explicit parser rule, for example
/// `"statement"`, `"query"` or `"expressionWithEof"`.
pub fn parse_rule(sql: &str, rule: &str) -> Result<Node, ParseError> {
    let options = Options::default();
    let tokens = lex(sql, &options);
    parser::parse(tokens, &options, rule)
}

/// Parse exactly one (optionally trailing `;`) statement.
pub fn parse_statement(sql: &str) -> Result<Node, ParseError> {
    parse_rule(sql, "singleStatement")
}

/// Parse a standalone expression such as `a + 1 * f(b)`.
pub fn parse_expression(sql: &str) -> Result<Node, ParseError> {
    parse_rule(sql, "expressionWithEof")
}
