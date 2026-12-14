# doris-parser

Apache Doris SQL parser libraries for **Python**, **Go** and **Rust**, generated
from the Doris Nereids ANTLR grammar.

* **One grammar, three identical parsers.** `grammar/DorisLexer.g4` and
  `grammar/DorisParser.g4` are the source of truth. A small compiler
  (`tools/doris_grammar`) turns them into parse tables that all three runtimes
  execute, so the libraries agree on every input.
* **Zero runtime dependencies.** No ANTLR runtime, no JVM, no C toolchain — a
  DFA lexer and a backtracking/Pratt virtual machine are implemented natively in
  each language.
* **Validated against the reference parser.** On 67,732 unique statements taken
  from the Apache Doris regression suite, this implementation agrees with the
  ANTLR generated parser on **100%** of statements — there is not a single case
  where one accepts and the other rejects.

## Validation

| check | result |
| --- | --- |
| Doris regression-suite statements | 67,732 unique statements extracted from `regression-test/suites` |
| parser parity vs. ANTLR reference | **100.00%** (66,403 accepted by both, 1,329 rejected by both, 0 disagreements) |
| throughput | Python ≈0.56 ms, Go ≈0.033 ms, Rust ≈0.039 ms per statement (single core, lexing included) |
| parse **tree** parity vs. ANTLR `toStringTree` | **100.00%** on 4,864 statements (identical rule/token structure, so precedences and alternative selection match) |
| **token stream** parity vs. the ANTLR lexer | **100%** on 400 statements, in both string-literal modes (default and `no_backslash_escapes`) |
| statements rejected by both | 1,329 legacy/test-framework-only statements, see [docs/coverage.md](docs/coverage.md) |
| **official acceptance corpus (Tier 1)** | 2,252 SQL statements from the Doris FE parser unit tests: **2,252/2,252** pass in Python, Go and Rust (0 three-way inconsistency) |
| **official acceptance corpus (Tier 2)** | 67,732 regression-suite statements: **67,732/67,732** pass in all three runtimes, trees identical to ANTLR (FNV-1a digests) |
| checked-in conformance fixtures | 2,007 statements, each tree-verified against ANTLR, byte-identical s-expressions across Python/Go/Rust |

The comparison harness lives in `tools/oracle` (a small Java program using the
ANTLR jars) and `tools/parity.py`.

### Performance

Measured on the 2,007-statement fixture corpus with default options (Apple
M4 Max; the numbers move with hardware, the *ratio* is what matters):

| runtime | per statement | statements / second |
| --- | ---: | ---: |
| Python 3.13 (reference) | 0.56 ms | ~1,800 |
| Go 1.26 | 0.033 ms | ~30,000 |
| Rust 1.99 (release) | 0.039 ms | ~25,700 |

The three runtimes share the same tables and the same algorithm, so the
difference is purely native code generation, not parsing strategy.

## Install

```bash
# Python — PyPI tag python/v0.1.0 (or local path)
pip install doris-parser
# pip install ./python

# Go — module tag go/v0.1.0
go get github.com/divinerapier/doris-parser/go@v0.1.0

# Rust — crates.io tag rust/v0.1.0 (or path)
cargo add doris-parser
# cargo add doris-parser --path ./rust
```

Package versions are owned by the root [`VERSION`](VERSION) file
(`make check-version` / `make sync-version`). Prefixed tags `go/v*`,
`python/v*`, and `rust/v*` must match `VERSION`. Before tagging, run the
local release gate `make release-check` (version check + Tier 1 + Tier 2).
Pushing `python/v*` / `rust/v*` runs [`.github/workflows/publish.yml`](.github/workflows/publish.yml)
(OIDC Trusted Publishing). Full checklist: [docs/release.md](docs/release.md).

## Quick start

### Python

