package sql

import (
	"strings"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

// tokenize runs the low-level lexer with the lexer-relevant high-level
// options; the EOF token is included.
func tokenize(text string, opts *Options) []dorisparser.Token {
	if opts == nil {
		opts = DefaultOptions()
	}
	return dorisparser.TokenizeWith(text, dorisparser.Options{
		NoBackslashEscapes: opts.NoBackslashEscapes,
		CaseSensitive:      opts.CaseSensitive,
	})
}

// SplitSQL splits a script into its individual statements without parsing
// them, so it works on SQL the parser would reject.
//
// Only top-level semicolons split: a semicolon inside a string literal, a
// backquoted identifier, a comment or a parenthesised expression does not.
// Every returned statement is trimmed and carries no trailing semicolon, and a
// piece without any real (default channel) token - a trailing comment, say -
// is dropped.  Empty input yields an empty slice.
//
//	SplitSQL("select 1; insert into t values (2);", nil)
//	// ["select 1", "insert into t values (2)"]
//	SplitSQL("select ';' as s; -- trailing", nil)
//	// ["select ';' as s"]
//
// A nil opts means [DefaultOptions].
func SplitSQL(text string, opts *Options) []string {
	runes := []rune(text)
	parts := make([]string, 0, 4)
	start := 0
	depth := 0
	seen := false
	for _, token := range tokenize(text, opts) {
		if token.Kind == 0 {
			break
		}
		if token.Channel != 0 {
			continue
		}
		switch {
		case token.Text == "(" || token.Text == "[":
			depth++
		case token.Text == ")" || token.Text == "]":
			if depth > 0 {
				depth--
			}
		case token.Text == ";" && depth == 0:
			if seen {
				if piece := strings.TrimSpace(string(runes[start:token.Start])); piece != "" {
					parts = append(parts, piece)
				}
			}
			start = token.End()
			seen = false
			continue
		}
		seen = true
	}
	if seen {
		if piece := strings.TrimSpace(string(runes[start:])); piece != "" {
			parts = append(parts, piece)
		}
	}
	return parts
}
