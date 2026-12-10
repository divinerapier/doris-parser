//! The staged rewrite builder: one parse, many rewrites, one splice.
//!
//! [`rewrite_limit`], [`rewrite_select`] and [`rewrite_where`] each parse their
//! input, so calling them one after another parses the same SQL three times and
//! re-reads the result twice. The builder parses once, collects every edit
//! against that single tree, and applies them in one go:
//!
//! ```
//! use doris_parser::sql;
//!
//! let sql_out = sql::rewrite("select * from t", &sql::Options::default())
//!     .select().allow(&["a", "b"])
//!     .where_().allow(&["a > 0"])
//!     .limit(100).set(None)
//!     .sql()
//!     .unwrap();
//! assert_eq!(sql_out, "select a, b from t where (a > 0) limit 100");
//! ```
//!
//! Passing the wrong stages to the wrong clauses is not a runtime error here:
//! `allow`/`deny` only exist on [`SelectStage`] and [`WhereStage`], and `set`/
//! `min` only on [`LimitStage`], so the compiler enforces the grammar.
//!
//! [`rewrite_limit`]: crate::sql::rewrite_limit
//! [`rewrite_select`]: crate::sql::rewrite_select
//! [`rewrite_where`]: crate::sql::rewrite_where

use crate::sql::node::Node;
use crate::sql::rewrite::single_statement;
use crate::sql::rewrite::{plan_limit, plan_select, plan_where, splice, Edit, RewriteError};
use crate::sql::Options;

/// Tracks which stages have already emitted edits, so entering the same stage
/// twice is an error rather than a silent double rewrite.
#[derive(Debug, Default, Clone, Copy)]
pub struct RewriteConfig {
    has_select: bool,
    has_where: bool,
    has_limit: bool,
}

/// A parsed statement with collected edits; see [`rewrite`].
#[derive(Debug)]
pub struct Rewriter {
    text: String,
    options: Options,
    root: Option<Node>,
    config: RewriteConfig,
    edits: Vec<Edit>,
    planning: Option<RewriteError>,
}

/// Parses `text` once and starts a staged rewrite.
///
/// ```
/// use doris_parser::sql;
///
/// let out = sql::rewrite("select a, b from t", &sql::Options::default())
///     .select().deny(&["b"])
///     .sql()
///     .unwrap();
/// assert_eq!(out, "select a from t");
/// ```
///
/// Parse errors are reported by [`Rewriter::sql`], once.
pub fn rewrite(text: &str, opts: &Options) -> Rewriter {
    let mut rewriter = Rewriter {
        text: text.to_string(),
        options: *opts,
        root: None,
        config: RewriteConfig::default(),
        edits: Vec::new(),
        planning: None,
    };
    match single_statement(text, opts) {
        Ok(statement) => rewriter.root = Some(statement.node),
        Err(error) => rewriter.planning = Some(error),
    }
    rewriter
}

impl Rewriter {
    /// The rewritten SQL, or the first error any stage reported.
    pub fn sql(&self) -> Result<String, RewriteError> {
        if let Some(error) = &self.planning {
            return Err(error.clone());
        }
        Ok(splice(&self.text, &self.edits))
    }

