# 官方测试用例

验收标准：同一条 SQL 在 Python / Go / Rust 上与 ANTLR oracle（同 `.g4`）的接受/拒绝 + 语法树一致，且三语言彼此一致。

## 角色

| | 说明 |
| --- | --- |
| 方言 | Nereids：`Doris{Lexer,Parser}.g4` |
| Oracle | `tools/oracle/`（ANTLR 4.13.2，输出 `OK + toStringTree` / `FAIL`） |
| 被测 | `python/`、`go/`、`rust/` |
| 范围外 | legacy FE/JFlex parser |

## 语料

| 来源 | 规模 | 用途 |
| --- | ---: | --- |
| `fe/.../nereids/**` 单测 | ~2,252 | **Tier 1**：已入库 `testdata/official/`，离线可跑 |
| `regression-test/suites/**` | ~67,732 | **Tier 2**：按需生成，需 `DORIS_ROOT` + java |

判定：语言 ≡ oracle（接受/拒绝）；接受时树一致（Tier 1 完整 s-expression，Tier 2 用 FNV-1a 摘要）；三语言不一致记为 `three-way inconsistent`。

Tier 2 含 legacy / 测试框架修饰符（`verbose`、`memo plan` 等），不以「都应接受」为前提，只以 oracle 为准。

## 命令

```
testdata/official/          # Tier 1（入库）
build/official/             # Tier 2（gitignore，按需生成）
```

```bash
make test-official
python3 tools/official_runner.py --source fe
python3 tools/official_runner.py --source regression --outdir build/official --skip-build

DORIS_ROOT=../doris make official-baseline
DORIS_ROOT=../doris make release-check      # = test-official-all；发版前必跑
```

## 实现要点

- 提取：`tools/official_cases.py`（Java 字面量 / Groovy corpus）
- 基线：`tools/oracle/run.sh` → `*-expected.txt`
- 批量：Go `dorisparser -batch`、Rust `parse --batch`
- Rust 公开 `parse` / `parse_with`：过深输入返回 `ParseError`，不 abort

## 与其它测试

| 测试 | 作用 |
| --- | --- |
| `testdata/statements.txt`（~2k） | 三语言树一致性，CI 快回归 |
| `make test-official` | Tier 1，日常 / CI |
| `make release-check` | Tier 1 + Tier 2，**发布门禁**（不进默认 PR CI） |
| `parity.py` / `tree_parity.py` / `lexer_parity.py` | 开发期诊断 |

发版流程见 [release.md](release.md)。
