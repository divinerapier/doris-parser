# 高级 API 规范（sqlglot 风格）

本仓库分两层：

| 层 | Python | Go | Rust | 内容 |
| --- | --- | --- | --- | --- |
| **底层（raw）** | `doris_parser`（根） | `dorisparser`（根包） | `doris_parser`（根） | lexer / parser VM / 原始语法树 `Node` / parse tables / 任意规则入口 |
| **高级（sql）** | `doris_parser.sql` | `github.com/divinerapier/doris-parser/go/sql` | `doris_parser::sql` | 语句级语义、导航、格式化、错误上下文 |

高级层**只依赖**底层公开 API；底层行为与现有测试完全不变。
本文件是三层实现（Python 为参考实现，Go/Rust 为移植）的契约，任何行为差异都算缺陷。

Python 的高层实现是一个按职责拆分的包（`doris_parser/sql/`：`options`、`internal`、
`nodes`、`statement`、`expression`、`entry`、`split`、`hints`、`rewrite`、`format`），
门面 `doris_parser/sql/__init__.py` 的文档就是 API 索引。设计取舍与后续贡献规则见
[`docs/api-review.md`](api-review.md)。

公共约定：布尔选项用肯定极性（`case_sensitive`，默认 `false`）；所有库错误都
继承/实现 `DorisError`；hint 的赋值用命名类型 `HintAssignment`（`key`/`value`）；
同一能力在三语言中同名、同参数顺序、同语义。

## 1. 选项

```
Options {
    ansi_sql_syntax:      bool = false
    no_backslash_escapes: bool = false
    case_sensitive:       bool = false
}
```

## 2. 函数

| 语义 | Python | Go | Rust |
| --- | --- | --- | --- |
| 解析多条语句 | `sql.parse(text, options=None) -> list[Statement]` | `sql.Parse(text string, opts *Options) ([]*Statement, error)` | `sql::parse(text: &str, opts: &Options) -> Result<Vec<Statement>, ParseError>` |
| 解析恰好一条 | `sql.parse_one(text, options=None) -> Statement` | `sql.ParseOne(...) (*Statement, error)` | `sql::parse_one(...) -> Result<Statement, ParseError>` |
| 解析表达式 | `sql.parse_expression(text, options=None) -> Expression` | `sql.ParseExpression(...) (*Expression, error)` | `sql::parse_expression(...) -> Result<Expression, ParseError>` |
| 轻量格式化 | `sql.format_sql(text, indent=2) -> str` | `sql.FormatSQL(text string, indent int) string` | `sql::format_sql(text: &str, indent: usize) -> String` |
| 切分多条语句 | `sql.split_sql(text, options=None) -> list[str]` | `sql.SplitSQL(text string, opts *Options) []string` | `sql::split_sql(text: &str, opts: &Options) -> Vec<String>` |
| 分阶段改写 | `sql.rewrite(text, options=None) -> Rewriter` | `sql.Rewrite(text string, opts *Options) *Rewriter` | `sql::rewrite(text: &str, opts: &Options) -> Rewriter` |

- `parse`：空输入/仅分号 → 空列表；语句按出现顺序返回。
- `parse_one`：0 条或多条语句时报错（错误信息固定为 `expected exactly one statement, found N`）。
- 报错类型复用底层的 `ParseError`（含 message/line/column/offset/expected）。
- `split_sql` 不解析 SQL：只按顶层 `;` 切分（字符串/标识符/注释/括号内的 `;` 不切），返回去掉首尾空白与结尾分号的语句；不含任何有效 token 的片段（如仅有注释）被丢弃。
- Go/Rust 中 `opts == nil` / `&Options::default()` 表示默认选项。

## 3. Statement（语句包装）

对底层语法树中 `statement` 节点（`multiStatements` 的直接子节点）的语义包装。

