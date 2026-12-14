//! Span-splicing SQL rewrites: `LIMIT`, `SELECT` list and `WHERE`.
//!
//! A rewrite never re-prints the statement: it looks the target node up in the
//! parsed tree and replaces only that source range, so case, comments and
//! whitespace everywhere else are preserved.  Exactly one statement is
//! required, and a syntax error is surfaced as [`RewriteError::Parse`].
//!
//! All offsets are **code point** offsets, so edits are applied to a `Vec<char>`
//! view of the source (never to byte indices).
//!
//! ```
//! use doris_parser::sql::{rewrite_limit, rewrite_select, rewrite_where, Options};
//!
//! let opts = Options::default();
//! assert_eq!(
//!     rewrite_limit("select * from t limit 10", 5, None, "set", false, &opts).unwrap(),
//!     "select * from t limit 5"
//! );
//! assert_eq!(
//!     rewrite_select("select * from t", Some(&["a", "b"][..]), None, false, &opts).unwrap(),
//!     "select a, b from t"
//! );
//! assert_eq!(
//!     rewrite_where("select * from t", None, Some(&["k = 1"][..]), false, &opts).unwrap(),
//!     "select * from t where not (k = 1)"
//! );
//! ```

use std::fmt;

use crate::{ParseError, Token};

use super::node::Node;
use super::query::SCOPE_BARRIERS;
use super::text::{chars, slice, unquote};
use super::{lex_tokens, parse, Options, Statement};

/// Raised when a rewrite cannot be applied to the given SQL.
///
/// The [`RewriteError::Parse`] variant surfaces a syntax error unchanged, so
/// callers can tell "bad SQL" apart from "nothing to rewrite".
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RewriteError {
    /// Parsing the input failed.
    Parse(ParseError),
    /// The rewrite does not apply (message identical to the Python reference).
    Invalid(String),
}

impl fmt::Display for RewriteError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            RewriteError::Parse(error) => write!(f, "{error}"),
            RewriteError::Invalid(message) => write!(f, "{message}"),
        }
    }
}

impl std::error::Error for RewriteError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            RewriteError::Parse(error) => Some(error),
            RewriteError::Invalid(_) => None,
        }
    }
}

impl crate::DorisError for RewriteError {}

impl From<ParseError> for RewriteError {
    fn from(error: ParseError) -> RewriteError {
        RewriteError::Parse(error)
    }
}

/// Clauses that follow `WHERE` inside a query, in the order used to insert.
const FOLLOWING_CLAUSES: [&str; 6] = [
    "aggClause",
    "havingClause",
    "qualifyClause",
    "sortClause",
    "limitClause",
    "queryOrganization",
];

// ---------------------------------------------------------------------------
// shared helpers
// ---------------------------------------------------------------------------

/// Clause ordering, used only to break ties when two edits insert at the same
/// offset: a later clause must land to the right of an earlier one.
fn clause_rank(kind: &str) -> u8 {
    match kind {
        "selectClause" => 0,
        "whereClause" => 1,
        "aggClause" => 2,
        "havingClause" => 3,
        "qualifyClause" => 4,
        "sortClause" => 5,
        "limitClause" | "queryOrganization" => 6,
        _ => 7,
    }
}

/// One replacement of `text[start..end]` with `replacement`.
///
/// `rank` only orders two *insertions* at the same offset (`start == end`);
/// edits that replace real text never overlap by construction.
#[derive(Debug, Clone)]
pub(crate) struct Edit {
    pub(crate) start: usize,
    pub(crate) end: usize,
    pub(crate) replacement: String,
    /// When set, the replacement is rebuilt around the span's already-rendered
    /// text instead of using `replacement` verbatim.  An outer `whereClause`
    /// may contain an inner one, and the outer condition has to wrap the inner
    /// clause's rewritten text, not its original text.
    pub(crate) wrap: Option<Box<WrapCondition>>,
    pub(crate) rank: u8,
}

impl Edit {
    /// An edit that replaces `text[start..end]`.
    fn replace(start: usize, end: usize, replacement: String, kind: &str) -> Edit {
        Edit {
            start,
            end,
            replacement,
            wrap: None,
            rank: clause_rank(kind),
        }
    }

    /// An edit that inserts at `offset`.
    fn insert(offset: usize, replacement: String, kind: &str) -> Edit {
        Edit {
            start: offset,
            end: offset,
            replacement,
            wrap: None,
            rank: clause_rank(kind),
        }
    }

