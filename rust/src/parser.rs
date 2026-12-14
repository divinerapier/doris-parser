//! Backtracking virtual machine that executes the compiled Doris grammar.
//!
//! The generated program is a flat array of `[opcode, a, b]` triples. Rules run
//! their alternatives in grammar order, guided by the generated FIRST sets;
//! directly left-recursive rules run as Pratt parsers using the precedence
//! compiled into their suffix alternatives.
//!
//! Every choice point is restorable, so the tree is built incrementally and
//! discarded on backtracking. Only failures are retained for diagnostics: the
//! furthest token position reached and the token kinds expected there.

use std::collections::BTreeSet;
use std::thread;

use crate::tables::{self, alt_label, has_set, set_contains, set_kinds, AltEntry};
use crate::tables_gen::{PARSER_CHOICE_TABLES, PARSER_RULES, PARSER_RULE_KINDS, PARSER_RULE_NAMES};
use crate::tree::{Child, Node, Token};
use crate::{Options, ParseError};

/// Recursion depths at or below this value are safe to evaluate on a typical
/// 1–2 MiB thread stack even in debug builds (measured abort boundary ≈ 120
/// on a 1 MiB stack). Deeper budgets retry on a sized worker stack so the
/// public API never aborts the process.
const STACK_SAFE_MAX_DEPTH: usize = 96;

const DEPTH_EXCEEDED: &str = "expression is nested too deeply";

/// Stack size for a worker that must reach `max_depth` before the guard fires.
///
/// Debug frames are large (~8–10 KiB each on the measured hosts); 16 KiB per
/// depth unit leaves headroom, capped at 64 MiB.
fn stack_size_for(max_depth: usize) -> usize {
    const BYTES_PER_DEPTH: usize = 16 * 1024;
    const MIN_STACK: usize = 8 * 1024 * 1024;
    const MAX_STACK: usize = 64 * 1024 * 1024;
    let need = max_depth.saturating_add(64).saturating_mul(BYTES_PER_DEPTH);
    need.clamp(MIN_STACK, MAX_STACK)
}

// Parser VM opcodes (must match `tools/doris_grammar/parser_gen.py`).
const OP_TOKEN: i32 = 1;
const OP_SET: i32 = 2;
const OP_NOTSET: i32 = 3;
const OP_ANY: i32 = 4;
const OP_EOF: i32 = 5;
const OP_RULE: i32 = 6;
const OP_RULE_PREC: i32 = 7;
const OP_SPLIT: i32 = 8;
const OP_JMP: i32 = 9;
const OP_STAR: i32 = 10;
const OP_PLUS: i32 = 11;
const OP_OPT: i32 = 12;
const OP_BLOCK_END: i32 = 13;
const OP_LABEL_MARK: i32 = 14;
const OP_LABEL_ATTACH: i32 = 15;
const OP_PRED: i32 = 16;
const OP_ALT_END: i32 = 17;
const OP_CHOICE: i32 = 18;
const OP_CHECK_FOLLOW: i32 = 19;

/// Restorable VM state at a choice point.
#[derive(Debug, Clone, Copy)]
struct Snapshot {
    pos: usize,
    children: usize,
    events: usize,
    marks: usize,
}

/// Order alternative indexes for prediction.
///
/// 1. alternatives whose FIRST set contains the lookahead and that are not
///    nullable (grammar order),
/// 2. alternatives whose FIRST set contains the lookahead and that are
///    nullable,
/// 3. every remaining alternative in grammar order.
///
/// When no alternative's FIRST set contains the lookahead the original order is
/// returned unchanged.
fn prefer(alts: &[AltEntry], candidates: &[usize], lookahead: u16) -> Vec<usize> {
    if candidates.len() <= 1 {
        return candidates.to_vec();
    }
    let mut definite = Vec::new();
    let mut optional = Vec::new();
    let mut rest = Vec::new();
    for &index in candidates {
        let alt = &alts[index];
        if set_contains(alt.first_set, lookahead) {
            if alt.nullable {
                optional.push(index);
            } else {
                definite.push(index);
            }
        } else {
            rest.push(index);
        }
    }
    if definite.is_empty() && optional.is_empty() {
        return candidates.to_vec();
    }
    definite.extend(optional);
    definite.extend(rest);
    definite
}

