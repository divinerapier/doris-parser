package sql

import (
	"bytes"
	"encoding/json"
	"strings"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

// Token is the lexer token produced by [dorisparser.Tokenize]; the high-level
// layer re-exports it unchanged so that navigation, tree dumps and formatting
// all agree with the low-level runtime.
type Token = dorisparser.Token

// Child is one element of [Node.Children]: either a wrapped subtree (*[Node])
// or a leaf token (*[Token]).  A type switch over those two pointer types is
// exhaustive for the trees produced by this package:
//
//	switch c := child.(type) {
//	case *sql.Node:
//		// a subtree
//	case *sql.Token:
//		// a leaf token
//	}
type Child interface {
	// IsToken reports whether the child is a token (true) or a node (false).
	IsToken() bool
}

// Node is a navigable view of one low-level parse-tree node.  It keeps the
// parent link (absent in the low-level tree), the source it was parsed from,
// and wraps its children as Nodes or Tokens.
//
// It is a read-only view: navigation, text and serialization all derive from
// the low-level tree, and the offsets are code point offsets like the ones it
// mirrors.
type Node struct {
	// Kind is the parser rule this node came from, e.g. "selectClause".
	Kind string

	// Alt is the alternative label of the matched alternative, e.g.
	// "tableName"; it is empty when the alternative is unlabelled.
	Alt string

	// Children are the children in source order: *Node or *Token elements.
	Children []Child

	// Parent is the enclosing node, nil at the root.
	Parent *Node

	raw *dorisparser.Node
	src string
}

// IsToken implements [Child]; a Node is never a token.
func (n *Node) IsToken() bool { return false }

// wrapNode builds the navigable view of raw (and, recursively, of every node
// below it) over the source text src, with parent links.
func wrapNode(raw *dorisparser.Node, src string, parent *Node) *Node {
	n := &Node{
		Kind:     raw.Rule,
		Alt:      raw.Alt,
		Parent:   parent,
		raw:      raw,
		src:      src,
		Children: make([]Child, 0, len(raw.Children)),
	}
	for _, child := range raw.Children {
		switch c := child.(type) {
		case *dorisparser.Node:
			n.Children = append(n.Children, wrapNode(c, src, n))
		case dorisparser.Node:
			value := c
			n.Children = append(n.Children, wrapNode(&value, src, n))
		case *dorisparser.Token:
			n.Children = append(n.Children, c)
		case dorisparser.Token:
			value := c
			n.Children = append(n.Children, &value)
		}
	}
	return n
}

// IsKind reports whether the node matches a rule name or an alternative label.
func (n *Node) IsKind(name string) bool {
	if n == nil {
		return false
	}
	return n.Kind == name || (n.Alt != "" && n.Alt == name)
}

// Nodes returns the node children of n, in source order.
func (n *Node) Nodes() []*Node {
	if n == nil || len(n.Children) == 0 {
		return nil
	}
	out := make([]*Node, 0, len(n.Children))
	for _, child := range n.Children {
		if node, ok := child.(*Node); ok {
			out = append(out, node)
		}
	}
	return out
}

// Tokens returns the token children of n, in source order.
func (n *Node) Tokens() []*Token {
	if n == nil || len(n.Children) == 0 {
		return nil
	}
	out := make([]*Token, 0, len(n.Children))
	for _, child := range n.Children {
		if tok, ok := child.(*Token); ok {
			out = append(out, tok)
		}
	}
	return out
}

// FindAll returns every node of the subtree that matches a rule name or an
// alternative label, in document order (n itself included).
func (n *Node) FindAll(name string) []*Node {
	if n == nil || name == "" {
		return nil
	}
	var out []*Node
	stack := []*Node{n}
	for len(stack) > 0 {
		cur := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		if cur.IsKind(name) {
			out = append(out, cur)
		}
		kids := cur.Nodes()
		for i := len(kids) - 1; i >= 0; i-- {
			stack = append(stack, kids[i])
		}
	}
	return out
}

// Find returns the first node matching a rule name or an alternative label in
// document order, or nil.
func (n *Node) Find(name string) *Node {
	found := n.FindAll(name)
	if len(found) == 0 {
		return nil
	}
	return found[0]
}

// Walk returns the subtree in pre-order: n first, then its children in source
// order.  Tokens are not part of the sequence.
func (n *Node) Walk() []*Node {
	if n == nil {
		return nil
	}
	var out []*Node
	stack := []*Node{n}
	for len(stack) > 0 {
		cur := stack[len(stack)-1]
		stack = stack[:len(stack)-1]
		out = append(out, cur)
		kids := cur.Nodes()
		for i := len(kids) - 1; i >= 0; i-- {
			stack = append(stack, kids[i])
		}
	}
	return out
}

// Ancestors returns the parent chain of n, nearest first, excluding n itself.
func (n *Node) Ancestors() []*Node {
	if n == nil {
		return nil
	}
	out := make([]*Node, 0, 8)
	for cur := n.Parent; cur != nil; cur = cur.Parent {
		out = append(out, cur)
	}
	return out
}

// Arg returns the child bound to an element label ("x=" in the grammar), or
// nil when the label is absent.
func (n *Node) Arg(label string) Child {
	if n == nil || n.raw == nil {
		return nil
	}
	indexes := n.raw.Labels[label]
	if len(indexes) == 0 {
		return nil
	}
	return n.childAt(indexes[0])
}

// Args returns every child bound to an element label ("x+=" in the grammar), in
// source order.
func (n *Node) Args(label string) []Child {
	if n == nil || n.raw == nil {
		return nil
	}
	indexes := n.raw.Labels[label]
	if len(indexes) == 0 {
		return nil
	}
	out := make([]Child, 0, len(indexes))
	for _, index := range indexes {
		if child := n.childAt(index); child != nil {
			out = append(out, child)
		}
	}
	return out
}

// childAt returns the child at index, nil when out of range.
func (n *Node) childAt(index int) Child {
	if index < 0 || index >= len(n.Children) {
		return nil
	}
	return n.Children[index]
}

// Start is the code point offset of the node's first token.
func (n *Node) Start() int {
	if n == nil || n.raw == nil {
		return 0
	}
	return n.raw.Start
}

// End is the exclusive code point offset just past the node's last token.
func (n *Node) End() int {
	if n == nil || n.raw == nil {
		return 0
	}
	return n.raw.End
}

// Text is the exact source text the node covers.
func (n *Node) Text() string {
	if n == nil || n.raw == nil {
		return ""
	}
	return n.raw.Text(n.src)
}

// SQL is an alias of [Node.Text], mirroring sqlglot's Expression.sql.
func (n *Node) SQL() string { return n.Text() }

// Line is the 1-based line of the node's first token.
func (n *Node) Line() int {
	runes := n.sourceRunes()
	start := n.clampedStart(len(runes))
	line := 1
	for i := 0; i < start; i++ {
		if runes[i] == '\n' {
			line++
		}
	}
	return line
}

// Column is the 1-based column of the node's first token.
func (n *Node) Column() int {
	runes := n.sourceRunes()
	start := n.clampedStart(len(runes))
	lastNewline := -1
	for i := 0; i < start; i++ {
		if runes[i] == '\n' {
			lastNewline = i
		}
	}
	return start - lastNewline
}

// sourceRunes returns the source the tree was parsed from.
func (n *Node) sourceRunes() []rune {
	if n == nil {
		return nil
	}
	return []rune(n.src)
}

// clampedStart returns the start offset clamped to [0, size].
func (n *Node) clampedStart(size int) int {
	start := n.Start()
	if start < 0 {
		return 0
	}
	if start > size {
		return size
	}
	return start
}

// ToDict returns the documented dictionary shape of the subtree:
//
//	{"kind": str, "alt": str|null, "start": int, "end": int, "text": str,
//	 "children": [{"kind":"token","token":str,"text":str} | <same shape>]}
//
// alt is nil for an unlabelled alternative.
func (n *Node) ToDict() map[string]any {
	if n == nil {
		return nil
	}
	return n.jsonNode().toMap()
}

// ToJSON renders [Node.ToDict] as JSON.  The optional indent is the number of
// spaces per level; omitted or zero means a single compact line.  Non-ASCII
// text is emitted verbatim (no \uXXXX escaping) and HTML characters are not
// escaped.
func (n *Node) ToJSON(indent ...int) (string, error) {
	if n == nil {
		return "null", nil
	}
	return marshalJSON(n.jsonNode(), indent...)
}

// marshalJSON encodes value the way the reference implementation serializes its
// dictionaries: UTF-8 verbatim, no HTML escaping, no trailing newline.
func marshalJSON(value any, indent ...int) (string, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if len(indent) > 0 && indent[0] > 0 {
		enc.SetIndent("", strings.Repeat(" ", indent[0]))
	}
	if err := enc.Encode(value); err != nil {
		return "", err
	}
	return strings.TrimSuffix(buf.String(), "\n"), nil
}

// jsonToken is the serialized form of a token child.
type jsonToken struct {
	Kind  string `json:"kind"`
	Token string `json:"token"`
	Text  string `json:"text"`
}

// jsonNode is the serialized form of a node; the field order matches the
// reference implementation (kind, alt, start, end, text, children).
type jsonNode struct {
	Kind     string  `json:"kind"`
	Alt      *string `json:"alt"`
	Start    int     `json:"start"`
	End      int     `json:"end"`
	Text     string  `json:"text"`
	Children []any   `json:"children"`
}

// jsonNode builds the serialized form of the subtree.
func (n *Node) jsonNode() *jsonNode {
	out := &jsonNode{
		Kind:     n.Kind,
		Start:    n.Start(),
		End:      n.End(),
		Text:     n.Text(),
		Children: make([]any, 0, len(n.Children)),
	}
	if n.Alt != "" {
		alt := n.Alt
		out.Alt = &alt
	}
	for _, child := range n.Children {
		switch c := child.(type) {
		case *Node:
			out.Children = append(out.Children, c.jsonNode())
		case *Token:
			out.Children = append(out.Children, &jsonToken{Kind: "token", Token: c.Name, Text: c.Text})
		}
	}
	return out
}

// toMap renders the serialized node as the documented map shape.
func (j *jsonNode) toMap() map[string]any {
	children := make([]any, 0, len(j.Children))
	for _, child := range j.Children {
		switch c := child.(type) {
		case *jsonNode:
			children = append(children, c.toMap())
		case *jsonToken:
			children = append(children, map[string]any{"kind": c.Kind, "token": c.Token, "text": c.Text})
		}
	}
	var alt any
	if j.Alt != nil {
		alt = *j.Alt
	}
	return map[string]any{
		"kind":     j.Kind,
		"alt":      alt,
		"start":    j.Start,
		"end":      j.End,
		"text":     j.Text,
		"children": children,
	}
}

// String implements [fmt.Stringer] for debugging: "kind" or "kind:alt".
func (n *Node) String() string {
	if n == nil {
		return "Node(<nil>)"
	}
	if n.Alt == "" {
		return "Node(" + n.Kind + ")"
	}
	return "Node(" + n.Kind + ":" + n.Alt + ")"
}
