// Example 1 - the low-level layer: tokens, raw trees, any grammar rule.
//
//	go run ./01_raw
//
// The root package is the low-level layer: the lexer, the parser VM and the raw
// parse tree.  It has no opinions about SQL.  You choose the entry rule and get
// back exactly the tree the grammar describes.
//
// The Python and Rust ports print the same text, so the three can be diffed:
//
//	go run ./01_raw > /tmp/go.txt
//	python3 ../python/01_raw.py > /tmp/py.txt
//	diff /tmp/py.txt /tmp/go.txt
package main

import (
	"fmt"
	"strings"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

func section(title string) {
	fmt.Println()
	fmt.Printf("## %s\n", title)
}

// visible renders text on one line so that whitespace tokens stay readable.
func visible(text string) string {
	return strings.NewReplacer(`\`, `\\`, "\n", `\n`, "\r", `\r`, "\t", `\t`).Replace(text)
}

const sql = "SELECT u.id, count(*) AS n\nFROM users u\nWHERE u.age > 18"

func main() {
	// -------------------------------------------------------------------
	section("tokens: symbolic name, channel, position, text")

	// Every token carries its symbolic name, its exact text, a 1-based
	// line/column and a code point offset.  Channel 0 is the parser's stream;
	// 1 is whitespace and "--" comments; 2 is block comments.
	tokens := dorisparser.Tokenize(sql)
	var visibleTokens []dorisparser.Token
	for _, token := range tokens {
		if token.Channel == 0 {
			visibleTokens = append(visibleTokens, token)
		}
	}
	fmt.Printf("total=%d visible=%d hidden=%d\n", len(tokens), len(visibleTokens), len(tokens)-len(visibleTokens))
	for _, token := range visibleTokens[:6] {
		fmt.Printf("%-14s channel=%d line=%d col=%d start=%d text=\"%s\"\n",
			token.Name, token.Channel, token.Line, token.Column, token.Start, visible(token.Text))
	}
	fmt.Println("...")
	for _, token := range tokens {
		if token.Channel != 0 {
			fmt.Printf("%-14s channel=%d text=\"%s\"\n", token.Name, token.Channel, visible(token.Text))
			break
		}
	}

	// Only the default channel reaches the parser, and the stream always ends
	// with an EOF token.
	last := visibleTokens[len(visibleTokens)-1]
	fmt.Printf("last token=%s eof=%t\n", last.Name, last.IsEOF())

	// -------------------------------------------------------------------
	section("the whole script: multiStatements")

	script := "SELECT 1; SELECT 2"
	tree, err := dorisparser.Parse(script)
	if err != nil {
		panic(err)
	}
	selects := 0
	items, nodes, tokenItems := 0, 0, 0
	tree.Walk(func(child dorisparser.Child) {
		items++
		if child.IsToken() {
			tokenItems++
			if child.(*dorisparser.Token).Name == "SELECT" {
				selects++
			}
			return
		}
		nodes++
	})
	fmt.Printf("rule=%s children=%d\n", tree.Rule, len(tree.Children))
	fmt.Printf("statements=%d\n", len(tree.FindAll("statement")))
	fmt.Printf("select keywords=%d\n", selects)

	// -------------------------------------------------------------------
	section("any grammar rule can be the entry point")

	for _, entry := range []struct{ rule, text string }{
		{"singleStatement", "select 1"},
		{"expressionWithEof", "a + 1 * f(b)"},
		{"query", "select * from t"},
		{"statement", "insert into t values (1)"},
	} {
		node, err := dorisparser.ParseRule(entry.text, entry.rule)
		if err != nil {
			panic(err)
		}
		fmt.Printf("%-18s rule=%s\n", entry.rule, node.Rule)
	}

	// -------------------------------------------------------------------
	section("the s-expression, as the ANTLR reference parser prints it")

	expr, err := dorisparser.ParseExpression("a + 1")
	if err != nil {
		panic(err)
	}
	// Sexpr keeps the alternative labels; SexprRuleNames drops them, which is
	// exactly ANTLR's toStringTree() and what the conformance corpus compares.
	fmt.Printf("with alternatives: %s\n", expr.Sexpr())
	fmt.Printf("rule names only  : %s\n", expr.SexprRuleNames())

	// -------------------------------------------------------------------
	section("walking and searching the tree")

	// Walk visits nodes and tokens in document order; FindAll keeps the nodes
	// of one rule, or of one labelled alternative.
	fmt.Printf("walk items=%d nodes=%d tokens=%d\n", items, nodes, tokenItems)
	fmt.Printf("find_all('query')=%d\n", len(tree.FindAll("query")))
	arithmetic, err := dorisparser.ParseExpression("a + 1 * b")
	if err != nil {
		panic(err)
	}
	fmt.Printf("find_all('arithmeticBinary')=%d\n", len(arithmetic.FindAll("arithmeticBinary")))

	// The raw tree knows its spans; Text slices the original source.
	first := tree.FindAll("statement")[0]
	fmt.Printf("statement[0] span=%d..%d text='%s'\n", first.Start, first.End, first.Text(script))

	// -------------------------------------------------------------------
	section("options")

	// CaseSensitive turns off the keyword folding Doris applies by default;
	// NoBackslashEscapes switches the string literal rules.
	for _, flag := range []bool{false, true} {
		outcome := "ok"
		if _, err := dorisparser.ParseWith("SeLeCt 1", dorisparser.Options{CaseSensitive: flag}); err != nil {
			outcome = "rejected"
		}
		fmt.Printf("case_sensitive=%-5t 'SeLeCt 1' -> %s\n", flag, outcome)
	}

	escaped := `select 'a\'b'`
	for _, flag := range []bool{false, true} {
		var names []string
		for _, token := range dorisparser.TokenizeWith(escaped, dorisparser.Options{NoBackslashEscapes: flag}) {
			if token.Channel == 0 {
				names = append(names, token.Name)
			}
		}
		fmt.Printf("no_backslash_escapes=%-5t -> [%s]\n", flag, strings.Join(names, ", "))
	}
}