    /// The replacement for a span that already has its nested edits applied.
    fn text(&self, rendered: &str) -> String {
        match &self.wrap {
            Some(wrap) if rendered != wrap.original => wrap.rebuild(rendered),
            _ => self.replacement.clone(),
        }
    }
}

/// How to rebuild a `whereClause` replacement once its span is rendered.
#[derive(Debug, Clone)]
pub(crate) struct WrapCondition {
    /// The original text of the clause, used to detect a nested change.
    original: String,
    /// The clause keyword as written ("where", "WHERE", ...).
    keyword: String,
    /// The conditions being added, already joined with `and`.
    extra: String,
}

impl WrapCondition {
    fn rebuild(&self, rendered: &str) -> String {
        // Split on the first run of whitespace, not on a literal space: a
        // clause laid out as "where\n\t\tl_shipdate >= ..." must keep
        // l_shipdate as part of the condition instead of losing it.
        let condition = rendered
            .split_once(char::is_whitespace)
            .map(|(_, rest)| rest.trim())
            .filter(|rest| !rest.is_empty());
        match condition {
            Some(condition) => format!("{} ({}) and ({})", self.keyword, condition, self.extra),
            None => format!("{} and ({})", self.keyword, self.extra),
        }
    }
}

/// Apply edits from the end of the text.
///
/// Sorting is descending by start and then by rank, exactly like the Python and
/// Go references, so edits never shift the offsets of the ones still to apply
/// and two insertions at one offset land in clause order.
pub(crate) fn splice(text: &str, edits: &[Edit]) -> String {
    if edits.is_empty() {
        return text.to_string();
    }
    let mut unique: Vec<Edit> = Vec::with_capacity(edits.len());
    let mut slots: Vec<((usize, usize), usize)> = Vec::new();
    for edit in edits {
        if edit.start == edit.end {
            unique.push(edit.clone());
            continue;
        }
        if let Some((_, at)) = slots
            .iter()
            .find(|(slot, _)| *slot == (edit.start, edit.end))
        {
            if unique[*at].rank <= edit.rank {
                unique[*at] = edit.clone();
            }
            continue;
        }
        slots.push(((edit.start, edit.end), unique.len()));
        unique.push(edit.clone());
    }
    let (roots, children) = nest_edits(&unique);
    let chars = chars(text);
    render_edits(&chars, &roots, &children, 0, chars.len())
}

/// Edits nested under the span `(start, end)` that contains them.
type ChildEdits = Vec<((usize, usize), Vec<Edit>)>;

/// Split `edits` into top-level ones and a range -> children map.  An edit
/// nests under the smallest edit that strictly contains it.
fn nest_edits(edits: &[Edit]) -> (Vec<Edit>, ChildEdits) {
    let mut ordered: Vec<&Edit> = edits.iter().collect();
    ordered.sort_by_key(|edit| (edit.start, std::cmp::Reverse(edit.end), edit.rank));
    let mut roots: Vec<Edit> = Vec::with_capacity(ordered.len());
    let mut children: Vec<((usize, usize), Vec<Edit>)> = Vec::new();
    let mut stack: Vec<&Edit> = Vec::new();
    for edit in ordered {
        if edit.start == edit.end {
            // An insertion never contains anything, so it is not pushed onto the
            // stack. It still belongs to the innermost surrounding replacement:
            // a deep rewrite inserts the inner query's WHERE inside the outer
            // WHERE's span, and applying it at top level would emit it after the
            // outer replacement instead of inside it.
            match stack
                .iter()
                .rev()
                .find(|outer| outer.start < edit.start && edit.start < outer.end)
            {
                None => roots.push(edit.clone()),
                Some(owner) => {
                    let key = (owner.start, owner.end);
                    match children.iter_mut().find(|(slot, _)| *slot == key) {
                        Some((_, list)) => list.push(edit.clone()),
                        None => children.push((key, vec![edit.clone()])),
                    }
                }
            }
            continue;
        }
        while let Some(top) = stack.last() {
            if top.start <= edit.start && edit.end <= top.end {
                break;
            }
            stack.pop();
        }
        if let Some(top) = stack.last() {
            if top.start == edit.start && top.end == edit.end {
                // Duplicate range: dedup already kept the higher-ranked one.
                continue;
            }
            let key = (top.start, top.end);
            match children.iter_mut().find(|(slot, _)| *slot == key) {
                Some((_, list)) => list.push(edit.clone()),
                None => children.push((key, vec![edit.clone()])),
            }
        } else {
            roots.push(edit.clone());
        }
        stack.push(edit);
    }
    (roots, children)
}

