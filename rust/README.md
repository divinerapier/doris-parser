# doris-parser (Rust)

Dependency-free Rust runtime for the shared Apache Doris SQL parse tables
(generated from the Nereids grammar by `tools/doris_grammar`).

## Add it

Use it as a path dependency from this repository:

```toml
[dependencies]
doris-parser = { path = "rust" }
```

or, from the repository root:

```console
cargo add --path rust
```

## Usage

```rust
use doris_parser::{parse, parse_with, tokenize, Options};

fn main() -> Result<(), doris_parser::ParseError> {
    let sql = "SELECT a, count(*) FROM t WHERE b > 1";
    let tree = parse(sql)?;
    println!("{}", tree.sexpr());

    for value in tree.find_all("valueExpression") {
        println!("value: {}", value.text(sql));
    }

    let opts = Options {
        entry: "singleStatement",
        ..Options::default()
    };
    let statement = parse_with("select 1", &opts)?;
    println!("{}", statement.rule);

    for token in tokenize("select 1 -- a comment") {
        println!("{} {} (channel {})", token.kind, token.name, token.channel);
    }
    Ok(())
}
```

All offsets are code point offsets. `tokenize` returns hidden tokens as well;
the parser only consumes channel `0`.

## High-level API (`doris_parser::sql`)

`doris_parser::sql` is the ergonomic, sqlglot-style layer on top of the
low-level runtime (`statement.rs`, `relations.rs` and `expression.rs` hold the
statement model, split by concern and re-exported from `sql`):

```rust
use doris_parser::sql::{parse_one, Options};

let statement = parse_one("select a from db.t where b > 1", &Options::default())?;
assert_eq!(statement.category, "SELECT");
assert_eq!(statement.tables[0].database.as_deref(), Some("db"));
assert_eq!(statement.columns[0].name, "a");
assert_eq!(statement.where_.as_deref(), Some("where b > 1"));
# Ok::<(), doris_parser::ParseError>(())
```

`parse` returns every statement of a script, `parse_one` exactly one and
`parse_expression` a standalone expression.  `Statement` exposes the kind,
category, clause texts and flags, CTEs, hints, and the `tables` /
`input_tables` / `output_tables` relations; `TableRef`, `ColumnRef`,
`Expression` and the `node` field keep the rest of the tree reachable.

### Hints

Hints are a text-level feature: they are read with the lexer only, so they
work on SQL that does not parse.  `hints` returns `Vec<Hint>`, and each `Hint`
carries its `key=value` arguments as a `Vec<HintAssignment>`:

```rust
use doris_parser::sql::{hints, Options};

let parsed = hints(
    "select /*+ SET_VAR(a=1, b=2), leading(t1 t2) */ 1",
    &Options::default(),
);
assert_eq!(parsed[0].name, "SET_VAR");
let assignment = &parsed[0].assignments[0];
assert_eq!(
    (assignment.key.as_str(), assignment.value.as_deref()),
    ("a", Some("1"))
);
// `leading(t1 t2)` has arguments but no `key=value` assignments.
assert!(parsed[1].assignments.is_empty());
```

### Errors

`ParseError` is the syntax error and `sql::RewriteError` the rewrite failure;
both implement `doris_parser::DorisError`, so one function can cover either:

```rust
use doris_parser::{parse, DorisError};

fn validate(sql: &str) -> Result<(), Box<dyn DorisError>> {
    parse(sql).map_err(|error| Box::new(error) as Box<dyn DorisError>)?;
    Ok(())
}
```

Prefer `Result<_, RewriteError>` at rewrite call sites: it is the precise type,
and `RewriteError::Parse` keeps the underlying `ParseError` as `source()`.

## Entry rules

`Options::entry` is a `&'static str`:

- `multiStatements` - the default; one or more `;` separated statements.
- `singleStatement` - used by `parse_statement`.
- `expressionWithEof` - used by `parse_expression`.
- any other rule from `grammar/DorisParser.g4` (`statement`, `query`,
  `expression`, ...) through `parse_rule(sql, "rule")`, which accepts a runtime
  rule name.

## Example binary

```console
cargo run --example parse -- "select 1 + 2 from t"
cargo run --example parse -- --json -r expressionWithEof "a + b"
echo "select 1" | cargo run --example parse --
```

The binary prints the canonical `sexpr()` by default and a hand-rolled JSON
tree with `--json`; parse errors go to stderr with a non-zero exit status.

## Tests

```console
cargo test
```

The conformance test parses `../testdata/statements.txt` and compares the
canonical s-expression against `../testdata/expected.txt` (651/651 fixtures).
It runs on a 64 MiB thread because the backtracking VM is recursive.
