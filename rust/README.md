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
