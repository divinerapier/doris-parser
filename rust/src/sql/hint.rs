//! Text-level hint (`/*+ ... */`) support.
//!
//! Everything here only needs the lexer: hints are read and edited on SQL that
//! does not even parse.  A hint block may carry several statements separated by
//! commas or whitespace; every statement is `NAME`, `NAME(args)` or a list of
//! `key=value` assignments inside its parentheses.
//!
//! Edits follow the reference implementation: in-place value replacement keeps
//! the surrounding characters untouched, while a modified block is normalised
//! to `/*+ A(...), B(...) */`.

use crate::Token;

use super::text::{chars, slice, unquote};
use super::Options;

/// One `key=value` assignment of a hint's argument list.
///
/// Keys are stored without quotes; values are the source text with surrounding
/// whitespace removed.  Arguments that are not assignments (such as `t1 t2` in
/// `leading(t1 t2)`) do not appear here.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HintAssignment {
    /// The assignment key, without quotes.
    pub key: String,
    /// The assignment value, without surrounding whitespace.
    ///
    /// The parser currently always records `Some`, including an empty string
    /// for `key=`; the option keeps the reference API's shape, where an
    /// assignment without a value part is representable.
    pub value: Option<String>,
}

/// One hint statement inside a `/*+ ... */` block.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hint {
    /// The hint name, for example `SET_VAR` or `leading`.
    pub name: String,
    /// The raw text between the parentheses; `None` when there are none.
    pub args: Option<String>,
    /// The `key=value` assignments found inside the arguments.
    pub assignments: Vec<HintAssignment>,
    /// The exact source text of this hint statement, for example `SET_VAR(a=1)`.
    pub text: String,
}

/// One `key=value` assignment plus the offsets needed to edit it in place.
#[derive(Debug, Clone)]
struct Assignment {
    name: String,
    value: Option<String>,
    key_start: usize,
    value_start: usize,
    end: usize,
}

/// One hint statement plus the block and statement spans it came from.
#[derive(Debug, Clone)]
struct HintSpan {
    name: String,
    args: Option<String>,
    assignments: Vec<HintAssignment>,
    text: String,
    block_start: usize,
    block_end: usize,
    stmt_start: usize,
    stmt_end: usize,
    args_start: usize,
    assignment_spans: Vec<Assignment>,
}

/// Every hint statement of `text`, in source order.
pub fn hints(text: &str, opts: &Options) -> Vec<Hint> {
    hint_spans(text, opts)
        .into_iter()
        .map(|span| Hint {
            name: span.name,
            args: span.args,
            assignments: span.assignments,
            text: span.text,
        })
        .collect()
}

/// The value of a hint assignment key, or the raw args of a hint with that
/// name.
///
/// Assignment keys win over hint names and the comparison is case insensitive;
/// `None` means nothing matched.  A matched key or name without a value returns
/// the empty string.
pub fn hint_value(text: &str, key: &str, opts: &Options) -> Option<String> {
    let wanted = key.to_lowercase();
    let parsed = hint_spans(text, opts);
    for hint in &parsed {
        for assignment in &hint.assignment_spans {
            if assignment.name.to_lowercase() == wanted {
                return Some(assignment.value.clone().unwrap_or_default());
            }
        }
    }
    for hint in &parsed {
        if hint.name.to_lowercase() == wanted {
            return Some(hint.args.clone().unwrap_or_default());
        }
    }
    None
}

