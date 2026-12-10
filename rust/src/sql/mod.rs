//! High-level, sqlglot-style SQL API.
//!
//! This module is the ergonomic layer built on top of the low-level runtime
//! (lexer, parser VM, raw parse tree).  It answers the questions an application
//! usually has: which statement is this, which tables it reads and writes, which
//! CTEs and columns it touches, where are its clauses, what does it look like
//! formatted, how is a script split into statements, which hints
//! (`/*+ ... */`) does it carry, and how to rewrite its `LIMIT`, select list or
//! `WHERE`.
//!
//! ```
//! use doris_parser::sql::{parse_one, Options};
//!
//! let statement = parse_one("select /*+ SET_VAR(a=1) */ a.k from db.t a limit 10", &Options::default())
//!     .expect("statement");
//! assert_eq!(statement.category, "SELECT");
//! let table = &statement.tables[0];
//! assert_eq!(
//!     (table.database.as_deref(), table.name.as_deref(), table.alias.as_deref()),
//!     (Some("db"), Some("t"), Some("a"))
//! );
//! assert_eq!(statement.limit.as_deref(), Some("limit 10"));
//! assert_eq!(statement.input_tables.len(), 1);
//! assert_eq!(statement.hints[0].name, "SET_VAR");
//! ```
//!
//! The low-level API (`parse`, `parse_with`, `tokenize`, the raw [`crate::Node`])
//! stays in the crate root and is not affected by anything here.
//!
//! # API index
//!
//! The API is grouped by concern; every item below is re-exported from this
//! module, so `doris_parser::sql::{...}` is the only path an application needs.
//!
//! ## Parsing
//!
//! - [`Options`] — lexer/parser switches shared by every entry point.
//! - [`parse`] — parse a script into `Vec<Statement>`.
//! - [`parse_one`] — parse exactly one statement.
//! - [`parse_expression`] — parse a standalone [`Expression`].
//!
//! ## Statement model
//!
//! - [`Statement`] — kind, category, clauses/flags, CTEs, hints, tables and
//!   columns of one statement.
//! - [`TableRef`] — one `FROM`/`JOIN` relation, plus the `input_tables` /
//!   `output_tables` read/write split.
//! - [`ColumnRef`] — one item of the outermost SELECT list.
//! - [`Expression`] — a standalone expression and its column references.
//! - [`Json`] — the value behind every `to_dict()` / `to_json` /
//!   `to_json_pretty` method of the model.
//!
//! ## Navigation
//!
//! - [`Node`] — a cheap, parent-aware view of one parse tree node.
//! - [`Child`] — a node-or-token child of a [`Node`].
//!
//! ## Text helpers
//!
//! - [`split_sql`] — split a script on top-level semicolons (lexer only).
//! - [`format_sql`] — clause-per-line whitespace normalisation.
//!
//! ## Hints
//!
//! - [`Hint`] — one hint statement, with [`HintAssignment`] entries for its
//!   `key=value` arguments.
//! - [`hints`] / [`hint_value`] — read hints without editing the SQL.
//! - [`set_hint`] / [`set_hint_value`] / [`remove_hint`] / [`clear_hints`] —
//!   text-preserving hint edits.
//!
//! ## Rewriting
//!
//! - [`rewrite_limit`] — set or shrink a `LIMIT`.
//! - [`rewrite_select`] — filter a select list by column permissions.
//! - [`rewrite_where`] — AND a row-permission predicate into `WHERE`.
//!
//! ## Errors
//!
//! Syntax failures are [`crate::ParseError`].  Rewrite helpers return the more
//! precise [`RewriteError`], which keeps the parse error as its
//! [`std::error::Error::source`]:
//!
//! ```
//! use doris_parser::sql::{rewrite_limit, Options, RewriteError};
//!
//! let result: Result<String, RewriteError> = rewrite_limit(
//!     "select * from t limit 10",
//!     5,
//!     None,
//!     "set",
//!     false,
//!     &Options::default(),
//! );
//! assert_eq!(result.unwrap(), "select * from t limit 5");
//! ```
//!
//! Both types implement [`DorisError`], the common identity to use when one
//! function may fail either way:
//!
//! ```
//! use doris_parser::sql::{parse_one, Options};
//! use doris_parser::DorisError;
//!
//! fn first_statement(sql: &str) -> Result<String, Box<dyn DorisError>> {
//!     let statement = parse_one(sql, &Options::default())
//!         .map_err(|error| Box::new(error) as Box<dyn DorisError>)?;
//!     Ok(statement.sql)
//! }
//! assert_eq!(first_statement("select 1").unwrap(), "select 1");
//! ```
//!
//! # Ownership model
//!
//! Each parsed statement (or expression) owns an immutable snapshot of its
//! subtree: the low-level [`crate::Node`] plus an `Rc` to the source text, shared
//! by every [`Node`] of that snapshot.  A [`Node`] is just that `Rc` plus the
//! child-index path from the snapshot root, so cloning and comparing nodes is
//! cheap and parent links need no `Weak` pointers or interior mutability.

