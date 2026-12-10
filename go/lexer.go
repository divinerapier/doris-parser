package dorisparser

import (
	"unicode"
)

// Lexer command kinds, as encoded in the generated tables.
const (
	cmdNone    int32 = 0
	cmdSkip    int32 = 1
	cmdChannel int32 = 2
	cmdType    int32 = 3
	cmdMore    int32 = 4
)

// Channel values.
const (
	channelDefault int32 = 0
	channelHidden  int32 = 1
	channelComment int32 = 2
)

// eofKind is the kind of the end-of-input token; no lexer rule has kind 0.
const eofKind int32 = 0

// specialCommands maps the kind of a hand written special rule to the command
// it carries.  The generated tables only declare one special rule
// (nested block comments), but the map keeps the runtime generic.
var specialCommands = func() map[int32]tokenCommand {
	m := make(map[int32]tokenCommand, len(lexerSpecial))
	for i := range lexerSpecial {
		m[lexerSpecial[i].kind] = lexerSpecial[i].command
	}
	return m
}()

// lexer turn a source string into tokens with a DFA driven longest-match scan.
type lexer struct {
	src  []rune
	dfa  *automaton
	fold bool
}

// newLexer prepares a scanner.  noBackslashEscapes selects the second DFA
// variant (the one used by Doris when NO_BACKSLASH_ESCAPES is enabled) and fold
// enables the case insensitive keyword matching Doris uses by default.
func newLexer(sql string, noBackslashEscapes, fold bool) *lexer {
	idx := 0
	if noBackslashEscapes && len(lexerVariants) > 1 {
		idx = 1
	}
	return &lexer{
		src:  []rune(sql),
		dfa:  &lexerVariants[idx],
		fold: fold,
	}
}

// step follows one code point from state; it returns -1 when no edge matches.
func (a *automaton) step(state, cp int32) int32 {
	lo := a.edgeOff[state]
	hi := a.edgeOff[state+1]
	for lo < hi {
		mid := (lo + hi) / 2
		switch {
		case cp < a.edgeLo[mid]:
			hi = mid
		case cp > a.edgeHi[mid]:
			lo = mid + 1
		default:
			return a.edgeTo[mid]
		}
	}
	return -1
}

// foldRune mirrors java.lang.Character.toUpperCase for a single code point,
// which is what the Doris lexer applies before consulting the DFA.
func foldRune(r rune) rune {
	if r >= 'a' && r <= 'z' {
		return r - ('a' - 'A')
	}
	return unicode.ToUpper(r)
}

// acceptPredicate evaluates one of the accept-time predicates named by the
// generated tables against the code point that follows a candidate token.
func acceptPredicate(name string, src []rune, pos int, fold bool) bool {
	nxt := rune(-1)
	if pos < len(src) {
		nxt = src[pos]
		if fold {
			nxt = foldRune(nxt)
		}
	}
	switch name {
	case "is_valid_decimal":
		// Mirrors DorisLexer.isValidDecimal(): the character following the
		// token must not be able to continue an identifier.  As in the Java
		// original the check is case sensitive on the already folded stream,
		// so lower case letters do not invalidate a decimal.
		if nxt >= 0x41 && nxt <= 0x5A { // 'A'..'Z'
			return false
		}
		if nxt >= 0x30 && nxt <= 0x39 { // '0'..'9'
			return false
		}
		return nxt != 0x5F // '_'
	default:
		panic("dorisparser: unknown lexer accept predicate " + quoteText(name))
	}
}

// nestedBlockComment matches a /* ... */ comment starting at i and returns its
// length in code points (0 when it cannot be closed).
//
// It mirrors the ANTLR lexer semantics of
// `COMMENT_START ( BRACKETED_COMMENT | . )*? '*/'`: the lazy loop exits at the
// first `*/` that is not consumed by a *complete* nested comment, and a nested
// comment that cannot be closed degrades to ordinary characters.  loop[j] is
// the end offset of the loop scanning from j (-1 when it cannot terminate);
// computing it right to left keeps the scan linear.
func nestedBlockComment(src []rune, i int) int {
	n := len(src)
	if i+1 >= n || src[i] != '/' || src[i+1] != '*' {
		return 0
	}
	if findCloseComment(src, i+2) < 0 {
		return 0 // nothing can close this comment
	}
	loop := make([]int32, n+1)
	for j := range loop {
		loop[j] = -1
	}
	for j := n - 1; j > i; j-- {
		switch {
		case j+1 < n && src[j] == '*' && src[j+1] == '/':
			loop[j] = int32(j + 2)
		case j+1 < n && src[j] == '/' && src[j+1] == '*':
			inner := int32(-1)
			if j+2 <= n {
				inner = loop[j+2]
			}
			r := int32(-1)
			if inner > 0 && int(inner) <= n {
				r = loop[inner]
			}
			if r < 0 {
				r = loop[j+1]
			}
			loop[j] = r
		default:
			loop[j] = loop[j+1]
		}
	}
	end := int32(-1)
	if i+2 <= n {
		end = loop[i+2]
	}
	if end < 0 {
		return 0
	}
	return int(end) - i
}

