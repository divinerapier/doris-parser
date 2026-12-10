//! Command line front end for the Rust Doris parser.
//!
//! ```console
//! cargo run --example parse -- [-r RULE] [--json] [SQL...]
//! ```
//!
//! SQL is taken from the remaining arguments (joined by spaces) or, when no SQL
//! argument is present, from standard input. The canonical s-expression is
//! printed by default; `--json` prints a hand-rolled JSON tree instead (no
//! serde dependency). Errors go to stderr with a non-zero exit status.

use std::fmt::Write as _;
use std::io::{self, BufRead, Read, Write as _};

use doris_parser::{parse_rule, Child, Node};

const USAGE: &str = "\
usage: cargo run --example parse -- [-r RULE] [--json] [SQL...]

Parse Doris SQL with the Rust runtime.

  -r, --rule RULE  parser entry rule (default: multiStatements)
      --json       print the tree as JSON instead of a canonical s-expression
      --batch      read escaped statements from stdin, print OK<TAB>tree or FAIL<TAB>error
  -h, --help       show this help

SQL is read from the remaining arguments (joined by spaces) or, when absent,
from standard input.
";

fn main() {
    let mut args = std::env::args().skip(1);
    let mut rule = String::from("multiStatements");
    let mut json = false;
    let mut batch = false;
    let mut words: Vec<String> = Vec::new();

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "-h" | "--help" => {
                print!("{USAGE}");
                return;
            }
            "--json" => json = true,
            "--batch" => batch = true,
            "-r" | "--rule" => match args.next() {
                Some(value) => rule = value,
                None => usage_error("missing value for -r/--rule"),
            },
            "--" => {
                words.extend(args);
                break;
            }
            _ => words.push(arg),
        }
    }

    if batch {
        run_batch(&rule);
        return;
    }

    let sql = if words.is_empty() {
        let mut buffer = String::new();
        if let Err(err) = io::stdin().read_to_string(&mut buffer) {
            usage_error(&format!("cannot read standard input: {err}"));
        }
        buffer
    } else {
        words.join(" ")
    };

    match parse_rule(&sql, &rule) {
        Ok(tree) if json => println!("{}", node_json(&tree)),
        Ok(tree) => println!("{}", tree.sexpr()),
        Err(err) => {
            eprintln!("error: {err}");
            eprintln!("       {}", err.message);
            std::process::exit(1);
        }
    }
}

/// Report a command line problem and exit with the conventional usage status.
/// Parse escaped statements from standard input, one per line, and print
/// "OK<TAB><tree>" or "FAIL<TAB><error>" for each.  The tree omits alternative
/// labels, matching the ANTLR reference.  Used by the official test harness.
///
/// The work runs on a thread with a large stack: deeply nested expressions can
/// exhaust the default 8 MiB stack of the main thread.
fn run_batch(rule: &str) {
    let rule = rule.to_string();
    std::thread::Builder::new()
        .name("batch".to_string())
        .stack_size(64 * 1024 * 1024)
        .spawn(move || run_batch_inner(&rule))
        .expect("spawn batch thread")
        .join()
        .expect("batch thread panicked");
}

fn run_batch_inner(rule: &str) {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = stdout.lock();
    for line in stdin.lock().lines() {
        let line = match line {
            Ok(value) => value,
            Err(_) => break,
        };
        let sql = unescape_line(&line);
        match parse_rule(&sql, rule) {
            Ok(tree) => {
                let _ = writeln!(out, "OK\t{}", tree.sexpr_rule_names());
            }
            Err(err) => {
                let msg = err.to_string().replace('\n', " ");
                let _ = writeln!(out, "FAIL\t{msg}");
            }
        }
    }
}

/// Decode the shared one-line escaping (`\\`, `\n`, `\r`, `\t`).
fn unescape_line(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('n') => out.push('\n'),
            Some('t') => out.push('\t'),
            Some('r') => out.push('\r'),
            Some(other) => out.push(other),
            None => out.push('\\'),
        }
    }
    out
}

fn usage_error(message: &str) -> ! {
    eprintln!("error: {message}");
    eprintln!("{USAGE}");
    std::process::exit(2);
}

/// Serialize a node in the same shape as the Python reference's `to_dict`.
fn node_json(node: &Node) -> String {
    let mut out = String::new();
    write_node(node, &mut out);
    out
}

fn write_node(node: &Node, out: &mut String) {
    out.push('{');
    let _ = write!(out, "\"rule\":{}", json_string(node.rule));
    if let Some(alt) = node.alt {
        if !alt.is_empty() {
            let _ = write!(out, ",\"alt\":{}", json_string(alt));
        }
    }
    if !node.labels.is_empty() {
        out.push_str(",\"labels\":{");
        for (position, (name, indexes)) in node.labels.iter().enumerate() {
            if position > 0 {
                out.push(',');
            }
            let _ = write!(out, "{}:[", json_string(name));
            for (index, child) in indexes.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                let _ = write!(out, "{child}");
            }
            out.push(']');
        }
        out.push('}');
    }
    out.push_str(",\"children\":[");
    for (position, child) in node.children.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        match child {
            Child::Token(token) => {
                let _ = write!(
                    out,
                    "{{\"token\":{},\"text\":{}}}",
                    json_string(token.name),
                    json_string(&token.text)
                );
            }
            Child::Node(nested) => write_node(nested, out),
        }
    }
    out.push_str("]}");
}

/// Escape `value` as a JSON string literal.
fn json_string(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for character in value.chars() {
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{0008}' => out.push_str("\\b"),
            '\u{000C}' => out.push_str("\\f"),
            other if (other as u32) < 0x20 => {
                let _ = write!(out, "\\u{:04x}", other as u32);
            }
            other => out.push(other),
        }
    }
    out.push('"');
    out
}
