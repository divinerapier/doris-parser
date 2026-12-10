package sql

import (
	dorisparser "github.com/divinerapier/doris-parser/go"
)

// Expression is the semantic view of a standalone parsed expression.
//
// The navigation members of [Node] are forwarded, so an Expression can be
// traversed exactly like a statement subtree.
type Expression struct {
	// Columns are the outermost column references of the expression, in
	// document order and without de-duplication.  The grammar wraps "a.k" in a
	// primaryExpression:dereference around primaryExpression:columnReference,
	// so only the outermost node of such a chain is reported.
	Columns []string

	// SQL is the exact source text of the expression.
	SQL string

	// Node is the navigable view of the expression subtree.
	Node *Node
}

// newExpression wraps one low-level expression node parsed from src.
func newExpression(raw *dorisparser.Node, src string) *Expression {
	expr := &Expression{
		SQL:  raw.Text(src),
		Node: wrapNode(raw, src, nil),
	}
	expr.Columns = collectColumns(expr.Node)
	return expr
}

// collectColumns returns the outermost column references of a subtree.
func collectColumns(node *Node) []string {
	columns := make([]string, 0, 4)
	for _, candidate := range node.Walk() {
		if candidate.Kind != "primaryExpression" {
			continue
		}
		if candidate.Alt != "columnReference" && candidate.Alt != "dereference" {
			continue
		}
		if parent := candidate.Parent; parent != nil && parent.Kind == "primaryExpression" &&
			(parent.Alt == "columnReference" || parent.Alt == "dereference") {
			continue
		}
		columns = append(columns, candidate.Text())
	}
	return columns
}

// Find returns the first node of the expression subtree matching a rule name
// or an alternative label, or nil when nothing matches.  It forwards
// [Node.Find] to [Expression.Node].
func (e *Expression) Find(name string) *Node { return e.Node.Find(name) }

// FindAll returns every node of the expression subtree matching a rule name or
// an alternative label, in document order; it returns nil when nothing matches.
// It forwards [Node.FindAll] to [Expression.Node].
func (e *Expression) FindAll(name string) []*Node { return e.Node.FindAll(name) }

// Walk returns the expression subtree in pre-order (the root first), tokens
// excluded; it forwards [Node.Walk] to [Expression.Node].
func (e *Expression) Walk() []*Node { return e.Node.Walk() }

// Ancestors returns the parent chain of the expression root, nearest first; it
// is empty because [Expression.Node] is a root.  It forwards [Node.Ancestors].
func (e *Expression) Ancestors() []*Node { return e.Node.Ancestors() }

// Arg returns the expression child bound to an element label, or nil when the
// label is absent; it forwards [Node.Arg] to [Expression.Node].
func (e *Expression) Arg(label string) Child { return e.Node.Arg(label) }

// Args returns every expression child bound to an element label, in source
// order; it returns nil when the label is absent.  It forwards [Node.Args].
func (e *Expression) Args(label string) []Child { return e.Node.Args(label) }

// ToDict returns the dictionary shape of the expression: its columns and node.
func (e *Expression) ToDict() map[string]any {
	return map[string]any{
		"columns": e.Columns,
		"node":    e.Node.ToDict(),
	}
}

// ToJSON renders [Expression.ToDict] as JSON; the optional indent is the number
// of spaces per level, zero meaning a single compact line.
func (e *Expression) ToJSON(indent ...int) (string, error) {
	return marshalJSON(e.ToDict(), indent...)
}

// String implements [fmt.Stringer] for debugging.
func (e *Expression) String() string { return "Expression(" + e.SQL + ")" }