    /// Chooses the select list as the next target.
    pub fn select(&mut self) -> SelectStage<'_> {
        SelectStage { rewriter: self }
    }

    /// Chooses the WHERE clause as the next target.
    pub fn where_(&mut self) -> WhereStage<'_> {
        WhereStage { rewriter: self }
    }

    /// Chooses the LIMIT as the next target; [`LimitStage::set`] and
    /// [`LimitStage::min`] pick the mode.
    pub fn limit(&mut self, value: i64) -> LimitStage<'_> {
        LimitStage {
            rewriter: self,
            value,
        }
    }

    fn plan_select(&mut self, allow: Option<&[&str]>, deny: Option<&[&str]>) -> &mut Rewriter {
        if self.planning.is_some() {
            return self;
        }
        if self.config.has_select {
            self.planning = Some(RewriteError::Invalid(
                "the select list has already been configured".to_string(),
            ));
            return self;
        }
        self.config.has_select = true;
        let Some(root) = self.root.clone() else {
            return self;
        };
        match plan_select(&self.text, &root, allow, deny, false) {
            Ok(edits) => self.edits.extend(edits),
            Err(error) => self.planning = Some(error),
        }
        self
    }

    fn plan_where(&mut self, allow: Option<&[&str]>, deny: Option<&[&str]>) -> &mut Rewriter {
        if self.planning.is_some() {
            return self;
        }
        if self.config.has_where {
            self.planning = Some(RewriteError::Invalid(
                "the where condition has already been configured".to_string(),
            ));
            return self;
        }
        self.config.has_where = true;
        let Some(root) = self.root.clone() else {
            return self;
        };
        match plan_where(&self.text, &self.options, &root, allow, deny, false) {
            Ok(edits) => self.edits.extend(edits),
            Err(error) => self.planning = Some(error),
        }
        self
    }

    fn plan_limit(&mut self, value: i64, offset: Option<i64>, mode: &str) -> &mut Rewriter {
        if self.planning.is_some() {
            return self;
        }
        if self.config.has_limit {
            self.planning = Some(RewriteError::Invalid(
                "the limit has already been configured".to_string(),
            ));
            return self;
        }
        self.config.has_limit = true;
        let Some(root) = self.root.clone() else {
            return self;
        };
        match plan_limit(&self.text, &self.options, &root, value, offset, mode, false) {
            Ok(edits) => self.edits.extend(edits),
            Err(error) => self.planning = Some(error),
        }
        self
    }
}

/// The select list of a statement.
#[derive(Debug)]
pub struct SelectStage<'a> {
    rewriter: &'a mut Rewriter,
}

impl<'a> SelectStage<'a> {
    /// Keeps only the select items whose alias or columns are all in `names`.
    pub fn allow(self, names: &[&str]) -> &'a mut Rewriter {
        self.rewriter.plan_select(Some(names), None)
    }

    /// Drops the select items touching a denied column.
    pub fn deny(self, names: &[&str]) -> &'a mut Rewriter {
        self.rewriter.plan_select(None, Some(names))
    }

    /// The rewritten SQL, or the first error any stage reported.
    pub fn sql(&self) -> Result<String, RewriteError> {
        self.rewriter.sql()
    }
}

/// The WHERE clause of a statement.
///
/// [`allow`](WhereStage::allow) and [`deny`](WhereStage::deny) may be combined,
/// exactly as in [`rewrite_where`](crate::sql::rewrite_where).
#[derive(Debug)]
pub struct WhereStage<'a> {
    rewriter: &'a mut Rewriter,
}

impl<'a> WhereStage<'a> {
    /// OR-s the conditions together and AND-s them into the existing WHERE.
    pub fn allow(self, conditions: &[&str]) -> &'a mut Rewriter {
        self.rewriter.plan_where(Some(conditions), None)
    }

    /// AND-s the negated conditions into the existing WHERE.
    pub fn deny(self, conditions: &[&str]) -> &'a mut Rewriter {
        self.rewriter.plan_where(None, Some(conditions))
    }

    /// The rewritten SQL, or the first error any stage reported.
    pub fn sql(&self) -> Result<String, RewriteError> {
        self.rewriter.sql()
    }
}

/// The LIMIT of a statement; [`set`](LimitStage::set) and
/// [`min`](LimitStage::min) choose the mode.
#[derive(Debug)]
pub struct LimitStage<'a> {
    rewriter: &'a mut Rewriter,
    value: i64,
}

impl<'a> LimitStage<'a> {
    /// Replaces the limit with `value` (and `offset` when given).
    pub fn set(self, offset: Option<i64>) -> &'a mut Rewriter {
        self.rewriter.plan_limit(self.value, offset, "set")
    }

    /// Keeps the smaller of the existing limit and `value`.
    pub fn min(self) -> &'a mut Rewriter {
        self.rewriter.plan_limit(self.value, None, "min")
    }

    /// The rewritten SQL, or the first error any stage reported.
    pub fn sql(&self) -> Result<String, RewriteError> {
        self.rewriter.sql()
    }
}
