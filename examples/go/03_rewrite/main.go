// Example 3 - rewriting: limits, column permissions, row permissions.
//
//	go run ./03_rewrite
//
// Every rewrite parses the statement once and then splices the source text, so
// everything outside the rewritten range - keyword case, comments, whitespace -
// survives byte for byte.  The functions return a *sql.RewriteError when the
// rewrite cannot be applied (and a *dorisparser.ParseError when the input does
// not parse); both are Doris errors, so one check covers the library.
//
// The Python and Rust ports print the same text; see examples/README.md.
package main

import (
	"errors"
	"fmt"

	dorisparser "github.com/divinerapier/doris-parser/go"
	"github.com/divinerapier/doris-parser/go/sql"
)

func section(title string) {
	fmt.Println()
	fmt.Printf("## %s\n", title)
}

// show prints one rewrite result; a failure prints the error, so a port cannot
// silently diverge from the reference.
func show(label, text string, err error) {
	if err != nil {
		fmt.Printf("%-22s !! %s\n", label, err)
		return
	}
	fmt.Printf("%-22s %s\n", label, text)
}

// rewriteLimit and rewriteSelect keep the call sites below readable.
func rewriteLimit(text string, limit int, offset *int, mode string, deep bool) (string, error) {
	return sql.RewriteLimit(text, limit, offset, mode, deep, nil)
}

func rewriteSelect(text string, allow, deny []string, deep bool) (string, error) {
	return sql.RewriteSelect(text, allow, deny, deep, nil)
}

func rewriteWhere(text string, allow, deny []string, deep bool) (string, error) {
	return sql.RewriteWhere(text, allow, deny, deep, nil)
}

// truncate shortens text to limit runes, like the other ports.
func truncate(text string, limit int) string {
	runes := []rune(text)
	if len(runes) <= limit {
		return text
	}
	return string(runes[:limit])
}