// findCloseComment returns the index of the first `*/` at or after from, or -1.
func findCloseComment(src []rune, from int) int {
	for j := from; j+1 < len(src); j++ {
		if src[j] == '*' && src[j+1] == '/' {
			return j
		}
	}
	return -1
}

// scanSpecial runs every hand written special rule at pos and returns the
// longest match (ties broken by the lower token kind).
func (lx *lexer) scanSpecial(pos int) (kind int32, length int) {
	for i := range lexerSpecial {
		sp := &lexerSpecial[i]
		var ln int
		switch sp.matcher {
		case "nested_block_comment":
			ln = nestedBlockComment(lx.src, pos)
		default:
			panic("dorisparser: unsupported special lexer rule " + quoteText(sp.matcher))
		}
		if ln != 0 && (ln > length || (ln == length && sp.kind < kind)) {
			kind, length = sp.kind, ln
		}
	}
	return kind, length
}

// scanDFA returns the longest token the DFA accepts at pos, honouring the
// accept-time predicates of the matched rules.
func (lx *lexer) scanDFA(pos int) (kind int32, length int) {
	state := int32(0)
	p := pos
	src := lx.src
	accept := lx.dfa.accept
	for p < len(src) {
		cp := src[p]
		if lx.fold {
			cp = foldRune(cp)
		}
		state = lx.dfa.step(state, cp)
		if state < 0 {
			break
		}
		p++
		k := accept[state]
		if k == 0 {
			continue
		}
		pred := ""
		if int(k)-1 < len(lexerRuleAcceptPred) {
			pred = lexerRuleAcceptPred[k-1]
		}
		if pred == "" || acceptPredicate(pred, src, p, lx.fold) {
			kind = k
			length = p - pos
		}
	}
	return kind, length
}

// tokenize scans the whole input and appends the EOF token.
func (lx *lexer) tokenize() []Token {
	src := lx.src
	n := len(src)
	toks := make([]Token, 0, n/3+1)
	pos, line, col := 0, 1, 1
	for pos < n {
		kind, length := lx.scanDFA(pos)
		skind, slen := lx.scanSpecial(pos)
		if slen > length || (slen == length && slen != 0 && skind < kind) {
			kind, length = skind, slen
		}
		if length == 0 {
			// The generated grammar ends in an UNRECOGNIZED catch-all, so this
			// cannot happen for tables produced by tools/doris_grammar.  The
			// Python reference raises LexError here; Tokenize has no error
			// return, so degrade to a one code point UNRECOGNIZED token, which
			// the parser then reports as a syntax error.
			kind, length = 0, 1
		}
		text := string(src[pos : pos+length])
		cmd, ok := specialCommands[kind]
		if !ok && kind > 0 && int(kind)-1 < len(lexerRuleCommands) {
			cmd = lexerRuleCommands[kind-1]
		}
		channel := channelDefault
		emit := true
		switch cmd.kind {
		case cmdNone:
			// nothing to do
		case cmdSkip:
			emit = false
		case cmdChannel:
			channel = cmd.value
		case cmdType:
			if cmd.value != 0 {
				kind = cmd.value
			}
		case cmdMore:
			// unused by this grammar; keep the text flowing, as Python does
			emit = false
		default:
			panic("dorisparser: unknown lexer command kind")
		}
		if emit {
			name := "UNRECOGNIZED"
			if kind > 0 && int(kind) <= len(tokenNames) {
				name = tokenNames[kind-1]
			}
			toks = append(toks, Token{
				Kind:    kind,
				Name:    name,
				Text:    text,
				Line:    line,
				Column:  col,
				Channel: channel,
				Start:   pos,
			})
		}
		for _, ch := range src[pos : pos+length] {
			if ch == '\n' {
				line++
				col = 1
			} else {
				col++
			}
		}
		pos += length
	}
	toks = append(toks, Token{Kind: eofKind, Name: "EOF", Line: line, Column: col, Channel: channelDefault, Start: n})
	return toks
}