/// Set or replace one hint statement, matched by name.
///
/// A statement of that name is replaced in place; otherwise the hint is
/// appended to the first hint block; without any block a fresh one is inserted
/// right after the query's leading keyword.
pub fn set_hint(text: &str, name: &str, args: Option<&str>, opts: &Options) -> String {
    let parsed = hint_spans(text, opts);
    let chars = chars(text);
    let wanted = name.to_lowercase();
    for hint in &parsed {
        if hint.name.to_lowercase() != wanted {
            continue;
        }
        let replacement = match args {
            Some(args) => format!("{name}({args})"),
            None => name.to_string(),
        };
        return format!(
            "{}{replacement}{}",
            slice(&chars, 0, hint.stmt_start),
            slice(&chars, hint.stmt_end, chars.len())
        );
    }
    if let Some(first) = parsed.first() {
        let block = block_statements(&parsed, first.block_start);
        let mut statements: Vec<(String, Option<String>)> = block
            .iter()
            .map(|hint| (hint.name.clone(), hint.args.clone()))
            .collect();
        statements.push((name.to_string(), args.map(str::to_string)));
        let block_end = block
            .last()
            .map(|hint| hint.block_end)
            .unwrap_or(first.block_end);
        return format!(
            "{}{}{}",
            slice(&chars, 0, first.block_start),
            render_block(&statements),
            slice(&chars, block_end, chars.len())
        );
    }
    insert_block(
        text,
        &render_block(&[(name.to_string(), args.map(str::to_string))]),
        opts,
    )
}

/// Add or update a `key=value` hint assignment.
///
/// An existing assignment with that key is updated in place; otherwise the
/// assignment is appended to a hint named `hint_name`, or a new
/// `/*+ hint_name(key=value) */` block is created.
pub fn set_hint_value(
    text: &str,
    key: &str,
    value: &str,
    hint_name: &str,
    opts: &Options,
) -> String {
    let parsed = hint_spans(text, opts);
    let chars = chars(text);
    let wanted = key.to_lowercase();
    for hint in &parsed {
        for assignment in &hint.assignment_spans {
            if assignment.name.to_lowercase() != wanted {
                continue;
            }
            return format!(
                "{}{value}{}",
                slice(&chars, 0, assignment.value_start),
                slice(&chars, assignment.end, chars.len())
            );
        }
    }
    let wanted_name = hint_name.to_lowercase();
    for hint in &parsed {
        if hint.name.to_lowercase() != wanted_name {
            continue;
        }
        let replacement = match &hint.args {
            None => format!("{}({key}={value})", hint.name),
            Some(args) => format!("{}({}, {key}={value})", hint.name, args.trim_end()),
        };
        return format!(
            "{}{replacement}{}",
            slice(&chars, 0, hint.stmt_start),
            slice(&chars, hint.stmt_end, chars.len())
        );
    }
    if let Some(first) = parsed.first() {
        let block = block_statements(&parsed, first.block_start);
        let mut statements: Vec<(String, Option<String>)> = block
            .iter()
            .map(|hint| (hint.name.clone(), hint.args.clone()))
            .collect();
        let mut replaced = false;
        for entry in &mut statements {
            if entry.0.to_lowercase() != wanted_name {
                continue;
            }
            entry.1 = Some(match entry.1.take() {
                Some(args) if !args.is_empty() => format!("{args}, {key}={value}"),
                _ => format!("{key}={value}"),
            });
            replaced = true;
            break;
        }
        if !replaced {
            statements.push((hint_name.to_string(), Some(format!("{key}={value}"))));
        }
        let block_end = block
            .last()
            .map(|hint| hint.block_end)
            .unwrap_or(first.block_end);
        return format!(
            "{}{}{}",
            slice(&chars, 0, first.block_start),
            render_block(&statements),
            slice(&chars, block_end, chars.len())
        );
    }
    insert_block(
        text,
        &render_block(&[(hint_name.to_string(), Some(format!("{key}={value}")))]),
        opts,
    )
}

