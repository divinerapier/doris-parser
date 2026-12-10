package dorisparser

import (
	"errors"
	"fmt"
	"os"
	"sort"
	"strings"
	"testing"
)

// kindOf resolves the numeric kind of a symbolic token name from the tables, so
// the tests assert on names rather than on hand copied numbers.
func kindOf(t *testing.T, name string) int32 {
	t.Helper()
	for i, n := range tokenNames {
		if n == name {
			return int32(i + 1)
		}
	}
	t.Fatalf("unknown token name %q", name)
	return 0
}

// readLines reads a fixture file and splits it into lines, dropping the empty
// element produced by the trailing newline.
func readLines(t testing.TB, path string) []string {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	lines := strings.Split(string(data), "\n")
	if n := len(lines); n > 0 && lines[n-1] == "" {
		lines = lines[:n-1]
	}
	return lines
}

// unescapeFixture decodes the escapes used by testdata/statements.txt:
// \\ -> \, \n -> newline, \t -> tab, \r -> carriage return.  Any other escape
// is preserved verbatim.
func unescapeFixture(s string) string {
	var b strings.Builder
	b.Grow(len(s))
	for i := 0; i < len(s); i++ {
		if s[i] == '\\' && i+1 < len(s) {
			i++
			switch s[i] {
			case '\\':
				b.WriteByte('\\')
			case 'n':
				b.WriteByte('\n')
			case 't':
				b.WriteByte('\t')
			case 'r':
				b.WriteByte('\r')
			default:
				b.WriteByte('\\')
				b.WriteByte(s[i])
			}
			continue
		}
		b.WriteByte(s[i])
	}
	return b.String()
}

// TestConformance runs every fixture through the default entry point and
// compares the canonical s-expression byte for byte.
func TestConformance(t *testing.T) {
	statements := readLines(t, "../testdata/statements.txt")
	expected := readLines(t, "../testdata/expected.txt")
	if len(statements) == 0 {
		t.Fatal("no fixtures found")
	}
	if len(statements) != len(expected) {
		t.Fatalf("fixture mismatch: %d statements, %d expectations", len(statements), len(expected))
	}

	type failure struct {
		index int
		sql   string
		got   string
	}
	passed := 0
	var failures []failure
	for i := range statements {
		sql := unescapeFixture(statements[i])
		node, err := Parse(sql)
		if err != nil {
			failures = append(failures, failure{i, sql, err.Error()})
			continue
		}
		got := node.Sexpr()
		if got != expected[i] {
			failures = append(failures, failure{i, sql, got})
			continue
		}
		passed++
	}

	t.Logf("conformance: %d/%d fixtures passed", passed, len(statements))
	if passed != len(statements) {
		shown := len(failures)
		if shown > 5 {
			shown = 5
		}
		for _, f := range failures[:shown] {
			t.Errorf("fixture %d failed\n  sql:  %s\n  got:  %s",
				f.index, truncate(f.sql), truncate(f.got))
		}
		t.Fatalf("%d/%d conformance fixtures failed", len(statements)-passed, len(statements))
	}
}

func truncate(s string) string {
	const max = 400
	if len(s) <= max {
		return s
	}
	return s[:max] + "..."
}

// TestTokenStream checks kinds, channels and positions for a stream that mixes
// a block comment, whitespace and a line comment.
func TestTokenStream(t *testing.T) {
	const sql = "/* a */ -- b\nselect 1"
	toks := Tokenize(sql)

	type want struct {
		name    string
		text    string
		line    int
		column  int
		channel int32
		start   int
	}
	wants := []want{
		{"BRACKETED_COMMENT", "/* a */", 1, 1, 2, 0},
		{"WS", " ", 1, 8, 1, 7},
		{"SIMPLE_COMMENT", "-- b\n", 1, 9, 1, 8},
		{"SELECT", "select", 2, 1, 0, 13},
		{"WS", " ", 2, 7, 1, 19},
		{"INTEGER_VALUE", "1", 2, 8, 0, 20},
		{"EOF", "", 2, 9, 0, 21},
	}
	if len(toks) != len(wants) {
		t.Fatalf("got %d tokens, want %d: %v", len(toks), len(wants), toks)
	}
	for i, w := range wants {
		got := toks[i]
		if got.Name != w.name || got.Text != w.text || got.Line != w.line ||
			got.Column != w.column || got.Channel != w.channel || got.Start != w.start {
			t.Errorf("token %d = {%s %q line=%d col=%d ch=%d start=%d}, want {%s %q line=%d col=%d ch=%d start=%d}",
				i, got.Name, got.Text, got.Line, got.Column, got.Channel, got.Start,
				w.name, w.text, w.line, w.column, w.channel, w.start)
		}
		if w.name != "EOF" && got.Kind != kindOf(t, w.name) {
			t.Errorf("token %d kind = %d, want kind of %s", i, got.Kind, w.name)
		}
	}
	if !toks[len(toks)-1].IsEOF() || toks[len(toks)-1].Kind != 0 {
		t.Errorf("last token is not the EOF token: %+v", toks[len(toks)-1])
	}
}

