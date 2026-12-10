# 高级 API 设计评审与重构记录

- 日期：2026-12-10
- 范围：存量代码，不新增功能；行为以 `make test` / `make test-api` 为准
- 方法：面向接口的设计原则 —— **统一**（同一概念只有一种表达）、**内聚**（一个模块只承担一类职责）、**隔离**（层与层、模块与模块只通过契约通信）、**代码即文档**（公开面即 API 索引，契约写在类型与文档注释里）

## 1. 现状盘点

| 层 | Python | Go | Rust |
| --- | --- | --- | --- |
| 底层 raw | `doris_parser`（入口 149 + errors 23 / lexer 229 / parser 467 / tree 149 / tables 215 / raw 83） | 根包 `dorisparser`（api 157 / errors 161 / lexer 299 / parser 599 / tree 274 / tables 73） | crate 根（lib 138 / error 178 / lexer 278 / parser 578 / tree 304 / tables 183） |
| 高层 | **单文件 `sql.py` 1522 行**（选项、节点、语句、表达式、切分、hint、重写、格式化混在一起） | `go/sql`（4,748 行，按职责分文件） | `rust/src/sql`（7 文件 3,271 行，按职责） |
| 高层现状（本轮后） | `doris_parser/sql/` 13 模块 2,128 行 | `go/sql` 12 文件 5,636 行（其中测试 2,106 行） | `rust/src/sql` 13 文件 3,860 行（测试另在 `rust/tests` 2,676 行） |

高层能力面已经较大：解析、语句语义、导航、切分、格式化、hint CRUD、三类重写、错误类型。Go/Rust 已按职责分文件，Python 仍是单文件；三语言在“同一概念的表达”上出现了几处分叉。

## 2. 发现的问题与处理

### 2.1 同一个选项，两种极性（统一性）

- 证据：Python 低层 `Lexer(..., case_insensitive=True)`、`parse(..., case_insensitive=True)`；Go `Options{CaseSensitive}`、Rust `Options{case_sensitive}`、Python 高层 `Options(case_sensitive=False)`。
- 问题：同一语义在 Python 内部要取反一次（`case_insensitive=not case_sensitive`），调用方跨语言迁移时极易写反。
- 决策：**统一为 `case_sensitive`**（默认 `False`，即 Doris 默认的大小写不敏感）。Python 低层 `Lexer` 与 `parse` 已改名并移除取反逻辑；内部扫描改为 `fold = not self.case_sensitive`。
- 影响：`python/doris_parser/{lexer,__init__,__main__}.py`、`python/tests/test_lexer.py`、`docs/ir-format.md` 措辞。

### 2.2 错误类型没有共同身份（隔离性）

- 证据：`LexError(Exception)`、`ParseError(Exception)`、`RewriteError(Exception)` 三者互不相关；Go/Rust 同样分裂。
- 问题：调用方无法“捕获本库的全部错误”，只能逐个列举；新增错误时容易漏。
- 决策：引入库级错误基类型。Python：`doris_parser.errors.DorisError`，三个具体错误全部继承，并从根包与 `doris_parser.sql` 导出。Go：`DorisError` 标记接口（`ParseError` / `RewriteError` 实现）+ `IsDorisError`。Rust：`DorisError` trait（`ParseError` / `RewriteError` 实现）。
- 具体错误仍保留各自字段（`ParseError.line/column/expected`，`RewriteError` 仅表示“重写不可用”）。

### 2.3 同名能力跨语言签名分裂（统一性）

- 证据：Python `set_hint(text, name, args=None)`、Rust `set_hint(..., args: Option<&str>, ...)`，而 Go 拆成 `SetHint(text, name, args string)` + `SetHintOptional(...)`。
- 问题：同一个概念在 Go 变成两个函数，参数语义（空串 vs 无参数）被两个名字隐式编码。
- 决策：Go 统一为 `SetHint(text, name string, args *string, opts *Options) string`：`nil` = 无括号的裸 hint，`&""` = `NAME()`。删除 `SetHintOptional`，更新测试与 README。