struct Vm {
    toks: Vec<Token>,
    pos: usize,
    ansi_sql_syntax: bool,
    max_depth: usize,
    max_steps: Option<usize>,
    steps: usize,
    depth: usize,
    /// `(node address, child count)` saved by `LABEL_MARK`.
    marks: Vec<(usize, usize)>,
    max_pos: isize,
    expected: BTreeSet<u16>,
    rule_stack: Vec<&'static str>,
    fail_stack: Vec<&'static str>,
}

impl Vm {
    fn new(tokens: Vec<Token>, options: &Options) -> Vm {
        let toks: Vec<Token> = tokens.into_iter().filter(|t| t.channel == 0).collect();
        assert!(
            matches!(toks.last(), Some(token) if token.kind == 0),
            "token stream must end with EOF"
        );
        Vm {
            toks,
            pos: 0,
            ansi_sql_syntax: options.ansi_sql_syntax,
            max_depth: options.max_depth,
            max_steps: options.max_steps,
            steps: 0,
            depth: 0,
            marks: Vec::new(),
            max_pos: -1,
            expected: BTreeSet::new(),
            rule_stack: Vec::new(),
            fail_stack: Vec::new(),
        }
    }

    // -- token access ----------------------------------------------------
    fn peek(&self) -> &Token {
        self.toks
            .get(self.pos)
            .unwrap_or_else(|| self.toks.last().expect("EOF token"))
    }

    fn peek_kind(&self) -> u16 {
        self.peek().kind
    }

    fn token_at(&self, pos: usize) -> Token {
        self.toks
            .get(pos)
            .unwrap_or_else(|| self.toks.last().expect("EOF token"))
            .clone()
    }

    fn token_start(&self, pos: usize) -> usize {
        self.toks
            .get(pos)
            .unwrap_or_else(|| self.toks.last().expect("EOF token"))
            .start
    }

    // -- failure tracking ------------------------------------------------
    fn fail(&mut self, kind: u16) {
        let pos = self.pos as isize;
        if pos > self.max_pos {
            self.max_pos = pos;
            self.expected.clear();
            self.expected.insert(kind);
            self.fail_stack = self.rule_stack.clone();
        } else if pos == self.max_pos {
            self.expected.insert(kind);
        }
    }

    fn syntax_error(&self, message: Option<String>) -> ParseError {
        let token = if self.max_pos >= 0 && (self.max_pos as usize) < self.toks.len() {
            &self.toks[self.max_pos as usize]
        } else {
            self.peek()
        };
        let mut expected: Vec<String> = self
            .expected
            .iter()
            .map(|&kind| tables::token_display(kind))
            .collect();
        expected.sort();
        expected.dedup();
        let message = message.unwrap_or_else(|| {
            if token.text.is_empty() {
                "unexpected end of input".to_string()
            } else {
                format!("unexpected input {}", crate::error::py_repr(&token.text))
            }
        });
        ParseError {
            message,
            line: token.line,
            column: token.column,
            offset: token.start,
            expected,
            rule_stack: self.fail_stack.clone(),
        }
    }

    // -- state handling --------------------------------------------------
    fn save(&self, node: &Node) -> Snapshot {
        Snapshot {
            pos: self.pos,
            children: node.children.len(),
            events: node.events.len(),
            marks: self.marks.len(),
        }
    }

    fn restore(&mut self, node: &mut Node, snapshot: Snapshot) {
        self.pos = snapshot.pos;
        node.children.truncate(snapshot.children);
        node.events.truncate(snapshot.events);
        self.marks.truncate(snapshot.marks);
    }

    fn finish_node(&self, node: &mut Node, start_tok: usize) {
        if start_tok < self.toks.len() {
            // Left-recursive suffix nodes already carry the left operand start.
            node.start = node.start.min(self.toks[start_tok].start);
        }
        if self.pos > start_tok {
            let last = &self.toks[self.pos - 1];
            node.end = last.start + last.text.chars().count();
        } else {
            node.end = node.start;
        }
    }

