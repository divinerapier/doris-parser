// Package sql is the high-level, sqlglot-style API of the Doris parser: a thin,
// dependency-free layer on top of the low-level runtime in
// github.com/divinerapier/doris-parser/go.
//
// Where the low-level package answers "what is the raw parse tree of this text",
// this package answers the questions an application usually has: which
// statement is this, which tables and CTEs does it touch (both the relations it
// reads and the tables it writes), which columns does it select, where are its
// clauses, how is it nested, and what does it look like formatted.  It also
// splits scripts into statements ([SplitSQL]) and reads or rewrites optimizer
// hints ([Hints], [HintValue], [SetHint], [SetHintValue], [RemoveHint],
// [ClearHints]); both of those run the lexer only, so they work on SQL that
// does not parse.
//
//	stmt, err := sql.ParseOne("select a.k from db.t a where a.v > 1 limit 10", nil)
//	if err != nil {
//		return err
//	}
//	fmt.Println(stmt.Category)            // SELECT
//	fmt.Println(*stmt.Tables[0].Database) // db
//	fmt.Println(*stmt.Limit)              // limit 10
//
// The low-level package keeps its behaviour and its API; nothing here changes
// it.  The three language runtimes (Python reference, Go, Rust) implement the
// same contract, documented in docs/high-level-api.md, and are compared field
// by field against the shared corpus in testdata/api.
//
// # Conventions
//
// Optional strings (a missing alias, catalog, clause) are *string: a nil
// pointer means "absent" and the corpus serializes that as "-".  Slice fields
// are never nil, so ranging over them is always safe.
package sql

import (
	"strconv"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

// Options configures the high-level entry points.
//
// The zero value is the Doris default: ANSI SQL syntax disabled, backslash
// escapes enabled inside string literals, and case insensitive keywords.
type Options struct {
	// ANSISQLSyntax is the value of the ansiSQLSyntax parser predicate.
	ANSISQLSyntax bool

	// NoBackslashEscapes lexes string literals the way Doris does when
	// NO_BACKSLASH_ESCAPES is enabled.
	NoBackslashEscapes bool

	// CaseSensitive disables the case folding of English keywords; with it
	// set, "SeLeCt" is no longer a keyword.
	CaseSensitive bool
}

// DefaultOptions returns the options Doris itself uses.
func DefaultOptions() *Options { return &Options{} }

// low converts the high-level options into the low-level parser options for
// one entry rule.
func (o *Options) low(entry string) dorisparser.Options {
	if o == nil {
		o = DefaultOptions()
	}
	return dorisparser.Options{
		Entry:              entry,
		ANSISQLSyntax:      o.ANSISQLSyntax,
		NoBackslashEscapes: o.NoBackslashEscapes,
		CaseSensitive:      o.CaseSensitive,
	}
}

// multiStatements is the entry rule used by [Parse]: a sequence of semicolon
// separated statements.
const multiStatements = "multiStatements"

// expressionWithEof is the entry rule used by [ParseExpression].
const expressionWithEof = "expressionWithEof"

// Parse parses every statement of text, in source order.  Empty input (and
// input made only of semicolons and whitespace) yields an empty slice.
//
// A nil opts means [DefaultOptions].  A syntax error is always a
// *dorisparser.ParseError.
func Parse(text string, opts *Options) ([]*Statement, error) {
	root, err := dorisparser.ParseWith(text, opts.low(multiStatements))
	if err != nil {
		return nil, err
	}
	statements := make([]*Statement, 0, len(root.Children))
	for _, child := range root.Children {
		node, ok := child.(*dorisparser.Node)
		if !ok || node.Rule != "statement" {
			continue
		}
		statements = append(statements, newStatement(node, text))
	}
	return statements, nil
}

// ParseOne parses text as exactly one statement and fails when the input holds
// zero or several of them; the message is then exactly
// "expected exactly one statement, found N".
func ParseOne(text string, opts *Options) (*Statement, error) {
	statements, err := Parse(text, opts)
	if err != nil {
		return nil, err
	}
	if len(statements) != 1 {
		return nil, &dorisparser.ParseError{
			Message: "expected exactly one statement, found " + strconv.Itoa(len(statements)),
			Line:    1,
			Column:  1,
			Offset:  0,
		}
	}
	return statements[0], nil
}

// ParseExpression parses a standalone expression such as "a + f(b.c) * t.x.y",
// using the expressionWithEof entry rule.
func ParseExpression(text string, opts *Options) (*Expression, error) {
	root, err := dorisparser.ParseWith(text, opts.low(expressionWithEof))
	if err != nil {
		return nil, err
	}
	for _, child := range root.Children {
		if node, ok := child.(*dorisparser.Node); ok && node.Rule == "expression" {
			return newExpression(node, text), nil
		}
	}
	return nil, &dorisparser.ParseError{Message: "expected an expression", Line: 1, Column: 1, Offset: 0}
}
