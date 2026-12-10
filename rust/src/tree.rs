//! Parse tree model shared by the runtime and its consumers.
//!
//! A [`Node`] mirrors the grammar shape: it records the parser rule it came
//! from, the labelled alternative (when the grammar labels alternatives), its
//! children in source order, and the map from element labels (`foo=`,
//! `foo+=`) to child indexes.  [`Token`] leaves carry the exact source text and
//! code point position.
//!
//! All offsets in this module are **code point** offsets into the source, never
//! byte offsets, so they stay comparable with the Python and Go runtimes.

use std::collections::BTreeMap;
use std::fmt;

/// A lexed token.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Token {
    /// Token kind; `0` is EOF and `1..=N` follow the lexer rule order.
    pub kind: u16,
    /// Symbolic rule name (`"SELECT"`, `"IDENTIFIER"`, `"EOF"`, ...).
    pub name: &'static str,
    /// Exact source text covered by the token (empty for EOF).
    pub text: String,
    /// 1-based line of the token's first code point.
    pub line: u32,
    /// 1-based column of the token's first code point.
    pub column: u32,
    /// `0` default, `1` hidden (whitespace / `--` comments), `2` block comments.
    pub channel: u8,
    /// Code point offset of the token's first character.
    pub start: usize,
}

impl Token {
    /// Exclusive code point offset just past the token's text.
    pub fn end(&self) -> usize {
        self.start + self.text.chars().count()
    }

    /// Whether this is the synthetic EOF token.
    pub fn is_eof(&self) -> bool {
        self.kind == 0
    }
}

impl fmt::Display for Token {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.name)
    }
}

/// A child of a parse tree node: either a nested node or a token leaf.
#[derive(Debug, Clone)]
pub enum Child {
    /// A nested parse tree node.
    Node(Box<Node>),
    /// A token leaf.
    Token(Token),
}

impl Child {
    /// Borrow the child as a node, when it is one.
    pub fn as_node(&self) -> Option<&Node> {
        match self {
            Child::Node(node) => Some(node),
            Child::Token(_) => None,
        }
    }

    /// Borrow the child as a token, when it is one.
    pub fn as_token(&self) -> Option<&Token> {
        match self {
            Child::Node(_) => None,
            Child::Token(token) => Some(token),
        }
    }

    /// The symbolic name used by the canonical s-expression.
    pub fn name(&self) -> &'static str {
        match self {
            Child::Node(node) => node.rule,
            Child::Token(token) => token.name,
        }
    }
}

/// A parse tree node.
///
/// `start`/`end` are code point offsets: `start` is the offset of the first
/// consumed token and `end` the exclusive offset just past the last consumed
/// token. Empty matches collapse to the current token position.
#[derive(Debug, Clone)]
pub struct Node {
    /// Parser rule that produced this node.
    pub rule: &'static str,
    /// Alternative label, when the grammar labels the matched alternative.
    pub alt: Option<&'static str>,
    /// Children in source order.
    pub children: Vec<Child>,
    /// Element label (`foo=` / `foo+=`) to child index map.
    pub labels: BTreeMap<&'static str, Vec<usize>>,
    /// Code point offset of the first consumed token.
    pub start: usize,
    /// Exclusive code point end offset of the last consumed token.
    pub end: usize,
    /// Ordered label events collected by the VM before finalization.
    pub(crate) events: Vec<(&'static str, usize)>,
}

impl Node {
    /// Create an empty node for `rule`, optionally labelled with `alt`.
    pub fn new(rule: &'static str, alt: Option<&'static str>, start: usize) -> Node {
        let alt = alt.filter(|label| !label.is_empty());
        Node {
            rule,
            alt,
            children: Vec::new(),
            labels: BTreeMap::new(),
            start,
            end: start,
            events: Vec::new(),
        }
    }

    /// First child attached to an element label (`foo=`, `foo+=`).
    pub fn child(&self, label: &str) -> Option<&Child> {
        self.labels
            .get(label)
            .and_then(|indexes| indexes.first())
            .and_then(|&index| self.children.get(index))
    }

    /// Every child attached to an element label, in source order.
    pub fn children_of(&self, label: &str) -> Vec<&Child> {
        self.labels
            .get(label)
            .map(|indexes| {
                indexes
                    .iter()
                    .filter_map(|&i| self.children.get(i))
                    .collect()
            })
            .unwrap_or_default()
    }

