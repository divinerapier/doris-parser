package sql

import (
	"strings"
	"unicode"
	"unicode/utf8"

	dorisparser "github.com/divinerapier/doris-parser/go"
)

// Table kinds reported by [TableRef.Kind], one per relationPrimary alternative.
const (
	// TableKindTable is a plain named relation ("db.t a").
	TableKindTable = "table"

	// TableKindTableFunction is a table valued function ("numbers('n' = '1')").
	TableKindTableFunction = "table_function"

	// TableKindSubquery is a derived table ("(select 1) x").
	TableKindSubquery = "subquery"

	// TableKindRelationList is a parenthesised relation list.
	TableKindRelationList = "relation_list"

	// TableKindUnnest is an unnest function ("unnest([1, 2, 3]) as x").
	TableKindUnnest = "unnest"
)

// TableRef is one relation of a FROM/JOIN list (or the whole query).
//
// Catalog, Database, Name and Alias are nil when the statement does not carry
// them; for example a subquery has no Name and a table without a namespace has
// neither Catalog nor Database.
type TableRef struct {
	// Kind is one of the TableKind* constants.
	Kind string

	// Catalog is the first part of a three part name, if any.
	Catalog *string

	// Database is the schema part of a qualified name, if any.
	Database *string

	// Name is the relation name; nil for subqueries, relation lists and
	// unnest.
	Name *string

	// Alias is the table alias without a leading AS and without quotes.
	Alias *string

	// Text is the exact source text of the relation.
	Text string
}

// ColumnRef is one item of a SELECT list.
type ColumnRef struct {
	// Name is the alias when the item is aliased, else the item's source
	// text with surrounding whitespace removed.
	Name string

	// Alias is the explicit alias without quotes, or nil.
	Alias *string

	// Text is the exact source text of the select item.
	Text string
}

// Clause kinds used by [Statement]'s clause accessors.
const (
	clauseWhere   = "whereClause"
	clauseGroupBy = "aggClause"
	clauseOrderBy = "sortClause"
	clauseHaving  = "havingClause"
	clauseQualify = "qualifyClause"
	clauseLimit   = "limitClause"
)

// Statement is the semantic view of one parsed statement.
//
// The clause fields hold the raw source text of the first matching clause, or
// nil when the statement has no such clause; the Has* flags report whether the
// clause appears anywhere in the statement.
type Statement struct {
	// Kind is the most specific alternative label on the statement spine, for
	// example "statementDefault", "createTable" or "insertTable".
	Kind string

	// Category is the normalized first-keyword group, for example "SELECT",
	// "CREATE" or "OTHER"; see docs/high-level-api.md §3.1.
	Category string

	// Tables are the relationPrimary relations in document order.
	Tables []TableRef

	// InputTables are the tables the statement reads: every relation of the
	// statement plus the source side of INSERT ... SELECT, CREATE TABLE LIKE,
	// MERGE, LOAD FROM TABLE and the object of DESCRIBE/ANALYZE/SHOW/EXPORT.
	// Entries whose text equals an output table's text are excluded, and
	// duplicates are dropped by (kind, catalog, database, name).
	InputTables []TableRef

	// OutputTables are the tables the statement writes: the INSERT target, the
	// UPDATE/DELETE/MERGE target, the created object of CREATE, the altered or
	// dropped object, TRUNCATE/COPY INTO, and LOAD's "INTO TABLE".
	OutputTables []TableRef

	// Hints are the hint statements found in the statement's text; see
	// [Hints].  They are read with the lexer only, so a hint survives even in
	// SQL that does not parse.
	Hints []Hint

	// CTEs are the names defined by WITH clauses, in document order.
	CTEs []string

	// Columns are the outermost select list items; a CTE or a subquery has a
	// deeper selectClause and is therefore not reported, while every clause at
	// the outermost depth is (so "SELECT ... UNION SELECT ..." reports both
	// sides).
	Columns []ColumnRef

	// HasWhere reports whether this statement owns a WHERE clause.  A clause
	// inside a subquery or CTE does not count; use Query.Subqueries to reach it.
	HasWhere bool

	// HasGroupBy reports whether this statement owns a GROUP BY (aggClause).
	HasGroupBy bool

	// HasOrderBy reports whether this statement owns an ORDER BY (sortClause).
	// A sortClause inside OVER (...) belongs to the window and never counts.
	HasOrderBy bool

	// HasHaving reports whether this statement owns a HAVING clause.
	HasHaving bool

	// HasQualify reports whether this statement owns a QUALIFY clause.
	HasQualify bool

	// HasLimit reports whether this statement owns a LIMIT clause.
	HasLimit bool

	// HasJoin reports whether a JOIN relation occurs anywhere.
	HasJoin bool

	// Where is the source text of this statement's own WHERE clause, or nil.
	// See Query for the block-level view.
	Where *string

	// GroupBy is the source text of this statement's own GROUP BY clause, or nil.
	GroupBy *string

	// Having is the source text of this statement's own HAVING clause, or nil.
	Having *string

	// Qualify is the source text of this statement's own QUALIFY clause, or nil.
	Qualify *string

	// Limit is the source text of this statement's own LIMIT clause, or nil.
	Limit *string

	// OrderBy is the source text of this statement's own ORDER BY clause, or nil.
	OrderBy *string

	// Query is the query-block view: which clause the statement itself owns,
	// and the subqueries it contains.
	Query *Query

	// SQL is the exact source text of the statement.
	SQL string

	// Formatted is [FormatSQL] applied to SQL with defaultIndent spaces per
	// parenthesis level.
	Formatted string

	// Node is the navigable view of the statement subtree.
	Node *Node
}

