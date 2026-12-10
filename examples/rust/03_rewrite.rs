//! Example 3 - rewriting: limits, column permissions, row permissions.
//!
//!     cargo run --quiet --bin 03_rewrite
//!
//! Every rewrite parses the statement once and then splices the source text, so
//! everything outside the rewritten range - keyword case, comments, whitespace -
//! survives byte for byte.  The functions return a `RewriteError` when the
//! rewrite cannot be applied and carry the `ParseError` inside it when the input
//! does not parse; both implement `DorisError`, so one identity covers the
//! library.
//!
//! The Python and Go ports print the same text; see `examples/README.md`.

use doris_parser::sql::{
    rewrite, rewrite_limit, rewrite_select, rewrite_where, Options as SqlOptions, RewriteError,
};

/// `section` prints one banner, separating the parts of the tour.
fn section(title: &str) {
    println!();
    println!("## {title}");
}

/// `show` prints one rewrite result; a failure prints the error, so a port
/// cannot silently diverge from the reference.
fn show(label: &str, result: Result<String, RewriteError>) {
    match result {
        Ok(text) => println!("{label:<22} {text}"),
        Err(error) => println!("{label:<22} !! {error}"),
    }
}

/// `is_doris_error` is where the shared error identity shows up: taking
/// `&dyn DorisError` accepts a `RewriteError` and a `ParseError` alike, and the
/// compiler checks that bound.
fn is_doris_error(error: &dyn doris_parser::DorisError) -> bool {
    !error.to_string().is_empty()
}

/// `truncate` shortens text to `limit` characters, like the other ports.
fn truncate(text: &str, limit: usize) -> String {
    text.chars().take(limit).collect()
}

