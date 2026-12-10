//! Example 2 - the high-level layer: statements, tables, columns, hints.
//!
//!     cargo run --quiet --bin 02_high_level
//!
//! `doris_parser::sql` is the sqlglot-style layer.  Instead of a parse tree you
//! get a `Statement` with the things an application actually asks about: its
//! category, the tables it reads and writes, its CTEs, its select list, its
//! clause texts, its hints - plus a navigable `node` when you need to go
//! deeper.
//!
//! The Python and Go ports print the same text; see `examples/README.md`.

use doris_parser::sql::{
    clear_hints, format_sql, hint_value, hints, parse, parse_expression, parse_one, remove_hint,
    set_hint, set_hint_value, split_sql, ColumnRef, Options as SqlOptions, TableRef,
};

/// `section` prints one banner, separating the parts of the tour.
fn section(title: &str) {
    println!();
    println!("## {title}");
}

/// `visible` renders text on one line so that newlines stay readable.
fn visible(text: &str) -> String {
    text.replace('\\', "\\\\")
        .replace('\n', "\\n")
        .replace('\r', "\\r")
        .replace('\t', "\\t")
}

/// `opt` renders an optional string the same way in all three languages.
fn opt(value: &Option<String>) -> String {
    value.clone().unwrap_or_else(|| "-".to_string())
}

/// `quote` renders an optional string in one language-neutral form.
fn quote(value: &Option<String>) -> String {
    match value {
        Some(text) => format!("\"{}\"", visible(text)),
        None => "\"-\"".to_string(),
    }
}

/// `flag` renders a boolean as 1 or 0, like the other ports.
fn flag(value: bool) -> &'static str {
    if value {
        "1"
    } else {
        "0"
    }
}

fn table_line(table: &TableRef) -> String {
    format!(
        "{}:{}:{}:{}:{}",
        table.kind,
        opt(&table.catalog),
        opt(&table.database),
        opt(&table.name),
        opt(&table.alias)
    )
}

fn column_line(column: &ColumnRef) -> String {
    match &column.alias {
        Some(alias) => format!("{}[{}]", column.name, alias),
        None => column.name.clone(),
    }
}

