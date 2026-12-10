// SQL rewriting: span splices over the parsed tree.
//
// A rewrite never re-renders a statement.  It locates the range it wants to
// change (a LIMIT clause, a select list, a WHERE clause), replaces exactly that
// range, and copies every other character of the source verbatim: case,
// comments, whitespace and the layout of untouched clauses survive.
//
// The contract is docs/high-level-api.md §6.6; the Python implementation
// (doris_parser.sql.rewrite_*) is the reference and the shared corpus in
// testdata/api/rewrite.tsv pins the exact output of both.

package sql

import (
	"fmt"
	"sort"
	"strconv"
	"strings"
)

// DorisError is the marker interface implemented by every error the high-level
// API reports.  Failures are split by origin: text that does not parse comes
// back as a *[dorisparser.ParseError] (which is also a
// [dorisparser.DorisError]), while a statement that parses but cannot be
// rewritten comes back as a *[RewriteError].  Both carry the marker, so one
// check catches either:
//
//	var derr sql.DorisError
//	if errors.As(err, &derr) {
//		// a *dorisparser.ParseError or a *sql.RewriteError
//	}
type DorisError interface {
	error

	// DorisError is a marker method; it carries no information.
	DorisError()
}

// RewriteError reports that a rewrite cannot be applied to the given text: the
// text does not hold exactly one statement, the statement has no target for the
// requested change, or the change would remove every select item.  A syntax
// error is not a RewriteError: it surfaces as the *dorisparser.ParseError
// [Parse] produced, unchanged.  Both kinds implement [DorisError].
type RewriteError struct {
	// Message is the human readable reason.  It is identical to the message of
	// the Python reference implementation.
	Message string
}

// Error implements [error]; it returns Message verbatim.
func (e *RewriteError) Error() string { return e.Message }

// DorisError implements [DorisError], marking every *[RewriteError] as a Doris
// parser error so that errors.As and [dorisparser.IsDorisError] can recognise
// it.
func (e *RewriteError) DorisError() {}

// Compile-time proof that *RewriteError carries the marker.
var _ DorisError = (*RewriteError)(nil)

// rewriteError builds a RewriteError from a fixed message.
func rewriteError(message string) *RewriteError { return &RewriteError{Message: message} }

// rewriteEdit is one span splice: replace the runes in [start, end) with
// replacement.  Offsets are code point offsets, matching [Node.Start] and
// [Node.End].  An edit with start == end inserts text.
type rewriteEdit struct {
	start       int
	end         int
	replacement string
	// rank orders two *insertions* at the same offset (start == end) by clause
	// position; see clauseRank.  Edits that replace real text never overlap, so
	// rank is irrelevant for them.
	rank int
}

// Clause ordering, used only to break ties when two edits insert at the same
// offset: a later clause must land to the right of an earlier one.
var clauseRank = map[string]int{
	"selectClause":      0,
	"whereClause":       1,
	"aggClause":         2,
	"havingClause":      3,
	"qualifyClause":     4,
	"sortClause":        5,
	"limitClause":       6,
	"queryOrganization": 6,
}

// spliceEdits applies edits from the end of the text, so that the offsets of
// the remaining (earlier) edits stay valid, and returns the rewritten text.
func spliceEdits(text string, edits []rewriteEdit) string {
	sorted := make([]rewriteEdit, len(edits))
	copy(sorted, edits)
	sort.SliceStable(sorted, func(i, j int) bool {
		if sorted[i].start != sorted[j].start {
			return sorted[i].start > sorted[j].start
		}
		return sorted[i].rank > sorted[j].rank
	})
	runes := []rune(text)
	for _, edit := range sorted {
		start, end := edit.start, edit.end
		if start < 0 {
			start = 0
		}
		if end > len(runes) {
			end = len(runes)
		}
		if start > end {
			start = end
		}
		replacement := []rune(edit.replacement)
		next := make([]rune, 0, len(runes)-(end-start)+len(replacement))
		next = append(next, runes[:start]...)
		next = append(next, replacement...)
		next = append(next, runes[end:]...)
		runes = next
	}
	return string(runes)
}