func main() {
	// -------------------------------------------------------------------
	section("rewrite_limit: set a new limit")

	text, err := rewriteLimit("SELECT * FROM t", 10, nil, "set", false)
	show("no limit", text, err)
	text, err = rewriteLimit("SELECT * FROM t LIMIT 100", 10, nil, "set", false)
	show("replace", text, err)
	offset := 20
	text, err = rewriteLimit("SELECT * FROM t LIMIT 100", 10, &offset, "set", false)
	show("with offset", text, err)

	// "min" keeps the tighter of the existing and the requested limit - useful
	// when a quota must never be loosened by the statement itself.
	text, err = rewriteLimit("SELECT * FROM t LIMIT 5", 100, nil, "min", false)
	show("min (tighter)", text, err)
	text, err = rewriteLimit("SELECT * FROM t LIMIT 500", 10, nil, "min", false)
	show("min (looser)", text, err)

	// deep=true also rewrites nested queries; shallow stops at the outermost
	// LIMIT.
	nested := "SELECT * FROM (SELECT * FROM t LIMIT 100) x LIMIT 200"
	text, err = rewriteLimit(nested, 10, nil, "set", false)
	show("shallow", text, err)
	text, err = rewriteLimit(nested, 10, nil, "set", true)
	show("deep", text, err)

	// -------------------------------------------------------------------
	section("rewrite_select: column level access control")

	// An allow list keeps what the user may see.  A wildcard is expanded, so the
	// result is explicit and downstream tools see exactly what is read.
	text, err = rewriteSelect("SELECT id, name, salary FROM emp", []string{"id", "name"}, nil, false)
	show("allow, explicit", text, err)
	text, err = rewriteSelect("SELECT * FROM emp", []string{"id", "name"}, nil, false)
	show("allow, wildcard", text, err)
	text, err = rewriteSelect("SELECT e.* FROM emp e", []string{"e.id", "e.name"}, nil, false)
	show("allow, qualified", text, err)

	// A deny list removes what the user must not see; a surviving wildcard keeps
	// its shape as "except (...)":
	text, err = rewriteSelect("SELECT id, name, salary FROM emp", nil, []string{"salary"}, false)
	show("deny, explicit", text, err)
	text, err = rewriteSelect("SELECT * FROM emp", nil, []string{"salary"}, false)
	show("deny, wildcard", text, err)
	text, err = rewriteSelect("SELECT * FROM (SELECT * FROM emp) x", nil, []string{"salary"}, true)
	show("deny, nested", text, err)

	// -------------------------------------------------------------------
	section("rewrite_where: row level access control")

	// An allow list is OR-ed into the predicate; a deny list is AND-ed as
	// "not ...".  The original condition is preserved inside parentheses.
	text, err = rewriteWhere("SELECT * FROM orders", []string{"region = 'EU'"}, nil, false)
	show("allow", text, err)
	text, err = rewriteWhere("SELECT * FROM orders WHERE amount > 100", []string{"region = 'EU'"}, nil, false)
	show("allow + existing", text, err)
	text, err = rewriteWhere("SELECT * FROM orders", nil, []string{"tenant_id <> 7"}, false)
	show("deny", text, err)
	text, err = rewriteWhere("SELECT * FROM orders WHERE amount > 100", nil, []string{"tenant_id <> 7"}, false)
	show("deny + existing", text, err)
	text, err = rewriteWhere("SELECT * FROM orders", []string{"region = 'EU'"}, []string{"tenant_id <> 7"}, false)
	show("allow + deny", text, err)

	// -------------------------------------------------------------------
	section("the staged builder: one parse, many rewrites")

	// RewriteLimit, RewriteSelect and RewriteWhere each parse their input, so
	// calling the three of them parses the same SQL three times.  Rewrite parses
	// once, collects every edit against that one tree, and splices them at once.
	text = "SELECT id, name, salary FROM emp"
	sequential, seqErr := rewriteLimit(text, 100, nil, "set", false)
	if seqErr == nil {
		sequential, seqErr = rewriteSelect(sequential, []string{"id", "name"}, nil, false)
	}
	if seqErr == nil {
		sequential, seqErr = rewriteWhere(sequential, []string{"dept = 3"}, nil, false)
	}
	built, builtErr := sql.Rewrite(text, nil).
		Select().Allow("id", "name").
		Where().Allow("dept = 3").
		Limit(100).Set(nil).
		SQL()
	show("sequential", sequential, seqErr)
	show("builder", built, builtErr)
	if seqErr == nil && builtErr == nil {
		same := "no"
		if built == sequential {
			same = "yes"
		}
		fmt.Printf("%-22s %s\n", "identical", same)
	}

	// Stage order does not matter for the result: clauses are inserted in the
	// order the grammar defines, not in the order the stages were called.
	reordered, reorderedErr := sql.Rewrite(text, nil).
		Limit(100).Set(nil).
		Where().Allow("dept = 3").
		Select().Allow("id", "name").
		SQL()
	show("reordered stages", reordered, reorderedErr)
	if builtErr == nil && reorderedErr == nil {
		same := "no"
		if reordered == built {
			same = "yes"
		}
		fmt.Printf("%-22s %s\n", "same result", same)
	}

	// Re-entering a stage is refused instead of silently rewriting twice.
	_, doubleErr := sql.Rewrite("SELECT a, b FROM t", nil).Select().Allow("a").Select().Allow("b").SQL()
	var duplicate *sql.RewriteError
	if errors.As(doubleErr, &duplicate) {
		fmt.Printf("%-22s %s\n", "double select", truncate(doubleErr.Error(), 60))
	}

	// -------------------------------------------------------------------
	section("errors")

	var rewriteErr *sql.RewriteError

	// A rewrite that would remove every column is refused instead of producing
	// "SELECT FROM emp".
	_, err = rewriteSelect("SELECT a FROM emp", []string{"b"}, nil, false)
	if errors.As(err, &rewriteErr) {
		fmt.Printf("rewrite_select -> RewriteError | %s\n", truncate(err.Error(), 60))
	}

	// Both parse failures and rewrite failures are Doris errors, so one check
	// covers the library.
	_, err = rewriteLimit("SELECT FROM", 10, nil, "set", false)
	var parseErr *dorisparser.ParseError
	if errors.As(err, &parseErr) {
		fmt.Printf("rewrite_limit  -> %-13s | %s\n", "ParseError", truncate(err.Error(), 60))
		fmt.Println("                  (line/column/expected are fields of ParseError)")
	}
	if dorisparser.IsDorisError(err) {
		fmt.Println("IsDorisError   -> true")
	}
}
