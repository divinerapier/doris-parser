package sql

import (
	"strings"
	"unicode"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

// DefaultHintName is the hint name [SetHintValue] uses when its hintName
// argument is empty.
const DefaultHintName = "SET_VAR"

// HintAssignment is one "key=value" assignment of a hint's argument list.
type HintAssignment struct {
	// Key is the assignment key, without quotes.
	Key string

	// Value is the source text of the value with surrounding whitespace
	// removed; it is empty for "key=".
	Value string
}

// Hint is one hint statement inside a "/*+ ... */" block, for example
// "SET_VAR(a=1)" or "leading(t1 t2)".
//
// Hints are a text level feature: they are recognised with the lexer only, so
// they work on SQL that does not parse.
type Hint struct {
	// Name is the hint name, without quotes, e.g. "SET_VAR" or "leading".
	Name string

	// Args is the raw text between the parentheses, or nil when the hint has
	// no argument list at all ("/*+ BROADCAST */").
	Args *string

	// Assignments are the "key=value" pairs of the argument list, in source
	// order.  Arguments that are not assignments (such as "t1 t2") do not
	// appear here.
	Assignments []HintAssignment

	// Text is the exact source text of the hint statement, e.g.
	// "SET_VAR(a=1)".
	Text string
}

// hintStatement is a parsed hint plus the offsets the mutators need.  All
// offsets are code point offsets into the text the hint was parsed from.
type hintStatement struct {
	name          string
	args          *string
	assignmentsAt []hintAssignment
	text          string
	blockStart    int
	blockEnd      int
	stmtStart     int
	stmtEnd       int
	argsStart     int
}

// hintAssignment is a parsed assignment with the offsets used for in-place
// edits.
type hintAssignment struct {
	key        string
	value      string
	keyStart   int
	valueStart int
	end        int
}

// isIdentifierToken reports whether tok can name a hint or an assignment key:
// an IDENTIFIER on the default channel, or any default-channel token that
// looks like a bare identifier (letters, digits and underscores, starting with
// a letter).
func isIdentifierToken(tok dorisparser.Token) bool {
	if tok.Channel != 0 {
		return false
	}
	if tok.Name == "IDENTIFIER" || tok.Name == "BACKQUOTED_IDENTIFIER" {
		return true
	}
	if tok.Text == "" {
		return false
	}
	first := true
	for _, r := range tok.Text {
		if r != '_' && !unicode.IsLetter(r) && !unicode.IsDigit(r) && !unicode.IsNumber(r) {
			return false
		}
		if first {
			if !unicode.IsLetter(r) {
				return false
			}
			first = false
		}
	}
	return true
}

// defaultChannelTokens returns the significant (non-EOF, default channel)
// tokens of text.
func defaultChannelTokens(text string, opts *Options) []dorisparser.Token {
	all := tokenize(text, opts)
	out := make([]dorisparser.Token, 0, len(all))
	for _, tok := range all {
		if tok.Kind != 0 && tok.Channel == 0 {
			out = append(out, tok)
		}
	}
	return out
}

// parseHintArgs extracts the "k=v" assignments of a hint argument list.  base
// is the code point offset of args inside the text the hint came from.
func parseHintArgs(args string, base int, opts *Options) []hintAssignment {
	runes := []rune(args)
	tokens := defaultChannelTokens(args, opts)
	out := make([]hintAssignment, 0, 4)
	i := 0
	for i < len(tokens) {
		token := tokens[i]
		if !isIdentifierToken(token) {
			i++
			continue
		}
		if i+1 >= len(tokens) || tokens[i+1].Text != "=" {
			i++
			continue
		}
		keyStart := base + token.Start
		valueStart := base + tokens[i+1].End()
		depth := 0
		j := i + 2
		valueEnd := base + len(runes)
		for j < len(tokens) {
			text := tokens[j].Text
			switch text {
			case "(", "[", "{":
				depth++
			case ")", "]", "}":
				if depth > 0 {
					depth--
				}
			}
			if depth == 0 && text == "," {
				valueEnd = base + tokens[j].Start
				break
			}
			if depth == 0 && isIdentifierToken(tokens[j]) && j+1 < len(tokens) && tokens[j+1].Text == "=" {
				valueEnd = base + tokens[j].Start
				break
			}
			j++
		}
		value := strings.TrimSpace(string(runes[valueStart-base : valueEnd-base]))
		end := valueEnd
		for end > valueStart {
			switch runes[end-base-1] {
			case ' ', '\t', ',':
				end--
				continue
			}
			break
		}
		out = append(out, hintAssignment{
			key:        unquote(token.Text),
			value:      value,
			keyStart:   keyStart,
			valueStart: valueStart,
			end:        end,
		})
		i = j
	}
	return out
}

// hintStatements parses every hint statement of text, in source order.
func hintStatements(text string, opts *Options) []hintStatement {
	runes := []rune(text)
	out := make([]hintStatement, 0, 4)
	for _, token := range tokenize(text, opts) {
		if token.Name != "BRACKETED_COMMENT" || !strings.HasPrefix(token.Text, "/*+") {
			continue
		}
		innerStart := token.Start + 3
		innerEnd := token.End()
		closing := innerEnd - 2
		if closing < innerStart {
			closing = innerStart
		}
		if closing <= innerEnd && string(runes[closing:innerEnd]) == "*/" {
			innerEnd -= 2
		}
		inner := string(runes[innerStart:innerEnd])
		tokens := defaultChannelTokens(inner, opts)
		i := 0
		for i < len(tokens) {
			if tokens[i].Text == "," {
				i++
				continue
			}
			nameToken := tokens[i]
			if !isIdentifierToken(nameToken) {
				i++
				continue
			}
			stmtStart := innerStart + nameToken.Start
			stmtEnd := innerStart + nameToken.End()
			var args *string
			argsStart, argsEnd := -1, -1
			i++
			if i < len(tokens) && tokens[i].Text == "(" {
				depth := 0
				j := i
				for j < len(tokens) {
					switch tokens[j].Text {
					case "(":
						depth++
					case ")":
						depth--
					}
					if depth == 0 {
						break
					}
					j++
				}
				if j >= len(tokens) {
					break
				}
				argsStart = innerStart + tokens[i].End()
				argsEnd = innerStart + tokens[j].Start
				value := string(runes[argsStart:argsEnd])
				args = &value
				stmtEnd = innerStart + tokens[j].End()
				i = j + 1
			}
			var assignments []hintAssignment
			if args != nil {
				assignments = parseHintArgs(*args, argsStart, opts)
			}
			out = append(out, hintStatement{
				name:          unquote(nameToken.Text),
				args:          args,
				assignmentsAt: assignments,
				text:          string(runes[stmtStart:stmtEnd]),
				blockStart:    token.Start,
				blockEnd:      token.End(),
				stmtStart:     stmtStart,
				stmtEnd:       stmtEnd,
				argsStart:     argsStart,
			})
		}
	}
	return out
}

// Hints returns every hint statement of text, in source order.
//
// It only runs the lexer, so it works on SQL that does not parse:
//
//	Hints("select /*+ SET_VAR(a=1), leading(t1 t2) */ 1", nil)
//	// [{Name: "SET_VAR", ...}, {Name: "leading", ...}]
//
// A nil opts means [DefaultOptions]; only the no-backslash-escapes and
// case-sensitive options affect the lexer.
func Hints(text string, opts *Options) []Hint {
	parsed := hintStatements(text, opts)
	out := make([]Hint, 0, len(parsed))
	for _, hint := range parsed {
		assignments := make([]HintAssignment, 0, len(hint.assignmentsAt))
		for _, assignment := range hint.assignmentsAt {
			assignments = append(assignments, HintAssignment{Key: assignment.key, Value: assignment.value})
		}
		out = append(out, Hint{
			Name:        hint.name,
			Args:        hint.args,
			Assignments: assignments,
			Text:        hint.text,
		})
	}
	return out
}

// HintValue returns the value of a hint assignment key, or the raw argument
// text of a hint with that name.
//
// Assignment keys win over hint names and the comparison is case insensitive.
// An empty value or an argument-less hint yields "", with ok true; no match at
// all yields "", false.
func HintValue(text, key string, opts *Options) (string, bool) {
	parsed := hintStatements(text, opts)
	for _, hint := range parsed {
		for _, assignment := range hint.assignmentsAt {
			if !strings.EqualFold(assignment.key, key) {
				continue
			}
			return assignment.value, true
		}
	}
	for _, hint := range parsed {
		if !strings.EqualFold(hint.name, key) {
			continue
		}
		if hint.args == nil {
			return "", true
		}
		return *hint.args, true
	}
	return "", false
}

// hintNameArgs is one (name, args) pair used to render a normalized block.
type hintNameArgs struct {
	name string
	args *string
}

// renderHintBlock normalizes a block's statements to "/*+ A(...), B(...) */".
func renderHintBlock(statements []hintNameArgs) string {
	rendered := make([]string, 0, len(statements))
	for _, statement := range statements {
		if statement.args == nil {
			rendered = append(rendered, statement.name)
			continue
		}
		rendered = append(rendered, statement.name+"("+*statement.args+")")
	}
	return "/*+ " + strings.Join(rendered, ", ") + " */"
}

// blockStatements returns the hints that belong to one block.
func blockStatements(parsed []hintStatement, blockStart int) []hintStatement {
	out := make([]hintStatement, 0, len(parsed))
	for _, hint := range parsed {
		if hint.blockStart == blockStart {
			out = append(out, hint)
		}
	}
	return out
}

// hintAnchor is the offset after which a new hint block belongs: right after
// the first SELECT token, else right after the first token.
func hintAnchor(text string, opts *Options) int {
	tokens := defaultChannelTokens(text, opts)
	if len(tokens) == 0 {
		return 0
	}
	for _, token := range tokens {
		if token.Name == "SELECT" {
			return token.End()
		}
	}
	return tokens[0].End()
}

// insertBlock inserts a fresh hint block at the anchor, with exactly one space
// on each side.
func insertBlock(text, block string, opts *Options) string {
	if strings.TrimSpace(text) == "" {
		return block
	}
	runes := []rune(text)
	anchor := hintAnchor(text, opts)
	after := strings.TrimLeft(string(runes[anchor:]), " ")
	if after != "" {
		return string(runes[:anchor]) + " " + block + " " + after
	}
	return string(runes[:anchor]) + " " + block
}

// SetHint sets or replaces one hint statement by name.
//
// An existing hint with that name is replaced in place; otherwise the hint is
// appended to the first hint block (which is then normalized); otherwise a new
// block is inserted right after the first SELECT token (or after the first
// token when there is none), with one space on each side.
//
// args is the raw argument text, so args == "" renders "name()".  Use
// [SetHintOptional] to express "no argument list at all" ("name") the way
// Python's args=None does.
func SetHint(text, name, args string, opts *Options) string {
	return SetHintOptional(text, name, &args, opts)
}

// SetHintOptional is [SetHint] with an optional argument list: a nil args
// renders a bare hint ("/*+ name */"), a non-nil args renders
// "name(args)" (including the empty string, which renders "name()").
func SetHintOptional(text, name string, args *string, opts *Options) string {
	runes := []rune(text)
	parsed := hintStatements(text, opts)
	for _, hint := range parsed {
		if !strings.EqualFold(hint.name, name) {
			continue
		}
		replacement := name
		if args != nil {
			replacement = name + "(" + *args + ")"
		}
		return string(runes[:hint.stmtStart]) + replacement + string(runes[hint.stmtEnd:])
	}
	if len(parsed) > 0 {
		blockStart := parsed[0].blockStart
		block := blockStatements(parsed, blockStart)
		statements := make([]hintNameArgs, 0, len(block)+1)
		for _, hint := range block {
			statements = append(statements, hintNameArgs{name: hint.name, args: hint.args})
		}
		statements = append(statements, hintNameArgs{name: name, args: args})
		return string(runes[:blockStart]) + renderHintBlock(statements) + string(runes[block[len(block)-1].blockEnd:])
	}
	return insertBlock(text, renderHintBlock([]hintNameArgs{{name: name, args: args}}), opts)
}

// SetHintValue adds or updates a "key=value" assignment.
//
// An existing assignment with that key is updated in place (keeping the
// surrounding characters); otherwise the assignment is appended to an existing
// hint named hintName, or a new "/*+ hintName(key=value) */" block is created.
// An empty hintName means [DefaultHintName].
func SetHintValue(text, key, value, hintName string, opts *Options) string {
	if hintName == "" {
		hintName = DefaultHintName
	}
	runes := []rune(text)
	parsed := hintStatements(text, opts)
	for _, hint := range parsed {
		for _, assignment := range hint.assignmentsAt {
			if !strings.EqualFold(assignment.key, key) {
				continue
			}
			return string(runes[:assignment.valueStart]) + value + string(runes[assignment.end:])
		}
	}
	for _, hint := range parsed {
		if !strings.EqualFold(hint.name, hintName) {
			continue
		}
		var replacement string
		if hint.args == nil {
			replacement = hint.name + "(" + key + "=" + value + ")"
		} else {
			replacement = hint.name + "(" + strings.TrimRight(*hint.args, " \t\r\n\f\v") + ", " + key + "=" + value + ")"
		}
		return string(runes[:hint.stmtStart]) + replacement + string(runes[hint.stmtEnd:])
	}
	if len(parsed) > 0 {
		blockStart := parsed[0].blockStart
		block := blockStatements(parsed, blockStart)
		statements := make([]hintNameArgs, 0, len(block)+1)
		for _, hint := range block {
			statements = append(statements, hintNameArgs{name: hint.name, args: hint.args})
		}
		replaced := false
		for index, statement := range statements {
			if !strings.EqualFold(statement.name, hintName) {
				continue
			}
			combined := key + "=" + value
			if statement.args != nil && *statement.args != "" {
				combined = *statement.args + ", " + combined
			}
			statements[index] = hintNameArgs{name: statement.name, args: &combined}
			replaced = true
			break
		}
		if !replaced {
			combined := key + "=" + value
			statements = append(statements, hintNameArgs{name: hintName, args: &combined})
		}
		return string(runes[:blockStart]) + renderHintBlock(statements) + string(runes[block[len(block)-1].blockEnd:])
	}
	combined := key + "=" + value
	return insertBlock(text, renderHintBlock([]hintNameArgs{{name: hintName, args: &combined}}), opts)
}

// tidyArgs removes the leftover separators and spacing after an assignment was
// cut out of an argument list.
func tidyArgs(args string) string {
	out := strings.TrimSpace(args)
	for strings.Contains(out, "  ") {
		out = strings.ReplaceAll(out, "  ", " ")
	}
	for strings.Contains(out, ", ,") {
		out = strings.ReplaceAll(out, ", ,", ",")
	}
	for strings.Contains(out, ",,") {
		out = strings.ReplaceAll(out, ",,", ",")
	}
	out = strings.TrimSpace(out)
	for strings.HasPrefix(out, ",") {
		out = strings.TrimSpace(out[1:])
	}
	for strings.HasSuffix(out, ",") {
		out = strings.TrimSpace(out[:len(out)-1])
	}
	for strings.Contains(out, ", )") {
		out = strings.ReplaceAll(out, ", )", ")")
	}
	out = strings.ReplaceAll(out, " ,", ",")
	return out
}

// hintEdit is one replacement of a code point range.
type hintEdit struct {
	start       int
	end         int
	replacement string
}

// RemoveHint removes a hint statement by name, or an assignment by key.
//
// A hint whose name matches is dropped whole; otherwise every assignment with
// that key is removed, a hint statement left without arguments is dropped too,
// and a block left without statements is removed (with one preceding space).
// A modified block is normalized.
func RemoveHint(text, key string, opts *Options) string {
	runes := []rune(text)
	parsed := hintStatements(text, opts)
	if len(parsed) == 0 {
		return text
	}
	edits := make([]hintEdit, 0, 4)
	blocks := make([]int, 0, 4)
	byBlock := make(map[int][]hintStatement, 4)
	for _, hint := range parsed {
		if _, ok := byBlock[hint.blockStart]; !ok {
			blocks = append(blocks, hint.blockStart)
		}
		byBlock[hint.blockStart] = append(byBlock[hint.blockStart], hint)
	}
	for _, blockStart := range blocks {
		block := byBlock[blockStart]
		kept := make([]hintNameArgs, 0, len(block))
		changed := false
		for _, hint := range block {
			if strings.EqualFold(hint.name, key) {
				changed = true
				continue
			}
			args := hint.args
			if args != nil {
				dropped := make([]hintAssignment, 0, len(hint.assignmentsAt))
				for _, assignment := range hint.assignmentsAt {
					if strings.EqualFold(assignment.key, key) {
						dropped = append(dropped, assignment)
					}
				}
				if len(dropped) > 0 {
					changed = true
					newArgs := []rune(*args)
					sortAssignmentsDescending(dropped)
					for _, assignment := range dropped {
						relStart := assignment.keyStart - hint.argsStart
						relEnd := assignment.end - hint.argsStart
						newArgs = append(newArgs[:relStart], newArgs[relEnd:]...)
					}
					tidied := tidyArgs(string(newArgs))
					if tidied == "" {
						// The statement only carried the removed assignment.
						continue
					}
					args = &tidied
				}
			}
			kept = append(kept, hintNameArgs{name: hint.name, args: args})
		}
		if !changed {
			continue
		}
		if len(kept) > 0 {
			edits = append(edits, hintEdit{
				start:       block[0].blockStart,
				end:         block[len(block)-1].blockEnd,
				replacement: renderHintBlock(kept),
			})
			continue
		}
		start := block[0].blockStart
		if start > 0 && runes[start-1] == ' ' {
			start--
		}
		edits = append(edits, hintEdit{start: start, end: block[len(block)-1].blockEnd})
	}
	// Apply right to left so that earlier offsets stay valid.
	sortEditsDescending(edits)
	for _, edit := range edits {
		text = string(runes[:edit.start]) + edit.replacement + string(runes[edit.end:])
		runes = []rune(text)
	}
	return text
}

// sortAssignmentsDescending sorts assignments by start offset, descending.
func sortAssignmentsDescending(assignments []hintAssignment) {
	for i := 1; i < len(assignments); i++ {
		for j := i; j > 0 && assignments[j].keyStart > assignments[j-1].keyStart; j-- {
			assignments[j], assignments[j-1] = assignments[j-1], assignments[j]
		}
	}
}

// sortEditsDescending sorts edits by start offset, descending.
func sortEditsDescending(edits []hintEdit) {
	for i := 1; i < len(edits); i++ {
		for j := i; j > 0 && edits[j].start > edits[j-1].start; j-- {
			edits[j], edits[j-1] = edits[j-1], edits[j]
		}
	}
}

// ClearHints removes every "/*+ ... */" hint block from text, including one
// preceding space per block.  Ordinary comments are preserved.
func ClearHints(text string, opts *Options) string {
	runes := []rune(text)
	spans := make([][2]int, 0, 4)
	for _, token := range tokenize(text, opts) {
		if token.Name == "BRACKETED_COMMENT" && strings.HasPrefix(token.Text, "/*+") {
			spans = append(spans, [2]int{token.Start, token.End()})
		}
	}
	// Right to left keeps the earlier offsets valid.
	for i := 1; i < len(spans); i++ {
		for j := i; j > 0 && spans[j][0] > spans[j-1][0]; j-- {
			spans[j], spans[j-1] = spans[j-1], spans[j]
		}
	}
	for _, span := range spans {
		start, end := span[0], span[1]
		if start > 0 && runes[start-1] == ' ' {
			start--
		}
		text = string(runes[:start]) + string(runes[end:])
		runes = []rune(text)
	}
	return text
}