    // -- public entry ----------------------------------------------------
    fn parse_entry(&mut self, rule: usize, entry_name: &str) -> Result<Node, ParseError> {
        let parsed = self.parse_rule(rule, 0)?;
        let mut node = match parsed {
            Some(node) => node,
            None => return Err(self.syntax_error(None)),
        };
        let kind = self.peek_kind();
        if kind != 0 {
            let token = self.token_at(self.pos);
            self.max_pos = self.pos as isize;
            self.expected.clear();
            return Err(self.syntax_error(Some(format!(
                "extraneous input {:?} after {entry_name}",
                token.text
            ))));
        }
        node.finalize();
        Ok(node)
    }

    // -- rule execution --------------------------------------------------
    fn parse_rule(&mut self, rule: usize, min_prec: i32) -> Result<Option<Node>, ParseError> {
        self.depth += 1;
        self.rule_stack.push(PARSER_RULE_NAMES[rule]);
        if self.depth > self.max_depth {
            self.rule_stack.pop();
            self.depth -= 1;
            return Err(ParseError::new(DEPTH_EXCEEDED));
        }
        let result = self.parse_rule_body(rule, min_prec);
        self.rule_stack.pop();
        self.depth -= 1;
        result
    }

    fn parse_rule_body(&mut self, rule: usize, min_prec: i32) -> Result<Option<Node>, ParseError> {
        let meta = &PARSER_RULES[rule];
        debug_assert_eq!(
            meta.lr,
            PARSER_RULE_KINDS.get(rule).copied().unwrap_or(0) != 0,
            "generated rule kind and rule metadata disagree"
        );
        if !meta.lr {
            let candidates: Vec<usize> = (0..meta.alts.len()).collect();
            let order = prefer(meta.alts, &candidates, self.peek_kind());
            for index in order {
                let alt = &meta.alts[index];
                let start_tok = self.pos;
                let nmarks = self.marks.len();
                let mut node = Node::new(
                    PARSER_RULE_NAMES[rule],
                    alt_label(alt.label),
                    self.token_start(start_tok),
                );
                if self.run(alt.pc, &mut node)?.is_some() {
                    self.finish_node(&mut node, start_tok);
                    return Ok(Some(node));
                }
                self.pos = start_tok;
                self.marks.truncate(nmarks);
            }
            return Ok(None);
        }
        self.parse_left_recursive(rule, min_prec)
    }

    fn parse_left_recursive(
        &mut self,
        rule: usize,
        min_prec: i32,
    ) -> Result<Option<Node>, ParseError> {
        let meta = &PARSER_RULES[rule];
        let mut base: Option<Node> = None;
        let candidates: Vec<usize> = (0..meta.primaries.len()).collect();
        for index in prefer(meta.primaries, &candidates, self.peek_kind()) {
            let alt = &meta.primaries[index];
            let start_tok = self.pos;
            let nmarks = self.marks.len();
            let mut node = Node::new(
                PARSER_RULE_NAMES[rule],
                alt_label(alt.label),
                self.token_start(start_tok),
            );
            if self.run(alt.pc, &mut node)?.is_some() {
                self.finish_node(&mut node, start_tok);
                base = Some(node);
                break;
            }
            self.pos = start_tok;
            self.marks.truncate(nmarks);
        }
        let Some(base) = base else {
            return Ok(None);
        };

        let mut current: Option<Box<Node>> = Some(Box::new(base));
        loop {
            let candidates: Vec<usize> = (0..meta.suffixes.len())
                .filter(|&index| meta.suffixes[index].prec >= min_prec)
                .collect();
            let order = prefer(meta.suffixes, &candidates, self.peek_kind());
            let mut chosen: Option<Box<Node>> = None;
            for index in order {
                let suffix = &meta.suffixes[index];
                let start_tok = self.pos;
                let nmarks = self.marks.len();
                let left = current.take().expect("left recursive operand");
                let start = left.start;
                let mut node = Node::new(PARSER_RULE_NAMES[rule], alt_label(suffix.label), start);
                node.children.push(Child::Node(left));
                if let Some(head) = meta
                    .suffix_head_label
                    .get(index)
                    .copied()
                    .and_then(alt_label)
                {
                    node.events.push((head, 0));
                }
                if self.run(suffix.pc, &mut node)?.is_some() {
                    self.finish_node(&mut node, start_tok);
                    chosen = Some(Box::new(node));
                    break;
                }
                self.pos = start_tok;
                self.marks.truncate(nmarks);
                // Recover the left operand so the next suffix can extend it.
                current = Some(match node.children.remove(0) {
                    Child::Node(left) => left,
                    Child::Token(_) => unreachable!("left recursive head must be a node"),
                });
            }
            match chosen {
                Some(node) => current = Some(node),
                None => break,
            }
        }
        Ok(current.map(|node| *node))
    }

