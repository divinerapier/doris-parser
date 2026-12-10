//! DFA driven lexer for the Doris SQL dialect.
//!
//! The scanner mirrors the Python reference implementation exactly: longest
//! accept over the compiled DFA, accept-time predicates, hand-written special
//! rules (nested block comments), lexer commands (channel/skip/type) and code
//! point based positions.

use crate::tables::{command, token_name, Automaton, SpecialRule, TokenCommand};
use crate::tables_gen::{
    LEXER_RULE_ACCEPT_PRED, LEXER_RULE_COMMANDS, LEXER_SPECIAL, LEXER_VARIANTS,
};
use crate::tree::Token;

/// Token kind of the synthetic end-of-input token.
pub(crate) const EOF_KIND: u16 = 0;
/// Default token channel.
pub(crate) const DEFAULT_CHANNEL: u8 = 0;

/// Code point `cp` folded the way `Character.toUpperCase` would fold it.
///
/// Multi-character uppercase expansions (such as `ß` -> `SS`) leave the code
/// point unchanged, matching the Python reference's single character check.
fn upper_cp(cp: u32) -> u32 {
    if (0x61..=0x7A).contains(&cp) {
        return cp - 32;
    }
    match char::from_u32(cp) {
        Some(ch) => {
            let mut folded = ch.to_uppercase();
            match (folded.next(), folded.next()) {
                (Some(first), None) => first as u32,
                _ => cp,
            }
        }
        None => cp,
    }
}

/// Evaluate a lexer accept-time predicate against the lookahead at `pos`.
///
/// `pos == chars.len()` means end of input, which no predicate rejects.
fn accept_predicate(name: &str, chars: &[char], pos: usize, case_insensitive: bool) -> bool {
    let next = match chars.get(pos) {
        Some(&ch) => {
            let cp = ch as u32;
            if case_insensitive {
                upper_cp(cp)
            } else {
                cp
            }
        }
        None => u32::MAX,
    };
    match name {
        // Mirrors DorisLexer.isValidDecimal(): the character following the
        // token must not continue an identifier (uppercase letters, digits and
        // underscores only -- the original Java predicate is case sensitive on
        // the already folded stream).
        "is_valid_decimal" => {
            !((0x41..=0x5A).contains(&next) || (0x30..=0x39).contains(&next) || next == 0x5F)
        }
        other => panic!("unknown lexer accept predicate {other:?}"),
    }
}

/// Hand-written matcher for one special lexer rule.
fn special_matcher(name: &str, rule: &SpecialRule, chars: &[char], pos: usize) -> usize {
    match name {
        "nested_block_comment" => nested_block_comment(chars, pos),
        other => panic!("unsupported special lexer rule {:?} ({})", other, rule.name),
    }
}

/// Match a `/* ... */` comment starting at `pos` (length in code points, or 0
/// when it cannot be closed).
///
/// This mirrors the ANTLR lexer semantics of
/// `COMMENT_START ( BRACKETED_COMMENT | . )*? '*/'`: the lazy loop exits at the
/// first `*/` that is not consumed by a *complete* nested comment, and a nested
/// comment that cannot be closed degrades to ordinary characters.  `loop[j]` is
/// the end offset of the loop scanning from `j` (-1 when it cannot terminate);
/// computing it right to left keeps the scan linear.
fn nested_block_comment(chars: &[char], pos: usize) -> usize {
    let n = chars.len();
    if !starts_with(chars, pos, '/', '*') {
        return 0;
    }
    if find_close_comment(chars, pos + 2) < 0 {
        return 0; // nothing can close this comment
    }
    let mut table = vec![-1i32; n + 1];
    let mut j = n as isize - 1;
    while j > pos as isize {
        let jj = j as usize;
        if starts_with(chars, jj, '*', '/') {
            table[jj] = (jj + 2) as i32;
        } else if starts_with(chars, jj, '/', '*') {
            let inner = if jj + 2 <= n { table[jj + 2] } else { -1 };
            let mut r = if inner > 0 && (inner as usize) <= n {
                table[inner as usize]
            } else {
                -1
            };
            if r < 0 {
                r = table[jj + 1];
            }
            table[jj] = r;
        } else {
            table[jj] = table[jj + 1];
        }
        j -= 1;
    }
    let end = if pos + 2 <= n { table[pos + 2] } else { -1 };
    if end < 0 {
        0
    } else {
        end as usize - pos
    }
}

/// Index of the first `*/` at or after `from`, or -1.
fn find_close_comment(chars: &[char], from: usize) -> isize {
    let mut j = from;
    while j + 1 < chars.len() {
        if chars[j] == '*' && chars[j + 1] == '/' {
            return j as isize;
        }
        j += 1;
    }
    -1
}