/// Remove a whole hint statement by name, otherwise every assignment with that
/// key.
///
/// A statement left without arguments is removed; a block left without
/// statements is removed together with one preceding space.
pub fn remove_hint(text: &str, key: &str, opts: &Options) -> String {
    let wanted = key.to_lowercase();
    let parsed = hint_spans(text, opts);
    if parsed.is_empty() {
        return text.to_string();
    }
    let chars = chars(text);
    // Blocks in first-appearance order, like the reference implementation's
    // insertion-ordered mapping.
    let mut blocks: Vec<(usize, Vec<&HintSpan>)> = Vec::new();
    for hint in &parsed {
        match blocks
            .iter_mut()
            .find(|(start, _)| *start == hint.block_start)
        {
            Some((_, list)) => list.push(hint),
            None => blocks.push((hint.block_start, vec![hint])),
        }
    }
    let mut edits: Vec<(usize, usize, String)> = Vec::new();
    for (_, block) in &blocks {
        let mut kept: Vec<(String, Option<String>)> = Vec::new();
        let mut changed = false;
        for hint in block {
            if hint.name.to_lowercase() == wanted {
                changed = true;
                continue;
            }
            let mut args = hint.args.clone();
            if let Some(current) = &args {
                let mut dropped: Vec<&Assignment> = hint
                    .assignment_spans
                    .iter()
                    .filter(|assignment| assignment.name.to_lowercase() == wanted)
                    .collect();
                if !dropped.is_empty() {
                    changed = true;
                    dropped.sort_by(|a, b| span_key(a).cmp(&span_key(b)));
                    dropped.reverse();
                    let mut new_args = super::text::chars(current);
                    for assignment in dropped {
                        let rel_start = assignment.key_start - hint.args_start;
                        let rel_end = assignment.end - hint.args_start;
                        let tail = new_args.split_off(rel_end.min(new_args.len()));
                        new_args.truncate(rel_start.min(new_args.len()));
                        new_args.extend(tail);
                    }
                    let tidied: String = new_args.into_iter().collect();
                    let tidied = tidy_args(&tidied);
                    if tidied.is_empty() {
                        continue;
                    }
                    args = Some(tidied);
                }
            }
            kept.push((hint.name.clone(), args));
        }
        if !changed {
            continue;
        }
        let Some(block_first) = block.first() else {
            continue;
        };
        let block_end = block
            .last()
            .map_or(block_first.block_end, |hint| hint.block_end);
        if kept.is_empty() {
            let mut start = block_first.block_start;
            if start > 0 && chars.get(start - 1) == Some(&' ') {
                start -= 1;
            }
            edits.push((start, block_end, String::new()));
        } else {
            edits.push((block_first.block_start, block_end, render_block(&kept)));
        }
    }
    edits.sort_by_key(|edit| std::cmp::Reverse(edit.0));
    let mut result = chars;
    for (start, end, replacement) in edits {
        let tail = result.split_off(end.min(result.len()));
        result.truncate(start.min(result.len()));
        result.extend(replacement.chars());
        result.extend(tail);
    }
    result.into_iter().collect()
}

/// Remove every `/*+ ... */` hint block, leaving ordinary comments alone.
pub fn clear_hints(text: &str, opts: &Options) -> String {
    let mut spans: Vec<(usize, usize)> = super::lex_tokens(text, opts)
        .into_iter()
        .filter(|token| token.name == "BRACKETED_COMMENT" && token.text.starts_with("/*+"))
        .map(|token| (token.start, token.end()))
        .collect();
    spans.sort_by(|a, b| b.cmp(a));
    let mut chars = chars(text);
    for (mut start, end) in spans {
        if start > 0 && chars.get(start - 1) == Some(&' ') {
            start -= 1;
        }
        let tail = chars.split_off(end.min(chars.len()));
        chars.truncate(start.min(chars.len()));
        chars.extend(tail);
    }
    chars.into_iter().collect()
}

// ---------------------------------------------------------------------------
// internals
// ---------------------------------------------------------------------------

/// Sort key matching the reference implementation's tuple ordering.
fn span_key(assignment: &Assignment) -> (&str, &str, usize, usize, usize) {
    (
        assignment.name.as_str(),
        assignment.value.as_deref().unwrap_or(""),
        assignment.key_start,
        assignment.value_start,
        assignment.end,
    )
}