// newStatement wraps one low-level statement node parsed from src.
func newStatement(raw *dorisparser.Node, src string) *Statement {
	stmt := &Statement{
		SQL:  raw.Text(src),
		Node: wrapNode(raw, src, nil),
	}
	stmt.Kind = computeKind(stmt.Node)
	stmt.Category = computeCategory(stmt.Node, stmt.Kind)
	stmt.Tables = computeTables(stmt.Node)
	stmt.OutputTables = computeOutputTables(stmt)
	stmt.InputTables = computeInputTables(stmt)
	stmt.Hints = Hints(stmt.SQL, nil)
	stmt.CTEs = computeCTEs(stmt.Node)
	stmt.Columns = computeColumns(stmt.Node)
	stmt.Query = newQuery(stmt.Node)
	// The flags are views over the clause texts, exactly as in the Python and
	// Rust ports: one piece of state, two ways to ask about it.
	stmt.Where = stmt.Query.Where()
	stmt.GroupBy = stmt.Query.GroupBy()
	stmt.Having = stmt.Query.Having()
	stmt.Qualify = stmt.Query.Qualify()
	stmt.Limit = stmt.Query.Limit()
	stmt.OrderBy = stmt.Query.OrderBy()
	stmt.HasWhere = stmt.Where != nil
	stmt.HasGroupBy = stmt.GroupBy != nil
	stmt.HasOrderBy = stmt.OrderBy != nil
	stmt.HasHaving = stmt.Having != nil
	stmt.HasQualify = stmt.Qualify != nil
	stmt.HasLimit = stmt.Limit != nil
	stmt.HasJoin = len(stmt.Node.FindAll("joinRelation")) > 0
	stmt.Formatted = FormatSQL(stmt.SQL, defaultIndent)
	return stmt
}

// computeKind resolves the alternative label of the statement, looking through
// the statementBase/statementBaseAlias indirection the grammar introduces.
func computeKind(node *Node) string {
	kind := node.Alt
	if kind != "statementBaseAlias" {
		return kind
	}
	base := firstChildKind(node, "statementBase")
	if base == nil {
		return kind
	}
	baseAlt := base.Alt
	if strings.HasSuffix(baseAlt, "Alias") {
		if inner := firstChildWithAlt(base); inner != nil {
			return inner.Alt
		}
	}
	return baseAlt
}

// firstChildKind returns the first direct node child with the given rule name.
func firstChildKind(node *Node, kind string) *Node {
	for _, child := range node.Nodes() {
		if child.Kind == kind {
			return child
		}
	}
	return nil
}

// firstChildWithAlt returns the first direct node child carrying an alternative
// label.
func firstChildWithAlt(node *Node) *Node {
	for _, child := range node.Nodes() {
		if child.Alt != "" {
			return child
		}
	}
	return nil
}

