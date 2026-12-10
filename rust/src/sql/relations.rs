//! Relations of a statement: `FROM`/`JOIN` tables and the read/write split.
//!
//! Every relation in the statement text becomes a [`TableRef`].  The read/write
//! classification then matches the statement's own element labels, so it also
//! covers DDL/DML targets that never appear in a `FROM` list (`INSERT INTO`,
//! `UPDATE`, `DELETE`, `MERGE`, `TRUNCATE`, `COPY`, `LOAD`, `EXPORT`).
//!
//! Everything here is derived from [`Node`] navigation: the same rules that
//! `python/doris_parser/sql.py` implements, so the three language bindings agree
//! statement for statement.

use super::json::{optional_text, Json};
use super::node::{Child, Node};
use super::text::unquote;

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

impl TableRef {
    /// The `to_dict()` shape of one relation.
    pub(crate) fn to_dict(&self) -> Json {
        Json::Object(vec![
            ("kind".to_string(), Json::String(self.kind.clone())),
            ("catalog".to_string(), optional_text(&self.catalog)),
            ("database".to_string(), optional_text(&self.database)),
            ("name".to_string(), optional_text(&self.name)),
            ("alias".to_string(), optional_text(&self.alias)),
            ("text".to_string(), Json::String(self.text.clone())),
        ])
    }
}

// ---------------------------------------------------------------------------
// relation extraction
// ---------------------------------------------------------------------------

/// Every `relationPrimary` of `node`, in document order.
pub(crate) fn compute_tables(node: &Node) -> Vec<TableRef> {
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

/// The alias carried by one `relationPrimary`, unquoted and without `AS`.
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

// ---------------------------------------------------------------------------
// read/write classification
// ---------------------------------------------------------------------------

/// The tables written by one statement, per the classification contract.
///
/// Statements that name something other than a table (`createRole`,
/// `dropDatabase`, `createCatalog`, ...) write nothing.
pub(crate) fn compute_output_tables(node: &Node, kind: &str, category: &str) -> Vec<TableRef> {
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

/// The tables read by one statement, per the classification contract.
///
/// Written relations are excluded (by source text) and duplicates are removed
/// by `(kind, catalog, database, name)`.
pub(crate) fn compute_input_tables(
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