/// Render `chars[start..end]` with the given (disjoint or nested) edits.
fn render_edits(
    chars: &[char],
    edits: &[Edit],
    children: &[((usize, usize), Vec<Edit>)],
    start: usize,
    end: usize,
) -> String {
    let mut ordered: Vec<&Edit> = edits.iter().collect();
    ordered.sort_by_key(|edit| (edit.start, edit.rank));
    let mut out = String::new();
    let mut cursor = start;
    for edit in ordered {
        let cut = edit.start.clamp(start, end);
        if cursor < cut {
            out.extend(&chars[cursor..cut]);
        }
        let inner = match children
            .iter()
            .find(|(slot, _)| *slot == (edit.start, edit.end))
        {
            Some((_, list)) => render_edits(
                chars,
                list,
                children,
                edit.start.clamp(start, end),
                edit.end.clamp(start, end),
            ),
            None => chars[edit.start.clamp(start, end)..edit.end.clamp(start, end)]
                .iter()
                .collect(),
        };
        out.push_str(&edit.text(&inner));
        cursor = edit.end.clamp(start, end);
    }
    if cursor < end {
        out.extend(&chars[cursor..end]);
    }
    out
}

/// Parse exactly one statement; zero or several is a [`RewriteError`].
pub(crate) fn single_statement(text: &str, opts: &Options) -> Result<Statement, RewriteError> {
    let statements = parse(text, opts)?;
    if statements.len() != 1 {
        return Err(RewriteError::Invalid(format!(
            "expected exactly one statement, found {}",
            statements.len()
        )));
    }
    Ok(statements.into_iter().next().expect("length checked"))
}

/// Offset just after the last default-channel token of `node`.
fn tail_offset(text: &str, opts: &Options, node: &Node) -> usize {
    let mut tail = node.start();
    for token in lex_tokens(text, opts) {
        if token.kind == 0 || token.channel != 0 {
            continue;
        }
        let end = token.end();
        if node.start() <= token.start && end <= node.end() {
            tail = tail.max(end);
        }
    }
    tail
}

/// Last dotted part of `name`, unquoted and lowercased.
fn normalize_column(name: &str) -> String {
    name.trim()
        .split('.')
        .map(unquote)
        .next_back()
        .unwrap_or_default()
        .to_lowercase()
}

/// How many `query` nodes enclose `node`.
///
/// The statement's own query has depth 1, a subquery 2, and so on; a DML
/// statement itself is depth 0.  This is the nesting level a rewrite means by
/// "the outermost target": a CTE or a derived table sits one level deeper and
/// is left alone unless `deep` is requested.
fn query_depth(node: &Node) -> usize {
    node.ancestors()
        .iter()
        .filter(|ancestor| ancestor.kind() == "query")
        .count()
}

/// Whether a scope barrier sits between `node` and the root, meaning the node
/// belongs to an inner query rather than the statement.
///
/// It is the rule the Query view uses, shared here so "the statement's own
/// LIMIT" means the same thing in both places.
fn crosses_scope_barrier(node: &Node) -> bool {
    node.ancestors()
        .iter()
        .any(|ancestor| SCOPE_BARRIERS.contains(&ancestor.kind()))
}

/// Keep only the shallowest of `found`, by query nesting level.
fn shallowest(found: Vec<Node>) -> Vec<Node> {
    let Some(min_depth) = found.iter().map(query_depth).min() else {
        return found;
    };
    found
        .into_iter()
        .filter(|item| query_depth(item) == min_depth)
        .collect()
}

/// The outermost nodes matching `predicate` (all of them when `deep`).
fn outer_of(node: &Node, predicate: fn(&Node) -> bool, deep: bool) -> Vec<Node> {
    let found: Vec<Node> = node.walk().into_iter().filter(predicate).collect();
    if deep || found.is_empty() {
        return found;
    }
    let shallow = shallowest(found.clone());
    if shallow.is_empty() {
        found
    } else {
        shallow
    }
}

/// Whether `node` is a query or DML statement that owns a `WHERE`.
fn is_where_host(node: &Node) -> bool {
    matches!(node.kind(), "querySpecification" | "delete" | "update")
        || (node.kind() == "supportedDmlStatement"
            && matches!(node.alt(), Some("delete") | Some("update")))
}