// categoryByKeyword maps the first keyword of a statement to its category.
var categoryByKeyword = map[string]string{
	"SELECT":   "SELECT",
	"WITH":     "SELECT",
	"(":        "SELECT",
	"VALUES":   "VALUES",
	"INSERT":   "INSERT",
	"UPDATE":   "UPDATE",
	"DELETE":   "DELETE",
	"MERGE":    "MERGE",
	"COPY":     "COPY",
	"TRUNCATE": "TRUNCATE",
	"CREATE":   "CREATE",
	"ALTER":    "ALTER",
	"DROP":     "DROP",
	"SHOW":     "SHOW",
	"DESC":     "DESCRIBE",
	"DESCRIBE": "DESCRIBE",
	"SET":      "SET",
	"UNSET":    "UNSET",
	"USE":      "USE",
	"LOAD":     "LOAD",
	"EXPORT":   "EXPORT",
	"ADMIN":    "ADMIN",
	"CALL":     "CALL",
	"GRANT":    "GRANT",
	"REVOKE":   "REVOKE",
	"ANALYZE":  "ANALYZE",
	"KILL":     "KILL",
	"REFRESH":  "REFRESH",
	"BACKUP":   "BACKUP",
	"RESTORE":  "RESTORE",
	"BEGIN":    "TRANSACTION",
	"COMMIT":   "TRANSACTION",
	"ROLLBACK": "TRANSACTION",
	"START":    "TRANSACTION",
}

// cteCategoryByKind maps a statement kind that may start with a CTE to its
// category; a CTE can lead a query or a DML statement.
var cteCategoryByKind = map[string]string{
	"insertTable":   "INSERT",
	"insertIntoTVF": "INSERT",
	"update":        "UPDATE",
	"delete":        "DELETE",
	"mergeInto":     "MERGE",
	"truncateTable": "TRUNCATE",
	"copyInto":      "COPY",
}

// computeCategory groups the statement by its first keyword; a leading WITH
// defers to the statement kind.
func computeCategory(node *Node, kind string) string {
	keyword := firstKeyword(node)
	if keyword == "EXPLAIN" {
		return "EXPLAIN"
	}
	if keyword == "WITH" {
		if category, ok := cteCategoryByKind[kind]; ok {
			return category
		}
		return "SELECT"
	}
	if category, ok := categoryByKeyword[keyword]; ok {
		return category
	}
	return "OTHER"
}

// firstKeyword returns the uppercased text of the first default-channel token
// inside the statement node (contract §3.1). The parse tree only retains
// default-channel tokens, so the first token leaf is that keyword.
func firstKeyword(node *Node) string {
	if node == nil {
		return ""
	}
	for _, child := range node.Children {
		switch c := child.(type) {
		case *Token:
			if c.Kind != 0 {
				return strings.ToUpper(c.Text)
			}
		case *Node:
			if keyword := firstKeyword(c); keyword != "" {
				return keyword
			}
		}
	}
	return ""
}

// splitFirstWord splits text like Python's text.split(None, 1): at most two
// pieces at the first run of whitespace, with leading whitespace removed.
func splitFirstWord(text string) []string {
	i := 0
	for i < len(text) {
		r, size := utf8.DecodeRuneInString(text[i:])
		if !unicode.IsSpace(r) {
			break
		}
		i += size
	}
	if i >= len(text) {
		return nil
	}
	words := make([]string, 0, 2)
	start := i
	for i < len(text) {
		r, size := utf8.DecodeRuneInString(text[i:])
		if unicode.IsSpace(r) {
			break
		}
		i += size
	}
	words = append(words, text[start:i])
	for i < len(text) {
		r, size := utf8.DecodeRuneInString(text[i:])
		if !unicode.IsSpace(r) {
			break
		}
		i += size
	}
	if i < len(text) {
		words = append(words, text[i:])
	}
	return words
}

// quotes are the characters an identifier alias may be wrapped in.
const quotes = "`\"'"

// unquote trims text and removes one matching pair of identifier quotes.
func unquote(text string) string {
	text = strings.TrimSpace(text)
	if len(text) >= 2 && text[0] == text[len(text)-1] && strings.ContainsRune(quotes, rune(text[0])) {
		return text[1 : len(text)-1]
	}
	return text
}