/// Whether `token` can start a hint name or an assignment key.
fn is_identifier_token(token: &Token) -> bool {
    if token.channel != 0 {
        return false;
    }
    if token.name == "IDENTIFIER" || token.name == "BACKQUOTED_IDENTIFIER" {
        return true;
    }
    let first = match token.text.chars().next() {
        Some(ch) => ch,
        None => return false,
    };
    first.is_alphabetic()
        && token
            .text
            .chars()
            .all(|ch| ch.is_alphanumeric() || ch == '_')
}

/// Parse `k=v` assignments; offsets are absolute (`base` is the offset of
/// `args` inside the whole text).
fn parse_hint_args(args: &str, base: usize, opts: &Options) -> Vec<Assignment> {
    let tokens: Vec<Token> = super::lex_tokens(args, opts)
        .into_iter()
        .filter(|token| token.kind != 0 && token.channel == 0)
        .collect();
    let arg_chars = chars(args);
    let mut out = Vec::new();
    let mut i = 0usize;
    while i < tokens.len() {
        let token = &tokens[i];
        if !is_identifier_token(token) {
            i += 1;
            continue;
        }
        if i + 1 >= tokens.len() || tokens[i + 1].text != "=" {
            i += 1;
            continue;
        }
        let key_start = base + token.start;
        let value_start = base + tokens[i + 1].end();
        let mut depth = 0i32;
        let mut j = i + 2;
        let mut value_end = base + arg_chars.len();
        while j < tokens.len() {
            let text = tokens[j].text.as_str();
            if matches!(text, "(" | "[" | "{") {
                depth += 1;
            } else if matches!(text, ")" | "]" | "}") {
                depth = (depth - 1).max(0);
            }
            if depth == 0 && text == "," {
                value_end = base + tokens[j].start;
                break;
            }
            if depth == 0
                && is_identifier_token(&tokens[j])
                && j + 1 < tokens.len()
                && tokens[j + 1].text == "="
            {
                value_end = base + tokens[j].start;
                break;
            }
            j += 1;
        }
        let value = slice(
            &arg_chars,
            value_start.saturating_sub(base),
            value_end.saturating_sub(base),
        );
        let value = value.trim().to_string();
        let mut end = value_end;
        while end > value_start {
            match arg_chars.get(end - base - 1) {
                Some(' ') | Some('\t') | Some(',') => end -= 1,
                _ => break,
            }
        }
        out.push(Assignment {
            name: unquote(&token.text),
            value: Some(value),
            key_start,
            value_start,
            end,
        });
        i = j;
    }
    out
}