/// Python `repr()` of a string, used for the unknown-mode message.
fn python_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            _ if ch == quote => {
                out.push('\\');
                out.push(ch);
            }
            _ => out.push(ch),
        }
    }
    out.push(quote);
    out
}

/// The `int()` text of an integer token, if it parses.
fn integer_at(tokens: &[&Token], index: usize) -> Option<i64> {
    tokens
        .get(index)
        .and_then(|token| token.text.parse::<i64>().ok())
}

/// Render an optional integer like a Python f-string (`None` included).
fn optional_integer(value: Option<i64>) -> String {
    value.map_or_else(|| "None".to_string(), |value| value.to_string())
}

// ---------------------------------------------------------------------------
// LIMIT
// ---------------------------------------------------------------------------

/// Set or shrink the `LIMIT` of a statement.
///
/// `mode="set"` replaces the limit with `limit` (and `offset` when given);
/// `mode="min"` keeps the smaller of the existing and the new limit, preserving
/// an existing offset.  A statement without a limit gets one.  With `deep`, the
/// nested subquery limits are rewritten too.
///
/// ```
/// use doris_parser::sql::{rewrite_limit, Options};
///
/// let opts = Options::default();
/// assert_eq!(
///     rewrite_limit("select * from t", 5, Some(3), "set", false, &opts).unwrap(),
///     "select * from t limit 3, 5"
/// );
/// assert_eq!(
///     rewrite_limit("select * from t limit 2, 10", 5, None, "min", false, &opts).unwrap(),
///     "select * from t limit 2, 5"
/// );
/// ```
pub fn rewrite_limit(
    text: &str,
    limit: i64,
    offset: Option<i64>,
    mode: &str,
    deep: bool,
    opts: &Options,
) -> Result<String, RewriteError> {
    let statement = single_statement(text, opts)?;
    let edits = plan_limit(text, opts, &statement.node, limit, offset, mode, deep)?;
    Ok(splice(text, &edits))
}