// computeTables classifies every relationPrimary of the statement.
func computeTables(node *Node) []TableRef {
	relations := node.FindAll("relationPrimary")
	tables := make([]TableRef, 0, len(relations))
	for _, rel := range relations {
		switch rel.Alt {
		case "tableName":
			tables = append(tables, tableNameRef(rel))
		case "tableValuedFunction":
			tables = append(tables, TableRef{
				Kind:  TableKindTableFunction,
				Name:  tableValueFunctionName(rel),
				Alias: relationAlias(rel),
				Text:  rel.Text(),
			})
		case "aliasedQuery":
			tables = append(tables, TableRef{
				Kind:  TableKindSubquery,
				Alias: relationAlias(rel),
				Text:  rel.Text(),
			})
		case "relationList":
			tables = append(tables, TableRef{Kind: TableKindRelationList, Text: rel.Text()})
		case "unnestFunction":
			tables = append(tables, TableRef{
				Kind:  TableKindUnnest,
				Alias: relationAlias(rel),
				Text:  rel.Text(),
			})
		}
	}
	return tables
}

// tableNameRef builds the reference of a "catalog.database.table" relation.
func tableNameRef(rel *Node) TableRef {
	ref := TableRef{Kind: TableKindTable, Alias: relationAlias(rel), Text: rel.Text()}
	if multi := firstChildKind(rel, "multipartIdentifier"); multi != nil {
		applyParts(&ref, multipartParts(multi))
	}
	return ref
}

// multipartParts returns the unquoted identifier parts of a
// multipartIdentifier node, in source order.
func multipartParts(multi *Node) []string {
	parts := make([]string, 0, 3)
	if multi == nil {
		return parts
	}
	for _, child := range multi.Nodes() {
		if child.Kind == "errorCapturingIdentifier" {
			parts = append(parts, unquote(child.Text()))
		}
	}
	return parts
}

// applyParts fills catalog, database and name from the trailing parts of a
// qualified name: 1 part is name, 2 are database.name, 3 or more are
// catalog.database.name.
func applyParts(ref *TableRef, parts []string) {
	switch {
	case len(parts) >= 3:
		ref.Catalog, ref.Database, ref.Name = &parts[len(parts)-3], &parts[len(parts)-2], &parts[len(parts)-1]
	case len(parts) == 2:
		ref.Database, ref.Name = &parts[0], &parts[1]
	case len(parts) == 1:
		ref.Name = &parts[0]
	}
}

// tableFromParts builds a plain table reference from name parts and a source
// text.
func tableFromParts(parts []string, alias *string, text string) TableRef {
	ref := TableRef{Kind: TableKindTable, Alias: alias, Text: text}
	applyParts(&ref, parts)
	return ref
}

// nonTableKinds are fragments of a statement kind whose "name" label denotes
// something other than a table (a database, a role, a policy, ...); such
// statements have no output table.
var nonTableKinds = []string{
	"Database",
	"Catalog",
	"Role",
	"Policy",
	"Job",
	"Function",
	"Resource",
	"Repository",
	"Integration",
	"Stage",
	"Branch",
	"Cluster",
}

// spine returns the rule node that carries the statement's own element labels,
// looking through the statementBase/statementBaseAlias indirection.
func (s *Statement) spine() *Node {
	node := s.Node
	if node.Alt != "statementBaseAlias" {
		return node
	}
	base := firstChildKind(node, "statementBase")
	if base == nil {
		return node
	}
	if strings.HasSuffix(base.Alt, "Alias") {
		if inner := firstChildWithAlt(base); inner != nil {
			return inner
		}
	}
	return base
}

// labelTable returns the table referenced by the first present element label
// of labels whose child is a multipartIdentifier or an identifier.
func labelTable(node *Node, labels ...string) *TableRef {
	for _, label := range labels {
		child, ok := node.Arg(label).(*Node)
		if !ok || (child.Kind != "multipartIdentifier" && child.Kind != "identifier") {
			continue
		}
		parts := multipartParts(child)
		if child.Kind == "identifier" {
			parts = parts[:0]
			for _, part := range strings.Split(child.Text(), ".") {
				parts = append(parts, unquote(part))
			}
		}
		ref := tableFromParts(parts, nil, child.Text())
		return &ref
	}
	return nil
}