// TestIntegerThenIdentifier pins the isValidDecimal accept predicate: "2.3ABC"
// must not lex as a decimal, because the character after "2.3" continues an
// identifier.
func TestIntegerThenIdentifier(t *testing.T) {
	toks := Tokenize("2.3ABC")
	want := []struct {
		name string
		text string
	}{
		{"INTEGER_VALUE", "2"},
		{"DOT", "."},
		{"IDENTIFIER", "3ABC"},
		{"EOF", ""},
	}
	if len(toks) != len(want) {
		t.Fatalf("got %d tokens, want %d: %v", len(toks), len(want), toks)
	}
	for i, w := range want {
		if toks[i].Name != w.name || toks[i].Text != w.text {
			t.Errorf("token %d = (%s, %q), want (%s, %q)", i, toks[i].Name, toks[i].Text, w.name, w.text)
		}
	}
}

// TestSyntaxError checks that a failed parse reports a usable position and the
// set of token names that would have been accepted there.
// TestSyntaxErrorText pins the rendered message.  The text is part of the
// contract: the Python, Go and Rust runtimes all produce it, including the
// capped expectation list and the "(+N more)" summary.
func TestSyntaxErrorText(t *testing.T) {
	cases := []struct {
		sql  string
		want string
	}{
		{"select 1 limit", "syntax error at line 1:15: unexpected end of input expecting INTEGER_VALUE"},
		{"select 1 union", "syntax error at line 1:15: unexpected end of input expecting (, ALL, DISTINCT, SELECT, VALUES"},
		{"select )", "syntax error at line 1:8: unexpected input ')' expecting !, (, *, */, +, -, /*, /*+, ?, @, @@, ACTIONS (+409 more)"},
	}
	for _, c := range cases {
		_, err := Parse(c.sql)
		if err == nil {
			t.Fatalf("%q parsed, want a syntax error", c.sql)
		}
		if got := err.Error(); got != c.want {
			t.Errorf("%q\n got %q\nwant %q", c.sql, got, c.want)
		}
	}

	_, err := Parse("select )")
	var pe *ParseError
	if !errors.As(err, &pe) {
		t.Fatalf("error is %T, want *ParseError", err)
	}
	if len(pe.Expected) != 421 {
		t.Errorf("expected count = %d, want 421", len(pe.Expected))
	}
	if len(pe.Expected) <= MaxExpectedInMessage {
		t.Errorf("expected count %d must exceed the cap %d", len(pe.Expected), MaxExpectedInMessage)
	}
}

func TestSyntaxError(t *testing.T) {
	_, err := Parse("select from")
	if err == nil {
		t.Fatal("expected a syntax error")
	}
	var pe *ParseError
	if !errors.As(err, &pe) {
		t.Fatalf("error is %T, want *ParseError", err)
	}
	if pe.Line != 1 || pe.Column != 8 || pe.Offset != 7 {
		t.Errorf("position = %d:%d (offset %d), want 1:8 (offset 7)", pe.Line, pe.Column, pe.Offset)
	}
	if pe.Message != "unexpected input 'from'" {
		t.Errorf("message = %q, want %q", pe.Message, "unexpected input 'from'")
	}
	if len(pe.Expected) == 0 {
		t.Fatal("expected list is empty")
	}
	if !sort.StringsAreSorted(pe.Expected) {
		t.Error("expected list is not sorted")
	}
	if len(pe.RuleStack) == 0 {
		t.Error("rule stack is empty")
	}
	msg := err.Error()
	if !strings.HasPrefix(msg, "syntax error at line 1:8: unexpected input 'from' expecting ") {
		t.Errorf("error text = %q", msg)
	}
	if !strings.Contains(msg, "more)") {
		t.Errorf("long expectation sets should be summarised: %q", msg)
	}

	// An incomplete expression fails at end of input instead.
	_, err = Parse("select 1 +")
	if !errors.As(err, &pe) {
		t.Fatalf("error is %T, want *ParseError", err)
	}
	if pe.Message != "unexpected end of input" {
		t.Errorf("message = %q, want %q", pe.Message, "unexpected end of input")
	}
	if pe.Line != 1 || pe.Column != 11 || pe.Offset != 10 {
		t.Errorf("position = %d:%d (offset %d), want 1:11 (offset 10)", pe.Line, pe.Column, pe.Offset)
	}
}