```python
import doris_parser

tree = doris_parser.parse("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a")
print(tree.rule)  # multiStatements
print(tree.sexpr()[:80])
print([
    n.text("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a")
    for n in tree.find_all("querySpecification")
])

doris_parser.parse_statement("select 1")  # one statement
doris_parser.parse_expression("a + 1 * f(b)")  # a bare expression
doris_parser.parse("select 1", "query")  # any rule from DorisParser.g4
doris_parser.tokenize("select 1 -- comment")  # lexer only
```

### Go

```go
import dorisparser "github.com/divinerapier/doris-parser/go"

tree, err := dorisparser.Parse("SELECT a FROM t WHERE b > 1")
if err != nil {
    log.Fatal(err)
}
fmt.Println(tree.Sexpr())
for _, n := range tree.FindAll("querySpecification") {
    fmt.Println(n.Text(sql))
}

// options
tree, err = dorisparser.ParseWith(sql, dorisparser.Options{
    Entry:       "statement",
    ANSISQLSyntax: true,
})
```

### Rust

```rust
use doris_parser::{parse, Options};

let tree = parse("SELECT a FROM t WHERE b > 1")?;
println!("{}", tree.sexpr());
for n in tree.find_all("querySpecification") {
    println!("{}", n.text(sql));
}

// options
let tree = doris_parser::parse_with(sql, &Options {
    entry: "statement",
    ansi_sql_syntax: true,
    ..Default::default()
})?;
```

## Two API layers

The libraries expose two clearly separated layers:

| layer | Python | Go | Rust | for |
| --- | --- | --- | --- | --- |
| **low-level** | `doris_parser` / `doris_parser.raw` | `dorisparser` (root package) | `doris_parser` (crate root) | any `DorisParser.g4` rule, raw tree, element labels, lexer, parse tables |
| **high-level** | `doris_parser.sql` | `.../go/sql` | `doris_parser::sql` | statements, read/write tables, CTEs/columns, clauses, splitting, hint CRUD, SQL rewriting, formatting — sqlglot style |

The high-level layer is built exclusively on the low-level one, so the raw
behaviour never changes.  Contract: [docs/high-level-api.md](docs/high-level-api.md).

The Python high-level layer is a package (`doris_parser/sql/`) split by concern
(options, nodes, statement, expression, entry, split, hints, rewrite, format);
its façade docstring is the API index.  Every library error derives from
`DorisError`.  Design rationale and contribution rules:
[docs/api-review.md](docs/api-review.md).

```python
from doris_parser import sql  # high-level

stmt = sql.parse_one("select a.k from db.t a where a.v > 1 limit 10")
stmt.category  # 'SELECT'
[(t.database, t.name, t.alias) for t in stmt.tables]  # [('db', 't', 'a')]
stmt.columns[0].name, stmt.limit  # ('a.k', 'limit 10')
sql.format_sql("select a,b from t where x=1")  # 'select a, b\nfrom t\nwhere x = 1'

sql.split_sql(
    "select 1; insert into t values (2);"
)  # ['select 1', 'insert into t values (2)']
stmt.input_tables, stmt.output_tables  # read vs write targets

src = "select a, b, secret from t where region = 'x'"  # used by the calls below

hinted = "select /*+ SET_VAR(query_timeout=100) */ 1"
sql.hints(hinted)  # [Hint(name='SET_VAR', args='query_timeout=100', ...)]
sql.hint_value(hinted, "query_timeout")  # '100'
sql.set_hint_value(
    hinted, "query_timeout", "200"
)  # select /*+ SET_VAR(query_timeout=200) */ 1
sql.remove_hint(hinted, "query_timeout")  # 'select 1'
sql.clear_hints(hinted)  # 'select 1'

stmt.query.where  # this statement's OWN WHERE, not a subquery's
stmt.query.subqueries()  # ... and the nested queries it holds

sql.rewrite_limit(src, 100)  # set/replace LIMIT
sql.rewrite_limit(src, 100, mode="min")  # keep the smaller limit
sql.rewrite_select(src, allow=["a", "b"])  # column permissions (expands *)
sql.rewrite_select("select * from t", deny=["secret"])  # * -> * except (secret)
sql.rewrite_where(src, deny=["country = 'x'"])  # row permissions

# All three above parse their input; the builder parses once for all of them:
sql.rewrite(src).select().allow("a", "b").where().deny("country = 'x'").limit(
    100
).set().sql()
# -> select a, b from t where (region = 'x') and (not (country = 'x')) limit 100

from doris_parser import raw  # low-level, unchanged

raw.parse("1 + 2", "expressionWithEof")
raw.tokenize("select 1")
```