| 成员 | 类型 | 语义 |
| --- | --- | --- |
| `kind` | string | 语句主干上最具体的 **alternative label**（如 `statementDefault`、`createTable`、`insertTable`、`showConfig`） |
| `category` | string | 归一化分组，见 §3.1 |
| `tables` | list[TableRef] | 文档序的 `relationPrimary` 关系项（读取视角的全集），见 §3.2 |
| `input_tables` | list[TableRef] | 读入表（SELECT 的 FROM/JOIN、INSERT 的源查询、UPDATE/DELETE 的子查询、CREATE ... AS SELECT 的源、CREATE TABLE LIKE 的 `existedTable`、DESC/ANALYZE/EXPORT/SHOW CREATE 的目标等），见 §3.4 |
| `output_tables` | list[TableRef] | 写入/目标表（INSERT 目标、UPDATE/DELETE 目标、MERGE 目标、CREATE 新建对象、ALTER/DROP/TRUNCATE 作用对象、LOAD 的 `INTO TABLE`、COPY INTO 目标），见 §3.4 |
| `ctes` | list[string] | 所有 `cte` 节点的 CTE 名（文档序，含子查询内） |
| `columns` | list[ColumnRef] | 仅当存在 `selectClause`：**最外层查询**的 select 列表（CTE/子查询里更深的 `selectClause` 不计入；同一最小深度上的所有 `selectClause` 都计入，以覆盖 UNION）；见 §3.3 |
| `query` | Query | 查询块视图：该语句**自身**拥有的子句，以及它包含的子查询，见 §4.2 |
| `has_where` / `has_group_by` / `has_order_by` / `has_having` / `has_qualify` / `has_limit` / `has_join` | bool | 该语句**自身**是否拥有对应子句；`has_join` 例外，只要子树里有 `joinRelation` 就为真。定义上等于对应的子句文本是否非空 |
| `where` / `group_by` / `order_by` / `having` / `qualify` / `limit` | string? | 该语句**自身**拥有的对应子句的原始文本（无则 `null`/`None`/`""`+`ok=false`）；等价于 `query.where()` 等 |
| `sql` | string | 该语句的原始源码片段（无损） |
| `formatted` | string | `format_sql(sql)` 的结果 |
| `node` | SqlNode | 高级节点包装（第 4 节） |

`kind` 计算（确定性）：

```
kind = statement.alt
if kind == "statementBaseAlias":
    base = statement 下 rule == "statementBase" 的子节点
    if base.alt ends with "Alias":          # 例如 supportedCreateStatementAlias
        inner = base 的子节点中第一个有 alt 的规则节点
        kind = inner.alt ?? base.alt
    else:
        kind = base.alt
```

### 3.1 category

先取语句节点文本的**第一个 token**（大写）：

1. 若为 `EXPLAIN` → `EXPLAIN`
2. 否则按下表（未列出 → `OTHER`）：

| 首 token | category | 首 token | category |
| --- | --- | --- | --- |
| `SELECT`, `WITH`, `(` | `SELECT` | `SET` | `SET` |
| `VALUES` | `VALUES` | `UNSET` | `UNSET` |
| `INSERT` | `INSERT` | `USE` | `USE` |
| `UPDATE` | `UPDATE` | `LOAD` | `LOAD` |
| `DELETE` | `DELETE` | `EXPORT` | `EXPORT` |
| `MERGE` | `MERGE` | `ADMIN` | `ADMIN` |
| `COPY` | `COPY` | `CALL` | `CALL` |
| `TRUNCATE` | `TRUNCATE` | `GRANT` | `GRANT` |
| `CREATE` | `CREATE` | `REVOKE` | `REVOKE` |
| `ALTER` | `ALTER` | `ANALYZE` | `ANALYZE` |
| `DROP` | `DROP` | `KILL` | `KILL` |
| `SHOW` | `SHOW` | `REFRESH` | `REFRESH` |
| `DESC`, `DESCRIBE` | `DESCRIBE` | `BACKUP` | `BACKUP` |
| `BEGIN`, `COMMIT`, `ROLLBACK`, `START` | `TRANSACTION` | `RESTORE` | `RESTORE` |

首 token 取语句节点 span 内第一个 **default channel** 的 token。

### 3.2 TableRef

对每个 `relationPrimary` 节点按 alt 分类（文档序）：

| relationPrimary alt | kind | 字段 |
| --- | --- | --- |
| `tableName` | `table` | 取 `multipartIdentifier` 的 `errorCapturingIdentifier` 子节点文本（去掉反引号/双引号）作为 parts；`catalog`/`database`/`name` 由 parts 末尾往前取（1 段=name，2 段=database.name，3 段=catalog.database.name，>3 段取最后 3 段）；`alias` 取 `tableAlias` 子节点文本去掉前导 `AS` 与引号，无则 `null` |
| `tableValuedFunction` | `table_function` | `name` = `tvfName` 标识符（去引号）；`alias` 同 `tableAlias`；`catalog`/`database` 为 `null` |
| `aliasedQuery` | `subquery` | `name` 为 `null`；`alias` 取 `tableAlias`（去前导 `AS`/引号） |
| `relationList` | `relation_list` | 全部字段 `null`，`alias` 为 `null` |
| `unnestFunction` | `unnest` | `name` 为 `null`，`alias` 取 `tableAlias`（如有） |

