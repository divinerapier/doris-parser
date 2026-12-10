//! The statement model: one [`Statement`] per parsed statement.
//!
//! A `Statement` answers the questions an application usually has about a
//! statement: which kind and category it is, where its clauses are, and
//! whether it reads or writes tables.  Relations live in
//! [`super::relations`], SELECT-list items and expressions in
//! [`super::expression`]; this module owns the statement itself, its
//! kind/category classification and its clause/flag accessors.
//!
//! The classification rules are the same ones `python/doris_parser/sql.py`
//! implements, so the three language bindings agree statement for statement.

use super::expression::{compute_columns, ColumnRef};
use super::format::format_sql;
use super::hint::{hints, Hint};
use super::json::Json;
use super::node::Node;
use super::relations::{compute_input_tables, compute_output_tables, compute_tables, TableRef};
use super::text::unquote;
use super::Options;

/// A semantic view of one statement.
///
/// All fields are derived once, when the statement is parsed; [`Statement::node`]
/// keeps the navigable tree around for anything the semantic view does not cover.
#[derive(Debug, Clone)]
pub struct Statement {
    /// The most specific alternative label on the statement spine.
    pub kind: String,
    /// The normalised group derived from the first keyword.
    pub category: String,
    /// `relationPrimary` items, in document order.
    pub tables: Vec<TableRef>,
    /// Tables read by the statement (see the contract's classification table).
    pub input_tables: Vec<TableRef>,
    /// Tables written by the statement (see the contract's classification table).
    pub output_tables: Vec<TableRef>,
    /// Hint statements found in this statement's text.
    pub hints: Vec<Hint>,
    /// CTE names, in document order.
    pub ctes: Vec<String>,
    /// The outermost query's SELECT list.
    pub columns: Vec<ColumnRef>,
    /// Whether a `whereClause` exists.
    pub has_where: bool,
    /// Whether an `aggClause` (GROUP BY) exists.
    pub has_group_by: bool,
    /// Whether a `sortClause` (ORDER BY) exists.
    pub has_order_by: bool,
    /// Whether a `havingClause` exists.
    pub has_having: bool,
    /// Whether a `qualifyClause` exists.
    pub has_qualify: bool,
    /// Whether a `limitClause` exists.
    pub has_limit: bool,
    /// Whether a `joinRelation` exists.
    pub has_join: bool,
    /// The first `whereClause` text.
    pub where_: Option<String>,
    /// The first `aggClause` text.
    pub group_by: Option<String>,
    /// The first `havingClause` text.
    pub having: Option<String>,
    /// The first `qualifyClause` text.
    pub qualify: Option<String>,
    /// The first `limitClause` text.
    pub limit: Option<String>,
    /// The first `sortClause` text.
    pub order_by: Option<String>,
    /// The exact source text of this statement.
    pub sql: String,
    /// `format_sql(&sql, 2)`.
    pub formatted: String,
    /// The navigable wrapper around the statement node.
    pub node: Node,
}

impl Statement {
    pub(crate) fn new(node: Node) -> Statement {
        let sql = node.text();
        let kind = compute_kind(&node);
        let category = compute_category(&sql, &kind);
        let tables = compute_tables(&node);
        let output_tables = compute_output_tables(&node, &kind, &category);
        let input_tables = compute_input_tables(&node, &category, &tables, &output_tables);
        let ctes = compute_ctes(&node);
        let columns = compute_columns(&node);
        let hint_list = hints(&sql, &Options::default());
        let formatted = format_sql(&sql, 2);
        Statement {
            kind,
            category,
            tables,
            input_tables,
            output_tables,
            hints: hint_list,
            ctes,
            columns,
            has_where: !node.find_all("whereClause").is_empty(),
            has_group_by: !node.find_all("aggClause").is_empty(),
            has_order_by: !node.find_all("sortClause").is_empty(),
            has_having: !node.find_all("havingClause").is_empty(),
            has_qualify: !node.find_all("qualifyClause").is_empty(),
            has_limit: !node.find_all("limitClause").is_empty(),
            has_join: !node.find_all("joinRelation").is_empty(),
            where_: clause_text(&node, "whereClause"),
            group_by: clause_text(&node, "aggClause"),
            having: clause_text(&node, "havingClause"),
            qualify: clause_text(&node, "qualifyClause"),
            limit: clause_text(&node, "limitClause"),
            order_by: clause_text(&node, "sortClause"),
            sql,
            formatted,
            node,
        }
    }

