//! Statement and expression views over the low-level parse tree.
//!
//! Everything here is derived from [`Node`] navigation: the same rules that
//! `python/doris_parser/sql.py` implements, so the three language bindings agree
//! statement for statement.

use super::format::format_sql;
use super::hint::{hints, Hint};
use super::json::Json;
use super::node::{Child, Node};
use super::text::unquote;
use super::Options;

/// Statement kinds whose `name`/`table` labels do not denote a table.
const NON_TABLE_KINDS: [&str; 12] = [
    "Database",
    "Catalog",
    "Role",
    "Policy",
    "Job",
    "Function",
    "Resource",
    "Repository",
    "Integration",
    "Stage",
    "Branch",
    "Cluster",
];

/// One relation of the FROM/JOIN list (or of the whole query).
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct TableRef {
    /// `table`, `table_function`, `subquery`, `relation_list` or `unnest`.
    pub kind: String,
    /// Catalog part of a `table` relation.
    pub catalog: Option<String>,
    /// Database part of a `table` relation.
    pub database: Option<String>,
    /// Relation name (`None` for subqueries, relation lists and unnest).
    pub name: Option<String>,
    /// Table alias, without the leading `AS` and without quotes.
    pub alias: Option<String>,
    /// The exact source text of the `relationPrimary` node.
    pub text: String,
}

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
                Json::Array(
                    self.tables
                        .iter()
                        .map(|table| {
                            Json::Object(vec![
                                ("kind".to_string(), Json::String(table.kind.clone())),
                                ("catalog".to_string(), optional_text(&table.catalog)),
                                ("database".to_string(), optional_text(&table.database)),
                                ("name".to_string(), optional_text(&table.name)),
                                ("alias".to_string(), optional_text(&table.alias)),
                                ("text".to_string(), Json::String(table.text.clone())),
                            ])
                        })
                        .collect(),
                ),
            ),
            (
                "ctes".to_string(),
                Json::Array(self.ctes.iter().cloned().map(Json::String).collect()),
            ),
            (
                "columns".to_string(),
                Json::Array(
                    self.columns
                        .iter()
                        .map(|column| {
                            Json::Object(vec![
                                ("name".to_string(), Json::String(column.name.clone())),
                                ("alias".to_string(), optional_text(&column.alias)),
                                ("text".to_string(), Json::String(column.text.clone())),
                            ])
                        })
                        .collect(),
                ),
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

fn optional_text(value: &Option<String>) -> Json {
    match value {
        Some(text) => Json::String(text.clone()),
        None => Json::Null,
    }
}

// ---------------------------------------------------------------------------
// semantic helpers
// ---------------------------------------------------------------------------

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

fn compute_tables(node: &Node) -> Vec<TableRef> {
    let mut out = Vec::new();
    for relation in node.find_all("relationPrimary") {
        let alias = relation_alias(&relation);
        let text = relation.text();
        match relation.alt() {
            Some("tableName") => {
                let parts: Vec<String> = relation
                    .nodes()
                    .into_iter()
                    .find(|child| child.kind() == "multipartIdentifier")
                    .map(|identifier| {
                        identifier
                            .nodes()
                            .into_iter()
                            .filter(|child| child.kind() == "errorCapturingIdentifier")
                            .map(|child| unquote(&child.text()))
                            .collect()
                    })
                    .unwrap_or_default();
                let mut table = TableRef {
                    kind: "table".to_string(),
                    text,
                    ..TableRef::default()
                };
                match parts.len() {
                    0 => {}
                    1 => table.name = Some(parts[0].clone()),
                    2 => {
                        table.database = Some(parts[0].clone());
                        table.name = Some(parts[1].clone());
                    }
                    len => {
                        table.catalog = Some(parts[len - 3].clone());
                        table.database = Some(parts[len - 2].clone());
                        table.name = Some(parts[len - 1].clone());
                    }
                }
                table.alias = alias;
                out.push(table);
            }
            Some("tableValuedFunction") => {
                let name = relation
                    .nodes()
                    .into_iter()
                    .find(|child| child.kind() == "identifier")
                    .map(|child| unquote(&child.text()));
                out.push(TableRef {
                    kind: "table_function".to_string(),
                    catalog: None,
                    database: None,
                    name,
                    alias,
                    text,
                });
            }
            Some("aliasedQuery") => out.push(TableRef {
                kind: "subquery".to_string(),
                catalog: None,
                database: None,
                name: None,
                alias,
                text,
            }),
            Some("relationList") => out.push(TableRef {
                kind: "relation_list".to_string(),
                catalog: None,
                database: None,
                name: None,
                alias: None,
                text,
            }),
            Some("unnestFunction") => out.push(TableRef {
                kind: "unnest".to_string(),
                catalog: None,
                database: None,
                name: None,
                alias,
                text,
            }),
            _ => {}
        }
    }
    out
}

fn relation_alias(relation: &Node) -> Option<String> {
    let alias = relation
        .nodes()
        .into_iter()
        .find(|child| child.kind() == "tableAlias")?;
    let text = alias.text();
    let text = text.trim();
    let text = strip_as_prefix(text).trim();
    if text.is_empty() {
        None
    } else {
        Some(unquote(text))
    }
}

/// Strip a case-insensitive leading `AS `.
fn strip_as_prefix(text: &str) -> &str {
    let bytes = text.as_bytes();
    if bytes.len() >= 3
        && bytes[0].eq_ignore_ascii_case(&b'A')
        && bytes[1].eq_ignore_ascii_case(&b'S')
        && bytes[2] == b' '
    {
        return &text[3..];
    }
    text
}

/// De-duplication key of an input table: `(kind, catalog, database, name)`.
type TableKey = (String, Option<String>, Option<String>, Option<String>);

/// Build a `table` reference from the parts of a multipart identifier.
fn table_from_parts(parts: &[String], alias: Option<String>, text: String) -> TableRef {
    let mut table = TableRef {
        kind: "table".to_string(),
        text,
        ..TableRef::default()
    };
    match parts.len() {
        0 => {}
        1 => table.name = Some(parts[0].clone()),
        2 => {
            table.database = Some(parts[0].clone());
            table.name = Some(parts[1].clone());
        }
        len => {
            table.catalog = Some(parts[len - 3].clone());
            table.database = Some(parts[len - 2].clone());
            table.name = Some(parts[len - 1].clone());
        }
    }
    table.alias = alias;
    table
}

/// The rule node carrying the statement's own element labels.
fn statement_spine(node: &Node) -> Node {
    if node.alt() != Some("statementBaseAlias") {
        return node.clone();
    }
    let Some(base) = node
        .nodes()
        .into_iter()
        .find(|child| child.kind() == "statementBase")
    else {
        return node.clone();
    };
    if base.alt().unwrap_or("").ends_with("Alias") {
        return base
            .nodes()
            .into_iter()
            .find(|child| child.alt().is_some())
            .unwrap_or(base);
    }
    base
}

/// The table referenced by the first of `labels` attached to `spine`.
fn label_table(spine: &Node, labels: &[&str]) -> Option<TableRef> {
    for label in labels {
        let Some(Child::Node(child)) = spine.arg(label) else {
            continue;
        };
        let kind = child.kind();
        if kind != "multipartIdentifier" && kind != "identifier" {
            continue;
        }
        let parts: Vec<String> = if kind == "identifier" {
            child.text().split('.').map(unquote).collect()
        } else {
            child
                .nodes()
                .into_iter()
                .filter(|part| part.kind() == "errorCapturingIdentifier")
                .map(|part| unquote(&part.text()))
                .collect()
        };
        return Some(table_from_parts(&parts, None, child.text()));
    }
    None
}

/// The first `multipartIdentifier` outside a `relationPrimary`.
///
/// `DESC <table>`, `ANALYZE TABLE <table>` and `TRUNCATE <table>` carry their
/// target without a rule label, so the statement spine is scanned instead.
fn bare_identifier(node: &Node) -> Option<TableRef> {
    for candidate in node.walk() {
        if candidate.kind() != "multipartIdentifier" {
            continue;
        }
        if candidate
            .ancestors()
            .iter()
            .any(|ancestor| ancestor.kind() == "relationPrimary")
        {
            continue;
        }
        let parts: Vec<String> = candidate
            .nodes()
            .into_iter()
            .filter(|part| part.kind() == "errorCapturingIdentifier")
            .map(|part| unquote(&part.text()))
            .collect();
        return Some(table_from_parts(&parts, None, candidate.text()));
    }
    None
}

fn compute_output_tables(node: &Node, kind: &str, category: &str) -> Vec<TableRef> {
    // `createRole`, `dropDatabase`, `createCatalog`, ... name something that is
    // not a table.
    if NON_TABLE_KINDS.iter().any(|word| kind.contains(word)) {
        return Vec::new();
    }
    if kind == "load" {
        for candidate in node.walk() {
            if candidate.kind() != "dataDesc" {
                continue;
            }
            if let Some(table) = label_table(&candidate, &["targetTableName"]) {
                return vec![table];
            }
        }
        return Vec::new();
    }
    let spine = statement_spine(node);
    let table = match category {
        "INSERT" | "UPDATE" | "DELETE" => label_table(&spine, &["tableName"]),
        "MERGE" => label_table(&spine, &["targetTable"]),
        "CREATE" => label_table(&spine, &["name", "mvName"]),
        "ALTER" | "DROP" => label_table(&spine, &["tableName", "table", "name"]),
        "TRUNCATE" | "COPY" => {
            label_table(&spine, &["name", "tableName", "table"]).or_else(|| bare_identifier(node))
        }
        _ => None,
    };
    table.into_iter().collect()
}

fn compute_input_tables(
    node: &Node,
    category: &str,
    tables: &[TableRef],
    outputs: &[TableRef],
) -> Vec<TableRef> {
    let mut out: Vec<TableRef> = Vec::new();
    let mut seen: Vec<TableKey> = Vec::new();
    let output_texts: Vec<&str> = outputs.iter().map(|table| table.text.as_str()).collect();
    let mut add = |table: Option<TableRef>, out: &mut Vec<TableRef>| {
        let Some(table) = table else {
            return;
        };
        if output_texts.contains(&table.text.as_str()) {
            return;
        }
        let key = (
            table.kind.clone(),
            table.catalog.clone(),
            table.database.clone(),
            table.name.clone(),
        );
        if seen.contains(&key) {
            return;
        }
        seen.push(key);
        out.push(table);
    };
    for table in tables {
        add(Some(table.clone()), &mut out);
    }
    let spine = statement_spine(node);
    for candidate in node.walk() {
        if candidate.kind() == "dataDesc" {
            let source = label_table(&candidate, &["sourceTableName"]);
            add(source, &mut out);
        }
    }
    add(
        label_table(
            &spine,
            &["existedTable", "baseTable", "source", "srcRelation"],
        ),
        &mut out,
    );
    if matches!(category, "EXPORT" | "DESCRIBE" | "SHOW" | "ANALYZE") {
        let labeled = label_table(&spine, &["tableName", "table", "name", "mvName"]);
        let labeled_missing = labeled.is_none();
        add(labeled, &mut out);
        if labeled_missing && matches!(category, "DESCRIBE" | "ANALYZE") {
            let bare = bare_identifier(node);
            add(bare, &mut out);
        }
    }
    out
}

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

fn compute_columns(node: &Node) -> Vec<ColumnRef> {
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

fn clause_text(node: &Node, kind: &str) -> Option<String> {
    node.find(kind).map(|clause| clause.text())
}

fn collect_columns(node: &Node) -> Vec<String> {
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