`text` = 节点原始文本（无损）。

### 3.3 ColumnRef

若有 `selectClause`：取所有 `namedExpression`（文档序）：

- `alias`：`namedExpression` 的 `identifierOrText` 子节点文本（去引号），无则 `null`
- `name`：有 `alias` 时等于 `alias`；否则等于 `expression` 子节点文本（首尾去空白）
- `text`：整个 `namedExpression` 的原始文本

### 3.4 读入 / 写出表

`output_tables`（写入目标）按语句分支（`kind`）判定：

| kind / category | 目标来源 |
| --- | --- |
| `insertTable` | 该分支上的元素标签 `tableName` |
| `update` / `delete` | 标签 `tableName` |
| `mergeInto` | 标签 `targetTable` |
| `createTable` / `createTableLike` / `createView` | 标签 `name` |
| `createMaterializedView` | 标签 `mvName` |
| `alterTable*`（ALTER 族） | 第一个存在的标签：`tableName` → `table` → `name` |
| `dropTable` / `dropView` | 标签 `name` |
| `truncateTable` / `copyInto` | 标签 `name`；都没有时退化为「语句主干下第一个不在 `relationPrimary` 内的 `multipartIdentifier`」 |
| `load` | 第一个 `dataDesc` 的标签 `targetTableName` |
| 其它（SELECT/SHOW/…） | 无 |

`createRole`、`dropDatabase`、`createCatalog` 等 kind 含 `Database`/`Catalog`/`Role`/`Policy`/`Job`/`Function`/`Resource`/`Repository`/`Integration`/`Stage`/`Branch`/`Cluster` 字样的语句**没有** output（`name` 不是表名）。

`input_tables`：

1. 所有 `relationPrimary` 关系（即 `tables`，含子查询/表函数，靠 `kind` 区分）；
2. 加上源标签：`existedTable`（CREATE TABLE LIKE）、`baseTable`、`source`（若与 output 不同）；
3. `category ∈ {EXPORT, DESCRIBE, SHOW, ANALYZE}` 时，加上主干上的 `tableName`/`table`/`name`/`mvName`；DESCRIBE/ANALYZE 没有标签时退化为「主干下第一个不在 `relationPrimary` 内的 `multipartIdentifier`」；
4. `load` 的 `dataDesc` 中若出现 `sourceTableName`（`DATA FROM TABLE`），也算输入；
5. 与 `output_tables` 文本相同的项被排除；按 `(kind, catalog, database, name)` 去重（首次出现保留）。

## 4. SqlNode（高级节点包装）

对底层 `Node` 的包装，带父指针。两侧语言命名：Python `SqlNode`、Go `*sql.Node`、Rust `sql::Node`。

| 成员 | 语义 |
| --- | --- |
| `kind` | 规则名（`rule`） |
| `alt` | alternative label，无则空 |
| `is_kind(name)` | `kind == name or alt == name` |
| `children` | 子节点列表（`SqlNode` 或 `Token`，文档序） |
| `parent` | 父 `SqlNode`，根为 `null` |
| `find(name)` / `find_all(name)` | 文档序匹配 `is_kind(name)`（含自身） |
| `walk()` / `dfs()` | 先序遍历（含自身），返回节点序列 |
| `ancestors()` | 自底向上父链（不含自身） |
| `arg(label)` / `args(label)` | 元素标签（`x=`/`x+=`）对应的子节点；`arg` 取第一个，无则 `null` |
| `text` / `sql` | 该节点覆盖的原始源码片段 |
| `start` / `end` | 代码点偏移（end 不含） |
| `line` / `column` | 该节点第一个 token 的行/列（1 起） |
| `to_dict()` | 见 §4.1 |

### 4.1 `to_dict()` 形状

```
{"kind": str, "alt": str|null, "start": int, "end": int, "text": str,
 "children": [ {"kind":"token","token":str,"text":str} | <同结构> ]}
```

### 4.2 Query（查询块视图）