    /// The documented `to_dict()` shape, as a JSON value.
    pub fn to_dict(&self) -> Json {
        Json::Object(vec![
            ("kind".to_string(), Json::String(self.kind.clone())),
            ("category".to_string(), Json::String(self.category.clone())),
            (
                "tables".to_string(),
                Json::Array(self.tables.iter().map(|table| table.to_dict()).collect()),
            ),
            (
                "ctes".to_string(),
                Json::Array(self.ctes.iter().cloned().map(Json::String).collect()),
            ),
            (
                "columns".to_string(),
                Json::Array(self.columns.iter().map(|column| column.to_dict()).collect()),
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
// kind and category classification
// ---------------------------------------------------------------------------

/// The most specific alternative label on the statement spine.
fn compute_kind(node: &Node) -> String {
    let kind = node.alt().unwrap_or("");
    if kind != "statementBaseAlias" {
        return kind.to_string();
    }
    let base = node
        .nodes()
        .into_iter()
        .find(|child| child.kind() == "statementBase");
    let Some(base) = base else {
        return kind.to_string();
    };
    let base_alt = base.alt().unwrap_or("");
    if base_alt.ends_with("Alias") {
        return match base.nodes().into_iter().find(|child| child.alt().is_some()) {
            Some(inner) => inner
                .alt()
                .map_or_else(|| base_alt.to_string(), str::to_string),
            None => base_alt.to_string(),
        };
    }
    base_alt.to_string()
}

/// The first whitespace-delimited word of the statement text, as Python's
/// `text.split(None, 1)` yields it (leading whitespace skipped, trailing kept).
fn first_keyword(sql: &str) -> String {
    for chunk in split_whitespace_max_1(sql) {
        let word = chunk.trim_matches(|ch| matches!(ch, '(' | ';' | '`' | '"' | '\''));
        if !word.is_empty() {
            return word.to_uppercase();
        }
    }
    String::new()
}

fn split_whitespace_max_1(text: &str) -> Vec<&str> {
    let mut out = Vec::with_capacity(2);
    let rest = text.trim_start_matches(char::is_whitespace);
    if rest.is_empty() {
        return out;
    }
    match rest.find(char::is_whitespace) {
        Some(index) => {
            out.push(&rest[..index]);
            let tail = rest[index..].trim_start_matches(char::is_whitespace);
            if !tail.is_empty() {
                out.push(tail);
            }
        }
        None => out.push(rest),
    }
    out
}

/// Maps a statement kind that may start with a CTE to its category.
fn cte_category_by_kind(kind: &str) -> Option<&'static str> {
    match kind {
        "insertTable" | "insertIntoTVF" => Some("INSERT"),
        "update" => Some("UPDATE"),
        "delete" => Some("DELETE"),
        "mergeInto" => Some("MERGE"),
        "truncateTable" => Some("TRUNCATE"),
        "copyInto" => Some("COPY"),
        _ => None,
    }
}

/// The normalised category group of one statement.
fn compute_category(sql: &str, kind: &str) -> String {
    let keyword = first_keyword(sql);
    if keyword == "EXPLAIN" {
        return "EXPLAIN".to_string();
    }
    if keyword == "WITH" {
        // a CTE can lead a query or a DML statement; the kind decides.
        return cte_category_by_kind(kind).unwrap_or("SELECT").to_string();
    }
    category_by_keyword(&keyword).to_string()
}

/// The category group of a leading statement keyword.
fn category_by_keyword(keyword: &str) -> &'static str {
    match keyword {
        "SELECT" | "WITH" | "(" => "SELECT",
        "VALUES" => "VALUES",
        "INSERT" => "INSERT",
        "UPDATE" => "UPDATE",
        "DELETE" => "DELETE",
        "MERGE" => "MERGE",
        "COPY" => "COPY",
        "TRUNCATE" => "TRUNCATE",
        "CREATE" => "CREATE",
        "ALTER" => "ALTER",
        "DROP" => "DROP",
        "SHOW" => "SHOW",
        "DESC" | "DESCRIBE" => "DESCRIBE",
        "SET" => "SET",
        "UNSET" => "UNSET",
        "USE" => "USE",
        "LOAD" => "LOAD",
        "EXPORT" => "EXPORT",
        "ADMIN" => "ADMIN",
        "CALL" => "CALL",
        "GRANT" => "GRANT",
        "REVOKE" => "REVOKE",
        "ANALYZE" => "ANALYZE",
        "KILL" => "KILL",
        "REFRESH" => "REFRESH",
        "BACKUP" => "BACKUP",
        "RESTORE" => "RESTORE",
        "BEGIN" | "COMMIT" | "ROLLBACK" | "START" => "TRANSACTION",
        _ => "OTHER",
    }
}

// ---------------------------------------------------------------------------
// CTEs and clauses
// ---------------------------------------------------------------------------

/// The CTE names of the statement, in document order.
fn compute_ctes(node: &Node) -> Vec<String> {
    let mut names = Vec::new();
    for cte in node.find_all("cte") {
        for alias in cte.nodes() {
            if alias.kind() != "aliasQuery" {
                continue;
            }
            if let Some(identifier) = alias
                .nodes()
                .into_iter()
                .find(|child| child.kind() == "identifier")
            {
                names.push(unquote(&identifier.text()));
            }
        }
    }
    names
}

/// The text of the first node of `kind`, when the statement has one.
fn clause_text(node: &Node, kind: &str) -> Option<String> {
    node.find(kind).map(|clause| clause.text())
}
