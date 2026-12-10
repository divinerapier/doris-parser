package sql

// The query block: "which clause belongs to this query?".
//
// A parse tree is flat by nature: "SELECT * FROM (SELECT 1 WHERE a) x WHERE b"
// holds two whereClause nodes as siblings in document order, and the answer to
// "what is this statement's WHERE?" depends on which of them the *statement*
// owns.  That question is answered here, once, so that Statement and the rewrite
// API cannot disagree about it.

// Clause kinds that a querySpecification (or a DML target) owns.
var specClauseKinds = []string{
	clauseWhere, clauseGroupBy, clauseHaving, clauseQualify,
}

// Clause kinds that a queryOrganization owns.
var orgClauseKinds = []string{clauseOrderBy, clauseLimit}

// clauseKinds is every clause kind ownedClause understands.
var clauseKinds = append(append([]string{}, specClauseKinds...), orgClauseKinds...)

// Nodes that open a new scope: a clause below one belongs to that inner query.
var scopeBarriers = map[string]bool{
	"relationPrimary": true,
	"cte":             true,
	"insertTable":     true,
	"insertValues":    true,
}

// The only rules that may sit between a statement and its *own* query.  A query
// whose path also crosses an expression or a clause is a subquery, so
// "update t set a = 1 where b in (select ...)" has no own query at all.
var queryPath = map[string]bool{
	"statement":             true,
	"statementBase":         true,
	"supportedDmlStatement": true,
}

// isClauseOwner reports whether node is the semantic owner of a kind clause.
func isClauseOwner(node *Node, kind string) bool {
	for _, candidate := range specClauseKinds {
		if kind == candidate {
			if node.Kind == "querySpecification" {
				return true
			}
			// UPDATE / DELETE carry their WHERE directly, with no query above.
			if node.Kind == "delete" || node.Kind == "update" {
				return true
			}
			return node.Kind == "supportedDmlStatement" &&
				(node.Alt == "delete" || node.Alt == "update")
		}
	}
	for _, candidate := range orgClauseKinds {
		if kind == candidate {
			return node.Kind == "queryOrganization"
		}
	}
	return false
}

// ancestorsWithin returns the ancestors of node strictly below root.
func ancestorsWithin(node *Node, root *Node) []*Node {
	out := []*Node{}
	for _, ancestor := range node.Ancestors() {
		if ancestor == root {
			break
		}
		out = append(out, ancestor)
	}
	return out
}

// ownedClause returns the clause of kind that scope's own query owns.
//
// The shallowest owner wins, so an outer WHERE beats a subquery's; a sortClause
// inside OVER (...) has no queryOrganization above it inside the window, so it
// is never reported as the statement's ORDER BY.
func ownedClause(scope *Node, kind string) *Node {
	var best *Node
	bestDepth := 0
	for _, node := range scope.Walk() {
		if !isClauseOwner(node, kind) {
			continue
		}
		ancestors := ancestorsWithin(node, scope)
		barrier := false
		for _, ancestor := range ancestors {
			if scopeBarriers[ancestor.Kind] {
				barrier = true
				break
			}
		}
		if barrier {
			continue
		}
		clause := firstChildOfKind(node, kind)
		if clause == nil {
			continue
		}
		if best == nil || len(ancestors) < bestDepth ||
			(len(ancestors) == bestDepth && clause.Start() < best.Start()) {
			best, bestDepth = clause, len(ancestors)
		}
	}
	return best
}

// firstChildOfKind returns the first direct child of node of a kind.
func firstChildOfKind(node *Node, kind string) *Node {
	for _, child := range node.Nodes() {
		if child.Kind == kind {
			return child
		}
	}
	return nil
}

// ownQuery returns the query node the statement itself is, ignoring subqueries
// and CTEs; it is nil for DML statements, which carry their clauses directly.
func ownQuery(scope *Node) *Node {
	var best *Node
	bestDepth := 0
	for _, node := range scope.Walk() {
		if node.Kind != "query" {
			continue
		}
		ancestors := ancestorsWithin(node, scope)
		ok := true
		for _, ancestor := range ancestors {
			if !queryPath[ancestor.Kind] {
				ok = false
				break
			}
		}
		if !ok {
			continue
		}
		if best == nil || len(ancestors) < bestDepth {
			best, bestDepth = node, len(ancestors)
		}
	}
	return best
}

// Query is the query block of a statement: its own clauses, and its subqueries.
//
// Statement.Query is one of these.  It answers with the clauses the statement
// itself owns, so a nested subquery cannot answer for it:
//
//	stmt, _ := sql.ParseOne("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2")
//	stmt.Query.Where() // "WHERE o = 2"
//
// Drill into a subquery explicitly through Subqueries.
type Query struct {
	// Node is the statement's own query node, or the statement root for DML
	// statements, which carry their clauses without a query wrapper.
	Node *Node
}

// newQuery builds the query view for a statement node.
func newQuery(node *Node) *Query {
	if own := ownQuery(node); own != nil {
		return &Query{Node: own}
	}
	return &Query{Node: node}
}

// Clause returns the node of the clause this query owns, or nil.
func (q *Query) Clause(kind string) *Node {
	if q == nil {
		return nil
	}
	return ownedClause(q.Node, kind)
}

// ClauseText returns the raw text of the clause this query owns, or nil.
func (q *Query) ClauseText(kind string) *string {
	node := q.Clause(kind)
	if node == nil {
		return nil
	}
	text := node.Text()
	return &text
}

// Has reports whether this query owns a clause of kind.
func (q *Query) Has(kind string) bool { return q.Clause(kind) != nil }

// Where is this query's own WHERE clause, or nil.
func (q *Query) Where() *string { return q.ClauseText(clauseWhere) }

// GroupBy is this query's own GROUP BY clause, or nil.
func (q *Query) GroupBy() *string { return q.ClauseText(clauseGroupBy) }

// Having is this query's own HAVING clause, or nil.
func (q *Query) Having() *string { return q.ClauseText(clauseHaving) }

// Qualify is this query's own QUALIFY clause, or nil.
func (q *Query) Qualify() *string { return q.ClauseText(clauseQualify) }

// OrderBy is this query's own ORDER BY clause, or nil.
func (q *Query) OrderBy() *string { return q.ClauseText(clauseOrderBy) }

// Limit is this query's own LIMIT clause, or nil.
func (q *Query) Limit() *string { return q.ClauseText(clauseLimit) }

// Subqueries returns every nested query (FROM subquery, CTE body,
// "IN (SELECT ...)"), never this query itself.
func (q *Query) Subqueries() []*Query {
	if q == nil {
		return nil
	}
	out := []*Query{}
	for _, node := range q.Node.Walk() {
		if node.Kind != "query" || node == q.Node {
			continue
		}
		out = append(out, &Query{Node: node})
	}
	return out
}

// FindAll is a structural search across the whole subtree, subqueries included.
func (q *Query) FindAll(name string) []*Node { return q.Node.FindAll(name) }

// Find is a structural search for the first node matching name.
func (q *Query) Find(name string) *Node { return q.Node.Find(name) }