`Statement.query` 回答一个问题：**这条语句自己拥有哪个子句？** 语法树是扁平的——
`SELECT * FROM (SELECT 1 WHERE a) x WHERE b` 里两个 `whereClause` 在文档序里是兄弟节点，
「这条语句的 WHERE 是什么」取决于它们归谁所有。这个判定只写一次，放在 `Query` 里，
`Statement.where` 和 `rewrite_where` 都从它取值，因此两者不可能给出不同答案。

| 成员 | 语义 |
| --- | --- |
| `clause(kind)` | 该查询自己拥有的、规则名为 `kind` 的子句节点，无则 `None` |
| `clause_text(kind)` / `has(kind)` | 上述节点的原始文本 / 是否存在 |
| `where` / `group_by` / `having` / `qualify` / `order_by` / `limit` | `clause_text` 的六个具名快捷方式 |
| `subqueries()` | 所有**嵌套**查询（FROM 子查询、CTE 体、`IN (SELECT ...)`），不含自身 |
| `find(name)` / `find_all(name)` | 结构搜索，跨整棵子树（含子查询），不受「所有权」约束 |

归属判定（Python `sql/query.py`、Go `sql/query.go`、Rust `sql/query.rs` 同一套规则）：

1. **子句种类决定宿主**：`whereClause`/`aggClause`/`havingClause`/`qualifyClause` 归 `querySpecification`，
   或直接归 `delete`/`update`（DML 没有 `query` 包裹）；`sortClause`/`limitClause` 归 `queryOrganization`。
2. **穿透作用域即放弃**：候选节点与宿主之间的祖先链上若出现 `relationPrimary`、`cte`、
   `insertTable`、`insertValues`，它就是别人的子句（子查询 / CTE 体），跳过。
3. **最浅的宿主获胜**：多个候选按其「宿主祖先深度、子句起始偏移」排序取最小，
   所以外层 `WHERE` 赢过子查询的，外层 `ORDER BY` 赢过子查询的。
4. **`query` 节点必须是语句自己的**：只有整条祖先链都在 `statement → statementBase →
   supportedDmlStatement` 内时才算，因此 `update t set a = 1 where b in (select ...)`
   没有自己的 `query`，`Query` 退化为语句根节点本身。

`window` 里的 `sortClause`（`OVER (ORDER BY ...)`）之所以不会被误报为语句的 `order_by`，
是因为它上方没有 `queryOrganization`（规则 1 就不成立），而不是靠额外特判。

## 5. Expression（表达式包装）

对底层 `expression`/`expressionWithEof` 根的包装：

| 成员 | 语义 |
| --- | --- |
| `columns` | 最外层列引用文本（文档序，不去重）。语法中 `a.k` 是 `primaryExpression:dereference` 包裹 `primaryExpression:columnReference`，因此只取链最外层的 `dereference`/`columnReference` |
| `sql` | 原始文本 |
| `node` | `SqlNode` 根 |
| …… | 复用 SqlNode 的导航成员（`find`/`find_all`/`walk`/`to_dict`…） |

## 6. format_sql

基于 **token 流**（default + comment channel，跳过空白）的轻量格式化；不做大小写归一化、不做表达式重排。

1. 相邻 token 的分隔：
   - 若下一个 token 是 `,` `)` `;` `]` `.` → 不加空格
   - 若上一个 token 是 `(` `[` `.` → 不加空格
   - 否则一个空格
2. 换行：若某 token 的大写文本属于
   `{SELECT, FROM, WHERE, GROUP, HAVING, QUALIFY, ORDER, LIMIT, OFFSET, UNION, INTERSECT, EXCEPT, JOIN, ON, VALUES, SET, WITH}`
   且不是第一个 token、且上一个 token 不是 `(`/`[` → 换行 + `indent * paren_depth` 个空格（任意深度都断行，嵌套子句因此缩进）。
3. `(`/`[` 使 `paren_depth += 1`，`)`/`]` 使其 `-= 1`（减到 0 为止）。
4. 结果末尾不含换行；空输入返回空串。

## 6.5 hint（`/*+ ... */`）操作

hint 是**文本级**能力：只用 lexer，不要求 SQL 可解析；因此对无法解析的语句同样可用。