// bareIdentifier returns the first multipartIdentifier of the statement that
// does not sit inside a relation (TRUNCATE, DESCRIBE and ANALYZE fall back to
// it when the grammar carries no label).
func bareIdentifier(node *Node) *TableRef {
	for _, candidate := range node.Walk() {
		if candidate.Kind != "multipartIdentifier" {
			continue
		}
		inRelation := false
		for _, ancestor := range candidate.Ancestors() {
			if ancestor.Kind == "relationPrimary" {
				inRelation = true
				break
			}
		}
		if inRelation {
			continue
		}
		ref := tableFromParts(multipartParts(candidate), nil, candidate.Text())
		return &ref
	}
	return nil
}

// computeOutputTables resolves the write targets of a statement.
func computeOutputTables(s *Statement) []TableRef {
	spine := s.spine()
	for _, word := range nonTableKinds {
		if strings.Contains(s.Kind, word) {
			return []TableRef{}
		}
	}
	if s.Kind == "load" {
		for _, node := range s.Node.Walk() {
			if node.Kind != "dataDesc" {
				continue
			}
			if table := labelTable(node, "targetTableName"); table != nil {
				return []TableRef{*table}
			}
		}
		return []TableRef{}
	}
	var table *TableRef
	switch s.Category {
	case "INSERT", "UPDATE", "DELETE":
		table = labelTable(spine, "tableName")
	case "MERGE":
		table = labelTable(spine, "targetTable")
	case "CREATE":
		table = labelTable(spine, "name", "mvName")
	case "ALTER", "DROP":
		table = labelTable(spine, "tableName", "table", "name")
	case "TRUNCATE", "COPY":
		table = labelTable(spine, "name", "tableName", "table")
		if table == nil {
			table = bareIdentifier(s.Node)
		}
	}
	if table == nil {
		return []TableRef{}
	}
	return []TableRef{*table}
}

// tableKey identifies a table for input de-duplication.  A nil part and the
// empty string are distinct, like None and "" in the reference.
func tableKeyOf(table TableRef) [4]string {
	part := func(value *string) string {
		if value == nil {
			return "\x00nil"
		}
		return "\x01" + *value
	}
	return [4]string{table.Kind, part(table.Catalog), part(table.Database), part(table.Name)}
}

// computeInputTables resolves the read side of a statement.
func computeInputTables(s *Statement) []TableRef {
	outputs := make(map[string]bool, len(s.OutputTables))
	for _, table := range s.OutputTables {
		outputs[table.Text] = true
	}
	out := make([]TableRef, 0, len(s.Tables)+2)
	seen := make(map[[4]string]bool, len(s.Tables)+2)
	add := func(table *TableRef) {
		if table == nil || outputs[table.Text] {
			return
		}
		key := tableKeyOf(*table)
		if seen[key] {
			return
		}
		seen[key] = true
		out = append(out, *table)
	}
	for i := range s.Tables {
		add(&s.Tables[i])
	}
	for _, node := range s.Node.Walk() {
		if node.Kind == "dataDesc" {
			add(labelTable(node, "sourceTableName"))
		}
	}
	add(labelTable(s.spine(), "existedTable", "baseTable", "source", "srcRelation"))
	switch s.Category {
	case "EXPORT", "DESCRIBE", "SHOW", "ANALYZE":
		labeled := labelTable(s.spine(), "tableName", "table", "name", "mvName")
		add(labeled)
		if labeled == nil && (s.Category == "DESCRIBE" || s.Category == "ANALYZE") {
			// "DESC <table>" and "ANALYZE TABLE <table>" carry no label.
			add(bareIdentifier(s.Node))
		}
	}
	return out
}

// tableValueFunctionName returns the function name of a table valued function.
func tableValueFunctionName(rel *Node) *string {
	ident := firstChildKind(rel, "identifier")
	if ident == nil {
		return nil
	}
	name := unquote(ident.Text())
	return &name
}

// relationAlias returns the alias of a relation, without a leading AS or
// quotes, or nil.
func relationAlias(rel *Node) *string {
	alias := firstChildKind(rel, "tableAlias")
	if alias == nil {
		return nil
	}
	text := strings.TrimSpace(alias.Text())
	if strings.HasPrefix(strings.ToUpper(text), "AS ") {
		text = strings.TrimSpace(text[3:])
	}
	if text == "" {
		return nil
	}
	unquoted := unquote(text)
	return &unquoted
}

