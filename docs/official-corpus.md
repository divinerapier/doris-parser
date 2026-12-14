# 官方测试用例集成

本仓库以 **Apache Doris 官方测试用例**作为验收标准：同一条用例必须在
Python / Go / Rust 三个运行时上给出与官方参考实现（ANTLR 生成的 Java
parser）一致的「接受/拒绝 + 语法树」，且三语言彼此一致。

## 1. 官方 parser 与它的角色

| | 说明 |
| --- | --- |
| 官方 parser（被测方言） | Nereids：`fe/fe-core/src/main/antlr4/org/apache/doris/nereids/Doris{Lexer,Parser}.g4`，由 `antlr4-maven-plugin` 生成 Java 代码；入口 `org.apache.doris.nereids.parser.NereidsParser` |
| 参考实现（oracle） | `tools/oracle/`：用**同一份** `.g4` 经 ANTLR 4.13.2 生成的 Java parser，逐条输出 `OK + toStringTree` / `FAIL` |
| 被测对象 | `python/doris_parser`、`go/`、`rust/` 三个运行时 |
| legacy parser | `fe/fe-core/src/main/jflex` + 手写 Java，**不在**本项目范围 |

官方 Java parser 只作为**参考实现与用例来源**，不作为被测对象。

## 2. 用例来源与可用性

| 来源 | 提取规模 | 能用什么 | 不能用什么 |
| --- | ---: | --- | --- |
| `fe/fe-core/src/test/java/org/apache/doris/nereids/**`（62 文件） | 2,252 条唯一 SQL | **Tier 1**：官方 parser 自身的测试输入（含 `assertThrows` 反例），已入库、可离线复跑 | 部分 SQL 由 Java 字符串拼接/变量构造（提取器做拼接合并）；少量字面量是断言消息或片段，参考实现会拒绝——保留，因为「拒绝」同样要与参考一致 |
| `regression-test/suites/**`（8,044 groovy） | 67,732 条唯一语句 | **Tier 2**：真实端到端 SQL，覆盖最广 | 混合 legacy 语法与测试框架修饰符（`verbose`、`memo plan`、`physical plan` 等），不能假设都应被 Nereids 接受；只能以 oracle 判定为准 |
| `fe/fe-core` 其余单测 | 未计入 | — | 多数走 legacy parser 或依赖 FE 运行时 |

### 统计口径

- 唯一化：按语句文本去重；Tier 2 还会把 Groovy 的 `${...}` 插值替换为占位符、按顶层分号切分。
- Tier 1：2,252 条，参考接受 2,122 / 拒绝 130。
- Tier 2：67,732 条，参考接受 66,403 / 拒绝 1,329（与历史「67,732 条对拍」口径一致）。

### 判定规则

1. 语言判定 == 参考判定（接受/拒绝）；
2. 接受时语法树一致：Tier 1 比完整规则名 s-expression，Tier 2 比其 FNV-1a 64 摘要（67k 条完整树约 100 MB+，摘要后约 1.3 MB）；
3. 三语言之间必须一致：任一对同一用例结论不同即记为 `three-way inconsistent`。

## 3. 目录与命令

```
testdata/official/                 # Tier 1（入库）
  fe-cases.txt                     # 转义后的语句，一行一条
  fe-expected.txt                  # FAIL 或 OK<TAB>树
  fe-provenance.jsonl              # 每条用例的来源 file:line
  manifest.json                    # 用例数 / 接受数 / 树格式

build/official/                    # Tier 2（按需生成，已 gitignore）
  regression-cases.txt
  regression-expected.txt          # FAIL 或 OK<TAB>树摘要
```

```bash
# 三语言各自的官方用例入口（Tier 1，离线可跑）
make test-official
cd python && python3 -m pytest tests/test_official.py -q
cd go     && go test -run TestOfficialFECorpus -count=1 .
cd rust   && cargo test --test official

# 跨语言 runner：逐语言通过/失败 + 三语言不一致计数
python3 tools/official_runner.py --source fe
python3 tools/official_runner.py --source regression --outdir build/official --skip-build

# 从 Doris checkout 重新生成基线（需要 java + ANTLR jar）
DORIS_ROOT=../doris make official-baseline

# 发布门禁（tag / 上架前必须全绿；等价于 test-official-all）
DORIS_ROOT=../doris make release-check
```

## 4. 实现要点

- **提取**（`tools/official_cases.py`）：扫描 Java 源码中的字符串字面量（含 `+` 拼接合并、`\uXXXX` 等转义），保留以 SQL 关键字开头的表达式；`regression` 源复用 `doris_grammar.corpus`。
- **基线**：调用 `tools/oracle/run.sh` 得到 `OK<TAB>树` / `FAIL`，写入 `*-expected.txt`；Tier 2 只存摘要。
- **批量入口**：Go `dorisparser -batch`、Rust `parse --batch` 从 stdin 读转义语句、逐行输出 `OK<TAB>规则名树` / `FAIL<TAB>错误`，供 runner 一次性对拍。
- **Rust 公开 `parse` / `parse_with`**：过深输入返回 `ParseError`，进程不 abort；库内对高 `max_depth` 在安全深度失败后于受控大栈上重试。`parse --batch` 仍使用 64 MiB 工作线程以降低批量路径开销。

## 5. 与既有测试的关系

| 测试 | 作用 |
| --- | --- |
| `testdata/statements.txt` + `expected.txt`（2,007 条） | 三语言一致性 fixtures（含树），CI 快速回归 |
| `make test-official`（Tier 1，2,252 条） | 日常 / CI 验收门槛：官方 parser 单测 SQL |
| `make test-official-all` / `make release-check`（Tier 1 + Tier 2） | **发布门禁**：全量官方用例；Tier 2 需要 Doris checkout 与 java；**不**进入每个 PR 的默认 CI |
| `tools/parity.py` / `tree_parity.py` / `lexer_parity.py` | 开发期诊断工具（接受性 / 树 / token 流） |

发布流程与 Go `go/v0.1.0` tag 说明见 [release.md](release.md)。
