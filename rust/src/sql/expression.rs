//! SELECT-list items and standalone expression views.
//!
//! A [`ColumnRef`] is one item of a statement's outermost SELECT list, while an
//! [`Expression`] wraps a standalone expression together with the column
//! references it mentions.  Both are derived from [`Node`] navigation only, so
//! they agree with the Python and Go runtimes.
//!
//! ```
//! use doris_parser::sql::{parse_expression, Options};
//!
//! let expression = parse_expression("a + b * 2", &Options::default()).unwrap();
//! assert_eq!(expression.columns, ["a", "b"]);
//! assert_eq!(expression.sql, "a + b * 2");
//! ```

use super::json::{optional_text, Json};
use super::node::{Child, Node};
use super::text::unquote;

/// One item of a SELECT list.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct ColumnRef {
    /// The alias when present, otherwise the expression text.
    pub name: String,
    /// The `AS` alias, unquoted.
    pub alias: Option<String>,
    /// The exact source text of the whole `namedExpression`.
    pub text: String,
}

impl ColumnRef {
    /// The `to_dict()` shape of one select item.
    pub(crate) fn to_dict(&self) -> Json {
        Json::Object(vec![
            ("name".to_string(), Json::String(self.name.clone())),
            ("alias".to_string(), optional_text(&self.alias)),
            ("text".to_string(), Json::String(self.text.clone())),
        ])
    }
}

/// A semantic view of a standalone expression.
#[derive(Debug, Clone)]
pub struct Expression {
    /// Outermost column references, in document order (not de-duplicated).
    pub columns: Vec<String>,
    /// The exact source text of the expression.
    pub sql: String,
    /// The navigable wrapper around the `expression` node.
    pub node: Node,
}

impl Expression {
    pub(crate) fn new(node: Node) -> Expression {
        let sql = node.text();
        let columns = collect_columns(&node);
        Expression { columns, sql, node }
    }

    /// Whether `name` equals the expression root's rule name or alt label.
    pub fn is_kind(&self, name: &str) -> bool {
        self.node.is_kind(name)
    }

    /// The first node matching a rule name or alternative label.
    pub fn find(&self, name: &str) -> Option<Node> {
        self.node.find(name)
    }

    /// Every node matching a rule name or alternative label.
    pub fn find_all(&self, name: &str) -> Vec<Node> {
        self.node.find_all(name)
    }

    /// Pre-order traversal of the expression subtree.
    pub fn walk(&self) -> Vec<Node> {
        self.node.walk()
    }

    /// Alias of [`Expression::walk`], mirroring sqlglot's `dfs()` spelling.
    pub fn dfs(&self) -> Vec<Node> {
        self.node.walk()
    }

    /// The parent chain of the expression root (always empty).
    pub fn ancestors(&self) -> Vec<Node> {
        self.node.ancestors()
    }

    /// The direct child attached to an element label of the expression root.
    pub fn arg(&self, label: &str) -> Option<Child> {
        self.node.arg(label)
    }

    /// Every direct child attached to an element label of the expression root.
    pub fn args(&self, label: &str) -> Vec<Child> {
        self.node.args(label)
    }

    /// The documented `to_dict()` shape, as a JSON value.
    pub fn to_dict(&self) -> Json {
        Json::Object(vec![
            (
                "columns".to_string(),
                Json::Array(self.columns.iter().cloned().map(Json::String).collect()),
            ),
            ("node".to_string(), self.node.to_dict()),
        ])
    }

    /// The `to_dict()` shape rendered as compact JSON.
    pub fn to_json(&self) -> String {
        self.to_dict().to_json()
    }

    /// The `to_dict()` shape rendered with `indent` spaces per nesting level.
    pub fn to_json_pretty(&self, indent: usize) -> String {
        self.to_dict().to_json_pretty(indent)
    }
}

// ---------------------------------------------------------------------------
// semantic helpers
// ---------------------------------------------------------------------------

/// The outermost query's SELECT list items, in document order.
///
/// Only the shallowest `selectClause` nodes contribute, so CTEs and subqueries
/// are excluded while every branch of a `UNION` is included.
pub(crate) fn compute_columns(node: &Node) -> Vec<ColumnRef> {
    let select_clauses = node.find_all("selectClause");
    if select_clauses.is_empty() {
        return Vec::new();
    }
    // Only the outermost query's select list: a CTE or a subquery has a deeper
    // `selectClause`.  Every clause at that depth is used so that
    // `SELECT ... UNION SELECT ...` reports both sides.
    let depths: Vec<(usize, Node)> = select_clauses
        .into_iter()
        .map(|clause| (clause.ancestors().len(), clause))
        .collect();
    let min_depth = depths.iter().map(|(depth, _)| *depth).min().unwrap_or(0);
    let chosen: std::collections::HashSet<(usize, usize)> = depths
        .iter()
        .filter(|(depth, _)| *depth == min_depth)
        .map(|(_, clause)| (clause.start(), clause.end()))
        .collect();
    // A scalar subquery or a `* except (...)` list nests its own
    // namedExpression; only top-level items of the chosen clauses count.
    let mut named_nodes = Vec::new();
    for named in node.find_all("namedExpression") {
        if named
            .ancestors()
            .iter()
            .any(|ancestor| ancestor.kind() == "namedExpression")
        {
            continue;
        }
        let owner = named
            .ancestors()
            .into_iter()
            .find(|ancestor| ancestor.kind() == "selectClause");
        match owner {
            Some(clause) if chosen.contains(&(clause.start(), clause.end())) => {
                named_nodes.push(named)
            }
            _ => {}
        }
    }
    let mut out = Vec::with_capacity(named_nodes.len());
    for named in named_nodes {
        let alias_child = named
            .nodes()
            .into_iter()
            .find(|child| child.kind() == "identifierOrText");
        let expression_child = named
            .nodes()
            .into_iter()
            .find(|child| child.kind() == "expression");
        let alias = alias_child.map(|child| unquote(&child.text()));
        let name = match &alias {
            Some(alias) => alias.clone(),
            None => match &expression_child {
                Some(expression) => expression.text().trim().to_string(),
                None => named.text().trim().to_string(),
            },
        };
        out.push(ColumnRef {
            name,
            alias,
            text: named.text(),
        });
    }
    out
}

/// Outermost column references of one expression subtree, in document order.
pub(crate) fn collect_columns(node: &Node) -> Vec<String> {
    // The grammar represents `a.k` as `primaryExpression:dereference` around
    // `primaryExpression:columnReference` nodes, so only the outermost
    // dereference/columnReference of a chain is reported.
    let mut out = Vec::new();
    for candidate in node.walk() {
        if candidate.kind() != "primaryExpression" {
            continue;
        }
        if !matches!(
            candidate.alt(),
            Some("columnReference") | Some("dereference")
        ) {
            continue;
        }
        if let Some(parent) = candidate.parent() {
            if parent.kind() == "primaryExpression"
                && matches!(parent.alt(), Some("columnReference") | Some("dereference"))
            {
                continue;
            }
        }
        out.push(candidate.text());
    }
    out
}
