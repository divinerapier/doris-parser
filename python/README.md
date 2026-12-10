# doris-parser (Python)

Zero dependency Apache Doris SQL parser generated from the Doris Nereids
grammar.  See the repository README for the full documentation.

```python
import doris_parser

tree = doris_parser.parse("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a")
print(tree.sexpr())
print([n.text("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a") for n in tree.find_all("querySpecification")])
```

Two layers are available:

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