mod expression;
mod format;
mod hint;
mod json;
mod node;
mod query;
mod relations;
mod rewrite;
mod rewriter;
mod split;
mod statement;
mod text;

pub use crate::DorisError;
pub use expression::{ColumnRef, Expression};
pub use format::format_sql;
pub use hint::{
    clear_hints, hint_value, hints, remove_hint, set_hint, set_hint_value, Hint, HintAssignment,
};
pub use json::Json;
pub use node::{Child, Node};
pub use query::Query;
pub use relations::TableRef;
pub use rewrite::{rewrite_limit, rewrite_select, rewrite_where, RewriteError};
pub use rewriter::{rewrite, LimitStage, RewriteConfig, Rewriter, SelectStage, WhereStage};
pub use split::split_sql;
pub use statement::Statement;

use std::rc::Rc;

use crate::tree::Child as RawChild;
use crate::{ParseError, Token};

use self::node::Source;

/// Options accepted by the high-level entry points.
///
/// The defaults match the low-level [`crate::Options`]: case-insensitive
/// keywords, backslash escapes enabled and the non-ANSI grammar variant.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Options {
    /// Value of the `ansiSQLSyntax` parser predicate.
    pub ansi_sql_syntax: bool,
    /// Disable backslash escapes inside string literals.
    pub no_backslash_escapes: bool,
    /// Make keywords case sensitive.
    pub case_sensitive: bool,
}

fn raw_options(opts: &Options, entry: &'static str) -> crate::Options {
    crate::Options {
        entry,
        ansi_sql_syntax: opts.ansi_sql_syntax,
        no_backslash_escapes: opts.no_backslash_escapes,
        case_sensitive: opts.case_sensitive,
        ..crate::Options::default()
    }
}

/// Tokenize `text` for the text-level operations (`split_sql` and hints).
///
/// Only the lexer options matter here; the parse entry rule is irrelevant.
pub(crate) fn lex_tokens(text: &str, opts: &Options) -> Vec<Token> {
    crate::tokenize_with(text, &raw_options(opts, "multiStatements"))
}

/// Parse every statement of `text`, in order.
///
/// Empty input, or input that only contains semicolons, yields an empty list.
///
/// ```
/// use doris_parser::sql::{parse, Options};
///
/// let statements = parse("select 1; select 2", &Options::default()).unwrap();
/// assert_eq!(statements.len(), 2);
/// ```
pub fn parse(text: &str, opts: &Options) -> Result<Vec<Statement>, ParseError> {
    let tree = crate::parse_with(text, &raw_options(opts, "multiStatements"))?;
    let source = Rc::new(Source::new(text));
    let mut out = Vec::new();
    for child in tree.children {
        if let RawChild::Node(node) = child {
            if node.rule == "statement" {
                out.push(Statement::new(Node::new(*node, Rc::clone(&source))));
            }
        }
    }
    Ok(out)
}

/// Parse exactly one statement; fail on zero or several.
///
/// The failure message is `expected exactly one statement, found N`.
pub fn parse_one(text: &str, opts: &Options) -> Result<Statement, ParseError> {
    let statements = parse(text, opts)?;
    if statements.len() != 1 {
        return Err(ParseError {
            message: format!("expected exactly one statement, found {}", statements.len()),
            line: 1,
            column: 1,
            offset: 0,
            expected: Vec::new(),
            rule_stack: Vec::new(),
        });
    }
    Ok(statements.into_iter().next().expect("length checked"))
}

/// Parse a standalone expression such as `a + 1`.
pub fn parse_expression(text: &str, opts: &Options) -> Result<Expression, ParseError> {
    let tree = crate::parse_with(text, &raw_options(opts, "expressionWithEof"))?;
    let source = Rc::new(Source::new(text));
    let mut found = None;
    for child in tree.children {
        if let RawChild::Node(node) = child {
            if node.rule == "expression" {
                found = Some(*node);
                break;
            }
        }
    }
    match found {
        Some(node) => Ok(Expression::new(Node::new(node, source))),
        None => Err(ParseError {
            message: "expected an expression".to_string(),
            line: 1,
            column: 1,
            offset: 0,
            expected: Vec::new(),
            rule_stack: Vec::new(),
        }),
    }
}