| 语义 | Python | Go | Rust |
| --- | --- | --- | --- |
| 读取全部 hint | `hints(text, options=None) -> list[Hint]` | `Hints(text string, opts *Options) []Hint` | `hints(text: &str, opts: &Options) -> Vec<Hint>` |
| 按键取值 | `hint_value(text, key, options=None) -> str \| None` | `HintValue(text, key string, opts *Options) (string, bool)` | `hint_value(text: &str, key: &str, opts: &Options) -> Option<String>` |
| 设置/替换一条 hint | `set_hint(text, name, args=None, options=None) -> str` | `SetHint(text, name string, args *string, opts *Options) string`（`nil` = 无括号，`&""` = `NAME()`） | `set_hint(text: &str, name: &str, args: Option<&str>, opts: &Options) -> String` |
| 设置 kv 赋值 | `set_hint_value(text, key, value, hint_name="SET_VAR", options=None) -> str` | `SetHintValue(text, key, value, hintName string, opts *Options) string` | `set_hint_value(text, key, value, hint_name: &str, opts) -> String` |
| 删除按键/按名 | `remove_hint(text, key, options=None) -> str` | `RemoveHint(text, key string, opts *Options) string` | `remove_hint(text, key, opts) -> String` |
| 清空全部 hint | `clear_hints(text, options=None) -> str` | `ClearHints(text string, opts *Options) string` | `clear_hints(text, opts) -> String` |

`Hint` 字段：`name`（如 `SET_VAR`、`leading`）、`args`（括号内原文，无括号为 null）、`assignments`（`k=v` 列表；无法解析为赋值的参数不出现在这里）、`text`（该 hint 语句原文，如 `SET_VAR(a=1)`）。

语义细节：

- hint 识别：`BRACKETED_COMMENT` 且文本以 `/*+` 开头；一个块内可含多条 hint 语句（用 `,` 或空格分隔）。
- `hint_value`：先按**赋值键**（大小写不敏感）匹配并返回其值（值为空串时返回 `""`）；再按 **hint 名**匹配并返回 `args`（无参数返回 `""`）；都不匹配返回 `None`。
- `set_hint`：同名 hint 存在 → 原地替换整条；否则追加到第一个 hint 块；没有任何 hint 块 → 在锚点插入新块。锚点 = 语句中第一个 `SELECT` token 之后；没有 `SELECT` 时 = 第一个 token 之后。
- `set_hint_value`：已存在同名赋值 → 原地替换其值；否则若存在名为 `hint_name` 的 hint → 把 `key=value` 追加进它的参数；否则新建 `/*+ hint_name(key=value) */` 块。
- `remove_hint`：先按 **hint 名**删除整条；否则删除所有同名赋值；赋值删空后该 hint 语句也删除；块内无语句则整块删除（连同其前一个空格）。
- 修改操作会把受影响的 hint 块**规范化**为 `/*+ A(...), B(...) */`（用 `, ` 连接、单空格分隔），未受影响的文本保持原样；只读操作不改动任何字符。
- `clear_hints` 删除所有 `/*+` 块（含前导空格），普通注释保留。

## 6.6 SQL 重写（rewrite_*）

重写是**基于解析树 + 源码跨度**的文本改写：只替换目标区间，其余字符（大小写、注释、空白）原样保留。要求恰好一条语句（否则 `RewriteError`），语法错误照常抛 `ParseError`。

| 语义 | Python | Go | Rust |
| --- | --- | --- | --- |
| 改 LIMIT | `rewrite_limit(text, limit, offset=None, mode="set", deep=False, options=None) -> str` | `RewriteLimit(text string, limit int, offset *int, mode string, deep bool, opts *Options) (string, error)` | `rewrite_limit(text, limit: i64, offset: Option<i64>, mode: &str, deep: bool, opts) -> Result<String, RewriteError>` |
| 改 SELECT 列表 | `rewrite_select(text, allow=None, deny=None, deep=False, options=None) -> str` | `RewriteSelect(text string, allow, deny []string, deep bool, opts *Options) (string, error)` | `rewrite_select(text, allow: Option<&[&str]>, deny: Option<&[&str]>, deep: bool, opts) -> Result<String, RewriteError>` |
| 改 WHERE | `rewrite_where(text, allow=None, deny=None, deep=False, options=None) -> str` | `RewriteWhere(text string, allow, deny []string, deep bool, opts *Options) (string, error)` | `rewrite_where(...)` |

错误类型：`RewriteError`（Python 异常 / Go `*sql.RewriteError` / Rust `sql::RewriteError`），消息必须与 Python 一致。