/// Every hint statement of `text`, with the spans needed for text edits.
fn hint_spans(text: &str, opts: &Options) -> Vec<HintSpan> {
    let text_chars = chars(text);
    let mut out = Vec::new();
    for token in super::lex_tokens(text, opts) {
        if token.name != "BRACKETED_COMMENT" || !token.text.starts_with("/*+") {
            continue;
        }
        let inner_start = token.start + 3;
        let mut inner_end = token.end();
        let tail_start = inner_start.max(inner_end.saturating_sub(2));
        if slice(&text_chars, tail_start, inner_end) == "*/" {
            inner_end -= 2;
        }
        let inner = slice(&text_chars, inner_start, inner_end);
        let inner_tokens: Vec<Token> = super::lex_tokens(&inner, opts)
            .into_iter()
            .filter(|token| token.kind != 0 && token.channel == 0)
            .collect();
        let mut i = 0usize;
        while i < inner_tokens.len() {
            if inner_tokens[i].text == "," {
                i += 1;
                continue;
            }
            let name_token = &inner_tokens[i];
            if !is_identifier_token(name_token) {
                i += 1;
                continue;
            }
            let stmt_start = inner_start + name_token.start;
            let mut stmt_end = inner_start + name_token.end();
            let mut args: Option<String> = None;
            let mut args_start = 0usize;
            i += 1;
            if i < inner_tokens.len() && inner_tokens[i].text == "(" {
                let mut depth = 0i32;
                let mut j = i;
                let mut closed = false;
                while j < inner_tokens.len() {
                    let text = inner_tokens[j].text.as_str();
                    if text == "(" {
                        depth += 1;
                    } else if text == ")" {
                        depth -= 1;
                        if depth == 0 {
                            closed = true;
                            break;
                        }
                    }
                    j += 1;
                }
                if !closed {
                    break;
                }
                args_start = inner_start + inner_tokens[i].end();
                let args_end = inner_start + inner_tokens[j].start;
                args = Some(slice(&text_chars, args_start, args_end));
                stmt_end = inner_start + inner_tokens[j].end();
                i = j + 1;
            }
            let assignment_spans = match &args {
                Some(args) => parse_hint_args(args, args_start, opts),
                None => Vec::new(),
            };
            let assignments = assignment_spans
                .iter()
                .map(|assignment| HintAssignment {
                    key: assignment.name.clone(),
                    value: assignment.value.clone(),
                })
                .collect();
            out.push(HintSpan {
                name: unquote(&name_token.text),
                args,
                assignments,
                text: slice(&text_chars, stmt_start, stmt_end),
                block_start: token.start,
                block_end: token.end(),
                stmt_start,
                stmt_end,
                args_start,
                assignment_spans,
            });
        }
    }
    out
}

/// Render a normalised hint block: `/*+ A(...), B(...) */`.
fn render_block(statements: &[(String, Option<String>)]) -> String {
    let rendered = statements
        .iter()
        .map(|(name, args)| match args {
            Some(args) => format!("{name}({args})"),
            None => name.clone(),
        })
        .collect::<Vec<_>>()
        .join(", ");
    format!("/*+ {rendered} */")
}

/// The statements of the block that starts at `block_start`.
fn block_statements(parsed: &[HintSpan], block_start: usize) -> Vec<&HintSpan> {
    parsed
        .iter()
        .filter(|hint| hint.block_start == block_start)
        .collect()
}

/// Offset where a new hint block belongs: after `SELECT`, else after token 1.
fn hint_anchor(text: &str, opts: &Options) -> usize {
    let tokens: Vec<Token> = super::lex_tokens(text, opts)
        .into_iter()
        .filter(|token| token.kind != 0 && token.channel == 0)
        .collect();
    let Some(first) = tokens.first() else {
        return 0;
    };
    for token in &tokens {
        if token.name == "SELECT" {
            return token.end();
        }
    }
    first.end()
}

/// Insert a fresh hint block right after the query's leading keyword.
fn insert_block(text: &str, block: &str, opts: &Options) -> String {
    if text.trim().is_empty() {
        return block.to_string();
    }
    let chars = chars(text);
    let anchor = hint_anchor(text, opts);
    let head = slice(&chars, 0, anchor);
    let after = slice(&chars, anchor, chars.len())
        .trim_start_matches(' ')
        .to_string();
    if after.is_empty() {
        format!("{head} {block}")
    } else {
        format!("{head} {block} {after}")
    }
}

/// Collapse the whitespace and dangling commas left by a removed assignment.
fn tidy_args(args: &str) -> String {
    let mut out = args.trim().to_string();
    while out.contains("  ") {
        out = out.replace("  ", " ");
    }
    while out.contains(", ,") {
        out = out.replace(", ,", ",");
    }
    while out.contains(",,") {
        out = out.replace(",,", ",");
    }
    out = out.trim().to_string();
    while let Some(rest) = out.strip_prefix(',') {
        out = rest.trim().to_string();
    }
    while let Some(rest) = out.strip_suffix(',') {
        out = rest.trim().to_string();
    }
    while out.contains(", )") {
        out = out.replace(", )", ")");
    }
    out.replace(" ,", ",")
}