// TestDorisErrorIdentity pins the marker interface: a *ParseError and every
// wrapper of it are Doris errors, while unrelated errors are not.
func TestDorisErrorIdentity(t *testing.T) {
	_, err := Parse("select from")
	if err == nil {
		t.Fatal("Parse succeeded, want a syntax error")
	}
	var parseErr *ParseError
	if !errors.As(err, &parseErr) {
		t.Fatalf("error is %T, want *ParseError", err)
	}
	var marker DorisError
	if !errors.As(err, &marker) {
		t.Errorf("parse failure %T does not implement DorisError", err)
	}
	if !IsDorisError(err) {
		t.Error("IsDorisError(parse failure) = false, want true")
	}
	if !IsDorisError(fmt.Errorf("wrapped: %w", err)) {
		t.Error("IsDorisError(wrapped parse failure) = false, want true")
	}
	if IsDorisError(errors.New("plain")) {
		t.Error("IsDorisError(plain error) = true, want false")
	}
	if IsDorisError(nil) {
		t.Error("IsDorisError(nil) = true, want false")
	}
}

// TestCaseSensitivity checks that keywords fold by default and stop folding
// when CaseSensitive is set.
func TestCaseSensitivity(t *testing.T) {
	if got := Tokenize("select 1")[0].Name; got != "SELECT" {
		t.Errorf("default token name = %q, want SELECT", got)
	}
	sensitive := TokenizeWith("select 1", Options{CaseSensitive: true})
	if got := sensitive[0].Name; got != "IDENTIFIER" {
		t.Errorf("case sensitive token name = %q, want IDENTIFIER", got)
	}
	if _, err := Parse("select 1"); err != nil {
		t.Fatalf("default parse failed: %v", err)
	}
	if _, err := ParseWith("select 1", Options{CaseSensitive: true}); err == nil {
		t.Fatal("case sensitive parse of a lower case keyword should fail")
	}
	if _, err := ParseWith("SELECT 1", Options{CaseSensitive: true}); err != nil {
		t.Fatalf("case sensitive parse of an upper case keyword failed: %v", err)
	}
}

// TestNoBackslashEscapes checks that the lexer variant switch changes how a
// backslash inside a string literal terminates it.
func TestNoBackslashEscapes(t *testing.T) {
	const sql = `select 'a\'b'`

	toks := Tokenize(sql)
	var literals []Token
	for _, tok := range toks {
		if tok.Name == "STRING_LITERAL" {
			literals = append(literals, tok)
		}
	}
	if len(literals) != 1 || literals[0].Text != `'a\'b'` {
		t.Fatalf("default string literals = %v, want one %q", literals, `'a\'b'`)
	}
	if _, err := Parse(sql); err != nil {
		t.Fatalf("default parse failed: %v", err)
	}

	noEscapes := TokenizeWith(sql, Options{NoBackslashEscapes: true})
	want := []struct {
		name string
		text string
	}{
		{"SELECT", "select"},
		{"WS", " "},
		{"STRING_LITERAL", `'a\'`},
		{"IDENTIFIER", "b"},
		{"UNRECOGNIZED", "'"},
		{"EOF", ""},
	}
	if len(noEscapes) != len(want) {
		t.Fatalf("got %d tokens, want %d: %v", len(noEscapes), len(want), noEscapes)
	}
	for i, w := range want {
		if noEscapes[i].Name != w.name || noEscapes[i].Text != w.text {
			t.Errorf("token %d = (%s, %q), want (%s, %q)", i, noEscapes[i].Name, noEscapes[i].Text, w.name, w.text)
		}
	}

	_, err := ParseWith(sql, Options{NoBackslashEscapes: true})
	if err == nil {
		t.Fatal("expected a syntax error with NoBackslashEscapes")
	}
	var pe *ParseError
	if !errors.As(err, &pe) {
		t.Fatalf("error is %T, want *ParseError", err)
	}
	if pe.Line != 1 || pe.Column != 12 || pe.Offset != 11 {
		t.Errorf("position = %d:%d (offset %d), want 1:12 (offset 11)", pe.Line, pe.Column, pe.Offset)
	}
}