/// The edits [`rewrite_limit`] would apply to an already parsed tree.
pub(crate) fn plan_limit(
    text: &str,
    opts: &Options,
    root: &Node,
    limit: i64,
    offset: Option<i64>,
    mode: &str,
    deep: bool,
) -> Result<Vec<Edit>, RewriteError> {
    if mode != "set" && mode != "min" {
        return Err(RewriteError::Invalid(format!(
            "unknown mode {}; expected 'set' or 'min'",
            python_repr(mode)
        )));
    }
    if limit < 0 {
        return Err(RewriteError::Invalid(
            "limit must be a non-negative integer".to_string(),
        ));
    }
    if offset.is_some_and(|value| value < 0) {
        return Err(RewriteError::Invalid(
            "offset must be a non-negative integer".to_string(),
        ));
    }
    // A LIMIT belongs to the statement when no scope barrier sits between it and
    // the root: the same rule the Query view uses. Selecting the shallowest
    // LIMIT instead would reach into a derived table, and selecting the one under
    // a querySpecification would miss DELETE, UPDATE and a parenthesised UNION,
    // appending a second LIMIT to SQL that already had one.
    let chosen: Vec<Node> = root
        .walk()
        .into_iter()
        .filter(|node| node.kind() == "limitClause")
        .filter(|node| deep || !crosses_scope_barrier(node))
        .collect();
    let tokens = lex_tokens(text, opts);
    let mut edits: Vec<Edit> = Vec::new();
    for clause in &chosen {
        let clause_tokens: Vec<&Token> = tokens
            .iter()
            .filter(|token| {
                token.kind != 0
                    && token.channel == 0
                    && clause.start() <= token.start
                    && token.end() <= clause.end()
            })
            .collect();
        let keyword = clause_tokens
            .first()
            .map(|token| token.text.clone())
            .unwrap_or_else(|| "limit".to_string());
        let integers: Vec<&Token> = clause_tokens
            .iter()
            .copied()
            .filter(|token| token.name == "INTEGER_VALUE")
            .collect();
        let upper: Vec<String> = clause_tokens
            .iter()
            .map(|token| token.text.to_uppercase())
            .collect();
        let offset_index = upper.iter().position(|text| text == "OFFSET");
        let has_offset_kw = offset_index.is_some();
        let has_comma = clause_tokens.iter().any(|token| token.text == ",");
        let mut offset_keyword = "offset".to_string();
        let mut existing_count: Option<i64> = None;
        let mut existing_offset: Option<i64> = None;
        if let Some(index) = offset_index {
            offset_keyword = clause_tokens[index].text.clone();
            existing_count = integer_at(&integers, 0);
            existing_offset = integer_at(&integers, 1);
        } else if has_comma {
            existing_offset = integer_at(&integers, 0);
            existing_count = integer_at(&integers, 1);
        } else if !integers.is_empty() {
            existing_count = integer_at(&integers, 0);
        }
        let replacement = if mode == "min" {
            let existing = existing_count.ok_or_else(|| {
                RewriteError::Invalid("the existing LIMIT is not an integer literal".to_string())
            })?;
            let new_count = existing.min(limit);
            if has_offset_kw {
                format!(
                    "{keyword} {new_count} {offset_keyword} {}",
                    optional_integer(existing_offset)
                )
            } else if has_comma {
                format!(
                    "{keyword} {}, {new_count}",
                    optional_integer(existing_offset)
                )
            } else {
                format!("{keyword} {new_count}")
            }
        } else if let Some(value) = offset {
            format!("{keyword} {value}, {limit}")
        } else {
            format!("{keyword} {limit}")
        };
        edits.push(Edit::replace(
            clause.start(),
            clause.end(),
            replacement,
            "limitClause",
        ));
    }
    if chosen.is_empty() {
        let has_query_organization = root
            .walk()
            .iter()
            .any(|node| node.kind() == "queryOrganization");
        if !has_query_organization {
            return Err(RewriteError::Invalid(
                "this statement does not support LIMIT".to_string(),
            ));
        }
        // Append at the end of the statement.  A deep rewrite still appends a
        // single outer LIMIT, since a limit on every nested query would change
        // what each level returns.
        let mut insert_at = tail_offset(text, opts, root);
        // LIMIT goes before INTO OUTFILE, not after it: the grammar puts the
        // outfile clause last, so appending there produces SQL that does not
        // parse.
        let mut before_outfile = false;
        if let Some(outfile) = root
            .walk()
            .into_iter()
            .find(|node| node.kind() == "outFileClause" && node.start() < insert_at)
        {
            insert_at = outfile.start();
            before_outfile = true;
        }
        let body = match offset {
            Some(value) => format!("limit {value}, {limit}"),
            None => format!("limit {limit}"),
        };
        let all = chars(text);
        let mut addition = if insert_at > 0 && insert_at <= all.len() && all[insert_at - 1] == ' ' {
            body
        } else {
            format!(" {body}")
        };
        if before_outfile {
            addition.push(' ');
        }
        edits.push(Edit::insert(insert_at, addition, "limitClause"));
    }
    Ok(edits)
}

// ---------------------------------------------------------------------------
// SELECT list
// ---------------------------------------------------------------------------

/// The list region of one `selectClause` and its direct `namedExpression` items.
fn select_list_region(clause: &Node) -> (Option<Node>, Vec<Node>) {
    match clause
        .walk()
        .into_iter()
        .find(|node| node.kind() == "namedExpressionSeq")
    {
        None => (None, Vec::new()),
        Some(seq) => {
            let items = seq
                .nodes()
                .into_iter()
                .filter(|child| child.kind() == "namedExpression")
                .collect();
            (Some(seq), items)
        }
    }
}

/// Node kinds a `*` may sit under and still be a select-list wildcard. Any
/// other ancestor (`funcExpression`, `functionCallExpression`, arithmetic)
/// means the star is an argument, as in `count(*)` or `sum(a) * 2`.
const WILDCARD_WRAPPERS: [&str; 3] = ["valueExpression", "booleanExpression", "expression"];

/// The wildcard of one select item, or `None` when the item is not a wildcard.
///
/// `count(*)` also contains a `star` node, but it aggregates rows instead of
/// selecting every column, so only a star with nothing but expression wrappers
/// above it counts.
fn star_of(named: &Node) -> Option<Node> {
    for child in named.nodes() {
        if child.kind() != "expression" {
            continue;
        }
        for star in child
            .walk()
            .into_iter()
            .filter(|node| node.alt() == Some("star"))
        {
            let mut parent = star.parent();
            let mut wildcard = true;
            while let Some(current) = parent {
                if &current == named {
                    break;
                }
                if !WILDCARD_WRAPPERS.contains(&current.kind()) {
                    wildcard = false;
                    break;
                }
                parent = current.parent();
            }
            if wildcard {
                return Some(star);
            }
        }
    }
    None
}

