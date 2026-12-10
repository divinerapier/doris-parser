package dorisparser

import (
	"fmt"
	"sort"
	"strconv"
	"sync"
)

// Parser VM opcodes; they must match tools/doris_grammar/parser_gen.py.
const (
	opToken       int32 = 1
	opSet         int32 = 2
	opNotSet      int32 = 3
	opAny         int32 = 4
	opEOF         int32 = 5
	opRule        int32 = 6
	opRulePrec    int32 = 7
	opSplit       int32 = 8
	opJmp         int32 = 9
	opStar        int32 = 10
	opPlus        int32 = 11
	opOpt         int32 = 12
	opBlockEnd    int32 = 13
	opLabelMark   int32 = 14
	opLabelAttach int32 = 15
	opPred        int32 = 16
	opAltEnd      int32 = 17
	opChoice      int32 = 18
	opCheckFollow int32 = 19
)

// abortParse unwinds the VM when the parse cannot continue at all (recursion
// guard or step budget).  It is recovered in parser.parse.
type abortParse struct{ err *ParseError }

// savePoint is the complete backtrackable state at a choice point.  Only these
// four values ever need restoring: the token position, the number of children
// and label events of the node the choice was made in, and the depth of the
// label mark stack.
type savePoint struct {
	pos       int
	nchildren int
	nevents   int
	nmarks    int
}

// mark is a LABEL_MARK stack entry.
type mark struct {
	node       *Node
	childIndex int
}

// parser executes the compiled grammar program against a token stream.
type parser struct {
	toks []Token // default-channel tokens, always terminated by EOF
	pos  int

	maxDepth int
	maxSteps int
	steps    int
	depth    int

	marks []mark

	// failure tracking for diagnostics
	maxPos    int
	expected  map[int32]struct{}
	ruleStack []string
	failStack []string

	predValues map[string]bool
}

var (
	ruleIndexOnce sync.Once
	ruleIndex     map[string]int32
)

// ruleByName returns the rule id of a parser rule.
func ruleByName(name string) (int32, bool) {
	ruleIndexOnce.Do(func() {
		ruleIndex = make(map[string]int32, len(parserRuleNames))
		for i, n := range parserRuleNames {
			ruleIndex[n] = int32(i)
		}
	})
	ri, ok := ruleIndex[name]
	return ri, ok
}

// tokenDisplay returns the display text used for a token kind in errors.
func tokenDisplayName(kind int32) string {
	if kind == eofKind {
		return "end of input"
	}
	if kind >= 1 && int(kind) <= len(tokenDisplay) {
		return tokenDisplay[kind-1]
	}
	return "token(" + strconv.Itoa(int(kind)) + ")"
}

// setContains reports whether a token kind belongs to a generated token set.
// The generated sets are sorted ascending, so this is a binary search.
func setContains(setID, kind int32) bool {
	if setID < 0 || int(setID) >= len(parserSets) {
		return false
	}
	s := parserSets[setID]
	lo, hi := 0, len(s)
	for lo < hi {
		mid := int(uint(lo+hi) >> 1)
		if s[mid] < kind {
			lo = mid + 1
		} else {
			hi = mid
		}
	}
	return lo < len(s) && s[lo] == kind
}

// newParser builds a parser over a full token stream (all channels).
func newParser(toks []Token, opts Options) *parser {
	visible := make([]Token, 0, len(toks))
	for i := range toks {
		if toks[i].Channel == channelDefault {
			visible = append(visible, toks[i])
		}
	}
	if len(visible) == 0 || visible[len(visible)-1].Kind != eofKind {
		visible = append(visible, Token{Kind: eofKind, Name: "EOF", Line: 1, Column: 1})
	}
	return &parser{
		toks:     visible,
		maxDepth: opts.MaxDepth,
		maxSteps: opts.MaxSteps,
		maxPos:   -1,
		expected: make(map[int32]struct{}),
		predValues: map[string]bool{
			"ansi_sql":     opts.ANSISQLSyntax,
			"not_ansi_sql": !opts.ANSISQLSyntax,
		},
	}
}

// peek returns the current token; past the end it keeps returning EOF.
func (p *parser) peek() *Token {
	if p.pos < len(p.toks) {
		return &p.toks[p.pos]
	}
	return &p.toks[len(p.toks)-1]
}

// tokenAt returns the token at index i, clamped into range.
func (p *parser) tokenAt(i int) *Token {
	if i < 0 {
		i = 0
	}
	if i >= len(p.toks) {
		i = len(p.toks) - 1
	}
	return &p.toks[i]
}

