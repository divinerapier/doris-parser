package dorisparser

import (
	"strings"
	"unicode/utf8"
)

// Child is a parse-tree child.  Every element of [Node.Children] is either a
// *[Node] or a *[Token]; both implement Child, so a type switch over those two
// pointer types is exhaustive for trees produced by this package.
//
// [Node] and [Token] values implement Child as well (the methods have value
// receivers); the parser always stores pointers so that backtracking can
// truncate a node's children in place.
type Child interface {
	// IsToken reports whether the child is a token (true) or a node (false).
	IsToken() bool

	// Sexpr returns the canonical s-expression of the child: the symbolic
	// token name for a token, the parenthesised form for a node.
	Sexpr() string
}

// Token is a single lexed token.
//
// Start is a code point offset into the source, not a byte offset; Line and
// Column are 1-based.  Channel is 0 for tokens the parser sees, 1 for hidden
// tokens (whitespace and -- comments) and 2 for block comments.  Kind 0 is EOF.
type Token struct {
	Kind    int32  // token kind; 0 is EOF, otherwise tokenNames[Kind-1]
	Name    string // symbolic name, e.g. "SELECT"
	Text    string // exact source text
	Line    int    // 1-based line of the first code point
	Column  int    // 1-based column of the first code point
	Channel int32  // 0 default, 1 hidden, 2 block comments
	Start   int    // code point offset of the first code point
}

// IsToken implements [Child].
func (t Token) IsToken() bool { return true }

// Sexpr implements [Child]; a token renders as its symbolic name.
func (t Token) Sexpr() string { return t.Name }

// End returns the exclusive code point offset just past the token text.
func (t Token) End() int { return t.Start + utf8.RuneCountInString(t.Text) }

// IsEOF reports whether the token is the end-of-input marker.
func (t Token) IsEOF() bool { return t.Kind == 0 }

// String implements [fmt.Stringer].
func (t Token) String() string { return "Token(" + t.Name + ", " + quoteText(t.Text) + ")" }

// labelEvent records one (element label, child index) binding produced by the
// compiled LABEL_ATTACH opcode.  Events are collected while parsing (so that
// backtracking can drop them) and folded into [Node.Labels] by [finalize].
type labelEvent struct {
	label string
	index int
}

// Node is a parse-tree node produced by the parser: one match of one grammar
// rule.
//
// Nodes are read-only views over the parser's own tree.  Every position they
// expose - Start, End and the offsets of [Token] - is a code point offset into
// the source string the tree was parsed from, never a byte offset, so text can
// be sliced by rune.
type Node struct {
	// Rule is the parser rule that produced the node, e.g. "selectClause".
	Rule string

	// Alt is the alternative label of the matched alternative, e.g.
	// "arithmeticBinary"; it is empty when the grammar does not label it.
	Alt string

	// Children are the children in source order: *[Node] or *[Token] values.
	Children []Child

	// Labels maps an element label written as "x=" or "x+=" in the grammar to
	// indexes into Children.  [Node.Child] and [Node.ChildrenOf] read it.
	Labels map[string][]int

	// Start is the code point offset of the node's first token.
	Start int

	// End is the exclusive code point offset just past the node's last token.
	End int

	events []labelEvent
}

// IsToken implements [Child].
func (n Node) IsToken() bool { return false }

// Sexpr implements [Child] and returns the canonical s-expression shared by
// all three language runtimes:
//
//	sexpr(node)  = "(" + rule + (":" + alt if alt) + " " + children + ")"
//	sexpr(token) = token.name
//
// A node without children renders as "(rule)".
func (n Node) Sexpr() string {
	var b strings.Builder
	n.writeSexpr(&b, true)
	return b.String()
}

// SexprRuleNames renders the tree with rule names only, omitting alternative
// labels.  That is exactly what ANTLR's toStringTree() prints, so the official
// test harness compares this form against the reference parser.
func (n Node) SexprRuleNames() string {
	var b strings.Builder
	n.writeSexpr(&b, false)
	return b.String()
}

// sexprWriter is implemented by *Node; it lets Sexpr recurse without copying
// nodes or re-entering the exported interface method.
type sexprWriter interface {
	writeSexpr(*strings.Builder, bool)
}

