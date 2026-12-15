# doris-parser

Apache Doris SQL parser for **Python / Go / Rust**，由同一份 Nereids ANTLR 语法
（`grammar/*.g4`）生成。无 ANTLR 运行时依赖；三语言对拍官方 oracle（接受/拒绝 + 树）一致。

## Install

```bash
pip install doris-parser                          # tag: python/vX.Y.Z
go get github.com/divinerapier/doris-parser/go@vX.Y.Z
cargo add doris-parser                            # tag: rust/vX.Y.Z
```

版本权威源：根目录 [`VERSION`](VERSION)（`make check-version` / `make sync-version`）。
发版步骤见 [docs/release.md](docs/release.md)。

## Quick start

```python
import doris_parser
from doris_parser import sql

tree = doris_parser.parse("SELECT a FROM t WHERE b > 1")
print(tree.sexpr())

stmt = sql.parse_one("select a.k from db.t a limit 10")
stmt.category, stmt.tables, stmt.limit
```

```go
import dorisparser "github.com/divinerapier/doris-parser/go"
import "github.com/divinerapier/doris-parser/go/sql"

tree, err := dorisparser.Parse("SELECT a FROM t")
stmt, err := sql.ParseOne("select a from t limit 10", nil)
```

```rust
use doris_parser::{parse, sql};

let tree = parse("SELECT a FROM t")?;
let stmt = sql::parse_one("select a from t limit 10", &sql::Options::default())?;
```

更多示例：`examples/`（`make examples` 校验三语言输出一致）。

## 两层 API

| 层 | Python | Go | Rust |
| --- | --- | --- | --- |
| **low-level** | `doris_parser` / `.raw` | `dorisparser` | `doris_parser` |
| **high-level** | `doris_parser.sql` | `.../go/sql` | `doris_parser::sql` |

底层：任意 `DorisParser.g4` 规则、原始树、lexer。高层：语句语义、切分、hint、重写、格式化。
契约：[docs/high-level-api.md](docs/high-level-api.md)。

## 官方验收语料

| 层级 | 内容 | 命令 |
| --- | --- | --- |
| Tier 1 | FE Nereids 单测 SQL（入库 `testdata/official/`） | `make test-official` |
| Tier 2 | `regression-test/suites`（需 `DORIS_ROOT` + Java oracle） | `make release-check` |

说明：[docs/official-corpus.md](docs/official-corpus.md)。拒绝类语句分组见 [docs/coverage.md](docs/coverage.md)。

## Development

```bash
make generate              # 从 grammar/ 重建三语言表
make test                  # Python + Go + Rust
make test-api              # 高层 API 语料对拍
make test-official         # Tier 1（离线）
DORIS_ROOT=../doris make release-check   # 发版门禁（含 Tier 2）
```

语法升级：[docs/updating-grammar.md](docs/updating-grammar.md)。  
Parse table / VM 契约：[docs/ir-format.md](docs/ir-format.md)。

## Docs

| 文档 | 用途 |
| --- | --- |
| [docs/high-level-api.md](docs/high-level-api.md) | 高层 API 契约 |
| [docs/official-corpus.md](docs/official-corpus.md) | 官方语料与验收 |
| [docs/release.md](docs/release.md) | 版本与发版 |
| [docs/updating-grammar.md](docs/updating-grammar.md) | 语法更新流程 |
| [docs/ir-format.md](docs/ir-format.md) | 表格式与运行时 |
| [docs/coverage.md](docs/coverage.md) | 与 oracle 共同拒绝的语句分组 |

## License

Apache License 2.0。语法来自 [Apache Doris](https://github.com/apache/doris)，见 `NOTICE`。