// TestTreeQueries exercises the tree helpers: FindAll by rule and by
// alternative label, labels, text spans and Walk.
func TestTreeQueries(t *testing.T) {
	const sql = "select 1 + 2 * 3"
	node, err := Parse(sql)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if node.Rule != "multiStatements" {
		t.Errorf("root rule = %q, want multiStatements", node.Rule)
	}

	values := node.FindAll("valueExpression")
	if len(values) != 5 {
		t.Errorf("FindAll(valueExpression) = %d nodes, want 5", len(values))
	}
	binary := node.FindAll("arithmeticBinary")
	if len(binary) != 2 {
		t.Errorf("FindAll(arithmeticBinary) = %d nodes, want 2", len(binary))
	}
	for _, n := range binary {
		if n.Rule != "valueExpression" || n.Alt != "arithmeticBinary" {
			t.Errorf("labelled alternative node = %s:%s, want valueExpression:arithmeticBinary", n.Rule, n.Alt)
		}
		if n.Start > n.End {
			t.Errorf("node span is inverted: %d..%d", n.Start, n.End)
		}
	}
	// Document order: the outer product node starts before the inner sum.
	if len(binary) == 2 && binary[0].Start > binary[1].Start {
		t.Errorf("FindAll is not in document order: %d then %d", binary[0].Start, binary[1].Start)
	}

	// Element labels: arithmeticBinary binds left/operator/right.
	left := binary[0].Child("left")
	if left == nil {
		t.Fatal("arithmeticBinary has no 'left' child")
	}
	if _, ok := left.(*Node); !ok {
		t.Errorf("left child is %T, want *Node", left)
	}
	ops := binary[0].ChildrenOf("operator")
	if len(ops) != 1 {
		t.Fatalf("operator children = %d, want 1", len(ops))
	}
	if tok, ok := ops[0].(*Token); !ok || tok.Name != "PLUS" {
		t.Errorf("operator child = %v, want the PLUS token", ops[0])
	}
	if got := binary[0].Text(sql); got != "1 + 2 * 3" {
		t.Errorf("Text = %q, want %q", got, "1 + 2 * 3")
	}

	// Walk visits the root first and every child exactly once.
	var walked int
	first := true
	node.Walk(func(c Child) {
		if first {
			first = false
			if c != node {
				t.Error("Walk did not start at the root")
			}
		}
		walked++
	})
	count := 0
	var countAll func(Child)
	countAll = func(c Child) {
		count++
		if n, ok := c.(*Node); ok {
			for _, kid := range n.Children {
				countAll(kid)
			}
		}
	}
	countAll(node)
	if walked != count {
		t.Errorf("Walk visited %d children, tree has %d", walked, count)
	}

	// Tokens embedded in a tree keep their symbolic names.
	toks := node.Tokens()
	if len(toks) == 0 {
		t.Fatal("no token children on the root")
	}
	for _, tok := range toks {
		if tok.Name == "" {
			t.Errorf("token child %v has no symbolic name", tok)
		}
	}
}