fn starts_with(chars: &[char], pos: usize, first: char, second: char) -> bool {
    chars.get(pos) == Some(&first) && chars.get(pos + 1) == Some(&second)
}

/// Longest accept of the selected DFA starting at `pos`.
fn scan_dfa(chars: &[char], pos: usize, dfa: &Automaton, case_insensitive: bool) -> (u16, usize) {
    let n = chars.len();
    let mut state = 0i32;
    let mut best_kind = 0u16;
    let mut best_len = 0usize;
    let mut p = pos;
    while p < n {
        let mut cp = chars[p] as u32;
        if case_insensitive {
            cp = upper_cp(cp);
        }
        state = dfa.step(state, cp);
        if state < 0 {
            break;
        }
        p += 1;
        let kind = dfa.accept[state as usize];
        if kind != 0 {
            let predicate = LEXER_RULE_ACCEPT_PRED
                .get(kind as usize - 1)
                .copied()
                .unwrap_or("");
            if predicate.is_empty() || accept_predicate(predicate, chars, p, case_insensitive) {
                best_kind = kind as u16;
                best_len = p - pos;
            }
        }
    }
    (best_kind, best_len)
}

/// Best special-rule match at `pos` (`(kind, length)`; `0` kinds mean none).
fn scan_special(chars: &[char], pos: usize) -> (u16, usize) {
    let mut best_kind = 0u16;
    let mut best_len = 0usize;
    for rule in LEXER_SPECIAL {
        let length = special_matcher(rule.matcher, rule, chars, pos);
        if length > 0
            && (length > best_len || (length == best_len && (rule.kind as u16) < best_kind))
        {
            best_kind = rule.kind as u16;
            best_len = length;
        }
    }
    (best_kind, best_len)
}

/// Lexer command for a token kind: specials take precedence, then the per-rule
/// command table.
fn command_for(kind: u16) -> Option<&'static TokenCommand> {
    if let Some(special) = LEXER_SPECIAL.iter().find(|rule| rule.kind as u16 == kind) {
        return Some(&special.command);
    }
    let index = kind as usize;
    if index == 0 {
        return None;
    }
    match LEXER_RULE_COMMANDS.get(index - 1) {
        Some(Some(command)) => Some(command),
        _ => None,
    }
}

/// Tokenize `source`.
///
/// `case_insensitive` enables the keyword case folding the default Doris lexer
/// mode uses; `no_backslash_escapes` selects the alternate string-literal DFA
/// (SQL mode `NO_BACKSLASH_ESCAPES`). Hidden tokens are returned as well; the
/// parser only consumes channel `0`.
pub(crate) fn lex(source: &str, case_insensitive: bool, no_backslash_escapes: bool) -> Vec<Token> {
    let chars: Vec<char> = source.chars().collect();
    let n = chars.len();
    let dfa = if no_backslash_escapes && LEXER_VARIANTS.len() > 1 {
        &LEXER_VARIANTS[1]
    } else {
        &LEXER_VARIANTS[0]
    };

    let mut tokens = Vec::new();
    let mut pos = 0usize;
    let mut line = 1u32;
    let mut column = 1u32;
    while pos < n {
        let (mut kind, mut length) = scan_dfa(&chars, pos, dfa, case_insensitive);
        let (special_kind, special_len) = scan_special(&chars, pos);
        if special_len > length || (special_len == length && special_len > 0 && special_kind < kind)
        {
            kind = special_kind;
            length = special_len;
        }
        if length == 0 {
            panic!("cannot tokenize input at line {line}, column {column}");
        }

        let text: String = chars[pos..pos + length].iter().collect();
        let mut channel = DEFAULT_CHANNEL;
        let mut emit = true;
        if let Some(cmd) = command_for(kind) {
            match cmd.kind {
                command::SKIP => emit = false,
                command::CHANNEL => channel = cmd.value as u8,
                command::TYPE => kind = cmd.value as u16,
                command::MORE => emit = false,
                _ => {}
            }
        }
        if emit {
            tokens.push(Token {
                kind,
                name: token_name(kind),
                text,
                line,
                column,
                channel,
                start: pos,
            });
        }
        // Advance line/column over every code point of the matched text,
        // whether the token was emitted or skipped.
        for ch in chars[pos..pos + length].iter() {
            if *ch == '\n' {
                line += 1;
                column = 1;
            } else {
                column += 1;
            }
        }
        pos += length;
    }

    tokens.push(Token {
        kind: EOF_KIND,
        name: "EOF",
        text: String::new(),
        line,
        column,
        channel: DEFAULT_CHANNEL,
        start: n,
    });
    tokens
}