// textSpan returns the source text between two code point offsets, clamped to
// the text the way a Python slice is.
func textSpan(text string, start, end int) string {
	runes := []rune(text)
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

// tailOffset returns the offset just after the last default-channel token of
// node.  It is where an appended clause goes, which keeps a trailing comment
// behind the new clause.
func tailOffset(text string, opts *Options, node *Node) int {
	tail := node.Start()
	start, end := node.Start(), node.End()
	for _, token := range tokenize(text, opts) {
		if token.Kind == 0 || token.Channel != 0 {
			continue
		}
		if start <= token.Start && token.End() <= end && token.End() > tail {
			tail = token.End()
		}
	}
	return tail
}

// clauseTokens returns the default-channel lexer tokens that lie inside node,
// in source order.
func clauseTokens(text string, opts *Options, node *Node) []Token {
	tokens := make([]Token, 0, 8)
	start, end := node.Start(), node.End()
	for _, token := range tokenize(text, opts) {
		if token.Kind == 0 || token.Channel != 0 {
			continue
		}
		if start <= token.Start && token.End() <= end {
			tokens = append(tokens, token)
		}
	}
	return tokens
}

// integerValue parses an INTEGER_VALUE token; nil means "not an integer
// literal" (an oversized literal included).
func integerValue(token Token) *int {
	value, err := strconv.Atoi(token.Text)
	if err != nil {
		return nil
	}
	return &value
}

// normalizeColumn reduces a column reference to its bare lowercase name: the
// last dot separated part, unquoted ("t.`A`" -> "a").
func normalizeColumn(name string) string {
	parts := strings.Split(strings.TrimSpace(name), ".")
	return strings.ToLower(unquote(parts[len(parts)-1]))
}

// unquoteAll strips one layer of identifier quotes from every name.
func unquoteAll(names []string) []string {
	out := make([]string, 0, len(names))
	for _, name := range names {
		out = append(out, unquote(name))
	}
	return out
}

// nameSet builds the normalized lookup set of a name list.
func nameSet(names []string) map[string]bool {
	set := make(map[string]bool, len(names))
	for _, name := range names {
		set[normalizeColumn(name)] = true
	}
	return set
}

// containsString reports whether list holds want.
func containsString(list []string, want string) bool {
	for _, item := range list {
		if item == want {
			return true
		}
	}
	return false
}

// singleStatement parses text and requires exactly one statement.  A parse error
// is returned as is so that callers can match *dorisparser.ParseError.
func singleStatement(text string, opts *Options) (*Statement, error) {
	statements, err := Parse(text, opts)
	if err != nil {
		return nil, err
	}
	if len(statements) != 1 {
		return nil, rewriteError(fmt.Sprintf("expected exactly one statement, found %d", len(statements)))
	}
	return statements[0], nil
}

// outerOf filters the nodes of the subtree matching predicate: with deep every
// match is kept, otherwise only the matches that have no matching ancestor
// (the outermost ones) are.  The result is in document order.
func outerOf(node *Node, predicate func(*Node) bool, deep bool) []*Node {
	found := make([]*Node, 0, 8)
	for _, item := range node.Walk() {
		if predicate(item) {
			found = append(found, item)
		}
	}
	if deep || len(found) == 0 {
		return found
	}
	outermost := make([]*Node, 0, len(found))
	for _, item := range found {
		nested := false
		for _, ancestor := range item.Ancestors() {
			if predicate(ancestor) {
				nested = true
				break
			}
		}
		if !nested {
			outermost = append(outermost, item)
		}
	}
	if len(outermost) > 0 {
		return outermost
	}
	return found
}

// whereHostKinds are the node kinds that own a WHERE clause directly.
var whereHostKinds = map[string]bool{
	"querySpecification": true,
	"delete":             true,
	"update":             true,
}

// isWhereHost reports whether node can receive a WHERE clause: a query
// specification, or the DML statement's own update/delete alternative.
func isWhereHost(node *Node) bool {
	if whereHostKinds[node.Kind] {
		return true
	}
	return node.Kind == "supportedDmlStatement" && (node.Alt == "delete" || node.Alt == "update")
}

// followingClauses are the clauses a missing WHERE is inserted before.
var followingClauses = map[string]bool{
	"aggClause":         true,
	"havingClause":      true,
	"qualifyClause":     true,
	"sortClause":        true,
	"limitClause":       true,
	"queryOrganization": true,
}

// selectListRegion returns the namedExpressionSeq of a selectClause and its
// direct namedExpression items.
func selectListRegion(clause *Node) (*Node, []*Node) {
	seq := clause.Find("namedExpressionSeq")
	if seq == nil {
		return nil, nil
	}
	items := make([]*Node, 0, 8)
	for _, child := range seq.Nodes() {
		if child.Kind == "namedExpression" {
			items = append(items, child)
		}
	}
	return seq, items
}

// starOf returns the wildcard node of a select item (a node whose alternative
// label is "star"), or nil when the item does not select a wildcard.
func starOf(named *Node) *Node {
	for _, child := range named.Nodes() {
		if child.Kind != "expression" {
			continue
		}
		for _, node := range child.Walk() {
			if node.Alt == "star" {
				return node
			}
		}
	}
	return nil
}

// itemColumns returns the outermost column references of a select item, as bare
// lowercase names in document order.
func itemColumns(named *Node) []string {
	out := make([]string, 0, 4)
	for _, node := range named.Walk() {
		if node.Kind != "primaryExpression" {
			continue
		}
		if node.Alt != "columnReference" && node.Alt != "dereference" {
			continue
		}
		// "a.k" is a dereference around a columnReference; only the outermost
		// node of the chain names the column.
		if parent := node.Parent; parent != nil && parent.Kind == "primaryExpression" {
			if parent.Alt == "columnReference" || parent.Alt == "dereference" {
				continue
			}
		}
		key := normalizeColumn(node.Text())
		if key != "" && !containsString(out, key) {
			out = append(out, key)
		}
	}
	return out
}

// pyRepr renders a string the way Python's repr does for the messages that
// embed one (single quotes unless that would need escaping).
func pyRepr(value string) string {
	if strings.Contains(value, "'") && !strings.Contains(value, `"`) {
		return `"` + value + `"`
	}
	return "'" + value + "'"
}

// pyInt renders an optional integer the way the reference implementation's
// f-string would ("None" when absent).
func pyInt(value *int) string {
	if value == nil {
		return "None"
	}
	return strconv.Itoa(*value)
}

// RewriteLimit sets or shrinks the LIMIT of a statement.
//
// mode "set" replaces an existing limit clause with "limit N"; when offset is
// non-nil it becomes the Doris "limit O, N" form.  mode "min" keeps the smaller
// of the existing and the new count, preserving the existing form ("limit N",
// "limit O, N" or "limit N offset M"); a statement without a limit simply gets
// "limit N".  A statement without a limit clause gets one appended just before
// any trailing comment.
//
// Only the outermost statement is rewritten unless deep is set, which also
// rewrites every nested query's limit.  A statement that cannot carry a limit
// (for example "show tables") fails with a *RewriteError.
//
// A nil opts means [DefaultOptions].
func RewriteLimit(text string, limit int, offset *int, mode string, deep bool, opts *Options) (string, error) {
	statement, err := singleStatement(text, opts)
	if err != nil {
		return "", err
	}
	edits, err := planLimit(text, opts, statement.Node, limit, offset, mode, deep)
	if err != nil {
		return "", err
	}
	return spliceEdits(text, edits), nil
}

// planLimit is the edits [RewriteLimit] would apply to an already parsed tree.
func planLimit(text string, opts *Options, root *Node, limit int, offset *int, mode string, deep bool) ([]rewriteEdit, error) {
	if mode != "set" && mode != "min" {
		return nil, rewriteError("unknown mode " + pyRepr(mode) + "; expected 'set' or 'min'")
	}
	if limit < 0 {
		return nil, rewriteError("limit must be a non-negative integer")
	}
	if offset != nil && *offset < 0 {
		return nil, rewriteError("offset must be a non-negative integer")
	}
	clauses := root.FindAll("limitClause")
	chosen := make([]*Node, 0, len(clauses))
	if len(clauses) > 0 {
		depths := make([]int, 0, len(clauses))
		minDepth := -1
		for _, clause := range clauses {
			depth := len(clause.Ancestors())
			depths = append(depths, depth)
			if minDepth < 0 || depth < minDepth {
				minDepth = depth
			}
		}
		for i, clause := range clauses {
			if deep || depths[i] == minDepth {
				chosen = append(chosen, clause)
			}
		}
	}
	edits := make([]rewriteEdit, 0, len(chosen)+1)
	for _, clause := range chosen {
		tokens := clauseTokens(text, opts, clause)
		keyword := "limit"
		if len(tokens) > 0 {
			keyword = tokens[0].Text
		}
		integers := make([]Token, 0, 2)
		for _, token := range tokens {
			if token.Name == "INTEGER_VALUE" {
				integers = append(integers, token)
			}
		}
		offsetKeyword := "offset"
		hasOffsetKeyword := false
		for _, token := range tokens {
			if strings.ToUpper(token.Text) == "OFFSET" {
				offsetKeyword = token.Text
				hasOffsetKeyword = true
				break
			}
		}
		hasComma := false
		for _, token := range tokens {
			if token.Text == "," {
				hasComma = true
				break
			}
		}
		var existingCount, existingOffset *int
		switch {
		case hasOffsetKeyword:
			if len(integers) > 0 {
				existingCount = integerValue(integers[0])
			}
			if len(integers) > 1 {
				existingOffset = integerValue(integers[1])
			}
		case hasComma:
			if len(integers) > 0 {
				existingOffset = integerValue(integers[0])
			}
			if len(integers) > 1 {
				existingCount = integerValue(integers[1])
			}
		case len(integers) > 0:
			existingCount = integerValue(integers[0])
		}
		var replacement string
		switch {
		case mode == "min":
			if existingCount == nil {
				return nil, rewriteError("the existing LIMIT is not an integer literal")
			}
			count := min(*existingCount, limit)
			switch {
			case hasOffsetKeyword:
				replacement = fmt.Sprintf("%s %d %s %s", keyword, count, offsetKeyword, pyInt(existingOffset))
			case hasComma:
				replacement = fmt.Sprintf("%s %s, %d", keyword, pyInt(existingOffset), count)
			default:
				replacement = fmt.Sprintf("%s %d", keyword, count)
			}
		case offset != nil:
			replacement = fmt.Sprintf("%s %d, %d", keyword, *offset, limit)
		default:
			replacement = fmt.Sprintf("%s %d", keyword, limit)
		}
		edits = append(edits, rewriteEdit{start: clause.Start(), end: clause.End(), replacement: replacement, rank: clauseRank["limitClause"]})
	}
	if len(chosen) == 0 {
		if len(root.FindAll("queryOrganization")) == 0 {
			return nil, rewriteError("this statement does not support LIMIT")
		}
		insertAt := tailOffset(text, opts, root)
		addition := fmt.Sprintf(" limit %d", limit)
		if offset != nil {
			addition = fmt.Sprintf(" limit %d, %d", *offset, limit)
		}
		edits = append(edits, rewriteEdit{start: insertAt, end: insertAt, replacement: addition, rank: clauseRank["limitClause"]})
	}
	return edits, nil
}

// rewriteStar renders one wildcard select item under a column permission: with
// allow the wildcard expands to the allowed names ("*" -> "a, b", "t.*" ->
// "t.a, t.b"); with deny it either appends or extends an "except" list.
func rewriteStar(text string, item, star *Node, allow, deny []string) (string, error) {
	prefix := ""
	if qualifier := firstChildKind(star, "qualifiedName"); qualifier != nil {
		prefix = qualifier.Text() + "."
	}
	if allow != nil {
		names := unquoteAll(allow)
		if len(names) == 0 {
			return "", rewriteError("the allow list is empty, the wildcard cannot be expanded")
		}
		// A name that already carries a qualifier is used verbatim; only bare
		// names inherit the wildcard's qualifier, so "e.*" + "e.id" stays
		// "e.id" instead of becoming "e.e.id".
		rendered := make([]string, 0, len(names))
		for _, name := range names {
			if strings.Contains(name, ".") {
				rendered = append(rendered, name)
				continue
			}
			rendered = append(rendered, prefix+name)
		}
		return strings.Join(rendered, ", "), nil
	}
	denied := unquoteAll(deny)
	// Inside "except (...)" the qualifier is implied by the wildcard, so it
	// must not be repeated ("e.* except (e.salary)" is not valid Doris).
	if prefix != "" {
		for index, name := range denied {
			denied[index] = strings.TrimPrefix(name, prefix)
		}
	}
	if len(denied) == 0 {
		return item.Text(), nil
	}
	var existing *Node
	for _, child := range star.Nodes() {
		if child.Kind == "exceptOrReplace" && child.Alt == "except" {
			existing = child
			break
		}
	}
	if existing != nil {
		current := ""
		if seq := existing.Find("namedExpressionSeq"); seq != nil {
			current = seq.Text()
		}
		replacement := "except (" + current + ", " + strings.Join(denied, ", ") + ")"
		return textSpan(text, item.Start(), existing.Start()) +
			replacement +
			textSpan(text, existing.End(), item.End()), nil
	}
	return item.Text() + " except (" + strings.Join(denied, ", ") + ")", nil
}

// RewriteSelect filters the select list of a statement by column permissions.
//
// allow is an intersection: an item stays when its alias is allowed, or when
// every column it references is allowed (an item without a column reference,
// such as a literal, stays).  deny is a difference: an item goes away when its
// alias or any column it references is denied.  Exactly one of the two must be
// given; a nil slice means "not given" and an empty non-nil slice means "given
// but empty", mirroring the reference implementation's None versus [].
//
// A wildcard expands to the allow list ("*" -> "a, b", "t.*" -> "t.a, t.b") or
// becomes/extents an "except" list ("*" -> "* except (a, b)").  Removing every
// item is an error, not an empty select list.  UNION branches are rewritten
// together; deep also rewrites nested queries.
//
// A nil opts means [DefaultOptions].
func RewriteSelect(text string, allow, deny []string, deep bool, opts *Options) (string, error) {
	statement, err := singleStatement(text, opts)
	if err != nil {
		return "", err
	}
	edits, err := planSelect(text, statement.Node, allow, deny, deep)
	if err != nil {
		return "", err
	}
	return spliceEdits(text, edits), nil
}

// planSelect is the edits [RewriteSelect] would apply to an already parsed tree.
func planSelect(text string, root *Node, allow, deny []string, deep bool) ([]rewriteEdit, error) {
	if (allow == nil) == (deny == nil) {
		return nil, rewriteError("pass exactly one of allow= or deny=")
	}
	var allowNorm, denyNorm []string
	var allowSet, denySet map[string]bool
	if allow != nil {
		allowNorm = unquoteAll(allow)
		allowSet = nameSet(allowNorm)
	}
	if deny != nil {
		denyNorm = unquoteAll(deny)
		denySet = nameSet(denyNorm)
	}
	clauses := root.FindAll("selectClause")
	if len(clauses) == 0 {
		return nil, rewriteError("the statement has no select list")
	}
	if !deep {
		depths := make([]int, 0, len(clauses))
		minDepth := -1
		for _, clause := range clauses {
			depth := len(clause.Ancestors())
			depths = append(depths, depth)
			if minDepth < 0 || depth < minDepth {
				minDepth = depth
			}
		}
		outermost := make([]*Node, 0, len(clauses))
		for i, clause := range clauses {
			if depths[i] == minDepth {
				outermost = append(outermost, clause)
			}
		}
		clauses = outermost
	}
	edits := make([]rewriteEdit, 0, len(clauses))
	for _, clause := range clauses {
		seq, items := selectListRegion(clause)
		if seq == nil || len(items) == 0 {
			continue
		}
		rendered := make([]string, 0, len(items))
		for _, item := range items {
			if star := starOf(item); star != nil {
				rewritten, err := rewriteStar(text, item, star, allowNorm, denyNorm)
				if err != nil {
					return nil, err
				}
				rendered = append(rendered, rewritten)
				continue
			}
			columns := itemColumns(item)
			alias := ""
			hasAlias := false
			if child := firstChildKind(item, "identifierOrText"); child != nil {
				alias = normalizeColumn(child.Text())
				hasAlias = true
			}
			if allowSet != nil {
				byAlias := hasAlias && allowSet[alias]
				byColumns := true
				for _, column := range columns {
					if !allowSet[column] {
						byColumns = false
						break
					}
				}
				if !byAlias && !byColumns {
					continue
				}
				rendered = append(rendered, item.Text())
				continue
			}
			denied := hasAlias && denySet[alias]
			if !denied {
				for _, column := range columns {
					if denySet[column] {
						denied = true
						break
					}
				}
			}
			if !denied {
				rendered = append(rendered, item.Text())
			}
		}
		if len(rendered) == 0 {
			return nil, rewriteError("all select items would be removed")
		}
		edits = append(edits, rewriteEdit{
			start:       seq.Start(),
			end:         seq.End(),
			replacement: strings.Join(rendered, ", "),
			rank:        clauseRank["selectClause"],
		})
	}
	if len(edits) == 0 {
		return nil, rewriteError("no select list to rewrite")
	}
	return edits, nil
}

// RewriteWhere ands a row-permission predicate into every target WHERE clause.
//
// allow conditions are OR-ed together (the rows the caller may see) and deny
// conditions are AND-ed as negations (the rows it may not see); the combined
// predicate is then AND-ed with the existing condition, so an existing
// "where x = 1" becomes "where (x = 1) and (<extra>)".  A target without a
// WHERE gets one, inserted before its next clause (group by, having, qualify,
// order by, limit) or appended to the query otherwise.
//
// The targets are the outermost query specifications plus the statement's own
// update/delete; deep also rewrites every nested query.  At least one
// non-blank condition is required.  A nil slice means "not given", exactly as
// in the reference implementation.
//
// A nil opts means [DefaultOptions].
func RewriteWhere(text string, allow, deny []string, deep bool, opts *Options) (string, error) {
	statement, err := singleStatement(text, opts)
	if err != nil {
		return "", err
	}
	edits, err := planWhere(text, opts, statement.Node, allow, deny, deep)
	if err != nil {
		return "", err
	}
	return spliceEdits(text, edits), nil
}

// planWhere is the edits [RewriteWhere] would apply to an already parsed tree.
func planWhere(text string, opts *Options, root *Node, allow, deny []string, deep bool) ([]rewriteEdit, error) {
	if allow == nil && deny == nil {
		return nil, rewriteError("pass allow= or deny=")
	}
	allowList := nonBlank(allow)
	denyList := nonBlank(deny)
	if len(allowList) == 0 && len(denyList) == 0 {
		return nil, rewriteError("the condition list is empty")
	}
	parts := make([]string, 0, 2)
	if len(allowList) > 0 {
		parts = append(parts, "("+strings.Join(allowList, ") or (")+")")
	}
	if len(denyList) > 0 {
		negated := make([]string, 0, len(denyList))
		for _, condition := range denyList {
			negated = append(negated, "not ("+condition+")")
		}
		parts = append(parts, strings.Join(negated, " and "))
	}
	extra := strings.Join(parts, " and ")
	hosts := outerOf(root, isWhereHost, deep)
	if len(hosts) == 0 {
		return nil, rewriteError("the statement has no query or DML target for WHERE")
	}
	runes := []rune(text)
	edits := make([]rewriteEdit, 0, len(hosts))
	for _, host := range hosts {
		where := firstChildKind(host, "whereClause")
		if where != nil {
			keyword := "where"
			if words := splitFirstWord(where.Text()); len(words) > 0 {
				keyword = words[0]
			}
			old := ""
			if expression := firstChildKind(where, "booleanExpression"); expression != nil {
				old = expression.Text()
			} else {
				old = strings.TrimSpace(textSpan(where.Text(), len([]rune(keyword)), len([]rune(where.Text()))))
			}
			edits = append(edits, rewriteEdit{
				start:       where.Start(),
				end:         where.End(),
				replacement: keyword + " (" + old + ") and (" + extra + ")",
				rank:        clauseRank["whereClause"],
			})
			continue
		}
		following := make([]int, 0, 2)
		for _, child := range host.Nodes() {
			if followingClauses[child.Kind] && child.Start() < child.End() {
				following = append(following, child.Start())
			}
		}
		insertAt := tailOffset(text, opts, host)
		beforeClause := len(following) > 0
		if beforeClause {
			insertAt = following[0]
			for _, start := range following[1:] {
				insertAt = min(insertAt, start)
			}
		}
		lead := " "
		if insertAt > 0 && insertAt <= len(runes) && runes[insertAt-1] == ' ' {
			lead = ""
		}
		trail := ""
		if beforeClause {
			trail = " "
		}
		edits = append(edits, rewriteEdit{
			start:       insertAt,
			end:         insertAt,
			replacement: lead + "where " + extra + trail,
			rank:        clauseRank["whereClause"],
		})
	}
	return edits, nil
}

// nonBlank drops nil and whitespace-only conditions, keeping the others as
// written.
func nonBlank(conditions []string) []string {
	out := make([]string, 0, len(conditions))
	for _, condition := range conditions {
		if strings.TrimSpace(condition) != "" {
			out = append(out, condition)
		}
	}
	return out
}
