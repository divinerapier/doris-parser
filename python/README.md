# doris-parser (Python)

Zero dependency Apache Doris SQL parser generated from the Doris Nereids
grammar.  See the repository README for the full documentation.

```bash
pip install doris-parser          # PyPI after python/v* tag; see docs/release.md
# pip install ./python            # from a checkout
```

```python
import doris_parser

tree = doris_parser.parse("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a")
print(tree.sexpr())
print([n.text("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a") for n in tree.find_all("querySpecification")])
```

Two layers are available (the high-level layer is a package split by concern;
every library error derives from `DorisError`):

```python
from doris_parser import sql          # high-level: statements, tables, columns
from doris_parser import raw          # low-level: any rule, raw tree, lexer

stmt = sql.parse_one("select a.k from db.t a limit 10")
print(stmt.category, [(t.database, t.name, t.alias) for t in stmt.tables])
```

Run the tests from the repository root:

```bash
cd python && python -m pytest tests -q
```

Runnable tours of both layers live in `examples/python/`:
`01_raw.py`, `02_high_level.py` and `03_rewrite.py`.  They print the same text as
the Go and Rust examples, so you can read them side by side; `make examples`
checks that.  Run one directly:

```bash
python3 examples/python/01_raw.py
```

## Python package split

`doris_parser.sql` is a package: `options`, `internal`, `nodes`, `statement`,
`query`, `expression`, `entry`, `split`, `hints`, `rewrite`, `rewriter`,
`format`.  One concern per module; `__init__` is export-only and its docstring is
the API index.