fn main() {
    let options = SqlOptions::default();

    // -------------------------------------------------------------------
    section("rewrite_limit: set a new limit");

    show(
        "no limit",
        rewrite_limit("SELECT * FROM t", 10, None, "set", false, &options),
    );
    show(
        "replace",
        rewrite_limit(
            "SELECT * FROM t LIMIT 100",
            10,
            None,
            "set",
            false,
            &options,
        ),
    );
    show(
        "with offset",
        rewrite_limit(
            "SELECT * FROM t LIMIT 100",
            10,
            Some(20),
            "set",
            false,
            &options,
        ),
    );

    // "min" keeps the tighter of the existing and the requested limit - useful
    // when a quota must never be loosened by the statement itself.
    show(
        "min (tighter)",
        rewrite_limit("SELECT * FROM t LIMIT 5", 100, None, "min", false, &options),
    );
    show(
        "min (looser)",
        rewrite_limit(
            "SELECT * FROM t LIMIT 500",
            10,
            None,
            "min",
            false,
            &options,
        ),
    );

    // deep=true also rewrites nested queries; shallow stops at the outermost
    // LIMIT.
    let nested = "SELECT * FROM (SELECT * FROM t LIMIT 100) x LIMIT 200";
    show(
        "shallow",
        rewrite_limit(nested, 10, None, "set", false, &options),
    );
    show(
        "deep",
        rewrite_limit(nested, 10, None, "set", true, &options),
    );

    // -------------------------------------------------------------------
    section("rewrite_select: column level access control");

    // An allow list keeps what the user may see.  A wildcard is expanded, so the
    // result is explicit and downstream tools see exactly what is read.
    show(
        "allow, explicit",
        rewrite_select(
            "SELECT id, name, salary FROM emp",
            Some(&["id", "name"]),
            None,
            false,
            &options,
        ),
    );
    show(
        "allow, wildcard",
        rewrite_select(
            "SELECT * FROM emp",
            Some(&["id", "name"]),
            None,
            false,
            &options,
        ),
    );
    show(
        "allow, qualified",
        rewrite_select(
            "SELECT e.* FROM emp e",
            Some(&["e.id", "e.name"]),
            None,
            false,
            &options,
        ),
    );

    // A deny list removes what the user must not see; a surviving wildcard keeps
    // its shape as "except (...)":
    show(
        "deny, explicit",
        rewrite_select(
            "SELECT id, name, salary FROM emp",
            None,
            Some(&["salary"]),
            false,
            &options,
        ),
    );
    show(
        "deny, wildcard",
        rewrite_select(
            "SELECT * FROM emp",
            None,
            Some(&["salary"]),
            false,
            &options,
        ),
    );
    show(
        "deny, nested",
        rewrite_select(
            "SELECT * FROM (SELECT * FROM emp) x",
            None,
            Some(&["salary"]),
            true,
            &options,
        ),
    );

    // -------------------------------------------------------------------
    section("rewrite_where: row level access control");

    // An allow list is OR-ed into the predicate; a deny list is AND-ed as
    // "not ...".  The original condition is preserved inside parentheses.
    show(
        "allow",
        rewrite_where(
            "SELECT * FROM orders",
            Some(&["region = 'EU'"]),
            None,
            false,
            &options,
        ),
    );
    show(
        "allow + existing",
        rewrite_where(
            "SELECT * FROM orders WHERE amount > 100",
            Some(&["region = 'EU'"]),
            None,
            false,
            &options,
        ),
    );
    show(
        "deny",
        rewrite_where(
            "SELECT * FROM orders",
            None,
            Some(&["tenant_id <> 7"]),
            false,
            &options,
        ),
    );
    show(
        "deny + existing",
        rewrite_where(
            "SELECT * FROM orders WHERE amount > 100",
            None,
            Some(&["tenant_id <> 7"]),
            false,
            &options,
        ),
    );
    show(
        "allow + deny",
        rewrite_where(
            "SELECT * FROM orders",
            Some(&["region = 'EU'"]),
            Some(&["tenant_id <> 7"]),
            false,
            &options,
        ),
    );

    // -------------------------------------------------------------------
    section("the staged builder: one parse, many rewrites");

    // `rewrite_limit`, `rewrite_select` and `rewrite_where` each parse their
    // input, so calling the three of them parses the same SQL three times.
    // `rewrite` parses once, collects every edit against that one tree, and
    // splices them in one go.
    let text = "SELECT id, name, salary FROM emp";
    let sequential = rewrite_limit(text, 100, None, "set", false, &options)
        .and_then(|out| rewrite_select(&out, Some(&["id", "name"]), None, false, &options))
        .and_then(|out| rewrite_where(&out, Some(&["dept = 3"]), None, false, &options));
    let built = rewrite(text, &options)
        .select()
        .allow(&["id", "name"])
        .where_()
        .allow(&["dept = 3"])
        .limit(100)
        .set(None)
        .sql();

    let sequential_text = sequential.clone().unwrap_or_else(|error| format!("!! {error}"));
    show("sequential", Ok(sequential_text.clone()));
    show("builder", built.clone());
    if let Ok(built_text) = &built {
        let same = if *built_text == sequential_text { "yes" } else { "no" };
        println!("{:<22} {same}", "identical");
    }

    // Stage order does not matter for the result: clauses are inserted in the
    // order the grammar defines, not in the order the stages were called.
    let reordered = rewrite(text, &options)
        .limit(100)
        .set(None)
        .where_()
        .allow(&["dept = 3"])
        .select()
        .allow(&["id", "name"])
        .sql();
    let reordered_text = reordered.clone().unwrap_or_else(|error| format!("!! {error}"));
    show("reordered stages", Ok(reordered_text.clone()));
    if let Ok(built_text) = &built {
        let same = if reordered_text == *built_text { "yes" } else { "no" };
        println!("{:<22} {same}", "same result");
    }

    // Re-entering a stage is refused instead of silently rewriting twice.
    let double = {
        let mut rewriter = rewrite("SELECT a, b FROM t", &options);
        let stage = rewriter.select().allow(&["a"]);
        stage.select().allow(&["b"]).sql()
    };
    if let Err(error) = double {
        println!("{:<22} {}", "double select", truncate(&error.to_string(), 60));
    }

    section("errors");

    // A rewrite that would remove every column is refused instead of producing
    // "SELECT FROM emp".
    match rewrite_select("SELECT a FROM emp", Some(&["b"]), None, false, &options) {
        Ok(text) => println!("rewrite_select -> {text}"),
        Err(error) => println!(
            "rewrite_select -> RewriteError | {}",
            truncate(&error.to_string(), 60)
        ),
    }

    // A parse failure arrives as the Parse variant of the same error type, so
    // one match covers the library.
    match rewrite_limit("SELECT FROM", 10, None, "set", false, &options) {
        Ok(text) => println!("rewrite_limit  -> {text}"),
        Err(RewriteError::Parse(error)) => {
            println!(
                "rewrite_limit  -> {:<13} | {}",
                "ParseError",
                truncate(&error.to_string(), 60)
            );
            println!("                  (line/column/expected are fields of ParseError)");
        }
        Err(RewriteError::Invalid(message)) => {
            println!("rewrite_limit  -> {:<13} | {message}", "RewriteError");
        }
    }
    let shared = rewrite_limit("SELECT FROM", 10, None, "set", false, &options);
    println!(
        "IsDorisError   -> {}",
        shared
            .as_ref()
            .err()
            .map(|error| is_doris_error(error))
            .unwrap_or(false)
    );
}
