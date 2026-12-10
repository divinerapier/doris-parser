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

// DorisError is the marker interface implemented by the syntax errors this
// package reports, so that callers can recognise "a Doris parser error" without
// knowing the concrete type:
//
//	var derr dorisparser.DorisError
//	if errors.As(err, &derr) {
//		// a *dorisparser.ParseError, or a *sql.RewriteError from the
//		// high-level package, which implements the same marker
//	}
//
// The interface is structural: the high-level package's *sql.RewriteError also
// satisfies it, so [IsDorisError] covers parse failures and rewrite failures
// alike, wrapped ones included.
type DorisError interface {
	error

	// DorisError is a marker method; it carries no information.
	DorisError()
}

// IsDorisError reports whether err is a Doris parser error: a *[ParseError], or
// any error - including a *sql.RewriteError or a wrapper around either - that
// implements the [DorisError] marker interface.  A nil err is never a Doris
// error.
//
// An unknown entry rule is a configuration mistake rather than a syntax error:
// it wraps [ErrUnknownRule] and is matched with errors.Is, not with this
// predicate.
func IsDorisError(err error) bool {
	if err == nil {
		return false
	}
	var target DorisError
	return errors.As(err, &target)
}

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

// DorisError implements [DorisError], marking every *[ParseError] as a Doris
// parser error so that [IsDorisError] and errors.As can recognise it.
func (e *ParseError) DorisError() {}

// Compile-time proof that *ParseError carries the marker.
var _ DorisError = (*ParseError)(nil)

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
