# doris-parser (Python)

Zero dependency Apache Doris SQL parser generated from the Doris Nereids
grammar.  See the repository README for the full documentation.

```python
import doris_parser

tree = doris_parser.parse("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a")
print(tree.sexpr())
print([n.text("SELECT a, count(*) FROM t WHERE b > 1 GROUP BY a") for n in tree.find_all("querySpecification")])
```

Run the tests from the repository root:

```bash
cd python && python -m pytest tests -q
```