// computeCTEs collects the names defined by the WITH clauses of the statement.
func computeCTEs(node *Node) []string {
	names := make([]string, 0, 4)
	for _, cte := range node.FindAll("cte") {
		for _, alias := range cte.Nodes() {
			if alias.Kind != "aliasQuery" {
				continue
			}
			if ident := firstChildKind(alias, "identifier"); ident != nil {
				names = append(names, unquote(ident.Text()))
			}
		}
	}
	return names
}

// computeColumns collects the select list of the outermost query only.
func computeColumns(node *Node) []ColumnRef {
	clauses := node.FindAll("selectClause")
	columns := make([]ColumnRef, 0, 8)
	if len(clauses) == 0 {
		return columns
	}
	type located struct {
		depth  int
		clause *Node
	}
	locatedClauses := make([]located, len(clauses))
	minDepth := -1
	for i, clause := range clauses {
		depth := len(clause.Ancestors())
		locatedClauses[i] = located{depth: depth, clause: clause}
		if minDepth < 0 || depth < minDepth {
			minDepth = depth
		}
	}
	chosen := make(map[[2]int]bool, len(locatedClauses))
	for _, item := range locatedClauses {
		if item.depth == minDepth {
			chosen[[2]int{item.clause.Start(), item.clause.End()}] = true
		}
	}
	// A scalar subquery inside a select item nests its own namedExpression;
	// only items whose nearest selectClause is one of the chosen clauses count.
	for _, named := range node.FindAll("namedExpression") {
		nested := false
		for _, ancestor := range named.Ancestors() {
			if ancestor.Kind == "namedExpression" {
				nested = true
				break
			}
		}
		if nested {
			continue
		}
		owner := (*Node)(nil)
		for _, ancestor := range named.Ancestors() {
			if ancestor.Kind == "selectClause" {
				owner = ancestor
				break
			}
		}
		if owner == nil || !chosen[[2]int{owner.Start(), owner.End()}] {
			continue
		}
		columns = append(columns, namedExpressionRef(named))
	}
	return columns
}

// namedExpressionRef builds the reference of one select list item.
func namedExpressionRef(named *Node) ColumnRef {
	aliasNode := firstChildKind(named, "identifierOrText")
	exprNode := firstChildKind(named, "expression")
	var alias *string
	if aliasNode != nil {
		unquoted := unquote(aliasNode.Text())
		alias = &unquoted
	}
	name := ""
	switch {
	case alias != nil:
		name = *alias
	case exprNode != nil:
		name = strings.TrimSpace(exprNode.Text())
	default:
		name = strings.TrimSpace(named.Text())
	}
	return ColumnRef{Name: name, Alias: alias, Text: named.Text()}
}

// ToDict returns the dictionary shape of the statement: kind, category, tables,
// ctes, columns and the wrapped node.
func (s *Statement) ToDict() map[string]any {
	tables := make([]any, 0, len(s.Tables))
	for _, table := range s.Tables {
		tables = append(tables, map[string]any{
			"kind":     table.Kind,
			"catalog":  optionalString(table.Catalog),
			"database": optionalString(table.Database),
			"name":     optionalString(table.Name),
			"alias":    optionalString(table.Alias),
			"text":     table.Text,
		})
	}
	columns := make([]any, 0, len(s.Columns))
	for _, column := range s.Columns {
		columns = append(columns, map[string]any{
			"name":  column.Name,
			"alias": optionalString(column.Alias),
			"text":  column.Text,
		})
	}
	return map[string]any{
		"kind":     s.Kind,
		"category": s.Category,
		"tables":   tables,
		"ctes":     s.CTEs,
		"columns":  columns,
		"node":     s.Node.ToDict(),
	}
}

// ToJSON renders [Statement.ToDict] as JSON; the optional indent is the number
// of spaces per level, zero meaning a single compact line.
func (s *Statement) ToJSON(indent ...int) (string, error) {
	return marshalJSON(s.ToDict(), indent...)
}

// optionalString converts an optional field to its JSON value: the string, or
// nil when absent.
func optionalString(value *string) any {
	if value == nil {
		return nil
	}
	return *value
}

// String implements [fmt.Stringer] for debugging.
func (s *Statement) String() string {
	return "Statement(" + s.Category + ", " + s.Kind + ")"
}