    // -- instruction loop ------------------------------------------------
    fn run(&mut self, pc: i32, node: &mut Node) -> Result<Option<i32>, ParseError> {
        debug_assert!(pc >= 0 && (pc as usize) + 2 < tables::program_len());
        let mut pc = pc;
        loop {
            self.steps += 1;
            if let Some(budget) = self.max_steps {
                if self.steps > budget {
                    return Err(ParseError::new("parser step budget exceeded"));
                }
            }
            let op_pc = pc;
            let op = tables::program_word(pc);
            let a = tables::program_word(pc + 1);
            let b = tables::program_word(pc + 2);
            pc += 3;
            match op {
                OP_TOKEN => {
                    let token = self.token_at(self.pos);
                    if token.kind != a as u16 {
                        self.fail(a as u16);
                        return Ok(None);
                    }
                    node.children.push(Child::Token(token));
                    self.pos += 1;
                }
                OP_SET => {
                    let token = self.token_at(self.pos);
                    if !set_contains(a, token.kind) {
                        for &kind in set_kinds(a) {
                            self.fail(kind);
                        }
                        return Ok(None);
                    }
                    node.children.push(Child::Token(token));
                    self.pos += 1;
                }
                OP_NOTSET => {
                    let token = self.token_at(self.pos);
                    if set_contains(a, token.kind) {
                        self.fail(token.kind);
                        return Ok(None);
                    }
                    node.children.push(Child::Token(token));
                    self.pos += 1;
                }
                OP_ANY => {
                    let token = self.token_at(self.pos);
                    if token.kind == 0 {
                        self.fail(token.kind);
                        return Ok(None);
                    }
                    node.children.push(Child::Token(token));
                    self.pos += 1;
                }
                OP_EOF => {
                    let token = self.token_at(self.pos);
                    if token.kind != 0 {
                        self.fail(0);
                        return Ok(None);
                    }
                    node.children.push(Child::Token(token));
                    self.pos += 1;
                }
                OP_RULE | OP_RULE_PREC => {
                    let min_prec = if op == OP_RULE_PREC { b } else { 0 };
                    match self.parse_rule(a as usize, min_prec)? {
                        Some(child) => node.children.push(Child::Node(Box::new(child))),
                        None => return Ok(None),
                    }
                }
                OP_CHOICE => {
                    let table = PARSER_CHOICE_TABLES.get(a as usize).copied().unwrap_or(&[]);
                    let lookahead = self.peek_kind();
                    let mut tried = vec![false; table.len()];
                    let mut order = Vec::with_capacity(table.len());
                    for want_nullable in [false, true] {
                        for (index, entry) in table.iter().enumerate() {
                            if tried[index] || entry.nullable != want_nullable {
                                continue;
                            }
                            if set_contains(entry.set, lookahead) {
                                order.push(index);
                                tried[index] = true;
                            }
                        }
                    }
                    for (index, is_tried) in tried.iter().enumerate() {
                        if !is_tried {
                            order.push(index);
                        }
                    }
                    for index in order {
                        let snapshot = self.save(node);
                        if let Some(terminator) = self.run(table[index].pc, node)? {
                            return Ok(Some(terminator));
                        }
                        self.restore(node, snapshot);
                    }
                    return Ok(None);
                }
                OP_SPLIT => {
                    let snapshot = self.save(node);
                    if let Some(terminator) = self.run(pc, node)? {
                        return Ok(Some(terminator));
                    }
                    self.restore(node, snapshot);
                    pc = a;
                }
                OP_JMP => {
                    pc = a;
                }
                OP_STAR => {
                    let body = a;
                    let after = b;
                    loop {
                        let snapshot = self.save(node);
                        let before = self.pos;
                        if self.run(body, node)?.is_none() {
                            self.restore(node, snapshot);
                            break;
                        }
                        if self.pos == before {
                            break;
                        }
                    }
                    pc = after;
                }
                OP_PLUS => {
                    let body = a;
                    let after = b;
                    let snapshot = self.save(node);
                    if self.run(body, node)?.is_none() {
                        self.restore(node, snapshot);
                        return Ok(None);
                    }
                    loop {
                        let snapshot = self.save(node);
                        let before = self.pos;
                        if self.run(body, node)?.is_none() {
                            self.restore(node, snapshot);
                            break;
                        }
                        if self.pos == before {
                            break;
                        }
                    }
                    pc = after;
                }
                OP_OPT => {
                    let body = a;
                    let after = b;
                    let snapshot = self.save(node);
                    if self.run(body, node)?.is_none() {
                        self.restore(node, snapshot);
                    }
                    pc = after;
                }
                OP_BLOCK_END | OP_ALT_END => return Ok(Some(op_pc)),
                OP_CHECK_FOLLOW => {
                    // The check is skipped at end of input and for an invalid
                    // set id, exactly like the reference implementation.
                    if self.pos < self.toks.len() - 1
                        && has_set(a)
                        && !set_contains(a, self.toks[self.pos].kind)
                    {
                        return Ok(None);
                    }
                }
                OP_LABEL_MARK => {
                    self.marks
                        .push((node as *mut Node as usize, node.children.len()));
                }
                OP_LABEL_ATTACH => {
                    let Some((address, start)) = self.marks.pop() else {
                        panic!("label attach without mark");
                    };
                    if address != node as *mut Node as usize {
                        panic!("label mark/attach crossed a rule boundary");
                    }
                    let label = if a >= 0 {
                        tables::alt_label(a).unwrap_or("")
                    } else {
                        ""
                    };
                    for index in start..node.children.len() {
                        node.events.push((label, index));
                    }
                }
                OP_PRED => {
                    let name = tables::predicate_name(a);
                    let value = match name {
                        "ansi_sql" => self.ansi_sql_syntax,
                        "not_ansi_sql" => !self.ansi_sql_syntax,
                        _ => false,
                    };
                    if !value {
                        return Ok(None);
                    }
                }
                other => panic!("bad opcode {other}"),
            }
        }
    }
}