### 2.4 匿名元组建模（内聚性）

- 证据：Python `Hint.assignments: list[tuple[str, Optional[str]]]`、Rust `Vec<(String, Option<String>)>`；Go 已是命名结构体 `HintAssignment`。
- 决策：三语言统一为命名类型。Python 用 `HintAssignment(NamedTuple)`（字段 `key`/`value`，同时保持与旧元组的相等语义）；Rust 用 `HintAssignment { key, value }` 结构体。
- 效果：字段自解释，IDE/文档可跳转；旧调用（按位置解包）仍然可用。

### 2.5 单文件职责混杂（内聚性 + 代码即文档）

- 证据：`python/doris_parser/sql.py` 1522 行，8 类职责混在一个模块。
- 决策：拆成 `doris_parser/sql/` 包，**一类职责一个模块**，门面只做导出与索引：

| 模块 | 职责 | 公开符号 |
| --- | --- | --- |
| `options` | 解析选项 | `Options` |
| `internal` | 内部公共管道（tokenize / 解析单规则 / 文本小工具），不对外 | — |
| `nodes` | 可导航节点 | `SqlNode` |
| `statement` | 语句语义（类别、分支、读写表、CTE、列、子句与标志） | `Statement`、`TableRef`、`ColumnRef` |
| `query` | 查询块视图（语句**自身**拥有的子句、子查询），供 `Statement` 与重写共用 | `Query` |
| `expression` | 表达式视图 | `Expression` |
| `entry` | 入口 | `parse`、`parse_one`、`parse_expression` |
| `split` | 切分 | `split_sql` |
| `hints` | hint 文本级 CRUD | `Hint`、`HintAssignment` 与 7 个函数 |
| `rewrite` | 三类重写的一次性实现（文本级 span 拼接） | `RewriteError` 与 `rewrite_limit/select/where` |
| `rewriter` | 分阶段构建器（一次解析、多次改写），复用 `rewrite` 的 planner | `Rewriter` 与 `SelectStage`/`WhereStage`/`LimitStage` |
| `format` | 轻量格式化 | `format_sql` |

- 门面 `doris_parser/sql/__init__.py` 的模块文档就是 **API 索引**（按关注点分组），`__all__` 就是公开契约清单（30 个名字），外部引用路径不变（`doris_parser.sql.*`）。
- 依赖方向单向：`entry → statement → {query, nodes, hints, format} → internal → 底层`；`rewrite → {entry, query}`；`rewriter → {rewrite, query}`；无环、无反向依赖（`internal` 不 import 任何兄弟模块的公开面）。
- 打包修正：`pyproject.toml` 的子包列表补上 `doris_parser.sql`，否则安装后模块缺失。

### 2.6 重复状态（内聚性）

- 证据：`Statement.formatted` 在构造时格式化并保存；`has_where/has_group_by/...` 与 `where/group_by/...` 两个字段表达同一事实（除 `has_join` 无对应文本）。
- 决策：改为**派生视图**——`formatted` 与 6 个 `has_*` 成为属性，由 `sql` 与子句文本推导；`has_join` 保留字段（无文本对应）。公开形状与取值不变（语料字段 9 与 flags 字段照旧）。
- 效果：一处状态、多个视图，避免构造后不一致。

### 2.7 文档即代码

- 每个模块都有说明“职责 + 公开面”的模块文档；门面文档即索引；公开函数/类型保留契约式 docstring（参数语义、错误、示例）。
- 设计规则写入本文档（见 §4），作为后续贡献者的检查表。

## 3. 观察项（本轮不改，记录理由）

