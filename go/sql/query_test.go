package sql_test

import (
	"strings"
	"testing"

	sql "github.com/divinerapier/doris-parser/go/sql"
)

// --- the query block: which clause does the statement own? -----------------

func TestQueryOwnedClause(t *testing.T) {
	cases := []struct {
		text string
		kind string
		want string // "" means nil
	}{
		// the statement's own clause, the ordinary case
		{"select * from t where a = 1", "whereClause", "where a = 1"},
		// a subquery's clause is not the statement's
		{"select * from (select * from t where i = 1) x", "whereClause", ""},
		{"select id from (select id from agg where id = 1) t", "whereClause", ""},
		// ... but the outer one is, when both exist
		{"SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2", "whereClause", "WHERE o = 2"},
		// a window's ORDER BY belongs to the window, not to the statement
		{"select a, rank() over (order by b) from t", "sortClause", ""},
		{"select a, row_number() over (partition by b order by c) as r from t", "sortClause", ""},
		// the outer ORDER BY wins over the subquery's
		{"select * from (select score from T1 order by id) as t order by score", "sortClause", "order by score"},
		// a subquery LIMIT is not the statement's
		{"SELECT * FROM (SELECT * FROM t LIMIT 5) x", "limitClause", ""},
		{"select * from (select * from t limit 5) x limit 10", "limitClause", "limit 10"},
		// set operations keep the outer clause
		{"select a from t union all select a from u order by a limit 5", "limitClause", "limit 5"},
		// DML carries its clause directly, with no query wrapper
		{"update t set k1 = 1 where k2 = 2", "whereClause", "where k2 = 2"},
		{"delete from t where k = 1", "whereClause", "where k = 1"},
		// ... even when a subquery sits inside the condition
		{"update t a set a.k1 = 1 where a.k2 in (select k from u)", "whereClause", "where a.k2 in (select k from u)"},
		// INSERT ... SELECT owns the select's clause
		{"INSERT INTO t SELECT a FROM u WHERE x = 1", "whereClause", "WHERE x = 1"},
		// WITH: a CTE body's clause is not the statement's
		{"with c as (select k from u where k > 1) select x from t", "whereClause", ""},
		// qualification clauses
		{"select a from t qualify row_number() over (order by a) > 1", "qualifyClause", "qualify row_number() over (order by a) > 1"},
		{"select a from t group by a having count(*) > 1", "havingClause", "having count(*) > 1"},
		{"select a from t group by a", "aggClause", "group by a"},
	}
	for _, tc := range cases {
		statement, err := sql.ParseOne(tc.text, nil)
		if err != nil {
			t.Fatalf("%q: %v", tc.text, err)
		}
		got := ""
		if text := statement.Query.ClauseText(tc.kind); text != nil {
			got = *text
		}
		if got != tc.want {
			t.Errorf("%q %s:\n  got  %q\n  want %q", tc.text, tc.kind, got, tc.want)
		}
	}
}

func TestQueryAgreesWithStatementFields(t *testing.T) {
	// The two paths to a clause must never disagree.
	text := "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2"
	statement, err := sql.ParseOne(text, nil)
	if err != nil {
		t.Fatal(err)
	}
	if statement.Where == nil || *statement.Where != "WHERE o = 2" {
		t.Fatalf("Statement.Where = %v", statement.Where)
	}
	if got := statement.Query.Where(); got == nil || *got != *statement.Where {
		t.Fatalf("Query.Where = %v, Statement.Where = %q", got, *statement.Where)
	}
	if !statement.HasWhere {
		t.Fatal("HasWhere is false")
	}
}

func TestQuerySubqueriesAreExplicit(t *testing.T) {
	statement, err := sql.ParseOne("SELECT * FROM (SELECT * FROM t WHERE i = 1) x", nil)
	if err != nil {
		t.Fatal(err)
	}
	if statement.Where != nil {
		t.Fatalf("statement claims a WHERE: %q", *statement.Where)
	}
	subqueries := statement.Query.Subqueries()
	if len(subqueries) != 1 {
		t.Fatalf("got %d subqueries", len(subqueries))
	}
	if got := subqueries[0].Where(); got == nil || *got != "WHERE i = 1" {
		t.Fatalf("subquery WHERE = %v", got)
	}
}

func TestQuerySubqueriesExcludeItself(t *testing.T) {
	for _, text := range []string{
		"select * from t where a = 1",
		"update t set k = 1 where j = 2",
		"INSERT INTO t SELECT a FROM u WHERE x = 1",
	} {
		statement, err := sql.ParseOne(text, nil)
		if err != nil {
			t.Fatal(err)
		}
		if statement.Query.Where() == nil {
			t.Fatalf("%q: no WHERE", text)
		}
		for _, sub := range statement.Query.Subqueries() {
			if sub.Node == statement.Query.Node {
				t.Fatalf("%q: subqueries include the query itself", text)
			}
		}
	}
}

// --- the discrepancy the two implementations used to have -----------------

