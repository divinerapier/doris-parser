# Examples

每种语言三个可运行程序，输出相同（`make examples` 校验）：

| 程序 | 内容 |
| --- | --- |
| `01_raw` | 底层：tokenize、入口规则、树导航 |
| `02_high_level` | 高层：Statement、tables/columns、query 视图、hints |
| `03_rewrite` | 重写：limit / select / where 与分阶段 builder |

```sh
python3 examples/python/01_raw.py
# … 02_high_level.py / 03_rewrite.py

cd examples/go && go run ./01_raw    # 同理 02_high_level / 03_rewrite
cd examples/rust && cargo run --quiet --bin 01_raw
```

契约细节见 [docs/high-level-api.md](../docs/high-level-api.md)。
