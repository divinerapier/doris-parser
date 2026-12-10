# Examples

Three runnable programs per language, in the same order and with the same
output. They are the fastest way to see what the library does: run them, read
them, then copy the lines you need.

```
01_raw          the low-level layer: tokens, entry rules, the parse tree
02_high_level   statements, tables, columns, CTEs, the query view, hints
03_rewrite      rewriting: limits, column permissions, row permissions, the builder
```

Every program prints the same text in Python, Go and Rust — that is checked, not
assumed (`make examples`). Reading the three side by side is also the fastest
way to translate an idea between them, because the calls appear in the same
order on the same line numbers.

## Running them

```sh
# Python — no installation needed
python3 examples/python/01_raw.py
python3 examples/python/02_high_level.py
python3 examples/python/03_rewrite.py

# Go — the example is its own module that points at ../../go
cd examples/go
go run ./01_raw
go run ./02_high_level
go run ./03_rewrite

# Rust — the example is its own crate that points at ../../rust
cd examples/rust
cargo run --quiet --bin 01_raw
cargo run --quiet --bin 02_high_level
cargo run --quiet --bin 03_rewrite
```

Each program is standalone: no arguments, no environment variables, no files.
Read stdout and you have the tour.

## What each one covers

### `01_raw` — the low-level layer

`doris_parser` / `dorisparser` / `doris_parser` at the root of each package.

- `tokenize` and the `Token` record: `kind`, `name`, `text`, `line`, `column`,
  `channel`, `start`, `end`, `is_eof` — including the hidden (channel 1)
  whitespace and comment tokens.
- `parse`: the default entry rule `multiStatements`, one root per statement.
- `parse_rule` / `ParseRule`: parsing straight from a grammar rule
  (`selectClause`, `fromClause`, `expression`, ...) instead of a whole statement.
- The tree itself: `kind`, `alt`, `text`, `start`/`end`, `parent`, `depth`,
  `children`, `walk`, `find`, `find_all`, `sexpr`.
- `Options`: `case_sensitive` and `no_backslash_escapes`, with the token stream
  each produces.

### `02_high_level` — the application layer

`doris_parser.sql` / `go/sql` / `doris_parser::sql`.

- `parse` (many statements), `parse_one` (exactly one), `parse_expression`
  (a bare expression).
- The `Statement` model: `category`, `kind`, `tables`, `columns`, `ctes`, the
  clause texts (`where`, `group_by`, `having`, `order_by`, `limit`) and the
  matching `has_*` flags.
- `statement.query`: which clause the statement *itself* owns. A parse tree is
  flat, so `SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2` has two
  `whereClause` nodes side by side; `query.where()` answers the outer one, and
  `query.subqueries()` reaches the inner one. A window's `ORDER BY` belongs to the
  window, so it never shows up as the statement's `order_by`.
- `input_tables` / `output_tables`: the read/write split, including targets that
  never appear in a `FROM` list (`INSERT INTO`, `CREATE TABLE`, `DELETE`).
- Navigating `statement.node`: `find`, `find_all`, `ancestors`, `text`, `line`,
  `column`, `arg`/`args` for the grammar's `label=` bindings, and
  `to_json`, whose pretty form is byte-identical across the three runtimes.
- `split_sql`: splitting a script on `;` while respecting string literals and
  comments.
- `format_sql`: normalised keyword case and indentation.
- Hints: `hints` (all of them), `hint_value` (one key), `set_hint`,
  `set_hint_value`, `remove_hint`, `clear_hints`.

### `03_rewrite` — rewriting

`rewrite_limit`, `rewrite_select`, `rewrite_where` — the same three functions in
all three languages.

- `rewrite_limit`: `set` a new limit (with an optional offset, `limit O, N`) or
  keep the tighter of the existing and the requested one (`min`); statements
  without a limit get one; `deep` also rewrites nested queries.
- `rewrite_select`: an allow list (which expands `*` and `t.*`) or a deny list
  (which turns a wildcard into `* except (...)`).
- `rewrite_where`: an allow list OR-ed into the condition, a deny list AND-ed as
  `not (...)`, both combined with the original predicate.
- Errors: `RewriteError` when a rewrite does not apply (`all select items would
  be removed`), with the underlying `ParseError` kept as the `Parse` variant.
- The staged builder: `rewrite(text).select().allow(...).where().deny(...).limit(100).set().sql()`.
  It parses once instead of once per rewrite, and it inserts the new clauses in
  grammar order, so call order does not matter. Its result is byte-identical to
  chaining the one-shot functions; the examples print both to show it.

Every rewrite parses once and then splices the source text, so anything outside
the rewritten range — keyword case, comments, whitespace — survives unchanged.
The examples print the rewrites so you can see exactly where the cut lands.

## Keeping them honest

`make examples` runs all nine programs and diffs the three outputs per step:

```sh
make examples
```

The check fails if any language drifts, which is the point: these programs are
the executable form of the promise that the three ports behave the same.