// altLabel resolves an alternative label id; 0 and unknown ids mean "no label".
func altLabel(id int32) string {
	if id == 0 || id < 0 || int(id) >= len(parserAltLabels) {
		return ""
	}
	return parserAltLabels[id]
}

// fail records a token expectation at the current position.  Only failures at
// (or beyond) the furthest position reached are kept; they drive ParseError.
func (p *parser) fail(kind int32) {
	switch {
	case p.pos > p.maxPos:
		p.maxPos = p.pos
		p.expected = map[int32]struct{}{kind: {}}
		p.failStack = append(p.failStack[:0], p.ruleStack...)
	case p.pos == p.maxPos:
		p.expected[kind] = struct{}{}
	}
}

// syntaxError builds the error reported when the whole parse fails.
func (p *parser) syntaxError(message string) *ParseError {
	tok := p.peek()
	if p.maxPos >= 0 && p.maxPos < len(p.toks) {
		tok = &p.toks[p.maxPos]
	}
	seen := make(map[string]struct{}, len(p.expected))
	for k := range p.expected {
		seen[tokenDisplayName(k)] = struct{}{}
	}
	expected := make([]string, 0, len(seen))
	for d := range seen {
		expected = append(expected, d)
	}
	sort.Strings(expected)
	if message == "" {
		if tok.Text != "" {
			message = "unexpected input " + quoteText(tok.Text)
		} else {
			message = "unexpected end of input"
		}
	}
	return &ParseError{
		Message:   message,
		Line:      tok.Line,
		Column:    tok.Column,
		Offset:    tok.Start,
		Expected:  expected,
		RuleStack: append([]string(nil), p.failStack...),
	}
}

// parse runs an entry rule and requires that only EOF remains afterwards.
func (p *parser) parse(ruleName string) (node *Node, err error) {
	defer func() {
		if r := recover(); r != nil {
			abort, ok := r.(abortParse)
			if !ok {
				panic(r)
			}
			node, err = nil, abort.err
		}
	}()

	ri, ok := ruleByName(ruleName)
	if !ok {
		return nil, fmt.Errorf("%w %s", ErrUnknownRule, quoteText(ruleName))
	}
	n, ok := p.parseRule(ri, 0)
	if !ok {
		return nil, p.syntaxError("")
	}
	if tok := p.peek(); tok.Kind != eofKind {
		p.maxPos = p.pos
		p.expected = map[int32]struct{}{}
		return nil, p.syntaxError("extraneous input " + quoteText(tok.Text) + " after " + ruleName)
	}
	finalize(n)
	return n, nil
}

// preferOrder orders alternative indexes the way ANTLR's adaptive prediction
// does: alternatives whose FIRST set contains the lookahead come first
// (non-nullable before nullable, each in grammar order), then the rest.
func (p *parser) preferOrder(alts []altEntry, tokKind int32) []int32 {
	if len(alts) == 0 {
		return nil
	}
	if len(alts) == 1 {
		return []int32{0}
	}
	var definite, optional []int32
	for i := range alts {
		if setContains(alts[i].firstSet, tokKind) {
			if alts[i].nullable {
				optional = append(optional, int32(i))
			} else {
				definite = append(definite, int32(i))
			}
		}
	}
	order := make([]int32, 0, len(alts))
	if len(definite) == 0 && len(optional) == 0 {
		for i := range alts {
			order = append(order, int32(i))
		}
		return order
	}
	order = append(order, definite...)
	order = append(order, optional...)
	for i := range alts {
		if !setContains(alts[i].firstSet, tokKind) {
			order = append(order, int32(i))
		}
	}
	return order
}

// parseRule parses one rule, either by trying its alternatives or, for a
// directly left-recursive rule, with the Pratt loop.
func (p *parser) parseRule(ri, minPrec int32) (*Node, bool) {
	p.depth++
	if p.depth > p.maxDepth {
		p.depth--
		panic(abortParse{&ParseError{Message: "expression is nested too deeply"}})
	}
	p.ruleStack = append(p.ruleStack, parserRuleNames[ri])
	meta := &parserRuleAlts[ri]
	var node *Node
	var ok bool
	if meta.lr {
		node, ok = p.parseLR(parserRuleNames[ri], meta, minPrec)
	} else {
		node, ok = p.parseNormal(parserRuleNames[ri], meta)
	}
	p.ruleStack = p.ruleStack[:len(p.ruleStack)-1]
	p.depth--
	return node, ok
}