// TestEntryPoints covers the convenience entry points and the unknown rule
// error.
func TestEntryPoints(t *testing.T) {
	stmt, err := ParseStatement("select 1;")
	if err != nil {
		t.Fatalf("ParseStatement: %v", err)
	}
	if stmt.Rule != "singleStatement" {
		t.Errorf("rule = %q, want singleStatement", stmt.Rule)
	}

	expr, err := ParseExpression("a + 1 * f(b)")
	if err != nil {
		t.Fatalf("ParseExpression: %v", err)
	}
	if expr.Rule != "expressionWithEof" {
		t.Errorf("rule = %q, want expressionWithEof", expr.Rule)
	}

	query, err := ParseRule("select 1", "query")
	if err != nil {
		t.Fatalf("ParseRule(query): %v", err)
	}
	if query.Rule != "query" {
		t.Errorf("rule = %q, want query", query.Rule)
	}

	if _, err := ParseRule("select 1", "noSuchRule"); !errors.Is(err, ErrUnknownRule) {
		t.Errorf("unknown rule error = %v, want ErrUnknownRule", err)
	}

	// Trailing input after the entry rule is an extraneous input error.
	if _, err := ParseRule("select 1 select 2", "query"); err == nil {
		t.Error("expected an extraneous input error")
	}
}

// TestLimits checks the recursion and instruction budget guards.
func TestLimits(t *testing.T) {
	_, err := ParseWith("select 1", Options{MaxSteps: 5})
	var pe *ParseError
	if !errors.As(err, &pe) || pe.Message != "parser step budget exceeded" {
		t.Errorf("step budget error = %v", err)
	}

	_, err = ParseWith("select 1", Options{MaxDepth: 2})
	if !errors.As(err, &pe) || pe.Message != "expression is nested too deeply" {
		t.Errorf("depth guard error = %v", err)
	}

	// A generous budget parses fine.
	if _, err := ParseWith("select 1", Options{MaxSteps: 1 << 20, MaxDepth: 100}); err != nil {
		t.Errorf("parse with explicit limits failed: %v", err)
	}
}

// TestUnescapeFixture documents the fixture escape decoding rules.
func TestUnescapeFixture(t *testing.T) {
	cases := map[string]string{
		`a\\b`:  `a\b`,
		`a\nb`:  "a\nb",
		`a\tb`:  "a\tb",
		`a\rb`:  "a\rb",
		`a\;b`:  `a\;b`,
		`plain`: "plain",
	}
	for in, want := range cases {
		if got := unescapeFixture(in); got != want {
			t.Errorf("unescapeFixture(%q) = %q, want %q", in, got, want)
		}
	}
}

// TestUnicodeOffsets checks that offsets are code point based, not byte based.
func TestUnicodeOffsets(t *testing.T) {
	const sql = "select 'héllo', 1"
	toks := Tokenize(sql)
	var lit *Token
	for i := range toks {
		if toks[i].Name == "STRING_LITERAL" {
			lit = &toks[i]
		}
	}
	if lit == nil {
		t.Fatal("no string literal token")
	}
	if lit.Start != 7 {
		t.Errorf("literal start = %d, want 7", lit.Start)
	}
	if lit.End() != 14 {
		t.Errorf("literal end = %d, want 14", lit.End())
	}
	node, err := Parse(sql)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	if node.End != 17 {
		t.Errorf("root end = %d, want 17", node.End)
	}
	if got := node.Text(sql); got != sql {
		t.Errorf("root Text = %q, want %q", got, sql)
	}
}

// BenchmarkConformanceCorpus parses every fixture statement per iteration and
// reports both the total corpus time and the per-statement cost, so it can be
// compared with the Python reference (0.56 ms/statement on the same corpus).
func BenchmarkConformanceCorpus(b *testing.B) {
	lines := readLines(b, "../testdata/statements.txt")
	corpus := make([]string, len(lines))
	for i := range lines {
		corpus[i] = unescapeFixture(lines[i])
	}
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		for _, sql := range corpus {
			if _, err := Parse(sql); err != nil {
				b.Fatalf("parse %q: %v", truncate(sql), err)
			}
		}
	}
	b.StopTimer()
	elapsed := float64(b.Elapsed().Nanoseconds()) / float64(b.N)
	perStatement := elapsed / float64(len(corpus))
	b.ReportMetric(elapsed/1e6, "ms/corpus")
	b.ReportMetric(perStatement/1e6, "ms/statement")
	b.ReportMetric(1e9/perStatement, "statements/s")
}

// BenchmarkParse measures a realistic statement end to end.
func BenchmarkParse(b *testing.B) {
	const sql = "SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a ORDER BY 2 DESC LIMIT 10"
	b.ReportAllocs()
	for i := 0; i < b.N; i++ {
		if _, err := Parse(sql); err != nil {
			b.Fatal(err)
		}
	}
}
