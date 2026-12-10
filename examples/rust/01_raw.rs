//! Example 1 - the low-level layer: tokens, raw trees, any grammar rule.
//!
//!     cargo run --quiet --bin 01_raw
//!
//! The crate root is the low-level layer: the lexer, the parser VM and the raw
//! parse tree.  It has no opinions about SQL.  You choose the entry rule and
//! get back exactly the tree the grammar describes.
//!
//! The Python and Go ports print the same text, so the three can be diffed; see
//! `examples/README.md`.

use doris_parser::{self as dp, Options, Token};

/// `section` prints one banner, separating the parts of the tour.
fn section(title: &str) {
    println!();
    println!("## {title}");
}

/// `visible` renders text on one line so that whitespace tokens stay readable.
fn visible(text: &str) -> String {
    text.replace('\\', "\\\\")
        .replace('\n', "\\n")
        .replace('\r', "\\r")
        .replace('\t', "\\t")
}

const SQL: &str = "SELECT u.id, count(*) AS n\nFROM users u\nWHERE u.age > 18";

fn main() {
    // -------------------------------------------------------------------
    section("tokens: symbolic name, channel, position, text");

    // Every token carries its symbolic name, its exact text, a 1-based
    // line/column and a code point offset.  Channel 0 is the parser's stream; 1
    // is whitespace and "--" comments; 2 is block comments.
    let tokens = dp::tokenize(SQL);
    let shown: Vec<&Token> = tokens.iter().filter(|token| token.channel == 0).collect();
    println!(
        "total={} visible={} hidden={}",
        tokens.len(),
        shown.len(),
        tokens.len() - shown.len()
    );
    for token in shown.iter().take(6) {
        println!(
            "{:<14} channel={} line={} col={} start={} text=\"{}\"",
            token.name,
            token.channel,
            token.line,
            token.column,
            token.start,
            visible(&token.text)
        );
    }
    println!("...");
    if let Some(token) = tokens.iter().find(|token| token.channel != 0) {
        println!(
            "{:<14} channel={} text=\"{}\"",
            token.name,
            token.channel,
            visible(&token.text)
        );
    }

    // Only the default channel reaches the parser, and the stream always ends
    // with an EOF token.
    let last = shown.last().expect("at least one visible token");
    println!("last token={} eof={}", last.name, last.is_eof());

    // -------------------------------------------------------------------
    section("the whole script: multiStatements");

    let script = "SELECT 1; SELECT 2";
    let tree = dp::parse(script).expect("script parses");
    let mut selects = 0;
    let mut items = 0;
    let mut nodes = 0;
    let mut token_items = 0;
    for child in tree.walk() {
        items += 1;
        match child {
            dp::WalkItem::Token(token) => {
                token_items += 1;
                if token.name == "SELECT" {
                    selects += 1;
                }
            }
            dp::WalkItem::Node(_) => nodes += 1,
        }
    }
    println!("rule={} children={}", tree.rule, tree.children.len());
    println!("statements={}", tree.find_all("statement").len());
    println!("select keywords={selects}");

    // -------------------------------------------------------------------
    section("any grammar rule can be the entry point");

    for (entry, text) in [
        ("singleStatement", "select 1"),
        ("expressionWithEof", "a + 1 * f(b)"),
        ("query", "select * from t"),
        ("statement", "insert into t values (1)"),
    ] {
        let node = dp::parse_rule(text, entry).expect("entry rule parses");
        println!("{entry:<18} rule={}", node.rule);
    }

    // -------------------------------------------------------------------
    section("the s-expression, as the ANTLR reference parser prints it");

    let expr = dp::parse_expression("a + 1").expect("expression parses");
    // sexpr keeps the alternative labels; sexpr_rule_names drops them, which is
    // exactly ANTLR's toStringTree() and what the conformance corpus compares.
    println!("with alternatives: {}", expr.sexpr());
    println!("rule names only  : {}", expr.sexpr_rule_names());

    // -------------------------------------------------------------------
    section("walking and searching the tree");

    // walk() visits nodes and tokens in document order; find_all() keeps the
    // nodes of one rule, or of one labelled alternative.
    println!("walk items={items} nodes={nodes} tokens={token_items}");
    println!("find_all('query')={}", tree.find_all("query").len());
    let arithmetic = dp::parse_expression("a + 1 * b").expect("expression parses");
    println!(
        "find_all('arithmeticBinary')={}",
        arithmetic.find_all("arithmeticBinary").len()
    );

    // The raw tree knows its spans; text() slices the original source.
    let first = &tree.find_all("statement")[0];
    println!(
        "statement[0] span={}..{} text='{}'",
        first.start,
        first.end,
        first.text(script)
    );

    // -------------------------------------------------------------------
    section("options");

    // case_sensitive turns off the keyword folding Doris applies by default;
    // no_backslash_escapes switches the string literal rules.
    for flag in [false, true] {
        let options = Options {
            case_sensitive: flag,
            ..Options::default()
        };
        let outcome = if dp::parse_with("SeLeCt 1", &options).is_ok() {
            "ok"
        } else {
            "rejected"
        };
        println!("case_sensitive={flag:<5} 'SeLeCt 1' -> {outcome}");
    }

    let escaped = r"select 'a\'b'";
    for flag in [false, true] {
        let options = Options {
            no_backslash_escapes: flag,
            ..Options::default()
        };
        let names: Vec<&str> = dp::tokenize_with(escaped, &options)
            .iter()
            .filter(|token| token.channel == 0)
            .map(|token| token.name)
            .collect();
        println!("no_backslash_escapes={flag:<5} -> [{}]", names.join(", "));
    }
}