/// Outermost column references of one select item, normalized and deduplicated.
fn item_columns(named: &Node) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for node in named.walk() {
        if node.kind() != "primaryExpression" {
            continue;
        }
        if !matches!(node.alt(), Some("columnReference") | Some("dereference")) {
            continue;
        }
        if let Some(parent) = node.parent() {
            if parent.kind() == "primaryExpression"
                && matches!(parent.alt(), Some("columnReference") | Some("dereference"))
            {
                continue;
            }
        }
        let key = normalize_column(&node.text());
        if !key.is_empty() && !out.contains(&key) {
            out.push(key);
        }
    }
    out
}

/// Expand or `except`-annotate one wildcard item.
fn rewrite_star(
    chars: &[char],
    item: &Node,
    star: &Node,
    allow: Option<&[String]>,
    deny: Option<&[String]>,
) -> Result<String, RewriteError> {
    let qualifier = star
        .nodes()
        .into_iter()
        .find(|node| node.kind() == "qualifiedName");
    let prefix = match qualifier {
        Some(qualifier) => format!("{}.", qualifier.text()),
        None => String::new(),
    };
    if let Some(allow) = allow {
        let names: Vec<String> = allow.iter().map(|name| unquote(name)).collect();
        if names.is_empty() {
            return Err(RewriteError::Invalid(
                "the allow list is empty, the wildcard cannot be expanded".to_string(),
            ));
        }
        // A name that already carries a qualifier is used verbatim; only bare
        // names inherit the wildcard's qualifier, so "e.*" + "e.id" stays
        // "e.id" instead of becoming "e.e.id".
        let rendered: Vec<String> = names
            .iter()
            .map(|name| {
                if name.contains('.') {
                    name.clone()
                } else {
                    format!("{prefix}{name}")
                }
            })
            .collect();
        return Ok(rendered.join(", "));
    }
    let deny = deny.expect("exactly one of allow/deny");
    // Inside "except (...)" the qualifier is implied by the wildcard, so it
    // must not be repeated ("e.* except (e.salary)" is not valid Doris).
    let denied: Vec<String> = deny
        .iter()
        .map(|name| unquote(name))
        .map(|name| match name.strip_prefix(&prefix) {
            Some(rest) if !prefix.is_empty() => rest.to_string(),
            _ => name,
        })
        .collect();
    if denied.is_empty() {
        return Ok(item.text());
    }
    let existing = star
        .nodes()
        .into_iter()
        .find(|node| node.kind() == "exceptOrReplace" && node.alt() == Some("except"));
    let Some(existing) = existing else {
        return Ok(format!("{} except ({})", item.text(), denied.join(", ")));
    };
    let current = existing
        .walk()
        .into_iter()
        .find(|node| node.kind() == "namedExpressionSeq")
        .map(|seq| seq.text())
        .unwrap_or_default();
    let replacement = format!("except ({current}, {})", denied.join(", "));
    Ok(format!(
        "{}{}{}",
        slice(chars, item.start(), existing.start()),
        replacement,
        slice(chars, existing.end(), item.end())
    ))
}

/// Filter the select list by column permissions.
///
/// `allow` keeps only items whose columns are all allowed (an intersection);
/// `deny` removes items touching a denied column (a difference).  A wildcard is
/// expanded to the allow list, or becomes `* except (denied...)`.  With `deep`,
/// the nested subquery select lists are rewritten too.
///
/// ```
/// use doris_parser::sql::{rewrite_select, Options};
///
/// let opts = Options::default();
/// assert_eq!(
///     rewrite_select("select * from t", Some(&["a", "b"][..]), None, false, &opts).unwrap(),
///     "select a, b from t"
/// );
/// assert_eq!(
///     rewrite_select("select * from t", None, Some(&["a"][..]), false, &opts).unwrap(),
///     "select * except (a) from t"
/// );
/// ```
pub fn rewrite_select(
    text: &str,
    allow: Option<&[&str]>,
    deny: Option<&[&str]>,
    deep: bool,
    opts: &Options,
) -> Result<String, RewriteError> {
    let statement = single_statement(text, opts)?;
    let edits = plan_select(text, &statement.node, allow, deny, deep)?;
    Ok(splice(text, &edits))
}

