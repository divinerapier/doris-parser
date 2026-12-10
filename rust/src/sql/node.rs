//! Navigable wrapper over the low-level parse tree, with parent links.
//!
//! [`Node`] owns nothing but a shared reference to an immutable snapshot of one
//! parse subtree: the raw [`crate::Node`] produced by the runtime plus the source
//! text it was parsed from (`Rc`), together with the child-index path from the
//! snapshot root to this node.  Parent links therefore need no `Weak` pointers or
//! interior mutability: [`Node::parent`] simply drops the last path element, and
//! two values are equal when they point at the same snapshot and the same path.
//!
//! All offsets are **code point** offsets, matching the low-level runtime.

use std::fmt;
use std::rc::Rc;

use crate::tree::{Child as RawChild, Node as RawNode};
use crate::Token;

use super::json::Json;

/// One statement's (or expression's) source text plus its code point view.
pub(crate) struct Source {
    chars: Vec<char>,
}

impl Source {
    pub(crate) fn new(text: &str) -> Source {
        Source {
            chars: text.chars().collect(),
        }
    }

    /// The code point slice `[start, end)` of the source.
    fn slice(&self, start: usize, end: usize) -> String {
        let end = end.min(self.chars.len());
        let start = start.min(end);
        self.chars[start..end].iter().collect()
    }

    /// 1-based line of a code point offset (`source.count("\n", 0, start) + 1`).
    fn line_of(&self, offset: usize) -> usize {
        let offset = offset.min(self.chars.len());
        self.chars[..offset]
            .iter()
            .filter(|&&ch| ch == '\n')
            .count()
            + 1
    }

    /// 1-based column of a code point offset.
    fn column_of(&self, offset: usize) -> usize {
        let offset = offset.min(self.chars.len());
        match self.chars[..offset].iter().rposition(|&ch| ch == '\n') {
            Some(index) => offset - index,
            None => offset + 1,
        }
    }
}

/// Immutable snapshot shared by every node of one tree.
pub(crate) struct Root {
    node: RawNode,
    source: Rc<Source>,
}

/// A child of a [`Node`]: either a nested node or a token leaf.
#[derive(Debug, Clone)]
pub enum Child {
    /// A nested parse tree node.
    Node(Node),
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

    /// The symbolic name: rule name for nodes, token name for tokens.
    pub fn name(&self) -> &'static str {
        match self {
            Child::Node(node) => node.kind(),
            Child::Token(token) => token.name,
        }
    }
}

/// A navigable view of one low-level parse tree node (with parent links).
///
/// ```no_run
/// use doris_parser::sql::{parse_one, Options};
///
/// let statement = parse_one("select a from t where a > 1", &Options::default()).unwrap();
/// let clause = statement.node.find("whereClause").expect("where clause");
/// assert_eq!(clause.text(), "where a > 1");
/// assert_eq!(clause.parent().map(|parent| parent.kind()), Some("querySpecification"));
/// ```
#[derive(Clone)]
pub struct Node {
    root: Rc<Root>,
    path: Vec<u32>,
}

impl Node {
    pub(crate) fn new(raw: RawNode, source: Rc<Source>) -> Node {
        Node {
            root: Rc::new(Root { node: raw, source }),
            path: Vec::new(),
        }
    }

    /// The low-level node this wrapper points at.
    fn raw(&self) -> &RawNode {
        let mut node = &self.root.node;
        for &index in &self.path {
            node = match node.children.get(index as usize) {
                Some(RawChild::Node(child)) => child,
                _ => unreachable!("node path is always valid"),
            };
        }
        node
    }

    fn child_node(&self, index: usize) -> Node {
        let mut path = self.path.clone();
        path.push(index as u32);
        Node {
            root: Rc::clone(&self.root),
            path,
        }
    }

    // -- identity --------------------------------------------------------