### LIMIT

- `mode="set"`：把已有的 limit 子句替换为 `limit N`；给出 `offset` 时写成 `limit O, N`（Doris 的 offset,count 形式）。
- `mode="min"`：已有 limit 且为整数字面量时取 `min(旧, 新)`，保留原有形式（`limit N`、`limit O, N`、`limit N offset M`）；**没有 limit 时直接设为 N**。
- 没有 limit 子句时追加到语句末尾（位于尾随注释之前）；不支持 limit 的语句（如 `show tables`）→ `RewriteError`。
- `deep=True` 时同时改写嵌套子查询里的 limit；默认只改最外层。

### SELECT 列表

- `allow`（交集）与 `deny`（差集）二选一，同时给出 → `RewriteError`。
- 项的判定：`alias ∈ 列表` **或** 该项引用的所有列（不带限定名、大小写不敏感）都 ∈ `allow` → 保留；`deny` 时 `alias ∈ 列表` 或任一引用列 ∈ `deny` → 删除。字面量/无列引用的项在 allow 模式下保留。
- 通配符：`allow` 时展开为允许列表（`*` → `a, b`；`t.*` → `t.a, t.b`）；`deny` 时追加 `except`（`*` → `* except (a, b)`，`t.*` → `t.* except (a)`，已有 `except (x)` → `* except (x, a)`）。
- 全部项被删除 → `RewriteError`；UNION 各分支一起改写；`deep=True` 时含嵌套子查询。

### WHERE

- `allow` 条件用 `or` 连接、`deny` 条件以 `not (...)` 用 `and` 连接，再与已有条件用 `and` 合并：`where (<旧>) and (<extra>)`（无旧条件时 `where <extra>`）。
- 没有 WHERE 时插入到后续子句（`group by` / `having` / `qualify` / `order by` / `limit`）之前，否则追加到该查询末尾。
- 目标：最外层的 `querySpecification` 以及语句自身的 `update` / `delete`；`deep=True` 时包含所有嵌套查询。

### 分阶段构建器（一次解析，多次改写）

`rewrite_*` 每个函数都完整解析一次输入，连续调用三次就解析三遍、还要重复读取中间结果。
构建器只解析一次，把每次改动都记在同一棵树上，最后一次拼接：

| 语言 | 入口 |
| --- | --- |
| Python | `rewrite(text, options=None) -> Rewriter` |
| Go | `Rewrite(text string, opts *Options) *Rewriter` |
| Rust | `rewrite(text: &str, opts: &Options) -> Rewriter` |

三步改写写成一条链：

```
sql.rewrite(text).select().allow("a", "b").where().allow("org = 9").limit(100).set().sql()
```

- 阶段入口：`select()` / `where()` / `limit(n)`；终结：`sql()`。
- `SelectStage.allow(*cols)` / `.deny(*cols)`；`WhereStage.allow(*conds)` / `.deny(*conds)`（WHERE 的 allow 与 deny **可以**同时用，与 `rewrite_where` 一致）；`LimitStage.set(offset=None)` / `.min()`。
- **阶段类型即语法约束**：`allow`/`deny` 只存在于 SELECT 和 WHERE 阶段，`set`/`min` 只存在于 LIMIT 阶段，写错阶段是编译期（Go/Rust）/属性错误（Python），不是运行期才发现的空操作。
- 同一阶段重复进入（两次 `select()`）→ `RewriteError("the select list has already been configured")`，避免静默双重改写。
- **插入次序按语法**：多个阶段都要在同一个偏移追加子句时，按 `select → where → group by → having → qualify → order by → limit` 排序，与调用顺序无关；因此 `where().allow(...).limit(100).set()` 与反过来调用得到同一段 SQL。
- 语义等价：对同一条 SQL，构建器的结果与按顺序调用三个 `rewrite_*` **逐字节相同**（包括报错，见 `python/tests/test_query_and_rewriter.py`、`go/sql/query_test.go`、`rust/tests/query_and_rewriter.rs`）。
- 开销（Python，同一条 SQL 106 字符）：单次 `parse` 1.20 ms，三次顺序 `rewrite_*` 3.78 ms，构建器 1.31 ms —— 约 **2.9×**，接近理论上限 3.0×。

## 7. 一致性语料

`testdata/api/cases.txt`（转义 SQL，一行一条）与 `testdata/api/expected.tsv`（字段以 `\t` 分隔，列表元素以 `\x1f` 分隔，字段内文本使用与 fixtures 相同的转义）：

