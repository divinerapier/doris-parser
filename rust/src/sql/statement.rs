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
use super::query::Query;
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
    /// The query-block view: which clause the statement itself owns, and the
    /// subqueries it contains.
    pub query: Query,
    /// Whether this statement owns a `whereClause`. A clause inside a subquery
    /// or CTE does not count; use [`Query::subqueries`] to reach it.
    pub has_where: bool,
    /// Whether this statement owns an `aggClause` (GROUP BY).
    pub has_group_by: bool,
    /// Whether this statement owns a `sortClause` (ORDER BY). A `sortClause`
    /// inside `OVER (...)` belongs to the window and never counts.
    pub has_order_by: bool,
    /// Whether this statement owns a `havingClause`.
    pub has_having: bool,
    /// Whether this statement owns a `qualifyClause`.
    pub has_qualify: bool,
    /// Whether this statement owns a `limitClause`.
    pub has_limit: bool,
    /// Whether a `joinRelation` exists anywhere.
    pub has_join: bool,
    /// This statement's own `whereClause` text.
    pub where_: Option<String>,
    /// This statement's own `aggClause` text.
    pub group_by: Option<String>,
    /// This statement's own `havingClause` text.
    pub having: Option<String>,
    /// This statement's own `qualifyClause` text.
    pub qualify: Option<String>,
    /// This statement's own `limitClause` text.
    pub limit: Option<String>,
    /// This statement's own `sortClause` text.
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
        let query = Query::new(&node);
        Statement {
            kind,
            category,
            tables,
            input_tables,
            output_tables,
            hints: hint_list,
            ctes,
            columns,
            // The flags are views over the clause texts, exactly as in the
            // Python and Go ports: one piece of state, two ways to ask.
            has_where: query.where_().is_some(),
            has_group_by: query.group_by().is_some(),
            has_order_by: query.order_by().is_some(),
            has_having: query.having().is_some(),
            has_qualify: query.qualify().is_some(),
            has_limit: query.limit().is_some(),
            has_join: !node.find_all("joinRelation").is_empty(),
            where_: query.where_(),
            group_by: query.group_by(),
            having: query.having(),
            qualify: query.qualify(),
            limit: query.limit(),
            order_by: query.order_by(),
            query,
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