```go
import "github.com/divinerapier/doris-parser/go/sql"   // high-level
stmt, err := sql.ParseOne("select a.k from db.t a limit 10", nil)
stmt.Category                                          // "SELECT"
_ = sql.FormatSQL("select 1", 2)

import dorisparser "github.com/divinerapier/doris-parser/go"  // low-level
tree, _ := dorisparser.ParseWith("select 1", dorisparser.Options{Entry: "query"})
```

```rust
use doris_parser::sql;                                  // high-level
let stmt = sql::parse_one("select a.k from db.t a limit 10", &sql::Options::default())?;
println!("{} {}", stmt.category, stmt.tables[0].name.as_deref().unwrap_or("-"));
let pretty = sql::format_sql("select 1", 2);

use doris_parser as raw;                                // low-level
let tree = raw::parse_rule("1 + 2", "expressionWithEof")?;
```

## Tree model

Every parser rule becomes a `Node`; tokens are leaves. Nodes carry:

| field | meaning |
| --- | --- |
| `rule` | parser rule name (`querySpecification`, `columnDef`, …) |
| `alt` | alternative label when the grammar has one (`arithmeticBinary`, `createTable`, …) |
| `children` | nodes and tokens in source order |
| `labels` | element labels (`colName=`, `arguments+=`) → indexes into `children` |
| `start` / `end` | code point span in the source |

Helper API (same names in all three languages): `child(label)`,
`children_of(label)`, `find_all(name)` (matches rule names *and* alternative
labels), `text(source)`, `sexpr()`, `walk()`.

`sexpr()` is the canonical, language independent rendering used by the
conformance tests:

```
(multiStatements (statement:statementBaseAlias (statementBase:statementDefault
  (query (queryTerm:queryTermDefault (queryPrimary:queryPrimaryDefault
  (querySpecification:regularQuerySpecification (selectClause SELECT ...))))))) EOF)
```

## How it works

```
grammar/DorisLexer.g4 ─┐
grammar/DorisParser.g4 ─┴─► tools/doris_grammar
                             ├── .g4 parser (ANTLR notation)
                             ├── lexer compiler: NFA → DFA (code point ranges,
                             │   case folding, predicates, channels, modes)
                             ├── parser compiler: EBNF → bytecode, direct left
                             │   recursion → Pratt precedences
                             ├── FIRST/FOLLOW analysis (alternative prediction)
                             └── emitters ─► Python / Go / Rust tables + JSON IR
```

Design notes:

* **Lexer** — one deterministic automaton per input mode; keywords are matched
  case-insensitively the same way Doris does (`CaseInsensitiveStream`); the
  `isValidDecimal()` accept predicate and the nested `/* /* */ */` comment rule
  are reproduced exactly.