    /// The parser rule that produced this node (`SqlNode.kind`).
    pub fn kind(&self) -> &'static str {
        self.raw().rule
    }

    /// The alternative label, when the grammar labels the matched alternative.
    pub fn alt(&self) -> Option<&'static str> {
        self.raw().alt
    }

    /// Whether `name` equals this node's rule name or alternative label.
    pub fn is_kind(&self, name: &str) -> bool {
        let raw = self.raw();
        raw.rule == name || raw.alt == Some(name)
    }

    /// The parent node; `None` for the root of the snapshot.
    pub fn parent(&self) -> Option<Node> {
        if self.path.is_empty() {
            return None;
        }
        Some(Node {
            root: Rc::clone(&self.root),
            path: self.path[..self.path.len() - 1].to_vec(),
        })
    }

    /// The number of edges between this node and the snapshot root.
    pub fn depth(&self) -> usize {
        self.path.len()
    }

    // -- children --------------------------------------------------------

    /// The direct children in document order.
    pub fn children(&self) -> Vec<Child> {
        let count = self.raw().children.len();
        (0..count).map(|index| self.child_at(index)).collect()
    }

    /// The direct child at `index` (`panics` out of range).
    fn child_at(&self, index: usize) -> Child {
        match self.raw().children.get(index) {
            Some(RawChild::Node(_)) => Child::Node(self.child_node(index)),
            Some(RawChild::Token(token)) => Child::Token(token.clone()),
            None => panic!("child index {index} out of range"),
        }
    }

    /// The nested nodes among the direct children, in document order.
    pub fn nodes(&self) -> Vec<Node> {
        self.children()
            .into_iter()
            .filter_map(|child| match child {
                Child::Node(node) => Some(node),
                Child::Token(_) => None,
            })
            .collect()
    }

    /// The token leaves among the direct children, in document order.
    pub fn tokens(&self) -> Vec<Token> {
        self.children()
            .into_iter()
            .filter_map(|child| match child {
                Child::Node(_) => None,
                Child::Token(token) => Some(token),
            })
            .collect()
    }

    /// The direct child attached to an element label (`foo=` / `foo+=`).
    pub fn arg(&self, label: &str) -> Option<Child> {
        let indexes = self.raw().labels.get(label)?;
        indexes.first().map(|&index| self.child_at(index))
    }

    /// Every direct child attached to an element label, in source order.
    pub fn args(&self, label: &str) -> Vec<Child> {
        match self.raw().labels.get(label) {
            Some(indexes) => indexes.iter().map(|&index| self.child_at(index)).collect(),
            None => Vec::new(),
        }
    }

    // -- traversal -------------------------------------------------------

    /// Every node matching a rule name or alternative label (self included),
    /// in document order.
    pub fn find_all(&self, name: &str) -> Vec<Node> {
        self.walk()
            .into_iter()
            .filter(|node| node.is_kind(name))
            .collect()
    }

    /// The first node matching a rule name or alternative label (self included).
    pub fn find(&self, name: &str) -> Option<Node> {
        self.walk().into_iter().find(|node| node.is_kind(name))
    }

    /// Pre-order traversal of the subtree, starting with this node.
    pub fn walk(&self) -> Vec<Node> {
        let mut out = Vec::new();
        let mut stack = vec![self.clone()];
        while let Some(node) = stack.pop() {
            stack.extend(node.nodes().into_iter().rev());
            out.push(node);
        }
        out
    }

    /// Alias of [`Node::walk`], mirroring sqlglot's `dfs()` spelling.
    pub fn dfs(&self) -> Vec<Node> {
        self.walk()
    }

    /// The parent chain, bottom up, excluding this node; the root comes last.
    pub fn ancestors(&self) -> Vec<Node> {
        (0..self.path.len())
            .rev()
            .map(|len| Node {
                root: Rc::clone(&self.root),
                path: self.path[..len].to_vec(),
            })
            .collect()
    }

    // -- geometry --------------------------------------------------------

    /// Code point offset of the node's first token.
    pub fn start(&self) -> usize {
        self.raw().start
    }

    /// Exclusive code point offset just past the node's last token.
    pub fn end(&self) -> usize {
        self.raw().end
    }

    /// The exact source slice covered by this node.
    pub fn text(&self) -> String {
        let raw = self.raw();
        self.root.source.slice(raw.start, raw.end)
    }

    /// Alias of [`Node::text`], mirroring sqlglot's `Expression.sql()`.
    pub fn sql(&self) -> String {
        self.text()
    }

    /// 1-based line of the node's first code point.
    pub fn line(&self) -> usize {
        self.root.source.line_of(self.raw().start)
    }

    /// 1-based column of the node's first code point.
    pub fn column(&self) -> usize {
        self.root.source.column_of(self.raw().start)
    }

    // -- serialization ---------------------------------------------------

    /// The documented `to_dict()` shape, as a JSON value.
    ///
    /// ```
    /// use doris_parser::sql::{parse_one, Json, Options};
    ///
    /// let statement = parse_one("select 1", &Options::default()).unwrap();
    /// let payload = statement.node.to_dict();
    /// assert_eq!(payload.get("kind").and_then(Json::as_str), Some("statement"));
    /// ```
    pub fn to_dict(&self) -> Json {
        self.dict()
    }

    /// The `to_dict()` shape rendered as compact JSON.
    pub fn to_json(&self) -> String {
        self.dict().to_json()
    }

    /// The `to_dict()` shape rendered with `indent` spaces per nesting level.
    pub fn to_json_pretty(&self, indent: usize) -> String {
        self.dict().to_json_pretty(indent)
    }

    fn dict(&self) -> Json {
        let count = self.raw().children.len();
        let mut children = Vec::with_capacity(count);
        for index in 0..count {
            match &self.raw().children[index] {
                RawChild::Node(_) => children.push(self.child_node(index).dict()),
                RawChild::Token(token) => children.push(Json::Object(vec![
                    ("kind".to_string(), Json::String("token".to_string())),
                    ("token".to_string(), Json::String(token.name.to_string())),
                    ("text".to_string(), Json::String(token.text.clone())),
                ])),
            }
        }
        Json::Object(vec![
            ("kind".to_string(), Json::String(self.kind().to_string())),
            (
                "alt".to_string(),
                match self.alt() {
                    Some(alt) => Json::String(alt.to_string()),
                    None => Json::Null,
                },
            ),
            ("start".to_string(), Json::Number(self.start() as i128)),
            ("end".to_string(), Json::Number(self.end() as i128)),
            ("text".to_string(), Json::String(self.text())),
            ("children".to_string(), Json::Array(children)),
        ])
    }
}

impl PartialEq for Node {
    fn eq(&self, other: &Node) -> bool {
        Rc::ptr_eq(&self.root, &other.root) && self.path == other.path
    }
}

impl Eq for Node {}

impl fmt::Debug for Node {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.alt() {
            Some(alt) => write!(f, "Node({}:{alt})", self.kind()),
            None => write!(f, "Node({})", self.kind()),
        }
    }
}

impl fmt::Display for Node {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.text())
    }
}
