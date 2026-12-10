package sql

import (
	"strings"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

// defaultIndent is the indentation [Statement.Formatted] is produced with.
const defaultIndent = 2

// breakBefore are the keywords that start a new line (when they are not the
// first token and do not directly follow an opening parenthesis or bracket).
var breakBefore = map[string]bool{
	"SELECT":    true,
	"FROM":      true,
	"WHERE":     true,
	"GROUP":     true,
	"HAVING":    true,
	"QUALIFY":   true,
	"ORDER":     true,
	"LIMIT":     true,
	"OFFSET":    true,
	"UNION":     true,
	"INTERSECT": true,
	"EXCEPT":    true,
	"JOIN":      true,
	"ON":        true,
	"VALUES":    true,
	"SET":       true,
	"WITH":      true,
}

// noSpaceBefore are the tokens glued to the previous one.
var noSpaceBefore = map[string]bool{",": true, ")": true, ";": true, "]": true, ".": true}

// noSpaceAfter are the tokens glued to the next one.
var noSpaceAfter = map[string]bool{"(": true, "[": true, ".": true}

// FormatSQL reformats text token by token: one clause per line, a single space
// between tokens except next to brackets and dots, and nested clauses indented
// by indent spaces per parenthesis level.
//
// It does not change keyword case and does not reorder expressions.  The result
// has no trailing newline; empty input yields the empty string.  A negative
// indent behaves like zero.
func FormatSQL(text string, indent int) string {
	return formatTokens(keptTokens(text), indent)
}

// keptTokens tokenizes text and drops the tokens the formatter ignores: EOF and
// whitespace.  Comments survive, because they are part of the layout.
func keptTokens(text string) []dorisparser.Token {
	tokens := dorisparser.TokenizeWith(text, dorisparser.Options{})
	kept := make([]dorisparser.Token, 0, len(tokens))
	for _, token := range tokens {
		if token.Kind == 0 {
			continue
		}
		if token.Channel == 0 || ((token.Channel == 1 || token.Channel == 2) && token.Name != "WS") {
			kept = append(kept, token)
		}
	}
	return kept
}

// formatTokens renders one line per clause, indented by paren depth.
func formatTokens(tokens []dorisparser.Token, indent int) string {
	if indent < 0 {
		indent = 0
	}
	var out strings.Builder
	depth := 0
	prev := ""
	havePrev := false
	for i := range tokens {
		text := tokens[i].Text
		upper := strings.ToUpper(text)
		switch {
		case !havePrev:
			out.WriteString(text)
		case breakBefore[upper] && !noSpaceAfter[prev]:
			out.WriteByte('\n')
			out.WriteString(strings.Repeat(" ", indent*depth))
			out.WriteString(text)
		case noSpaceBefore[text] || noSpaceAfter[prev]:
			out.WriteString(text)
		default:
			out.WriteByte(' ')
			out.WriteString(text)
		}
		switch text {
		case "(", "[":
			depth++
		case ")", "]":
			if depth > 0 {
				depth--
			}
		}
		prev = text
		havePrev = true
	}
	return out.String()
}