| # | 字段 | 说明 |
| --- | --- | --- |
| 1 | `category` | §3.1 |
| 2 | `kind` | §3 |
| 3 | `tables` | 每个 TableRef 序列化为 `kind:catalog:database:name:alias:text`（`-` 表示 null），`\x1f` 分隔 |
| 4 | `ctes` | name 列表，`\x1f` 分隔 |
| 5 | `columns` | 每个 ColumnRef 序列化为 `name:alias:text`，`\x1f` 分隔 |
| 6 | `flags` | 7 个 `0/1`，顺序 `where,group,order,having,qualify,limit,join` |
| 7 | `clauses` | `where\group\having\qualify\limit\order` 的原文（null → `-`），顺序固定，`\x1f` 分隔 |
| 8 | `sql` | 语句原文 |
| 9 | `formatted` | `format_sql(sql, 2)` |
| 10 | `inputs` | `input_tables`，序列化同 §7 的 tables |
| 11 | `outputs` | `output_tables`，序列化同上 |
| 12 | `hints` | 该语句所有 hint 的 `text`，`\x1f` 分隔 |

空列表编码为**空字段**；解析列表字段时「空字符串 = 空列表」。

其余语料文件（字段均按上述方式转义；空字段表示空列表）：

| 文件 | 字段 | 对应 API |
| --- | --- | --- |
| `split.tsv` | `sql`、`parts`（`\x1f`） | `split_sql` |
| `hints.tsv` | `sql`、`key`、`value`、`get`（无匹配为 `-`）、`after_set`、`after_remove`、`after_clear` | `hint_value` / `set_hint_value` / `remove_hint` / `clear_hints` |
| `expressions.tsv` | `sql`、`columns`（`\x1f`）、`expr.sql` | `parse_expression` |
| `tree.tsv` | `sql`、先序节点摘要（`kind:alt:start:end`，`alt` 缺失为 `-`，`\x1f` 连接） | `Statement.node` 的 `walk()`、跨度与 alt 标签 |
| `format.tsv` | `sql`、`indent`、`formatted` | `format_sql` |
| `errors.tsv` | `sql`、`line`、`column` | 拒绝时的 `ParseError` 位置 |
| `rewrite.tsv` | `op`、`sql`、`a`、`b`、`deep`（`0/1`）、`expected` | `limit-set` / `limit-offset`（`a`=limit、`b`=offset）/ `limit-min` / `select-allow` / `select-deny` / `where-allow` / `where-deny`；`a` 为 `\x1f` 列表；`expected` 以 `!` 开头表示必须抛 `RewriteError`，其余为消息子串 |
| `rewrite_matrix.tsv` | 同上（`op`、`sql`、`a`、`b`、`deep`、`expected`） | 语句 × 操作的**生成式**矩阵：`MATRIX_STATEMENTS` × `_matrix_ops()`（见 `tools/api_cases.py`），当前 1,856 行 |

`rewrite_matrix.tsv` 与 `rewrite.tsv` 的分工：后者是**手写**的定点用例，每条都值得人读；前者是**机器生成**的笛卡尔积，用来保证「任意语句 × 任意操作」都不会产出非法 SQL。生成时若某行结果无法重新解析，`tools/api_cases.py` 直接以非零码退出（`rewrite matrix produced invalid SQL`），因此这条语料永远不会把错误输出固化成期望值。

三语言各自额外断言三条不变量（`test_rewrite_matrix` / `TestRewriteMatrix` / `rewrite_matrix`）：

1. 行数不得缩水（Python/Go 断言 `>= 500`），防止有人删空语料让测试通过。
2. 「成功的」`expected` 必须能被各自的解析器重新解析（`test_rewrite_matrix_outputs_are_sql`）。
3. 拒绝消息必须落在一个**闭集**里（`test_rewrite_refusals_are_a_closed_set`）：当前恰好四条——`this statement does not support LIMIT`、`the statement has no select list`、`the statement has no query or DML target for WHERE`、`the condition list is empty`。出现第五条即视为新语义，需要显式登记。

覆盖率要求：语句语料必须覆盖 §3.1 表中的**全部** category（实现测试会断言这一点，防止后续语料编辑悄悄丢失场景）。

三语言测试读取同一份语料，逐字段比对；断言失败即视为不一致。
