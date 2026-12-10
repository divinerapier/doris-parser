//! Tier 1 official corpus: SQL from the Apache Doris FE parser unit tests.
//!
//! The corpus lives in `../testdata/official` (extracted from
//! `fe/fe-core/src/test/java/org/apache/doris/nereids/**`) and the expected
//! verdicts/trees come from the ANTLR reference parser.  Every statement must
//! either parse to the identical tree or be rejected.

use std::fs;
use std::path::PathBuf;

use doris_parser::parse;

fn official_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../testdata/official")
}

fn load(name: &str) -> Vec<String> {
    let path = official_dir().join(name);
    let text =
        fs::read_to_string(&path).unwrap_or_else(|err| panic!("read {}: {err}", path.display()));
    text.lines()
        .filter(|line| !line.trim().is_empty())
        .map(|line| line.to_string())
        .collect()
}

/// Decode the shared one-line escaping (`\\`, `\n`, `\r`, `\t`).
fn unescape(line: &str) -> String {
    let mut out = String::with_capacity(line.len());
    let mut chars = line.chars();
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

#[test]
fn official_fe_corpus() {
    let handle = std::thread::Builder::new()
        .name("official".to_string())
        .stack_size(64 * 1024 * 1024)
        .spawn(run_official_corpus)
        .expect("spawn official thread");
    let (passed, total, failures) = handle.join().expect("official thread panicked");
    eprintln!("official fe corpus: {passed}/{total} passed");
    assert_eq!(failures, 0, "{failures}/{total} official cases failed");
}

fn run_official_corpus() -> (usize, usize, usize) {
    let cases = load("fe-cases.txt");
    let expected = load("fe-expected.txt");
    assert_eq!(
        cases.len(),
        expected.len(),
        "official corpus is not aligned: {} cases, {} expectations",
        cases.len(),
        expected.len()
    );
    assert!(cases.len() > 2000, "official corpus looks truncated");
    let mut failures = 0usize;
    for (index, (raw, want)) in cases.iter().zip(expected.iter()).enumerate() {
        let sql = unescape(raw);
        let got = match parse(&sql) {
            Ok(tree) => format!("OK\t{}", tree.sexpr_rule_names()),
            Err(_) => "FAIL".to_string(),
        };
        if &got != want {
            failures += 1;
            if failures <= 10 {
                eprintln!(
                    "official case {index} failed:\n  sql      {sql:.140}\n  expected {:.140}\n  got      {:.140}",
                    want, got
                );
            }
        }
    }
    (cases.len() - failures, cases.len(), failures)
}