/// Add a trailing space when the text after `end` would otherwise glue on.
///
/// `select *from t` has no space before `from`, so replacing the list with `a`
/// would produce `select afrom t`.
fn keep_apart(rendered: String, chars: &[char], end: usize) -> String {
    let Some(last) = rendered.chars().last() else {
        return rendered;
    };
    if last.is_whitespace() {
        return rendered;
    }
    let Some(next) = chars.get(end).copied() else {
        return rendered;
    };
    if next.is_whitespace() || matches!(next, ')' | ',' | ';') {
        return rendered;
    }
    rendered + " "
}

/// The edits [`rewrite_select`] would apply to an already parsed tree.
pub(crate) fn plan_select(
    text: &str,
    root: &Node,
    allow: Option<&[&str]>,
    deny: Option<&[&str]>,
    deep: bool,
) -> Result<Vec<Edit>, RewriteError> {
    if allow.is_none() == deny.is_none() {
        return Err(RewriteError::Invalid(
            "pass exactly one of allow= or deny=".to_string(),
        ));
    }
    let allow_norm: Option<Vec<String>> =
        allow.map(|names| names.iter().copied().map(unquote).collect());
    let deny_norm: Option<Vec<String>> =
        deny.map(|names| names.iter().copied().map(unquote).collect());
    let allow_set: Option<Vec<String>> = allow_norm.as_ref().map(|names| {
        names
            .iter()
            .map(|name| normalize_column(name))
            .collect::<Vec<String>>()
    });
    let deny_set: Option<Vec<String>> = deny_norm.as_ref().map(|names| {
        names
            .iter()
            .map(|name| normalize_column(name))
            .collect::<Vec<String>>()
    });
    let mut clauses: Vec<Node> = root
        .walk()
        .into_iter()
        .filter(|node| node.kind() == "selectClause")
        .collect();
    if clauses.is_empty() {
        return Err(RewriteError::Invalid(
            "the statement has no select list".to_string(),
        ));
    }
    if !deep {
        clauses = shallowest(clauses);
    }
    let chars = chars(text);
    let mut edits: Vec<Edit> = Vec::new();
    for clause in &clauses {
        let (seq, items) = select_list_region(clause);
        let Some(seq) = seq else { continue };
        if items.is_empty() {
            continue;
        }
        let mut rendered: Vec<String> = Vec::new();
        for item in &items {
            if let Some(star) = star_of(item) {
                rendered.push(rewrite_star(
                    &chars,
                    item,
                    &star,
                    allow_norm.as_deref(),
                    deny_norm.as_deref(),
                )?);
                continue;
            }
            let columns = item_columns(item);
            let alias = item
                .nodes()
                .into_iter()
                .find(|child| child.kind() == "identifierOrText")
                .map(|child| normalize_column(&child.text()));
            if let Some(allow_set) = &allow_set {
                // readable when the alias is allowed or every referenced column is
                let by_alias = alias
                    .as_ref()
                    .is_some_and(|alias| allow_set.contains(alias));
                let by_columns = columns.iter().all(|column| allow_set.contains(column));
                if !by_alias && !by_columns {
                    continue;
                }
                rendered.push(item.text());
            } else {
                let deny_set = deny_set.as_ref().expect("exactly one of allow/deny");
                let denied = alias.as_ref().is_some_and(|alias| deny_set.contains(alias))
                    || columns.iter().any(|column| deny_set.contains(column));
                if denied {
                    continue;
                }
                rendered.push(item.text());
            }
        }
        if rendered.is_empty() {
            return Err(RewriteError::Invalid(
                "all select items would be removed".to_string(),
            ));
        }
        edits.push(Edit::replace(
            seq.start(),
            seq.end(),
            keep_apart(rendered.join(", "), &chars, seq.end()),
            "selectClause",
        ));
    }
    if edits.is_empty() {
        return Err(RewriteError::Invalid(
            "no select list to rewrite".to_string(),
        ));
    }
    Ok(edits)
}

// ---------------------------------------------------------------------------
// WHERE
// ---------------------------------------------------------------------------

