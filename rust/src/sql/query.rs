//! The query block: "which clause belongs to this query?".
//!
//! A parse tree is flat by nature: `SELECT * FROM (SELECT 1 WHERE a) x WHERE b`
//! holds two `whereClause` nodes as siblings in document order, and the answer
//! to "what is this statement's WHERE?" depends on which of them the *statement*
//! owns. That question is answered here, once, so that [`Statement`] and the
//! rewrite API cannot disagree about it.
//!
//! [`Statement`]: crate::sql::Statement

use crate::sql::node::Node;

/// Clause kinds that a `querySpecification` (or a DML target) owns.
const SPEC_CLAUSE_KINDS: &[&str] = &["whereClause", "aggClause", "havingClause", "qualifyClause"];

/// Clause kinds that a `queryOrganization` owns.
const ORG_CLAUSE_KINDS: &[&str] = &["sortClause", "limitClause"];

/// Nodes that open a new scope: a clause below one belongs to that inner query.
pub(crate) const SCOPE_BARRIERS: &[&str] =
    &["relationPrimary", "cte", "insertTable", "insertValues"];

/// The only rules that may sit between a statement and its *own* query. A query
/// whose path also crosses an expression or a clause is a subquery, so
/// `update t set a = 1 where b in (select ...)` has no own query at all.
const QUERY_PATH: &[&str] = &["statement", "statementBase", "supportedDmlStatement"];

/// Whether `node` is the semantic owner of a `kind` clause.
fn is_clause_owner(node: &Node, kind: &str) -> bool {
    if SPEC_CLAUSE_KINDS.contains(&kind) {
        if node.kind() == "querySpecification" {
            return true;
        }
        // UPDATE / DELETE carry their WHERE directly, with no query above them.
        if node.kind() == "delete" || node.kind() == "update" {
            return true;
        }
        return node.kind() == "supportedDmlStatement"
            && matches!(node.alt(), Some("delete") | Some("update"));
    }
    if ORG_CLAUSE_KINDS.contains(&kind) {
        return node.kind() == "queryOrganization";
    }
    false
}

/// The ancestors of `node` strictly below `root`.
fn ancestors_within(node: &Node, root: &Node) -> Vec<Node> {
    let mut out = Vec::new();
    for ancestor in node.ancestors() {
        if ancestor == *root {
            break;
        }
        out.push(ancestor);
    }
    out
}

/// The clause of `kind` that `scope`'s own query owns.
///
/// The shallowest owner wins, so an outer `WHERE` beats a subquery's; a
/// `sortClause` inside `OVER (...)` has no `queryOrganization` above it inside
/// the window, so it is never reported as the statement's `ORDER BY`.
fn owned_clause(scope: &Node, kind: &str) -> Option<Node> {
    let mut best: Option<(usize, usize, Node)> = None;
    for node in scope.walk() {
        if !is_clause_owner(&node, kind) {
            continue;
        }
        let ancestors = ancestors_within(&node, scope);
        if ancestors
            .iter()
            .any(|ancestor| SCOPE_BARRIERS.contains(&ancestor.kind()))
        {
            continue;
        }
        let Some(clause) = node.nodes().into_iter().find(|child| child.kind() == kind) else {
            continue;
        };
        let rank = (ancestors.len(), clause.start());
        if best
            .as_ref()
            .map_or(true, |current| rank < (current.0, current.1))
        {
            best = Some((rank.0, rank.1, clause));
        }
    }
    best.map(|(_, _, clause)| clause)
}

/// The `query` node the statement itself is, ignoring subqueries and CTEs.
pub(crate) fn own_query(scope: &Node) -> Option<Node> {
    let mut best: Option<(usize, Node)> = None;
    for node in scope.walk() {
        if node.kind() != "query" {
            continue;
        }
        let ancestors = ancestors_within(&node, scope);
        if ancestors
            .iter()
            .any(|ancestor| !QUERY_PATH.contains(&ancestor.kind()))
        {
            continue;
        }
        if best
            .as_ref()
            .map_or(true, |current| ancestors.len() < current.0)
        {
            best = Some((ancestors.len(), node));
        }
    }
    best.map(|(_, node)| node)
}

/// The query block of a statement: its own clauses, and its subqueries.
///
/// [`Statement::query`] is one of these. It answers with the clauses the
/// statement itself owns, so a nested subquery cannot answer for it:
///
/// ```
/// use doris_parser::sql;
/// let statement = sql::parse_one("SELECT * FROM (SELECT * FROM t WHERE i = 1) x WHERE o = 2", &sql::Options::default()).unwrap();
/// assert_eq!(statement.query.where_().as_deref(), Some("WHERE o = 2"));
/// ```
///
/// Drill into a subquery explicitly through [`Query::subqueries`].
///
/// [`Statement::query`]: crate::sql::Statement::query
#[derive(Debug, Clone)]
pub struct Query {
    /// The statement's own `query` node, or the statement root for DML
    /// statements, which carry their clauses without a `query` wrapper.
    pub node: Node,
}

impl Query {
    /// Builds the query view for a statement node.
    pub(crate) fn new(node: &Node) -> Self {
        Query {
            node: own_query(node).unwrap_or_else(|| node.clone()),
        }
    }

    /// The node of the clause this query owns, or `None`.
    pub fn clause(&self, kind: &str) -> Option<Node> {
        owned_clause(&self.node, kind)
    }

    /// The raw text of the clause this query owns, or `None`.
    pub fn clause_text(&self, kind: &str) -> Option<String> {
        self.clause(kind).map(|clause| clause.text())
    }

    /// Whether this query owns a clause of `kind`.
    pub fn has(&self, kind: &str) -> bool {
        self.clause(kind).is_some()
    }

    /// This query's own `WHERE` clause, or `None`.
    pub fn where_(&self) -> Option<String> {
        self.clause_text("whereClause")
    }

    /// This query's own `GROUP BY` clause, or `None`.
    pub fn group_by(&self) -> Option<String> {
        self.clause_text("aggClause")
    }

    /// This query's own `HAVING` clause, or `None`.
    pub fn having(&self) -> Option<String> {
        self.clause_text("havingClause")
    }

    /// This query's own `QUALIFY` clause, or `None`.
    pub fn qualify(&self) -> Option<String> {
        self.clause_text("qualifyClause")
    }

    /// This query's own `ORDER BY` clause, or `None`.
    pub fn order_by(&self) -> Option<String> {
        self.clause_text("sortClause")
    }

    /// This query's own `LIMIT` clause, or `None`.
    pub fn limit(&self) -> Option<String> {
        self.clause_text("limitClause")
    }

    /// Every nested query (FROM subquery, CTE body, `IN (SELECT ...)`), never
    /// this query itself.
    pub fn subqueries(&self) -> Vec<Query> {
        self.node
            .walk()
            .into_iter()
            .filter(|node| node.kind() == "query" && *node != self.node)
            .map(|node| Query { node })
            .collect()
    }

    /// A structural search across the whole subtree, subqueries included.
    pub fn find_all(&self, name: &str) -> Vec<Node> {
        self.node.find_all(name)
    }

    /// The first node matching `name` anywhere in the subtree.
    pub fn find(&self, name: &str) -> Option<Node> {
        self.node.find(name)
    }
}