// parseNormal tries the alternatives of a non-left-recursive rule in
// prediction order, restoring the whole state between attempts.
func (p *parser) parseNormal(ruleName string, meta *ruleMeta) (*Node, bool) {
	for _, idx := range p.preferOrder(meta.alts, p.peek().Kind) {
		alt := &meta.alts[idx]
		startTok := p.pos
		nmarks := len(p.marks)
		start := p.tokenAt(startTok).Start
		node := &Node{Rule: ruleName, Alt: altLabel(alt.label), Start: start, End: start}
		if _, ok := p.run(alt.pc, node); ok {
			p.finishNode(node, startTok)
			return node, true
		}
		p.pos = startTok
		p.marks = p.marks[:nmarks]
	}
	return nil, false
}

// parseLR parses a directly left-recursive rule: a primary alternative first,
// then as many suffix alternatives as the precedence allows, each wrapping the
// node built so far.
func (p *parser) parseLR(ruleName string, meta *ruleMeta, minPrec int32) (*Node, bool) {
	var base *Node
	for _, idx := range p.preferOrder(meta.primaries, p.peek().Kind) {
		alt := &meta.primaries[idx]
		startTok := p.pos
		nmarks := len(p.marks)
		start := p.tokenAt(startTok).Start
		node := &Node{Rule: ruleName, Alt: altLabel(alt.label), Start: start, End: start}
		if _, ok := p.run(alt.pc, node); ok {
			p.finishNode(node, startTok)
			base = node
			break
		}
		p.pos = startTok
		p.marks = p.marks[:nmarks]
	}
	if base == nil {
		return nil, false
	}
	cur := base
	for {
		// Candidates are the suffixes whose precedence is high enough; the
		// original indexes are kept so the head label can be looked up.
		var candIdx []int32
		var cand []altEntry
		for i := range meta.suffixes {
			if meta.suffixes[i].prec >= minPrec {
				candIdx = append(candIdx, int32(i))
				cand = append(cand, meta.suffixes[i])
			}
		}
		var chosen *Node
		for _, oi := range p.preferOrder(cand, p.peek().Kind) {
			si := candIdx[oi]
			sf := &meta.suffixes[si]
			startTok := p.pos
			nmarks := len(p.marks)
			node := &Node{Rule: ruleName, Alt: altLabel(sf.label), Start: cur.Start, End: cur.Start}
			node.Children = append(node.Children, cur)
			if int(si) < len(meta.suffixHeadLabel) {
				if head := altLabel(meta.suffixHeadLabel[si]); head != "" {
					node.events = append(node.events, labelEvent{label: head, index: 0})
				}
			}
			if _, ok := p.run(sf.pc, node); ok {
				p.finishNode(node, startTok)
				chosen = node
				break
			}
			p.pos = startTok
			p.marks = p.marks[:nmarks]
		}
		if chosen == nil {
			break
		}
		cur = chosen
	}
	return cur, true
}

// finishNode sets the source span of a freshly matched node.  A left-recursive
// suffix node already carries the start of its left operand, which always wins;
// hence the minimum rather than an assignment.
func (p *parser) finishNode(node *Node, startTok int) {
	if startTok < len(p.toks) {
		if s := p.toks[startTok].Start; s < node.Start {
			node.Start = s
		}
	}
	if p.pos > startTok {
		node.End = p.toks[p.pos-1].End()
	} else {
		node.End = node.Start
	}
}

// save / restore ------------------------------------------------------------

func (p *parser) save(node *Node) savePoint {
	return savePoint{pos: p.pos, nchildren: len(node.Children), nevents: len(node.events), nmarks: len(p.marks)}
}

func (p *parser) restore(node *Node, s savePoint) {
	p.pos = s.pos
	node.Children = node.Children[:s.nchildren]
	node.events = node.events[:s.nevents]
	p.marks = p.marks[:s.nmarks]
}

