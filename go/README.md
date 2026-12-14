# dorisparser (Go)

A dependency-free Go parser for the Apache Doris SQL dialect, generated from the
vendored Nereids grammar (`DorisLexer.g4` / `DorisParser.g4`) by
`tools/doris_grammar`. It is a faithful port of the Python reference runtime in
`python/doris_parser` and produces byte-identical canonical s-expressions.

```sh
# Formal release: consume the go/v0.1.0 module tag (see docs/release.md).
go get github.com/divinerapier/doris-parser/go@v0.1.0
```

Before cutting or pushing a `go/v*` tag, the repo-level release gate must be
green: `make release-check` (Tier 1 + Tier 2). Details:
[docs/release.md](../docs/release.md).

```go
const sql = "SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a"

tree, err := dorisparser.Parse(sql) // default entry: multiStatements
if err != nil {
	panic(err) // always a *dorisparser.ParseError
}
fmt.Println(tree.Sexpr())                            // (multiStatements (statement:...))
fmt.Println(len(tree.FindAll("querySpecification"))) // find by rule name
for _, n := range tree.FindAll("arithmeticBinary") { // ...or by alternative label
	fmt.Println(n.Rule, n.Alt, n.Text(sql))
}
for _, tok := range dorisparser.Tokenize(sql) { // hidden channels included
	fmt.Println(tok.Name, tok.Line, tok.Column, tok.Start)
}

// Options: entry rule, ANSI predicates, lexer variant, case folding, budgets.
stmt, err := dorisparser.ParseWith("select 1;", dorisparser.Options{
	Entry:              "singleStatement",
	ANSISQLSyntax:      true,
	NoBackslashEscapes: false, // true selects the NO_BACKSLASH_ESCAPES lexer
	CaseSensitive:      false, // Doris keywords are case insensitive
	MaxDepth:           2500,
	MaxSteps:           0, // unlimited
})
if err != nil {
	panic(err)
}
fmt.Println(stmt.Sexpr())
```

## Entry points

`Parse` uses the `multiStatements` rule. Any of the ~987 parser rules in
`DorisParser.g4` can be used as an entry rule, either through `ParseRule`, or
through `Options.Entry` / the `-rule` CLI flag. The common ones are:

| rule | accepts |
| --- | --- |
| `multiStatements` | one or more `;` separated statements (default) |
| `singleStatement` | exactly one statement, optionally `;` terminated |
| `statement` / `statementBase` | one statement |
| `query` | a query expression |
| `expressionWithEof` | one expression, then end of input |
| `expression` | one expression (may leave trailing input) |
| `selectClause`, `fromClause`, `whereClause` | individual query clauses |

## Errors

`Parse` returns `*dorisparser.ParseError` carrying `Message`, `Line`, `Column`,
code point `Offset`, the sorted `Expected` token display names and the
`RuleStack`. Unknown entry rules wrap `dorisparser.ErrUnknownRule`.

Every parse failure implements the `dorisparser.DorisError` marker interface,
and so does the high-level package's `*sql.RewriteError`. Use
`dorisparser.IsDorisError` when the distinction between the two does not
matter:

```go
if dorisparser.IsDorisError(err) {
	// a *dorisparser.ParseError or a *sql.RewriteError (wrapping included)
}
```

## The query view

A parse tree is flat, so `SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2`
holds two `whereClause` nodes as siblings. `Statement.Where` reports only the
clause the statement *itself* owns, and `Statement.Query` is the same answer with
the subqueries attached:

```go
stmt, _ := sql.ParseOne("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2", nil)
fmt.Println(*stmt.Where)                 // WHERE o = 2
fmt.Println(len(stmt.Node.FindAll("whereClause"))) // 2, the flat tree
fmt.Println(len(stmt.Query.Subqueries()))          // 1
fmt.Println(*stmt.Query.Subqueries()[0].Where())   // WHERE i = 1
```

Ownership is decided by the clause kind: a `whereClause` / `aggClause` /
`havingClause` / `qualifyClause` sits under the specification it conditions,
while a `sortClause` / `limitClause` belongs to the `queryOrganization` around
it. Crossing a scope barrier (`relationPrimary`, `cte`, `insertTable`,
`insertValues`) abandons the candidate, so a window's `ORDER BY` is never
mistaken for the statement's. `Query.Find` / `Query.FindAll` are the structural
escape hatch: they ignore ownership and report what is in the tree.

## Rewriting

`sql.RewriteLimit`, `sql.RewriteSelect` and `sql.RewriteWhere` parse once and
splice the source text, so keyword case, comments and whitespace outside the
rewritten range survive. `sql.Rewrite` is the same three in one parse:

```go
out, err := sql.Rewrite("select a, b, c from t", nil).
	Select().Allow("a", "b").
	Where().Deny("region = 'x'").
	Limit(100).Set(nil).
	SQL()
// select a, b from t where not (region = 'x') limit 100
```

Each stage type is also the grammar constraint — `Select()` yields a stage with
`Allow`/`Deny`, `Limit()` yields `Set`/`Min` — and the edits land in clause order,
so the call order does not change the result. Calling a stage twice is a
`*sql.RewriteError` rather than a second edit.

## Hints

The high-level package (`github.com/divinerapier/doris-parser/go/sql`) reads and
edits optimizer hints with the lexer only, so hint functions work on SQL the
parser would reject. `SetHint` takes the argument list as a pointer, matching
Python's `args=None` and Rust's `Option<&str>`: `nil` renders a bare hint, while
a pointer to `""` renders an empty argument list.

```go
args := "a=1"
sql.SetHint("select 1", "SET_VAR", &args, nil) // select /*+ SET_VAR(a=1) */ 1
empty := ""
sql.SetHint("select 1", "SET_VAR", &empty, nil) // select /*+ SET_VAR() */ 1
sql.SetHint("select 1", "BROADCAST", nil, nil)  // select /*+ BROADCAST */ 1
```

## CLI

```sh
go run ./cmd/dorisparser -rule query "select 1 + 2"
echo "select 1" | go run ./cmd/dorisparser -json
```

## Examples

```sh
cd ../examples/go
go run ./01_raw          # tokens, entry rules, the parse tree
go run ./02_high_level   # statements, tables, columns, hints
go run ./03_rewrite      # limit / column / row rewriting
```

`examples/go` is its own module with a `replace` directive pointing at `../go`,
so it consumes this package exactly as an outside project would.  Its three
programs print the same text as the Python and Rust examples; `make examples`
from the repository root checks that.

## Test

```sh
go test ./...
```

The conformance test parses every statement in `../testdata/statements.txt`
and compares the s-expression with `../testdata/expected.txt`; the two files are
line aligned and currently hold ~2000 real Doris regression-suite statements.