/// And a row-permission predicate into every target `WHERE`.
///
/// `allow` conditions are OR-ed together (the rows the user may see), `deny`
/// conditions are AND-ed as negations (the rows the user may not see); both are
/// combined with the existing condition.  Targets without a `WHERE` get one,
/// inserted before the following clause.  With `deep`, every nested query is a
/// target too.
///
/// ```
/// use doris_parser::sql::{rewrite_where, Options};
///
/// let opts = Options::default();
/// assert_eq!(
///     rewrite_where("select * from t where k = 1", None, Some(&["k = 2"][..]), false, &opts)
///         .unwrap(),
///     "select * from t where (k = 1) and (not (k = 2))"
/// );
/// assert_eq!(
///     rewrite_where("select a from t group by a", Some(&["k > 0"][..]), None, false, &opts)
///         .unwrap(),
///     "select a from t where (k > 0) group by a"
/// );
/// ```
pub fn rewrite_where(
    text: &str,
    allow: Option<&[&str]>,
    deny: Option<&[&str]>,
    deep: bool,
    opts: &Options,
) -> Result<String, RewriteError> {
    let statement = single_statement(text, opts)?;
    let edits = plan_where(text, opts, &statement.node, allow, deny, deep)?;
    Ok(splice(text, &edits))
}

/// The edits [`rewrite_where`] would apply to an already parsed tree.
pub(crate) fn plan_where(
    text: &str,
    opts: &Options,
    root: &Node,
    allow: Option<&[&str]>,
    deny: Option<&[&str]>,
    deep: bool,
) -> Result<Vec<Edit>, RewriteError> {
    if allow.is_none() && deny.is_none() {
        return Err(RewriteError::Invalid("pass allow= or deny=".to_string()));
    }
    let allow_list: Vec<String> = allow
        .unwrap_or(&[])
        .iter()
        .filter(|condition| !condition.trim().is_empty())
        .map(|condition| (*condition).to_string())
        .collect();
    let deny_list: Vec<String> = deny
        .unwrap_or(&[])
        .iter()
        .filter(|condition| !condition.trim().is_empty())
        .map(|condition| (*condition).to_string())
        .collect();
    if allow_list.is_empty() && deny_list.is_empty() {
        return Err(RewriteError::Invalid(
            "the condition list is empty".to_string(),
        ));
    }
    let mut parts: Vec<String> = Vec::new();
    if !allow_list.is_empty() {
        parts.push(format!("({})", allow_list.join(") or (")));
    }
    if !deny_list.is_empty() {
        parts.push(
            deny_list
                .iter()
                .map(|condition| format!("not ({condition})"))
                .collect::<Vec<String>>()
                .join(" and "),
        );
    }
    let extra = parts.join(" and ");
    let hosts = outer_of(root, is_where_host, deep);
    if hosts.is_empty() {
        return Err(RewriteError::Invalid(
            "the statement has no query or DML target for WHERE".to_string(),
        ));
    }
    let chars = chars(text);
    let mut edits: Vec<Edit> = Vec::new();
    for host in &hosts {
        let where_node = host
            .nodes()
            .into_iter()
            .find(|child| child.kind() == "whereClause");
        if let Some(where_node) = where_node {
            let where_text = where_node.text();
            let keyword = where_text
                .split_whitespace()
                .next()
                .unwrap_or_default()
                .to_string();
            let expression = where_node
                .nodes()
                .into_iter()
                .find(|child| child.kind() == "booleanExpression");
            let old = match expression {
                Some(expression) => expression.text(),
                None => where_text
                    .chars()
                    .skip(keyword.chars().count())
                    .collect::<String>()
                    .trim()
                    .to_string(),
            };
            let replacement = format!("{keyword} ({old}) and ({extra})");
            let mut edit = Edit::replace(
                where_node.start(),
                where_node.end(),
                replacement,
                "whereClause",
            );
            if deep {
                // Rebuild around the span's already-rendered text so a nested
                // WHERE contributes its rewritten condition instead of being
                // overwritten by the outer clause's original text.
                edit.wrap = Some(Box::new(WrapCondition {
                    original: where_text.clone(),
                    keyword: keyword.clone(),
                    extra: extra.clone(),
                }));
            }
            edits.push(edit);
        } else {
            let mut insert_at = tail_offset(text, opts, host);
            let mut before_clause = false;
            let following = host
                .nodes()
                .into_iter()
                .filter(|child| {
                    FOLLOWING_CLAUSES.contains(&child.kind()) && child.start() < child.end()
                })
                .map(|child| child.start())
                .min();
            if let Some(start) = following {
                insert_at = start;
                before_clause = true;
            }
            let lead = if insert_at > 0 && chars.get(insert_at - 1) == Some(&' ') {
                ""
            } else {
                " "
            };
            let trail = if before_clause { " " } else { "" };
            edits.push(Edit::insert(
                insert_at,
                format!("{lead}where {extra}{trail}"),
                "whereClause",
            ));
        }
    }
    Ok(edits)
}