// run executes the program from pc until an ALT_END/BLOCK_END terminator and
// returns that terminator's pc, or false on a failed match.  The caller is
// responsible for restoring the state around any choice point.
func (p *parser) run(pc int32, node *Node) (int32, bool) {
	prog := parserProgram
	for {
		p.steps++
		if p.maxSteps > 0 && p.steps > p.maxSteps {
			panic(abortParse{&ParseError{Message: "parser step budget exceeded"}})
		}
		op := prog[pc]
		a := prog[pc+1]
		b := prog[pc+2]
		pc += 3

		switch op {
		case opToken:
			tok := p.peek()
			if tok.Kind != a {
				p.fail(a)
				return 0, false
			}
			node.Children = append(node.Children, tok)
			p.pos++
		case opSet:
			tok := p.peek()
			if !setContains(a, tok.Kind) {
				for _, k := range parserSets[a] {
					p.fail(k)
				}
				return 0, false
			}
			node.Children = append(node.Children, tok)
			p.pos++
		case opNotSet:
			tok := p.peek()
			if setContains(a, tok.Kind) {
				p.fail(tok.Kind)
				return 0, false
			}
			node.Children = append(node.Children, tok)
			p.pos++
		case opAny:
			tok := p.peek()
			if tok.Kind == eofKind {
				p.fail(tok.Kind)
				return 0, false
			}
			node.Children = append(node.Children, tok)
			p.pos++
		case opEOF:
			tok := p.peek()
			if tok.Kind != eofKind {
				p.fail(eofKind)
				return 0, false
			}
			node.Children = append(node.Children, tok)
			p.pos++
		case opRule, opRulePrec:
			minPrec := int32(0)
			if op == opRulePrec {
				minPrec = b
			}
			child, ok := p.parseRule(a, minPrec)
			if !ok {
				return 0, false
			}
			node.Children = append(node.Children, child)
		case opChoice:
			entries := parserChoiceTables[a].entries
			tokKind := p.peek().Kind
			order := make([]int32, 0, len(entries))
			// Entries whose set contains the lookahead, non-nullable first;
			// every other entry follows in table order.  Each is tried once.
			for _, wantNullable := range [2]bool{false, true} {
				for i := range entries {
					if entries[i].nullable != wantNullable {
						continue
					}
					if setContains(entries[i].set, tokKind) {
						order = append(order, int32(i))
					}
				}
			}
			for i := range entries {
				if !setContains(entries[i].set, tokKind) {
					order = append(order, int32(i))
				}
			}
			for _, idx := range order {
				snap := p.save(node)
				if r, ok := p.run(entries[idx].pc, node); ok {
					return r, true
				}
				p.restore(node, snap)
			}
			return 0, false
		case opSplit:
			// legacy path: try the following instruction, then jump to a
			snap := p.save(node)
			if r, ok := p.run(pc, node); ok {
				return r, true
			}
			p.restore(node, snap)
			pc = a
		case opJmp:
			pc = a
		case opStar:
			body, after := a, b
			for {
				snap := p.save(node)
				before := p.pos
				if _, ok := p.run(body, node); !ok {
					p.restore(node, snap)
					break
				}
				if p.pos == before {
					break
				}
			}
			pc = after
		case opPlus:
			body, after := a, b
			snap := p.save(node)
			if _, ok := p.run(body, node); !ok {
				p.restore(node, snap)
				return 0, false
			}
			for {
				snap = p.save(node)
				before := p.pos
				if _, ok := p.run(body, node); !ok {
					p.restore(node, snap)
					break
				}
				if p.pos == before {
					break
				}
			}
			pc = after
		case opOpt:
			body, after := a, b
			snap := p.save(node)
			if _, ok := p.run(body, node); !ok {
				p.restore(node, snap)
			}
			pc = after
		case opBlockEnd, opAltEnd:
			return pc - 3, true
		case opCheckFollow:
			// Skipped at end of input; a follow set that does not exist never
			// fails the check.
			if p.pos < len(p.toks)-1 && a >= 0 && int(a) < len(parserSets) && !setContains(a, p.toks[p.pos].Kind) {
				return 0, false
			}
		case opLabelMark:
			p.marks = append(p.marks, mark{node: node, childIndex: len(node.Children)})
		case opLabelAttach:
			if len(p.marks) == 0 {
				panic("dorisparser: label attach without mark")
			}
			m := p.marks[len(p.marks)-1]
			p.marks = p.marks[:len(p.marks)-1]
			if m.node != node {
				panic("dorisparser: label mark/attach crossed a rule boundary")
			}
			label := altLabel(a)
			for i := m.childIndex; i < len(node.Children); i++ {
				node.events = append(node.events, labelEvent{label: label, index: i})
			}
		case opPred:
			name := ""
			if int(a) < len(parserPredicates) {
				name = parserPredicates[a]
			}
			if !p.predValues[name] {
				return 0, false
			}
		default:
			panic("dorisparser: bad opcode " + strconv.Itoa(int(op)))
		}
	}
}
