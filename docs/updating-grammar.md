# 更新语法

解析表由 vendored 的 `grammar/DorisLexer.g4`、`grammar/DorisParser.g4` 生成。

## 从更新的 Doris 刷新

```bash
DORIS=~/code/github.com/apache/doris

cp "$DORIS/fe/fe-core/src/main/antlr4/org/apache/doris/nereids/DorisLexer.g4" grammar/
cp "$DORIS/fe/fe-core/src/main/antlr4/org/apache/doris/nereids/DorisParser.g4" grammar/
git -C "$DORIS" rev-parse HEAD        # 记入 NOTICE 与 tools/generate.py

python3 tools/generate.py             # 或 make generate
make test
```

编译器对未知构造会显式失败。可能需要小扩展的位置：

| 构造 | 位置 |
| --- | --- |
| 新语义谓词 `{...}?` | `PREDICATES`（`parser_gen.py`）、`FLAG_PREDICATES` / `ACCEPT_PREDICATES`（`lexer_gen.py`）+ 三语言运行时 |
| 新 lexer command | `lexer_gen.py` + 运行时 |
| 非正则 lexer 规则 | `SPECIAL_RULES` + 三语言 matcher |

## 验证

```bash
python3 tools/generate.py
make test
make parity DORIS_ROOT=$DORIS          # 需 java；与 ANTLR oracle 对拍
```

语法变更安全的标志：`docs/coverage.md` 与参考 parser **零分歧**（可用 `tools/coverage.py` 重生成）。