func TestStatementWhereMatchesWhatRewriteWhereEdits(t *testing.T) {
	text := "SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2"
	rewritten, err := sql.RewriteWhere(text, []string{"o > 0"}, nil, false, nil)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(rewritten, "o > 0") {
		t.Fatalf("outer predicate not rewritten: %q", rewritten)
	}
	if !strings.Contains(rewritten, "i = 1") {
		t.Fatalf("inner predicate was touched: %q", rewritten)
	}
}

func TestRewriteLimitTargetsTheOuterLimitOnly(t *testing.T) {
	text := "select * from (select * from t limit 5) x limit 10"
	got, err := sql.RewriteLimit(text, 100, nil, "set", false, nil)
	if err != nil {
		t.Fatal(err)
	}
	want := "select * from (select * from t limit 5) x limit 100"
	if got != want {
		t.Fatalf("got  %q\nwant %q", got, want)
	}
}

// --- the builder: composition equals sequential calls ---------------------

var combineCases = []string{
	"select a, b from t",
	"select * from t",
	"select * from t where c = 1",
	"select * from t order by a limit 5",
	"select a, b from t where c = 1 order by a",
	"select t.* from t where t.x > 0",
	"SELECT e.* FROM emp e",
	"select a from t where b in (select k from u)",
	"select a, b from t group by a having count(*) > 1",
	"select * from t1 join t2 on t1.a = t2.a",
	"select a, b from t limit 10 offset 5",
	"insert into t select * from u where u.x = 1",
	"update t set k = 1 where j = 2",
	"delete from t where k = 1",
	"select a from t qualify row_number() over (order by a) > 1",
	"select * from (select a from t where x = 1) s",
}

func TestBuilderMatchesSequentialRewrites(t *testing.T) {
	for _, text := range combineCases {
		// three parses
		sequential, seqErr := sql.RewriteLimit(text, 100, nil, "set", false, nil)
		if seqErr == nil {
			sequential, seqErr = sql.RewriteSelect(sequential, []string{"a", "b"}, nil, false, nil)
		}
		if seqErr == nil {
			sequential, seqErr = sql.RewriteWhere(sequential, []string{"c = 1"}, nil, false, nil)
		}
		// one parse
		combined, combErr := sql.Rewrite(text, nil).
			Select().Allow("a", "b").
			Where().Allow("c = 1").
			Limit(100).Set(nil).
			SQL()
		if seqErr != nil {
			if combErr == nil {
				t.Errorf("%q: sequential failed (%v) but the builder did not", text, seqErr)
				continue
			}
			if seqErr.Error() != combErr.Error() {
				t.Errorf("%q: different errors:\n  seq  %v\n  comb %v", text, seqErr, combErr)
			}
			continue
		}
		if combErr != nil {
			t.Errorf("%q: builder failed: %v", text, combErr)
			continue
		}
		if combined != sequential {
			t.Errorf("%q:\n  seq  %q\n  comb %q", text, sequential, combined)
		}
	}
}

func TestBuilderInsertsClausesInGrammarOrder(t *testing.T) {
	// Three insertions at one offset must not produce "from t limit 100 where".
	want := "select * from t where (a > 0) limit 100"
	got, err := sql.Rewrite("select * from t", nil).
		Where().Allow("a > 0").
		Limit(100).Set(nil).
		SQL()
	if err != nil {
		t.Fatal(err)
	}
	if got != want {
		t.Fatalf("got  %q\nwant %q", got, want)
	}
	// the reverse call order yields the same SQL
	reversed, err := sql.Rewrite("select * from t", nil).
		Limit(100).Set(nil).
		Where().Allow("a > 0").
		SQL()
	if err != nil {
		t.Fatal(err)
	}
	if reversed != want {
		t.Fatalf("reverse order got %q, want %q", reversed, want)
	}
}

// --- the builder: single stages -------------------------------------------

func TestBuilderLimitStages(t *testing.T) {
	cases := []struct {
		text string
		run  func(*sql.Rewriter) *sql.Rewriter
		want string
	}{
		{
			"select * from t",
			func(r *sql.Rewriter) *sql.Rewriter { return r.Limit(100).Set(nil) },
			"select * from t limit 100",
		},
		{
			"select * from t limit 5",
			func(r *sql.Rewriter) *sql.Rewriter { return r.Limit(100).Set(nil) },
			"select * from t limit 100",
		},
		{
			"select * from t limit 500",
			func(r *sql.Rewriter) *sql.Rewriter { return r.Limit(100).Min() },
			"select * from t limit 100",
		},
		{
			"select * from t limit 50",
			func(r *sql.Rewriter) *sql.Rewriter { return r.Limit(100).Min() },
			"select * from t limit 50",
		},
	}
	for _, tc := range cases {
		got, err := tc.run(sql.Rewrite(tc.text, nil)).SQL()
		if err != nil {
			t.Fatalf("%q: %v", tc.text, err)
		}
		if got != tc.want {
			t.Errorf("%q: got %q, want %q", tc.text, got, tc.want)
		}
	}
}

