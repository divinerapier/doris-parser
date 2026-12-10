// Command dorisparser parses Apache Doris SQL from the command line.
//
// Usage:
//
//	dorisparser [flags] [SQL...]
//
// The SQL is the concatenation of the positional arguments; with no arguments
// it is read from standard input.  By default the canonical s-expression of the
// parse tree is printed, which can be diffed directly against the Python and
// Rust runtimes.
//
//	dorisparser "select 1 + 2"
//	echo "select 1" | dorisparser -json
//	dorisparser -rule query -case-sensitive "SELECT 1"
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

func main() {
	rule := flag.String("rule", dorisparser.DefaultEntry, "parser entry rule (any DorisParser.g4 rule name)")
	asJSON := flag.Bool("json", false, "print the parse tree as JSON instead of an s-expression")
	caseSensitive := flag.Bool("case-sensitive", false, "match keywords case sensitively")
	noBackslashEscapes := flag.Bool("no-backslash-escapes", false, "lex string literals with NO_BACKSLASH_ESCAPES")
	batch := flag.Bool("batch", false, "read escaped statements from stdin (one per line) and print OK<TAB>tree or FAIL<TAB>error")

	flag.Usage = func() {
		fmt.Fprintf(flag.CommandLine.Output(), "usage: %s [-rule RULE] [-json] [-case-sensitive] [-no-backslash-escapes] [SQL...]\n", os.Args[0])
		fmt.Fprintln(flag.CommandLine.Output(), "\nSQL is read from the arguments, or from standard input when none are given.")
		flag.PrintDefaults()
	}
	flag.Parse()

	if *batch {
		runBatch(*rule, *caseSensitive, *noBackslashEscapes)
		return
	}

	sql, err := readSQL()
	if err != nil {
		fatal(err)
	}

	tree, err := dorisparser.ParseWith(sql, dorisparser.Options{
		Entry:              *rule,
		CaseSensitive:      *caseSensitive,
		NoBackslashEscapes: *noBackslashEscapes,
	})
	if err != nil {
		fatal(err)
	}

	if !*asJSON {
		fmt.Println(tree.Sexpr())
		return
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	enc.SetEscapeHTML(false)
	if err := enc.Encode(nodeJSON(tree)); err != nil {
		fatal(err)
	}
}

// readSQL joins the positional arguments, or reads standard input when there
// are none (and refuses to block on an interactive terminal).
func readSQL() (string, error) {
	if flag.NArg() > 0 {
		return strings.Join(flag.Args(), " "), nil
	}
	if fi, err := os.Stdin.Stat(); err == nil && fi.Mode()&os.ModeCharDevice != 0 {
		flag.Usage()
		os.Exit(2)
	}
	data, err := io.ReadAll(os.Stdin)
	if err != nil {
		return "", err
	}
	return string(data), nil
}

// runBatch parses escaped statements from standard input, one per line, and
// prints "OK<TAB><tree>" or "FAIL<TAB><error>" for each of them.  The tree uses
// rule names only, matching the ANTLR reference.  It is the entry point used by
// the official test harness.
func runBatch(rule string, caseSensitive, noBackslashEscapes bool) {
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 0, 1<<20), 1<<26)
	out := bufio.NewWriter(os.Stdout)
	defer out.Flush()
	opts := dorisparser.Options{
		Entry:              rule,
		CaseSensitive:      caseSensitive,
		NoBackslashEscapes: noBackslashEscapes,
	}
	for in.Scan() {
		sql := unescapeLine(in.Text())
		tree, err := dorisparser.ParseWith(sql, opts)
		if err != nil {
			msg := strings.ReplaceAll(err.Error(), "\n", " ")
			fmt.Fprintf(out, "FAIL\t%s\n", msg)
			continue
		}
		fmt.Fprintf(out, "OK\t%s\n", tree.SexprRuleNames())
	}
	if err := in.Err(); err != nil {
		fatal(err)
	}
}

// unescapeLine decodes the shared one-line escaping (\\, \n, \r, \t).
func unescapeLine(s string) string {
	if !strings.ContainsRune(s, '\\') {
		return s
	}
	var b strings.Builder
	b.Grow(len(s))
	for i := 0; i < len(s); i++ {
		c := s[i]
		if c != '\\' || i+1 >= len(s) {
			b.WriteByte(c)
			continue
		}
		i++
		switch s[i] {
		case 'n':
			b.WriteByte('\n')
		case 't':
			b.WriteByte('\t')
		case 'r':
			b.WriteByte('\r')
		default:
			b.WriteByte(s[i])
		}
	}
	return b.String()
}

func fatal(err error) {
	fmt.Fprintln(os.Stderr, "dorisparser:", err)
	os.Exit(1)
}

// jsonToken mirrors one token of the tree.
type jsonToken struct {
	Token   string `json:"token"`
	Text    string `json:"text"`
	Line    int    `json:"line"`
	Column  int    `json:"column"`
	Channel int32  `json:"channel"`
	Start   int    `json:"start"`
}

// jsonNode is the JSON form of a parse tree node.
type jsonNode struct {
	Rule     string           `json:"rule"`
	Alt      string           `json:"alt,omitempty"`
	Start    int              `json:"start"`
	End      int              `json:"end"`
	Labels   map[string][]int `json:"labels,omitempty"`
	Children []any            `json:"children"`
	Sexpr    string           `json:"sexpr"`
}

func nodeJSON(n *dorisparser.Node) jsonNode {
	out := jsonNode{
		Rule:     n.Rule,
		Alt:      n.Alt,
		Start:    n.Start,
		End:      n.End,
		Labels:   n.Labels,
		Children: make([]any, 0, len(n.Children)),
		Sexpr:    n.Sexpr(),
	}
	for _, c := range n.Children {
		switch child := c.(type) {
		case *dorisparser.Node:
			out.Children = append(out.Children, nodeJSON(child))
		case *dorisparser.Token:
			out.Children = append(out.Children, jsonToken{
				Token:   child.Name,
				Text:    child.Text,
				Line:    child.Line,
				Column:  child.Column,
				Channel: child.Channel,
				Start:   child.Start,
			})
		}
	}
	return out
}