* **Parser** — a backtracking VM over a flat `[op, a, b]` program. Choices are
  dispatched by FIRST sets (like ANTLR's adaptive prediction), and each
  alternative is validated against the FOLLOW set of its position, so an
  alternative that cannot lead anywhere is abandoned immediately — this is what
  makes `numbers("number"="10")` parse as a table valued function rather than a
  table reference.
* **Left recursion** — `valueExpression`, `booleanExpression`,
  `primaryExpression` and `queryTerm` are rewritten into Pratt parsers whose
  operator precedences come from the grammar's alternative order, matching
  ANTLR's own left-recursion transformation.

## Regenerating the tables

The generated tables are checked in, so using the libraries needs nothing but a
compiler for the target language. To rebuild them after changing the grammar
(needs Python 3 only):

```bash
make generate                 # all targets
python3 tools/generate.py --langs py,go,rust,json
```

## Official test corpus

The acceptance criterion for this project is the **Apache Doris official test
corpus**, not hand-written expectations:

* **Tier 1** — 2,252 SQL statements extracted from the Doris FE parser unit
  tests (`fe/fe-core/src/test/java/org/apache/doris/nereids/**`), checked in
  under `testdata/official/` with the reference verdicts and trees.
* **Tier 2** — the full `regression-test/suites` corpus (67,732 statements),
  generated from a Doris checkout; trees are compared through FNV-1a digests.

A case passes when the runtime matches the reference parser (ANTLR, built from
the same `.g4`) on accept/reject and on the parse tree, and when all three
runtimes agree with each other.  See [docs/official-corpus.md](docs/official-corpus.md).

```bash
make test-api                          # high-level API conformance, three languages
make test-official                     # Tier 1 in all three languages (offline)
DORIS_ROOT=../doris make official-baseline   # regenerate baselines (needs java)
python3 tools/official_runner.py --source fe # cross-language report
DORIS_ROOT=../doris make release-check # Tier 1 + Tier 2 — required before tagging
```

## Development

```bash
make test              # python + go + rust test suites
make test-py           # 2199 + 9 tests (conformance corpus and regressions included)
make examples          # runs examples/ and diffs the three languages
make fixtures DORIS_ROOT=../doris     # regenerate testdata/ (tree-verified against ANTLR)
make parity DORIS_ROOT=../doris       # acceptance matrix vs. the ANTLR reference (needs java)
python3 tools/tree_parity.py --doris-root ../doris --limit 2000   # tree structure comparison
python3 tools/lexer_parity.py --doris-root ../doris --limit 500   # token stream comparison
python3 tools/coverage.py --doris-root ../doris --limit 20000     # regenerate docs/coverage.md
```

`tools/oracle/run.sh` builds a Java parser from the same grammar with the ANTLR
tool and is used as the reference implementation.  `tools/parity.py` reports the
acceptance matrix and `tools/tree_parity.py` compares the actual parse trees
over the Doris regression suite.

## Repository layout

```
grammar/                 vendored Doris Nereids ANTLR grammar (+ NOTICE)
tools/doris_grammar/     the grammar compiler and IR/table emitters
tools/oracle/            ANTLR reference parser (development tool)
tools/gen_fixtures.py    regenerate testdata/ fixtures
python/doris_parser/     Python library (reference implementation)
go/                      Go module (package dorisparser)
rust/                    Rust crate (doris-parser)
examples/                runnable tours of both API layers, in all three languages
testdata/                shared conformance corpus + expected s-expressions
docs/ir-format.md        parse table and VM specification
```

## Status and limitations

* The grammar tracks the **Nereids** SQL dialect of Apache Doris. The legacy
  FE parser (a hand written JFlex/Java parser) is not covered.
* Semantic predicates are supported through an explicit registry
  (`ansiSQLSyntax` in the parser, `isNoBackslashEscapes` /
  `isValidDecimal()` in the lexer). A grammar using a different predicate fails
  the build with a clear error instead of silently mis-parsing.
* Lexer rules that are not regular (currently only the nested block comment)
  are implemented as hand-written scanners; the build refuses unknown ones.
* The libraries produce **parse trees**; semantic analysis (name resolution,
  types, AST normalisation) is out of scope.
* Statements outside the Nereids grammar (legacy FE commands and the Doris test
  framework's `verbose` / `memo plan` / `physical plan` modifiers) are rejected
  exactly like the reference ANTLR parser; the groups are listed in
  [docs/coverage.md](docs/coverage.md).

## License

Apache License 2.0. The grammar files are taken from
[Apache Doris](https://github.com/apache/doris) — see `NOTICE`.