fn main() {
    let options = SqlOptions::default();

    // -------------------------------------------------------------------
    section("parse: a script becomes a list of statements");

    for (index, statement) in parse("SELECT 1; INSERT INTO t VALUES (1); SELECT 2", &options)
        .expect("script parses")
        .iter()
        .enumerate()
    {
        println!(
            "[{}] {:<7} {:<18} {}",
            index, statement.category, statement.kind, statement.sql
        );
    }

    // parse_one insists on exactly one statement; parse_expression takes a bare
    // expression instead of a statement.
    let one = parse_one("select 1", &options).expect("one statement");
    println!("parse_one        category={} sql={}", one.category, one.sql);
    let expression = parse_expression("a + 1", &options).expect("expression parses");
    println!(
        "parse_expression sql={} columns=[{}]",
        expression.sql,
        expression.columns.join(", ")
    );

    // -------------------------------------------------------------------
    section("the statement model");

    let statement = parse_one(
        &[
            "SELECT u.id, count(*) AS n FROM users u ",
            "WHERE u.age > 18 GROUP BY u.id HAVING count(*) > 2 ",
            "ORDER BY n DESC LIMIT 10",
        ]
        .concat(),
        &options,
    )
    .expect("statement parses");
    println!("category = {}", statement.category);
    println!("kind     = {}", statement.kind);
    println!(
        "tables   = [{}]",
        statement
            .tables
            .iter()
            .map(table_line)
            .collect::<Vec<_>>()
            .join(", ")
    );
    println!(
        "columns  = [{}]",
        statement
            .columns
            .iter()
            .map(column_line)
            .collect::<Vec<_>>()
            .join(", ")
    );
    println!("ctes     = [{}]", statement.ctes.join(", "));
    for (name, text) in [
        ("where", &statement.where_),
        ("group_by", &statement.group_by),
        ("having", &statement.having),
        ("order_by", &statement.order_by),
        ("limit", &statement.limit),
    ] {
        println!("{name:<9}= {}", opt(text));
    }
    for (name, value) in [
        ("has_where", statement.has_where),
        ("has_group_by", statement.has_group_by),
        ("has_having", statement.has_having),
        ("has_order_by", statement.has_order_by),
        ("has_limit", statement.has_limit),
        ("has_join", statement.has_join),
    ] {
        println!("{name:<13}= {}", flag(value));
    }

    // -------------------------------------------------------------------
    section("input / output tables");

    // The read/write split comes from the statement's own element labels, so it
    // also covers targets that never appear in a FROM list.
    for text in [
        "INSERT INTO db.target SELECT * FROM staging",
        "CREATE TABLE db.t (id int)",
        "WITH x AS (SELECT 1) DELETE FROM db.t WHERE id > 0",
        "SELECT * FROM a JOIN b ON a.id = b.id",
    ] {
        let parsed = parse_one(text, &options).expect("statement parses");
        let inputs = parsed
            .input_tables
            .iter()
            .map(|table| table.text.clone())
            .collect::<Vec<_>>()
            .join(", ");
        let outputs = parsed
            .output_tables
            .iter()
            .map(|table| table.text.clone())
            .collect::<Vec<_>>()
            .join(", ");
        println!(
            "{:<7} in={:<24} out={}",
            parsed.category,
            if inputs.is_empty() { "-" } else { &inputs },
            if outputs.is_empty() { "-" } else { &outputs }
        );
    }

    // -------------------------------------------------------------------
    section("CTEs");

    let cte = parse_one(
        "WITH base AS (SELECT * FROM raw), agg AS (SELECT count(*) FROM base) SELECT * FROM agg",
        &options,
    )
    .expect("statement parses");
    println!("ctes     = [{}]", cte.ctes.join(", "));
    println!(
        "tables   = [{}]",
        cte.tables
            .iter()
            .map(|table| table.text.clone())
            .collect::<Vec<_>>()
            .join(", ")
    );
    println!("category = {}", cte.category);

    // -------------------------------------------------------------------
    section("navigating the node");

    let node = &statement.node;
    let where_node = node.find("whereClause").expect("WHERE clause");
    println!("find('whereClause')      text={}", where_node.text());
    println!(
        "                          line={} column={}",
        where_node.line(),
        where_node.column()
    );
    println!(
        "find_all('limitClause')  count={}",
        node.find_all("limitClause").len()
    );
    println!(
        "ancestors of whereClause {}",
        where_node
            .ancestors()
            .iter()
            .map(|ancestor| ancestor.kind().to_string())
            .collect::<Vec<_>>()
            .join(", ")
    );

    // The grammar's "label=" bindings are exposed as arg/args.
    let insert_statement =
        parse_one("INSERT INTO db.t (a, b) SELECT a, b FROM src", &options).expect("statement");
    let insert = insert_statement
        .node
        .find("insertTable")
        .expect("insertTable");
    println!(
        "insertTable arg('tableName') = {}",
        insert
            .arg("tableName")
            .expect("tableName")
            .as_node()
            .expect("node")
            .text()
    );
    println!(
        "insertTable arg('cols')      = {}",
        insert
            .arg("cols")
            .expect("cols")
            .as_node()
            .expect("node")
            .text()
    );
    println!(
        "insertTable args('cols')     = {}",
        insert.args("cols").len()
    );

    // to_dict()/to_json() give the documented JSON shape; the pretty form is the
    // same text in all three ports.
    let select_statement = parse_one("SELECT a FROM t WHERE b > 1", &options).expect("statement");
    let pretty = select_statement.node.to_json_pretty(2);
    let lines: Vec<&str> = pretty.split('\n').collect();
    println!("to_json lines            = {}", lines.len());
    println!(
        "to_json first two lines  = {}",
        visible(&lines[..2].join("\n"))
    );

    // -------------------------------------------------------------------
    section("the query block: which clause is the statement's own");

    // A parse tree is flat: in the next statement both WHERE clauses are
    // siblings in document order.  `statement.query` answers "which of them
    // belongs to this statement?" so that `statement.where_` and `rewrite_where`
    // never disagree.
    let nested = parse_one(
        "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2",
        &options,
    )
    .expect("statement");
    println!("statement.where          = {}", opt(&nested.where_));
    println!(
        "node.find_all('whereClause') = {}",
        nested.node.find_all("whereClause").len()
    );
    let subqueries = nested.query.subqueries();
    println!("query.subqueries()       = {}", subqueries.len());
    println!("subquery.where           = {}", opt(&subqueries[0].where_()));

    // A window's ORDER BY belongs to the window, not to the statement.
    let window = parse_one("SELECT a, rank() OVER (ORDER BY b) AS r FROM t", &options)
        .expect("statement");
    println!(
        "window  order_by         = {}  has_order_by={}",
        opt(&window.order_by),
        flag(window.has_order_by)
    );
    println!(
        "window  find_all('sortClause') = {}",
        window.node.find_all("sortClause").len()
    );

    // UPDATE and DELETE carry their clause directly, with no `query` wrapper.
    let update = parse_one("UPDATE t SET k1 = 1 WHERE k2 = 2", &options).expect("statement");
    println!(
        "update  where            = {}  query.node.kind={}",
        opt(&update.where_),
        update.query.node.kind()
    );
    println!(
        "query.where / find()     = {} / {}",
        opt(&nested.query.where_()),
        nested.query.find("whereClause").expect("clause").text()
    );

    // -------------------------------------------------------------------
    section("splitting a script");

    for (index, part) in split_sql(
        "SELECT 1; SELECT ';'; -- trailing comment\nSELECT 3",
        &options,
    )
    .iter()
    .enumerate()
    {
        println!("part[{index}] = {}", visible(part.trim()));
    }
    println!("(a ';' inside a string literal or a comment does not split)");

    // -------------------------------------------------------------------
    section("formatting");

    println!(
        "{}",
        visible(&format_sql(
            "select a,b from t where a>1 and b<2 order by a limit 5",
            2
        ))
    );

    // -------------------------------------------------------------------
    section("hints");

    let hinted = "SELECT /*+ SET_VAR(enable_profile=true), BROADCAST(t) */ * FROM t";
    for hint in hints(hinted, &options) {
        let assignments = hint
            .assignments
            .iter()
            .map(|assignment| {
                format!(
                    "{}={}",
                    assignment.key,
                    assignment.value.clone().unwrap_or_default()
                )
            })
            .collect::<Vec<_>>()
            .join(", ");
        println!(
            "hint {:<10} args={:<24} assignments=[{}]",
            hint.name,
            quote(&hint.args),
            assignments
        );
    }
    println!(
        "hint_value      = {}",
        hint_value(hinted, "enable_profile", &options).unwrap_or_else(|| "-".to_string())
    );
    println!(
        "hint_value miss = {}",
        hint_value(hinted, "no_such_key", &options).unwrap_or_else(|| "-".to_string())
    );
    println!(
        "set_hint_value  = {}",
        set_hint_value(
            "SELECT * FROM t",
            "exec_mem_limit",
            "8G",
            "SET_VAR",
            &options
        )
    );
    println!(
        "set_hint(args)  = {}",
        set_hint("SELECT * FROM t", "BROADCAST", Some("t"), &options)
    );
    println!(
        "set_hint(bare)  = {}",
        set_hint("SELECT * FROM t", "BROADCAST", None, &options)
    );
    println!(
        "remove_hint     = {}",
        remove_hint(hinted, "enable_profile", &options)
    );
    println!("clear_hints     = {}", clear_hints(hinted, &options));
}
