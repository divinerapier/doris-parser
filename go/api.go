// Package dorisparser is a dependency-free parser for the Apache Doris SQL
// dialect.
//
// The lexer and the backtracking parser are driven by flat tables generated
// from the vendored Nereids grammar (grammar/DorisLexer.g4 and
// grammar/DorisParser.g4) by tools/doris_grammar.  This package is a faithful
// port of the Python reference runtime in python/doris_parser and produces byte
// identical s-expressions.  There is no separate AST layer: the parse tree of
// [Node] and [Token] values is the statement model.
//
// The API is grouped by concern:
//
// # Parsing
//
// [Parse], [ParseWith], [ParseRule], [ParseStatement], [ParseExpression],
// [Tokenize], [TokenizeWith].  The entry rule and the lexer/parser budgets are
// configured with [Options]; the defaults are [DefaultEntry] and
// [DefaultMaxDepth].
//
// # Statement model
//
// [Node], [Token], [Child].  A [Node] is one grammar rule match, a [Token] one
// lexed token, and every element of [Node.Children] is one of the two.
//
// # Navigation
//
// [Node.FindAll], [Node.Walk], [Node.Child], [Node.ChildrenOf], [Node.Nodes],
// [Node.Tokens].
//
// # Text helpers
//
// [Node.Text], [Node.Sexpr], [Node.SexprRuleNames], [Token.End], [Token.Sexpr].
// Positions are code point offsets, never byte offsets: [Node.Start] and
// [Token.Start] index runes, and [Node.Text] slices the source the tree was
// parsed from by rune.
//
// # Errors
//
// [ParseError], [ErrUnknownRule], [DorisError], [IsDorisError].  Parse returns
// a *[ParseError] (which implements [DorisError]); the same marker is
// implemented by the high-level package's rewrite errors, so [IsDorisError] is
// the portable way to ask "did a Doris parser layer reject this?".
//
// # Higher level
//
// The companion package
// github.com/divinerapier/doris-parser/go/sql adds the statement model, the
// split/format text helpers and the hint and rewriting operations, all on top
// of this runtime.
//
// # Example
//
//	tree, err := dorisparser.Parse("SELECT a FROM t WHERE b > 1")
//	if err != nil {
//		return err
//	}
//	fmt.Println(tree.Sexpr())
package dorisparser

// DefaultEntry is the parser rule used when [Options.Entry] is empty: a
// sequence of semicolon separated statements.
const DefaultEntry = "multiStatements"

// DefaultMaxDepth is the recursion guard applied when [Options.MaxDepth] is 0.
// Doris SQL nests deeply (long expression chains, nested queries); 2500 matches
// the Python reference and the Rust port.
const DefaultMaxDepth = 2500

// Options configures tokenization and parsing.  The zero value is the Doris
// default: parse the default entry rule, ANSI SQL syntax disabled, backslash
// escapes enabled, case insensitive keywords and a recursion guard of
// [DefaultMaxDepth] with no instruction budget.
type Options struct {
	// Entry is the parser rule to start from.  Empty means [DefaultEntry].
	Entry string

	// ANSISQLSyntax is the value of the ansiSQLSyntax parser predicate.
	// Default false.
	ANSISQLSyntax bool

	// NoBackslashEscapes selects the string literal rules Doris uses when
	// NO_BACKSLASH_ESCAPES is enabled (lexer variant 1).  Default false.
	NoBackslashEscapes bool

	// CaseSensitive disables the case folding of English keywords.  The Doris
	// default is false, so "select" and "SELECT" lex the same.
	CaseSensitive bool

	// MaxDepth bounds parser recursion; 0 means [DefaultMaxDepth].  Exceeding
	// it reports "expression is nested too deeply".
	MaxDepth int

	// MaxSteps bounds the number of VM instructions; 0 means unlimited.
	MaxSteps int
}

// withDefaults fills in the zero-value meanings of the options.
func (o Options) withDefaults() Options {
	if o.Entry == "" {
		o.Entry = DefaultEntry
	}
	if o.MaxDepth <= 0 {
		o.MaxDepth = DefaultMaxDepth
	}
	return o
}

// Tokenize scans sql and returns every token, hidden channels included:
// whitespace and "--" comments are on channel 1, block comments on channel 2,
// and the stream always ends with an EOF token of kind 0.  Offsets and the
// span of each token are code point offsets.
//
// Keywords are matched case insensitively, like Doris.
func Tokenize(sql string) []Token {
	return TokenizeWith(sql, Options{})
}

// TokenizeWith is [Tokenize] with explicit options; only
// [Options.NoBackslashEscapes] and [Options.CaseSensitive] affect the lexer.
func TokenizeWith(sql string, opts Options) []Token {
	return newLexer(sql, opts.NoBackslashEscapes, !opts.CaseSensitive).tokenize()
}

// Parse parses sql with the default entry rule ([DefaultEntry]) and returns the
// parse tree.  A non-nil error is always a *[ParseError].
func Parse(sql string) (*Node, error) {
	return ParseWith(sql, Options{})
}

// ParseWith parses sql with explicit options: the entry rule and the
// recursion/instruction budgets come from opts, and the result has the same
// contract as [Parse] (a non-nil error is always a *[ParseError]).
func ParseWith(sql string, opts Options) (*Node, error) {
	o := opts.withDefaults()
	toks := newLexer(sql, o.NoBackslashEscapes, !o.CaseSensitive).tokenize()
	return newParser(toks, o).parse(o.Entry)
}

// ParseRule parses sql with an explicit entry rule; rule is any parser rule
// name from DorisParser.g4 ("statement", "query", "expression", ...).  An empty
// rule means [DefaultEntry].  An unknown rule returns an error wrapping
// [ErrUnknownRule].
func ParseRule(sql string, rule string) (*Node, error) {
	return ParseWith(sql, Options{Entry: rule})
}

// ParseStatement parses exactly one (optionally semicolon terminated)
// statement, using the "singleStatement" entry rule.
func ParseStatement(sql string) (*Node, error) {
	return ParseRule(sql, "singleStatement")
}

// ParseExpression parses a standalone expression such as "a + 1 * f(b)", using
// the "expressionWithEof" entry rule.
func ParseExpression(sql string) (*Node, error) {
	return ParseRule(sql, "expressionWithEof")
}