func (n *Node) writeSexpr(b *strings.Builder, withAlt bool) {
	b.WriteByte('(')
	b.WriteString(n.Rule)
	if withAlt && n.Alt != "" {
		b.WriteByte(':')
		b.WriteString(n.Alt)
	}
	for _, c := range n.Children {
		b.WriteByte(' ')
		if w, ok := c.(sexprWriter); ok {
			w.writeSexpr(b, withAlt)
			continue
		}
		b.WriteString(c.Sexpr())
	}
	b.WriteByte(')')
}

// String implements [fmt.Stringer]; it is an alias for [Node.Sexpr].
func (n *Node) String() string { return n.Sexpr() }

// Child returns the first child bound to an element label, or nil when the
// label is absent.  For "x+=" style labels use [Node.ChildrenOf].
func (n *Node) Child(label string) Child {
	idx := n.Labels[label]
	if len(idx) == 0 {
		return nil
	}
	return n.Children[idx[0]]
}

// ChildrenOf returns every child bound to an element label, in source order.
func (n *Node) ChildrenOf(label string) []Child {
	idx := n.Labels[label]
	if len(idx) == 0 {
		return nil
	}
	out := make([]Child, 0, len(idx))
	for _, i := range idx {
		if i >= 0 && i < len(n.Children) {
			out = append(out, n.Children[i])
		}
	}
	return out
}

// Nodes returns the node children of this node, in source order.
func (n *Node) Nodes() []*Node {
	out := make([]*Node, 0, len(n.Children))
	for _, c := range n.Children {
		if cn, ok := c.(*Node); ok {
			out = append(out, cn)
		}
	}
	return out
}

// Tokens returns the token children of this node, in source order.
func (n *Node) Tokens() []*Token {
	out := make([]*Token, 0, len(n.Children))
	for _, c := range n.Children {
		if ct, ok := c.(*Token); ok {
			out = append(out, ct)
		}
	}
	return out
}

// FindAll returns every node in this subtree that matches name, in document
// order.  name matches either the parser rule name (for example
// "valueExpression") or an alternative label (for example "arithmeticBinary").
func (n *Node) FindAll(name string) []*Node {
	if name == "" {
		return nil
	}
	var out []*Node
	stack := []*Node{n}
	for len(stack) > 0 {
		cur := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		if cur.Rule == name || cur.Alt == name {
			out = append(out, cur)
		}
		for i := len(cur.Children) - 1; i >= 0; i-- {
			if cn, ok := cur.Children[i].(*Node); ok {
				stack = append(stack, cn)
			}
		}
	}
	return out
}

// Walk visits this node and every descendant in pre-order (the node itself
// first, then its children in source order).
func (n *Node) Walk(fn func(Child)) {
	if fn == nil {
		return
	}
	fn(n)
	for _, c := range n.Children {
		if cn, ok := c.(*Node); ok {
			cn.Walk(fn)
			continue
		}
		fn(c)
	}
}

// Text returns the exact source text covered by this node.  src must be the
// string the tree was parsed from; Start and End are code point offsets, so
// Text slices by runes rather than bytes.
func (n *Node) Text(src string) string {
	runes := []rune(src)
	start, end := n.Start, n.End
	if start < 0 {
		start = 0
	}
	if end > len(runes) {
		end = len(runes)
	}
	if start >= end {
		return ""
	}
	return string(runes[start:end])
}

// finalize turns recorded label events into the public label map, recursively.
func finalize(n *Node) {
	if len(n.events) > 0 {
		if n.Labels == nil {
			n.Labels = make(map[string][]int, len(n.events))
		}
		for _, ev := range n.events {
			n.Labels[ev.label] = append(n.Labels[ev.label], ev.index)
		}
		n.events = nil
	}
	for _, c := range n.Children {
		if cn, ok := c.(*Node); ok {
			finalize(cn)
		}
	}
}

// Compile-time proof that the documented Child implementations exist.
var (
	_ Child = Node{}
	_ Child = &Node{}
	_ Child = Token{}
	_ Child = &Token{}
)