func TestBuilderLimitWithOffset(t *testing.T) {
	offset := 5
	got, err := sql.Rewrite("select * from t", nil).Limit(10).Set(&offset).SQL()
	if err != nil {
		t.Fatal(err)
	}
	if want := "select * from t limit 5, 10"; got != want {
		t.Fatalf("got %q, want %q", got, want)
	}
}

func TestBuilderSelectStages(t *testing.T) {
	cases := []struct {
		text string
		run  func(*sql.Rewriter) *sql.Rewriter
		want string
	}{
		{
			"select a, b, c from t",
			func(r *sql.Rewriter) *sql.Rewriter { return r.Select().Allow("a", "c") },
			"select a, c from t",
		},
		{
			"select a, b, c from t",
			func(r *sql.Rewriter) *sql.Rewriter { return r.Select().Deny("b") },
			"select a, c from t",
		},
		{
			"select * from t",
			func(r *sql.Rewriter) *sql.Rewriter { return r.Select().Allow("a", "b") },
			"select a, b from t",
		},
	}
	for _, tc := range cases {
		got, err := tc.run(sql.Rewrite(tc.text, nil)).SQL()
		if err != nil {
			t.Fatalf("%q: %v", tc.text, err)
		}
		if got != tc.want {
			t.Errorf("%q: got %q, want %q", tc.text, got, tc.want)
		}
	}
}

func TestBuilderWhereStages(t *testing.T) {
	got, err := sql.Rewrite("select a from t", nil).Where().Allow("a > 0").SQL()
	if err != nil {
		t.Fatal(err)
	}
	if want := "select a from t where (a > 0)"; got != want {
		t.Fatalf("got %q, want %q", got, want)
	}

	got, err = sql.Rewrite("select a from t", nil).Where().Deny("a > 0").SQL()
	if err != nil {
		t.Fatal(err)
	}
	if want := "select a from t where not (a > 0)"; got != want {
		t.Fatalf("got %q, want %q", got, want)
	}
}

func TestBuilderWhereCombinesWithExisting(t *testing.T) {
	// The result must match the one-shot function, parenthesisation included.
	want, err := sql.RewriteWhere("select a from t where b = 1", []string{"c = 2"}, nil, false, nil)
	if err != nil {
		t.Fatal(err)
	}
	got, err := sql.Rewrite("select a from t where b = 1", nil).Where().Allow("c = 2").SQL()
	if err != nil {
		t.Fatal(err)
	}
	if got != want {
		t.Fatalf("got %q, want %q", got, want)
	}
}

func TestBuilderPreservesUnrelatedText(t *testing.T) {
	text := "select  a ,  b  from  t  -- keep me\nwhere  c = 1"
	want := "select  a  from  t  -- keep me\nwhere  c = 1"
	got, err := sql.Rewrite(text, nil).Select().Allow("a").SQL()
	if err != nil {
		t.Fatal(err)
	}
	if got != want {
		t.Fatalf("got  %q\nwant %q", got, want)
	}
}

// --- the builder: guards --------------------------------------------------

func TestBuilderRejectsDoubleSelectStage(t *testing.T) {
	rewriter := sql.Rewrite("select a, b from t", nil).Select().Allow("a")
	if _, err := rewriter.Select().Allow("b").SQL(); err == nil {
		t.Fatal("no error for a second select stage")
	} else if !strings.Contains(err.Error(), "already been configured") {
		t.Fatalf("unexpected error: %v", err)
	}
}

func TestBuilderRejectsDoubleWhereStage(t *testing.T) {
	rewriter := sql.Rewrite("select a from t", nil).Where().Allow("a > 0")
	if _, err := rewriter.Where().Deny("b > 0").SQL(); err == nil {
		t.Fatal("no error for a second where stage")
	} else if !strings.Contains(err.Error(), "already been configured") {
		t.Fatalf("unexpected error: %v", err)
	}
}

func TestBuilderRejectsBadLimit(t *testing.T) {
	if _, err := sql.Rewrite("select * from t", nil).Limit(-1).Set(nil).SQL(); err == nil {
		t.Fatal("no error for a negative limit")
	}
}

func TestBuilderSurfacesParseErrors(t *testing.T) {
	if _, err := sql.Rewrite("select 1 limit", nil).SQL(); err == nil {
		t.Fatal("no error for invalid SQL")
	}
}

func TestBuilderRequiresASingleStatement(t *testing.T) {
	_, err := sql.Rewrite("select 1; select 2", nil).SQL()
	if err == nil || !strings.Contains(err.Error(), "exactly one statement") {
		t.Fatalf("unexpected error: %v", err)
	}
}

func TestBuilderWithoutAnyStageIsIdentity(t *testing.T) {
	text := "select a  from  t"
	got, err := sql.Rewrite(text, nil).SQL()
	if err != nil {
		t.Fatal(err)
	}
	if got != text {
		t.Fatalf("got %q, want %q", got, text)
	}
}
