# doris-parser (Python)

零依赖 Apache Doris SQL parser。完整说明见仓库根 [README](../README.md)。

```bash
pip install doris-parser          # 发版见 docs/release.md
# pip install ./python
```

```python
import doris_parser
from doris_parser import sql, raw

tree = doris_parser.parse("SELECT a FROM t WHERE b > 1")
print(tree.sexpr())

stmt = sql.parse_one("select a.k from db.t a limit 10")
print(stmt.category, [(t.database, t.name, t.alias) for t in stmt.tables])

raw.parse("1 + 2", "expressionWithEof")
```

高层契约：[docs/high-level-api.md](../docs/high-level-api.md)。  
示例：`examples/python/`（`01_raw.py` / `02_high_level.py` / `03_rewrite.py`）。

```bash
cd python && python -m pytest tests -q
```