    /// The nested nodes among this node's direct children.
    pub fn nodes(&self) -> Vec<&Node> {
        self.children.iter().filter_map(Child::as_node).collect()
    }

    /// The token leaves among this node's direct children.
    pub fn tokens(&self) -> Vec<&Token> {
        self.children.iter().filter_map(Child::as_token).collect()
    }

    /// Depth-first, document-order search.
    ///
    /// A node matches when `name` equals its rule name **or** its alternative
    /// label, so both `find_all("valueExpression")` and
    /// `find_all("arithmeticBinary")` work.
    pub fn find_all(&self, name: &str) -> Vec<&Node> {
        let mut found = Vec::new();
        let mut stack = vec![self];
        while let Some(node) = stack.pop() {
            if node.rule == name || node.alt == Some(name) {
                found.push(node);
            }
            stack.extend(node.nodes().into_iter().rev());
        }
        found
    }

    /// Pre-order traversal of the subtree, starting with this node.
    pub fn walk(&self) -> Walk<'_> {
        Walk {
            stack: vec![WalkItem::Node(self)],
        }
    }

    /// The exact source text covered by this node.
    ///
    /// Offsets are code point based, matching [`Node::start`] and
    /// [`Node::end`].
    pub fn text(&self, source: &str) -> String {
        let start = self.start.min(self.end);
        source.chars().skip(start).take(self.end - start).collect()
    }

    /// The canonical s-expression: `(rule:alt child ...)`; token children are
    /// rendered with their symbolic token name.
    pub fn sexpr(&self) -> String {
        let mut out = String::new();
        self.write_sexpr(&mut out, true);
        out
    }

    /// The s-expression with rule names only, omitting alternative labels.
    ///
    /// This matches ANTLR's `toStringTree()` output and is what the official
    /// test harness compares against the reference parser.
    pub fn sexpr_rule_names(&self) -> String {
        let mut out = String::new();
        self.write_sexpr(&mut out, false);
        out
    }

    fn write_sexpr(&self, out: &mut String, with_alt: bool) {
        out.push('(');
        out.push_str(self.rule);
        if with_alt {
            if let Some(alt) = self.alt {
                if !alt.is_empty() {
                    out.push(':');
                    out.push_str(alt);
                }
            }
        }
        for child in &self.children {
            out.push(' ');
            match child {
                Child::Node(node) => node.write_sexpr(out, with_alt),
                Child::Token(token) => out.push_str(token.name),
            }
        }
        out.push(')');
    }

    /// Turn recorded label events into the public label map, recursively.
    pub fn finalize(&mut self) {
        self.labels.clear();
        for &(name, index) in &self.events {
            self.labels.entry(name).or_default().push(index);
        }
        self.events.clear();
        for child in &mut self.children {
            if let Child::Node(node) = child {
                node.finalize();
            }
        }
    }
}

impl fmt::Display for Node {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.sexpr())
    }
}

/// One item yielded by [`Node::walk`].
#[derive(Debug, Clone, Copy)]
pub enum WalkItem<'a> {
    /// A parse tree node (the subtree root or a nested one).
    Node(&'a Node),
    /// A token leaf.
    Token(&'a Token),
}

impl<'a> WalkItem<'a> {
    /// Borrow the item as a node, when it is one.
    pub fn as_node(self) -> Option<&'a Node> {
        match self {
            WalkItem::Node(node) => Some(node),
            WalkItem::Token(_) => None,
        }
    }

    /// Borrow the item as a token, when it is one.
    pub fn as_token(self) -> Option<&'a Token> {
        match self {
            WalkItem::Node(_) => None,
            WalkItem::Token(token) => Some(token),
        }
    }

    /// The symbolic name: rule name for nodes, token name for tokens.
    pub fn name(self) -> &'static str {
        match self {
            WalkItem::Node(node) => node.rule,
            WalkItem::Token(token) => token.name,
        }
    }
}

/// Pre-order iterator over a parse subtree.
pub struct Walk<'a> {
    stack: Vec<WalkItem<'a>>,
}

impl<'a> Iterator for Walk<'a> {
    type Item = WalkItem<'a>;

    fn next(&mut self) -> Option<Self::Item> {
        let item = self.stack.pop()?;
        if let WalkItem::Node(node) = item {
            for child in node.children.iter().rev() {
                self.stack.push(match child {
                    Child::Node(node) => WalkItem::Node(node),
                    Child::Token(token) => WalkItem::Token(token),
                });
            }
        }
        Some(item)
    }
}