1. **`Statement.category` 为字符串而非枚举**：改成枚举会改变语料序列化与三语言类型，属于“新特性/破坏性变更”；当前以 `docs/high-level-api.md` §3.1 的固定词表 + 全覆盖测试约束。
2. **`Expression` 转发导航方法，而 `Statement` 只暴露 `.node`**：三语言一致（Go/Rust 同样如此），属于“便捷别名”；规则统一为“导航在 `node` 上，`Expression` 额外转发常用查询”，保留向后兼容。
3. **Go 包名 `sql` 造成 `sql.Parse` 轻微 stutter**：与 Python/Rust 的命名空间对称更重要，保留。
4. **底层与高层的选项类型各自独立**（`dorisparser.Options` 与 `sql.Options`）：分层隔离的代价，文档注明两者关系即可。

## 4. 后续贡献的 API 规则

1. **一个概念一种表达**：布尔选项用肯定极性（`case_sensitive`，不用 `case_insensitive`）；空/缺省用 `None`/`nil`/`Option`，不用“空字符串 + 另一个函数名”编码。
2. **错误分层**：所有库错误继承/实现 `DorisError`；具体错误保留结构化字段；不吞错误、不抛裸 `Exception`。
3. **模块归属**：新能力先判断它属于哪个关注点（解析 / 语句模型 / 导航 / 文本 / hint / 重写 / 格式化）；同类能力同模块，模块间只经 `internal` 共享管道。
4. **公开面即文档**：新增公开符号必须进入门面 `__all__`、模块索引与 `docs/high-level-api.md`；内部符号以 `_` 前缀隔离。
5. **三语言同构**：同名、同参数顺序、同语义、同错误消息；任何签名差异都视为缺陷。
6. **行为以语料为准**：改动前后 `make test` + `make test-api` 必须全绿；语料是外部契约的回归基线。

## 5. 验证

```bash
make test                                      # Python 2,199 + 9 / Go 全绿 / Rust 13+1+20+3+37+18
make test-api                                  # 八类语料：api 296、split 38、hint 44、
                                               # expressions 41、tree 41、format 24、
                                               # errors 25、rewrite 64（三语言逐字段一致）
make examples                                  # 三个语言的示例程序输出逐字节一致
make test-official-all                         # FE 层 2,252 条完整语法树 + 回归层 67,732 条摘要树
gofmt -l ./go ; go vet ./...                   # 干净
cargo fmt --check ; cargo clippy --all-targets -- -D warnings   # 干净
```

实测结果：FE 层 Python/Go/Rust 各 2,252/2,252，回归层各 67,732/67,732，三方不一致 0。

重构后公开 API 路径与语义不变：`doris_parser.sql.*`、`dorisparser.*`、`doris_parser::sql::*` 均保持可用。

## 6. 本轮新增的两个契约（Query 与分阶段构建器）

重构之后补上的两处设计，仍属“存量能力单一表达”，不新增解析能力：

1. **`Query`（查询块视图）**：解析树是扁平的，同一个 `whereClause` 可能在多个查询块里出现；`Statement.where` 只报告“语句自身拥有”的那一个，`query.subqueries()` 才能拿到内层。所有权规则写在 `docs/high-level-api.md` §4.2，三语言共用同一判定（子句种类决定宿主、跨作用域屏障放弃候选、最浅宿主胜出）。它同时消除了 `rewrite_where` 与 `Statement.where` 之间“改的和报的不是同一个子句”的隐性分歧。
2. **分阶段构建器**：`rewrite(text).select().allow(...).where().deny(...).limit(100).set().sql()` 一次解析完成多次改写，结果与顺序调用三个一次性函数**逐字节相同**（三语言各有测试），插入位置按语法顺序而非调用顺序。阶段类型即语法约束（`Select()` 只给 `Allow`/`Deny`），重复调用同一阶段是 `RewriteError` 而不是二次编辑。

两条的验收方式一致：语义测试在 `python/tests/test_query_and_rewriter.py`（28 个用例函数 / 60 例）、`go/sql/query_test.go`（20）、`rust/tests/query_and_rewriter.rs`（20），README 片段另有 `rust/tests/readme_snippets.rs` 与 Python 的同名测试保证示例不腐化。
