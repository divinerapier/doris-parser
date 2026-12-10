//! Typed views over the generated parse tables.
//!
//! `tables_gen.rs` is produced by `tools/doris_grammar`; this module only
//! declares the item types it refers to and offers small lookup helpers so the
//! rest of the crate does not index raw static slices directly.

use crate::tables_gen::{
    PARSER_ALT_LABELS, PARSER_PREDICATES, PARSER_PROGRAM, PARSER_RULE_NAMES, PARSER_SETS,
    TOKEN_DISPLAY, TOKEN_NAMES,
};

/// DFA for one lexer mode.
///
/// Edges are stored in compressed row form: state `s` owns the edge slots
/// `edge_off[s]..edge_off[s + 1]`, each covering the inclusive code point range
/// `edge_lo[i]..=edge_hi[i]` and pointing at `edge_to[i]`.
pub(crate) struct Automaton {
    /// Per state: accepted token kind, or `0` when the state is not accepting.
    pub accept: &'static [i32],
    /// CSR offsets into the edge arrays; length is `states + 1`.
    pub edge_off: &'static [i32],
    /// Inclusive start of each edge's code point range.
    pub edge_lo: &'static [i32],
    /// Inclusive end of each edge's code point range.
    pub edge_hi: &'static [i32],
    /// Target state of each edge.
    pub edge_to: &'static [i32],
}

impl Automaton {
    /// Follow one code point from `state`, returning the next state or `-1`.
    pub(crate) fn step(&self, state: i32, cp: u32) -> i32 {
        if state < 0 {
            return -1;
        }
        let mut lo = self.edge_off[state as usize];
        let mut hi = self.edge_off[state as usize + 1];
        let cp = cp as i32;
        while lo < hi {
            let mid = (lo + hi) / 2;
            if cp < self.edge_lo[mid as usize] {
                hi = mid;
            } else if cp > self.edge_hi[mid as usize] {
                lo = mid + 1;
            } else {
                return self.edge_to[mid as usize];
            }
        }
        -1
    }
}

/// Lexer command kinds, matching the IR's integer encoding.
pub(crate) mod command {
    pub(crate) const SKIP: i32 = 1;
    pub(crate) const CHANNEL: i32 = 2;
    pub(crate) const TYPE: i32 = 3;
    pub(crate) const MORE: i32 = 4;
}

/// A per-rule lexer command (`skip`, `channel`, `type`, `more`).
pub(crate) struct TokenCommand {
    pub kind: i32,
    pub value: i32,
}

/// A lexer rule handled by a hand-written scanner instead of the DFA.
pub(crate) struct SpecialRule {
    pub name: &'static str,
    pub kind: i32,
    pub matcher: &'static str,
    pub command: TokenCommand,
}

/// One alternative of a parser rule.
pub(crate) struct AltEntry {
    /// Index into the generated alternative label table (`0` means "none").
    pub label: i32,
    /// Entry pc into `PARSER_PROGRAM`.
    pub pc: i32,
    /// Minimum precedence for left-recursive suffix alternatives.
    pub prec: i32,
    /// Index into the generated FIRST set table.
    pub first_set: i32,
    /// Whether the alternative can derive the empty string.
    pub nullable: bool,
}

/// Per-rule parser metadata: plain alternatives or Pratt primary/suffix split.
pub(crate) struct RuleMeta {
    pub lr: bool,
    pub primaries: &'static [AltEntry],
    pub suffixes: &'static [AltEntry],
    /// Alternative label attached to the left operand of each suffix.
    pub suffix_head_label: &'static [i32],
    pub alts: &'static [AltEntry],
}

/// One entry of a FIRST-dispatched choice table.
pub(crate) struct ChoiceEntry {
    pub pc: i32,
    pub set: i32,
    pub nullable: bool,
}

/// The symbolic name of a token kind (`kind - 1` indexes the name table).
pub(crate) fn token_name(kind: u16) -> &'static str {
    if kind == 0 {
        return "EOF";
    }
    TOKEN_NAMES
        .get(kind as usize - 1)
        .copied()
        .unwrap_or("UNRECOGNIZED")
}

/// The display text used for a token kind in error messages.
pub(crate) fn token_display(kind: u16) -> String {
    if kind == 0 {
        return "end of input".to_string();
    }
    match TOKEN_DISPLAY.get(kind as usize - 1) {
        Some(text) => (*text).to_string(),
        None => format!("token({kind})"),
    }
}

/// Resolve a parser rule name to its rule id.
pub(crate) fn rule_index(name: &str) -> Option<usize> {
    PARSER_RULE_NAMES
        .iter()
        .position(|candidate| *candidate == name)
}

/// Read a rule's generated alternative label (`0` and out-of-range mean none).
pub(crate) fn alt_label(label: i32) -> Option<&'static str> {
    if label <= 0 {
        return None;
    }
    PARSER_ALT_LABELS.get(label as usize).copied()
}

/// Whether `set_id` refers to a generated token kind set.
pub(crate) fn has_set(set_id: i32) -> bool {
    set_id >= 0 && (set_id as usize) < PARSER_SETS.len()
}

/// Membership test for a generated token kind set; invalid ids never match.
pub(crate) fn set_contains(set_id: i32, kind: u16) -> bool {
    if set_id < 0 {
        return false;
    }
    match PARSER_SETS.get(set_id as usize) {
        Some(set) => set.contains(&kind),
        None => false,
    }
}

/// Iterate the token kinds of a generated set index.
pub(crate) fn set_kinds(set_id: i32) -> &'static [u16] {
    if set_id < 0 {
        return &[];
    }
    PARSER_SETS.get(set_id as usize).copied().unwrap_or(&[])
}

/// Read the flat program word at `pc`.
pub(crate) fn program_word(pc: i32) -> i32 {
    PARSER_PROGRAM[pc as usize]
}

/// Number of words in the flat program.
pub(crate) fn program_len() -> usize {
    PARSER_PROGRAM.len()
}

/// Name of the predicate with id `id`, or `""` when the id is out of range.
pub(crate) fn predicate_name(id: i32) -> &'static str {
    if id < 0 {
        return "";
    }
    PARSER_PREDICATES.get(id as usize).copied().unwrap_or("")
}
