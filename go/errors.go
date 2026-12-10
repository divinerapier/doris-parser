package dorisparser

import (
	"errors"
	"fmt"
	"strconv"
	"strings"
)

// ErrUnknownRule is wrapped by the error returned when an entry point names a
// parser rule that does not exist in the generated tables.
var ErrUnknownRule = errors.New("unknown parser rule")

// ParseError describes a syntax error.
//
// Line, Column and Offset locate the furthest token the parser managed to
// reach (Offset is a code point offset; Line and Column are 1-based).  Expected
// holds the sorted, de-duplicated display names of the tokens that could have
// continued the parse there, and RuleStack the rule names that were active.
//
// ParseError mirrors the Python reference implementation: the message is
// available as Message, while Error reports the position and the expectation
// set only.
type ParseError struct {
	// Message is a human readable summary, e.g. "unexpected input 'from'".
	Message string

	// Line is the 1-based line of the offending token (0 when unknown).
	Line int

	// Column is the 1-based column of the offending token (0 when unknown).
	Column int

	// Offset is the code point offset of the offending token.
	Offset int

	// Expected are the display names of the tokens that would have been
	// accepted at the failure position, sorted and de-duplicated.
	Expected []string

	// RuleStack are the parser rules that were active at the failure.
	RuleStack []string
}

// MaxExpectedInMessage is how many expected token names [ParseError.Error]
// prints before summarising the rest as "(+N more)".
const MaxExpectedInMessage = 12

// Error implements [error] using the same wording as the Python reference:
//
//	syntax error at line L:C: <message> expecting a, b (+N more)
//
// The position reads "input" when Line is 0 (for example when the recursion
// guard fires).
func (e *ParseError) Error() string {
	loc := "input"
	if e.Line != 0 {
		loc = fmt.Sprintf("line %d:%d", e.Line, e.Column)
	}
	var b strings.Builder
	b.WriteString("syntax error at ")
	b.WriteString(loc)
	b.WriteString(": ")
	b.WriteString(e.Message)
	if len(e.Expected) > 0 {
		shown := e.Expected
		if len(shown) > MaxExpectedInMessage {
			shown = shown[:MaxExpectedInMessage]
		}
		b.WriteString(" expecting ")
		b.WriteString(strings.Join(shown, ", "))
		if n := len(e.Expected) - len(shown); n > 0 {
			fmt.Fprintf(&b, " (+%d more)", n)
		}
	}
	return b.String()
}

// quoteText renders s exactly the way Python's repr does, so that error
// messages are identical in both runtimes.  Python picks double quotes when the
// text contains a single quote and no double quote, and escapes a character
// only when it is the chosen quote, a backslash, or not printable.
func quoteText(s string) string {
	quote := byte('\'')
	if strings.ContainsRune(s, '\'') && !strings.ContainsRune(s, '"') {
		quote = '"'
	}
	var b strings.Builder
	b.WriteByte(quote)
	for _, r := range s {
		switch {
		case r == '\\':
			b.WriteString(`\\`)
		case r == rune(quote):
			b.WriteByte('\\')
			b.WriteRune(r)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case !strconv.IsPrint(r):
			switch {
			case r <= 0xFF:
				fmt.Fprintf(&b, `\x%02x`, r)
			case r <= 0xFFFF:
				fmt.Fprintf(&b, `\u%04x`, r)
			default:
				fmt.Fprintf(&b, `\U%08x`, r)
			}
		default:
			b.WriteRune(r)
		}
	}
	b.WriteByte(quote)
	return b.String()
}
