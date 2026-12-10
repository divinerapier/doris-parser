# dorisparser (Go)

A dependency-free Go parser for the Apache Doris SQL dialect, generated from the
vendored Nereids grammar (`DorisLexer.g4` / `DorisParser.g4`) by
`tools/doris_grammar`. It is a faithful port of the Python reference runtime in
`python/doris_parser` and produces byte-identical canonical s-expressions.

```sh
go get github.com/divinerapier/doris-parser/go
```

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

## CLI

```sh
go run ./cmd/dorisparser -rule query "select 1 + 2"
echo "select 1" | go run ./cmd/dorisparser -json
```

## Test

```sh
go test ./...
```

The conformance test parses every statement in `../testdata/statements.txt`
and compares the s-expression with `../testdata/expected.txt`; the two files are
line aligned and currently hold ~2000 real Doris regression-suite statements.