/// Parse with an explicit entry rule name.
///
/// Deep recursion is bounded by [`Options::max_depth`]. On the caller's
/// thread the effective budget is capped at [`STACK_SAFE_MAX_DEPTH`] so a
/// pathological input returns [`ParseError`] instead of aborting with a
/// stack overflow. When the caller asked for a higher budget and the capped
/// attempt reports a depth error, the parse is retried on a worker thread
/// sized for the full budget (so legitimate deep SQL still succeeds).
pub(crate) fn parse(
    tokens: Vec<Token>,
    options: &Options,
    entry: &str,
) -> Result<Node, ParseError> {
    if options.max_depth <= STACK_SAFE_MAX_DEPTH {
        return parse_inline(tokens, options, entry);
    }

    let mut capped = options.clone();
    capped.max_depth = STACK_SAFE_MAX_DEPTH;
    match parse_inline(tokens.clone(), &capped, entry) {
        Ok(node) => Ok(node),
        Err(err) if err.message == DEPTH_EXCEEDED => parse_on_worker(tokens, options, entry),
        Err(err) => Err(err),
    }
}

fn parse_inline(tokens: Vec<Token>, options: &Options, entry: &str) -> Result<Node, ParseError> {
    let rule = tables::rule_index(entry)
        .ok_or_else(|| ParseError::new(format!("unknown parser rule {entry:?}")))?;
    Vm::new(tokens, options).parse_entry(rule, entry)
}

fn parse_on_worker(tokens: Vec<Token>, options: &Options, entry: &str) -> Result<Node, ParseError> {
    let entry = entry.to_string();
    let options = options.clone();
    let stack = stack_size_for(options.max_depth);
    thread::Builder::new()
        .name("doris-parse".into())
        .stack_size(stack)
        .spawn(move || parse_inline(tokens, &options, &entry))
        .expect("doris-parser: failed to spawn parse worker")
        .join()
        .unwrap_or_else(|_| Err(ParseError::new("parse worker panicked")))
}
