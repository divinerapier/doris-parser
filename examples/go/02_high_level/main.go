// Example 2 - the high-level layer: statements, tables, columns, hints.
//
//	go run ./02_high_level
//
// The sql subpackage is the sqlglot-style layer.  Instead of a parse tree you
// get a Statement with the things an application actually asks about: its
// category, the tables it reads and writes, its CTEs, its select list, its
// clause texts, its hints - plus a navigable Node when you need to go deeper.
//
// The Python and Rust ports print the same text; see examples/README.md for the
// three commands and the diff.
package main

import (
	"fmt"
	"strings"

	"github.com/divinerapier/doris-parser/go/sql"
)

func section(title string) {
	fmt.Println()
	fmt.Printf("## %s\n", title)
}

// visible renders text on one line so that newlines stay readable.
func visible(text string) string {
	return strings.NewReplacer(`\`, `\\`, "\n", `\n`, "\r", `\r`, "\t", `\t`).Replace(text)
}

// opt renders an optional string the same way in all three languages.
func opt(value *string) string {
	if value == nil {
		return "-"
	}
	return *value
}

// quote renders an optional string in one language-neutral form.
func quote(value *string) string {
	if value == nil {
		return `"-"`
	}
	return `"` + visible(*value) + `"`
}

// flag renders a boolean as 1 or 0, like the other ports.
func flag(value bool) string {
	if value {
		return "1"
	}
	return "0"
}

func tableLine(table sql.TableRef) string {
	return fmt.Sprintf("%s:%s:%s:%s:%s", table.Kind, opt(table.Catalog), opt(table.Database), opt(table.Name), opt(table.Alias))
}

func columnLine(column sql.ColumnRef) string {
	if column.Alias == nil {
		return column.Name
	}
	return column.Name + "[" + *column.Alias + "]"
}

func join[T any](items []T, render func(T) string) string {
	parts := make([]string, len(items))
	for index, item := range items {
		parts[index] = render(item)
	}
	return strings.Join(parts, ", ")
}

func must(statement *sql.Statement, err error) *sql.Statement {
	if err != nil {
		panic(err)
	}
	return statement
}

func main() {
	// -------------------------------------------------------------------
	section("parse: a script becomes a list of statements")

	statements, err := sql.Parse("SELECT 1; INSERT INTO t VALUES (1); SELECT 2", nil)
	if err != nil {
		panic(err)
	}
	for index, statement := range statements {
		fmt.Printf("[%d] %-7s %-18s %s\n", index, statement.Category, statement.Kind, statement.SQL)
	}

	// ParseOne insists on exactly one statement; ParseExpression takes a bare
	// expression instead of a statement.
	one := must(sql.ParseOne("select 1", nil))
	fmt.Printf("parse_one        category=%s sql=%s\n", one.Category, one.SQL)
	expression, err := sql.ParseExpression("a + 1", nil)
	if err != nil {
		panic(err)
	}
	fmt.Printf("parse_expression sql=%s columns=[%s]\n", expression.SQL, strings.Join(expression.Columns, ", "))

	// -------------------------------------------------------------------
	section("the statement model")

	statement := must(sql.ParseOne("SELECT u.id, count(*) AS n FROM users u "+
		"WHERE u.age > 18 GROUP BY u.id HAVING count(*) > 2 "+
		"ORDER BY n DESC LIMIT 10", nil))
	fmt.Printf("category = %s\n", statement.Category)
	fmt.Printf("kind     = %s\n", statement.Kind)
	fmt.Printf("tables   = [%s]\n", join(statement.Tables, tableLine))
	fmt.Printf("columns  = [%s]\n", join(statement.Columns, columnLine))
	fmt.Printf("ctes     = [%s]\n", strings.Join(statement.CTEs, ", "))
	for _, clause := range []struct {
		name string
		text *string
	}{
		{"where", statement.Where},
		{"group_by", statement.GroupBy},
		{"having", statement.Having},
		{"order_by", statement.OrderBy},
		{"limit", statement.Limit},
	} {
		fmt.Printf("%-9s= %s\n", clause.name, opt(clause.text))
	}
	for _, item := range []struct {
		name string
		flag bool
	}{
		{"has_where", statement.HasWhere},
		{"has_group_by", statement.HasGroupBy},
		{"has_having", statement.HasHaving},
		{"has_order_by", statement.HasOrderBy},
		{"has_limit", statement.HasLimit},
		{"has_join", statement.HasJoin},
	} {
		fmt.Printf("%-13s= %s\n", item.name, flag(item.flag))
	}

	// -------------------------------------------------------------------
	section("input / output tables")

	// The read/write split comes from the statement's own element labels, so it
	// also covers targets that never appear in a FROM list.
	for _, text := range []string{
		"INSERT INTO db.target SELECT * FROM staging",
		"CREATE TABLE db.t (id int)",
		"WITH x AS (SELECT 1) DELETE FROM db.t WHERE id > 0",
		"SELECT * FROM a JOIN b ON a.id = b.id",
	} {
		s := must(sql.ParseOne(text, nil))
		ins := join(s.InputTables, func(t sql.TableRef) string { return t.Text })
		out := join(s.OutputTables, func(t sql.TableRef) string { return t.Text })
		if ins == "" {
			ins = "-"
		}
		if out == "" {
			out = "-"
		}
		fmt.Printf("%-7s in=%-24s out=%s\n", s.Category, ins, out)
	}

	// -------------------------------------------------------------------
	section("CTEs")

	cte := must(sql.ParseOne(
		"WITH base AS (SELECT * FROM raw), agg AS (SELECT count(*) FROM base) SELECT * FROM agg", nil))
	fmt.Printf("ctes     = [%s]\n", strings.Join(cte.CTEs, ", "))
	fmt.Printf("tables   = [%s]\n", join(cte.Tables, func(t sql.TableRef) string { return t.Text }))
	fmt.Printf("category = %s\n", cte.Category)

	// -------------------------------------------------------------------
	section("navigating the node")

	node := statement.Node
	where := node.Find("whereClause")
	fmt.Printf("find('whereClause')      text=%s\n", where.Text())
	fmt.Printf("                          line=%d column=%d\n", where.Line(), where.Column())
	fmt.Printf("find_all('limitClause')  count=%d\n", len(node.FindAll("limitClause")))
	fmt.Printf("ancestors of whereClause %s\n", join(where.Ancestors(), func(a *sql.Node) string { return a.Kind }))

	// The grammar's "label=" bindings are exposed as Arg/Args.
	insertNode := must(sql.ParseOne("INSERT INTO db.t (a, b) SELECT a, b FROM src", nil)).Node
	insert := insertNode.Find("insertTable")
	fmt.Printf("insertTable arg('tableName') = %s\n", insert.Arg("tableName").(*sql.Node).Text())
	fmt.Printf("insertTable arg('cols')      = %s\n", insert.Arg("cols").(*sql.Node).Text())
	fmt.Printf("insertTable args('cols')     = %d\n", len(insert.Args("cols")))

	// ToDict/ToJSON give the documented JSON shape; the pretty form is the same
	// text in all three ports.
	selectNode := must(sql.ParseOne("SELECT a FROM t WHERE b > 1", nil)).Node
	pretty, err := selectNode.ToJSON(2)
	if err != nil {
		panic(err)
	}
	lines := strings.Split(pretty, "\n")
	fmt.Printf("to_json lines            = %d\n", len(lines))
	fmt.Printf("to_json first two lines  = %s\n", visible(strings.Join(lines[:2], "\n")))

	// -------------------------------------------------------------------
	section("the query block: which clause is the statement's own")

	// A parse tree is flat: in the next statement both WHERE clauses are
	// siblings in document order.  Statement.Query answers "which of them
	// belongs to this statement?" so that Statement.Where and RewriteWhere
	// never disagree.
	nested := must(sql.ParseOne("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2", nil))
	fmt.Printf("statement.where          = %s\n", opt(nested.Where))
	fmt.Printf("node.find_all('whereClause') = %d\n", len(nested.Node.FindAll("whereClause")))
	subqueries := nested.Query.Subqueries()
	fmt.Printf("query.subqueries()       = %d\n", len(subqueries))
	fmt.Printf("subquery.where           = %s\n", opt(subqueries[0].Where()))

	// A window's ORDER BY belongs to the window, not to the statement.
	window := must(sql.ParseOne("SELECT a, rank() OVER (ORDER BY b) AS r FROM t", nil))
	fmt.Printf("window  order_by         = %s  has_order_by=%s\n", opt(window.OrderBy), flag(window.HasOrderBy))
	fmt.Printf("window  find_all('sortClause') = %d\n", len(window.Node.FindAll("sortClause")))

	// UPDATE and DELETE carry their clause directly, with no `query` wrapper.
	update := must(sql.ParseOne("UPDATE t SET k1 = 1 WHERE k2 = 2", nil))
	fmt.Printf("update  where            = %s  query.node.kind=%s\n", opt(update.Where), update.Query.Node.Kind)
	fmt.Printf("query.where / find()     = %s / %s\n", opt(nested.Query.Where()), nested.Query.Find("whereClause").Text())

	// -------------------------------------------------------------------
	section("splitting a script")

	for index, part := range sql.SplitSQL("SELECT 1; SELECT ';'; -- trailing comment\nSELECT 3", nil) {
		fmt.Printf("part[%d] = %s\n", index, visible(strings.TrimSpace(part)))
	}
	fmt.Println("(a ';' inside a string literal or a comment does not split)")

	// -------------------------------------------------------------------
	section("formatting")

	fmt.Println(visible(sql.FormatSQL("select a,b from t where a>1 and b<2 order by a limit 5", 2)))

	// -------------------------------------------------------------------
	section("hints")

	hinted := "SELECT /*+ SET_VAR(enable_profile=true), BROADCAST(t) */ * FROM t"
	for _, hint := range sql.Hints(hinted, nil) {
		assignments := join(hint.Assignments, func(a sql.HintAssignment) string { return a.Key + "=" + a.Value })
		fmt.Printf("hint %-10s args=%-24s assignments=[%s]\n", hint.Name, quote(hint.Args), assignments)
	}
	if value, ok := sql.HintValue(hinted, "enable_profile", nil); ok {
		fmt.Printf("hint_value      = %s\n", value)
	} else {
		fmt.Printf("hint_value      = -\n")
	}
	if value, ok := sql.HintValue(hinted, "no_such_key", nil); ok {
		fmt.Printf("hint_value miss = %s\n", value)
	} else {
		fmt.Printf("hint_value miss = -\n")
	}
	fmt.Printf("set_hint_value  = %s\n", sql.SetHintValue("SELECT * FROM t", "exec_mem_limit", "8G", "SET_VAR", nil))
	args := "t"
	fmt.Printf("set_hint(args)  = %s\n", sql.SetHint("SELECT * FROM t", "BROADCAST", &args, nil))
	fmt.Printf("set_hint(bare)  = %s\n", sql.SetHint("SELECT * FROM t", "BROADCAST", nil, nil))
	fmt.Printf("remove_hint     = %s\n", sql.RemoveHint(hinted, "enable_profile", nil))
	fmt.Printf("clear_hints     = %s\n", sql.ClearHints(hinted, nil))
}
